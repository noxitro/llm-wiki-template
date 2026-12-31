"""書く流れと確定の守り。人が見ていない実行・自動の見直し・確定に変わるときの審査・合わせた文章の審査し直し。"""
from __future__ import annotations

import json
import os
import re
import subprocess
import unittest
from types import SimpleNamespace
from unittest import mock

from helpers import APART, BY, NOW, WikiTest, evidence, git, page, plain, section, swapped
from llm_wiki import pages
from llm_wiki.browse import views
from llm_wiki.common import X_AUTO, load_config, plugin_version, unattended
from llm_wiki.frontmatter import Doc
from llm_wiki.repo import Repo, Tree

CONFIG = plain(load_config())
NAME = "common/build/foo"
THREE = "**要点**: a。[^log]\n\n- 一つ目。[^log]\n\n- 二つ目。[^log]"
ALONE = {"CLAUDE_CODE_SESSION_ATTENDED": "0"}
MERGED = "まだ審査していない中身があるので、審査が要る。下書きに戻した"


class GuardCase(WikiTest):
    def setUp(self) -> None:
        super().setUp()
        self.a, self.b = self.world.pc("alice"), self.world.pc("bob")

    def note(self, at: str = "main") -> str:
        return git("log", "-1", "--format=%B", at, cwd=self.world.remote)

    def offline(self, on: bool) -> None:
        gone = self.world.dir / "gone"
        self.world.remote.rename(gone) if on else gone.rename(self.world.remote)

    def put(self, doc: Doc, status: str) -> None:
        """人が、道具を通さずに書き込む。"""
        doc.set("status", status)
        self.world.seed({f"wiki/{NAME}.md": doc.render(pages.PAGE_ORDER)})

    def settling(self, **logs: str):
        """確かめた記録と、タグだけの直し。知らない `status` は決め直すので、確定になる。logs は、根拠の名前 → 本文。"""
        base, logs = self.b.base(NAME), logs or {"again": "> build\nもう一度"}
        given = [*(evidence(name, body) for name, body in logs.items()), section("verify", NAME, base=base, evidence=", ".join(logs)), page(base=base, body=None, tags="linker")]
        return self.assertState(self.b.save(*given), "review")

    def verify_only(self, pc, *more: str, maintain: bool = False, log: str = "again"):
        """審査を通さずに、確かめた記録を渡しただけの返事。"""
        return pc.save(evidence(log, "> build\nもう一度"), section("verify", NAME, base=pc.base(NAME), evidence=log), args=(*more, *(("--maintain",) if maintain else ())))


class UnattendedTest(GuardCase):
    def test_how_it_is_told(self) -> None:
        for env, expected in (({}, False), ({"CLAUDE_CODE_SESSION_ATTENDED": "0"}, True), ({"CLAUDE_CODE_SESSION_ATTENDED": "1"}, False), ({"CLAUDE_CODE_SESSION_ATTENDED": ""}, False),
                              ({"CI": "true"}, True), ({"CI": "1"}, True), ({"CI": "false"}, False), ({"CI": "true", "CLAUDE_CODE_SESSION_ATTENDED": "1"}, False)):
            with self.subTest(env=env), swapped(**{"CI": None, "CLAUDE_CODE_SESSION_ATTENDED": None, **env}):
                self.assertIs(unattended(), expected)

    def test_the_last_lines_of_the_commit(self) -> None:
        self.a.write(evidence(), page())
        lines = self.note().split("\n\n")[-1].splitlines()
        self.assertEqual([line.split(":")[0] for line in lines], ["Wiki-Change", "Wiki-By", "Wiki-Plugin", "Wiki-Review"])
        self.assertIn(f"Wiki-Plugin: {plugin_version()}", lines)
        self.a.env = {"CI": "true"}
        self.a.write(evidence("two"), page("common/two", title="影がちらつく", keywords="shadow", body="**要点**: 影。[^two]"))
        told = subprocess.run(["git", "interpret-trailers", "--parse"], input=self.note().encode(), capture_output=True).stdout.decode()
        self.assertEqual([line.split(":")[0] for line in told.splitlines()], ["Wiki-Change", "Wiki-By", "Wiki-Plugin", "Wiki-Review", "Wiki-Unattended"])
        self.assertIn("Wiki-Unattended: yes", told)

    def test_the_rules_branch_also_carries_the_version(self) -> None:
        (self.world.dir / "config.json").write_text('{"confirm_by": "self"}', encoding="utf-8")
        self.a.admin("wiki-config", "--file", str(self.world.dir / "config.json"), "--yes")
        self.assertIn(f"\nWiki-By: llm-wiki/wiki_admin\nWiki-Plugin: {plugin_version()}", self.note("rules"))

    def test_without_the_version_it_still_goes_out(self) -> None:
        with mock.patch("llm_wiki.save.plugin_version", return_value=""):
            self.a.write(evidence(), page())
        self.assertNotIn("Wiki-Plugin", self.note())
        self.assertRegex(self.note(), r"Wiki-By: .*\nWiki-Review: ")

    def test_what_the_writer_was_is_kept_through_the_review(self) -> None:
        """審査や、後から出すのを、人がいる所で動かしても、書いた時のことが残る。"""
        self.a.set_up(submit="manual")
        reply = self.a.save(evidence(), page(), args=("--unattended",))
        self.assertState(self.a.approve(reply), "queued")
        self.a.wiki("submit")
        self.assertIn("Wiki-Unattended: yes", self.note())

    def test_what_a_person_answered_is_not_unattended(self) -> None:
        self.a.env = ALONE
        reply = self.assertState(self.a.save(evidence(), page(), args=("--later", "範囲に迷う")), "later")
        self.a.env = {}
        self.assertState(self.a.approve(self.a.wiki("save", "--id", reply.id, "--answered", stdin="")), "published")
        self.assertNotIn("Wiki-Unattended", self.note())

    def test_nobody_answers_for_a_person(self) -> None:
        """人が見ていない実行では、AI が、人の代わりに選んだり、答えをもらったことにしたりできない。"""
        self.a.home.joinpath(".llm-wiki.json").write_text(json.dumps({"user": "alice", "email": "alice@users.noreply.github.com", "submit": "auto", "wikis": [self.world.url], "write": "propose"}), encoding="utf-8")
        commits = self.world.commits()
        for env, flags in ((ALONE, ()), ({}, ("--unattended",))):
            with self.subTest(env=env, flags=flags):
                self.a.env = env
                reply = self.assertState(self.a.save(evidence(), page(), args=flags), "ask")
                self.assertIn("人が見ていない実行では", self.assertState(self.a.wiki("save", "--id", reply.id, "--pick", NAME, *flags, stdin=""), "errors"))
                self.assertState(self.a.wiki("save", "--id", reply.id, "--later", *flags, stdin=""), "later")
                self.assertIn("人が見ていない実行では", self.assertState(self.a.wiki("save", "--id", reply.id, "--answered", *flags, stdin=""), "errors"))
                self.assertEqual(self.world.commits(), commits)
        self.a.env = {}
        self.assertState(self.a.approve(self.a.wiki("save", "--id", reply.id, "--pick", NAME, stdin="")), "published")

    def test_the_flag_is_remembered(self) -> None:
        """同じ作業の中では、--unattended を付け忘れても、人の代わりに答えられない。CI という環境変数だけで、人がいる作業を止めない。"""
        self.a.home.joinpath(".llm-wiki.json").write_text(json.dumps({"user": "alice", "email": "alice@users.noreply.github.com", "submit": "auto", "wikis": [self.world.url], "write": "propose"}), encoding="utf-8")
        self.a.work, self.a.env = "one", {"CLAUDE_CODE_SESSION_ATTENDED": "1"}
        reply = self.assertState(self.a.save(evidence(), page(), args=("--unattended",)), "ask")
        self.assertNotIn("--pick", reply)
        self.assertIn("--later", reply)
        told = self.assertState(self.a.wiki("save", "--id", reply.id, "--pick", NAME, stdin=page() + "\nend"), "errors")
        self.assertIn("いま渡した区切りは受け取っていない", told)
        for text in (told, self.a.wiki("save", "--id", reply.id, stdin="")):
            self.assertIn(f"人が、いまここで答えられるなら、`discard {reply.id}`", text)
        self.a.work, self.a.env = "two", {"CI": "true", "CLAUDE_CODE_SESSION_ATTENDED": "1"}
        self.assertState(self.a.approve(self.a.wiki("save", "--id", reply.id, "--pick", NAME, stdin="")), "published")

    def test_the_flag_belongs_to_the_agent_that_said_it(self) -> None:
        """Copilot の番号は、サブエージェントごとに違う。申告した AI が続ける間だけ、付け忘れても、人のいない実行のまま。"""
        self.a.home.joinpath(".llm-wiki.json").write_text(json.dumps({"user": "alice", "email": "alice@users.noreply.github.com", "submit": "auto", "wikis": [self.world.url], "write": "propose"}), encoding="utf-8")
        for number, (agent, alone) in enumerate((("one", True), ("two", False))):
            with self.subTest(agent=agent):
                name = f"common/build/n{number}"
                self.a.env = {"COPILOT_AGENT_SESSION_ID": "one"}
                reply = self.assertState(self.a.save(evidence(), page(name, f"{number} 番目の話", keywords=f"n{number}"), args=("--unattended",)), "ask")
                self.a.env = {"COPILOT_AGENT_SESSION_ID": agent}
                self.assertState(self.a.save(page(name, f"直した {number} 番目の話", body=None), draft=reply.id), "ask")
                picked = self.a.wiki("save", "--id", reply.id, "--pick", name, stdin="")
                if alone:
                    self.assertIn("人が見ていない実行では", self.assertState(picked, "errors"))
                else:
                    self.assertState(self.a.approve(picked), "published")
                    self.assertNotIn("Wiki-Unattended", self.note())

    def test_the_same_work_is_opened_by_a_person(self) -> None:
        """`-p` の続きを人が開いたら、答えられる。続くのは、AI の申告だけ。"""
        self.a.home.joinpath(".llm-wiki.json").write_text(json.dumps({"user": "alice", "email": "alice@users.noreply.github.com", "submit": "auto", "wikis": [self.world.url], "write": "propose"}), encoding="utf-8")
        self.a.work, self.a.env = "one", ALONE
        reply = self.assertState(self.a.save(evidence(), page()), "ask")
        self.a.env = {"CLAUDE_CODE_SESSION_ATTENDED": "1"}
        self.assertIn("--pick", self.assertState(self.a.wiki("save", "--id", reply.id, stdin=""), "ask"))
        self.assertState(self.a.approve(self.a.wiki("save", "--id", reply.id, "--pick", NAME, stdin="")), "published")

    def test_only_looked_at_by_another_work(self) -> None:
        """予定した実行が開いて見ただけの下書きに、書いた作業の人は答えられる。見た側は、付け忘れても答えられない。"""
        self.a.home.joinpath(".llm-wiki.json").write_text(json.dumps({"user": "alice", "email": "alice@users.noreply.github.com", "submit": "auto", "wikis": [self.world.url], "write": "propose"}), encoding="utf-8")
        self.a.work = "one"
        reply = self.assertState(self.a.save(evidence(), page()), "ask")
        self.a.work = "two"
        self.a.wiki("save", "--id", reply.id, "--unattended", stdin="")
        self.assertIn("人が見ていない実行では", self.assertState(self.a.wiki("save", "--id", reply.id, "--pick", NAME, stdin=""), "errors"))
        self.a.work = "one"
        self.assertState(self.a.approve(self.a.wiki("save", "--id", reply.id, "--pick", NAME, stdin="")), "published")

    def test_a_person_with_ci_set(self) -> None:
        self.a.write(evidence(), page())
        self.a.env = {"CI": "true", "CLAUDE_CODE_SESSION_ATTENDED": "1"}
        asked = self.assertState(self.a.save(section("close", NAME, base=self.a.base(NAME), why="もう使わない")), "ask")
        self.assertState(self.a.wiki("save", "--id", asked.id, "--answered", stdin=""), "published")

    def test_what_a_review_is_told(self) -> None:
        """見直しの下書きでは使えない --later を、案内しない。"""
        self.a.write(evidence(), page())
        asked = self.assertState(self.a.save(section("close", NAME, base=self.a.base(NAME), why="もう使わない"), maintain=True), "ask")
        self.a.env = ALONE
        told = self.assertState(self.a.wiki("save", "--id", asked.id, "--answered", stdin=""), "errors")
        self.assertIn("`question`", told)
        self.assertNotIn("--later", told)

    def test_picked_up_by_someone_who_is_there(self) -> None:
        """人のいない実行で書きかけた下書きを、人のいる別の作業で直して出した。"""
        self.a.env, self.a.work = ALONE, "one"
        reply = self.assertState(self.a.save(evidence(), page(confidence="高")), "errors")
        self.a.env, self.a.work = {}, "two"
        self.assertState(self.a.approve(self.a.save(page(body=None, confidence="◎"), draft=reply.id)), "published")
        self.assertNotIn("Wiki-Unattended", self.note())


class AutoTest(GuardCase):
    """自動の見直し(人が見ていない、--maintain の書き込み)。"""

    def setUp(self) -> None:
        super().setUp()
        self.a.write(evidence(), page())

    def events(self) -> list[dict]:
        return self.world.doc(NAME).get("verified") or []

    def test_a_draft_stays_a_draft(self) -> None:
        self.b.env = ALONE
        before = self.world.commits()
        self.assertIn("自動の見直しなので、下書きは確定にしない", self.assertState(self.verify_only(self.b, maintain=True), "published"))
        self.assertEqual((self.events(), self.world.commits()), ([], before))
        self.assertEqual(self.world.doc(NAME).get("status"), "draft")

    def test_the_declaration_is_enough(self) -> None:
        self.assertIn("下書きは確定にしない", self.verify_only(self.b, "--unattended", maintain=True))

    def test_other_checks_count_as_usual(self) -> None:
        """人が頼んだ見直しと、人が見ていない、見直しでない書き込み。"""
        text = self.world.read(NAME)
        for env, maintain in (({}, True), (ALONE, False)):
            with self.subTest(env=env, maintain=maintain):
                self.world.seed({f"wiki/{NAME}.md": text})
                self.b.env = env
                self.assertState(self.b.approve(self.assertState(self.verify_only(self.b, maintain=maintain), "review")), "published")
                self.assertEqual(self.world.doc(NAME).get("status"), "stable")
                self.assertNotIn(X_AUTO, self.events()[0])

    def test_a_settled_page_gets_more_time(self) -> None:
        self.assertState(self.b.verify(NAME), "published")
        self.b.now, self.b.env = "2027-07-01T10:00:00Z", ALONE
        self.assertIn(NAME, self.b.wiki("maintain"))
        # 要再確認を確定に戻すので、審査を通す
        reply = self.assertState(self.verify_only(self.b, maintain=True, log="later"), "review")
        self.assertState(self.b.approve(reply), "published")
        self.assertIs(self.events()[-1][X_AUTO], True)
        self.assertEqual(self.world.doc(NAME).get("stale_after"), "2027-12-28T10:00:00Z")
        self.assertRegex(self.note(), r"Wiki-Review: verify-pass .*\nWiki-Unattended: yes")
        self.assertIn("期限内なので、足さない", self.verify_only(self.b, maintain=True, log="more"))
        self.assertIn("エラー 0 件", self.b.wiki("lint"))

    def test_the_mark_is_decided_when_it_was_received(self) -> None:
        """つながらない間に自動の見直しで確かめた分を、後から人のいる作業が送り出しても、自動の分のまま。"""
        self.assertState(self.b.verify(NAME), "published")
        self.b.now, self.b.env = "2027-07-01T10:00:00Z", ALONE
        reply = self.assertState(self.verify_only(self.b, maintain=True, log="later"), "review")
        self.offline(True)
        self.b.env = {}
        self.assertState(self.b.approve(reply), "pending")
        self.offline(False)
        self.b.repo.update_state(retry_after=0)
        self.b.wiki("search", "x")
        self.assertEqual(self.b.outbox(), [])
        self.assertIs(self.events()[-1][X_AUTO], True)

    def test_what_it_is_told_to_do(self) -> None:
        """確かめても確定にできない下書きを、候補に出さない。"""
        for pc in (self.a, self.b):
            pc.now = "2027-03-01T10:00:00Z"
        waiting, alone = "だれも確かめていない", "- 動かし方: 自動"
        self.assertIn(waiting, self.b.wiki("maintain"))
        self.assertNotIn(alone, self.b.guide("maintain"))
        self.b.env = ALONE
        self.assertNotIn(waiting, self.b.wiki("maintain"))
        self.assertIn(alone, self.b.guide("maintain"))
        self.assertNotIn(alone, self.b.guide("ingest"))

    def test_a_draft_with_a_reason_to_check_again(self) -> None:
        """きっかけの付いた下書きも、自動の見直しには出さない(verify は捨てられ、見た印だけが付く)。確定のページは出す。"""
        self.a.write(evidence("two"), page("common/two", title="影がちらつく", keywords="shadow", body="**要点**: 影。[^two]", recheck_when="bar 2.0 が出たとき"))
        self.b.now, why = "2027-02-01T10:00:00Z", "確かめ直すきっかけ"
        self.assertIn(why, self.b.wiki("maintain"))
        self.b.env = ALONE
        self.assertNotIn(why, self.b.wiki("maintain"))
        self.b.env = {}
        self.assertState(self.b.verify("common/two"), "published")
        self.b.env = ALONE
        self.assertIn(why, self.b.wiki("maintain"))

    def test_one_more_does_not_help_when_two_people_are_needed(self) -> None:
        """自動の分は、合わせて 1 人分。2 件目からは、足しても期限が延びないので、足さず、候補にも出さない。"""
        self.world.rules({"wiki.config.json": json.dumps({"min_verifications": 2})})
        carol, dave, expired = self.world.pc("carol"), self.world.pc("dave"), "期限が切れた"
        for pc in (self.b, carol):
            self.assertState(pc.verify(NAME), "published")
        dave.env, dave.now = ALONE, "2027-07-05T10:00:00Z"
        self.assertIn(expired, dave.wiki("maintain"))
        self.assertIn("残りの人が確かめると延びる", self.assertState(self.verify_only(dave, maintain=True), "published"))
        self.assertEqual((len(self.events()), self.world.doc(NAME).get("stale_after")), (3, "2027-06-20T10:00:00Z"))
        dave.now = "2027-07-12T10:00:00Z"
        self.assertNotIn(expired, dave.wiki("maintain"))
        self.assertIn("もう 1 人分として数えてある", self.assertState(self.verify_only(dave, maintain=True, log="more"), "published"))
        self.assertEqual(len(self.events()), 3)
        # 人のいる見直しには出る。あと 1 人が確かめると延びる
        self.b.now = "2027-07-13T10:00:00Z"
        self.assertIn(expired, self.b.wiki("maintain"))
        self.assertState(self.b.verify(NAME, "third"), "published")
        self.assertEqual(self.world.doc(NAME).get("stale_after"), "2028-01-01T10:00:00Z")
        # 自動の分の期限が過ぎれば、また足せる
        dave.now = "2028-02-01T10:00:00Z"
        self.assertIn(expired, dave.wiki("maintain"))

    def test_it_does_not_hide_the_page_from_people(self) -> None:
        """期限が切れていて、きっかけも書いてあるページ。自動の分だけでは期限が延びないので、見た印を付けさせず、人の見直しに残す。"""
        self.a.write(page(base=self.a.base(NAME), body=None, recheck_when="bar 2.0 が出たとき"))
        self.world.rules({"wiki.config.json": json.dumps({"min_verifications": 2})})
        dave, expired, why = self.world.pc("dave"), "期限が切れた", "確かめ直すきっかけ"
        for pc in (self.b, self.world.pc("carol")):
            self.assertState(pc.verify(NAME), "published")
        dave.env, dave.now = ALONE, "2027-07-05T10:00:00Z"
        told = dave.wiki("maintain")
        self.assertIn(expired, told)
        self.assertRegex(told, why + r".*\n   すること: .*合っていれば verify、.*seen は付けない")
        self.assertState(self.verify_only(dave, maintain=True), "published")
        dave.now = self.b.now = "2027-07-12T10:00:00Z"
        self.assertNotIn(NAME, dave.wiki("maintain"))
        told = self.b.wiki("maintain")
        self.assertIn(expired, told)
        self.assertRegex(told, why + r".*\n   すること: .*合っていれば verify と seen")

    def test_the_count_and_the_term(self) -> None:
        def doc(*checks: tuple[str, str, bool]) -> Doc:
            rows = [{"by": "a/b", "at": at, "x-llm-wiki-user": user, "x-llm-wiki-read": NOW, **({X_AUTO: True} if auto else {})} for user, at, auto in checks]
            return Doc({"type": "Finding", "generated": {"by": "a/b", "at": NOW, "x-llm-wiki-user": "alice"}, "verified": rows, "sources": [{"id": "x"}]}, "")

        bob, carol = ("bob", "2027-01-01T00:00:00Z", False), ("carol", "2027-02-01T00:00:00Z", False)
        auto = [("bob", "2027-03-01T00:00:00Z", True), ("dave", "2027-04-01T00:00:00Z", True)]
        for checks, needed, expected in (
                (auto, 1, ("draft", None)),
                ([bob, *auto], 1, ("stable", "2027-09-28T00:00:00Z")),  # いちばん新しい自動の記録から 180 日
                ([bob, *auto], 2, ("draft", None)),
                ([bob, carol, *auto], 2, ("stable", "2027-07-31T00:00:00Z")),  # 自動の記録は、いくつあっても 1 人分
                ([("alice", "2027-03-01T00:00:00Z", True), bob], 1, ("stable", "2027-06-30T00:00:00Z"))):  # 書いた本人の分は、自動でも数えない
            with self.subTest(checks=checks, needed=needed):
                self.assertEqual(pages.expected_status(doc(*checks), {**CONFIG, "min_verifications": needed}), expected)


    def test_the_screen_says_why_it_is_not_counted(self) -> None:
        rows = [{"by": "a/b", "at": f"2027-0{n}-01T00:00:00Z", "x-llm-wiki-user": user, "x-llm-wiki-read": NOW, **more} for n, user, more in ((1, "bob", {}), (2, "bob", {X_AUTO: True}), (3, "alice", {X_AUTO: True}))]
        doc = Doc({"type": "Finding", "generated": {"by": "a/b", "at": NOW, "x-llm-wiki-user": "alice"}, "verified": rows, "sources": [{"id": "x"}]}, "")
        got = views.trust(SimpleNamespace(config=CONFIG), SimpleNamespace(doc=doc, meta={"updated": NOW, "stale_after": ""}))["checks"]
        self.assertEqual([(c["counted"], "自動の見直し" in c["why"]) for c in got], [(False, True), (False, True), (True, False)])


class SettleTest(GuardCase):
    """確かめた記録だけでも、確定に変わるなら、別の AI の審査を通す。"""

    def test_becoming_settled_needs_a_review(self) -> None:
        self.a.write(evidence(), page())
        reply = self.assertState(self.verify_only(self.b), "review")
        self.assertIn("ページが確定になる", reply)
        self.assertEqual(self.world.doc(NAME).get("status"), "draft")
        packet = self.b.wiki("packet", reply.id)
        self.assertIn(f"## 確かめたページ {NAME}(この記録で確定になる)", packet)
        for part in ("bar.lib が要る。", "もう一度", "show --quiet raw/2026/12/22/log-"):  # ページ・今回の根拠・前の根拠の読み方
            self.assertIn(part, packet)
        self.assertState(self.b.approve(reply), "published")
        self.assertEqual(self.world.doc(NAME).get("status"), "stable")
        self.assertIn("Wiki-Review: verify-pass claude-code/claude-sonnet-5-6", self.note())

    def test_a_record_that_does_not_settle_it_yet(self) -> None:
        self.world.rules({"wiki.config.json": json.dumps({"min_verifications": 2})})
        self.a.write(evidence(), page())
        self.assertState(self.verify_only(self.b), "published")
        self.assertIn("Wiki-Review: not-needed", self.note())
        self.assertState(self.verify_only(self.world.pc("carol")), "review")

    def test_a_record_that_settles_a_changed_page(self) -> None:
        """確かめた記録で確定にするのと一緒に、「使わない」から戻す・移す・項目を変えるなら、それも見せる。"""
        self.a.write(evidence(), page())
        asked = self.assertState(self.a.save(section("close", NAME, base=self.a.base(NAME), why="もう使わない")), "ask")
        self.assertState(self.a.wiki("save", "--id", asked.id, "--answered", stdin=""), "published")
        base, to = self.b.base(NAME), "common/link/foo"
        for at, more, told in ((NAME, (), ""), (to, (section("move", NAME, base=base, to=to),), f"{NAME} から移して、")):
            with self.subTest(at=at):
                reply = self.assertState(self.b.save(section("reopen", NAME, base=base), *more, page(at, base=base, body=None, tags="linker"),
                                                     evidence("again", "> build\nもう一度"), section("verify", at, base=base, evidence="again")), "review")
                packet = self.b.wiki("packet", reply.id)
                self.assertIn(f"## 確かめたページ {at}({told}この記録で確定になる)\n\nいまは「使わない」にしてある。", packet)
                self.assertEqual(re.findall(r"^\w+: .* → .*$", packet, re.MULTILINE), ["tags: msvc → linker"])
        self.assertState(self.b.approve(reply), "published")
        self.assertEqual(self.world.doc(to).get("status"), "stable")

    def test_a_status_put_right_is_shown(self) -> None:
        """文章はそのままで、知らない status を決め直して確定にするときも、そのページと、なぜ確定になるかと、前からある根拠の読み方を見せる。"""
        self.a.write(evidence(), page(recheck_when="foo 4.0 が出たとき"))
        self.b.verify(NAME)
        settled, soon, later = self.world.doc(NAME), self.b.now, "2027-02-28T10:00:00Z"
        checked = lambda: (evidence("again", "> build\nもう一度"), section("verify", NAME, base=self.b.base(NAME), evidence="again"))
        by_old, turned = "それを直すと、前からある確かめた記録で、確定になる。", "status: on-hold → stable"
        for what, now, seeded, given, expected, checks in (
                ("タグだけ", soon, {}, lambda: (), ("\n前の `status` は", turned, by_old), []),
                ("もう確定していて、記録は足さない", soon, {}, checked, (turned, by_old), []),
                ("記録も足して、期限が延びる", later, {}, checked, (turned, by_old), ["この記録も足す"]),
                ("足した記録で確定になる", soon, {"verified": None}, checked, (turned, "それを直し、下の確かめた記録を足すと、確定になる。"), ["この記録で確定になる"]),
                ("「使わない」から戻す", soon, {"status": "deprecated", "stale_after": None, "x-llm-wiki-closed": {"by": "x/y", "at": NOW, "x-llm-wiki-user": "alice", "why": "もう使わない", "was": {"status": "on-hold"}}},
                 lambda: (section("reopen", NAME, base=self.b.base(NAME)),), ("いまは「使わない」にしてある。", "\nその前の `status` は", "status: deprecated → on-hold → stable", by_old), [])):
            with self.subTest(what):
                doc = Doc(settled.fields, settled.body)
                for key, value in {"status": "on-hold", **seeded}.items():
                    doc.set(key, value)
                self.world.seed({f"wiki/{NAME}.md": doc.render(pages.PAGE_ORDER)})
                self.b.now = now
                reply = self.assertState(self.b.save(*given(), page(base=self.b.base(NAME), body=None, tags="linker")), "review")
                packet = self.b.wiki("packet", reply.id)
                for part in (f"## ページ {NAME}(直し。状態を決め直して、確定にする)", "bar.lib が要る。", "tags: msvc → linker", "show --quiet raw/2026/12/22/log-", *expected):
                    self.assertIn(part, packet)
                self.assertEqual(re.findall(rf"^## 確かめたページ {NAME}\((.*)\)$", packet, re.MULTILINE), checks)
                self.assertState(self.b.approve(reply), "published")
                self.assertEqual(self.world.doc(NAME).get("status"), "stable")

    def test_a_status_put_right_counts_as_reviewed(self) -> None:
        """全文を根拠と読み比べるので、文章の審査に数える。ほかのページの直しと一緒でも同じ。"""
        self.a.write(evidence(), page())
        self.b.verify(NAME)
        self.a.write(evidence("two"), page("common/two", title="影がちらつく", keywords="shadow", body="**要点**: 影。[^two]"))
        stem, doc = self.world.doc("common/two").get("sources")[0]["id"], self.world.doc(NAME)
        doc.set("status", "on-hold")
        for n, other in enumerate((lambda: (), lambda: (page("common/two", base=self.b.base("common/two"), body=f"**要点**: 濃い影。[^{stem}]"),))):
            with self.subTest(n=n):
                self.world.seed({f"wiki/{NAME}.md": doc.render(pages.PAGE_ORDER).replace("bar.lib が要る。[", f"bar.lib が要る。直接入れた文 {n}。[")})
                self.b.write(page(base=self.b.base(NAME), body=None, tags="linker"), *other())
                self.assertRegex(self.note(), r"Wiki-Review: pass \S+$")
                self.assertNotIn("審査を通らずに入った", self.a.wiki("maintain"))

    def test_a_longer_term_needs_no_review(self) -> None:
        """きっかけの出来事が起きて、期限の前に確かめ直した分。"""
        self.a.write(evidence(), page(recheck_when="foo 4.0 が出たとき"))
        self.b.verify(NAME)
        self.b.now = "2027-02-28T10:00:00Z"
        self.assertState(self.verify_only(self.b, log="later"), "published")
        self.assertIn("Wiki-Review: not-needed", self.note())

    def test_the_text_was_never_reviewed(self) -> None:
        """確かめた記録の審査を、文章の審査とは数えない。"""
        self.a.write(evidence(), page())
        text = self.world.read(NAME)
        self.world.seed({f"wiki/{NAME}.md": text.replace("bar.lib が要る。", "bar.lib が要る。直接入れた文。")})
        self.assertIn("審査を通らずに入った", self.a.wiki("maintain"))
        self.assertState(self.b.verify(NAME), "published")
        self.assertIn("審査を通らずに入った", self.a.wiki("maintain"))

    def test_checked_together_with_another_page(self) -> None:
        """ほかのページの文章と一緒に審査しても、確かめただけのページの文章まで、審査に通ったことにしない。"""
        self.a.write(evidence(), page())
        self.a.write(evidence("two"), page("common/two", title="影がちらつく", keywords="shadow", body="**要点**: 影。[^two]"))
        self.world.seed({f"wiki/{NAME}.md": self.world.read(NAME).replace("bar.lib が要る。", "bar.lib が要る。直接入れた文。")})
        stem = self.world.doc("common/two").get("sources")[0]["id"]
        self.b.write(page("common/two", base=self.b.base("common/two"), body=f"**要点**: 濃い影。[^{stem}]"),
                     evidence("again", "> build\nもう一度"), section("verify", NAME, base=self.b.base(NAME), evidence="again"))
        self.assertRegex(self.note(), rf"Wiki-Review: pass .*\nWiki-Unreviewed: wiki/{NAME}\.md$")
        self.assertEqual(self.world.doc(NAME).get("status"), "stable")
        self.assertIn("審査を通らずに入った", self.a.wiki("maintain"))

    def test_touched_together_with_another_page(self) -> None:
        """タグや日数だけを変えた・移したページも、文章は審査していない。"""
        self.a.write(evidence(), page())
        self.a.write(evidence("two"), page("common/two", title="影がちらつく", keywords="shadow", body="**要点**: 影。[^two]"))
        self.world.seed({f"wiki/{NAME}.md": self.world.read(NAME).replace("bar.lib が要る。", "bar.lib が要る。直接入れた文。")})
        stem, first, second = self.world.doc("common/two").get("sources")[0]["id"], "common/gfx/foo", "common/gfx/bar"
        for n, (touched, given) in enumerate((
                ([NAME], lambda: [page(base=self.b.base(NAME), body=None, tags="linker")]),
                ([NAME], lambda: [page(base=self.b.base(NAME), body=None, valid_days="90")]),
                ([NAME, first], lambda: [section("move", NAME, base=self.b.base(NAME), to=first)]),
                ([first, second], lambda: [section("move", first, base=self.b.base(first), to=second), evidence("again", "> build\nもう一度"), section("verify", second, base=self.b.base(first), evidence="again")]))):
            with self.subTest(n=n):
                self.b.write(page("common/two", base=self.b.base("common/two"), body=f"**要点**: 影 {n}。[^{stem}]"), *given())
                self.assertEqual(sorted(re.findall(r"^Wiki-Unreviewed: wiki/(\S+)\.md$", self.note(), re.MULTILINE)), sorted(touched))
                self.assertIn(f"{touched[-1]}\n   理由: 審査を通らずに入った", self.a.wiki("maintain"))

    def test_nothing_was_left_to_publish(self) -> None:
        """待っている間に期限が切れて、日数を延ばせなくなった。公開したとは言わない。"""
        self.a.write(evidence(), page(valid_days="30"))
        self.b.verify(NAME)
        self.b.set_up(submit="manual")
        nothing, count = "今のページから変わるものが無いので、何も出していない", self.world.commits()
        self.b.now = "2027-01-15T10:00:00Z"
        self.assertState(self.b.save(page(base=self.b.base(NAME), body=None, valid_days="90")), "queued")
        self.b.now = "2027-01-25T10:00:00Z"
        told = self.assertState(self.b.wiki("submit"), "published")
        self.assertIn(nothing, told)
        self.assertIn("日数は元のまま", told)
        self.assertNotRegex(told, "公開した。|書いた")
        # つながらない間に残した分も同じ
        self.b.set_up()
        self.b.now = "2027-01-15T10:00:00Z"
        given = page(base=self.b.base(NAME), body=None, valid_days="90")
        self.offline(True)
        self.assertState(self.b.save(given), "pending")
        self.offline(False)
        self.b.repo.update_state(retry_after=0)
        self.b.now = "2027-01-25T10:00:00Z"
        told = self.b.wiki("search", "x")
        self.assertIn(f"前に出せなかった分は、{nothing}: {NAME}", told)
        self.assertEqual((self.world.commits(), self.b.outbox()), (count, []))

    def test_more_days_do_not_settle_it_again(self) -> None:
        """期限の切れたページは、日数を延ばすだけでは、確定に戻らない。"""
        self.a.write(evidence(), page(valid_days="30"))
        self.b.verify(NAME)
        self.b.now, before = "2027-03-01T10:00:00Z", self.world.doc(NAME)
        told = self.b.save(page(base=self.b.base(NAME), body=None, valid_days="180", tags="msvc, linker"))
        self.assertIn("日数を延ばしただけでは確定に戻さない", self.assertState(told, "published"))
        after = self.world.doc(NAME)
        self.assertEqual([after.get(k) for k in ("stale_after", "x-llm-wiki-valid-days", "tags")], [before.get("stale_after"), 30, ["msvc", "linker"]])
        # 確かめた記録も一緒なら、記録を足して、審査に回す
        reply = self.b.save(page(base=self.b.base(NAME), body=None, valid_days="180"), evidence("later", "> build\nもう一度"), section("verify", NAME, base=self.b.base(NAME), evidence="later"))
        self.assertState(self.b.approve(self.assertState(reply, "review")), "published")
        after = self.world.doc(NAME)
        self.assertEqual((len(after.get("verified")), after.get("stale_after")), (2, "2027-03-31T10:00:00Z"))
        # 期限内なら、今までどおり変えられる
        self.assertState(self.b.save(page(base=self.b.base(NAME), body=None, valid_days="90")), "published")
        self.assertEqual(self.world.doc(NAME).get("stale_after"), "2027-05-30T10:00:00Z")

    def test_the_page_changed_after_the_review(self) -> None:
        """確かめたページの文章が変わっていれば、前の審査では公開しない。"""
        self.a.write(evidence(), page())
        reply = self.verify_only(self.b)
        token = self.b.review(reply)
        stem = self.world.doc(NAME).get("sources")[0]["id"]
        self.a.write(page(base=self.a.base(NAME), body=f"**要点**: 別の文。[^{stem}]"))
        self.assertState(self.b.approve(reply, token), "conflict")
        self.assertEqual(self.world.doc(NAME).get("status"), "draft")

    def test_what_the_reviewer_has_not_seen(self) -> None:
        """審査の後に、審査役に見せるものが増えたら、前の審査では公開しない。減っただけなら、そのまま公開する。"""
        self.a.write(evidence(), page())
        bare = self.world.doc(NAME)
        self.world.pc("carol").verify(NAME)
        proved = self.world.doc(NAME)
        for what, before, after, told in (
                ("知らない値になった", (bare, "draft"), (bare, "on-hold"), "status: on-hold → stable"),
                ("別の知らない値になった", (bare, "on-hold"), (bare, "withdrawn"), "status: withdrawn → stable"),
                ("知っている値になった", (bare, "on-hold"), (bare, "draft"), ""),
                ("前の記録が消えて、足さないはずの記録を足すことになった", (proved, "on-hold"), (bare, "on-hold"), "(この記録で確定になる)"),
                ("ほかの人の、審査していない記録で、確定になることになった", (bare, "on-hold"), (proved, "on-hold"), "前からある確かめた記録で、確定になる")):
            with self.subTest(what):
                self.put(*before)
                reply = self.settling()
                packet, token = self.b.wiki("packet", reply.id), self.b.review(reply)
                self.put(*after)
                reply = self.b.approve(reply, token)
                if told:
                    self.assertNotIn(told, packet)
                    self.assertIn("まだ審査していない中身がある", self.assertState(reply, "review"))
                    self.assertIn(told, self.b.wiki("packet", reply.id))
                    reply = self.b.approve(reply)
                self.assertState(reply, "published")
                self.assertEqual(self.world.doc(NAME).get("status"), "stable")

    def test_the_other_record_was_replaced_after_the_review(self) -> None:
        """2 人目が要る wiki で、審査役が見た 1 人目の記録が、審査していない、別の人の記録か、同じ人の後の記録に替わった。"""
        self.world.rules({"wiki.config.json": json.dumps({"min_verifications": 2})})
        self.a.write(evidence(), page())
        bare, checked = self.world.doc(NAME), {}
        for who, log, at in (("carol", "seen", self.b.now), ("dave", "other", self.b.now), ("carol", "later", "2026-12-22T11:00:00Z")):
            self.put(bare, "draft")
            pc = self.world.pc(who)
            pc.now = at
            self.assertState(self.verify_only(pc, log=log), "published")
            checked[log] = self.world.doc(NAME)
        self.b.now = "2026-12-22T12:00:00Z"
        for log in ("other", "later"):
            with self.subTest(log):
                self.put(checked["seen"], "draft")
                reply = self.assertState(self.verify_only(self.b), "review")
                packet, token = self.b.wiki("packet", reply.id), self.b.review(reply)
                self.put(checked[log], "draft")
                self.assertState(self.b.approve(reply, token), "review")
                for text, shown in ((packet, "seen"), (self.b.wiki("packet", reply.id), log)):
                    self.assertEqual(set(re.findall(r"raw/\S+/(seen|other|later)-\w{8}\.md", text)), {shown})
                self.assertState(self.b.approve(reply), "published")
                self.assertEqual(self.world.doc(NAME).get("status"), "stable")

    def test_the_page_is_not_kept_in_the_draft(self) -> None:
        """審査役に見せたページの文章を、下書きに残さない(後で消したページの中身が、この PC に残る)。"""
        self.a.write(evidence(), page())
        reply = self.assertState(self.verify_only(self.b), "review")
        packet = self.b.wiki("packet", reply.id)
        kept = json.dumps(json.loads((self.b.repo.dir / "drafts" / f"{reply.id}.json").read_text(encoding="utf-8")), ensure_ascii=False)
        for text, stays in (("もう一度", True), ("bar.lib が要る。", False)):  # 書いた AI が渡した根拠と、ページの文章
            self.assertIn(text, packet)
            self.assertEqual(text in kept, stays, text)

    def test_two_people_settle_it_at_the_same_time(self) -> None:
        """2 人目が要る wiki で、審査の要らなかった記録が、つながらない間に、確定にする記録になった。"""
        self.world.rules({"wiki.config.json": json.dumps({"min_verifications": 2})})
        self.a.write(evidence(), page())
        carol = self.world.pc("carol")
        given = evidence("again", "> build\nもう一度"), section("verify", NAME, base=self.b.base(NAME), evidence="again")
        self.offline(True)
        self.assertState(self.b.save(*given), "pending")
        self.offline(False)
        self.assertState(self.verify_only(carol), "published")
        self.b.repo.update_state(retry_after=0)
        self.assertIn(MERGED, self.b.wiki("search", "x"))
        self.assertEqual(self.world.doc(NAME).get("status"), "draft")


class MergedCase(GuardCase):
    def setUp(self) -> None:
        super().setUp()
        self.a.write(evidence(), page(body=THREE))
        self.body = THREE.replace("[^log]", f"[^{self.world.doc(NAME).get('sources')[0]['id']}]")

    def mine(self, pc, old: str, new: str):
        return pc.save(page(base=pc.base(NAME), body=self.body.replace(old, new)))

    def finish(self, reply) -> None:
        packet = self.b.wiki("packet", reply.id)
        self.assertIn("2 つの直しを、機械が合わせた文章", packet)
        self.assertIn("A の文。", packet)
        self.assertIn("B の文。", packet)
        self.assertState(self.b.approve(reply), "published")
        text = self.world.read(NAME)
        self.assertIn("A の文。", text)
        self.assertIn("B の文。", text)
        self.assertIn("Wiki-Review: pass", self.note())


class MergedTest(MergedCase):
    """2 人の直しを機械が合わせた文章は、だれも読んでいない。公開する前に、もう一度審査する。"""

    def test_changed_after_the_review(self) -> None:
        reply = self.mine(self.b, "二つ目。", "B の文。")
        token = self.b.review(reply)
        self.a.approve(self.mine(self.a, "一つ目。", "A の文。"))
        self.finish(self.assertState(self.b.approve(reply, token), "review"))

    def test_changed_while_it_is_being_sent(self) -> None:
        """当てた後、push するまでの間に、先を越された。"""
        reply, other = self.mine(self.b, "二つ目。", "B の文。"), self.mine(self.a, "一つ目。", "A の文。")
        words = [(pc, [*APART, "save", "--id", r.id, "--review", pc.review(r), "--reviewer", BY]) for pc, r in ((self.a, other), (self.b, reply))]
        started = [subprocess.Popen(args, cwd=pc.project, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, env={**os.environ, "LLM_WIKI_HOME": str(pc.home)}) for pc, args in words]
        told = [p.communicate(timeout=100)[0].decode("utf-8") for p in started]
        self.assertEqual(sorted(re.search(r"^state: (\S+)", t, re.MULTILINE)[1] for t in told), ["published", "review"])
        text = self.world.read(NAME)
        self.assertNotEqual("A の文。" in text, "B の文。" in text, "合わせた文章は、まだ出ていない")

    def test_what_waited_comes_back(self) -> None:
        reply = self.mine(self.b, "二つ目。", "B の文。")
        token = self.b.review(reply)
        self.offline(True)
        self.assertState(self.b.approve(reply, token), "pending")
        self.offline(False)
        self.a.approve(self.mine(self.a, "一つ目。", "A の文。"))
        self.b.repo.update_state(retry_after=0)
        told = self.b.wiki("search", "x")
        self.assertIn(MERGED, told)
        self.assertNotRegex(told, r"\(\s*\)")
        self.assertIn(f"`save --id {reply.id}`", told)
        self.assertNotIn("B の文。", self.world.read(NAME))
        self.assertEqual(self.b.outbox(), [])
        self.finish(self.assertState(self.b.wiki("save", "--id", reply.id), "review"))

    def test_what_was_kept_until_asked(self) -> None:
        self.b.set_up(submit="manual")
        reply = self.mine(self.b, "二つ目。", "B の文。")
        self.assertState(self.b.approve(reply), "queued")
        self.a.approve(self.mine(self.a, "一つ目。", "A の文。"))
        told = self.assertState(self.b.wiki("submit"), "conflict")
        self.assertIn(MERGED, told)
        self.assertIn(f"- {reply.id}: {NAME}", told)
        self.assertNotIn("今のページに合わなかった", told)
        self.assertState(self.b.approve(self.b.wiki("save", "--id", reply.id)), "queued")
        self.b.wiki("submit")
        self.assertIn("B の文。", self.world.read(NAME))

    def test_other_pages_do_not_matter(self) -> None:
        """ほかのページや、文章でない所が変わっただけなら、審査し直さない。"""
        reply = self.mine(self.b, "二つ目。", "B の文。")
        token = self.b.review(reply)
        self.a.write(evidence("two"), page("common/two", title="影がちらつく", keywords="shadow", body="**要点**: 影。[^two]"))
        self.assertState(self.a.save(page(base=self.a.base(NAME), body=None, tags="msvc, linker")), "published")
        self.assertState(self.b.approve(reply, token), "published")

    def test_a_reviewed_page_that_is_not_needed_any_more(self) -> None:
        """審査した時より、審査の要るページが減っただけなら、そのまま進む。"""
        self.a.write(evidence("two"), page("common/two", title="影がちらつく", keywords="shadow", body="**要点**: 影。[^two]"))
        stem = self.world.doc("common/two").get("sources")[0]["id"]
        same = lambda pc: page("common/two", base=pc.base("common/two"), body=f"**要点**: 濃い影。[^{stem}]")
        reply = self.b.save(page(base=self.b.base(NAME), body=self.body.replace("二つ目。", "B の文。")), same(self.b))
        token = self.b.review(reply)
        self.a.write(same(self.a))
        self.assertState(self.b.approve(reply, token), "published")


class LeaningTest(MergedCase):
    """リンクの先を移す・まとめる書き込みが、まだ公開されていないとき。"""

    def setUp(self) -> None:
        super().setUp()
        self.a.write(evidence("base"), page("common/base", title="鏡の写り方", keywords="mirror", body="**要点**: 影の元。[^base]"))
        self.a.write(evidence("two"), page("common/two", title="影がちらつく", keywords="shadow", body="**要点**: 影。[^two]"))
        self.body = self.body.replace("一つ目。", "[影](/common/two.md) を見る。")
        self.a.write(page(base=self.a.base(NAME), body=self.body))

    def refuse(self, moved: str):
        """moved が案内だけになった木を、サーバーが断る。"""
        real = Repo.push

        def push(repo: Repo, commit: str) -> str:
            text = Tree(repo, commit).read(f"wiki/{moved}.md") or ""
            return "! [remote rejected] main -> main (hook declined)" if "superseded_by" in text else real(repo, commit)

        return mock.patch.object(Repo, "push", push)

    def move(self) -> str:
        self.b.base(NAME)  # つながる間に、中身を取り寄せておく
        return section("move", "common/two", base=self.b.base("common/two"), to="common/gfx/two")

    def again(self) -> None:
        self.b.repo.update_state(retry_after=0)

    def left(self) -> dict[str, str]:
        """下書きに戻った分の、書くページと状態。"""
        found = [json.loads(p.read_text(encoding="utf-8")) for p in (self.b.repo.dir / "drafts").glob("*.json")]
        return {d["sections"][-1]["name"].removeprefix("wiki/").removesuffix(".md"): d["state"] for d in found}

    def test_a_merge_that_was_refused(self) -> None:
        """リンクの先は、公開済みの案内を 1 つ挟んで、断られて残っている retire に当たる。"""
        self.assertState(self.a.save(section("move", "common/two", base=self.a.base("common/two"), to="common/gfx/two")), "published")
        stem = self.world.doc("common/base").get("sources")[0]["id"]
        with self.refuse("common/gfx/two"):
            merge = self.b.save(page("common/base", base=self.b.base("common/base"), body=f"**要点**: 影の元。影。[^{stem}]"),
                                section("retire", "common/gfx/two", base=self.b.base("common/gfx/two"), to="common/base"))
            self.assertState(self.b.approve(merge, self.b.review(merge)), "pending")
            reply = self.mine(self.b, "二つ目。", "B の文。")
            self.assertState(self.b.approve(reply, self.b.review(reply)), "pending")
        self.again()
        self.b.wiki("search", "x")
        self.assertEqual(self.b.outbox(), [])
        self.assertIn("](../base.md)", self.world.read(NAME))

    def test_the_move_came_back(self) -> None:
        """移すのがぶつかって戻っても、リンクしているだけのページに、ぶつかった所は無い。審査だけをやり直す。"""
        move, stem = self.move(), self.world.doc("common/two").get("sources")[0]["id"]
        self.offline(True)
        self.b.save(move)
        reply = self.mine(self.b, "二つ目。", "B の文。")
        self.assertState(self.b.approve(reply, self.b.review(reply)), "pending")
        self.offline(False)
        self.a.write(page("common/two", base=self.a.base("common/two"), body=f"**要点**: 別の影。[^{stem}]"))
        self.again()
        self.assertIn(f"({NAME})は、{MERGED}", self.b.wiki("search", "x"))
        self.assertEqual(self.left(), {"common/two": "conflict", NAME: "review"})
        self.assertState(self.b.approve(self.assertState(self.b.wiki("save", "--id", reply.id), "review")), "published")
        self.assertIn("](../two.md)", self.world.read(NAME))

    def test_the_move_was_refused_for_what_it_says(self) -> None:
        """ほかの書き込みは通ったので、移すのは下書きに戻る。リンクしているだけのページは、続けて行き先を決める。"""
        move = self.move()
        self.offline(True)
        self.b.save(move)
        for reply in (self.mine(self.b, "二つ目。", "B の文。"), self.b.save(evidence("n"), page("common/other", title="起動で落ちる", keywords="crash", body="**要点**: 別。[^n]"))):
            self.assertState(self.b.approve(reply, self.b.review(reply)), "pending")
        self.offline(False)
        self.again()
        with self.refuse("common/two"):
            self.assertIn(f"({NAME})は、{MERGED}", self.b.wiki("search", "x"))
        self.assertEqual((self.left(), self.b.outbox()), ({"common/two": "errors", NAME: "review"}, []))
        self.assertTrue(self.world.read("common/other"))


class ReviewAgainTest(MergedCase):
    """審査をやり直すときの、合い言葉と、止まり方。"""

    def test_it_changed_while_it_was_being_read(self) -> None:
        """2 部目を読む前に合わさったら、合い言葉を出さず、1 部目から読み直させる。"""
        long = "\n".join(f"{n} 行目の、長い出力。" for n in range(400))
        reply = self.b.save(*(evidence(name, f"> build\n{name}\n{long}") for name in ("m1", "m2")), page(base=self.b.base(NAME), body=self.body.replace("二つ目。", "B の文。[^m1][^m2]")))
        first, token = self.b.wiki("packet", self.assertState(reply, "review").id), self.b.review(reply)
        self.a.approve(self.mine(self.a, "一つ目。", "A の文。"))
        self.b.wiki("search", "x")  # 同じ PC の別の AI が、読む位置を新しくする
        self.assertCut(first)
        self.b.wiki("packet", reply.id)  # 次の審査役が読み始めても、先の審査役には、続きも、新しい合い言葉も渡さない
        self.assertCut(first)
        self.assertState(self.b.approve(reply, token), "review")
        self.assertState(self.b.approve(reply), "published")

    def assertCut(self, first: str) -> None:
        """1 部目の続きは読めない。"""
        told = self.b.rest(first).removeprefix(first)
        self.assertIn("1 部目から読み直す", told)
        self.assertNotRegex(told, r"合格 \w{8}")

    def test_it_got_shorter_while_it_was_being_read(self) -> None:
        """2 部目を読む前に、見せるものが減った。続きを出すと、切れ目がずれて、どの部にも出ない行ができるので、1 部目から読み直させる。"""
        doc, lines = self.world.doc(NAME), {name: [f"{name} の {n:03d} 行目の出力。" for n in range(370)] for name in ("m1", "m2")}
        for what, note, status in (("知らない status が、直された", None, "draft"), ("ほかの道具の項目が、消えた", "x" * 400, "on-hold")):
            with self.subTest(what):
                doc.set("other-tool", note)
                self.put(doc, "on-hold")
                reply = self.settling(**{name: "\n".join(["> build", *found]) for name, found in lines.items()})
                first = self.b.wiki("packet", reply.id)
                doc.set("other-tool", None)
                self.put(doc, status)
                self.b.wiki("search", "x")  # 同じ PC の別の AI が、読む位置を新しくする
                self.assertCut(first)
                second = self.b.wiki("packet", reply.id)
                self.assertCut(first)
                told = self.b.rest(second)
                self.assertEqual([line for found in lines.values() for line in found if told.count(line) != 1], [])
                self.assertState(self.b.approve(reply, re.search(r"`合格 (\w{8})`", told)[1]), "published")

    def test_it_got_longer_again_after_a_shorter_reading(self) -> None:
        """短くなった束を読んだ審査役の合格では、また増えた中身を公開しない。"""
        doc = self.world.doc(NAME)
        self.put(doc, "on-hold")
        reply = self.settling()
        first = self.b.wiki("packet", reply.id)
        self.put(doc, "draft")
        self.b.wiki("search", "x")
        second, token = self.b.wiki("packet", reply.id), self.b.review(reply)
        self.assertEqual(["status: on-hold → stable" in text for text in (first, second)], [True, False])
        self.put(doc, "on-hold")
        self.assertState(self.b.approve(reply, token), "review")
        self.assertState(self.b.approve(reply), "published")

    def test_a_link_to_a_page_whose_move_was_refused(self) -> None:
        """サーバーに断られて残っている移動の先へ、リンクが張り替わる。審査をくり返さず、移動と一緒に待つ。"""
        self.a.write(evidence("two"), page("common/two", title="影がちらつく", keywords="shadow", body="**要点**: 影。[^two]"))
        real = Repo.push

        def push(repo: Repo, commit: str) -> str:
            return "! [remote rejected] main -> main (hook declined)" if "wiki/common/gfx/two.md" in Tree(repo, commit) else real(repo, commit)

        with mock.patch.object(Repo, "push", push):
            self.assertState(self.b.save(section("move", "common/two", base=self.b.base("common/two"), to="common/gfx/two")), "pending")
            reply = self.mine(self.b, "二つ目。", "[影](/common/two.md) を見る。")
            self.assertState(self.b.approve(reply, self.b.review(reply)), "pending")
        self.b.repo.update_state(retry_after=0)
        self.b.wiki("search", "x")
        self.assertEqual(self.b.outbox(), [])
        self.assertIn("](../gfx/two.md)", self.world.read(NAME))

    def test_a_mark_that_never_matches(self) -> None:
        """公開の直前に戻されたら、前の審査は使わない。中身が同じに見えても、次の審査を数えて、必ず止まる。"""
        reply, seen = self.mine(self.b, "二つ目。", "B の文。"), []
        with mock.patch("llm_wiki.publish.marks", return_value={NAME: "x"}):
            for _ in range(load_config()["max_reviews"]):
                seen.append(self.b.approve(reply, self.b.review(reply)).state)
        self.assertEqual(seen, ["review"] * (len(seen) - 1) + ["stopped"])

    def test_it_stops_when_it_never_ends(self) -> None:
        reply = self.mine(self.b, "二つ目。", "B の文。")
        limit = load_config()["max_reviews"]
        for n in range(limit):
            token = self.b.review(reply)
            self.a.approve(self.mine(self.a, "一つ目。", f"A の文 {n}。"))
            told = self.assertState(self.b.approve(reply, token), "review" if n < limit - 1 else "stopped")
        # もう審査に進めないので、審査を頼ませない。出口と、出直すのに要る中身を見せる
        for told in (told, self.assertState(self.b.wiki("save", "--id", reply.id), "stopped")):
            self.assertIn("公開まで進まない", told)
            self.assertIn(f"`discard {reply.id}` の後に、新しい下書きとして", told)
            self.assertIn("B の文。", told)
        self.assertIn(f"`discard {reply.id}`", self.assertState(self.b.wiki("packet", reply.id), "stopped"))
        self.assertNotIn("B の文。", self.world.read(NAME))
        self.assertIn(reply.id, self.b.wiki("status"))


if __name__ == "__main__":
    unittest.main()
