"""本物の失敗: サーバーのフックが断る・プロセスが強制終了される・ディスクがいっぱいになる・大勢が同時に書く。

ほかのテストは、失敗したことにした返事を差し替えて、その後の流れを見る。ここでは、git とプロセスを本当に失敗させる。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
import unittest
from collections import Counter
from pathlib import Path
from typing import Callable
from unittest import mock

from helpers import APART, BY, MARK, ROOT, SCRIPTS, Pc, Reply, evidence, git, page, repo_module
from llm_wiki.repo import Repo
from test_publish import THREE, PublishCase

NAME = "common/build/foo"
# wiki.py を動かす別のプロセス。PC の中身が変わる所(ファイルの書き込み・置き換え・削除、書く git)を数え、at 番目で失敗する。
# kill なら、その場で強制終了する(後片付けは何も動かない)。full なら、そこから後の書き込みが、空き不足で全部失敗する
FAULTY = """
import os, pathlib, signal, sys
sys.path[:0] = [sys.argv.pop(1), sys.argv.pop(1)]
how, at, log = sys.argv.pop(1), int(sys.argv.pop(1)), pathlib.Path(sys.argv.pop(1))
import helpers, wiki
from llm_wiki import repo, session
session.load_config = lambda real=session.load_config: helpers.plain(real())
seen = 0

def step(name):
    global seen
    seen += 1
    if seen == at:
        log.write_text(name, encoding="utf-8")
        if how == "kill":
            os.kill(os.getpid(), signal.SIGTERM if os.name == "nt" else signal.SIGKILL)
    return how == "full" and seen >= at

def wrapped(module, name, after):
    real = getattr(module, name)
    def call(*args, **kwargs):
        if not after and step(name):
            raise OSError(28, "No space left on device")
        out = real(*args, **kwargs)
        if after:
            step(name)
        return out
    setattr(module, name, call)

wrapped(os, "fsync", False)
if how == "kill":
    wrapped(os, "replace", True)
    wrapped(pathlib.Path, "unlink", True)  # os.unlink は、Python 3.10 の Path が、読み込んだ時のものを持ち続ける
real_git, WRITES = repo.run_git, {"hash-object", "mktree", "commit-tree", "update-ref", "fetch", "push"}

def run_git(args, *rest, **kwargs):
    args = list(args)
    name = next((a for a in args if a in WRITES), "")
    if name and step("git " + name) and name != "push":
        done = repo.Done(128, b"", b"fatal: unable to write file: No space left on device")
        if kwargs.get("check", True):
            raise repo.GitError(tuple(args), done.code, done.error())
        return done
    out = real_git(args, *rest, **kwargs)
    if name and how == "kill":
        step("after git " + name)
    return out

repo.run_git = run_git
sys.exit(wiki.main())
"""


class HookTest(PublishCase):
    """サーバーのフックが、本当に断る。"""

    def setUp(self) -> None:
        super().setUp()
        used = Path(git("rev-parse", "--git-path", "hooks", cwd=self.world.remote))
        if (self.world.remote / used).resolve() != (self.world.remote / "hooks").resolve():
            self.skipTest("この PC の git は、リポジトリに置いたフックを呼ばない設定になっている(GitHub の検査では動く)")

    def hook(self, name: str, body: str) -> None:
        file = self.world.remote / "hooks" / name
        file.parent.mkdir(exist_ok=True)
        file.write_bytes(f"#!/bin/sh\n{body}\n".encode())
        file.chmod(0o755)

    def refuse(self, word: str, hook: str = "pre-receive") -> None:
        """word を含むコミットが混ざっていれば断る。"""
        check = f"if git log -p \"$old..$new\" | grep -q {word}; then echo \"使えない言葉がある: {word}\" >&2; exit 1; fi"
        self.hook(hook, f"while read old new ref; do {check}; done" if hook == "pre-receive" else f"old=$2; new=$3; {check}")

    def test_one_bad_change_does_not_block_the_others(self) -> None:
        for i, hook in enumerate(("pre-receive", "update")):
            with self.subTest(hook=hook):
                a = self.world.pc("alice")
                bad = a.save(evidence(body="NGWORD"), page(f"common/bad{i}", title=f"だめな方 {i}", keywords=f"bad{i}"))
                good = a.save(evidence(), page(f"common/good{i}", title=f"よい方の話 {i}", keywords=f"good{i}"))
                words = a.review(bad), a.review(good)
                self.refuse("NGWORD", hook)
                reply = self.assertState(a.approve(bad, words[0]), "pending")
                self.assertIn("使えない言葉がある: NGWORD", reply)
                self.assertState(a.approve(good, words[1]), "published")
                self.assertIn(f"wiki/common/good{i}.md", self.world.files())
                self.assertNotIn(f"wiki/common/bad{i}.md", self.world.files())
                self.assertEqual(a.outbox(), [])
                self.assertIn(f"{bad.id}(errors): common/bad{i} — サーバーが受け取らなかった", a.wiki("status"))
                fixed = a.save(evidence(body="> ok"), draft=bad.id)
                self.assertState(a.approve(fixed), "published")
                self.assertNotIn("NGWORD", git("log", "-p", "main", cwd=self.world.remote))
                (self.world.remote / "hooks" / hook).unlink()

    def test_nothing_is_lost_while_everything_is_refused(self) -> None:
        a = self.world.pc("alice")
        replies = [a.save(evidence(), page(f"common/p{i}", title=f"題 {i}{i}{i}", keywords=f"k{i}")) for i in range(3)]
        words = [a.review(r) for r in replies]
        self.hook("pre-receive", "echo '書ける人は決まっている' >&2; exit 1")
        for reply, word in zip(replies, words):
            self.assertIn("書ける人は決まっている", self.assertState(a.approve(reply, word), "pending"))
        self.assertEqual((len(a.outbox()), self.world.commits()), (3, 1))
        (self.world.remote / "hooks" / "pre-receive").unlink()
        self.retry_now(a)
        a.wiki("search", "x")
        self.assertEqual((a.outbox(), self.world.commits()), ([], 4))

    def test_beaten_while_the_server_is_receiving(self) -> None:
        """相手の印は合っていたのに、サーバーが受け取っている間に、ほかの人の分が先に入る。断られたのではなく、先を越されたと分かる。"""
        a, b = self.world.pc("alice"), self.world.pc("bob")
        a.write(evidence(), page(body=THREE))
        body = THREE.replace("[^log]", f"[^{self.stem()}]")
        reply = a.save(page("common/mine", title="自分の話", keywords="mine", body="**要点**: 自分。[^log]"), evidence())
        word = a.review(reply)
        first = git("rev-parse", "main", cwd=self.world.remote)
        b.write(page(base=b.base(NAME), body=body.replace("一つ目。", "B の文。")))
        theirs = git("rev-parse", "main", cwd=self.world.remote)
        git("update-ref", "refs/heads/kept", theirs, cwd=self.world.remote)
        self.world.restore(first)
        self.hook("pre-receive", f"[ -e raced ] && exit 0; touch raced; env -u GIT_QUARANTINE_PATH git update-ref refs/heads/main {theirs}")
        self.assertState(a.approve(reply, word), "published")
        self.assertTrue((self.world.remote / "raced").exists())
        self.assertIn("B の文。", self.world.read(NAME))
        self.assertIn("自分。", self.world.read("common/mine"))
        self.assertEqual((a.outbox(), self.world.commits()), ([], 4))

    def finished(self, trace: Path) -> None:
        """trace に記録を残している git が、孫まで全部終わるのを待つ。"""
        until = time.monotonic() + 60
        while time.monotonic() < until:
            files = list(trace.iterdir())
            if any('"push"' in f.read_text(encoding="utf-8") for f in files) and all(re.search(r'"event":"(?:atexit|signal)"', f.read_text(encoding="utf-8")) for f in files):
                return
            time.sleep(0.1)
        self.fail("前の git が終わらない")

    def test_killed_while_the_server_is_receiving(self) -> None:
        """送っている途中で AI ごと止められても、git だけが送り続けることがある。すぐにもう一度動かしても、2 回は出ない。"""
        a = self.world.pc("alice")
        for i, hook in enumerate(("pre-receive", "post-receive")):  # サーバーが受け入れる前と、受け入れた後
            with self.subTest(hook=hook):
                reply = a.save(evidence(), page(f"common/p{i}", title=f"題 {i}{i}{i}", keywords=f"k{i}"))
                args = ["save", "--id", reply.id, "--review", a.review(reply), "--reviewer", BY]
                self.hook(hook, "[ -e go ] && exit 0; touch here; n=0; while [ ! -e go ] && [ $n -lt 60 ]; do sleep 1; n=$((n+1)); done")
                here, go, trace = self.world.remote / "here", self.world.remote / "go", self.world.dir / f"trace{i}"
                trace.mkdir()
                process = subprocess.Popen([*APART, *args], cwd=a.project, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, env={**os.environ, "LLM_WIKI_HOME": str(a.home), "GIT_TRACE2_EVENT": str(trace)})
                self.addCleanup(process.kill)
                until = time.monotonic() + 60
                while not here.exists() and time.monotonic() < until:
                    time.sleep(0.05)
                self.assertTrue(here.exists(), "サーバーまで届かなかった")
                process.kill()
                process.wait()
                again = subprocess.Popen([*APART, *args], cwd=a.project, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, env={**os.environ, "LLM_WIKI_HOME": str(a.home)})
                self.addCleanup(again.kill)
                time.sleep(1)
                go.touch()  # 前の git も、ここから先へ進む
                self.assertIn("state: published", again.communicate(timeout=100)[0].decode("utf-8"))
                self.finished(trace)  # 前の git が進み終わる前に数えると、後から 2 回目が出ても気付けない
                self.assertEqual((a.outbox(), self.world.commits()), ([], 2 + i))
                for path in (self.world.remote / "hooks" / hook, here, go):
                    path.unlink()


class FaultCase(PublishCase):
    """1 つのコマンドを、失敗する場所を 1 つずつずらしながら、最後までくり返す。どこで失敗しても、同じコマンドをもう一度動かせば終わる。"""

    def setUp(self) -> None:
        super().setUp()
        self.a, self.b = self.world.pc("alice"), self.world.pc("bob")
        self.places: Counter[str] = Counter()

    def keep(self) -> None:
        """今の PC とサーバーを、くり返しの初めの形として覚える。"""
        self.kept = self.world.dir / "kept"
        for path in (self.world.remote, self.a.home):
            if path.exists():
                shutil.copytree(path, self.kept / path.name)

    def back(self) -> None:
        for path in (self.world.remote, self.a.home):
            if path.exists():
                shutil.rmtree(path, onerror=repo_module._force_remove)
            if (self.kept / path.name).exists():
                shutil.copytree(self.kept / path.name, path)

    def faulty(self, how: str, at: int, *args: str, stdin: str = "") -> tuple[Reply, str]:
        """at 番目で失敗させて動かす。返すのは、出力と、失敗した所(そこまで行かずに終われば空)。"""
        log = self.world.dir / "step"
        log.unlink(missing_ok=True)
        done = subprocess.run([sys.executable, "-c", FAULTY, str(SCRIPTS), str(ROOT / "tests"), how, str(at), str(log), *args], cwd=self.a.project, input=stdin.encode(), capture_output=True,
                              env={**os.environ, "LLM_WIKI_HOME": str(self.a.home), "LLM_WIKI_NOW": self.a.now}, timeout=100)
        self.assertNotIn(b"Traceback", done.stderr, done.stderr.decode("utf-8", "replace"))
        return Reply(done.stdout.decode("utf-8")), log.read_text(encoding="utf-8") if log.exists() else ""

    def everywhere(self, how: str, args: tuple[str, ...], check: Callable[[Reply], None], through: set[str], stdin: str = "") -> None:
        """失敗する場所ごとに、初めの形から動かして、check で続きを確かめる。through は、必ず通るはずの場所(差し替えが外れて、何も失敗しないまま終わったら気付く)。"""
        self.keep()
        for at in range(1, 200):
            self.back()
            reply, place = self.faulty(how, at, *args, stdin=stdin)
            if not place:
                self.assertLessEqual(through, set(self.places))
                return
            self.places[place] += 1
            with self.subTest(at=at, place=place):
                check(reply)
        self.fail("終わらない")

    def drafts(self) -> list[Path]:
        return sorted((self.a.repo.dir / "drafts").glob("*.json"))

    def ready(self, reply: Reply, word: str = "") -> tuple[str, ...]:
        return ("save", "--id", reply.id, "--review", word or self.a.review(reply), "--reviewer", BY)

    def left_behind(self) -> str:
        """出せずに残っている書き込みを 1 つ作る。返すのは、下書きの番号。"""
        reply = self.a.save(evidence(), page())
        args = self.ready(reply)
        self.offline(True)
        self.assertState(self.a.wiki(*args), "pending")
        self.offline(False)
        self.retry_now(self.a)
        return reply.id

    def assertTold(self, reply: Reply, line: str) -> None:
        """止まった回の返事か、後の返事に、1 回は出る。出した直後に止まれば、もう一度出てよいが、出続けはしない。"""
        later = [self.a.wiki("search", "x") for _ in range(3)]
        self.assertIn((reply + "".join(later)).count(line), (1, 2))
        self.assertNotIn(line, later[-1])

    def assertClean(self, commits: int) -> None:
        """1 回だけ公開され、手元に何も残っていない。"""
        self.assertEqual((self.a.outbox(), self.drafts(), self.world.commits()), ([], [], commits))
        self.assertNoHalves()

    def assertNoHalves(self) -> None:
        """書きかけのファイルは、しばらくたってから次に使うときに消える(今書いているかもしれない、新しいものは消さない)。"""
        halves = list(self.a.repo.dir.rglob("*.json.*.tmp"))
        with self.a.repo.lock():
            self.assertTrue(all(p.exists() for p in halves))
        for path in halves:
            os.utime(path, (time.time() - 3600,) * 2)
        with self.a.repo.lock():
            self.assertEqual([p.name for p in halves if p.exists()], [])


# どこで強制終了されても、書いたものは無くならず、2 回は出ない。1 つずつが長いので、クラスを分けて同時に動かす(run.py)
class KillWhilePublishingTest(FaultCase):
    def test_while_publishing(self) -> None:
        args = self.ready(self.a.save(evidence(), page()))

        def check(_: Reply) -> None:
            self.assertState(self.a.wiki(*args), "published")
            self.assertClean(2)
        self.everywhere("kill", args, check, {"fsync", "replace", "unlink", "git push", "after git push", "git update-ref", "git commit-tree"})


class KillWhileClashingTest(FaultCase):
    def test_while_a_clash_comes_back(self) -> None:
        self.b.write(evidence(), page())
        s = self.stem()
        reply = self.a.save(page(base=self.a.base(NAME), body=f"**要点**: A の文。[^{s}]"))
        args = self.ready(reply)
        self.b.write(page(base=self.b.base(NAME), body=f"**要点**: B の文。[^{s}]"))

        def check(_: Reply) -> None:
            self.assertState(self.a.wiki(*args), "conflict")
            self.assertIn("A の文。", self.a.wiki("save", "--id", reply.id))
            self.assertIn("B の文。", self.world.read(NAME))
            self.assertEqual((self.a.outbox(), len(self.drafts()), self.world.commits()), ([], 1, 3))
        self.everywhere("kill", args, check, {"fsync", "replace", "after git fetch", "git update-ref"})


class KillWhileOfflineTest(FaultCase):
    def test_while_keeping_what_cannot_be_sent(self) -> None:
        args = self.ready(self.a.save(evidence(), page()))
        away = self.world.dir / "away"
        shutil.copytree(self.world.remote, away)
        shutil.rmtree(self.world.remote, onerror=repo_module._force_remove)

        def check(_: Reply) -> None:
            self.assertState(self.a.wiki(*args), "pending")
            shutil.copytree(away, self.world.remote)
            self.retry_now(self.a)
            self.a.wiki("search", "x")
            self.assertClean(2)
        self.everywhere("kill", args, check, {"fsync", "replace", "unlink", "git commit-tree"})


class KillWhileResendingTest(FaultCase):
    def test_while_sending_what_was_left(self) -> None:
        self.left_behind()

        def check(reply: Reply) -> None:
            self.retry_now(self.a)
            self.assertTold(reply, f"前に出せなかった分を出した: {NAME}\n")
            self.assertClean(2)
        self.everywhere("kill", ("search", "x"), check, {"fsync", "replace", "unlink", "git push", "after git push", "git update-ref"})


class KillWhileCancellingTest(FaultCase):
    def test_while_cancelling(self) -> None:
        number = self.left_behind()

        def check(_: Reply) -> None:
            self.a.wiki("discard", number)
            self.a.wiki("search", "x")
            self.assertClean(1)
        self.everywhere("kill", ("discard", number), check, {"fsync", "replace", "unlink"})


class StoppedCase(FaultCase):
    """届いたかが分からない分を、つながらない間に直すか取り消した後、つながって片付けるとき。直す前の文章は、どこで止まっても出ない。"""

    def stopped(self, *args: str, stdin: str = "") -> str:
        reply = self.a.save(evidence(), page())
        ready = self.ready(reply)
        with mock.patch.object(Repo, "push", lambda *_: self.offline(True) or "fatal: the remote end hung up unexpectedly"):
            self.assertState(self.a.wiki(*ready), "pending")
        self.assertIn("もう出さない", self.assertState(self.a.wiki(*(a.replace("番号", reply.id) for a in args), stdin=stdin), "errors"))
        self.offline(False)
        self.retry_now(self.a)
        return reply.id


class KillWhileDroppingTest(StoppedCase):
    def test_while_cancelling_what_was_tried(self) -> None:
        self.stopped("discard", "番号")

        def check(reply: Reply) -> None:
            self.retry_now(self.a)
            self.assertTold(reply, f"取り消しを頼まれていた書き込み({NAME})は、届いていなかったので、公開せずに取り消した")
            self.assertClean(1)
        self.everywhere("kill", ("search", "x"), check, {"fsync", "replace", "unlink"})


class KillWhilePuttingBackTest(StoppedCase):
    def test_while_putting_back_what_was_tried(self) -> None:
        number = self.stopped("save", "--id", "番号", stdin="\n".join([f"===== {MARK} draft あ", page(body="**要点**: 直した。[^log]"), f"===== {MARK} end", ""]))

        def check(reply: Reply) -> None:
            self.retry_now(self.a)
            self.assertTold(reply, f"直しか `--later` を渡されていた書き込み({NAME})は、届いていなかったので、公開せずに下書きに戻した")
            self.assertEqual((self.a.outbox(), [p.stem for p in self.drafts()], self.world.commits()), ([], [number], 1))
            self.assertState(self.a.save(page(body="**要点**: 直した。[^log]"), draft=number), "review")
        self.everywhere("kill", ("search", "x"), check, {"fsync", "replace", "unlink"})


class FullDiskTest(FaultCase):
    """途中からディスクがいっぱいになっても、空きができれば続けられる。"""

    def test_while_publishing(self) -> None:
        args = self.ready(self.a.save(evidence(), page()))

        def check(reply: Reply) -> None:
            self.assertIn("No space left on device", reply)
            self.assertState(self.a.wiki(*args), "published")
            self.assertClean(2)
        self.everywhere("full", args, check, {"fsync", "git push", "git update-ref", "git commit-tree"})

    def test_while_a_clash_comes_back(self) -> None:
        self.b.write(evidence(), page())
        s = self.stem()
        number = self.a.save(page(base=self.a.base(NAME), body=f"**要点**: A の文。[^{s}]"))
        args = self.ready(number)
        self.b.write(page(base=self.b.base(NAME), body=f"**要点**: B の文。[^{s}]"))

        def check(reply: Reply) -> None:
            self.assertIn("No space left on device", reply)
            self.assertState(self.a.wiki(*args), "conflict")
            self.assertIn("A の文。", self.a.wiki("save", "--id", number.id))
            self.assertEqual((self.a.outbox(), len(self.drafts()), self.world.commits()), ([], 1, 3))
        self.everywhere("full", args, check, {"fsync", "git fetch", "git update-ref"})

    def test_while_a_draft_is_handed_in(self) -> None:
        self.a.wiki("search", "x")
        text = "\n".join([f"===== {MARK} draft あ", evidence(), page(), f"===== {MARK} end", ""])

        def check(reply: Reply) -> None:
            self.assertIn("No space left on device", reply)
            left = [p.stem for p in self.drafts()]
            self.assertLessEqual(len(left), 1)
            if left:  # 受け取ってあるなら、番号が分かり、そこから続けられる
                self.assertIn(left[0], self.a.wiki("status"))
            again = self.a.wiki("save", "--id", left[0]) if left else self.a.save(evidence(), page())
            self.assertState(self.a.approve(self.assertState(again, "review")), "published")
            self.assertClean(2)
        self.everywhere("full", ("save", "--by", BY), check, {"fsync"}, stdin=text)

    def test_while_sending_what_was_left(self) -> None:
        self.left_behind()

        def check(reply: Reply) -> None:
            self.retry_now(self.a)
            self.assertTold(reply, f"前に出せなかった分を出した: {NAME}\n")
            self.assertClean(2)
        self.everywhere("full", ("search", "x"), check, {"fsync", "git push", "git update-ref", "git commit-tree"})


@unittest.skipIf(os.name == "nt", "Windows には、書ける大きさの上限が無い")
class SizeLimitTest(FaultCase):
    """OS が、大きいファイルの書き込みを本当に断る。Python だけでなく、git と SQLite も途中で失敗する。"""

    def limited(self, size: int, *args: str) -> Reply:
        run = f"import resource, os, sys; resource.setrlimit(resource.RLIMIT_FSIZE, ({size}, {size})); os.execv(sys.executable, sys.argv[1:])"
        done = subprocess.run([sys.executable, "-c", run, *APART, *args], cwd=self.a.project, stdin=subprocess.DEVNULL, capture_output=True, env={**os.environ, "LLM_WIKI_HOME": str(self.a.home)}, timeout=100)
        self.assertNotIn(b"Traceback", done.stderr, done.stderr.decode("utf-8", "replace"))
        return Reply(done.stdout.decode("utf-8"))

    def sizes(self, args: tuple[str, ...], check: Callable[[Reply], None]) -> None:
        self.keep()
        states = Counter()
        for size in (0, 50, 100, 200, 300, 500, 1000, 2000, 4000, 8000, 16000, 30000, 1000000):
            self.back()
            with self.subTest(size=size):
                reply = self.limited(size, *args)
                states[reply.state] += 1
                check(reply)
        self.assertGreater(len(states), 1, states)  # 失敗した回と、通った回の両方がある

    def test_while_publishing(self) -> None:
        args = self.ready(self.a.save(evidence(), page()))

        def check(reply: Reply) -> None:
            self.assertIn(reply.state, ("error", "errors", "git_error", "pending", "published"), reply)
            self.assertNotRegex(reply, r"失敗した: -?\d+\b")  # 番号だけを見せない
            self.retry_now(self.a)
            self.assertState(self.a.wiki(*args), "published")
            self.assertClean(2)
        self.sizes(args, check)

    def test_while_searching(self) -> None:
        long = "\n".join(f"- {i} 番目。{'くり返しの多い長い行、' * 20}[^log]" for i in range(60))  # git の中では小さく縮み、索引では縮まない
        self.b.write(evidence(), page(body=f"**要点**: 長い。[^log]\n\n{long}"))

        def check(reply: Reply) -> None:
            self.assertTrue(NAME in reply or reply.state in ("error", "git_error"), reply)
            self.assertIn(NAME, self.a.wiki("search", "LNK2019"))
        self.sizes(("search", "LNK2019"), check)
        for size in (60000, 100000):  # ページは取り寄せられて、索引だけが書けない
            self.back()
            with self.subTest(size=size):
                self.assertIn("当たり 1 件", self.limited(size, "search", "LNK2019"))


class CrowdTest(PublishCase):
    """大勢が、それぞれの PC から、同時に書く。だれの文章も、公開されているか、その人の PC に残っているかのどちらかになる。"""

    PEOPLE = 16

    def settle(self, pcs: list[Pc]) -> None:
        """順番が来ずに残った分を、それぞれが次に使ったときに出す。"""
        for _ in range(3):
            for pc in pcs:
                if pc.outbox():
                    self.retry_now(pc)
                    pc.wiki("search", "x")

    def test_everyone_writes_a_new_page(self) -> None:
        pcs = [self.world.pc(f"user{i}") for i in range(self.PEOPLE)]
        ready = [pc.save(evidence(), page(f"common/p{i}", title=f"題 {i}-{i}-{i}", keywords=f"k{i}")) for i, pc in enumerate(pcs)]
        states = Counter(Reply(text).state for text in self.run_together(list(zip(pcs, ready))))
        self.assertLessEqual(set(states), {"published", "pending"}, states)
        self.settle(pcs)
        self.assertEqual([f"wiki/common/p{i}.md" in self.world.files() for i in range(self.PEOPLE)], [True] * self.PEOPLE)
        self.assertEqual((self.world.commits(), sum(len(pc.outbox()) for pc in pcs)), (self.PEOPLE + 1, 0))

    def test_everyone_changes_the_same_page(self) -> None:
        """半分は同じ文を、半分はそれぞれ別の所を直す。"""
        pcs = [self.world.pc(f"user{i}") for i in range(self.PEOPLE)]
        half = self.PEOPLE // 2
        body = "**要点**: a。[^log]\n\n" + "\n\n".join(f"- 場所{i}。[^log]" for i in range(self.PEOPLE))
        pcs[0].write(evidence(), page(body=body))
        body = body.replace("[^log]", f"[^{self.stem()}]")
        ready = [pc.save(page(base=pc.base(NAME), body=body.replace("要点**: a。" if i < half else f"場所{i}。", f"要点**: 声{i}番。" if i < half else f"声{i}番。"))) for i, pc in enumerate(pcs)]
        states = Counter(Reply(text).state for text in self.run_together(list(zip(pcs, ready))))
        self.assertLessEqual(set(states), {"published", "pending", "conflict", "review"}, states)
        self.assertEqual(states["published"], 1, states)  # 2 人目からは、合わせた文章をだれも読んでいないか、ぶつかっている
        self.settle(pcs)
        text = self.world.read(NAME)
        for i, (pc, reply) in enumerate(zip(pcs, ready)):
            with self.subTest(person=i):
                if f"声{i}番" not in text:
                    self.assertIn(json.dumps(f"声{i}番")[1:-1], (pc.repo.dir / "drafts" / f"{reply.id}.json").read_text(encoding="utf-8"))
        # それぞれが続きをすると、別の所を直した分は全部入り、同じ文は 1 人の分だけが残る
        for pc, reply in list(zip(pcs, ready))[half:]:
            if (pc.repo.dir / "drafts" / f"{reply.id}.json").exists():
                self.assertState(pc.approve(pc.wiki("save", "--id", reply.id)), "published")
        text = self.world.read(NAME)
        self.assertEqual([i for i in range(half, self.PEOPLE) if f"声{i}番" not in text], [])
        self.assertLessEqual(sum(f"声{i}番" in text for i in range(half)), 1)
