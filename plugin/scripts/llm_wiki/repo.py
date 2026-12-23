"""ページのリポジトリの手元の写しと、git の呼び出し。

写しは作業ツリーの無い(bare の)部分的な clone で、ファイルとしては何も取り出さない。
読むのは `cat-file`、書くのは木を直接作るコミットなので、同時に動く AI どうしが相手の書きかけを踏まない。
根拠(raw/)の中身は、読まれるまで取り寄せない。
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import IO, Iterable, Iterator, NamedTuple
from urllib.parse import urlsplit

from .common import BUNDLE, RAW, RESERVED, SLUG_RE, WikiError, home, patiently, read_json, write_json

# Windows は、名前だけで呼んだプログラムを作業フォルダからも探す。よそのリポジトリに置かれた git.exe を動かさない
os.environ.setdefault("NoDefaultCurrentDirectoryInExePath", "1")

MAIN = "refs/llm-wiki/main"
VIEW = "refs/llm-wiki/view"
MIN_GIT = (2, 31)
# 外から受け継ぐと、git が別の場所を見てしまう環境変数
_GIT_ENV = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_COMMON_DIR", "GIT_NAMESPACE", "GIT_PREFIX", "GIT_CEILING_DIRECTORIES")


class GitError(WikiError):
    def __init__(self, args: tuple[str, ...], code: int, stderr: str) -> None:
        self.code = code
        self.stderr = stderr.strip()
        tail = "\n".join(self.stderr.splitlines()[-4:])
        super().__init__(f"git {args[0]} が失敗した: {tail or code}", state="git_error")


class Done(NamedTuple):
    code: int
    stdout: bytes
    stderr: bytes

    def text(self) -> str:
        return self.stdout.decode("utf-8", "replace").strip()

    def error(self) -> str:
        return self.stderr.decode("utf-8", "replace").strip()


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
    full.update(env or {})
    command = ["git", "-c", "protocol.ext.allow=never", "-c", "core.quotepath=off", *args]
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err, tempfile.TemporaryFile() as source:
        if data:
            source.write(data)
            source.seek(0)
        try:
            process = subprocess.Popen(command, cwd=cwd, env=full, stdin=source, stdout=out, stderr=err, start_new_session=os.name != "nt")
        except FileNotFoundError as e:
            raise WikiError("git が見つからない。git を入れてから、もう一度実行する") from e
        try:
            code = process.wait(timeout)
        except BaseException as e:
            _stop(process)
            if isinstance(e, subprocess.TimeoutExpired):
                raise GitError(args, -1, f"{int(timeout)} 秒待っても終わらなかった") from e
            raise
        done = Done(code, _all(out), _all(err))
    if check and code:
        raise GitError(args, code, done.error())
    return done


def _all(file: IO[bytes]) -> bytes:
    file.seek(0)
    return file.read()


def _stop(process: subprocess.Popen) -> None:
    """自分が起動した git を、子孫ごと止める。"""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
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


def check_url(url: str, trusted: bool = False) -> str:
    """URL の形を確かめて返す。

    trusted でない(プロジェクトのファイルに書いてあるだけの)URL は、https と ssh だけを認める。
    """
    url = (url or "").strip()
    if not url or url.startswith("-") or "::" in url or re.search(r"[\s\x00-\x1f]", url):
        raise WikiError(f"wiki の URL として使えない: {url!r}", state="bad_url")
    if "://" in url:
        parts = urlsplit(url)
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
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        port = f":{parts.port}" if parts.port and parts.port not in (22, 80, 443) else ""
        path = parts.path
        text = f"{host}{port}/{path.strip('/')}"
    else:
        m = _SCP_RE.match(url)
        text = f"{m.group(1).lower()}/{m.group(2).strip('/')}" if m and not re.match(r"^[A-Za-z]:", url) else url.replace("\\", "/").strip("/")
    if text.endswith(".git"):
        text = text[:-4]
    return text.lower()


# ---------------------------------------------------------------------------
# 手元の順番待ち
# ---------------------------------------------------------------------------

class Busy(WikiError):
    def __init__(self) -> None:
        super().__init__("この PC で、ほかの AI が同じ wiki を書いていて、順番が来なかった。少し待ってから、同じコマンドをもう一度実行する", state="busy")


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
    path.parent.mkdir(parents=True, exist_ok=True)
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

    def read_many(self, paths: Iterable[str]) -> dict[str, str]:
        """まとめて読む。中身が手元に無ければ、1 回の通信で取り寄せる。"""
        wanted = [p for p in paths if p in self]
        oids = [self.oids[p] for p in wanted if p not in self.changes]
        if self.commit:
            self.repo.prefetch(self.commit, oids)
        blobs = self.repo.read_blobs(oids)
        found = ((p, self.changes[p] if p in self.changes else blobs.get(self.oids[p])) for p in wanted)
        return {p: decode(data) for p, data in found if data is not None}

    def write(self, path: str, text: str) -> None:
        self.changes[path] = text.encode("utf-8")

    def remove(self, path: str) -> None:
        self.changes[path] = None

    def save(self, message: str, author: tuple[str, str]) -> bool:
        """変更をコミットにして、その上に進む。何も変わっていなければ False。"""
        oids = self.repo.write_blobs(self.changes)
        changed = {p: oid for p, oid in oids.items() if self.oids.get(p) != oid}
        self.changes = {}
        if not changed:
            return False
        self.commit = self.repo.commit(self.commit, changed, message, author)
        self.oids = {**self.oids, **{p: oid for p, oid in changed.items() if oid}}
        for path in (p for p, oid in changed.items() if not oid):
            self.oids.pop(path, None)
        return True


def decode(data: bytes) -> str:
    return data.decode("utf-8", "replace").replace("\r\n", "\n")


def is_page(path: str) -> bool:
    if not path.startswith(BUNDLE + "/") or not path.endswith(".md") or not path.isprintable():
        return False
    parts = path.split("/")
    return parts[1] != RAW and parts[-1] not in RESERVED and not any(p.startswith(".") for p in parts)


# ---------------------------------------------------------------------------
# 写し
# ---------------------------------------------------------------------------

class Repo:
    def __init__(self, url: str) -> None:
        self.url = url
        self.key = wiki_key(url)
        name = re.sub(r"[^A-Za-z0-9._-]", "-", self.key.rsplit("/", 1)[-1]) or "wiki"
        self.dir = home() / ".llm-wiki" / f"{name[:40]}-{hashlib.sha256(self.key.encode()).hexdigest()[:8]}"
        self.git_dir = self.dir / "repo.git"
        self.state_file = self.dir / "state.json"
        self._locked = False

    # -- 手元の状態

    @contextmanager
    def lock(self, timeout: float = 90) -> Iterator[None]:
        """この PC で、この wiki を取り込む・書くのは 1 つずつ。同じ処理の中で重ねて取ってもよい。"""
        if self._locked:
            yield
            return
        with file_lock(self.dir / "lock", timeout):
            self._locked = True
            try:
                yield
            finally:
                self._locked = False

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
        return run_git([f"--git-dir={self.git_dir}", *args], cwd=self.dir, data=data, env=env, timeout=timeout, check=check)

    def exists(self) -> bool:
        return (self.git_dir / "HEAD").is_file()

    def ensure_clone(self) -> None:
        """写しが無ければ作る。途中で落ちても、作りかけを写しと取り違えない。"""
        if self.exists():
            return
        with self.lock(timeout=600):
            if not self.exists():
                self._clone()

    def _clone(self) -> None:
        check_git_version()
        for left in self.dir.glob("clone-*"):
            shutil.rmtree(left, onerror=_force_remove)
        tmp = Path(tempfile.mkdtemp(prefix="clone-", dir=self.dir))
        try:
            fresh = tmp / "repo.git"
            run_git(["clone", "--quiet", "--bare", "--filter=blob:none", "--single-branch", "--no-tags", "--", self.url, str(fresh)], cwd=tmp, timeout=600)
            branch = run_git([f"--git-dir={fresh}", "symbolic-ref", "--short", "HEAD"], cwd=tmp).text()
            tip = run_git([f"--git-dir={fresh}", "rev-parse", "--verify", "--quiet", "HEAD^{commit}"], cwd=tmp, check=False).text()
            if tip:
                run_git([f"--git-dir={fresh}", "update-ref", MAIN, tip], cwd=tmp)
            _rename(fresh, self.git_dir)
            self.update_state(branch=branch, fetched=time.time(), view="", url=self.url)
        finally:
            shutil.rmtree(tmp, onerror=_force_remove)

    @property
    def branch(self) -> str:
        """既定ブランチの名前(最後に確かめた時のもの)。"""
        return self.state().get("branch") or self.git("symbolic-ref", "--short", "HEAD").text()

    def tip(self) -> str | None:
        """既定ブランチの、手元で分かっている先端。まだ何も無いリポジトリなら None。"""
        return self.git("rev-parse", "--verify", "--quiet", MAIN + "^{commit}", check=False).text() or None

    def view(self) -> str | None:
        """読む位置。まだ公開していない書き込みがあれば、それを重ねたもの。"""
        return self.git("rev-parse", "--verify", "--quiet", VIEW + "^{commit}", check=False).text() or self.tip()

    def set_view(self, commit: str | None) -> None:
        if commit:
            self.git("update-ref", VIEW, commit)
        else:
            self.git("update-ref", "-d", VIEW, check=False)

    def sync(self) -> str | None:
        """最新を取り込む(ロックの中で呼ぶ)。取り込めなければ理由を返す(手元にある分で続けられる)。"""
        if self.state().get("url") != self.url:  # 写しを作った後で、登録した URL が変わった(https から ssh へ、など)
            self.git("remote", "set-url", "origin", self.url)
            self.update_state(url=self.url)
        try:
            listed = self.git("ls-remote", "--symref", "origin", "HEAD", timeout=30, check=False)
        except GitError as e:
            return e.stderr
        if listed.code:
            return _tail(listed.error()) or "つながらない"
        text = listed.text()
        branch = re.search(r"^ref: refs/heads/(\S+)\s+HEAD$", text, re.MULTILINE)
        tip = re.search(r"^([0-9a-f]{40,64})\s+HEAD$", text, re.MULTILINE)
        if branch and branch.group(1) != self.state().get("branch"):
            self.update_state(branch=branch.group(1))
        if tip and tip.group(1) != self.tip():
            problem = self._fetch()
            if problem:
                return problem
        self.update_state(fetched=time.time())
        return None

    def _fetch(self) -> str | None:
        # 既定ブランチの名前が変わっても、履歴が書き直されても追いつけるように、名前でなく HEAD を + 付きで取る
        args = ("fetch", "--quiet", "--no-tags", "--no-write-fetch-head", "origin", f"+HEAD:{MAIN}")
        try:
            done = self.git(*args, timeout=120, check=False)
        except GitError as e:
            return e.stderr
        if not done.code:
            return None
        if self.git("ls-remote", "origin", "HEAD", timeout=30, check=False).code:
            return _tail(done.error())
        # つながるのに取り込めないのは、手元の写しが壊れているとき。未公開の分は outbox にあるので、作り直してよい
        broken = self.dir / f"clone-broken-{os.getpid()}-{int(time.time())}"
        try:
            _rename(self.git_dir, broken)
            self._clone()
        except (OSError, WikiError) as e:
            if not self.exists() and broken.exists():
                _rename(broken, self.git_dir)
            return _tail(done.error()) or str(e)
        finally:
            shutil.rmtree(broken, onerror=_force_remove)
        return None

    def fresh(self, max_age: float) -> bool:
        return 0 <= time.time() - float(self.state().get("fetched") or 0) < max_age

    # -- 読む

    def list_tree(self, commit: str) -> dict[str, str]:
        out: dict[str, str] = {}
        for row in self.git("ls-tree", "-r", "-z", "--full-tree", commit).stdout.split(b"\0"):
            if row:
                meta, _, name = row.partition(b"\t")
                mode, kind, oid = meta.split()
                # シンボリックリンクは、バンドルの外を指せるので読まない(OKF §3.2)
                if kind == b"blob" and mode != b"120000":
                    out[os.fsdecode(name) if os.name != "nt" else name.decode("utf-8", "surrogateescape")] = oid.decode()
        return out

    def read_objects(self, names: Iterable[str], kind: bytes) -> dict[str, bytes]:
        """`cat-file --batch` で読む。返すのは、渡した名前と中身(無いものと、種類が kind でないものは入らない)。"""
        wanted = list(dict.fromkeys(names))
        if not wanted:
            return {}
        data = self.git("cat-file", "--batch", data=("\n".join(wanted) + "\n").encode("utf-8", "surrogateescape"), timeout=180, check=False).stdout
        out: dict[str, bytes] = {}
        pos = 0
        for name in wanted:
            end = data.find(b"\n", pos)
            if end < 0:
                break  # 途中で切れた(取り寄せに失敗した)
            head = data[pos:end].split(b" ")
            pos = end + 1
            if len(head) == 3 and head[1] in (b"blob", b"tree", b"commit", b"tag") and head[2].isdigit():
                size = int(head[2])
                if pos + size <= len(data) and head[1] == kind:
                    out[name] = data[pos:pos + size]
                pos += size + 1
        return out

    def read_blobs(self, oids: Iterable[str]) -> dict[str, bytes]:
        return self.read_objects(oids, b"blob")

    def prefetch(self, commit: str, oids: Iterable[str]) -> None:
        """手元に無い中身を、1 回の通信でまとめて取り寄せる(1 件ずつ取りに行くのを避ける)。"""
        wanted = set(oids)
        if len(wanted) < 2:
            return
        listed = self.git("rev-list", "--objects", "--no-object-names", "--missing=print", "--no-walk", commit, check=False).stdout.decode()
        missing = sorted({ln[1:] for ln in listed.splitlines() if ln.startswith("?")} & wanted)
        if len(missing) < 2:
            return
        try:
            self.git("-c", "fetch.negotiationAlgorithm=noop", "fetch", "--quiet", "--no-tags", "--no-write-fetch-head", "--recurse-submodules=no",
                     "--filter=blob:none", "--stdin", "origin", data=("\n".join(missing) + "\n").encode(), timeout=300, check=False)
        except GitError:
            pass  # 読めた分だけで続ける

    def log(self, *args: str) -> str:
        return self.git("log", "--no-color", *args, timeout=120, check=False).stdout.decode("utf-8", "replace")

    # -- 書く

    def write_blobs(self, changes: dict[str, bytes | None]) -> dict[str, str | None]:
        """中身を置いて、パスごとの番号を返す(消すものは None)。"""
        out: dict[str, str | None] = {}
        for path, content in changes.items():
            out[path] = None if content is None else self.git("hash-object", "-w", "--stdin", data=content or None).text()
        return out

    def commit(self, parent: str | None, changes: dict[str, str | None], message: str, author: tuple[str, str]) -> str:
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
        env = {"GIT_AUTHOR_NAME": author[0], "GIT_AUTHOR_EMAIL": author[1], "GIT_COMMITTER_NAME": author[0], "GIT_COMMITTER_EMAIL": author[1]}
        return self.git("commit-tree", root, *(["-p", parent] if parent else []), "-F", "-", data=message.encode("utf-8"), env=env).text()

    def _write_tree(self, parent: str | None, changes: dict[str, str | None]) -> str:
        folders = {""}
        for path in changes:
            parts = path.split("/")[:-1]
            folders |= {"/".join(parts[:i]) for i in range(1, len(parts) + 1)}
        found = self.read_objects([f"{parent}:{f}" for f in folders], b"tree") if parent else {}
        size = len(parent) // 2 if parent else 20
        entries = {f: _parse_tree(found[f"{parent}:{f}"], size) if f"{parent}:{f}" in found else {} for f in folders}
        for path, oid in changes.items():
            folder, _, name = path.rpartition("/")
            key = name.encode("utf-8", "surrogateescape")
            if oid is None:
                entries[folder].pop(key, None)
            else:
                if entries[folder].get(key, ("", ""))[0].startswith("40"):
                    raise WikiError(f"{path} と同じ名前のフォルダがある")
                entries[folder][key] = ("100644", oid)
        root = ""
        for depth in range(max(f.count("/") + 1 if f else 0 for f in folders), -1, -1):
            level = sorted(f for f in folders if (f.count("/") + 1 if f else 0) == depth)
            kept = [f for f in level if entries[f] or not f]
            stream = b"\0".join(b"".join(_tree_row(mode, oid, name) for name, (mode, oid) in entries[f].items()) for f in kept) + b"\0"
            made = self.git("mktree", "-z", "--missing", "--batch", data=stream).text().split() if kept else []
            if len(made) != len(kept):
                raise WikiError("git mktree が、頼んだ数の木を返さなかった")
            for f, oid in zip(kept, made):
                if not f:
                    root = oid
                    continue
                up, _, name = f.rpartition("/")
                key = name.encode("utf-8", "surrogateescape")
                if entries[up].get(key, ("40000", ""))[0] not in ("40000", "040000"):
                    raise WikiError(f"{f} と同じ名前のファイルがある")
                entries[up][key] = ("040000", oid)
            for f in set(level) - set(kept):
                up, _, name = f.rpartition("/")
                entries[up].pop(name.encode("utf-8", "surrogateescape"), None)
        return root

    def push(self, commit: str) -> str | None:
        """既定ブランチへ出す。出せなければ理由。先を越されたのか断られたのかは、呼んだ側が先端を見て決める。"""
        branch = self.branch
        # PC の push 前の検査(フック)には、作業フォルダがある前提で書かれたものがある。検査が動くように、空のフォルダを渡す
        desk = self.dir / "worktree"
        desk.mkdir(exist_ok=True)
        try:
            done = run_git([f"--git-dir={self.git_dir}", f"--work-tree={desk}", "push", "--porcelain", "origin", f"{commit}:refs/heads/{branch}"], cwd=desk, timeout=120, check=False)
        except GitError as e:
            return e.stderr or "終わらなかった"
        if not done.code:
            self.git("update-ref", MAIN, commit)
            self.update_state(fetched=time.time())
            return None
        lines = [ln.strip() for ln in (done.stdout + b"\n" + done.stderr).decode("utf-8", "replace").splitlines()]
        return "\n".join(ln for ln in lines if ln.strip("-=*#") and not ln.startswith(("To ", "Done", "hint:")))[-800:] or "出せなかった"


def _tail(text: str) -> str:
    return "\n".join(text.strip().splitlines()[-3:])


def _parse_tree(data: bytes, size: int) -> dict[bytes, tuple[str, str]]:
    """木の中身を、名前 → (種別の番号, 番号) にする。"""
    out: dict[bytes, tuple[str, str]] = {}
    pos = 0
    while pos < len(data):
        space, end = data.index(b" ", pos), data.index(b"\0", pos)
        out[data[space + 1:end]] = (data[pos:space].decode(), data[end + 1:end + 1 + size].hex())
        pos = end + 1 + size
    return out


def _tree_row(mode: str, oid: str, name: bytes) -> bytes:
    kind = {"40000": "tree", "040000": "tree", "160000": "commit"}.get(mode, "blob")
    return f"{mode.zfill(6)} {kind} {oid}\t".encode() + name + b"\0"


def _force_remove(function, path, _error) -> None:
    """Windows で、読み取り専用の pack も消せるようにする。消せなければ残す(次の clone のときに消す)。"""
    try:
        os.chmod(path, 0o700)
        function(path)
    except OSError:
        pass


def _rename(src: Path, dst: Path) -> None:
    patiently(lambda: os.rename(src, dst))


def check_git_version() -> None:
    text = run_git(["--version"]).text()
    m = re.search(r"(\d+)\.(\d+)", text)
    if m and (int(m.group(1)), int(m.group(2))) < MIN_GIT:
        raise WikiError(f"git {MIN_GIT[0]}.{MIN_GIT[1]} 以上が要る(今: {text})")
