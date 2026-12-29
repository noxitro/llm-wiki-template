"""閲覧のサーバーの、起動・使い回し・停止と、ブラウザで開くまで。

置き場所は `~/.llm-wiki/browse/`:

    server.json   番地と秘密。サーバーが、受け付けを始めてから書く。終わっても残す(次も同じポートを使うため)ので、あるだけでは、動いているとは限らない。
                  usual は、いつものポート。ほかのアプリに取られていた日に別のポートで始めても、書き換えない(しおりと表示の設定は、番地ごとにブラウザが覚えている)
    server.log    サーバーの標準エラー。起動に失敗したときに、終わりの数行を見せる
    start.lock    起動・入れ替え・停止の順番待ち
    alive.lock    サーバーが、動いている間ずっと持つ。落ちれば OS が外す。動いているかは、これで見る
    wikis.json    開いたことのある wiki と、画面の URL に使う名前(wikis.py)

起動する側は、start.lock を持ち、alive.lock が空いているのを確かめ、server.json をポートだけにしてから起動する。だから、alive.lock が取られていて server.json に秘密があれば、それは、いま動いているサーバーが書いたもの。
"""
from __future__ import annotations

import hashlib
import os
import random
import re
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from typing import Callable, Iterator, NamedTuple
from urllib.parse import quote

from .. import manage, settings
from ..common import NO_WINDOW, PLUGIN_ROOT, WikiError, home, patiently, read_json, write_json
from ..repo import Busy, file_lock
from . import server

STATE, LOG, START, ALIVE = "server.json", "server.log", "start.lock", "alive.lock"
READY_SECONDS = 20
# 初めてのときに選ぶポートの範囲。OS が自動で配る範囲と、開発用のサーバーがよく使う番号を避ける
PORTS = range(20000, 32768)
_QUIET = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}


def folder() -> Path:
    return home() / ".llm-wiki" / "browse"


def version() -> str:
    return str((read_json(PLUGIN_ROOT / ".claude-plugin" / "plugin.json") or {}).get("version") or "0")


def build() -> str:
    """プログラムと画面の中身の印。版を上げずに直したときも、古いサーバーを使い回さない。"""
    found = [p for place in ("scripts", "browse") for p in (PLUGIN_ROOT / place).rglob("*") if p.suffix in (".py", *server.KINDS)]
    digest = hashlib.sha256()
    for path in sorted([*found, PLUGIN_ROOT / "wiki.config.json"]):
        digest.update(path.name.encode() + path.read_bytes())
    return digest.hexdigest()[:16]


# ---------------------------------------------------------------------------
# 動いているサーバーを見る
# ---------------------------------------------------------------------------

def _state() -> dict | None:
    for _ in range(20):
        try:
            data = read_json(folder() / STATE)
            return data if isinstance(data, dict) and {"pid", "port", "secret", "instance"} <= data.keys() else None
        except WikiError:  # Windows では、置き換えの瞬間に読めないことがある
            time.sleep(0.02)
    return None


def _ports() -> list[int]:
    """いつものポートと、前のポート。同じポートなら、開いたままのタブ・ブックマーク・しおりが、そのまま使える。"""
    try:
        old = read_json(folder() / STATE)
    except WikiError:
        old = None
    return [p for p in map(old.get, ("usual", "port")) if isinstance(p, int)] if isinstance(old, dict) else []


def _around(secret: str) -> str:
    """取り込めるかどうかを左右する環境変数の印。鍵を含むので、そのままでは書かない。"""
    found = sorted((k, v) for k, v in os.environ.items() if k in ("GH_TOKEN", "GITHUB_TOKEN", "SSH_AUTH_SOCK", "PATH") or k.upper().endswith("_PROXY") or k.startswith("GIT_"))
    return server.sign(secret, "env", *(f"{k}={v}" for k, v in found))


def _alive() -> bool:
    """閉じたポートへの接続は、断られるまで何秒か待たされることがあるので、先にこちらを見る。"""
    try:
        with file_lock(folder() / ALIVE, -1):
            return False
    except Busy:
        return True


def _ask(state: dict, method: str, path: str, headers: dict[str, str] | None = None) -> bytes | None:
    """http.client は、環境変数のプロキシを使わない(urllib は、127.0.0.1 への要求もプロキシへ送ることがある)。"""
    link = HTTPConnection(server.HOST, state["port"], timeout=3)
    try:
        link.request(method, path, headers=headers or {})
        reply = link.getresponse()
        return reply.read(1000) if reply.status == 200 else None
    except (OSError, HTTPException):
        return None
    finally:
        link.close()


class Pong(NamedTuple):
    opened: int    # 画面が開かれた回数
    failing: bool  # wiki を読めないか、最新を取り込めない


def _ping(state: dict) -> Pong | None:
    """答えたのが、そのポートを使っている別のアプリでなく、自分のサーバーなら、その様子。"""
    nonce = secrets.token_urlsafe(16)
    sign, *rest = (_ask(state, "GET", f"/api/ping?n={nonce}") or b"").decode("latin-1").split(" ")
    return Pong(int(rest[0]), rest[1] == "1") if len(rest) == 2 and rest[0].isdigit() and server.same(sign, server.sign(state["secret"], "ping", nonce)) else None


def _gone(seconds: float) -> bool:
    end = time.monotonic() + seconds
    while _alive():
        if time.monotonic() > end:
            return False
        time.sleep(0.05)
    return True


# ---------------------------------------------------------------------------
# 起動と停止
# ---------------------------------------------------------------------------

@contextmanager
def _in_turn() -> Iterator[None]:
    try:
        with file_lock(folder() / START, READY_SECONDS + 15):
            yield
    except Busy:
        raise WikiError("ほかの起動か停止が終わらない。少し待って、もう一度動かす", state="busy") from None


def _newer(other: str) -> bool:
    def numbers(text: str) -> list[int]:
        return [int(n) for n in re.findall(r"\d+", text)[:4]]
    return numbers(other) > numbers(version())


def _usable(state: dict) -> bool:
    """動いているサーバーを、このまま使ってよいか。"""
    if not (Path(str(state.get("root"))) / "wiki.config.json").is_file():
        return False  # その版のプラグインが消えた後では、設定を読めず、正規表現でも探せない
    # 相手の方が新しければ、そのまま使う(ハーネスごとに違う版が入っていても、互いに入れ替え合わない)
    return state.get("build") == build() or _newer(str(state.get("version")))


def ensure() -> dict:
    """動いているサーバーを使えればそれを、無ければ起動して、受け付けを始めたサーバーの番地と秘密を返す。"""
    with _in_turn():
        if _alive():
            state = _state()
            pong = _ping(state) if state else None
            # サーバーは、最初に起動した道具の環境変数(期限の切れた鍵、その道具だけのプロキシ)を持ち続ける。取り込めずにいて、いまの環境が違うなら、起動し直す
            if pong and _usable(state) and not (pong.failing and state.get("env") != _around(state["secret"])):
                return state
            _stop(pong is not None)
        ports = _ports()
        write_json(folder() / STATE, {"usual": ports[0], "port": ports[-1]} if ports else {})  # 起動に失敗しても、いつものポートは忘れない
        instance = secrets.token_hex(8)
        process = _spawn(["browse", "--serve", ":".join([instance, *map(str, dict.fromkeys(ports))])])
        end, trouble = time.monotonic() + READY_SECONDS, ""
        while not trouble and time.monotonic() < end:
            state = _state()
            if state and state["instance"] == instance:
                process.returncode = 0  # 裏に残すのが正しいので、Popen に「まだ終わっていない」と言わせない
                return state
            if process.poll() is not None:
                trouble = f"閲覧のサーバーが、起動の途中で終わった(終了コード {process.returncode})"
            time.sleep(0.02)
        process.kill()
        process.wait()
        raise WikiError(f"{trouble or f'閲覧のサーバーが、{READY_SECONDS} 秒待っても受け付けを始めない'}\n{_log_tail()}".rstrip())


def stop() -> bool:
    """止めたら True。動いていなければ False。"""
    if not folder().is_dir():
        return False
    with _in_turn():
        if not _alive():
            return False
        _stop()
        return True


def _stop(answers: bool = True) -> None:
    """まず頼み、答えないときだけ、番号で止める。"""
    end, state = time.monotonic() + 5, _state()
    while state is None and _alive() and time.monotonic() < end:  # 起動した側が途中で止められ、サーバーだけが起動の途中
        time.sleep(0.05)
        state = _state()
    if not _alive():
        return
    if state is None:
        raise WikiError(f"閲覧のサーバーは動いているが、{folder() / STATE} を読めないので、止められない。少し待って、もう一度動かす")
    if answers and _ask(state, "POST", "/api/stop", {server.TICKET_HEADER: server.make_ticket(state["secret"], "stop"), "Content-Length": "0"}) is not None and _gone(5):
        return
    for how in dict.fromkeys((signal.SIGTERM, getattr(signal, "SIGKILL", signal.SIGTERM))):
        if _alive():  # 取られている間は、番号は、server.json を書いたサーバーのもの(使い回された番号の、別のプログラムではない)
            try:
                os.kill(state["pid"], how)
            except OSError:
                pass
        if _gone(3):
            return
    raise WikiError(f"動いている閲覧のサーバー(プロセスの番号 {state['pid']})を止められなかった")


def _spawn(args: list[str]) -> subprocess.Popen:
    """呼んだ道具や端末が終わっても残り、窓を出さないプロセスを起動する。

    標準入出力は、3 つとも引き継がせない(1 つでも引き継ぐと、呼んだ道具が、サーバーが終わるまで戻らない)。
    """
    exe = Path(getattr(sys, "_base_executable", None) or sys.executable)  # venv の Python で動かし続けると、Windows では、その venv を消せなくなる
    if exe.name.lower() == "pythonw.exe" and exe.with_name("python.exe").exists():
        exe = exe.with_name("python.exe")  # pythonw から git を呼ぶと、窓が出る
    command = [str(exe), "-X", "utf8", str(PLUGIN_ROOT / "scripts" / "wiki.py"), *args]
    with open(folder() / LOG, "wb") as log:
        shared = {"stdin": subprocess.DEVNULL, "stdout": log, "stderr": log, "cwd": folder()}
        if os.name != "nt":
            return subprocess.Popen(command, start_new_session=True, **shared)
        flags = NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
        try:
            return subprocess.Popen(command, creationflags=flags | subprocess.CREATE_BREAKAWAY_FROM_JOB, **shared)
        except PermissionError:  # 道具が、まとめて止めるための枠から抜けることを許していない
            return subprocess.Popen(command, creationflags=flags, **shared)


def _log_tail(lines: int = 8) -> str:
    try:
        return "\n".join((folder() / LOG).read_text(encoding="utf-8", errors="replace").splitlines()[-lines:])
    except OSError:
        return ""


# ---------------------------------------------------------------------------
# サーバーの側
# ---------------------------------------------------------------------------

def serve(asked: str) -> None:
    """`--serve <印>:<いつものポート>:<前のポート>`。終わるまで戻らない。"""
    from .wikis import Shelf
    instance, *ports = asked.split(":")
    ports = [int(p) for p in ports if p.isdigit()]
    shelf = Shelf()
    with file_lock(folder() / ALIVE, 5):
        site = _bind(ports, server.load_assets(), shelf.answer)
        usual = ports[0] if ports else site.server_port
        shelf.moved = usual if usual != site.server_port else 0
        cut = threading.Event()
        site.failing = lambda: shelf.failing() or cut.is_set()
        site.change = _changing(cut)
        site.open = lambda: _open_from(site)
        state = {"instance": instance, "version": version(), "build": build(), "root": str(PLUGIN_ROOT), "pid": os.getpid(), "port": site.server_port, "usual": usual, "secret": site.secret, "env": _around(site.secret)}
        mine = os.stat(folder() / ALIVE)

        def keep() -> None:
            """やり直すつもりで、人がフォルダごと消すことがある。起動した側が、書いた後で止められることもある。そのままだと、動いているのに、使うことも止めることもできない。"""
            try:
                if not os.path.samestat(os.stat(folder() / ALIVE), mine):
                    raise FileNotFoundError
                if (_state() or {}).get("instance") != instance:
                    write_json(folder() / STATE, state)
            except FileNotFoundError:
                site.end()  # 次に起動するサーバーからは、もう見えない
            except (OSError, WikiError):
                pass
        site.keep = keep
        write_json(folder() / STATE, state)
        try:
            site.serve_forever(poll_interval=0.2)
        finally:
            site.server_close()


def _bind(ports: list[int], assets: dict[str, tuple[bytes, str]], answer: server.Answer) -> server.Server:
    for wanted in [*ports, *random.sample(PORTS, 20)]:
        try:
            return server.Server(wanted, assets, answer)
        except OSError:
            continue
    return server.Server(0, assets, answer)


# ---------------------------------------------------------------------------
# ブラウザで開く
# ---------------------------------------------------------------------------

def elsewhere() -> str:
    """サーバーを起動しても、人のブラウザから届かない場所なら、その理由。"""
    env = os.environ
    if env.get("CLAUDE_CODE_REMOTE") == "true" or env.get("GITHUB_ACTIONS") == "true":
        return "ここはクラウドの環境の中なので、人のブラウザからは開けない。自分の PC で動かす"
    if env.get("SANDBOX_RUNTIME") and sys.platform == "linux":
        return "ここはサンドボックスの中なので、起動したサーバーは外のブラウザから見えず、コマンドの終わりと一緒に消える。人が、端末で直接動かす"
    return ""


def _wsl() -> bool:
    return sys.platform == "linux" and bool(os.environ.get("WSL_DISTRO_NAME") or os.environ.get("WSL_INTEROP"))


def _screenless() -> str:
    env = os.environ
    if env.get("BROWSER"):  # エディタのリモート接続は、手元で開くためのコマンドをここに入れる
        return ""
    if env.get("SSH_CONNECTION") or env.get("SSH_TTY"):
        return "SSH で入った先"
    return "画面の無い環境" if sys.platform not in ("win32", "darwin") and not _wsl() and not (env.get("DISPLAY") or env.get("WAYLAND_DISPLAY")) else ""


def _launch(url: str) -> bool:
    """既定のブラウザに渡す。False なら、渡せなかった。

    webbrowser を、このプロセスでは使わない。Linux では、ブラウザが道具の出力を引き継いで道具が戻らなくなり、文字だけのブラウザが選ばれると、人が閉じるまで止まる。
    """
    chosen = os.environ.get("BROWSER")
    try:
        if os.name == "nt" and not chosen:
            os.startfile(url)
            return True
        if sys.platform == "darwin" and not chosen:
            return subprocess.run(["/usr/bin/open", url], timeout=10, **_QUIET).returncode == 0
        helper = shutil.which("wslview")
        in_windows = [helper, url] if helper else ["rundll32.exe", "url.dll,FileProtocolHandler", url]
        command = in_windows if _wsl() and not chosen else [sys.executable, "-I", "-m", "webbrowser", "-t", url]  # -I が無いと、作業フォルダに置かれた webbrowser.py が動く
        subprocess.Popen(command, cwd=folder(), creationflags=NO_WINDOW, start_new_session=os.name != "nt", **_QUIET).returncode = 0
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def panel(folder_there: str = "") -> str:
    """設定の画面を、ほかのアプリの枠の中に出すための URL(開けるのは 1 回だけ)。"""
    patiently(lambda: folder().mkdir(parents=True, exist_ok=True, mode=0o700))
    state = ensure()
    return f"http://{server.HOST}:{state['port']}{server.PANEL}#ticket={server.make_ticket(state['secret'], 'open', 600)}{_about(folder_there)}"


def _about(place: str) -> str:
    """設定の画面の「プロジェクトで使う」に、初めから入れておくフォルダ。"""
    return f"&folder={quote(place, safe='')}" if place else ""


def _changing(cut: threading.Event) -> Callable[[dict], dict]:
    """設定の画面から頼まれたことを行う。wiki につながらなかったら cut を立てる(環境を直して開き直したとき、古い環境のサーバーを使い続けないように)。"""
    def change(asked: dict) -> dict:
        try:
            got = settings.handle(asked)
        except manage.Unreachable:
            cut.set()
            raise
        if asked.get("do") == "wiki" and got["problem"]:
            cut.set()
        elif asked.get("do") in ("register", "wiki"):
            cut.clear()
        return got
    return change


def _open_from(site: server.Server) -> dict:
    """枠の中の設定の画面から頼まれて、読む画面を開く。行き先は選ばせない。"""
    if _screenless() or not _launch(f"{site.origin}/#ticket={server.make_ticket(site.secret, 'open')}"):
        raise WikiError("ここからは、ブラウザを開けませんでした。AI に「wiki をブラウザで開いて」と頼んでください")
    return {}


def _opened(state: dict) -> int:
    pong = _ping(state)
    return pong.opened if pong else 0


def show(path: str, browser: bool = True, project: str = "") -> str:
    """サーバーを用意して、path(`/<wiki>/page/…`)をブラウザで開く。返すのは、人と AI に見せる文。"""
    patiently(lambda: folder().mkdir(parents=True, exist_ok=True, mode=0o700))
    state = ensure()
    before = _opened(state)
    place = f"http://{server.HOST}:{state['port']}{path}"

    def ticketed(seconds: int) -> str:
        return f"{place}#ticket={server.make_ticket(state['secret'], 'open', seconds)}{_about(project)}"

    where = _screenless()
    if where:
        return (f"{where}なので、ブラウザは開いていない。手元の端末で `ssh -L {state['port']}:{server.HOST}:{state['port']} <接続先>` を動かしたままにして、10 分以内に、手元のブラウザで次を開く(開けるのは 1 回だけ)\n"
                f"{ticketed(600)}")
    if browser and _launch(ticketed(server.TICKET_SECONDS)):
        end = time.monotonic() + 8
        while time.monotonic() < end:
            if _opened(state) > before:
                return f"ブラウザで開いた: {place}"
            time.sleep(0.1)
    return f"{'ブラウザが開いたことを確かめられなかった。開いていなければ、' if browser else ''}10 分以内に、ブラウザで次を開く(開けるのは 1 回だけ)\n{ticketed(600)}"
