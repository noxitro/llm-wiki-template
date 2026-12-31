"""テストの土台: 手元の bare リポジトリをリモートに、フォルダを分けたホームを別々の PC に見立てる。"""
from __future__ import annotations

import atexit
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "plugin"
SCRIPTS = PLUGIN / "scripts"
sys.path.insert(0, str(SCRIPTS))

import wiki  # noqa: E402
import wiki_admin  # noqa: E402
from llm_wiki import repo as repo_module, settings  # noqa: E402
from llm_wiki.common import WikiError, load_config, parse_time  # noqa: E402
from llm_wiki.frontmatter import Doc  # noqa: E402
from llm_wiki.repo import GitError, Repo, Tree  # noqa: E402

# 人のいない実行(CI や、AI が動かしているとき)でテストしても、人が端末で動かしたときと同じにする。見分けるテストは、swapped で付ける
for name in ("CI", "CLAUDE_CODE_SESSION_ATTENDED", "CLAUDE_CODE_SESSION_ID", "COPILOT_AGENT_SESSION_ID"):
    os.environ.pop(name, None)

# テストの git だけ、たまに動く片付け(gc)の確かめと、ディスクに書き終わるのを待つのを省く(どちらも、テストの大きさでは何も起きないのに、
# fetch と push のたびに時間がかかる)。push を受ける側の git には環境変数が渡らないので、World.make_remote がリモートの設定にも書く
QUICK = {"gc.auto": "0", "maintenance.auto": "false", "receive.autogc": "false", "core.fsync": "none"}
os.environ.update({"GIT_CONFIG_COUNT": str(len(QUICK)), **{f"GIT_CONFIG_KEY_{i}": k for i, k in enumerate(QUICK)}, **{f"GIT_CONFIG_VALUE_{i}": v for i, v in enumerate(QUICK.values())}})

NOW = "2026-12-22T10:00:00Z"
MARK = "7c2e90b4"
BY = "claude-code/claude-opus-5-6"


def plain(config: dict) -> dict:
    """見出しを決めていない設定。見出しのほかのことを確かめるテストが、短い本文で書けるように。"""
    return {**config, "types": {k: {**v, "headings": []} for k, v in config["types"].items()}}


# wiki.py を動かす別のプロセス。設定は plain と同じにする
APART = [sys.executable, "-c", f"""
import sys
sys.path[:0] = [{str(SCRIPTS)!r}, {str(ROOT / "tests")!r}]
import helpers, wiki
from llm_wiki import session
session.load_config = lambda real=session.load_config: helpers.plain(real())
sys.exit(wiki.main())
"""]


def git(*args: str, cwd: Path, data: bytes | None = None, check: bool = True) -> str:
    done = subprocess.run(["git", *args], cwd=cwd, input=data, capture_output=True)
    if check and done.returncode:
        raise AssertionError(f"git {args}: {done.stderr.decode('utf-8', 'replace')}")
    return done.stdout.decode("utf-8", "replace").strip()


class _Input(io.StringIO):
    def __init__(self, text: str) -> None:
        super().__init__(text)
        self.buffer = io.BytesIO(text.encode("utf-8"))

    def isatty(self) -> bool:
        return False


@contextmanager
def swapped(**names: str | None):
    """環境変数を一時的に変える。"""
    old = {k: os.environ.get(k) for k in names}
    try:
        for k, v in names.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        yield
    finally:
        for k, v in old.items():
            os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)


class Reply(str):
    """コマンドの出力。"""

    @property
    def state(self) -> str:
        m = re.match(r"state: (\S+)", self)
        return m.group(1) if m else ""

    @property
    def id(self) -> str:
        m = re.search(r"^id: (\S+)$", self, re.MULTILINE)
        return m.group(1) if m else ""


class Pc:
    """1 人の 1 台の PC。"""

    def __init__(self, world: "World", user: str) -> None:
        self.world = world
        self.user = user
        self.home = world.dir / f"home-{user}-{len(world.pcs)}"
        self.project = world.dir / f"project-{user}-{len(world.pcs)}"
        self.home.mkdir()
        (self.project / ".git").mkdir(parents=True)
        self.now = NOW
        self.fetch_interval = 0
        self.headings = False  # 種類ごとの見出しも点検するか
        self.work = ""  # AI のセッションの番号
        self.env: dict[str, str] = {}  # ほかに足す環境変数(人が見ていない実行など)

    def _run(self, main, args: tuple[str, ...], stdin: str | None) -> Reply:
        out, old = io.StringIO(), (sys.stdin, sys.stdout, os.getcwd())
        # 時間を置かずに続けて動かすので、少し前の取り込みを使い回さない
        config = {**(load_config() if self.headings else plain(load_config())), "fetch_interval_seconds": self.fetch_interval}
        env = {"LLM_WIKI_HOME": str(self.home), "LLM_WIKI_NOW": self.now, "CLAUDE_CODE_SESSION_ID": self.work or None, "COPILOT_AGENT_SESSION_ID": None, **self.env}
        with swapped(**env), mock.patch("llm_wiki.session.load_config", return_value=config), mock.patch("wiki_admin.load_config", return_value=config), mock.patch("llm_wiki.manage.load_config", return_value=config):
            try:
                sys.stdin, sys.stdout = _Input(stdin or ""), out
                os.chdir(self.project)
                self.code = main(list(args))
            finally:
                sys.stdin, sys.stdout = old[:2]
                os.chdir(old[2])
        return Reply(out.getvalue())

    def wiki(self, *args: str, stdin: str | None = None) -> Reply:
        return self._run(wiki.main, args, stdin)

    def guide(self, name: str, *args: str) -> str:
        """決まりを、続きも全部読む。"""
        text = self.wiki("guide", name, *args)
        for part in range(2, int((re.search(r"\[1/(\d+)\]", text) or [0, 1])[1]) + 1):
            text += self.wiki("guide", name, *args, "--part", str(part))
        return text

    def admin(self, *args: str, stdin: str | None = None) -> Reply:
        return self._run(wiki_admin.main, args, stdin)

    def screen(self, **asked: object) -> Reply:
        """ブラウザで開いた設定の画面で、人が押したとき。"""
        def main(_: list[str]) -> int:
            try:
                print(json.dumps(settings.handle({"yes": True, **asked}, by_hand=True), ensure_ascii=False))
                return 0
            except WikiError as e:
                print(f"state: {e.state}\n\n{e}")
                return 1
        return self._run(main, (), None)

    def set_up(self, scope: str | None = "render", submit: str = "auto") -> "Pc":
        self.home.joinpath(".llm-wiki.json").write_text(json.dumps({"user": self.user, "email": f"{self.user}@users.noreply.github.com", "submit": submit, "wikis": [self.world.url]}), encoding="utf-8")
        if scope:
            self.project.joinpath(".llm-wiki.json").write_text(json.dumps({"wiki": self.world.url, "scope": scope}), encoding="utf-8")
        return self

    @property
    def repo(self) -> Repo:
        with swapped(LLM_WIKI_HOME=str(self.home)):
            return Repo(self.world.url)

    def outbox(self) -> list[Path]:
        return sorted((self.repo.dir / "outbox").glob("*.json"))

    def base(self, name: str) -> str:
        """show が出す番号。"""
        text = self.wiki("show", name)
        m = re.search(r"^base: (\S+)$", text, re.MULTILINE)
        if not m:
            raise AssertionError(text)
        return m.group(1)

    def save(self, *sections: str, draft: str = "", args: tuple[str, ...] = (), end: str = "end", maintain: bool | None = None) -> Reply:
        """maintain: 見直しの下書きにするか。指定が無ければ、見直しのときだけ使える retire があるときに付ける。"""
        text = "\n".join([f"===== {MARK} draft あ", *sections, f"===== {MARK} {end}", ""])
        if maintain or maintain is None and not draft and any(s.startswith(f"===== {MARK} retire ") for s in sections):
            args = (*args, "--maintain")
        return self.wiki("save", *(["--id", draft] if draft else ["--by", BY]), *args, stdin=text)

    def save_again(self, draft: str) -> Reply:
        """何も渡さずに、受け取ってある下書きでやり直す。"""
        return self.wiki("save", "--id", draft, stdin="")

    def rest(self, text: str) -> str:
        """審査する束の 1 部目を渡すと、出てきたコマンドのとおりに最後まで読んで、つなぐ。"""
        told = text
        while m := re.search(r"^\[\d+/\d+\] 続きは、`[^`]* (packet [^`]+)` に `(--part \d+)` を付けて読む\s*\Z", told, re.MULTILINE):
            told = self.wiki(*m[1].split(), *m[2].split())
            text += f"\n{told}"
        return text

    def review(self, reply: Reply) -> str:
        """審査する束を最後まで読んで、合い言葉を得る。ぶつかっていれば、空。"""
        if reply.state != "review":
            raise AssertionError(f"審査の前で止まった: {reply}")
        text = self.rest(self.wiki("packet", reply.id))
        if Reply(text).state == "conflict":
            return ""
        token = re.search(r"`合格 ([0-9a-f]{8})`", text)
        if not token:
            raise AssertionError(text)
        return token.group(1)

    def approve(self, reply: Reply, token: str = "") -> Reply:
        """別の AI が合格を返したことにして、公開まで進める。token(前の合い言葉)を渡さなければ、ほかの人の直しと合わさるたびに、審査し直す。"""
        word = token or self.review(reply)
        if not word:
            return self.wiki("save", "--id", reply.id)
        done = self.wiki("save", "--id", reply.id, "--review", word, "--reviewer", "claude-code/claude-sonnet-5-6")
        return self.approve(done) if done.state == "review" and not token else done

    def verify(self, name: str, log: str = "again", body: str = "> build\nもう一度", **fields: str) -> Reply:
        """確かめた記録を足す。確定になるなら、審査も通す。"""
        reply = self.save(evidence(log, body), section("verify", name, base=fields.pop("base", "") or self.base(name), evidence=log), **fields)
        return self.approve(reply) if reply.state == "review" else reply

    def write(self, *sections: str, args: tuple[str, ...] = ()) -> Reply:
        reply = self.approve(self.save(*sections, args=args))
        if reply.state != "published":
            raise AssertionError(reply)
        return reply


def evidence(name: str = "log", body: str = "> build\nerror LNK2019", title: str = "ビルドの出力", kind: str = "command", url: str = "") -> str:
    return "\n".join([f"===== {MARK} evidence {name}", f"title: {title}", f"kind: {kind}", *([f"url: {url}"] if url else []), "---", body])


def page(name: str = "common/build/foo", title: str = "foo のリンクが止まる", body: str | None = "**要点**: bar.lib が要る。[^log]", **fields: str) -> str:
    head = {"type": "Finding", "title": title, "description": "foo には bar.lib が要る。", "tags": "msvc", "keywords": "LNK2019", "confidence": "◎"}
    if "base" in fields:
        head = {"why": "試しに直した。"}
        if title != "foo のリンクが止まる":
            head["title"] = title
    head.update(fields)
    return "\n".join([f"===== {MARK} page {name}", *(f"{k}: {v}" for k, v in head.items()), *(["---", body] if body is not None else [])])


def section(kind: str, name: str, **fields: str) -> str:
    return "\n".join([f"===== {MARK} {kind} {name}", *(f"{k}: {v}" for k, v in fields.items())])


class World:
    # 最初の中身が入ったリモート。1 回だけ作り、テストごとに写して使う
    _seeded: Path | None = None

    def __init__(self, started: bool = False) -> None:
        """started: この後すぐに start を呼ぶ。"""
        self.dir = Path(tempfile.mkdtemp(prefix="llm-wiki-test-"))
        self.remote = self.dir / "team-wiki.git"
        self.url = self.remote.as_uri()
        self.pcs: list[Pc] = []
        if not (started and World._seeded):  # start が、写しを置く
            self.make_remote()

    def make_remote(self) -> None:
        """空のリポジトリを作る。もうあれば、消して、同じ URL に作り直す。"""
        self._drop()
        git("init", "-q", "--bare", "-b", "main", str(self.remote), cwd=self.dir)
        # 設定は、git を何度も起動せずに、ファイルにまとめて書く
        with (self.remote / "config").open("a", encoding="utf-8", newline="\n") as f:
            for name, value in {"uploadpack.allowFilter": "true", "uploadpack.allowAnySHA1InWant": "true", **QUICK}.items():
                part, _, key = name.partition(".")
                f.write(f"[{part}]\n\t{key} = {value}\n")

    def _drop(self) -> None:
        """リモートと、seed が使う写しを消す(残すと、seed の側が、履歴が書き直されたと見て止まる)。"""
        for path in (self.remote, self.dir / "home-seed"):
            if path.exists():
                shutil.rmtree(path, onerror=repo_module._force_remove)

    def rewrite(self, *files: dict[str, str | None], back: str = "") -> str:
        """main の履歴を書き直す。back のコミット(空なら、つながりの無い履歴)の上に、files を 1 つずつ積み直す。返すのは、新しい先端。"""
        with swapped(LLM_WIKI_HOME=str(self.dir / f"home-rewrite-{len(list(self.dir.glob('home-rewrite-*')))}")):
            repo = Repo(self.url)
            repo.ensure_clone()
            tree = Tree(repo, back or None)
            for some in files:
                for path, text in some.items():
                    tree.remove(path) if text is None else tree.write(path, text)
                tree.save("rewrite\n", ("someone", "someone@example.com"))
            repo.git("push", "--quiet", "--force", "origin", f"{tree.commit}:refs/heads/main")
            return tree.commit

    def restore(self, commit: str) -> None:
        """書き直した main を、前の先端に戻す。"""
        git("update-ref", "refs/heads/main", commit, cwd=self.remote)

    def pc(self, user: str, **kwargs) -> Pc:
        pc = Pc(self, user)
        self.pcs.append(pc)
        return pc.set_up(**kwargs)

    def seed(self, files: dict[str, str | None]) -> str:
        """道具を通さずに、main に直接コミットする。"""
        with swapped(LLM_WIKI_HOME=str(self.dir / "home-seed")):
            repo = Repo(self.url)
            repo.ensure_clone()
            with repo.lock():
                repo.sync()
            tree = Tree(repo, repo.tip())
            for path, text in files.items():
                tree.remove(path) if text is None else tree.write(path, text)
            tree.save("seed\n", ("someone", "someone@example.com"))
            reason = repo.push(tree.commit)
            if reason:
                raise AssertionError(reason)
            return tree.commit

    def start(self) -> None:
        """最初の中身と、scope を 2 つ置く。"""
        if World._seeded:
            self._drop()
            shutil.copytree(World._seeded, self.remote)
            return
        template = PLUGIN / "page-repo"
        files = {p.relative_to(template).as_posix(): p.read_text(encoding="utf-8") for p in template.rglob("*") if p.is_file()}
        self.seed({**files, "wiki/render/.gitkeep": "", "wiki/net/.gitkeep": ""})
        keep = Path(tempfile.mkdtemp(prefix="llm-wiki-seed-"))
        atexit.register(shutil.rmtree, keep, onerror=repo_module._force_remove)
        World._seeded = keep / "team-wiki.git"
        shutil.copytree(self.remote, World._seeded)

    def rules(self, files: dict[str, str | None], afresh: bool = False) -> str:
        """道具を通さずに、`rules` ブランチに直接コミットする。afresh なら、つながらない履歴で作り直す。"""
        there = git("rev-parse", "--verify", "--quiet", "refs/heads/rules", cwd=self.remote, check=False)
        rows = [b"commit refs/heads/rules\ncommitter someone <someone@example.com> 1766397600 +0000\ndata 5\nrules\n", f"from {there}\n".encode() if there and not afresh else b""]
        for path, text in files.items():
            rows.append(f"D {path}\n".encode() if text is None else b"M 100644 inline %s\ndata %d\n%s\n" % (path.encode(), len(text.encode()), text.encode()))
        git("fast-import", "--quiet", "--force", cwd=self.remote, data=b"".join(rows))
        return git("rev-parse", "refs/heads/rules", cwd=self.remote)

    def rule(self, path: str) -> str | None:
        """`rules` ブランチにあるファイルの中身。無ければ None。"""
        done = subprocess.run(["git", "show", f"rules:{path}"], cwd=self.remote, capture_output=True)
        return None if done.returncode else done.stdout.decode("utf-8")

    def files(self) -> list[str]:
        return git("ls-tree", "-r", "--name-only", "main", cwd=self.remote).splitlines()

    def read(self, name: str) -> str:
        path = name if name.startswith("wiki/") else f"wiki/{name}.md"
        return git("show", f"main:{path}", cwd=self.remote) + "\n"

    def doc(self, name: str) -> Doc:
        return Doc.parse(self.read(name))

    @contextmanager
    def out_of_reach(self, *names: str) -> Iterator[None]:
        """取り込みと push は通るのに、main にある、このページと根拠(か、この番号)の中身だけを取り寄せられない。"""
        lost, real = self._numbers(names), Repo.read_blobs
        with mock.patch.object(Repo, "read_blobs", lambda repo, oids: {oid: data for oid, data in real(repo, oids).items() if oid not in lost}):
            yield

    @contextmanager
    def silent(self, *names: str) -> Iterator[list[str]]:
        """つながったまま、このページと根拠の中身だけ、返事が来ずに時間切れになる。返す一覧には、待つたびに 1 つ足す。"""
        lost, real, waits = self._numbers(names), Repo.git, []

        def slow(repo: Repo, *args: str, **kwargs) -> repo_module.Done:
            if (args == ("cat-file", "--batch") or "fetch" in args and "--stdin" in args) and any(oid.encode() in kwargs["data"] for oid in lost):
                waits.append("fetch" if "fetch" in args else args[0])
                raise GitError(args, -1, "180 秒待っても終わらなかった")
            done = real(repo, *args, **kwargs)
            return done._replace(stdout=re.sub("|".join(lost).encode(), b"", done.stdout)) if "--batch-all-objects" in args else done
        with mock.patch.object(Repo, "git", slow):
            yield waits

    def _numbers(self, names: tuple[str, ...]) -> set[str]:
        return {name if re.fullmatch("[0-9a-f]{40}", name) else git("rev-parse", f"main:{name if name.startswith('wiki/') else f'wiki/{name}.md'}", cwd=self.remote) for name in names}

    def commits(self) -> int:
        return int(git("rev-list", "--count", "main", cwd=self.remote))

    def close(self) -> None:
        shutil.rmtree(self.dir, onerror=repo_module._force_remove)


class WikiTest(unittest.TestCase):
    """main に最初の中身が入った wiki から始める。"""

    started = True

    def setUp(self) -> None:
        self.world = World(self.started)
        self.addCleanup(self.world.close)
        self.config = plain(load_config())
        self.now = parse_time(NOW)
        if self.started:
            self.world.start()

    def assertState(self, reply: Reply, state: str) -> Reply:
        self.assertEqual(reply.state, state, reply)
        return reply
