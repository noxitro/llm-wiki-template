"""種類ごとの見出し・確定の条件・確かめ直すきっかけ。"""
from __future__ import annotations

import json
import unittest

from helpers import WikiTest, evidence, page, section
from llm_wiki import common, pages
from llm_wiki.frontmatter import Doc

FOUND = "**要点**: bar.lib が要る。[^log]\n\n## 分かったこと\n\nbar.lib が要る。[^log]\n\n## 当てはまる条件\n\nfoo 3.2[^log]"
CONFIG = common.WIKI_CONFIG


class HeadingTest(WikiTest):
    def setUp(self) -> None:
        super().setUp()
        self.a = self.world.pc("alice")
        self.a.headings = True

    def test_a_page_needs_the_headings_of_its_type(self) -> None:
        reply = self.assertState(self.a.save(evidence(), page()), "errors")
        self.assertIn("`## 分かったこと`、`## 当てはまる条件`", reply)
        self.assertState(self.a.save(evidence(), page(body=FOUND)), "review")
        # ほかの見出しを足すのは自由
        self.assertState(self.a.save(evidence(), page(body=FOUND + "\n\n## 補足\n\nなし。[^log]")), "review")

    def test_an_empty_heading_is_not_enough(self) -> None:
        for bad in ("## 当てはまる条件", "## 当てはまる条件\n\n### 環境"):
            reply = self.assertState(self.a.save(evidence(), page(body=FOUND.split("## 当て")[0] + bad)), "errors")
            self.assertIn("見出しの下が空: `## 当てはまる条件`", reply)

    def test_headings_in_code_do_not_count(self) -> None:
        self.assertEqual(pages.sections("## a\n```\n## b\nx\n```\n## c\n"), {"a": True, "c": False})
        self.assertEqual(pages.sections("## a\n[^x]: 題名\n"), {"a": False})

    def test_every_type_can_be_written(self) -> None:
        for kind, rule in common.load_config()["types"].items():
            body = "**要点**: 要る。[^log]" + "".join(f"\n\n## {h}\n\n分かっていない。[^log]" for h in rule["headings"])
            with self.subTest(kind):
                self.assertState(self.a.save(evidence(), page(f"common/x/{kind.lower()}", title=f"{kind} の話", keywords=f"kw{kind}", body=body, type=kind)), "review")


class ConfirmTest(WikiTest):
    """書いた本人の、別の作業での確認を数える wiki。"""

    def setUp(self) -> None:
        super().setUp()
        self.world.rules({CONFIG: json.dumps({"confirm_by": "self"})})
        self.a = self.world.pc("alice")
        self.a.work = "one"
        self.a.write(evidence(), page())

    def again(self, now: str, work: str) -> str:
        self.a.now, self.a.work = now, work
        return self.a.verify("common/build/foo")

    def test_the_same_person_counts_once(self) -> None:
        """min_verifications は、記録の数ではなく、確かめた人の数。"""
        self.world.rules({CONFIG: json.dumps({"confirm_by": "self", "min_verifications": 2})})
        for now, work in (("2026-12-23T11:00:00Z", "two"), ("2026-12-24T11:00:00Z", "three")):
            self.assertState(self.again(now, work), "published")
        text = self.world.read("wiki/common/build/foo.md")
        self.assertEqual(len(self.world.doc("common/build/foo").get("verified")), 2)
        self.assertIn('status: "draft"', text)
        for name in ("ingest", "maintain"):
            self.assertIn("2 人分の記録が要る", self.a.guide(name))
        b = self.world.pc("bob")
        b.now, b.work = "2026-12-25T11:00:00Z", "four"
        b.verify("common/build/foo", "other")
        self.assertIn('status: "stable"', self.world.read("wiki/common/build/foo.md"))

    def test_the_same_work_does_not_count(self) -> None:
        self.assertIn("書いたのと同じ作業", self.again("2026-12-22T11:00:00Z", "one"))
        self.assertIn('status: "draft"', self.world.read("wiki/common/build/foo.md"))

    def test_another_work_counts(self) -> None:
        self.assertState(self.again("2026-12-22T11:00:00Z", "two"), "published")
        text = self.world.read("wiki/common/build/foo.md")
        self.assertIn('status: "stable"', text)
        self.assertNotIn('"two"', text)  # 番号そのものは残さない
        self.assertEqual(self.a.wiki("lint").count("ERROR"), 0)

    def test_both_can_wait_for_the_same_submit(self) -> None:
        """書いた分と確かめた分を、まとめて出しても、確かめた記録が残る。"""
        a = self.world.pc("carol", submit="manual")
        a.work = "one"
        a.approve(a.save(evidence("w"), page("common/late", title="後で出す話", keywords="late", body="**要点**: 要る。[^w]")))
        a.now, a.work = "2026-12-24T10:00:00Z", "two"
        a.verify("common/late")
        a.now = "2026-12-25T10:00:00Z"
        a.wiki("submit")
        text = self.world.read("wiki/common/late.md")
        self.assertIn('status: "stable"', text)
        self.assertTrue([f for f in self.world.files() if "/again-" in f])

    def test_a_page_can_move_after_the_condition_changed(self) -> None:
        self.again("2026-12-22T11:00:00Z", "two")
        self.world.rules({CONFIG: "{}"})
        self.assertState(self.a.save(section("move", "common/build/foo", base=self.a.base("common/build/foo"), to="common/moved/foo")), "published")
        self.assertIn('status: "draft"', self.world.read("wiki/common/moved/foo.md"))

    def test_without_the_mark_a_day_must_pass(self) -> None:
        self.assertIn("書いたのと同じ作業", self.again("2026-12-23T09:59:00Z", ""))
        self.assertState(self.again("2026-12-23T10:01:00Z", ""), "published")
        self.assertIn('status: "stable"', self.world.read("wiki/common/build/foo.md"))

    def test_a_number_that_changes_inside_one_talk(self) -> None:
        """Copilot の番号は、同じ会話の中でも、サブエージェントごとに違う。別の作業だとは決めずに、1 日待つ。"""
        self.a.work = ""
        self.a.env = {"COPILOT_AGENT_SESSION_ID": "sub-1"}
        self.a.write(evidence("w"), page("common/early", title="先に書く話", keywords="early", body="**要点**: 要る。[^w]"))
        self.a.env = {"COPILOT_AGENT_SESSION_ID": "sub-2"}
        for now, status in (("2026-12-22T10:05:00Z", "draft"), ("2026-12-23T10:05:00Z", "stable")):
            self.a.now = now
            self.a.verify("common/early")
            text = self.world.read("wiki/common/early.md")
            self.assertIn(f'status: "{status}"', text)
            self.assertNotIn("x-llm-wiki-session", text)

    def test_the_default_still_needs_another_person(self) -> None:
        self.world.rules({CONFIG: "{}"})
        self.assertIn("書いた本人", self.again("2026-12-24T10:00:00Z", "two"))


class RecheckTest(WikiTest):
    def test_the_reason_to_check_again(self) -> None:
        a = self.world.pc("alice")
        a.write(evidence(), page(recheck_when="foo 4.0 が出たとき"))
        self.assertIn('x-llm-wiki-recheck-when: "foo 4.0 が出たとき"', self.world.read("wiki/common/build/foo.md"))
        self.assertIn("recheck_when: foo 4.0 が出たとき", a.wiki("show", "common/build/foo"))
        self.assertNotIn("確かめ直すきっかけ", a.wiki("maintain"))
        a.now = "2027-02-22T10:00:00Z"
        self.assertIn("確かめ直すきっかけ", a.wiki("maintain"))
        # 値を空にすると消える。文章なので、審査が要る
        a.write(section("page", "common/build/foo", base=a.base("common/build/foo"), recheck_when=""))
        self.assertNotIn("recheck-when", self.world.read("wiki/common/build/foo.md"))
        self.assertState(a.save(evidence("b", body="> x\ny"), page("common/x", title="別の話", keywords="zzz", body="**要点**: 要る。[^b]", recheck_when="あ" * 201)), "errors")


    def test_checking_again_before_the_end_of_the_term(self) -> None:
        """きっかけの出来事が起きたら、期限の前でも、確かめ直した記録が残る。"""
        a, b = self.world.pc("alice"), self.world.pc("bob")
        a.write(evidence(), page(recheck_when="foo 4.0 が出たとき"))

        def check(now: str, name: str) -> str:
            b.now = now
            base = b.base("common/build/foo")
            reply = b.save(evidence(name, body=f"> build\n{name}"), section("verify", "common/build/foo", base=base, evidence=name), section("seen", "common/build/foo", base=base), maintain=True)
            return b.approve(reply) if reply.state == "review" else reply
        self.assertState(check("2026-12-22T11:00:00Z", "one"), "published")
        self.assertIn("足さない", check("2026-12-22T12:00:00Z", "two"))
        b.now = "2027-02-28T10:00:00Z"
        self.assertIn("確かめ直すきっかけ", b.wiki("maintain"))
        self.assertState(check("2027-02-28T10:00:00Z", "three"), "published")
        self.assertIn('stale_after: "2027-08', self.world.read("wiki/common/build/foo.md"))
        self.assertNotIn("確かめ直すきっかけ", b.wiki("maintain"))

    def test_what_an_older_version_left_can_go_out(self) -> None:
        a = self.world.pc("alice", submit="manual")
        self.world.pc("bob").write(evidence(), page())
        a.approve(a.save(section("page", "common/build/foo", base=a.base("common/build/foo"), description="直した説明。")))
        for path in (a.repo.dir / "outbox").glob("*.json"):  # 前の版には、この項目が無い
            change = json.loads(path.read_text(encoding="utf-8"))
            for op in change["ops"]:
                op["base"].pop("recheck_when")
            path.write_text(json.dumps(change), encoding="utf-8")
        a.wiki("submit")
        self.assertIn("直した説明。", self.world.read("common/build/foo"))


class DocTest(unittest.TestCase):
    def test_marks(self) -> None:
        doc = Doc.parse("---\ntype: Finding\n---\n")
        self.assertEqual(pages.confirmed(doc, common.load_config()), {})


if __name__ == "__main__":
    unittest.main()
