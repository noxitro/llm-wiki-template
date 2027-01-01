"""ページのリポジトリの手元の写しと、git の呼び出し。

写しは作業ツリーの無い(bare の)部分的な clone で、ファイルとしては何も取り出さない。
読むのは `cat-file`、書くのは木を直接作るコミットなので、同時に動く AI どうしが相手の書きかけを踏まない。
根拠(raw/)の中身は、読まれるまで取り寄せない。
"""
from __future__ import annotations

import functools
import hashlib
import http.client
import json
import os
import re
import secrets
import shlex
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zlib
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import IO, Iterable, Iterator, NamedTuple
from urllib.parse import SplitResult, urlsplit

from .common import BUNDLE, NO_WINDOW, NOT_READ, PRIVATE, RAW, RESERVED, SLUG_RE, WikiError, home, one_line, patiently, read_json, some_of, write_json

# Windows は、名前だけで呼んだプログラムを作業フォルダからも探す。よそのリポジトリに置かれた git.exe を動かさない
os.environ.setdefault("NoDefaultCurrentDirectoryInExePath", "1")

MAIN = "refs/llm-wiki/main"
VIEW = "refs/llm-wiki/view"
# 取り寄せたばかりで、前に取り込んだ所の続きかを、まだ確かめていない先端
NEXT = "refs/llm-wiki/next"
# その wiki だけの決まり(custom.py)を置く、ページとはつながらないブランチと、手元の印
RULES_BRANCH = "rules"
RULES = "refs/llm-wiki/rules"
MIN_GIT = (2, 31)
# 手元に無い中身を、取りに行かせずに「無い」と答えさせられる版
NO_LAZY_FETCH = (2, 45)
# リモートが空で作り直されているときに、新しい先端の番号の代わりに覚える印
EMPTIED = "empty"
# 書けると分かった後、もう確かめない間
WRITABLE_SECONDS = 86400
# 送る方だけが返事をしなかった後、確かめるのを休む間(下書きを何回かに分けて渡しても、そのたびに待たないように)
UNANSWERED_SECONDS = 600
# 返事を待たされたとみなす秒数。すぐに失敗したなら、もう一度確かめても待たないので、覚えない
WAITED_SECONDS = 5
# ログインせずに読めるかを確かめるのに、待つ秒数
OPEN_SECONDS = 5
# 短い待ちに間に合わなかった後、もう待たない間
LATE_SECONDS = 120
# 木の中の、フォルダの種別の番号
FOLDER = "040000"
# git が残した鍵のファイルを、使われていないとみなすまでの秒数
LEFT_SECONDS = 10
# 書いている途中で強制終了されて残ったファイル(common.write_text)とみなすまでの秒数。書くのは一瞬なので、これより古いものは、もうだれも使っていない
HALF_SECONDS = 60
# 外から受け継ぐと、git が別の場所を見てしまう環境変数
_GIT_ENV = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_COMMON_DIR", "GIT_NAMESPACE", "GIT_PREFIX", "GIT_CEILING_DIRECTORIES")

# その人の git の設定に左右されないように、いつも渡すもの。文字の符号と、clone したときの相手の名前(origin のほかにしている人がいる)
_GIT_SETTINGS = ("protocol.ext.allow=never", "core.quotepath=off", "i18n.commitEncoding=UTF-8", "i18n.logOutputEncoding=UTF-8", "clone.defaultRemoteName=origin")
# Git Bash が SSH_ASKPASS に入れる、入力の窓を出すプログラム
_WINDOW_RE = re.compile(r"(?:^|[\\/])git-(?:gui--)?askpass(?:\.exe)?$", re.IGNORECASE)
# 頼んだ番号のものが、手元の写しの中で壊れている(その番号のものがあるので、取り寄せても置けない・途中で切れている)
_BROKEN_RE = re.compile("cannot read existing object|unable to stream")
# 書く権限が無いか、ログインしていないと、はっきり分かる返事
_DENIED_RE = re.compile(r"Permission to \S+ denied|Permission denied \(|marked as read only|[Ww]rite access to \S+ not granted|repository was archived|returned error: 40[13]\b|Authentication failed|could not read (?:Username|Password)")
# 資格情報をだれからも受け取れなかったときの返事
_NO_LOGIN_RE = re.compile("could not read (?:Username|Password)")
# GIT_CONFIG_PARAMETERS に並んだ設定の 1 つ('名前=値' か '名前'='値')
_GIVEN_RE = re.compile(r"(?:'[^']*'|\\.|=)+")


class GitError(WikiError):
    def __init__(self, args: tuple[str, ...], code: int, stderr: str) -> None:
        self.code = code
        self.stderr = stderr.strip() or _silent(code)
        name = next((a for a in args if not a.startswith("-") and "=" not in a), args[0])  # `--git-dir=…` などの前置きでなく、頼んだ操作
        super().__init__(f"git {name} が失敗した: {_tail(self.stderr)}", state="git_error")


class Done(NamedTuple):
    code: int
    stdout: bytes
    stderr: bytes

    def text(self) -> str:
        return self.stdout.decode("utf-8", "replace").strip()

    def error(self) -> str:
        return self.stderr.decode("utf-8", "replace").strip()

    def why(self) -> str:
        """失敗した理由。人に見せる。"""
        return _tail(self.error()) or _silent(self.code)


def run_git(args: Iterable[str], cwd: Path | None = None, data: bytes | None = None, env: dict[str, str] | None = None,
            timeout: float = 60, check: bool = True) -> Done:
    """git を動かす。出力はパイプでなく一時ファイルに受ける。

    パイプだと、時間切れで git を止めても、孫の git-remote-https がパイプを握ったまま残り、いつまでも戻らない。
    """
    args = tuple(args)
    full = {k: v for k, v in os.environ.items() if k not in _GIT_ENV}
    # 資格情報の入力を待って止まらない。git の文面は英語にそろえる
    full.update({"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never", "LC_ALL": "C", "LANGUAGE": "C"})
    full.setdefault("GIT_SSH_COMMAND", "ssh -oBatchMode=yes")
    # その人が決めたもの(GIT_ASKPASS・core.askPass・SSH_ASKPASS)は、鍵を返すプログラムかもしれないので、替えない
    if _WINDOW_RE.search(full.get("SSH_ASKPASS", "")):
        full["SSH_ASKPASS"] = ""
    full.update(env or {})
    done = _run(args, cwd, data, full, timeout)
    if done.code and _NO_LOGIN_RE.search(done.error()) and (own := _own_login(full)):
        app, done = done, _run(args, cwd, data, own, timeout)
        if done.code and _NO_LOGIN_RE.search(done.error()):  # どちらからも受け取れなかった。アプリの側が言った理由も、最後の行の前に残す
            said, lines = [ln for ln in app.stderr.splitlines() if not ln.startswith(b"fatal:")], done.stderr.splitlines()
            done = done._replace(stderr=b"\n".join([*lines[:-1], *said[-1:], *lines[-1:]]))
    if check and done.code:
        raise GitError(args, done.code, done.error())
    return done


def _own_login(env: dict[str, str]) -> dict[str, str] | None:
    """Copilot のアプリが替えた資格情報の渡し方を、その人がいつも使うものに戻した環境変数。替えられていなければ None。

    アプリは、会話に結び付いたアカウントとリポジトリの分しか答えないことがあり、アプリを起動し直した後は、前に起動したサーバーには答えない。
    外すのは、アプリが足した 2 つ(同じ名前の、前のものを全部消す空の指定と、copilot)が、その名前の最後にあるときの、その 2 つだけ。
    ほかの道具が替えたものは、わざと止めていることがあるので、残す。
    """
    given = _GIVEN_RE.findall(env.get("GIT_CONFIG_PARAMETERS", ""))
    helpers: dict[str, list[tuple[int, str]]] = {}
    for i, one in enumerate(given):
        name, _, value = one.replace("'", "").partition("=")
        if re.fullmatch(r"credential\.(?:.*\.)?helper", name, re.IGNORECASE):
            helpers.setdefault(name.lower(), []).append((i, value))
    added = {i for found in helpers.values() if [v for _, v in found[-2:]] == ["", "copilot"] for i, _ in found[-2:]}
    if not added:
        return None
    # GH_TOKEN もアプリが入れたもの。残すと、gh は、その人がログインしたアカウントより、こちらを使う
    return {**{k: v for k, v in env.items() if k != "GH_TOKEN"}, "GIT_CONFIG_PARAMETERS": " ".join(one for i, one in enumerate(given) if i not in added)}


def _run(args: tuple[str, ...], cwd: Path | None, data: bytes | None, env: dict[str, str], timeout: float) -> Done:
    command = ["git", *(a for setting in _GIT_SETTINGS for a in ("-c", setting)), *args]
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err, tempfile.TemporaryFile() as source:
        if data:
            source.write(data)
            source.seek(0)
        try:
            process = subprocess.Popen(command, cwd=cwd, env=env, stdin=source, stdout=out, stderr=err, start_new_session=os.name != "nt", creationflags=NO_WINDOW)
        except FileNotFoundError as e:
            raise WikiError("git が見つからない。git を入れてから、もう一度実行する") from e
        try:
            code = process.wait(timeout)
        except BaseException as e:
            _stop(process)
            if isinstance(e, subprocess.TimeoutExpired):
                raise GitError(args, -1, f"{int(timeout)} 秒待っても終わらなかった") from e
            raise
        return Done(code, _all(out), _all(err))


@functools.cache
def ssh_env(url: str, git_dir: Path | None = None) -> dict[str, str]:
    """その人が git に使わせている ssh(core.sshCommand か GIT_SSH)があれば、それを使わせる環境変数。

    run_git が渡す GIT_SSH_COMMAND は、どちらよりも優先されてしまう。https の URL でも、git の設定で ssh に読み替えている人がいる。
    """
    if os.environ.get("GIT_SSH_COMMAND"):
        return {}
    # 今いるプロジェクトの設定は見ない。写しがまだ無くても、相手の URL ごとに分けた設定(includeIf)が効くように、URL を渡す
    where = [f"--git-dir={git_dir}"] if git_dir else []
    own = run_git([*where, "-c", f"remote.origin.url={url}", "config", "--get", "core.sshCommand"], cwd=Path(tempfile.gettempdir()), check=False).text()
    own = own or (shlex.quote(os.environ["GIT_SSH"]) if os.environ.get("GIT_SSH") else "")
    if not own:
        return {}
    try:
        program = shlex.split(own)[0]
    except (ValueError, IndexError):
        program = ""
    # 鍵の合い言葉などを聞いて止まらないようにする。plink などには、この引数が無い
    return {"GIT_SSH_COMMAND": own + (" -oBatchMode=yes" if re.search(r"(?:^|[\\/])ssh(?:\.exe)?$", program, re.IGNORECASE) else "")}


def _all(file: IO[bytes]) -> bytes:
    file.seek(0)
    return file.read()


def _stop(process: subprocess.Popen) -> None:
    """自分が起動した git を、子孫ごと止める。"""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20, creationflags=NO_WINDOW)
        else:
            os.killpg(process.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        process.kill()
        process.wait(10)
    except (OSError, subprocess.SubprocessError):
        pass


# ---------------------------------------------------------------------------
# URL
# ---------------------------------------------------------------------------

_SCP_RE = re.compile(r"^(?:[A-Za-z0-9_.-]+@)?([A-Za-z0-9.-]+):(?!/)([^\s]+)$")


def _bad_url(url: str) -> WikiError:
    return WikiError(f"wiki の URL として使えない: {url[:200]!r}", state="bad_url")


def _split(url: str) -> tuple[SplitResult, int | None]:
    """URL の部分と、ポートの番号。"""
    try:
        parts = urlsplit(url)
        return parts, parts.port
    except ValueError as e:  # 閉じていない [ や、数でないポート
        raise _bad_url(url) from e


def check_url(url: str, trusted: bool = False) -> str:
    """URL の形を確かめて返す。

    trusted でない(プロジェクトのファイルに書いてあるだけの)URL は、https と ssh だけを認める。
    """
    url = (url or "").strip()
    if not url or url.startswith("-") or "::" in url or " " in url or not url.isprintable():
        raise _bad_url(url)
    if "://" in url:
        parts, _ = _split(url)
        if parts.password or (parts.username and parts.scheme in ("http", "https")):
            raise WikiError("wiki の URL に、ユーザー名やパスワードを入れない", state="bad_url")
        if parts.scheme in ("https", "ssh") and parts.hostname and not parts.hostname.startswith("-"):
            return url
        if trusted and parts.scheme in ("file", "http"):
            return url
    elif _SCP_RE.match(url) and not re.match(r"^[A-Za-z]:", url):
        return url
    elif trusted and Path(url).is_absolute():
        return url
    raise WikiError(f"wiki の URL は、https か ssh の形で書く: {url}", state="bad_url")


def wiki_key(url: str) -> str:
    """同じリポジトリを指す URL を、同じ文字列にする(`github.com/acme/team-wiki`)。"""
    url = url.strip()
    if "://" in url:
        try:
            parts, number = _split(url)
        except WikiError:  # 使えるかは check_url が見る
            return url.lower()
        host = (parts.hostname or "").lower()
        port = f":{number}" if number and number not in (22, 80, 443) else ""
        path = parts.path
        text = f"{host}{port}/{path.strip('/')}"
    else:
        m = _SCP_RE.match(url)
        text = f"{m.group(1).lower()}/{m.group(2).strip('/')}" if m and not re.match(r"^[A-Za-z]:", url) else url.replace("\\", "/").strip("/")
    if text.endswith(".git"):
        text = text[:-4]
    return text.lower()


def _https(url: str) -> str:
    """同じリポジトリを、ログインせずに開くときの URL。分からなければ空。"""
    if "://" in url:
        parts, port = _split(url)
        if parts.scheme in ("http", "https"):
            return parts._replace(netloc=parts.netloc.rpartition("@")[2]).geturl().rstrip("/")  # 名前や鍵が入っていると、そこまでが相手の名前だと思われる
        return f"https://{parts.hostname}/{parts.path.strip('/')}" if parts.scheme == "ssh" and parts.hostname else ""
    m = _SCP_RE.match(url)
    return f"https://{m[1]}/{m[2].strip('/')}" if m and not re.match(r"^[A-Za-z]:", url) else ""


def open_to_all(url: str) -> bool | None:
    """ログインしなくても読めるリポジトリか。確かめられなければ None。

    git は、その人のログインの情報を使ってしまうので、使わない。結果は後から変わるので、覚えておかない。
    """
    place = _https(url)
    if not place:
        return None
    try:
        with urllib.request.urlopen(urllib.request.Request(f"{place}/info/refs?service=git-upload-pack", headers={"User-Agent": "git/llm-wiki"}), timeout=OPEN_SECONDS) as answer:
            return True if answer.status == 200 and answer.headers.get_content_type() == "application/x-git-upload-pack-advertisement" else None  # ログインの画面が返ることもある
    except urllib.error.HTTPError as e:
        e.close()
        return False if e.code in (401, 404) else None
    except (OSError, ValueError, http.client.HTTPException):
        return None


# ---------------------------------------------------------------------------
# 手元の順番待ち
# ---------------------------------------------------------------------------

class Busy(WikiError):
    def __init__(self) -> None:
        super().__init__("この PC で、ほかの AI が同じ wiki を書いていて、順番が来なかった。少し待ってから、同じコマンドをもう一度実行する", state="busy")


class Unreadable(WikiError):
    """ファイルはあるのに、中身が手元に無く、取り寄せることもできない。無いファイルと取り違えない。"""

    def __init__(self, paths: Iterable[str], why: str = "") -> None:
        """why は、そのために分からないこと。"""
        super().__init__(f"{why}{some_of(paths)} の{NOT_READ}。つながるときに、もう一度行う", state="errors")


def _try_lock(fd: int) -> bool:
    try:
        if os.name == "nt":
            import msvcrt
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _unlock(fd: int) -> None:
    if os.name == "nt":
        import msvcrt
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(fd, fcntl.LOCK_UN)


@contextmanager
def file_lock(path: Path, timeout: float) -> Iterator[None]:
    """OS のファイルロック。持っているプロセスが落ちれば、OS が外す。"""
    path.parent.mkdir(mode=PRIVATE, parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
    deadline = time.monotonic() + timeout
    try:
        while not _try_lock(fd):
            if time.monotonic() > deadline:
                raise Busy()
            time.sleep(0.1)
        try:
            yield
        finally:
            _unlock(fd)
    finally:
        os.close(fd)


# ---------------------------------------------------------------------------
# 木(ある時点の、ファイルの一覧と中身)
# ---------------------------------------------------------------------------

class Tree:
    """コミットの中身に、まだコミットしていない変更を重ねたもの。"""

    def __init__(self, repo: "Repo", commit: str | None, oids: dict[str, str] | None = None) -> None:
        self.repo = repo
        self.commit = commit
        self.oids: dict[str, str] = oids if oids is not None else repo.list_tree(commit) if commit else {}
        self.changes: dict[str, bytes | None] = {}

    def fork(self) -> "Tree":
        """同じ時点から、別の変更を試すための写し。"""
        copy = Tree(self.repo, self.commit, self.oids)
        copy.changes = dict(self.changes)
        return copy

    def __contains__(self, path: str) -> bool:
        return self.changes[path] is not None if path in self.changes else path in self.oids

    def paths(self) -> list[str]:
        return sorted(p for p in {*self.oids, *self.changes} if p in self)

    def pages(self) -> list[str]:
        """根拠と予約ファイルを除いた .md。"""
        return [p for p in self.paths() if is_page(p)]

    def scopes(self) -> list[str]:
        """`wiki/` の下のフォルダ(根拠の raw と、scope の名前にならないものを除く)。"""
        names = {p.split("/")[1] for p in self.paths() if p.startswith(BUNDLE + "/") and p.count("/") >= 2}
        return sorted(n for n in names if n != RAW and SLUG_RE.match(n))

    def read(self, path: str) -> str | None:
        return self.read_many([path]).get(path)

    def read_many(self, paths: Iterable[str], wait: float | None = None) -> dict[str, str]:
        """まとめて読む。中身が手元に無ければ、1 回の通信で取り寄せる。取り寄せられなかったものは、結果に入らない。wait を渡すと、その秒数までしか待たない(0 なら、手元の分だけ)。"""
        wanted = [p for p in paths if p in self]
        oids = [self.oids[p] for p in wanted if p not in self.changes]
        if wait is not None:
            blobs = self.repo.read_soon(self.commit, oids, wait)
        else:
            if self.commit:
                self.repo.prefetch(self.commit, oids)
            blobs = self.repo.read_blobs(oids)
        found = ((p, self.changes[p] if p in self.changes else blobs.get(self.oids[p])) for p in wanted)
        return {p: decode(data) for p, data in found if data is not None}

    def read_all(self, paths: Iterable[str], why: str = "") -> dict[str, str]:
        """まとめて読む。あるのに取り寄せられないものがあれば、読めた分だけで進まずに止まる。"""
        wanted = [p for p in paths if p in self]
        found = self.read_many(wanted)
        if len(found) < len(set(wanted)):
            raise Unreadable((p for p in wanted if p not in found), why)
        return found

    def write(self, path: str, text: str) -> None:
        self.changes[path] = text.encode("utf-8")

    def remove(self, path: str) -> None:
        self.changes[path] = None

    def save(self, message: str, author: tuple[str, str], at: str = "") -> bool:
        """変更をコミットにして、その上に進む。何も変わっていなければ False。at は、コミットの日時(空なら今)。"""
        oids = self.repo.write_blobs(self.changes)
        changed = {p: oid for p, oid in oids.items() if self.oids.get(p) != oid}
        self.changes = {}
        if not changed:
            return False
        self.commit = self.repo.commit(self.commit, changed, message, author, at)
        self.oids = {**self.oids, **{p: oid for p, oid in changed.items() if oid}}
        for path in (p for p, oid in changed.items() if not oid):
            self.oids.pop(path, None)
        return True


def decode(data: bytes) -> str:
    return data.decode("utf-8", "replace").replace("\r\n", "\n")


def _blobs(data: bytes, wanted: list[str]) -> tuple[dict[str, bytes], list[str]]:
    """`cat-file --batch` の出力から、読めた中身と、出力が途中で終わっていて、あるかどうかも分からないもの。"""
    out: dict[str, bytes] = {}
    pos = 0
    for i, oid in enumerate(wanted):
        end = data.find(b"\n", pos)
        if end < 0:
            return out, wanted[i:]
        head = data[pos:end].split(b" ")
        pos = end + 1
        if len(head) == 3 and head[1] in (b"blob", b"tree", b"commit", b"tag") and head[2].isdigit():
            size = int(head[2])
            if pos + size > len(data):
                return out, wanted[i:]
            if head[1] == b"blob":
                out[oid] = data[pos:pos + size]
            pos += size + 1
    return out, []


def is_page(path: str) -> bool:
    if not path.startswith(BUNDLE + "/") or not path.endswith(".md") or not path.isprintable():
        return False
    parts = path.split("/")
    return parts[1] != RAW and parts[-1] not in RESERVED and not any(p.startswith(".") for p in parts)


# ---------------------------------------------------------------------------
# 写し
# ---------------------------------------------------------------------------

def _place(key: str) -> Path:
    """写しの置き場所。

    名前の印は、長くする。短いと、見知らぬプロジェクトの URL を、登録してある wiki と同じ場所になるように選べてしまう。
    """
    name = (re.sub(r"[^A-Za-z0-9._-]", "-", key.rsplit("/", 1)[-1]) or "wiki")[:40]
    place = home() / ".llm-wiki" / f"{name}-{hashlib.sha256(key.encode()).hexdigest()[:16]}"
    if _owner(place) not in ("", key):
        raise WikiError(f"{place} に、別の wiki の写しがある。人に伝える")
    return place


def left_urls() -> list[str]:
    """登録を外した後も、この PC に、写しか、まだ公開していない分が残っている wiki の URL。読むために開いただけのものは入らない。"""
    found = []
    for file in sorted((home() / ".llm-wiki").glob("*/state.json")):
        with suppress(WikiError, ValueError):  # 読めないものは、数えない
            state = read_json(file)
            url = state.get("url") if isinstance(state, dict) and state.get("left") else None
            if isinstance(url, str) and url and _place(wiki_key(url)) == file.parent:
                found.append(url)
    return found


def _owner(place: Path) -> str:
    """その場所にあるのが、どの wiki の写しか。無いか、まだ書いていなければ空。"""
    found: list[bytes] = []
    with suppress(FileNotFoundError):  # ほかのプロセスが書き換えている間は、少し待って読み直す
        patiently(lambda: found.append((place / "state.json").read_bytes()))
    try:
        url = json.loads(found[0]).get("url") if found else ""
        return wiki_key(url) if isinstance(url, str) and url else ""
    except (AttributeError, ValueError):
        return ""


class Repo:
    def __init__(self, url: str) -> None:
        self.url = url
        self.key = wiki_key(url)
        self.dir = _place(self.key)
        self.git_dir = self.dir / "repo.git"
        self.state_file = self.dir / "state.json"
        self.outbox = self.dir / "outbox"
        self._holder = 0  # ロックを持っているスレッド
        self._torn: bool | None = None  # まだ見ていない
        self._stall = threading.local()

    # -- 手元の状態

    @property
    def stalled(self) -> bool:
        """取り寄せが時間切れになったか。このコマンドが終わるまで、手元の分だけを読む(取り寄せるたびに、同じだけ待つことになる)。

        スレッドごとに覚える(閲覧の画面では、1 つの写しを、同時に来た求めが使う。1 件の時間切れで、ほかの分まで読めないと答えない)。
        """
        return getattr(self._stall, "on", False)

    @stalled.setter
    def stalled(self, on: bool) -> None:
        self._stall.on = on

    @contextmanager
    def lock(self, timeout: float = 90) -> Iterator[None]:
        """この PC で、この wiki を取り込む・書くのは 1 つずつ。同じ処理の中で重ねて取ってもよい。"""
        if self._holder == threading.get_ident():
            yield
            return
        if self._torn:
            self._torn = None  # 待つ間に、別のセッションが写しを作り直すかもしれない。順番が来ても来なくても、見直す
        with file_lock(self.dir / "lock", timeout):
            self._holder = threading.get_ident()
            try:
                self._sweep()
                yield
            finally:
                self._holder = 0

    def _sweep(self) -> None:
        """書いている途中で強制終了されて残ったファイルを消す。下書きの文章も入っているので、取り消した後まで残さない。"""
        for folder in (self.dir, self.outbox, self.dir / "drafts"):
            for left in folder.glob("*.json.*.tmp"):
                with suppress(OSError):  # 消せなければ、次のときに消す
                    if abs(time.time() - left.stat().st_mtime) > HALF_SECONDS:
                        left.unlink()

    def state(self) -> dict:
        try:
            data = read_json(self.state_file)
        except WikiError:
            data = None
        return data if isinstance(data, dict) else {}

    def update_state(self, **values: object) -> None:
        write_json(self.state_file, {**self.state(), **values})

    # -- git

    def git(self, *args: str, data: bytes | None = None, env: dict[str, str] | None = None, timeout: float = 60, check: bool = True) -> Done:
        return run_git([f"--git-dir={self.git_dir}", *args], cwd=self.dir, data=data, env={**ssh_env(self.url, self.git_dir), **(env or {})}, timeout=timeout, check=check)

    def exists(self) -> bool:
        return (self.git_dir / "HEAD").is_file()

    def ensure_clone(self) -> None:
        """写しが無ければ作る。途中で落ちても、作りかけを写しと取り違えない。"""
        if self.exists():
            return
        with self.lock(timeout=600):
            if not self.exists():
                self._clone()

    def _clone(self, agreed: str | None = None) -> None:
        """写しを作る。今の写しがあれば、新しい方ができてから入れ替える(途中で通信が切れても、今の写しで読める)。

        前に取り込んだ所の続きでなければ、入れ替えずに止まる(rewritten)。agreed は、人が見て認めた新しい先端(空で作り直されたなら空)。それと同じときだけ、続きでなくても入れ替える。
        """
        check_git_version()
        # 相手が返事をしないと、写しを作るのは何分も待つ。先に、短く確かめる
        listed = run_git(["ls-remote", "--", self.url, "HEAD", "refs/heads/*"], cwd=self.dir, env=ssh_env(self.url), timeout=30).text()
        last = self.last()
        if agreed is None and self.rewritten() and self.rewritten() == (head_tip(listed) or EMPTIED):  # 前に比べたものと同じ。もう一度、全部を取り寄せない
            raise WikiError(REWRITTEN, state="rewritten")
        for left in self.dir.glob("clone-*"):
            shutil.rmtree(left, onerror=_force_remove)
        tmp = self.dir / f"clone-{secrets.token_hex(4)}"
        tmp.mkdir(mode=PRIVATE)  # この中で作った写しは、外へ移した後も、ここから引き継いだ許可のまま
        try:
            fresh, old = tmp / "repo.git", tmp / "old.git"
            run_git(["clone", "--quiet", "--bare", "--filter=blob:none", "--single-branch", "--no-tags", "--", self.url, str(fresh)], cwd=tmp, env=ssh_env(self.url), timeout=600)
            branch = run_git([f"--git-dir={fresh}", "symbolic-ref", "--short", "HEAD"], cwd=tmp).text()
            if branch == RULES_BRANCH:
                raise WikiError(RULES_IS_DEFAULT, state="git_error")
            tip = run_git([f"--git-dir={fresh}", "rev-parse", "--verify", "--quiet", "HEAD^{commit}"], cwd=tmp, check=False).text()
            if not tip and last and _others(listed):
                raise WikiError(NO_DEFAULT, state="git_error")
            if tip != agreed if agreed is not None else last and not (tip and _continues(fresh, last, tip)):
                raise WikiError(self._halt(tip), state="rewritten")
            if tip:
                run_git([f"--git-dir={fresh}", "update-ref", MAIN, tip], cwd=tmp)
            if self.git_dir.exists():
                _rename(self.git_dir, old)
            try:
                _rename(fresh, self.git_dir)
            except OSError:
                if old.exists():
                    _rename(old, self.git_dir)
                raise
            self._torn = None
            # 先端が無くても、空とは決めない(既定ブランチの指す先が無いだけのことがある)。空かどうかは、sync が確かめる
            self.update_state(branch=branch, fetched=time.time(), empty=False, view="", url=self.url, main=tip, rewritten="")
            if self._sync_rules(_rules_tip(listed)):
                self.update_state(fetched=0)  # 次のコマンドが、間を空けずに、もう一度取り寄せる
        finally:
            shutil.rmtree(tmp, onerror=_force_remove)

    @property
    def branch(self) -> str:
        """既定ブランチの名前(最後に確かめた時のもの)。"""
        return self.state().get("branch") or self.git("symbolic-ref", "--short", "HEAD").text()

    def torn(self) -> bool:
        """pack が、電源断などで壊れている。

        git は、壊れた pack の中のものを読むと、同じものの取り寄せを繰り返して、戻らないことがある(2.43 と 2.53 で実測)。git に読ませる前に見る。
        """
        if self._torn is None:
            with suppress(OSError):  # Python 3.11 までは、探している間に別のセッションが写しを入れ替えると、エラーになる
                self._torn = any(map(_torn, (self.git_dir / "objects/pack").glob("pack-*.idx")))
        return bool(self._torn)

    def _at(self, name: str) -> str:
        """印(ref)の指すコミット。無ければ空。

        git が 0 と 1 のほかを返すのは、無いのではなく、見られなかったとき(別のセッションが写しを入れ替える一瞬、PC のメモリ不足など)。
        「まだ空」「そのページは無い」と取り違えないように、少し待って、もう一度だけ見る。
        """
        if self.torn():
            return ""
        for wait in (0, 0.3):
            time.sleep(wait)
            done = self.git("rev-parse", "--verify", "--quiet", name + "^{commit}", check=False)
            if done.code in (0, 1):
                break
        return done.text()

    def tip(self) -> str | None:
        """既定ブランチの、手元で分かっている先端。まだ何も無いリポジトリなら None。"""
        return self._at(MAIN) or None

    def last(self) -> str:
        """最後に取り込んだか、出した先端。写しの外に覚えておくので、写しが壊れても、作り直しても、新しい先端と比べられる。"""
        return self.state().get("main") or (self.tip() if self.exists() else "") or ""

    def rewritten(self) -> str:
        """main の履歴が書き直されていて、取り込まずに止まっているなら、リモートで見た新しい先端(空で作り直されていれば EMPTIED)。ふだんは空。"""
        return self.state().get("rewritten") or ""

    def _halt(self, there: str) -> str:
        """前に取り込んだ所の続きでない先端(there。空なら、リモートが空)を見た。取り込まずに、人が確かめるのを待つ。"""
        self.update_state(rewritten=there or EMPTIED)
        return REWRITTEN

    def follow(self, shown: str) -> str | None:
        """人が見て認めた新しい履歴(shown は、見せた時の rewritten)に合わせる(ロックの中で呼ぶ)。できなければ理由。

        印を動かすだけにせず、写しを作り直す(消したくて書き直したものを、この PC の写しにも残さない)。
        """
        problem = self._sync()
        if problem == REWRITTEN and self.rewritten() == shown:
            problem = self._remake("" if shown == EMPTIED else shown)
            for left in self.dir.glob("search-*") if not problem else ():  # 前の文章が入っている索引。次に探すときに作り直す
                with suppress(OSError):
                    left.unlink()
        if problem == REWRITTEN:
            raise WikiError("見せた後に、リモートの履歴がまた変わった。何も変えていない。もう一度、中身を見て決めてもらう", state="conflict")
        return problem

    def unsure(self) -> bool:
        """先端が読めなくても、wiki がまだ空だとは言えない。最後の取り込みに失敗しているか、手元の写しが壊れている。"""
        state = self.state()
        return bool(state.get("unsynced") or not state.get("empty"))

    def view(self) -> str | None:
        """読む位置。まだ公開していない書き込みがあれば、それを重ねたもの。"""
        layered = any(self.outbox.glob("*.json"))
        return (self._at(VIEW) if layered else "") or self.tip()

    def set_view(self, commit: str | None) -> None:
        """ロックの中で呼ぶ。"""
        if commit:
            self._set_ref(VIEW, commit)
        else:
            self.git("update-ref", "-d", VIEW, check=False)  # 消せなくても、重ねる分が無い間は読まない

    def _set_ref(self, name: str, commit: str) -> None:
        """git が途中で落ちると、鍵のファイル(.lock)が残り、いつまでも書き換えられない。

        呼ぶのはロックの中なので、古い鍵は残りもの。新しいものは、裏で動く git の片付け(gc)が今使っているかもしれないので、消さない。
        電源断で印の中身が壊れたときも、git は書き換えない。読めない印は、消してから書く。
        """
        if self.git("update-ref", name, commit, check=False).code:
            left = self.git_dir / f"{name}.lock"
            with suppress(OSError):
                if abs(time.time() - left.stat().st_mtime) > LEFT_SECONDS:
                    left.unlink()
            if self.git("rev-parse", "--verify", "--quiet", name, check=False).code:
                with suppress(OSError):
                    (self.git_dir / name).unlink()
            self.git("update-ref", name, commit)

    def sync(self, shared: bool = True) -> str | None:
        """最新を取り込む(ロックの中で呼ぶ)。取り込めなければ理由を返す(手元にある分で続けられる)。

        shared が False なら、取り込めなかったことを、ほかのセッションが見る印に残さない。
        """
        problem = self._sync()
        if not problem and not self.state().get("fetched") and not self.tip():  # 作り直しただけでは、wiki が空なのかがまだ分からない
            problem = self._sync()
        if problem and shared:
            self.update_state(unsynced=True)
        return problem

    def _sync(self) -> str | None:
        if self.torn():
            return self._remake()
        if self.state().get("url") != self.url:  # 写しを作った後で、登録した URL が変わった(https から ssh へ、など)
            if self.git("remote", "set-url", "origin", self.url, check=False).code:  # 写しの設定が壊れているか、途中で止まった git の鍵が残っている
                return self._remake()
            self.update_state(url=self.url)
        try:
            listed = self.git("ls-remote", "--symref", "origin", "HEAD", "refs/heads/*", timeout=30, check=False)
            if listed.code:
                return self._remake() if self._unusable() else listed.why()
        except GitError as e:
            return e.stderr
        text = listed.text()
        branch = re.search(r"^ref: refs/heads/(\S+)\s+HEAD$", text, re.MULTILINE)
        tip = head_tip(text)
        if branch and branch.group(1) == RULES_BRANCH:  # 決まりを、ページだと思って読まない。ページを、決まりのブランチに書かない
            return RULES_IS_DEFAULT
        rules_problem = self._sync_rules(_rules_tip(text))  # 先に合わせる。ページの方が止まっていても、決まりは新しくなる
        problem = self._sync_main(tip, _others(text))
        if problem:
            return problem
        seen = {"rewritten": "", "main": self.state().get("main") or self.tip() or "", **({"branch": branch.group(1)} if branch else {})}  # 名前は、取り込めた後に替える。止まっている間に、つながりの無いブランチへ出さない
        if any((self.state().get(k) or "") != v for k, v in seen.items()):
            self.update_state(**seen)
        if rules_problem:
            return rules_problem
        self.update_state(fetched=time.time(), empty=not tip, unsynced=False)
        return None

    def _has(self, commit: str) -> bool:
        """そのコミットが、手元にあるか。取り寄せない。"""
        return not self.git("cat-file", "-e", commit + "^{commit}", env={"GIT_NO_LAZY_FETCH": "1"}, check=False).code

    def _sync_main(self, tip: str, others: bool) -> str | None:
        """ページのブランチを、リモートの先端(tip。無ければ空)に進める。others は、ほかのブランチがあるか。前に取り込んだ所の続きでなければ、進めずに理由を返す。"""
        if not tip and others:
            return NO_DEFAULT
        if self.rewritten() and self.rewritten() == (tip or EMPTIED) and (not tip or self._has(tip)):  # 前に比べたものと同じ。手元に無ければ、何が無くなるかを見せられるように、取り寄せ直す
            return REWRITTEN
        last = self.last()
        if tip:
            return self._fetch(last) if tip != self.tip() or tip != last else None
        if last:
            return self._halt("")
        # 先端が無くて写しの HEAD が壊れていても、git は相手に聞けるので、ここまで来る。直さないと、最初の中身を書けない
        return self._remake() if self.git("rev-parse", "--git-dir", check=False).code else None

    def _sync_rules(self, there: str) -> str | None:
        """決まりのブランチを、リモートの先端(there。無ければ空)に合わせる(ロックの中で呼ぶ)。できなければ理由。

        リモートで見た番号を先に残すので、取り寄せられなくても、「無い」と取り違えない(rules_tip)。
        """
        if self.state().get("rules") != there:
            self.update_state(rules=there)
        here = self._at(RULES)
        if here == there:
            return None
        if not there:
            self.git("update-ref", "-d", RULES, check=False)  # 消せなくても、上に「無い」と残したので、読まない
            return None
        if not here:
            with suppress(OSError):  # 壊れた印が残っていると、中身を一緒に取り寄せる fetch が失敗する
                (self.git_dir / RULES).unlink()
        try:
            # 小さいので、中身も一緒に取り寄せる(この後でつながらなくなっても使える)。印は後から書くので、履歴が書き直されていても追いつく
            done = self.git("fetch", "--quiet", "--no-filter", "--no-tags", "--no-write-fetch-head", "origin", f"refs/heads/{RULES_BRANCH}", timeout=60, check=False)
            if done.code:
                problem = f"`{RULES_BRANCH}` ブランチを取り込めない: {done.why()}"
                # 小さいので pack にならず、電源断で空のファイルが残ることがある。git は、同じ番号のものを置き直さないので、待っていても直らない
                if any(self._broken(f.parent.name + f.name) for f in (self.git_dir / "objects").glob("[0-9a-f][0-9a-f]/*")):
                    return self._remake() or (None if self._rules_match() else problem)
                return problem
            self._set_ref(RULES, there)
        except GitError as e:
            return f"`{RULES_BRANCH}` ブランチを取り込めない: {e.stderr}"
        return None

    def rules_tip(self) -> str | None:
        """決まりのブランチの、手元で分かっている先端。リモートに無ければ None。あるはずのものが手元に無いか、あるかどうかも分からなければ Unreadable。"""
        if not self._rules_match():
            with suppress(Busy), self.lock():  # 別のセッションが、番号を見た後で、取り寄せている途中かもしれない。終わるのを待つ
                pass
            if not self._rules_match():
                raise Unreadable([f"`{RULES_BRANCH}` ブランチ"])
        return self.state().get("rules") or None

    def _rules_match(self) -> bool:
        """決まりのブランチの手元の印が、リモートで最後に見た番号と同じか(どちらにも無いなら、同じ)。"""
        there = self.state().get("rules")
        return there == "" or bool(there) and self._at(RULES) == there

    def _unusable(self) -> bool:
        """電源断などで、写しの設定か印(ref)の一覧が壊れている。つながっていても git が相手に聞けず、待っていても直らない。"""
        return self.git("config", "--get", "remote.origin.url", check=False).text() != self.url or bool(self.git("for-each-ref", "--format=%(refname)", check=False).code)

    def _remake(self, agreed: str | None = None) -> str | None:
        """手元の写しを、リモートから作り直す(ロックの中で呼ぶ)。未公開の分は outbox にあるので、無くならない。できなければ理由。agreed は _clone と同じ。"""
        try:
            self._clone(agreed)
        except (OSError, WikiError) as e:
            return str(e) or type(e).__name__
        ssh_env.cache_clear()  # 壊れた設定からは、その人が決めた ssh を読めていない
        # 未公開の分を重ねたコミットは、手元だけのものなので無くなった。次のコマンドが、すぐに重ね直す。出すのを休んでいる間なら、その残りは変えない
        self.update_state(fetched=0, unsynced=False)
        return None

    def _fetch(self, last: str) -> str | None:
        """新しい先端を取り寄せ、前に取り込んだ所(last)の続きなら、そこへ進む。"""
        # 既定ブランチの名前が変わっても追いつけるように、名前でなく HEAD を取る。先に別の印に取り、比べてから進める
        args = ("fetch", "--quiet", "--no-tags", "--no-write-fetch-head", "origin", f"+HEAD:{NEXT}")
        try:
            done = self.git(*args, timeout=120, check=False)
            if not done.code:
                new = self._at(NEXT)
                try:
                    if not _continues(self.git_dir, last, new):
                        return self._halt(new)
                    self._set_ref(MAIN, new)
                    self.update_state(main=new)
                    return None
                except GitError:  # 手元の履歴が壊れていて、比べられないか、進められない。作り直した写しで比べる
                    return self._remake()
            if self.git("ls-remote", "origin", "HEAD", timeout=30, check=False).code:
                return done.why()
        except GitError as e:
            return e.stderr
        # つながるのに取り込めないのは、手元の写しが壊れているとき
        problem = self._remake()
        return problem and (problem if problem == REWRITTEN else _tail(done.error()) or problem)

    def unwritable(self) -> str:
        """書く権限が無いか、ログインしていないと、はっきり分かったときだけ、その返事。書けるか、分からなければ空。

        公開済みの先端を、送るまねだけする。一度書けると分かれば、しばらくは確かめない。
        """
        tip = self.tip()
        if not tip or self.writable() or self._lately("unanswered", UNANSWERED_SECONDS):
            return ""
        since = time.monotonic()
        try:
            done = self._send(["--dry-run", f"{tip}:refs/heads/{self.branch}"], timeout=30)
        except GitError:  # 時間切れ
            with suppress(Busy), self.lock(timeout=1):
                self._waited(since)
            return ""
        said = done.error()
        if done.code not in (0, 1):  # 1 は、相手には届いて、先端が進んでいただけなど
            if _DENIED_RE.search(said):
                return _tail(said) if self.reachable() else ""
            with suppress(Busy), self.lock(timeout=1):  # ssh は、返事の無い相手を、時間切れより前にあきらめることがある
                self._waited(since)
            return ""
        with suppress(Busy), self.lock(timeout=1):  # 順番が来なければ、覚えない(次に、もう一度確かめるだけ)
            self.update_state(writable=self._stamp(), unanswered=None)
        return ""

    def writable(self) -> bool:
        """少し前に、書けると分かっているか。"""
        return self._lately("writable", WRITABLE_SECONDS)

    def _waited(self, since: float) -> None:
        """送る方の返事を長く待たされたなら覚えて、続くコマンドを、同じだけ待たせない(ロックの中で呼ぶ)。"""
        if time.monotonic() - since >= WAITED_SECONDS:
            self.update_state(unanswered=self._stamp())

    def _stamp(self) -> dict:
        return {"url": self.url, "at": time.time()}

    def _lately(self, name: str, seconds: float) -> bool:
        """state.json に覚えた印(_stamp)が、この URL のもので、まだ古くないか。"""
        known = self.state().get(name)
        return isinstance(known, dict) and known.get("url") == self.url and 0 <= time.time() - known.get("at", 0) < seconds

    def _send(self, args: list[str], timeout: float) -> Done:
        # PC の push 前の検査(フック)には、作業フォルダがある前提で書かれたものがある。検査が動くように、空のフォルダを渡す
        desk = self.dir / "worktree"
        desk.mkdir(exist_ok=True)
        # 差分だけを送る形(thin)にすると、元になる前の中身を、送る前に取り寄せる。消したい根拠まで、この PC に届く
        *options, what = args
        return run_git([f"--git-dir={self.git_dir}", f"--work-tree={desk}", "push", "--porcelain", "--no-thin", *options, "origin", what],
                       cwd=desk, env=ssh_env(self.url, self.git_dir), timeout=timeout, check=False)

    def erase(self, copy: bool = True) -> list[str]:
        """この PC に置いた、この wiki の分(写し・出していない書き込み・下書き)を消す(ロックの中で呼ぶ)。消せなかったものの名前を返す。

        copy でなければ、写しと、最後に取り込んだ所の番号は残す(次に取り込むときに、履歴が書き直されていないかを比べられる)。
        ロックのファイルは残す。消すと、待っている別のセッションと、別々のロックを握ることになる。
        """
        locks = ("lock", "drafts.lock", "news.lock", *(() if copy else (self.git_dir.name, self.state_file.name)))
        for path in [p for p in self.dir.iterdir() if p.name not in locks]:
            if path.is_dir():
                shutil.rmtree(path, onerror=_force_remove)
            else:
                with suppress(OSError):
                    path.unlink()
        self._torn = None
        return sorted(p.name for p in self.dir.iterdir() if p.name not in locks)

    def reachable(self) -> bool:
        """今、相手につながるか。"""
        try:
            return not self.git("ls-remote", "origin", "HEAD", timeout=30, check=False).code
        except GitError:
            return False

    def fresh(self, max_age: float) -> bool:
        return 0 <= time.time() - float(self.state().get("fetched") or 0) < max_age

    # -- 読む

    def _rows(self, commit: str, *options: str) -> Iterator[tuple[str, str, bytes]]:
        """中にあるもの全部の (種別の番号, 番号, パス)。フォルダも要るなら `-t` を渡す。"""
        for row in self.git("ls-tree", "-r", *options, "-z", "--full-tree", commit).stdout.split(b"\0"):
            if row:
                meta, _, path = row.partition(b"\t")
                mode, _, oid = meta.decode().split()
                yield mode, oid, path

    def list_tree(self, commit: str) -> dict[str, str]:
        try:
            rows = list(self._rows(commit))
        except GitError as e:
            if e.code < 0:  # 時間切れ
                raise
            # 電源が落ちたなどで、手元の写しの中身が壊れている。先端の番号はリモートと同じなので、待っていても取り込み直されない
            with self.lock():
                try:
                    rows = list(self._rows(commit))  # 待つ間に、別のセッションが作り直した
                except GitError:
                    # 今の読む位置でなければ、待つ間に作り直されて、手元だけのコミットが無くなった。もう一度作り直しても戻らない
                    if commit not in (self.view(), self.tip(), self._at(RULES)) or self._remake():
                        raise
                    rows = list(self._rows(commit))
        # シンボリックリンク(120000)は、バンドルの外を指せるので読まない(OKF §3.2)。160000 はサブモジュール
        return {path.decode("utf-8", "surrogateescape"): oid for mode, oid, path in rows if mode not in ("120000", "160000")}

    def read_blobs(self, oids: Iterable[str]) -> dict[str, bytes]:
        """`cat-file --batch` で読む(無いものは入らない)。1 行に 1 つ渡すので、改行を含みうる名前では読まない。"""
        wanted = list(dict.fromkeys(oids))
        if self.stalled:
            wanted = self._here(wanted)
        if not wanted:
            return {}

        def batch(oids: list[str]) -> Done:
            return self.git("cat-file", "--batch", data=("\n".join(oids) + "\n").encode(), timeout=180, check=False)

        def ask() -> tuple[Done, bool]:
            """読んだ結果と、手元の写しが壊れているか。手元だけのものが壊れていても、git は、サーバーに無いとしか言わない。"""
            try:
                done = batch(wanted)
            except GitError:  # 時間切れ。つながったまま、返事が来ない
                self.stalled = True
                return Done(-1, b"", b""), False
            return done, bool(done.error()) and (bool(_BROKEN_RE.search(done.error())) or any(map(self._broken, wanted)))

        done, broken = ask()
        if broken:
            with self.lock():
                done, broken = ask()  # 待つ間に、別のセッションが作り直した
                if broken and not self._remake():
                    self.prefetch(MAIN, wanted)  # 新しい写しには、まだどの中身も無い
                    done, _ = ask()
        out, rest = _blobs(done.stdout, wanted)
        if len(rest) > 1:  # git は、取り寄せられないものが 1 つあると、そこで終わる。その後ろの、手元にある分だけを、もう一度読む
            rest = self._here(rest)
            out |= _blobs(batch(rest).stdout, rest)[0] if rest else {}
        return out

    def _here(self, oids: list[str]) -> list[str]:
        """手元にあるもの(取り寄せない)。"""
        here = set(self.git("cat-file", "--batch-all-objects", "--batch-check=%(objectname)", timeout=180, check=False).stdout.decode().split())
        return [oid for oid in oids if oid in here]

    def read_soon(self, commit: str, oids: list[str], wait: float) -> dict[str, bytes]:
        """無くても続けられる中身を読む。取り寄せるのは wait 秒までで、間に合わなければ、手元にある分だけを返す。その後しばらくは、待つこともしない。"""
        mark = self.dir / "late"
        try:
            late = 0 <= time.time() - mark.stat().st_mtime < LATE_SECONDS
        except OSError:
            late = False
        if wait and commit and not late and not self.prefetch(commit, oids, wait):
            with suppress(OSError):  # 覚えられなくても、次にもう一度待つだけ
                mark.touch()
        here = self._here(oids) if oids else []
        return self.read_blobs(here)

    def prefetch(self, commit: str, oids: Iterable[str], wait: float | None = None) -> bool:
        """手元に無い中身を、1 回の通信でまとめて取り寄せる(1 件ずつ取りに行くのを避ける)。時間切れなら False。

        wait を渡すと、1 件でも取り寄せ、その秒数で時間切れにする。短い時間で決めたことなので、ほかの読み込みまでは止めない(stalled にしない)。
        """
        wanted, least = set(oids), 2 if wait is None else 1
        if len(wanted) < least or self.stalled:
            return True
        if git_version() >= NO_LAZY_FETCH:  # 頼まれた分だけを確かめるので、ページが多くても速い
            listed = self.git("cat-file", "--batch-check=%(objectname)", data=("\n".join(wanted) + "\n").encode(), env={"GIT_NO_LAZY_FETCH": "1"}, check=False).stdout.decode()
            missing = sorted(ln.split(" ")[0] for ln in listed.splitlines() if ln.endswith(" missing"))
        else:
            listed = self.git("rev-list", "--objects", "--no-object-names", "--missing=print", "--no-walk", commit, check=False).stdout.decode()
            missing = sorted({ln[1:] for ln in listed.splitlines() if ln.startswith("?")} & wanted)
        if len(missing) < least:
            return True
        # 短い時間切れが、取り寄せた後の自動の片付けの途中に来ると、片付けの鍵が残り、その後は片付けが動かなくなる
        keep = [] if wait is None else ["--no-auto-maintenance"]
        try:
            self.git("-c", "fetch.negotiationAlgorithm=noop", "fetch", "--quiet", "--no-tags", "--no-write-fetch-head", "--recurse-submodules=no", *keep,
                     "--filter=blob:none", "--stdin", "origin", data=("\n".join(missing) + "\n").encode(), timeout=wait or 300, check=False)
        except GitError:
            self.stalled = self.stalled or wait is None
            return False
        return True

    def log(self, *args: str, check: bool = False, env: dict[str, str] | None = None) -> str:
        """履歴。.mailmap とその人の設定(log.follow)は使わない。どちらも、まだ取り寄せていない中身が要る。"""
        return self.git("-c", "log.follow=false", "log", "--no-color", "--no-mailmap", *args, env=env, timeout=120, check=check).stdout.decode("utf-8", "replace")

    def had(self, commit: str | None, path: str, oid: str) -> bool:
        """そのファイルの中身が、この番号だったことがあるか。履歴だけで分かるので、中身を取り寄せられなくてもよい。"""
        rows = self.log("--format=", "--raw", "--no-abbrev", "--no-renames", "-m", commit, "--", f":(literal){path}") if commit and oid.strip("0") else ""
        return any(oid in row.split()[2:4] for row in rows.splitlines())

    # -- 書く

    def _loose(self, oid: str) -> Path:
        """git が、1 つずつのファイルで置く場所(pack の中にだけあるものは、ファイルが無い)。"""
        return self.git_dir / "objects" / oid[:2] / oid[2:]

    def _broken(self, oid: str) -> bool:
        try:
            return self._loose(oid).exists() and not zlib.decompress(self._loose(oid).read_bytes())
        except (OSError, zlib.error):
            return True

    def _put(self, *args: str, **options) -> list[str]:
        """git に置かせて、番号を返す。

        置いた直後に電源が落ちると、空のファイルが残ることがある。git は、同じ番号のファイルがあれば置き直さないので、壊れていれば、消してからもう一度置かせる。
        """
        made = self.git(*args, **options).text().split()
        broken = [oid for oid in made if self._broken(oid)]
        for oid in broken:
            _force_remove(os.unlink, self._loose(oid), None)
        return self.git(*args, **options).text().split() if broken else made

    def write_blobs(self, changes: dict[str, bytes | None]) -> dict[str, str | None]:
        """中身を置いて、パスごとの番号を返す(消すものは None)。"""
        out: dict[str, str | None] = {}
        for path, content in changes.items():
            out[path] = None if content is None else self._put("hash-object", "-w", "--stdin", data=content or None)[0]
        return out

    def commit(self, parent: str | None, changes: dict[str, str | None], message: str, author: tuple[str, str], at: str = "") -> str:
        """parent の上に、changes(パス → blob の番号。None は消す)を置いたコミットを作る。まだどこにも出さない。

        索引を使わず、変わるフォルダの木だけを作り直す。Windows で使えない名前のファイルが混ざっていても書けて、
        取り寄せていない根拠も番号のまま残る。
        """
        root = self._write_tree(parent, changes)
        if parent:
            # 頼んだファイルのほかは変わっていないことを、出す前に確かめる
            listed = self.git("diff-tree", "-r", "-z", "--name-only", "--no-renames", parent, root).stdout.split(b"\0")
            extra = {n.decode("utf-8", "surrogateescape") for n in listed if n} - set(changes)
            if extra:
                raise WikiError(f"変えるつもりの無いファイルが変わったので、やめた: {', '.join(sorted(extra)[:5])}")
        env = {"GIT_AUTHOR_NAME": author[0], "GIT_AUTHOR_EMAIL": author[1], "GIT_COMMITTER_NAME": author[0], "GIT_COMMITTER_EMAIL": author[1], **({"GIT_AUTHOR_DATE": at, "GIT_COMMITTER_DATE": at} if at else {})}
        return self._put("commit-tree", root, *(["-p", parent] if parent else []), "-F", "-", data=message.encode("utf-8"), env=env)[0]

    def _write_tree(self, parent: str | None, changes: dict[str, str | None]) -> str:
        folders = {""}
        for path in changes:
            parts = path.split("/")[:-1]
            folders |= {"/".join(parts[:i]) for i in range(1, len(parts) + 1)}
        entries: dict[str, dict[bytes, tuple[str, str]]] = {f: {} for f in folders}
        for mode, oid, path in self._rows(parent, "-t") if parent else ():
            folder, _, name = path.rpartition(b"/")
            if folder.decode("utf-8", "surrogateescape") in entries:
                entries[folder.decode("utf-8", "surrogateescape")][name] = (mode, oid)
        for path, oid in changes.items():
            folder, _, name = path.rpartition("/")
            key = name.encode("utf-8", "surrogateescape")
            if oid is None:
                entries[folder].pop(key, None)
            else:
                if entries[folder].get(key, ("", ""))[0] == FOLDER:
                    raise WikiError(f"{path} と同じ名前のフォルダがある")
                entries[folder][key] = ("100644", oid)
        root = ""
        for depth in range(max(f.count("/") + 1 if f else 0 for f in folders), -1, -1):
            level = sorted(f for f in folders if (f.count("/") + 1 if f else 0) == depth)
            kept = [f for f in level if entries[f] or not f]
            stream = b"\0".join(b"".join(_tree_row(mode, oid, name) for name, (mode, oid) in entries[f].items()) for f in kept) + b"\0"
            made = self._put("mktree", "-z", "--missing", "--batch", data=stream) if kept else []
            if len(made) != len(kept):
                raise WikiError("git mktree が、頼んだ数の木を返さなかった")
            for f, oid in zip(kept, made):
                if not f:
                    root = oid
                    continue
                up, _, name = f.rpartition("/")
                key = name.encode("utf-8", "surrogateescape")
                if entries[up].get(key, (FOLDER, ""))[0] != FOLDER:
                    raise WikiError(f"{f} と同じ名前のファイルがある")
                entries[up][key] = (FOLDER, oid)
            for f in set(level) - set(kept):
                up, _, name = f.rpartition("/")
                entries[up].pop(name.encode("utf-8", "surrogateescape"), None)
        return root

    def push(self, commit: str, rules: bool = False) -> str | None:
        """既定ブランチ(rules なら、決まりのブランチ)へ出す。出せなければ理由。先を越されたのか断られたのかは、呼んだ側が先端を見て決める。"""
        branch, tip = (RULES_BRANCH, self._at(RULES)) if rules else (self.branch, self.tip())
        # 下の印は、上に積んでいないコミットだと、ほかの人の分を消して出せてしまう
        off = self.git("merge-base", "--is-ancestor", tip, commit, check=False).code if tip else 0
        if off not in (0, 1):  # 手元の履歴が壊れていて、比べられない。作り直した写しに、当て直してもらう
            self._remake()
        if off:
            return "! [rejected] 手元の先端が、当てた後に進んだ"
        # 当てた先端のままのブランチにだけ出す。取り込んだ後に既定ブランチの名前が変わっていたとき、前の名前のブランチを新しく作ってしまわないように
        lease, since = f"--force-with-lease=refs/heads/{branch}:{tip or ''}", time.monotonic()
        try:
            done = self._send([lease, f"{commit}:refs/heads/{branch}"], timeout=120)
        except GitError as e:
            self._waited(since)
            return e.stderr
        if not done.code:
            self._set_ref(RULES if rules else MAIN, commit)
            self.update_state(**({"rules": commit} if rules else {"fetched": time.time(), "empty": False, "main": commit, "writable": self._stamp()}), unanswered=None)
            return None
        if _DENIED_RE.search(done.error()):
            if not rules:
                self.update_state(writable=None)
        elif done.code != 1:  # 相手に届かずに終わった(断られたときは 1)
            self._waited(since)
        lines = [ln.strip() for ln in (done.stdout + b"\n" + done.stderr).decode("utf-8", "replace").splitlines()]
        # 断られた印の行(`! <番号>:refs/heads/main [remote rejected] (…)`)は、サーバーの説明がどれだけ長くても残す。番号は毎回違うので、同じ理由をまとめられるように外す
        marks = [re.sub(r"^!\s+\S+:refs/heads/\S+\s+", "! ", ln) for ln in lines if ln.startswith("!")]
        said = "\n".join(ln for ln in lines if ln.strip("-=*#") and ln != "remote:" and not ln.startswith(("!", "To ", "Done", "hint:")))
        return "\n".join([*marks, said[-800:]]).strip() or done.why()


RULES_IS_DEFAULT = f"リモートの既定ブランチが、決まりを置く `{RULES_BRANCH}` になっている。人に、リポジトリの設定で、ページのブランチ(main など)を既定にしてもらう"


NO_DEFAULT = "リモートの既定ブランチが、無いブランチを指している(ほかのブランチはある)。人に、リポジトリの既定ブランチの設定を直してもらう"
REWRITTEN = "main の履歴が書き直されている(前に取り込んだ所が、今の main に無い)ので、取り込まずに止めてある。設定の画面で確かめる"
# AI に出すときは、することも付ける
HALTED = f"wiki の {REWRITTEN}。読めるのは、この PC にある前の分だけで、書くのも止めてある。人に 1 行で伝える: わざと書き直したのかを、管理する人に確かめ、確かめたら、人がブラウザで開いた設定の画面で合わせる(AI は合わせられない)"


def _continues(git_dir: Path, old: str, new: str) -> bool:
    """new が、old の続きか。old が手元に無くても答える。履歴が壊れていて分からなければ GitError。"""
    if not old:
        return True
    env = {"GIT_NO_LAZY_FETCH": "1"}  # 渡さないと、捨てられた前のコミットを、サーバーから取り寄せることがある
    if not run_git([f"--git-dir={git_dir}", "merge-base", "--is-ancestor", old, new], cwd=git_dir, env=env, check=False).code:
        return True
    return old in run_git([f"--git-dir={git_dir}", "rev-list", new], cwd=git_dir, env=env).text().split()


def head_of(url: str) -> str:
    """リモートの既定ブランチの先端。無いか、すぐに答えなければ空。"""
    try:
        return head_tip(run_git(["ls-remote", "--", url, "HEAD"], env=ssh_env(url), timeout=10, check=False).text())
    except GitError:
        return ""


def head_tip(listed: str) -> str:
    """`ls-remote` の出力から、既定ブランチの先端。無ければ空。"""
    found = re.search(r"^([0-9a-f]{40,64})\s+HEAD$", listed, re.MULTILINE)
    return found.group(1) if found else ""


def _others(listed: str) -> bool:
    """`ls-remote` の出力に、決まりのほかのブランチがあるか。"""
    return bool(re.search(rf"\trefs/heads/(?!{RULES_BRANCH}$)", listed, re.MULTILINE))


def _rules_tip(listed: str) -> str:
    """`ls-remote` の出力から、決まりのブランチの先端。無ければ空。"""
    found = re.search(rf"^([0-9a-f]{{40,64}})\trefs/heads/{RULES_BRANCH}$", listed, re.MULTILINE)
    return found.group(1) if found else ""


# つながらないときに、git がいつも最後に付ける文。本当の理由は、その前にある
_ALWAYS_SAID = ("fatal: Could not read from remote repository.", "Please make sure you have the correct access rights", "and the repository exists.")


def _silent(code: int) -> str:
    """git が理由の文を出さずに失敗したとき。ディスクがいっぱいだと、理由の文も書けない。"""
    return f"理由の文が無い(終了コード {code})。この PC の空き容量とメモリを確かめる"


def _tail(text: str) -> str:
    """git の出力から、理由の 3 行。`fatal:` の後に続く、一般的な助言は落とす。"""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    lines = [ln for ln in lines if ln not in _ALWAYS_SAID] or lines
    end = max((i for i, ln in enumerate(lines, 1) if ln.startswith(("fatal:", "error:"))), default=len(lines))
    return "\n".join(lines[max(end - 3, 0):end])


def reason(problem: str) -> str:
    """取り込めなかった理由(sync の返事)を、1 行で人に見せる形。"""
    lines = problem.splitlines()
    if not _NO_LOGIN_RE.search(lines[-1]):
        return one_line(lines[-1])
    return f"git が、ログインの情報を受け取れなかった: {one_line(' / '.join(lines[-3:]))}"  # 資格情報を渡すプログラムが言った理由は、前の行にある


def _torn(idx: Path) -> bool:
    """pack と索引(idx)の終わりには、その前の中身全部から作った検査の値が書いてある。1 万回分の書き込みで 10 ミリ秒ほどなので、全部を見る。"""
    size = (len(idx.stem) - len("pack-")) // 2  # ファイルの名前は 16 進の番号で、検査の値と同じ長さ
    try:
        files = [file.read_bytes() for file in (idx, idx.with_suffix(".pack"))]
    except OSError:
        return False  # git の片付け(gc)で消えたところ、など
    return any(hashlib.new("sha1" if size == 20 else "sha256", data[:-size], usedforsecurity=False).digest() != data[-size:] for data in files)


def _tree_row(mode: str, oid: str, name: bytes) -> bytes:
    kind = {FOLDER: "tree", "160000": "commit"}.get(mode, "blob")
    return f"{mode} {kind} {oid}\t".encode() + name + b"\0"


def _force_remove(function, path, _error) -> None:
    """Windows で、読み取り専用の pack も消せるようにする。消せなければ残す(次の clone のときに消す)。"""
    try:
        os.chmod(path, 0o700)
        function(path)
    except OSError:
        pass


def _rename(src: Path, dst: Path) -> None:
    patiently(lambda: os.rename(src, dst))


@functools.lru_cache(maxsize=1)
def git_version() -> tuple[int, int]:
    """読めなければ、いちばん古いものとして扱う。"""
    m = re.search(r"(\d+)\.(\d+)", run_git(["--version"]).text())
    return (int(m[1]), int(m[2])) if m else MIN_GIT


def check_git_version() -> None:
    if git_version() < MIN_GIT:
        raise WikiError(f"git {MIN_GIT[0]}.{MIN_GIT[1]} 以上が要る(今: {git_version()[0]}.{git_version()[1]})")
