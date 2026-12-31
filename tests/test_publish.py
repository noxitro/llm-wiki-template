"""同時に書く・通信できない・断られる・途中で落ちる、のときに、何も失わず、二重にもならないこと。"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import unittest
from unittest import mock

from helpers import APART, BY, MARK, NOW, ROOT, SCRIPTS, WikiTest, evidence, git, page, repo_module, section
import wiki_admin
from llm_wiki import publish as publish_module, save
from llm_wiki.common import write_text
from llm_wiki.repo import MAIN, VIEW, Busy, Done, Repo, file_lock

THREE = "**要点**: a。[^log]\n\n- 一つ目。[^log]\n\n- 二つ目。[^log]"
# wiki.py を動かす別のプロセス。渡された分を手元のページに当て終えたら、印のファイルを置く
MARKED = """
import pathlib, sys
sys.path[:0] = [sys.argv.pop(1), sys.argv.pop(1)]
mark = pathlib.Path(sys.argv.pop(1))
import helpers, wiki
from llm_wiki import save, session
session.load_config = lambda real=session.load_config: helpers.plain(real())
real = save.build
save.build = lambda *args, **kwargs: (real(*args, **kwargs), mark.touch())[0]
sys.exit(wiki.main())
"""


class PublishCase(WikiTest):
    def stem(self, name: str = "common/build/foo", at: int = 0) -> str:
        return self.world.doc(name).get("sources")[at]["id"]

    def stem_of(self, pc, name: str) -> str:
        return re.search(r"\[\^(log-\w+)\]", pc.wiki("show", name)).group(1)

    def offline(self, on: bool) -> None:
        gone = self.world.dir / "gone"
        self.world.remote.rename(gone) if on else gone.rename(self.world.remote)

    def retry_now(self, pc) -> None:
        """出せなかった後の、待ち時間を飛ばす。"""
        pc.repo.update_state(retry_after=0)

    def run_together(self, jobs: list) -> list[str]:
        """審査まで済んだ下書きを、別々のプロセスで同時に出す。jobs は (pc, save の返事)。"""
        running = []
        for pc, reply in jobs:
            running.append((pc, [*APART, "save", "--id", reply.id, "--review", pc.review(reply), "--reviewer", BY]))
        started = [subprocess.Popen(args, cwd=pc.project, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, env={**os.environ, "LLM_WIKI_HOME": str(pc.home)}) for pc, args in running]
        return [p.communicate(timeout=100)[0].decode("utf-8") for p in started]


class TogetherTest(PublishCase):
    def test_two_people_change_different_sentences(self) -> None:
        a, b = self.world.pc("alice"), self.world.pc("bob")
        a.write(evidence(), page(body=THREE))
        body = THREE.replace("[^log]", f"[^{self.stem()}]")
        first = a.save(evidence("mine"), page(base=a.base("common/build/foo"), body=body.replace("一つ目。", "A が直した。[^mine]"), tags="msvc, a"))
        second = b.save(evidence("yours"), page(base=b.base("common/build/foo"), body=body.replace("二つ目。", "B が直した。[^yours]"), tags="b", description="B の説明。"))
        self.assertState(a.approve(first), "published")
        self.assertState(b.approve(second), "published")
        text, doc = self.world.read("common/build/foo"), self.world.doc("common/build/foo")
        self.assertIn("A が直した", text)
        self.assertIn("B が直した", text)
        self.assertEqual((doc.get("tags"), doc.get("description")), (["a", "b"], "B の説明。"))
        self.assertEqual(len(doc.get("sources")), 3)
        self.assertEqual((doc.get("generated")["x-llm-wiki-user"], doc.get("generated")["x-llm-wiki-with"]), ("bob", ["alice"]))

    def test_the_later_one_rewrites_the_same_sentence(self) -> None:
        a, b = self.world.pc("alice"), self.world.pc("bob")
        a.write(evidence(), page())
        s = self.stem()
        ours = [pc.save(page(base=pc.base("common/build/foo"), body=f"**要点**: {pc.user} の文。[^{s}]")) for pc in (a, b)]
        token = b.review(ours[1])  # 審査が済んだ後に、先を越される
        self.assertState(a.approve(ours[0]), "published")
        reply = self.assertState(b.approve(ours[1], token), "conflict")
        self.assertEqual(b.outbox(), [])
        fixed = b.save(page(base=b.base("common/build/foo"), body=f"**要点**: alice と bob の文。[^{s}]"), draft=reply.id)
        self.assertState(b.approve(fixed), "published")
        self.assertIn("alice と bob の文", self.world.read("common/build/foo"))

    def test_the_number_alone_does_not_settle_a_clash(self) -> None:
        """審査の前にぶつかったときも、base の番号だけを替えて、相手の文章を消すことはできない。"""
        a, b, name = self.world.pc("alice"), self.world.pc("bob"), "common/build/foo"
        b.write(evidence(), page(body=THREE))
        old, body = a.base(name), THREE.replace("[^log]", f"[^{self.stem()}]")
        b.write(page(base=b.base(name), body=body.replace("一つ目。", "B の文。")))
        reply = self.assertState(a.save(page(base=old, body=body.replace("一つ目。", "A の文。"))), "conflict")
        self.assertIn("base だけ", self.assertState(a.save(page(base=a.base(name), body=None), draft=reply.id), "errors"))
        self.assertIn("B の文", self.world.read(name))

    def test_two_people_change_the_same_item(self) -> None:
        a, b, name = self.world.pc("alice"), self.world.pc("bob"), "common/build/foo"
        b.write(evidence(), page())
        old = a.base(name)
        b.write(page(base=b.base(name), body=None, description="B の説明。"))
        reply = self.assertState(a.save(page(base=old, body=None, description="A の説明。", valid_days="30")), "conflict")
        self.assertEqual(self.world.doc(name).get("description"), "B の説明。")
        # 書き直していない項目で、相手の直しを消さない。番号を替えるなら、全部を書き直すか、取り消してから書く
        again = page(base=a.base(name), body=None, valid_days="30")
        self.assertIn("base だけ", self.assertState(a.save(again, draft=reply.id), "errors"))
        self.assertState(a.save(f"===== {MARK} remove page {name}", again, draft=reply.id), "published")
        doc = self.world.doc(name)
        self.assertEqual((doc.get("description"), doc.get("x-llm-wiki-valid-days")), ("B の説明。", 30))

    def test_items_rewritten_after_a_clash(self) -> None:
        a, b, name = self.world.pc("alice"), self.world.pc("bob"), "common/build/foo"
        b.write(evidence(), page())
        old = a.base(name)
        b.write(page(base=b.base(name), body=None, description="B の説明。"))
        reply = self.assertState(a.save(page(base=old, body=None, description="A の説明。", valid_days="30")), "conflict")
        self.assertState(a.approve(a.save(page(base=a.base(name), body=None, description="A と B の説明。", valid_days="30"), draft=reply.id)), "published")
        doc = self.world.doc(name)
        self.assertEqual((doc.get("description"), doc.get("x-llm-wiki-valid-days")), ("A と B の説明。", 30))
        # 本文だけを足しても、項目を書き直したことにはならない
        old = a.base(name)
        b.write(page(base=b.base(name), body=None, description="B の説明 2。"))
        reply = self.assertState(a.save(page(base=old, body=None, description="A の説明 2。")), "conflict")
        again = page(base=a.base(name), body=f"**要点**: 直した。[^{self.stem()}]")
        got = a.save(again, draft=reply.id)
        if got.state == "review":
            a.approve(got)
        self.assertEqual(self.world.doc(name).get("description"), "B の説明 2。")

    def test_only_the_number_is_replaced_before_a_clash(self) -> None:
        """ぶつかったと言われる前に読み直し、番号だけを替えても、その間に入った相手の直しを消さない。止めたら、前に渡した分を見せる。"""
        a, b, name = self.world.pc("alice"), self.world.pc("bob"), "common/build/foo"
        b.write(evidence(), page())
        reply = self.assertState(a.save(page(base=a.base(name), body=None, valid_days="30", confidence="高")), "errors")
        self.assertState(b.save(page(base=b.base(name), body=None, valid_days="90")), "published")
        again = self.assertState(a.save(page(base=a.base(name), body=None, confidence="◎"), draft=reply.id), "errors")
        self.assertIn("base だけ", again)
        self.assertIn("valid_days: 30", again)
        self.assertEqual(self.world.doc(name).get("x-llm-wiki-valid-days"), 90)
        self.assertState(a.save(page(base=a.base(name), body=None, confidence="◎", valid_days="60"), draft=reply.id), "published")

    def test_rewritten_with_a_number_that_is_missing_or_wrong(self) -> None:
        """全部を書き直した回に、番号を書き忘れるか写し間違えても、最初に読んだ番号は忘れない。読み直した番号だけなら止め、最初に読んだ番号なら合わせる。"""
        a, b, name = self.world.pc("alice"), self.world.pc("bob"), "common/build/foo"
        b.write(evidence(), page(body=THREE))
        old, body = a.base(name), THREE.replace("[^log]", f"[^{self.stem()}]")
        reply = self.assertState(a.save(page(base=old, body=body.replace("一つ目。", "A の文。"))), "review")
        b.write(page(base=b.base(name), body=body.replace("二つ目。", "B の文。")))
        for wrong in ("", old[:12], old[::-1]):
            with self.subTest(base=wrong):
                self.assertState(a.save(page(base=wrong, body=body.replace("一つ目。", "A の文 2。")), draft=reply.id), "errors")
                self.assertIn("base だけ", self.assertState(a.save(page(base=a.base(name), body=None), draft=reply.id), "errors"))
        self.assertState(a.save(page(base="", body=body.replace("一つ目。", "A の文 2。")), draft=reply.id), "errors")
        self.assertState(a.approve(a.save(page(base=old, body=None), draft=reply.id)), "published")
        self.assertIn("A の文 2。", self.world.read(name))
        self.assertIn("B の文。", self.world.read(name))


class TogetherPlaceTest(PublishCase):
    """同時に、移す・同じ場所に作る・確かめる・まとめる。"""

    def test_items_rewritten_with_a_wrong_number(self) -> None:
        """期限は審査なしで公開されるので、ここで止めないと、だれも気づかない。"""
        a, b, name = self.world.pc("alice"), self.world.pc("bob"), "common/build/foo"
        b.write(evidence(), page())
        old = a.base(name)
        reply = self.assertState(a.save(page(base=old, body=None, valid_days="30", confidence="高")), "errors")
        self.assertState(b.save(page(base=b.base(name), body=None, valid_days="90")), "published")
        self.assertState(a.save(page(base=old[::-1], body=None, valid_days="30", confidence="◎"), draft=reply.id), "errors")
        self.assertIn("base だけ", self.assertState(a.save(page(base=a.base(name), body=None), draft=reply.id), "errors"))
        self.assertEqual(self.world.doc(name).get("x-llm-wiki-valid-days"), 90)

    def test_a_page_that_moves_with_a_wrong_number(self) -> None:
        """移してから直すページの番号は、移す前の場所で読んだもの。だれも触っていなければ、正しい番号だけで進める。"""
        a, b, old, new = self.world.pc("alice"), self.world.pc("bob"), "common/build/foo", "common/link/foo"
        b.write(evidence(), page())
        read = a.base(old)
        move = lambda number: section("move", old, base=number, to=new)
        for n, (wrong, touched) in enumerate(((read[:12], True), (read[::-1], False))):
            with self.subTest(base=wrong, touched=touched):
                reply = self.assertState(a.save(move(a.base(old)), page(new, base=wrong, body=None, valid_days="30")), "errors")
                if touched:
                    self.assertState(b.save(page(base=b.base(old), body=None, valid_days="90")), "published")
                again = a.save(move(a.base(old)), page(new, base=a.base(old), body=None), draft=reply.id)
                if touched:
                    self.assertIn("base だけ", self.assertState(again, "errors"))
                    self.assertEqual(self.world.doc(old).get("x-llm-wiki-valid-days"), 90)
                else:
                    self.assertState(again, "published")
                    self.assertEqual(self.world.doc(new).get("x-llm-wiki-valid-days"), 30)

    def test_a_page_that_moves_was_read_at_the_number_of_the_move(self) -> None:
        """読んでから渡すまでの間に変わっていても、一緒に渡した move の番号で、どの文章を読んだのかが分かる。"""
        a, b, old, new = self.world.pc("alice"), self.world.pc("bob"), "common/build/foo", "common/link/foo"
        b.write(evidence(), page())
        read = a.base(old)
        self.assertState(b.save(page(base=b.base(old), body=None, valid_days="90")), "published")
        for wrong in (read[::-1], ""):
            with self.subTest(base=wrong):
                reply = self.assertState(a.save(section("move", old, base=read, to=new), page(new, base=wrong, body=None, valid_days="30")), "errors")
                self.assertIn("base だけ", self.assertState(a.save(page(new, base=a.base(old), body=None), draft=reply.id), "errors"))
        self.assertEqual(self.world.doc(old).get("x-llm-wiki-valid-days"), 90)

    def test_two_people_make_the_same_page(self) -> None:
        a, b = self.world.pc("alice"), self.world.pc("bob")
        ours = [pc.save(evidence(), page(body=f"**要点**: {pc.user}。[^log]")) for pc in (a, b)]
        self.assertState(a.approve(ours[0]), "published")
        reply = self.assertState(b.approve(ours[1]), "conflict")
        self.assertIn("もうある", reply)
        self.assertIn("alice", self.world.read("common/build/foo"))

    def test_a_check_and_a_change_cross(self) -> None:
        a, b, c = (self.world.pc(n) for n in ("alice", "bob", "carol"))
        a.write(evidence(), page())
        s, base = self.stem(), b.base("common/build/foo")
        c.write(page(base=c.base("common/build/foo"), body=f"**要点**: 変えた。[^{s}]"))
        self.assertState(b.verify("common/build/foo", "x", base=base), "conflict")
        self.assertEqual(self.world.doc("common/build/foo").get("status"), "draft")

    def test_retire_needs_the_text_that_was_read(self) -> None:
        a, b = self.world.pc("alice"), self.world.pc("bob")
        a.write(evidence(), page())
        a.write(evidence("two"), page("common/build/bar", title="bar の描画", body="**要点**: b。[^two]", keywords="z"))
        a.write(evidence("three"), page("common/build/zoo", title="zoo の音", body="**要点**: z。[^three]", keywords="y"))
        foo, bar, zoo = a.base("common/build/foo"), a.base("common/build/bar"), a.base("common/build/zoo")
        b.write(evidence("new"), page(base=b.base("common/build/foo"), body=f"**要点**: 新しい知見。[^new] 前の。[^{self.stem()}]"))
        self.assertState(a.save(section("retire", "common/build/foo", base=foo, to="common/build/bar", to_base=bar)), "conflict")
        self.assertState(a.save(section("retire", "common/build/zoo", base=zoo, to="common/build/foo", to_base=foo)), "conflict")
        self.assertEqual(self.world.doc("common/build/foo").get("status"), "draft")

    def merging(self, writer, body: bool, stem: str) -> str:
        """「大事な事実。」が両方にあるので common/build/foo を廃止し、common/bar を残す。残す方は、ほかの所だけを直す。"""
        text = f"**要点**: 別。[^{stem}]\n\n- 大事な事実。[^{stem}]\n\n- 二つ目。[^{stem}]\n\n- 三つ目を直した。[^{stem}]"
        return writer.save(page("common/bar", base=writer.base("common/bar"), body=text if body else None, keywords="two, LNK2019"),
                           section("retire", "common/build/foo", base=writer.base("common/build/foo"), to="common/bar"))

    def test_the_kept_page_loses_the_fact_while_merging(self) -> None:
        """まとめる間に、残す方から同じ事実が消えたら、廃止する方を消さない。別の所を直しただけなので、文章は合わせられてしまう。"""
        a, b, c = (self.world.pc(n) for n in ("alice", "bob", "carol"))
        a.write(evidence(), page(body="**要点**: 大事な事実。[^log]"))
        for body, late in ((False, False), (True, False), (False, True), (True, True)):
            with self.subTest(body=body, late=late):
                both = "**要点**: 別。[^two]\n\n- 大事な事実。[^two]\n\n- 二つ目。[^two]\n\n- 三つ目。[^two]"
                a.write(evidence("two"), page("common/bar", base=a.base("common/bar"), body=both) if "wiki/common/bar.md" in self.world.files() else page("common/bar", title="別の話", keywords="two", body=both))
                s = self.stem("common/bar")
                reply = self.merging(b, body, s)
                token = b.review(reply)
                self.assertIn("三つ目", b.wiki("packet", reply.id))  # 項目だけを変えたときも、残す方の文章を審査に出す
                less = c.save(page("common/bar", base=c.base("common/bar"), body=f"**要点**: 別。[^{s}]\n\n- 二つ目。[^{s}]\n\n- 三つ目。[^{s}]"))
                if late:  # 出せないでいる間に消えた
                    self.offline(True)
                    self.assertState(b.approve(reply, token), "pending")
                    self.offline(False)
                    self.assertState(c.approve(less), "published")
                    self.retry_now(b)
                    self.assertIn(f"`save --id {reply.id}`", b.wiki("search", "x"))
                else:
                    self.assertState(c.approve(less), "published")
                    self.assertState(b.approve(reply, token), "conflict")
                self.assertEqual((self.world.doc("common/build/foo").get("status"), b.outbox()), ("draft", []))
                b.wiki("discard", reply.id)
        # 残す方がそのままなら、まとまる
        s = self.stem("common/bar")
        self.assertState(b.approve(self.merging(b, True, s)), "published")
        self.assertEqual(self.world.doc("common/build/foo").get("status"), "deprecated")
        self.assertIn("大事な事実", self.world.read("common/bar"))


class RaceTest(PublishCase):
    def test_many_pcs_at_once(self) -> None:
        pcs = [self.world.pc(f"user{i}") for i in range(6)]
        ready = [pc.save(evidence(), page(f"common/p{i}", title=f"題 {i}{i}{i}", keywords=f"k{i}")) for i, pc in enumerate(pcs)]
        out = self.run_together(list(zip(pcs, ready)))
        for pc, text in zip(pcs, out):
            if "state: pending" in text:  # 先を越され続けても、残っていて、次に使ったときに出る
                self.retry_now(pc)
                pc.wiki("search", "x")
        self.assertEqual(len([f for f in self.world.files() if f.startswith("wiki/common/p")]), 6, out)
        self.assertEqual(self.world.commits(), 7)

    def test_sessions_on_one_pc_take_turns(self) -> None:
        a = self.world.pc("alice")
        ready = [a.save(evidence(), page(f"common/p{i}", title=f"題 {i}{i}{i}", keywords=f"k{i}")) for i in range(4)]
        out = self.run_together([(a, reply) for reply in ready])
        self.assertTrue(all("state: published" in t for t in out), out)
        self.assertEqual(len([f for f in self.world.files() if f.startswith("wiki/common/p")]), 4)

    def test_rests_before_fetching_again(self) -> None:
        """取り込んだ後に休むと、休んでいる間に、また先を越される。"""
        a = self.world.pc("alice")
        reply = a.save(evidence(), page())
        token = a.review(reply)
        real, tried, others = Repo.push, [], []

        def write(_seconds: float = 0) -> None:
            others.append(1)
            with mock.patch.object(Repo, "push", real):
                self.world.seed({f"wiki/raw/2026/12/22/other-{len(others)}.md": "x"})

        def push(repo: Repo, commit: str) -> str | None:
            if not tried:
                write()
            tried.append(commit)
            return real(repo, commit)

        with mock.patch.object(Repo, "push", push), mock.patch.object(publish_module, "time", mock.Mock(wraps=time, sleep=write)):  # 休むたびに、ほかの人が書く
            self.assertState(a.approve(reply, token), "published")
        self.assertEqual((len(tried), len(others)), (2, 2))

    def test_reading_does_not_wait_long_for_a_crowd(self) -> None:
        a, b, real = self.world.pc("alice"), self.world.pc("bob"), Repo.push
        reply = a.save(evidence(), page())
        with mock.patch.object(Repo, "push", return_value="! [rejected] (stale info)") as push, mock.patch.object(publish_module, "time", mock.Mock(wraps=time, sleep=mock.Mock())) as clock:
            self.assertIn("順番が来なかった", self.assertState(a.approve(reply), "pending"))
            self.assertEqual((push.call_count, clock.sleep.call_count), (self.config["push_attempts"], self.config["push_attempts"] - 1))
            self.retry_now(a)
            push.reset_mock()
            self.assertIn("まだ出せていない書き込みがある", a.wiki("search", "LNK2019"))
            self.assertEqual(push.call_count, 2)
            # 続けて休むのは、出すことだけ。ほかの人が書いたものは、すぐに見える
            push.reset_mock()
            with mock.patch.object(Repo, "push", real):
                b.write(evidence(), page("common/other", title="別の話", keywords="zebra", description="別の話。", body="**要点**: 別。[^log]"))
            for command in (["search", "zebra"], ["list"]):
                self.assertIn("common/other", a.wiki(*command))
            push.assert_not_called()
        self.retry_now(a)
        self.assertIn("前に出せなかった分を出した", a.wiki("search", "LNK2019"))

    def test_what_was_asked_for_is_tried_as_usual(self) -> None:
        """回数を減らすのは、探すついでに出すときだけ。出し終えたら、その前に出せなかったことは言わない。"""
        a, real, most = self.world.pc("alice"), Repo.push, self.config["push_attempts"]
        scope = ("add-scope", "gpu", "--description", "計算", "--yes")

        def crowd(times: int):
            lost = iter(["! [rejected] (stale info)"] * times)
            return mock.patch.object(Repo, "push", lambda repo, commit: next(lost, None) or real(repo, commit))

        with mock.patch.object(publish_module, "time", mock.Mock(wraps=time, sleep=mock.Mock())):
            with crowd(99):
                self.assertIn("まだ公開できていない", a.admin(*scope))
            with crowd(most - 1):
                self.assertRegex(a.admin(*scope), "もうある$")
            for n in ("one", "two"):
                replies = [a.save(evidence(f"{n}{m}"), page(f"common/{n}{m}", title=f"{n}{m} の題", keywords=f"{n}{m}", body=f"**要点**: {n}{m}。[^{n}{m}]")) for m in "ab"]
                tokens = [a.review(r) for r in replies]
                with crowd(99):
                    self.assertState(a.approve(replies[0], tokens[0]), "pending")
                self.retry_now(a)
                with crowd(most):
                    told = self.assertState(a.wiki("submit") if n == "one" else a.approve(replies[1], tokens[1]), "published")
                self.assertNotIn("まだ出せていない", told)
                self.assertIn(f"wiki/common/{n}a.md", self.world.files())


class OfflineCase(PublishCase):
    def tear(self, pc) -> None:
        """写しの pack を全部、途中で切れた形にする。"""
        for file in (pc.repo.git_dir / "objects/pack").glob("*.pack"):
            file.chmod(0o600)
            file.write_bytes(file.read_bytes()[:20])


class OfflineTest(OfflineCase):
    def test_it_is_sent_at_the_next_search(self) -> None:
        a = self.world.pc("alice")
        reply = a.save(evidence(), page())
        self.offline(True)
        self.assertState(a.approve(reply), "pending")
        self.assertIn("common/build/foo", a.wiki("search", "LNK2019"))  # 出していなくても、自分は読める
        self.offline(False)
        self.assertEqual(len(a.outbox()), 1)
        self.retry_now(a)
        self.assertIn("前に出せなかった分を出した", a.wiki("search", "LNK2019"))
        self.assertEqual(a.outbox(), [])
        self.assertIn("wiki/common/build/foo.md", self.world.files())

    def test_nothing_goes_to_a_wiki_no_longer_registered(self) -> None:
        """登録を外した後は、ほかのプロジェクトの設定に従って読むだけで、残っていた書き込みを出さない。"""
        a = self.world.pc("alice")
        reply = a.save(evidence(), page())
        self.offline(True)
        self.assertState(a.approve(reply), "pending")
        self.offline(False)
        person = a.home / ".llm-wiki.json"
        registered = person.read_text(encoding="utf-8")
        person.write_text(json.dumps({**json.loads(registered), "wikis": ["https://example.com/other/wiki"]}), encoding="utf-8")
        before = self.world.files()
        with mock.patch("llm_wiki.setup.foreign_url", side_effect=lambda url: url):  # file:// は、登録した人だけが使える
            for command in (["search", "LNK2019"], ["lint"], ["show", "common/build/foo"]):
                self.retry_now(a)
                self.assertIn("書くことはできない", a.wiki(*command))
            self.assertIn("1 件(登録していないので、出さずに残してある", a.wiki("status"))
        self.retry_now(a)
        self.assertIn("render", a.admin("scopes", "--wiki", self.world.url))
        self.assertEqual((self.world.files(), len(a.outbox())), (before, 1))
        person.write_text(registered, encoding="utf-8")
        self.retry_now(a)
        self.assertIn("前に出せなかった分を出した", a.wiki("search", "LNK2019"))
        self.assertIn("wiki/common/build/foo.md", self.world.files())

    def test_reading_reuses_what_was_just_fetched_and_writing_does_not(self) -> None:
        a, b, name = self.world.pc("alice"), self.world.pc("bob"), "common/build/foo"
        b.write(evidence(), page(body=THREE))
        body = THREE.replace("[^log]", f"[^{self.stem()}]")
        a.fetch_interval = self.config["fetch_interval_seconds"]
        old = a.base(name)
        with mock.patch.object(Repo, "sync", side_effect=AssertionError("取り込み直した")):
            self.assertIn(name, a.wiki("search", "LNK2019"))
        b.write(page(base=b.base(name), body=body.replace("一つ目。", "B の文。")))
        self.assertState(a.save(page(base=old, body=body.replace("一つ目。", "A の文。"))), "conflict")

    def test_a_late_clash_goes_back_to_the_draft(self) -> None:
        """送り直しで文章がぶつかったら、何も公開せずに下書きに戻し、次に使った AI に知らせる。"""
        a, b = self.world.pc("alice"), self.world.pc("bob")
        a.write(evidence(), page())
        s = self.stem()
        reply = a.save(evidence("mine", "A の記録"), page(base=a.base("common/build/foo"), body=f"**要点**: A の文。[^{s}] [^mine]"))
        b.write(page(base=b.base("common/build/foo"), body=f"**要点**: B の文。[^{s}]"))
        self.offline(True)
        self.assertState(a.approve(reply), "pending")
        self.offline(False)
        self.retry_now(a)
        before = self.world.files()
        told = a.wiki("search", "LNK2019")
        self.assertIn(f"`save --id {reply.id}`", told)
        self.assertIn(f"- {reply.id}(conflict): common/build/foo", told)
        self.assertEqual((a.outbox(), self.world.files()), ([], before))
        self.assertIn("B の文", self.world.read("common/build/foo"))
        # 番号だけを替えて、相手の文章を消すことはできない
        self.assertIn("base だけ", self.assertState(a.save(page(base=a.base("common/build/foo"), body=None), draft=reply.id), "errors"))
        a.now = "2026-12-23T12:00:00Z"
        fixed = a.save(page(base=a.base("common/build/foo"), body=f"**要点**: A と B の文。[^{s}] [^mine]"), draft=reply.id)
        self.assertState(a.approve(fixed), "published")
        self.assertIn("A と B の文", self.world.read("common/build/foo"))
        # 日をまたいで渡し直しても、根拠は 1 つ
        self.assertEqual(len([f for f in self.world.files() if "/mine-" in f]), 1)

    def test_a_fact_that_moves_between_pages_is_never_lost(self) -> None:
        """片方のページだけを入れると、もう片方へ移した事実が、どこにも無くなる。"""
        a, b = self.world.pc("alice"), self.world.pc("bob")
        b.write(evidence(), page("common/from", title="リンクの話", body="**要点**: リンク。[^log]\n\n- 大事な事実。[^log]"))
        b.write(evidence(), page("common/to", title="描画の題", keywords="z", body="**要点**: 描画。[^log]"))
        s, t = self.stem("common/from"), self.stem("common/to")
        reply = a.save(page("common/from", base=a.base("common/from"), body=f"**要点**: リンク。[^{s}]"),
                       page("common/to", base=a.base("common/to"), body=f"**要点**: 描画。[^{t}]\n\n- 大事な事実。[^{s}]"))
        self.assertState(b.approve(b.save(page("common/to", base=b.base("common/to"), body=f"**要点**: 描画。[^{t}]\n\n- B の事実。[^{t}]"))), "published")
        self.offline(True)
        self.assertState(a.approve(reply), "pending")
        self.offline(False)
        self.retry_now(a)
        a.wiki("search", "x")
        self.assertIn("大事な事実", self.world.read("common/from"))
        self.assertIn(f"{reply.id}(conflict): common/from, common/to", a.wiki("status"))

    def test_checks_are_sent_one_by_one(self) -> None:
        """確かめた記録だけなら、合わなくなった分を外して、残りを入れる。"""
        a, b = self.world.pc("alice"), self.world.pc("bob")
        b.write(evidence(), page("common/p1", title="一つ目の題"))
        b.write(evidence(), page("common/p2", title="別の話", keywords="z"))
        a.wiki("show", "common/p1", "common/p2")
        base = {n: a.base(f"common/{n}") for n in ("p1", "p2")}
        b.write(page("common/p2", base=b.base("common/p2"), body=f"**要点**: 変えた。[^{self.stem('common/p2')}]"))
        self.offline(True)
        reply = a.save(evidence("x"), *(section("verify", f"common/{n}", base=base[n], evidence="x") for n in ("p1", "p2")))
        self.assertState(a.approve(reply), "pending")
        self.offline(False)
        self.retry_now(a)
        self.assertIn("根拠だけを common/p2 に置いた", a.wiki("search", "x"))
        self.assertEqual((self.world.doc("common/p1").get("status"), self.world.doc("common/p2").get("status")), ("stable", "draft"))
        # 見直しの作業で拾い、文章に使うと、印が外れる
        unused = self.world.doc("common/p2").get("x-llm-wiki-unused")
        self.assertIn("まだ文章に使われていない根拠", b.wiki("maintain"))
        self.assertIn(unused[0][1:], b.wiki("show", "common/p2"))
        name = unused[0].rsplit("/", 1)[1][:-3]
        b.write(page("common/p2", base=b.base("common/p2"), body=f"**要点**: 変えた。[^{name}]"), args=("--maintain",))
        self.assertIsNone(self.world.doc("common/p2").get("x-llm-wiki-unused"))

    def test_a_change_on_top_of_a_lost_one_comes_back_too(self) -> None:
        a, b = self.world.pc("alice"), self.world.pc("bob")
        a.write(evidence(), page(body=THREE))
        body = THREE.replace("[^log]", f"[^{self.stem()}]")
        first = a.save(evidence("m1"), page(base=a.base("common/build/foo"), body=body.replace("一つ目。", "A の手順 X。[^m1]")))
        b.write(page(base=b.base("common/build/foo"), body=body.replace("一つ目。", "B の手順。")))
        self.offline(True)
        self.assertState(a.approve(first), "pending")
        # 手元にだけある 1 つ目の上に、2 つ目を書く
        m1 = re.search(r"\[\^(m1-\w+)\]", a.wiki("show", "common/build/foo")).group(1)
        on_top = body.replace("一つ目。", f"A の手順 X。[^{m1}]").replace("二つ目。", "手順 X で直らないとき。[^m2]")
        self.assertState(a.approve(a.save(evidence("m2"), page(base=a.base("common/build/foo"), body=on_top))), "pending")
        self.offline(False)
        self.retry_now(a)
        a.wiki("search", "x")
        doc = self.world.doc("common/build/foo")
        self.assertNotIn("手順 X", doc.body)
        self.assertIsNone(doc.get("x-llm-wiki-unused"))
        self.assertEqual(a.wiki("status").count("(conflict): common/build/foo"), 2)
        self.assertIn("まだ公開していない書き込みが、今は無い", a.wiki("status"))

    def test_a_failed_try_is_not_repeated_at_every_search(self) -> None:
        a = self.world.pc("alice")
        a.wiki("search", "x")
        self.offline(True)
        self.assertIn("手元にある分で答える", a.wiki("search", "x"))
        with mock.patch.object(Repo, "sync", side_effect=AssertionError("取り込みに行った")):
            a.wiki("search", "x")
            self.assertIn("少し前に最新を取り込めなかった", a.wiki("list"))  # 最新を見て答えるはずの一覧と点検では、見ていないことを言う
        self.offline(False)
        self.retry_now(a)
        with file_lock(a.repo.dir / "lock", 1), mock.patch.object(repo_module, "file_lock", lambda path, timeout, real=file_lock: real(path, 0.2)):
            self.assertIn("ほかの AI が書いているので", a.wiki("list"))
        self.assertNotIn("手元にある分", a.wiki("list"))

    def test_files_left_empty_by_a_power_failure(self) -> None:
        """書いた直後に電源が落ちると、git が置いたばかりのファイルが、空で残ることがある。未公開の分は outbox から置き直す。"""
        for submit in ("auto", "manual"):
            with self.subTest(submit=submit):
                a = self.world.pc("alice", submit=submit)
                reply = a.save(evidence(submit), page(f"common/{submit}", title=submit, keywords=submit, body=f"**要点**: {submit} の文。[^{submit}]"))
                token = a.review(reply)
                with mock.patch.object(Repo, "push", return_value="通信できない"):
                    a.approve(reply, token)
                for file in (a.repo.git_dir / "objects").glob("??/*"):
                    file.chmod(0o600)
                    file.write_bytes(b"")
                self.retry_now(a)
                self.assertIn(f"common/{submit}", a.wiki("search", submit))
                self.assertState(a.wiki("submit"), "published")
                self.assertIn(f"wiki/common/{submit}.md", self.world.files())


class BrokenCopyTest(OfflineCase):
    """手元の写しが壊れたとき・読めないとき。"""

    def test_a_copy_broken_by_a_power_failure_is_made_again(self) -> None:
        """出せなかった直後の、つなぎに行かない間でも、「まだ空」と答えない。写しの設定が壊れると、待っていても直らない。"""
        for n, (name, left) in enumerate((("HEAD", b""), ("config", b"\0" * 300), ("config", b""), ("packed-refs", b"\0" * 300), (VIEW, b""), (VIEW, b"\0" * 41))):
            with self.subTest(name=name, left=left):
                a = self.world.pc("alice")
                a.write(evidence(), page(f"common/p{n}", title=f"題 {n}{n}{n}", keywords=f"p{n}", body=f"**要点**: 公開した文 {n}。[^log]"))
                reply = a.save(evidence("two"), page(f"common/q{n}", title=f"別 {n}{n}{n}", keywords=f"q{n}", description="別の話。", body="**要点**: 残った文。[^two]"))
                token = a.review(reply)
                with mock.patch.object(Repo, "push", return_value="通信できない"):
                    self.assertState(a.approve(reply, token), "pending")
                (a.repo.git_dir / name).write_bytes(left)
                self.assertIn(f"公開した文 {n}", a.wiki("show", f"common/p{n}"))
                self.retry_now(a)
                a.wiki("search", "x")
                self.assertEqual(a.outbox(), [])
                self.assertIn(f"wiki/common/q{n}.md", self.world.files())
        # 取り込んだばかりで、つなぎに行かない間も同じ
        a.fetch_interval = self.config["fetch_interval_seconds"]
        a.wiki("search", "x")
        (a.repo.git_dir / "HEAD").write_bytes(b"")
        self.assertIn(f"公開した文 {n}", a.wiki("show", f"common/p{n}"))

    def test_a_broken_copy_is_not_an_empty_wiki(self) -> None:
        """作り直せない間も「まだ空」とは答えない。つながらなかった直後は、つなぎにも行かない。"""
        a = self.world.pc("alice")
        a.write(evidence(), page())
        a.fetch_interval = self.config["fetch_interval_seconds"]
        (a.repo.git_dir / "HEAD").write_bytes(b"")
        with file_lock(a.repo.dir / "lock", 1), mock.patch.object(repo_module, "file_lock", lambda path, timeout, real=file_lock: real(path, 0.2)):  # ほかの AI が、作り直している
            self.assertIn("まだ取り込めていない", a.wiki("search", "LNK2019"))
        self.offline(True)
        self.assertIn("まだ取り込めていない", a.wiki("search", "LNK2019"))
        with mock.patch.object(Repo, "sync", side_effect=AssertionError("つなぎに行った")):
            self.assertIn("まだ取り込めていない", a.wiki("search", "LNK2019"))
        self.offline(False)
        self.retry_now(a)
        self.assertIn("common/build/foo", a.wiki("search", "LNK2019"))

    def test_a_copy_that_cannot_be_read_for_a_moment(self) -> None:
        """別のセッションが写しを入れ替える一瞬や、PC のメモリが足りないときは、git が動かない。「まだ空」とも「そのページは無い」とも答えない。"""
        a, real = self.world.pc("alice"), repo_module.run_git
        a.write(evidence(), page())
        for times in (1, 2):  # 続けて 2 回なら、読み直してもだめ
            for skip in range(20):
                asked: list[int] = []

                def run_git(args, *rest, **kwargs):
                    args = list(args)
                    if args[-1].startswith(MAIN) and "rev-parse" in args:
                        asked.append(1)
                        if skip < len(asked) <= skip + times:
                            return Done(128, b"", b"fatal: not a git repository")
                    return real(args, *rest, **kwargs)

                with self.subTest(times=times, skip=skip), mock.patch.object(repo_module, "run_git", run_git), mock.patch.object(repo_module.time, "sleep"):
                    for args, right in ((("show", "common/build/foo"), "bar.lib が要る"), (("guide", "ingest"), "書いてよい")):
                        got = a.wiki(*args)
                        self.assertTrue(right in got or times > 1 and "まだ取り込めていない" in got, got)
                        self.assertNotIn("まだ空", got)
                if len(asked) <= skip:
                    break
            self.assertGreater(skip, 3)
        # 出すときに読めなかったものも、残しておいて後で出す
        reply = a.save(evidence("two"), page("common/two", title="別の題", keywords="two", description="別の話。", body="**要点**: 別。[^two]"))
        token, tip, already_in, blind = a.review(reply), Repo.tip, publish_module._already_in, []
        with (mock.patch.object(publish_module, "_already_in", lambda *args: (already_in(*args), blind.append(1))[0]),
              mock.patch.object(Repo, "tip", lambda repo: None if blind and blind.pop() else tip(repo))):
            self.assertIn("まだ取り込めていない", self.assertState(a.approve(reply, token), "pending"))
        self.retry_now(a)
        a.wiki("search", "x")
        self.assertIn("wiki/common/two.md", self.world.files())

    def test_sessions_wait_for_the_one_that_mends_the_copy(self) -> None:
        """壊れた写しを、いくつものセッションが同時に使う。1 つが作り直す間、ほかは待ち、もう一度は作り直さない。"""
        a, lock, waits = self.world.pc("alice"), Repo.lock, []
        a.write(evidence(), page())
        self.tear(a)

        def mended(repo: Repo, timeout: float = 90):
            if not waits:
                waits.append(timeout)
                a.repo.sync()  # 待つ間に、別のセッションが作り直した
            return lock(repo, timeout)

        with mock.patch.object(Repo, "lock", mended), mock.patch.object(Repo, "_clone", autospec=True, side_effect=Repo._clone) as clone:
            self.assertIn("common/build/foo", a.wiki("search", "LNK2019"))
        self.assertEqual(clone.call_count, 1)
        self.assertGreater(waits[0], 10)  # 作り直すのは、3 秒では終わらないことがある

    def test_a_mended_copy_is_read_even_if_the_turn_does_not_come(self) -> None:
        """別のセッションが写しを作り直した後も、長く書き続けている。順番が来なくても、直った写しで答える。"""
        a = self.world.pc("alice")
        a.write(evidence(), page())
        self.tear(a)

        def busy(path, timeout: float):
            a.repo.sync()
            raise Busy()

        with mock.patch.object(repo_module, "file_lock", busy):
            self.assertIn("common/build/foo", a.wiki("search", "LNK2019"))

    def test_what_another_session_found_offline_is_not_tried_again(self) -> None:
        """返事をしないサーバーを、順番を待った後に、もう一度待たない。"""
        a, lock = self.world.pc("alice"), Repo.lock
        a.write(evidence(), page())

        def after(repo: Repo, timeout: float = 90):
            repo.update_state(unsynced=True, retry_after=time.time() + 100)
            return lock(repo, timeout)

        with mock.patch.object(Repo, "lock", after), mock.patch.object(Repo, "sync", side_effect=AssertionError("もう一度つなぎに行った")):
            self.assertIn("common/build/foo", a.wiki("search", "LNK2019"))
            self.assertIn("少し前に最新を取り込めなかった", a.wiki("list"))

    def test_the_reviewer_can_read_after_the_copy_broke(self) -> None:
        a = self.world.pc("alice")
        a.write(evidence(), page())
        reply = a.save(evidence("two"), page("common/two", title="別の題", keywords="two", description="別の話。", body="**要点**: 別。[^two]"))
        self.tear(a)
        self.assertIn("審査する束", a.wiki("packet", reply.id))

    def test_unsent_changes_do_not_hide_the_published_pages(self) -> None:
        """先端の印が壊れ、つながらない。未公開の分だけを空の所に重ねて、公開済みのページを「無い」と答えない。"""
        a, real = self.world.pc("alice"), publish_module.refresh_view
        a.write(evidence(), page())
        a.fetch_interval = self.config["fetch_interval_seconds"]
        reply = a.save(evidence("two"), page("common/two", title="別の題", keywords="two", description="別の話。", body="**要点**: 別。[^two]"))
        token = a.review(reply)

        def blind(*args) -> None:
            with mock.patch.object(Repo, "tip", return_value=None):
                real(*args)

        with mock.patch.object(Repo, "push", return_value="通信できない"), mock.patch.object(publish_module, "refresh_view", blind):
            self.assertState(a.approve(reply, token), "pending")
        self.assertIn("common/two", a.wiki("search", "two"))  # 重ねられなかった分は、次のコマンドがすぐに重ねる
        (a.repo.git_dir / MAIN).write_bytes(b"")
        self.offline(True)
        self.retry_now(a)
        for _ in range(2):
            self.assertIn("common/build/foo", a.wiki("search", "LNK2019"))
        self.offline(False)
        self.retry_now(a)
        a.wiki("search", "x")
        self.assertIn("wiki/common/two.md", self.world.files())

    def test_others_are_seen_again_after_being_offline_once(self) -> None:
        """つながらなかった印は、つながったら消す。残ると、push だけが断られた後にも、取り込みまで休んでしまう。"""
        a, b = self.world.pc("alice"), self.world.pc("bob")
        reply = a.save(evidence(), page())
        self.offline(True)
        a.wiki("search", "x")
        self.offline(False)
        self.retry_now(a)
        with mock.patch.object(Repo, "push", return_value="! [remote rejected] (declined)"):
            self.assertState(a.approve(reply), "pending")
        b.write(evidence(), page("common/other", title="別の話", keywords="zebra", description="別の話。", body="**要点**: 別。[^log]"))
        self.assertIn("common/other", a.wiki("search", "zebra"))

    def test_cut_off_while_sending(self) -> None:
        """出している途中でつながらなくなったら、その後しばらくは、取り込むのも休む。"""
        a = self.world.pc("alice")
        a.write(evidence(), page())
        reply = a.save(evidence("two"), page("common/two", title="別の題", keywords="two", description="別の話。", body="**要点**: 別。[^two]"))
        token = a.review(reply)
        with mock.patch.object(Repo, "push", lambda repo, commit: self.offline(True) or "つながらない"):
            self.assertState(a.approve(reply, token), "pending")
        with mock.patch.object(Repo, "sync", side_effect=AssertionError("つなぎに行った")):
            self.assertIn("common/build/foo", a.wiki("search", "LNK2019"))
        self.offline(False)
        self.retry_now(a)
        self.assertIn("前に出せなかった分を出した", a.wiki("search", "x"))

    def test_a_broken_page_that_is_not_published_yet(self) -> None:
        """手元だけのものは、取り寄せられない。写しを作り直し、次に読むときに重ね直す。"""
        a = self.world.pc("alice", submit="manual")
        self.assertState(a.approve(a.save(evidence(), page())), "queued")
        oid = a.repo.git("rev-parse", f"{VIEW}:wiki/common/build/foo.md").text()
        file = a.repo.git_dir / "objects" / oid[:2] / oid[2:]
        file.chmod(0o600)
        file.write_bytes(b"")
        a.repo.update_state(unsynced=True, retry_after=time.time() + 100)  # つながらなかった直後でも。作り直せたなら、もうつながっている
        a.wiki("show", "common/build/foo")
        self.assertIn("bar.lib が要る", a.wiki("show", "common/build/foo"))


class MixedTest(PublishCase):
    def test_what_went_out_and_what_did_not_are_told_apart(self) -> None:
        """page と一緒に渡した seen だけが外れたときに、文章も入らなかったとは言わない。"""
        a, b = self.world.pc("alice"), self.world.pc("bob")
        a.write(evidence(), page(body=THREE))
        a.write(evidence(), page("common/two", title="二つ目の話題", keywords="two"))
        text = THREE.replace("[^log]", f"[^{self.stem()}]")
        reply = b.save(page(base=b.base("common/build/foo"), body=text.replace("二つ目", "直した二つ目")), section("seen", "common/two", base=b.base("common/two")), maintain=True)
        token = b.review(reply)
        self.offline(True)
        self.assertState(b.approve(reply, token), "pending")
        self.offline(False)
        a.now = "2026-12-22T10:05:00Z"
        a.write(page("common/two", base=a.base("common/two"), body=f"**要点**: 相手の直し。[^{self.stem('common/two')}]"))
        self.retry_now(b)
        told = b.wiki("search", "x")
        self.assertIn("前に出せなかった分を出した: common/build/foo", told)
        self.assertIn("見直した印は入れずに終えた", told)
        self.assertIn("直した二つ目", self.world.read("common/build/foo"))
        self.assertIn("入れなかった操作: 見直す common/two", git("log", "-1", "--format=%B", "main", cwd=self.world.remote))

    def test_both_merged_the_same_pages(self) -> None:
        a, b = self.world.pc("alice"), self.world.pc("bob")
        a.write(evidence(), page(), page("common/two", title="二つ目の話題", keywords="two"))
        merge = lambda pc: section("retire", "common/two", base=pc.base("common/two"), to="common/build/foo", to_base=pc.base("common/build/foo"))
        first, second = a.save(merge(a)), b.save(merge(b))
        token = b.review(second)
        self.assertState(a.approve(first), "published")
        told = self.assertState(b.approve(second, token), "conflict")
        self.assertIn("`remove retire common/two` で取り消す", told)
        self.assertNotIn("`retire common/build/foo` として", told)
        base = b.base("common/build/foo")
        told = b.save(page(base=base, body=None, tags="link"), section("retire", "common/build/foo", base=base, to="common/build/foo"))
        self.assertIn("`remove retire common/build/foo` で取り消す", told)
        self.assertNotIn("`remove page", told)


class SameDraftTest(PublishCase):
    """同じ下書きを、2 つのコマンドが同時に触る。"""

    def meanwhile(self, name: str, act):
        """save.py の name が最初に呼ばれた時に、間に別のコマンドを動かす。"""
        real, done = getattr(save, name), []

        def step(*args, **kwargs):
            if not done:
                done.append(1)
                act()
            return real(*args, **kwargs)

        return mock.patch.object(save, name, step)

    def test_discarded_while_it_was_about_to_go_out(self) -> None:
        for submit in ("auto", "manual"):
            with self.subTest(submit=submit):
                a = self.world.pc("alice", submit=submit)
                reply = a.save(evidence(), page())
                token = a.review(reply)
                with self.meanwhile("_digest", lambda: a.wiki("discard", reply.id)):
                    self.assertState(a.approve(reply, token), "errors")
                self.assertEqual((a.outbox(), self.world.commits()), ([], 1))

    def test_fixed_while_the_reviewer_was_reading(self) -> None:
        """審査役が前の文章を読んでいる間に直したら、前の文章には合い言葉を出さない。"""
        a = self.world.pc("alice")
        reply = a.save(evidence(), page(body="**要点**: 古い文。[^log]"))
        with self.meanwhile("build", lambda: a.save(page(body="**要点**: 直した文。[^log]"), draft=reply.id)):
            got = self.assertState(a.wiki("packet", reply.id), "errors")
        self.assertNotIn("`合格 ", got)
        self.assertState(a.approve(reply), "published")
        self.assertIn("直した文", self.world.read("common/build/foo"))

    def test_the_base_comes_back_between_the_review_and_the_save(self) -> None:
        """土台にした書き込みがぶつかって戻ったら、審査が済んでいても、重ねた分だけを出さない。"""
        a, b = self.world.pc("alice"), self.world.pc("bob")
        a.write(evidence(), page(body=THREE))
        body = THREE.replace("[^log]", f"[^{self.stem()}]")
        first = a.save(page(base=a.base("common/build/foo"), body=body.replace("一つ目。", "A の手順 X。")))
        token = a.review(first)
        b.write(page(base=b.base("common/build/foo"), body=body.replace("一つ目。", "B の手順。")))
        self.offline(True)
        self.assertState(a.approve(first, token), "pending")
        top = a.save(page(base=a.base("common/build/foo"), body=body.replace("一つ目。", "A の手順 X。").replace("二つ目。", "X で直らないときは Y。")))
        token = a.review(top)
        self.offline(False)
        self.retry_now(a)
        self.assertState(a.approve(top, token), "conflict")
        self.assertNotIn("X で直らない", self.world.read("common/build/foo"))

    def test_fixing_a_write_after_reading_it_on_the_page(self) -> None:
        """まだ公開していない書き込みを、それを重ねた文章を読んで直しても、最初に書いた分が消えない。"""
        for submit in ("manual", "auto"):
            with self.subTest(submit=submit):
                a, name = self.world.pc("alice", submit=submit), f"common/{submit}"
                self.world.pc("bob").write(evidence(), page(name, title=submit * 3, keywords=submit, body=THREE))
                body = THREE.replace("[^log]", f"[^{self.stem(name)}]").replace("一つ目。", "X の事実。")
                reply = a.save(page(name, base=a.base(name), body=body))
                token = a.review(reply)
                self.offline(submit == "auto") if submit == "auto" else None
                self.assertState(a.approve(reply, token), "pending" if submit == "auto" else "queued")
                body, base = body.replace("二つ目。", "二つ目も直した。"), a.base(name)
                got = self.assertState(a.save(page(name, base=base, body=body), draft=reply.id), "conflict")
                self.assertIn("今は無い", got)
                self.offline(False) if submit == "auto" else None
                self.retry_now(a)
                self.assertState(a.approve(a.save(page(name, base=a.base(name), body=body), draft=reply.id)), "published" if submit == "auto" else "queued")
                self.assertState(a.wiki("submit"), "published")
                self.assertIn("X の事実", self.world.read(name))
                self.assertIn("二つ目も直した", self.world.read(name))

    def test_the_base_comes_back_while_saving(self) -> None:
        """読んだ時に重なっていた書き込みが、save のついでの送り直しで下書きに戻っても、気付く。"""
        a, b = self.world.pc("alice"), self.world.pc("bob")
        b.write(evidence(), page(body=THREE))
        body = THREE.replace("[^log]", f"[^{self.stem()}]")
        first = a.save(page(base=a.base("common/build/foo"), body=body.replace("一つ目。", "A の手順 X。")))
        token = a.review(first)
        b.write(page(base=b.base("common/build/foo"), body=body.replace("一つ目。", "B の手順。")))
        self.offline(True)
        self.assertState(a.approve(first, token), "pending")
        base = a.base("common/build/foo")
        self.offline(False)
        self.retry_now(a)
        top = page(base=base, body=body.replace("一つ目。", "A の手順 X。").replace("二つ目。", "X で直らないときは Y。"))
        self.assertIn("今は無い", self.assertState(a.save(top), "conflict"))

    def test_another_draft_from_the_same_text_is_not_stuck(self) -> None:
        """先に書いた分を取り消した後、同じ番号から書いた別の下書きは、そのまま出せる。"""
        a = self.world.pc("alice", submit="manual")
        self.world.pc("bob").write(evidence(), page(body=THREE))
        body, base = THREE.replace("[^log]", f"[^{self.stem()}]"), a.base("common/build/foo")
        first = a.save(page(base=base, body=body.replace("一つ目。", "一つ目を直した。")))
        self.assertState(a.approve(first), "queued")
        other = a.save(page(base=base, body=body.replace("二つ目。", "二つ目を直した。")))
        self.assertState(a.approve(other), "queued")
        a.wiki("discard", first.id)
        self.assertEqual(a.base("common/build/foo"), base)
        self.assertState(a.approve(a.save(page(base=base, body=body.replace("二つ目。", "二つ目を直した。")), draft=other.id)), "queued")
        self.assertState(a.wiki("submit"), "published")
        self.assertIn("二つ目を直した", self.world.read("common/build/foo"))

    def test_the_same_text_published_by_another(self) -> None:
        """取りやめた移動と同じ中身を、ほかの人が公開していても、その後の直しは止まらない。"""
        a, b = self.world.pc("alice"), self.world.pc("bob")
        b.write(evidence(), page("common/foo", title="foo の題"))
        a.wiki("show", "common/foo")
        self.offline(True)
        self.assertState(a.save(section("move", "common/foo", base=a.base("common/foo"), to="render/foo")), "pending")
        self.offline(False)
        self.assertState(b.save(section("move", "common/foo", base=b.base("common/foo"), to="render/foo")), "published")
        self.retry_now(a)
        a.wiki("search", "x")
        text = f"**要点**: 直した。[^{self.stem('render/foo')}]"
        self.assertState(a.approve(a.save(page("render/foo", base=a.base("render/foo"), body=text))), "published")

    def test_fixed_while_it_was_found_to_change_nothing(self) -> None:
        a, b = self.world.pc("alice"), self.world.pc("bob")
        b.write(evidence(), page(body=THREE))
        name, body = "common/build/foo", THREE.replace("[^log]", f"[^{self.stem()}]").replace("一つ目。", "同じ直し。")
        reply = a.save(page(base=a.base(name), body=body))
        b.write(page(base=b.base(name), body=body))
        real, fixed = save.build, []

        def build(*args, **kwargs):
            got = real(*args, **kwargs)
            if not fixed:
                fixed.append("")
                fixed[0] = a.save(page(base=a.base(name), body=body.replace("二つ目。", "A だけが知る事実。")), draft=reply.id)
            return got

        with mock.patch.object(save, "build", build):
            self.assertIn("別のコマンドが直した", self.assertState(a.save_again(reply.id), "errors"))
        self.assertState(a.approve(fixed[0]), "published")
        self.assertIn("A だけが知る事実", self.world.read(name))

    def test_a_half_received_draft_is_not_sent(self) -> None:
        a = self.world.pc("alice")
        reply = self.assertState(a.save(evidence(), page(), end="more"), "more")
        self.assertIn(f"- {reply.id}(more)", a.wiki("status"))
        self.assertIn("途中まで", self.assertState(a.save_again(reply.id), "more"))
        self.assertState(a.wiki("save", "--id", reply.id, stdin=f"===== {MARK} draft あ\n===== {MARK} page common/to\ntitle: x"), "errors")
        self.assertIn("途中まで", self.assertState(a.save_again(reply.id), "more"))
        self.assertState(a.approve(a.save(page("common/to", title="続きの話", keywords="to"), draft=reply.id)), "published")

    def test_the_url_of_the_wiki_changes(self) -> None:
        a = self.world.pc("alice")
        a.wiki("search", "x")
        moved = a.repo
        moved.git("remote", "set-url", "origin", (self.world.dir / "gone.git").as_uri())
        moved.update_state(url=self.world.url.removesuffix(".git"))  # 同じ場所の、別の書き方
        a.write(evidence(), page())


class ResendTest(PublishCase):
    def test_a_check_of_a_page_that_is_gone_leaves_nothing_behind(self) -> None:
        """付ける先のページが無い根拠を、どこにも付かないまま置かない。"""
        a, b = self.world.pc("alice"), self.world.pc("bob")
        a.write(evidence(), page())
        checked = section("verify", "common/build/foo", base=b.base("common/build/foo"), evidence="chk")
        self.offline(True)
        self.assertState(b.approve(b.save(evidence("chk"), checked)), "pending")
        self.offline(False)
        self.assertIn("消した", a.admin("purge", "common/build/foo", "--yes"))
        self.retry_now(b)
        b.wiki("search", "x")
        self.assertEqual(b.outbox(), [])
        self.assertEqual([f for f in self.world.files() if "/chk-" in f], [])
        self.assertIn("エラー 0 件", a.wiki("lint"))

    def test_the_evidence_of_a_check_stays_with_its_page(self) -> None:
        """まとめて移すのを取りやめたとき、確かめた根拠を、一緒に移すはずだった別のページに付けない。"""
        a, b = self.world.pc("alice"), self.world.pc("bob")
        for name in ("aaa", "bbb"):
            b.write(evidence(), page(f"common/{name}", title=f"{name} の題", keywords=name))
        a.wiki("show", "common/aaa", "common/bbb")
        self.offline(True)
        self.assertState(a.save(*(section("move", f"common/{n}", base=a.base(f"common/{n}"), to=f"render/{n}") for n in ("aaa", "bbb"))), "pending")
        self.assertState(a.verify("render/bbb", "chk"), "pending")
        self.offline(False)
        b.write(page("common/aaa", base=b.base("common/aaa"), body=f"**要点**: B が直した。[^{self.stem('common/aaa')}]"))
        self.retry_now(a)
        a.wiki("search", "x")
        self.assertIsNone(self.world.doc("common/aaa").get("x-llm-wiki-unused"))
        self.assertIn("/chk-", str(self.world.doc("common/bbb").get("x-llm-wiki-unused")))
        # コミットの文に出すのも、根拠を置いたページ。確かめた場所には、ページが無い
        self.assertIn("wiki: 根拠だけを残す「bbb の題」\n\n- 根拠だけを残す: common/bbb\n  根拠: ビルドの出力\n\n今のページに合わず、入れなかった操作: 確かめる render/bbb\n\n", git("log", "-1", "--format=%B", "main", cwd=self.world.remote))

    def test_a_text_that_does_not_pass_the_check_any_more(self) -> None:
        """ぶつかってはいなくても、待つ間にリンクの先が消えていたら、公開せずに下書きに戻す。"""
        a = self.world.pc("alice")
        self.world.pc("bob").write(evidence(), page("common/other", title="ほかの話", keywords="other"))
        reply = a.save(evidence(), page(body="**要点**: [ほか](/common/other.md) を見る。[^log]"))
        token = a.review(reply)
        self.offline(True)
        self.assertState(a.approve(reply, token), "pending")
        self.offline(False)
        self.world.seed({"wiki/common/other.md": None})
        self.retry_now(a)
        self.assertIn("下書きに戻した", a.wiki("search", "x"))
        self.assertNotIn("wiki/common/build/foo.md", self.world.files())
        self.assertIn("リンクの先が無い", self.assertState(a.save_again(reply.id), "errors"))

    def test_operations_on_top_of_an_unpublished_text(self) -> None:
        """自分がまだ公開していない文章に、移す・まとめる・見直すを重ねても、ぶつかったとみなさない。"""
        a, b = self.world.pc("alice"), self.world.pc("bob")
        for name in ("p1", "p2", "p3", "keep"):
            b.write(evidence(), page(f"common/{name}", title=f"題 {name * 3}", keywords=name))
        a.wiki("show", "common/p1", "common/p2", "common/p3", "common/keep")
        self.offline(True)
        for name in ("p1", "p2", "p3"):
            text = f"**要点**: 直した。[^{self.stem_of(a, f'common/{name}')}]"
            self.assertState(a.approve(a.save(page(f"common/{name}", base=a.base(f"common/{name}"), body=text))), "pending")
        self.assertState(a.save(section("move", "common/p1", base=a.base("common/p1"), to="render/p1")), "pending")
        self.assertState(a.approve(a.save(section("retire", "common/p2", base=a.base("common/p2"), to="common/keep", to_base=a.base("common/keep")))), "pending")
        self.assertState(a.save(section("seen", "common/p3", base=a.base("common/p3")), args=("--maintain",)), "pending")
        self.offline(False)
        self.retry_now(a)
        a.wiki("search", "x")
        self.assertIn("直した", self.world.read("render/p1"))
        self.assertEqual(self.world.doc("common/p2").get("status"), "deprecated")
        self.assertTrue(self.world.doc("common/p3").get("x-llm-wiki-seen"))

    def test_a_retire_is_dropped_when_the_other_page_was_not_changed(self) -> None:
        """残す方に事実を足せなかったのに、もう一方だけを消さない。"""
        a, b = self.world.pc("alice"), self.world.pc("bob")
        b.write(evidence(), page("common/foo", title="foo の題"))
        b.write(evidence(), page("common/zoo", title="bar の話", keywords="z", body="**要点**: bar だけの事実。[^log]"))
        s, t = self.stem("common/foo"), self.stem("common/zoo")
        reply = a.save(page("common/foo", base=a.base("common/foo"), body=f"**要点**: 両方の事実。[^{s}][^{t}]"), section("retire", "common/zoo", base=a.base("common/zoo"), to="common/foo"))
        b.write(page("common/foo", base=b.base("common/foo"), body=f"**要点**: 別の直し。[^{s}]"))
        self.offline(True)
        self.assertState(a.approve(reply), "pending")
        self.offline(False)
        self.retry_now(a)
        self.assertIn("common/zoo", a.wiki("search", "z"))
        self.assertEqual(self.world.doc("common/zoo").get("status"), "draft")

    def test_changes_to_a_page_that_moved_wait_in_the_drafts(self) -> None:
        a, b = self.world.pc("alice"), self.world.pc("bob")
        b.write(evidence(), page("common/foo"))
        s = self.stem("common/foo")
        base = a.base("common/foo")
        first = a.save(evidence("m1"), page("common/foo", base=base, body=f"**要点**: A の 1。[^{s}][^m1]"))
        b.write(page("common/foo", base=b.base("common/foo"), body=f"**要点**: B。[^{s}]"))
        self.assertState(b.save(section("move", "common/foo", base=b.base("common/foo"), to="render/foo")), "published")
        self.offline(True)
        self.assertState(a.approve(first), "pending")
        self.assertState(a.approve(a.save(evidence("m2"), page("common/foo", base=a.base("common/foo"), body=f"**要点**: A の 2。[^{s}][^m2]"))), "pending")
        self.offline(False)
        self.retry_now(a)
        a.wiki("search", "x")
        self.assertEqual(a.wiki("status").count("(conflict): common/foo"), 2)
        reply = a.save_again(first.id)
        self.assertIn("`page render/foo` として書き直し、`remove page common/foo` も渡す", self.assertState(reply, "conflict"))
        fixed = a.save(page("render/foo", base=a.base("render/foo"), body=f"**要点**: A と B。[^{s}][^m1]"), f"===== {MARK} remove page common/foo", draft=first.id)
        self.assertState(a.approve(fixed), "published")

    def test_what_was_written_on_top_comes_back_together(self) -> None:
        """取り消した書き込みの上に重ねた分は、間に別の変更を挟んでも、文章を失わない。"""
        a = self.world.pc("alice")
        a.write(evidence(), page("common/foo", title="foo の題"))
        a.wiki("show", "common/foo")
        self.offline(True)
        moved = self.assertState(a.save(section("move", "common/foo", base=a.base("common/foo"), to="render/foo")), "pending")
        body = f"**要点**: 足した事実。[^{self.stem_of(a, 'render/foo')}]"
        top = a.save(page("render/foo", base=a.base("render/foo"), body=body))
        self.assertState(a.approve(top), "pending")
        p = a.save(evidence(), page("common/p", title="p の話", keywords="p"))
        self.assertState(a.approve(p), "pending")
        link = a.save(evidence("q"), page("common/q", title="別の q", keywords="q", body="**要点**: [p](/common/p.md) を見る。[^q]"))
        self.assertState(a.approve(link), "pending")
        self.offline(False)
        a.repo.update_state(retry_after=time.time() + 60)
        self.assertIn("取り消した", a.wiki("discard", moved.id))
        self.assertIn(f"- {top.id}(errors): render/foo", a.wiki("status"))
        # リンクだけで重なっている分も、同じに扱う
        self.assertIn("取り消した", a.wiki("discard", p.id))
        self.retry_now(a)
        a.wiki("search", "x")
        self.assertIn(f"- {link.id}(errors): common/q", a.wiki("status"))
        self.assertEqual((a.outbox(), len([f for f in self.world.files() if "/raw/" in f])), ([], 1))
    def test_the_fate_of_an_older_change_is_told_when_saving(self) -> None:
        a, b = self.world.pc("alice"), self.world.pc("bob")
        b.write(evidence(), page())
        s = self.stem()
        mine = a.save(page(base=a.base("common/build/foo"), body=f"**要点**: A の文。[^{s}]"))
        other = a.save(evidence(), page("common/other", title="ほかの話", keywords="other"))
        token = a.review(other)
        b.write(page(base=b.base("common/build/foo"), body=f"**要点**: B の文。[^{s}]"))
        self.offline(True)
        self.assertState(a.approve(mine), "pending")
        self.offline(False)
        self.retry_now(a)
        self.assertIn("common/build/foo: 読んだ後に、ほかの人が同じ所を変えた", self.assertState(a.approve(other, token), "published"))

    def test_a_page_that_cannot_be_fetched_is_not_a_missing_page(self) -> None:
        a, b = self.world.pc("alice"), self.world.pc("bob")
        b.write(evidence(), page())
        base = b.base("common/build/foo")
        a.wiki("status")
        a.repo.ensure_clone()
        self.offline(True)
        self.assertIn("取り寄せられなかった", a.wiki("show", "common/build/foo"))
        reply = self.assertState(b.save(page(base=base, body=f"**要点**: 直した。[^{self.stem_of(b, 'common/build/foo')}]")), "review")
        with mock.patch("llm_wiki.apply.Tree.read", return_value=None):
            self.assertIn("つながるときに", self.assertState(b.save_again(reply.id), "errors"))
        self.offline(False)
        self.assertState(b.approve(b.save_again(reply.id)), "published")

    def test_an_old_plugin_does_not_send(self) -> None:
        a = self.world.pc("alice")
        reply = a.save(evidence(), page())
        self.offline(True)
        self.assertState(a.approve(reply), "pending")
        self.offline(False)
        self.retry_now(a)
        self.world.seed({"wiki/index.md": self.world.read("wiki/index.md").replace("x-llm-wiki-format: 2", "x-llm-wiki-format: 99")})
        self.assertIn("プラグインが古い", a.wiki("search", "x"))
        self.assertNotIn("wiki/common/build/foo.md", self.world.files())
        self.assertEqual(len(a.outbox()), 1)


class LayerTest(PublishCase):
    """まだ公開していない書き込みが重なった文章を読んで、書いたとき。"""

    def unused(self, name: str) -> list:
        return self.world.doc(name).get("x-llm-wiki-unused") or []

    def test_the_number_says_what_was_on_top(self) -> None:
        a = self.world.pc("alice", submit="manual")
        reply = a.save(evidence(), page())
        self.assertState(a.approve(reply), "queued")
        base = a.base("common/build/foo")
        self.assertRegex(base, rf"^u[0-9a-f]{{40}}\+[0-9]{{14}}-{reply.id}$")
        cut = a.save(section("seen", "common/build/foo", base=base.split("+")[0]), args=("--maintain",))
        self.assertIn("`+` の後ろも", self.assertState(cut, "errors"))
        a.wiki("submit")
        self.assertRegex(a.base("common/build/foo"), "^[0-9a-f]{40}$")

    def test_the_base_comes_back_while_another_session_is_sending(self) -> None:
        self.hand_in_during("push")

    def test_the_base_comes_back_while_waiting_for_the_turn(self) -> None:
        self.hand_in_during("sync")

    def hand_in_during(self, method: str) -> None:
        """出せなかった分を出している途中(Repo の method の直前)に、その上に重ねた分が、別のプロセスから渡される。

        push の前なら、土台はもう下書きに戻っている。sync の前なら、渡した時にはまだ土台があり、順番を待つ間に戻る。
        """
        a, b = self.world.pc("alice"), self.world.pc("bob")
        b.write(evidence(), page(body=THREE))
        b.write(evidence("w"), page("common/www", title="別の題", keywords="www", body="**要点**: w。[^w]"))
        name, body = "common/build/foo", THREE.replace("[^log]", f"[^{self.stem()}]")
        under = a.save(page(base=a.base(name), body=body.replace("一つ目。", "A の手順。")))
        other = a.save(page("common/www", base=a.base("common/www"), body=f"**要点**: w を直した。[^{self.stem('common/www')}]"))
        words = a.review(under), a.review(other)
        b.write(page(base=b.base(name), body=body.replace("一つ目。", "B の手順。")))
        self.offline(True)
        for reply, word in zip((under, other), words):
            self.assertState(a.approve(reply, word), "pending")
        top = a.save(page(base=a.base(name), body=body.replace("一つ目。", "A の手順。").replace("二つ目。", "A の手順で直らないとき。")))
        word = a.review(top)
        self.offline(False)
        self.retry_now(a)
        real, started, mark = getattr(Repo, method), [], self.world.dir / "mark"

        def slow(repo: Repo, *args: str) -> str | None:
            if not started:
                started.append(subprocess.Popen([sys.executable, "-c", MARKED, str(SCRIPTS), str(ROOT / "tests"), str(mark), "save", "--id", top.id, "--review", word, "--reviewer", BY], cwd=a.project,
                                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, env={**os.environ, "LLM_WIKI_HOME": str(a.home), "LLM_WIKI_NOW": a.now}))
                self.addCleanup(started[0].kill)
                until = time.monotonic() + 60
                while not mark.exists() and started[0].poll() is None and time.monotonic() < until:
                    time.sleep(0.05)
                started.append(mark.exists())
            return real(repo, *args)

        with mock.patch.object(Repo, method, slow):
            a.wiki("search", "x")
        self.assertIn("state: conflict", started[0].communicate(timeout=100)[0].decode("utf-8"))
        self.assertTrue(started[1], "途中に割り込めなかった")
        self.assertNotIn("A の手順", self.world.read(name))

    def test_move_and_fix_after_a_move_was_cancelled(self) -> None:
        a, b = self.world.pc("alice", submit="manual"), self.world.pc("bob")
        b.write(evidence(), page("common/foo"))
        body = f"**要点**: 直した。[^{self.stem('common/foo')}]"
        first = a.save(section("move", "common/foo", base=a.base("common/foo"), to="render/foo"))
        self.assertState(first, "queued")
        a.wiki("discard", first.id)
        base = a.base("common/foo")
        # 移した先の直しには title が要らず、似たページの確認もしない
        wrong = self.assertState(a.save(section("move", "common/foo", base=base, to="render/foo"), page("common/foo", base=base, body=body)), "conflict")
        self.assertIn("`page render/foo` として書き直し、`remove page common/foo` も渡す", wrong)
        fixed = a.save(page("render/foo", base=base, body=body), f"===== {MARK} remove page common/foo", draft=wrong.id)
        self.assertState(a.approve(fixed), "queued")
        self.assertState(a.wiki("submit"), "published")
        self.assertIn("直した", self.world.read("render/foo"))

    def test_a_check_goes_back_to_where_the_text_is(self) -> None:
        a, b = self.world.pc("alice"), self.world.pc("bob")
        for name in ("foo", "ppp"):
            b.write(evidence(), page(f"common/{name}", title=f"{name} の題", keywords=name))
        a.wiki("show", "common/foo", "common/ppp")
        self.offline(True)
        for old, new in (("common/foo", "render/foo"), ("common/ppp", "common/qqq"), ("common/qqq", "render/rrr")):
            self.assertState(a.save(section("move", old, base=a.base(old), to=new)), "pending")
        for name in ("render/foo", "render/rrr"):
            self.assertState(a.verify(name, "chk", f"{name} の出力"), "pending")
        self.offline(False)
        # 1 つは移す先に別の話のページができ、1 つは移す前のページが変わった
        b.write(evidence("other"), page("render/foo", title="まったく別の話", description="別の話。", keywords="zzz", body="**要点**: 別の話。[^other]"))
        b.write(page("common/ppp", base=b.base("common/ppp"), body=f"**要点**: B が直した。[^{self.stem('common/ppp')}]"))
        self.retry_now(a)
        a.wiki("search", "x")
        self.assertEqual([len(self.unused(n)) for n in ("common/foo", "common/ppp", "render/foo")], [1, 1, 0])

    def test_the_page_at_the_new_place_is_another_one(self) -> None:
        a, b = self.world.pc("alice"), self.world.pc("bob")
        b.write(evidence(), page("common/foo", title="foo の題", keywords="foo"))
        a.wiki("show", "common/foo")
        self.offline(True)
        self.assertState(a.save(section("move", "common/foo", base=a.base("common/foo"), to="render/foo")), "pending")
        fields = a.save(page("render/foo", base=a.base("render/foo"), body=None, keywords="foo, only-foo", confidence="○"))
        word = a.review(fields)
        self.offline(False)
        b.write(evidence("other"), page("render/foo", title="まったく別の話", description="別の話。", keywords="zzz", body="**要点**: 別の話。[^other]"))
        self.retry_now(a)
        a.wiki("search", "x")
        self.assertState(a.approve(fields, word), "conflict")
        self.assertEqual(self.world.doc("render/foo").get("x-llm-wiki-keywords"), ["zzz"])

    def test_what_does_not_fit_any_more_is_not_under_new_text(self) -> None:
        a, b = self.world.pc("alice", submit="manual"), self.world.pc("bob")
        b.write(evidence(), page(body=THREE))
        name, body = "common/build/foo", THREE.replace("[^log]", f"[^{self.stem()}]")
        self.assertState(a.approve(a.save(page(base=a.base(name), body=body.replace("一つ目。", "A の古い文。")))), "queued")
        b.write(page(base=b.base(name), body=body.replace("一つ目。", "B の文。")))
        a.wiki("search", "x")
        self.assertState(a.approve(a.save(page(base=a.base(name), body=body.replace("一つ目。", "B の文。").replace("二つ目。", "A の新しい文。")))), "queued")
        self.assertIn("A の新しい文", a.wiki("show", name))
        self.assertState(a.wiki("submit"), "conflict")
        self.assertIn("A の新しい文", self.world.read(name))
        self.assertNotIn("A の古い文", self.world.read(name))

    def test_move_and_fix_in_one_draft(self) -> None:
        """リンクの形が変わっても、ぶつかったことにならない。審査には、移す前の文章からの違いが出る。"""
        a, b = self.world.pc("alice"), self.world.pc("bob")
        b.write(evidence("z"), page("common/bar", title="bar の話", keywords="bar", body="**要点**: bar。[^z]"))
        b.write(evidence(), page("common/foo", title="foo の題", keywords="foo", body="**要点**: a。[^log]\n\n- 一つ目は [bar](/common/bar.md) を見る。[^log]\n- 二つ目。[^log]"))
        base = a.base("common/foo")
        body = f"**要点**: a。[^{self.stem('common/foo')}]\n\n- 先に [bar](bar.md) を見る。[^{self.stem('common/foo')}]"
        reply = a.save(section("move", "common/foo", base=base, to="render/foo"), page("render/foo", base=base, body=body))
        packet = a.wiki("packet", reply.id)
        self.assertIn("## ページ render/foo(common/foo から移して直し)", packet)
        self.assertIn("-- 二つ目。", packet)
        self.assertNotIn("(無し) →", packet)
        self.assertState(a.approve(reply), "published")
        self.assertIn("先に [bar](../common/bar.md) を見る", self.world.read("render/foo"))

    def test_the_home_is_told_when_the_move_was_cancelled(self) -> None:
        a, b = self.world.pc("alice", submit="manual"), self.world.pc("bob")
        b.write(evidence(), page("common/foo", title="foo の題", keywords="foo"))
        body = f"**要点**: 直した。[^{self.stem('common/foo')}]"
        move = a.save(section("move", "common/foo", base=a.base("common/foo"), to="render/foo"))
        fix = a.save(page("render/foo", base=a.base("render/foo"), body=body))
        word = a.review(fix)
        a.wiki("discard", move.id)
        told = self.assertState(a.approve(fix, word), "conflict")
        self.assertIn("`page common/foo` として書き直し、`remove page render/foo` も渡す", told)
        fix = a.save(page("common/foo", base=a.base("common/foo"), body=body), f"===== {MARK} remove page render/foo", draft=fix.id)
        self.assertState(a.approve(fix), "queued")

    def test_only_changed_pages_carry_the_mark(self) -> None:
        a, b = self.world.pc("alice"), self.world.pc("bob")
        a.write(evidence(), page("common/mine", title="自分の話", keywords="mine"))
        b.write(evidence(), page("common/foo", title="foo の題", keywords="foo"))
        a.set_up(submit="manual")
        # 書いた本人の verify は、何も足さない
        both = a.save(evidence("chk", "自分の確かめ"), page("common/foo", base=a.base("common/foo"), body=f"**要点**: 直した。[^{self.stem('common/foo')}][^chk]"), section("verify", "common/mine", base=a.base("common/mine"), evidence="chk"))
        self.assertState(a.approve(both), "queued")
        self.assertRegex(a.base("common/foo"), r"^u.*\+")
        self.assertRegex(a.base("common/mine"), "^[0-9a-f]{40}$")
        a.wiki("discard", both.id)
        # 移すのが合わなくなり、根拠だけが元のページに付いたときは、そのページに印が出る
        self.assertState(a.save(section("move", "common/foo", base=a.base("common/foo"), to="render/foo")), "queued")
        self.assertState(a.verify("render/foo", "chk", "確かめた出力"), "queued")
        b.write(page("common/foo", base=b.base("common/foo"), body=f"**要点**: B が直した。[^{self.stem('common/foo')}]"))
        self.assertIn("chk-", a.wiki("show", "common/foo"))
        self.assertRegex(a.base("common/foo"), r"^u.*\+")

    def test_a_cancel_that_stopped_halfway_is_finished_later(self) -> None:
        a, b = self.world.pc("alice", submit="manual"), self.world.pc("bob")
        b.write(evidence(), page(body=THREE))
        name, body = "common/build/foo", THREE.replace("[^log]", f"[^{self.stem()}]")
        first = a.save(page(base=a.base(name), body=body.replace("一つ目。", "取り消す文。")))
        self.assertState(a.approve(first), "queued")
        with mock.patch.object(publish_module.Outbox, "remove", side_effect=PermissionError("ほかのプロセスが開いている")):
            a.wiki("discard", first.id)
        self.assertEqual(len(a.outbox()), 1)
        self.assertRegex(a.base(name), "^[0-9a-f]{40}$")
        self.assertEqual(a.outbox(), [])
        self.assertState(a.approve(a.save(page(base=a.base(name), body=body.replace("二つ目。", "別の下書き。")))), "queued")

    def test_merging_into_a_page_that_moved(self) -> None:
        a, b = self.world.pc("alice"), self.world.pc("bob")
        b.write(evidence(), page("common/foo", title="foo の題", keywords="foo", body="**要点**: 残す方の事実。[^log]"))
        b.write(evidence("z"), page("common/zoo", title="bar の話", keywords="bar", body="**要点**: bar だけの事実。[^z]"))
        bases = {"base": a.base("common/zoo"), "to_base": a.base("common/foo")}
        body = f"**要点**: 両方の事実。[^{self.stem('common/foo')}][^{self.stem('common/zoo')}]"
        both = a.save(page("common/foo", base=bases["to_base"], body=body), section("retire", "common/zoo", base=bases["base"], to="common/foo"))
        word = a.review(both)
        b.save(section("move", "common/foo", base=b.base("common/foo"), to="common/deep/foo"))
        # 残す方の、今の場所の文章が審査に出る
        alone = a.save(section("retire", "common/zoo", to="common/foo", **bases))
        self.assertIn("残す方の事実", a.wiki("packet", alone.id))
        a.wiki("discard", alone.id)
        # 案内のとおりに page だけを直せば、retire はそのままで通る
        self.assertIn("`page common/deep/foo` として書き直し", self.assertState(a.approve(both, word), "conflict"))
        both = a.save(page("common/deep/foo", base=a.base("common/deep/foo"), body=body), f"===== {MARK} remove page common/foo", draft=both.id)
        self.assertState(a.approve(both), "published")
        self.assertIn("両方の事実", self.world.read("common/deep/foo"))
        self.assertEqual(self.world.doc("common/zoo").get("status"), "deprecated")


class RefusedTest(PublishCase):
    def everything(self) -> str:
        """サーバーの履歴の全部。"""
        return git("log", "-p", "main", cwd=self.world.remote)

    def refuse(self, word: str, answer: str = ""):
        """word を含むコミットを受け取らないサーバーの代わり。push の結果だけを差し替える。"""
        real = Repo.push

        def push(repo: Repo, commit: str) -> str | None:
            if word in repo.git("log", "-p", f"{repo.tip()}..{commit}").text():
                return answer or f"! [remote rejected] main -> main (refused: {word})"
            return real(repo, commit)

        return mock.patch.object(Repo, "push", push)

    def test_one_bad_change_does_not_block_the_others(self) -> None:
        a = self.world.pc("alice")
        bad = a.save(evidence(body="NGWORD"), page("common/bad", title="だめな方", keywords="bad"))
        good = a.save(evidence(), page("common/good", title="よい方の話", keywords="good"))
        with self.refuse("NGWORD"):
            reply = self.assertState(a.approve(bad), "pending")
            self.assertIn("refused: NGWORD", reply)
            self.assertState(a.approve(good), "published")
        self.assertIn("wiki/common/good.md", self.world.files())
        self.assertNotIn("wiki/common/bad.md", self.world.files())
        self.assertEqual(a.outbox(), [])
        self.assertIn(f"{bad.id}(errors): common/bad — サーバーが受け取らなかった", a.wiki("status"))

    def test_a_long_answer_is_still_a_refusal(self) -> None:
        """サーバーの説明が長くても、断られたことが分かる(その 1 件を、毎回断られながら残し続けない)。"""
        a, real = self.world.pc("alice"), repo_module.run_git
        bad = a.save(evidence(body="NGWORD"), page("common/bad", title="だめな方", keywords="bad"))
        good = a.save(evidence(), page("common/good", title="よい方の話", keywords="good"))

        def run_git(args, *rest, **kwargs):
            args = list(args)
            if "push" in args:
                commit = args[-1].split(":")[0]
                if "NGWORD" in a.repo.git("log", "-p", f"{a.repo.tip()}..{commit}").text():
                    said = "".join(f"remote: {i} 行目の説明。見つかった場所と、直し方の案内。\nremote:\n" for i in range(100))
                    return Done(1, f"To x\n!\t{commit}:refs/heads/main\t[remote rejected] (pre-receive hook declined)\n".encode(), f"{said}error: failed to push some refs to 'x'".encode())
            return real(args, *rest, **kwargs)

        with mock.patch.object(repo_module, "run_git", run_git):
            self.assertState(a.approve(bad), "pending")
            self.assertState(a.approve(good), "published")
        self.assertEqual(a.outbox(), [])
        told = a.wiki("status")
        self.assertIn(f"{bad.id}(errors): common/bad — サーバーが受け取らなかった: ! [remote rejected] (pre-receive hook declined)", told)
        self.assertIn("99 行目の説明", told)

    def test_what_leans_on_a_refused_change_waits_for_it(self) -> None:
        a, b = self.world.pc("alice"), self.world.pc("bob")
        b.write(evidence(), page("common/foo", title="foo の題", keywords="foo"))
        b.write(evidence("z"), page("common/zoo", title="bar の話", keywords="bar", body="**要点**: bar の事実。[^z]"))
        s = self.stem("common/foo")
        with self.refuse("NGWORD"):
            self.assertState(a.approve(a.save(evidence("n", "NGWORD"), page("common/foo", base=a.base("common/foo"), body=f"**要点**: 両方の事実。[^{s}][^n]"), page("common/new", title="新しい話", keywords="new", body="**要点**: 新しい。[^n]"))), "pending")
            retire = a.save(section("retire", "common/zoo", base=a.base("common/zoo"), to="common/foo", to_base=a.base("common/foo")))
            self.retry_now(a)
            self.assertState(a.approve(retire), "pending")
            link = a.save(evidence("q"), page("common/q", title="q の話", keywords="qq", body="**要点**: [先](/common/new.md)。[^q]"))
            self.retry_now(a)
            self.assertState(a.approve(link), "pending")
        self.retry_now(a)
        a.wiki("search", "x")
        self.assertEqual(a.outbox(), [])
        self.assertEqual(self.world.doc("common/zoo").get("status"), "deprecated")
        self.assertIn("wiki/common/q.md", self.world.files())

    def test_a_refusal_while_others_keep_writing_is_not_a_race(self) -> None:
        a = self.world.pc("alice")
        bad = a.save(evidence(body="NGWORD"), page("common/bad", title="だめな方", keywords="bad"))
        good = a.save(evidence(), page("common/good", title="よい方の話", keywords="good"))
        real, tried = Repo.push, []

        def push(repo: Repo, commit: str) -> str | None:
            if "NGWORD" not in repo.git("log", "-p", f"{repo.tip()}..{commit}").text():
                return real(repo, commit)
            tried.append(commit)
            self.world.seed({f"wiki/net/other{len(tried)}.md": None, f"note{len(tried)}.txt": "x"})  # 断られている間に、ほかの人が書く
            return "!\tx:refs/heads/main\t[remote rejected] (push declined due to repository rule violations)"

        with mock.patch.object(Repo, "push", push):
            self.assertIn("push が通らなかった", self.assertState(a.approve(bad), "pending"))
            self.assertEqual(len(tried), 2)
            self.retry_now(a)
            told = self.assertState(a.approve(good), "published")
        self.assertIn("下書きに戻した: common/bad", told)
        self.assertNotIn("この PC に残してある", told)  # 始めに試したときの知らせは、もう古い
        self.assertLessEqual(len(tried), 7)  # 前は、先を越されたと取り違えて、毎回 push_attempts の回数まで出し直していた
        self.assertIn(f"{bad.id}(errors): common/bad — サーバーが受け取らなかった", a.wiki("status"))

    def test_what_came_back_before_the_new_one_went_out_is_told(self) -> None:
        """下書きに戻った知らせは 1 回しか出ない。その後に今回の分を出し終えても、消さない。"""
        a, real = self.world.pc("alice"), Repo.push
        for name, body in (("bad", "NGWORD"), ("good", "> ok")):
            reply = a.save(evidence(body=body), page(f"common/{name}", title=f"{name} の話", keywords=name, description=f"{name}。"))
            with mock.patch.object(Repo, "push", return_value="通信できない"):
                self.assertState(a.approve(reply), "pending")
        own = a.save(evidence("own"), page("common/own", title="今回の分", keywords="own", description="今回。", body="**要点**: 今回。[^own]"))
        token = a.review(own)
        self.retry_now(a)
        with mock.patch.object(Repo, "push", lambda repo, commit: "! [remote rejected] (declined)" if "NGWORD" in repo.git("log", "-p", f"{repo.tip()}..{commit}").text() else real(repo, commit)):
            self.assertIn("下書きに戻した: common/bad", self.assertState(a.approve(own, token), "published"))

    def test_losing_by_a_moment_is_a_race(self) -> None:
        """GitHub は、少しの差で負けた push を [remote rejected] (cannot lock ref …) と返す。取り込んでも先端が同じに見えることがある。"""
        a = self.world.pc("alice")
        first = a.save(evidence(), page("common/one", title="一つ目の話", keywords="one"))
        second = a.save(evidence(), page("common/two", title="別の二つ目", keywords="two", description="別の話。"))
        real, lost = Repo.push, []

        def push(repo: Repo, commit: str) -> str | None:
            if len(lost) < 2:
                lost.append(commit)
                return "!\tx:refs/heads/main\t[remote rejected] (cannot lock ref 'refs/heads/main': is at 1111 but expected 2222)"
            return real(repo, commit)

        with mock.patch.object(Repo, "push", push), mock.patch.object(publish_module.time, "sleep"):
            self.assertState(a.approve(first), "published")
            self.assertState(a.approve(second), "published")
        self.assertEqual((len(lost), a.outbox()), (2, []))

    def test_no_permission_loses_nothing(self) -> None:
        a = self.world.pc("alice")
        replies = [a.save(evidence(), page(f"common/p{i}", title=f"題 {i}{i}{i}", keywords=f"k{i}")) for i in range(2)]
        with self.refuse("Wiki-Change"):  # どのコミットも断る
            for reply in replies:
                told = self.assertState(a.approve(reply), "pending")
            self.assertEqual(told.count("push が通らない書き込みがあり"), 1)
            self.retry_now(a)
            told = a.wiki("search", "x")  # 同じ理由は、1 行にまとめる
            self.assertEqual(told.count("push が通らない書き込みがあり"), 1)
            self.assertIn("など 2 件", told)
        self.assertEqual(len(a.outbox()), 2)

    def test_a_passing_failure_is_not_the_fault_of_the_change(self) -> None:
        a = self.world.pc("alice")
        old = a.save(evidence(body="NGWORD"), page("common/old", title="前の話", keywords="old"))
        new = a.save(evidence(), page("common/new", title="新しい題", keywords="new"))
        with self.refuse("NGWORD", "fatal: the remote end hung up (502)"):
            self.assertState(a.approve(old), "pending")
            self.retry_now(a)
            self.assertState(a.approve(new), "published")
        self.retry_now(a)
        a.wiki("search", "x")
        self.assertIn("wiki/common/old.md", self.world.files())

    def test_a_refused_change_can_be_fixed(self) -> None:
        """断られたまま残っている書き込みを、直して渡し直せる。"""
        a = self.world.pc("alice")
        with self.refuse("NGWORD"):
            reply = self.assertState(a.approve(a.save(evidence(body="NGWORD"), page())), "pending")
            self.assertIn(f"save --id {reply.id}", reply)
            fixed = a.save(evidence(body="<伏せ字>"), draft=reply.id)
            self.assertEqual(a.outbox(), [])
            self.assertState(a.approve(fixed), "published")
        self.assertNotIn("NGWORD", self.everything())

    def test_purge_of_evidence_that_was_never_published(self) -> None:
        a = self.world.pc("alice")
        with self.refuse("NGWORD"):
            self.assertState(a.approve(a.save(evidence(body="NGWORD"), page())), "pending")
        on_top = f"**要点**: 重ねた文。[^{self.stem_of(a, 'common/build/foo')}]"
        a.repo.update_state(retry_after=time.time() + 60)
        top = self.assertState(a.save(page(base=a.base("common/build/foo"), body=on_top)), "review")
        with mock.patch.object(Repo, "push", return_value="通信できない"):
            self.assertState(a.approve(top), "pending")
        path = next(e["path"] for f in a.outbox() for e in json.loads(f.read_text(encoding="utf-8"))["evidence"])
        self.retry_now(a)
        self.assertIn("まだ公開していない書き込み", a.admin("purge", path[len("wiki/"):]))
        self.assertEqual((len(a.outbox()), self.world.commits()), (2, 1))
        self.assertIn("取り消した", a.admin("purge", path[len("wiki/"):], "--yes"))
        self.assertEqual(a.outbox(), [])
        self.assertIn(top.id, a.wiki("search", "x"))  # 上に重ねた分は、下書きに戻る
        a.write(evidence(), page("common/next", title="次の話", keywords="next"))
        self.assertNotIn("NGWORD", self.everything())

    def test_discard_an_unpublished_change(self) -> None:
        a = self.world.pc("alice", submit="manual")
        reply = a.save(evidence(), page())
        self.assertState(a.approve(reply), "queued")
        self.assertIn("取り消した", a.wiki("discard", reply.id))
        self.assertEqual(a.outbox(), [])
        self.assertIn("当たり 0 件", a.wiki("search", "LNK2019"))

    def test_what_was_on_top_is_told_when_the_base_is_cancelled(self) -> None:
        a = self.world.pc("alice", submit="manual")
        first = a.save(evidence(), page())
        self.assertState(a.approve(first), "queued")
        text = f"**要点**: 重ねた文。[^{self.stem_of(a, 'common/build/foo')}]"
        top = a.save(page(base=a.base("common/build/foo"), body=text))
        self.assertState(a.approve(top), "queued")
        got = a.wiki("discard", first.id)
        self.assertIn("取り消した", got)
        self.assertIn(f"{top.id}(common/build/foo)は、公開せずに下書きに戻した", got)
        self.assertIn(f"- {top.id}(errors): common/build/foo — 土台にした書き込み(common/build/foo)を取り消した", a.wiki("status"))

    def test_cancelling_all_the_layers_of_a_page_leaves_no_draft(self) -> None:
        a = self.world.pc("alice", submit="manual")
        self.assertState(a.approve(a.save(evidence(), page())), "queued")
        text = f"**要点**: 重ねた文。[^{self.stem_of(a, 'common/build/foo')}]"
        self.assertState(a.approve(a.save(page(base=a.base("common/build/foo"), body=text))), "queued")
        self.assertIn("どこにも公開していない", a.admin("purge", "common/build/foo", "--yes"))
        self.assertEqual((a.outbox(), list((a.repo.dir / "drafts").glob("*.json"))), ([], []))

    def test_the_reason_stays_until_it_is_fixed(self) -> None:
        """断られた理由は、別のセッションが中身を読むだけでは消えず、直すまで先へ進まない。"""
        a = self.world.pc("alice")
        bad = a.save(evidence(body="NGWORD"), page("common/bad", title="だめな方", keywords="bad"))
        good = a.save(evidence(), page("common/good", title="よい方の話", keywords="good"))
        with self.refuse("NGWORD"):
            self.assertState(a.approve(bad), "pending")
            self.assertState(a.approve(good), "published")
        for _ in range(2):
            self.assertIn("下書きを読めなかった", self.assertState(a.wiki("save", "--id", bad.id, stdin="x"), "errors"))  # 受け取れなかった分は、直したことにならない
            for args in ((), ("--asked",)):  # 頼まれた印を付けても、読むだけなら同じ
                got = self.assertState(a.wiki("save", "--id", bad.id, *args, stdin=""), "errors")
                self.assertIn("前に出せなかった理由: サーバーが受け取らなかった", got)
                self.assertIn("だめな方", got)
        self.assertState(a.approve(a.save(evidence(body="<伏せ字>"), draft=bad.id)), "published")

    def test_an_admin_change_can_be_cancelled_by_its_number(self) -> None:
        a = self.world.pc("alice")
        a.wiki("search", "x")
        with mock.patch.object(Repo, "push", return_value="通信できない"):
            self.assertIn("まだ公開できていない", a.admin("add-scope", "audio", "--description", "音", "--yes"))
        number = json.loads(a.outbox()[0].read_text(encoding="utf-8"))["id"]
        self.assertIn("取り消した", a.wiki("discard", number))
        self.assertEqual(a.outbox(), [])
        a.admin("add-scope", "audio", "--description", "音", "--yes")
        number = re.search(r"Wiki-Change: (\S+-admin\w+)", git("log", "-1", "--format=%B", "main", cwd=self.world.remote)).group(1)
        self.assertIn("もう公開されている", self.assertState(a.wiki("discard", number), "published"))

    def test_nothing_is_called_withdrawn_after_it_went_out(self) -> None:
        """取り消す前に、別のセッションが出し終えていたら、公開済みだと答える。"""
        a = self.world.pc("alice")
        reply = a.save(evidence(body="NGWORD"), page())
        self.offline(True)
        self.assertState(a.approve(reply), "pending")
        self.offline(False)
        real = publish_module.withdraw

        def late(*args, **kwargs):
            self.retry_now(a)
            with mock.patch("llm_wiki.save.withdraw", real), mock.patch.object(wiki_admin, "withdraw", real):
                other = subprocess.run([*APART, "search", "x"], cwd=a.project, env={**os.environ, "LLM_WIKI_HOME": str(a.home)}, capture_output=True)
                self.assertEqual(other.returncode, 0)
            return real(*args, **kwargs)

        with mock.patch.object(wiki_admin, "withdraw", late):
            out = a.admin("purge", "common/build/foo", "--yes")
        self.assertIn("鍵が入っていたなら、その鍵を無効にする", out)
        self.assertNotIn("どこにも公開していない", out)
        self.assertNotIn("wiki/common/build/foo.md", self.world.files())
        self.assertIn("もう公開されている", a.wiki("discard", reply.id))
        self.assertIn("これで終わり", self.assertState(a.save_again(reply.id), "published"))

    def test_the_reviewer_does_not_send_for_others(self) -> None:
        """審査役が読むついでに送り直すと、その知らせが、書いた AI に届かない。"""
        a = self.world.pc("alice")
        first, second = a.save(evidence(), page()), a.save(evidence(), page("common/two", title="二つ目の話", keywords="z"))
        self.offline(True)
        self.assertState(a.approve(first), "pending")
        self.offline(False)
        self.retry_now(a)
        a.review(second)
        self.assertEqual(len(a.outbox()), 1)
        self.assertIn("前に出せなかった分を出した: common/build/foo", a.wiki("save", "--id", "00000000", stdin=""))  # 失敗しても伝える
        self.assertEqual(a.outbox(), [])

    def test_admin_changes_on_a_shared_second(self) -> None:
        a = self.world.pc("alice")
        a.wiki("search", "x")
        with mock.patch.object(Repo, "push", return_value="通信できない"):
            for name in ("audio", "video"):
                self.assertIn("まだ公開できていない", a.admin("add-scope", name, "--description", "説明", "--yes"))
        self.assertEqual(len(a.outbox()), 2)


class ClockTest(PublishCase):
    def test_a_fast_clock_does_not_lose_the_text(self) -> None:
        a = self.world.pc("alice")
        a.now = "2026-12-22T15:00:00Z"
        reply = a.save(evidence(), page())
        self.offline(True)
        self.assertState(a.approve(reply), "pending")
        self.offline(False)
        self.retry_now(a)
        a.now = NOW
        a.wiki("search", "x")
        self.assertEqual(self.world.doc("common/build/foo").get("generated")["at"], NOW)

    def test_a_page_from_the_future_can_be_verified(self) -> None:
        a, b = self.world.pc("alice"), self.world.pc("bob")
        a.now = "2026-12-23T15:00:00Z"
        a.write(evidence(), page())
        reply = b.verify("common/build/foo", "x")
        self.assertState(reply, "published")
        self.assertEqual(self.world.doc("common/build/foo").get("status"), "stable")

    def test_a_page_from_the_future_can_be_moved(self) -> None:
        a, b = self.world.pc("alice"), self.world.pc("bob")
        a.write(evidence(), page())
        b.now = "2026-12-22T07:30:00Z"  # 時計の遅れた PC からは、未来に書いたページに見える
        self.assertState(b.save(section("move", "common/build/foo", base=b.base("common/build/foo"), to="common/zed")), "published")
        self.assertEqual(self.world.doc("common/zed").get("generated")["at"], NOW)

    def test_a_clock_that_went_back(self) -> None:
        a = self.world.pc("alice")
        reply = a.save(evidence(), page())
        self.offline(True)
        self.assertState(a.approve(reply), "pending")
        self.offline(False)
        a.repo.update_state(retry_after=time.time() + 90000)
        a.wiki("search", "x")
        self.assertEqual(a.outbox(), [])


class CrashTest(PublishCase):
    def test_a_push_whose_answer_was_lost_is_not_sent_twice(self) -> None:
        a, b = self.world.pc("alice"), self.world.pc("bob")
        a.write(evidence(), page())
        s = self.stem()
        reply = a.save(page(base=a.base("common/build/foo"), body=f"**要点**: 直した。[^{s}]"))
        real = Repo.push

        def lost(repo: Repo, commit: str) -> str | None:
            real(repo, commit)
            raise KeyboardInterrupt

        with mock.patch.object(Repo, "push", lost), self.assertRaises(KeyboardInterrupt):
            a.approve(reply)
        self.assertEqual(len(a.outbox()), 1)
        b.verify("common/build/foo", "x")
        before = self.world.commits()
        a.wiki("search", "x")
        self.assertEqual((a.outbox(), self.world.commits()), ([], before))
        self.assertEqual(self.world.doc("common/build/foo").get("status"), "stable")

    def test_an_error_reported_after_success(self) -> None:
        a = self.world.pc("alice")
        reply = a.save(evidence(), page())
        real = Repo.push

        def lies(repo: Repo, commit: str) -> str | None:
            real(repo, commit)
            repo.git("update-ref", "refs/llm-wiki/main", f"{commit}~1")
            return "通信が切れた"

        with mock.patch.object(Repo, "push", lies):
            self.assertState(a.approve(reply), "published")
        self.assertEqual(self.world.commits(), 2)

    def test_the_same_command_after_the_answer_was_lost(self) -> None:
        """push の後に落ちて、出す分と下書きの両方が残っていても、自分とぶつかったとは言わない。"""
        a = self.world.pc("alice")
        reply = a.save(evidence(), page())
        token, real = a.review(reply), Repo.push

        def lost(repo: Repo, commit: str) -> str | None:
            real(repo, commit)
            raise KeyboardInterrupt

        with mock.patch.object(Repo, "push", lost), self.assertRaises(KeyboardInterrupt):
            a.approve(reply, token)
        self.assertEqual((len(a.outbox()), len(list((a.repo.dir / "drafts").glob("*.json")))), (1, 1))
        self.assertIn("もう公開されている", self.assertState(a.approve(reply, token), "published"))
        self.assertEqual((a.outbox(), list((a.repo.dir / "drafts").glob("*.json")), self.world.commits()), ([], [], 2))

    def test_a_stop_while_tidying_up_leaves_no_published_draft(self) -> None:
        """公開した下書きだけが残ると、続きをしたときに、自分の書いたページとぶつかったことになる。"""
        a = self.world.pc("alice")
        for i, name in enumerate(("forget_draft", "remove_file")):
            reply = a.save(evidence(f"e{i}"), page(f"common/p{i}", title=f"話 {i}", keywords=f"k{i}", body=f"**要点**: {i} の話。[^e{i}]"))
            token = a.review(reply)
            with self.subTest(name=name):
                with mock.patch.object(publish_module, name, side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
                    a.approve(reply, token)
                self.assertIn("もう公開されている", self.assertState(a.approve(reply, token), "published"))
                self.assertEqual((a.outbox(), list((a.repo.dir / "drafts").glob("*.json")), self.world.commits()), ([], [], 2 + i))

    def test_a_message_nobody_can_read_stops_nothing(self) -> None:
        a = self.world.pc("alice")
        a.write(evidence(), page())
        stream = f"commit refs/heads/main\ncommitter x <x@example.com> 1798000000 +0000\ndata <<END\nx\n\nWiki-Layers: {'[' * 200000}\nEND\nfrom refs/heads/main^0\nM 100644 inline memo.txt\ndata 1\nx\n\n"
        git("fast-import", "--quiet", cwd=self.world.remote, data=stream.encode())
        self.assertRegex(a.base("common/build/foo"), r"^[0-9a-f]{40}$")
        self.assertState(a.save(section("seen", "common/build/foo", base=a.base("common/build/foo")), args=("--maintain",)), "published")

    def test_cancelling_while_nobody_knows_if_it_arrived(self) -> None:
        a = self.world.pc("alice")
        reply = a.save(evidence(), page())
        token, real = a.review(reply), Repo.push

        def lost(repo: Repo, commit: str) -> str | None:  # 届いた後、手元の記録を進める前に落ちる
            before = repo.tip()
            real(repo, commit)
            repo.git("update-ref", "refs/llm-wiki/main", before)
            raise KeyboardInterrupt

        with mock.patch.object(Repo, "push", lost), self.assertRaises(KeyboardInterrupt):
            a.approve(reply, token)
        self.offline(True)
        self.assertIn("もう届いているかもしれない", self.assertState(a.wiki("discard", reply.id), "errors"))
        self.assertEqual(len(a.outbox()), 1)
        self.offline(False)
        self.assertState(a.wiki("discard", reply.id), "published")
        self.assertEqual((a.outbox(), self.world.commits()), ([], 2))

    def test_a_failure_of_the_pc_says_how_to_go_on(self) -> None:
        a = self.world.pc("alice")
        reply = a.save(evidence(), page())
        token = a.review(reply)
        with mock.patch.object(publish_module, "refresh_view", side_effect=OSError(28, "No space left on device")):
            got = self.assertState(a.approve(reply, token), "error")
        self.assertIn("No space left on device", got)
        self.assertState(a.approve(reply, token), "published")
        self.assertEqual((a.outbox(), self.world.commits()), ([], 2))

    def test_a_file_that_is_open_elsewhere(self) -> None:
        real, tries = os.replace, []

        def busy(src, dst) -> None:
            tries.append(dst)
            if len(tries) < 3:
                raise PermissionError("使用中")
            real(src, dst)

        with mock.patch("llm_wiki.common.os.replace", busy):
            write_text(self.world.dir / "x.json", "a")
        self.assertEqual((len(tries), (self.world.dir / "x.json").read_text(encoding="utf-8")), (3, "a"))

    def test_a_half_written_file_in_the_outbox_is_skipped(self) -> None:
        a = self.world.pc("alice")
        a.wiki("search", "x")
        (a.repo.dir / "outbox").mkdir(exist_ok=True)
        (a.repo.dir / "outbox" / "1.json").write_text("{", encoding="utf-8")
        a.write(evidence(), page())

    def test_a_race_is_won_later(self) -> None:
        a = self.world.pc("alice")
        reply = a.save(evidence(), page())
        real, seen = Repo.push, []

        def beaten(repo: Repo, commit: str) -> str | None:
            if len(seen) < 2:  # 出す直前に、ほかの人が先に出す
                seen.append(commit)
                with mock.patch.object(Repo, "push", real):
                    self.world.seed({f"wiki/raw/2026/12/22/other-{len(seen)}.md": "x"})
            return real(repo, commit)

        with mock.patch.object(Repo, "push", beaten), mock.patch.object(publish_module.time, "sleep"):
            self.assertState(a.approve(reply), "published")
        self.assertEqual((len(seen), self.world.commits()), (2, 4))


class HeldTest(PublishCase):
    def test_submit_when_asked(self) -> None:
        a = self.world.pc("alice", submit="manual")
        self.assertState(a.approve(a.save(evidence(), page())), "queued")
        self.assertNotIn("wiki/common/build/foo.md", self.world.files())
        self.assertIn("common/build/foo", a.wiki("search", "LNK2019"))
        self.assertIn("まだ出していない書き込み: 1 件", a.wiki("status"))
        self.assertState(a.wiki("submit"), "published")
        self.assertIn("wiki/common/build/foo.md", self.world.files())
        self.assertIn("無い", a.wiki("submit"))

    def test_a_clash_goes_back_to_the_draft(self) -> None:
        a, b = self.world.pc("alice", submit="manual"), self.world.pc("bob")
        b.write(evidence(), page())
        s = self.stem()
        self.assertState(a.approve(a.save(page(base=a.base("common/build/foo"), body=f"**要点**: A の文。[^{s}]"))), "queued")
        self.assertState(a.approve(a.save(evidence(), page("common/other", title="ほかの話", keywords="other"))), "queued")
        b.write(page(base=b.base("common/build/foo"), body=f"**要点**: B の文。[^{s}]"))
        reply = self.assertState(a.wiki("submit"), "conflict")
        self.assertIn("wiki/common/other.md", self.world.files())
        self.assertEqual(a.outbox(), [])
        draft = re.search(r"^- ([0-9a-f]{8}): common/build/foo", reply, re.MULTILINE).group(1)
        self.assertIn(draft, a.wiki("submit"))  # もう一度動かしても、戻した分を忘れていない
        self.assertIn(f"- {draft}(conflict)", a.wiki("status"))
        # 別のセッションの AI も、前の文章を元に直せる。読むだけなら、やり直しの数に入れない
        for _ in range(15):
            self.assertIn("A の文", self.assertState(a.save_again(draft), "conflict"))
        self.assertIn("base だけ", self.assertState(a.save(page(base=a.base("common/build/foo"), body=None), draft=draft), "errors"))
        fixed = a.save(page(base=a.base("common/build/foo"), body=f"**要点**: A と B の文。[^{s}]"), draft=draft)
        self.assertState(a.approve(fixed), "queued")
        self.assertState(a.wiki("submit"), "published")
        self.assertIn("A と B の文", self.world.read("common/build/foo"))

    def test_what_is_left_is_told_along_with_a_clash(self) -> None:
        """1 件がぶつかっても、読めないものがあって出せずに残った別の書き込みのことを、黙っていない。"""
        a, b = self.world.pc("alice", submit="manual"), self.world.pc("bob")
        b.write(evidence(), page())
        b.write(evidence("two"), page("common/two", title="影がちらつく", keywords="shadow", body="**要点**: 影。[^two]"))
        s, two = self.stem(), self.world.doc("common/two").get("sources")[0]["id"]
        self.assertState(a.approve(a.save(page(base=a.base("common/build/foo"), body=f"**要点**: A の文。[^{s}]"))), "queued")
        self.assertState(a.approve(a.save(page("common/two", base=a.base("common/two"), title="影がちらつく", description="A の説明。", body=None))), "queued")
        b.write(page(base=b.base("common/build/foo"), body=f"**要点**: B の文。[^{s}]"), page("common/two", base=b.base("common/two"), title="影がちらつく", body=f"**要点**: B の影。[^{two}]"))
        with self.world.out_of_reach("common/two"):
            told = self.assertState(a.wiki("submit"), "conflict")
        self.assertIn("出せなかった分は、まだこの PC にある: common/two。", told)
        self.assertIn("もう一度「wiki を出して」", told)
        self.assertIn("common/two の中身を取り寄せられなかった", told)
        self.assertEqual(len(a.outbox()), 1)

    def test_adding_an_item_to_what_is_held(self) -> None:
        """ためた項目だけの直しに 1 つ足しても、前に渡した項目は消えない(ぶつかってはいない)。"""
        a, b, name = self.world.pc("alice", submit="manual"), self.world.pc("bob"), "common/build/foo"
        b.write(evidence(), page())
        reply = self.assertState(a.approve(a.save(page(base=a.base(name), body=None, title="新しい題名", tags="msvc, new"))), "queued")
        self.assertState(a.approve(a.save(section("page", name, description="新しい説明。"), draft=reply.id)), "queued")
        self.assertState(a.wiki("submit"), "published")
        doc = self.world.doc(name)
        self.assertEqual((doc.get("title"), doc.get("tags"), doc.get("description")), ("新しい題名", ["msvc", "new"], "新しい説明。"))

    def test_an_unreadable_draft_does_not_take_back_what_is_held(self) -> None:
        a = self.world.pc("alice", submit="manual")
        queued = self.assertState(a.approve(a.save(evidence(), page())), "queued")
        got = self.assertState(a.wiki("save", "--id", queued.id, stdin="ただの文\n"), "errors")
        self.assertIn("そのまま公開を待っている", got)
        self.assertEqual(len(a.outbox()), 1)
        self.assertState(a.wiki("submit"), "published")
        self.assertIn("wiki/common/build/foo.md", self.world.files())

    def test_what_is_held_stays_when_something_else_goes_out(self) -> None:
        a = self.world.pc("alice", submit="manual")
        self.assertState(a.approve(a.save(evidence(), page())), "queued")
        self.assertIn("公開した", a.admin("add-scope", "tools", "--description", "道具", "--yes"))
        self.assertEqual((len(a.outbox()), "wiki/common/build/foo.md" in self.world.files()), (1, False))

    def test_a_clash_is_not_forgotten_halfway(self) -> None:
        """ぶつかった分と、その上に重ねた分は、途中で落ちても下書きに残る。"""
        a, b = self.world.pc("alice", submit="manual"), self.world.pc("bob")
        b.write(evidence(), page(body=THREE))
        body = THREE.replace("[^log]", f"[^{self.stem()}]")
        first = body.replace("一つ目。", "A の一つ目。")
        self.assertState(a.approve(a.save(page(base=a.base("common/build/foo"), body=first))), "queued")
        self.assertState(a.approve(a.save(page(base=a.base("common/build/foo"), body=first.replace("二つ目。", "A の二つ目。")))), "queued")
        self.assertState(a.approve(a.save(evidence(), page("common/other", title="ほかの話", keywords="other"))), "queued")
        b.write(page(base=b.base("common/build/foo"), body=body.replace("一つ目。", "B の一つ目。")))
        with mock.patch.object(Repo, "push", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            a.wiki("submit")
        self.assertEqual(a.wiki("status").count("(conflict): common/build/foo"), 2)
        self.assertState(a.wiki("submit"), "published")
        self.assertNotIn("A の", self.world.read("common/build/foo"))

    def test_maintenance_on_top_of_what_is_held(self) -> None:
        """ためてある分を重ねたページを読んで書いた見直しは、main には当てられないので、一緒にためる。"""
        a = self.world.pc("alice", submit="manual")
        self.world.pc("bob").write(evidence(), page("common/old", title="前からの題", keywords="z"))
        self.assertState(a.save(section("seen", "common/old", base=a.base("common/old")), args=("--maintain",)), "published")
        self.assertState(a.approve(a.save(evidence(), page())), "queued")
        self.assertState(a.save(section("seen", "common/build/foo", base=a.base("common/build/foo")), args=("--maintain",)), "queued")
        s = self.stem_of(a, "common/old")
        linked = a.save(page("common/old", base=a.base("common/old"), body=f"**要点**: [foo](/common/build/foo.md) も見る。[^{s}]"), args=("--maintain",))
        self.assertState(a.approve(linked), "queued")
        self.assertState(a.wiki("submit"), "published")
        self.assertTrue(self.world.doc("common/build/foo").get("x-llm-wiki-seen"))
        self.assertIn("(build/foo.md)", self.world.read("common/old"))

    def test_what_is_held_goes_out_after_changing_the_setting(self) -> None:
        a = self.world.pc("alice", submit="manual")
        self.assertState(a.approve(a.save(evidence(), page())), "queued")
        args = ("setup-user", "--user", "alice", "--email", "alice@users.noreply.github.com", "--submit", "auto")
        self.assertIn("まだ出していない書き込み 1 件(common/build/foo)は、次に wiki を使うときに公開する", a.admin(*args))
        self.assertEqual(self.world.commits(), 1)
        a.admin(*args, "--yes")
        self.assertIn("前に出せなかった分を出した", a.wiki("search", "x"))
        self.assertIn("wiki/common/build/foo.md", self.world.files())

    def test_what_waits_is_held_after_changing_the_setting(self) -> None:
        """「頼んだとき」に変えた後で、前に出せなかった分が、頼まれないまま出ていかない。"""
        a = self.world.pc("alice")
        reply = a.save(evidence(), page())
        self.offline(True)
        self.assertState(a.approve(reply), "pending")
        self.offline(False)
        args = ("setup-user", "--user", "alice", "--email", "alice@users.noreply.github.com", "--submit", "manual")
        before = [p.read_bytes() for p in a.outbox()]
        self.assertIn("まだ出していない書き込み 1 件(common/build/foo)は、頼まれるまで出さない", a.admin(*args))
        self.assertEqual([p.read_bytes() for p in a.outbox()], before)  # 下見では、印も付けない
        a.admin(*args, "--yes")
        self.retry_now(a)
        a.wiki("search", "x")
        self.assertEqual((len(a.outbox()), self.world.commits()), (1, 1))
        self.assertState(a.wiki("submit"), "published")
        self.assertIn("wiki/common/build/foo.md", self.world.files())

    def test_offline_submit_says_it_must_be_asked_again(self) -> None:
        a = self.world.pc("alice", submit="manual")
        self.assertState(a.approve(a.save(evidence(), page())), "queued")
        self.offline(True)
        self.assertIn("もう一度「wiki を出して」", self.assertState(a.wiki("submit"), "pending"))
        self.offline(False)


if __name__ == "__main__":
    unittest.main()
