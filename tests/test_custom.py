"""種類ごとの見出し・確定の条件・確かめ直すきっかけと、その wiki だけの設定と決まり。"""
from __future__ import annotations

import json
import re
import unittest

from helpers import WikiTest, evidence, git, page, section
from llm_wiki import common, custom, pages
from llm_wiki.frontmatter import Doc

FOUND = "**要点**: bar.lib が要る。[^log]\n\n## 分かったこと\n\nbar.lib が要る。[^log]\n\n## 当てはまる条件\n\nfoo 3.2[^log]"
CONFIG, RULES = common.WIKI_CONFIG, common.WIKI_RULES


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
        self.world.seed({CONFIG: json.dumps({"confirm_by": "self"})})
        self.a = self.world.pc("alice")
        self.a.work = "one"
        self.a.write(evidence(), page())

    def again(self, now: str, work: str) -> str:
        self.a.now, self.a.work = now, work
        return self.a.save(evidence("again", body="> build\nok"), section("verify", "common/build/foo", base=self.a.base("common/build/foo"), evidence="again"))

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
        a.save(evidence("again", body="> build\nok"), section("verify", "common/late", base=a.base("common/late"), evidence="again"))
        a.now = "2026-12-25T10:00:00Z"
        a.wiki("submit")
        text = self.world.read("wiki/common/late.md")
        self.assertIn('status: "stable"', text)
        self.assertTrue([f for f in self.world.files() if "/again-" in f])

    def test_a_page_can_move_after_the_condition_changed(self) -> None:
        self.again("2026-12-22T11:00:00Z", "two")
        self.world.seed({CONFIG: "{}"})
        self.assertState(self.a.save(section("move", "common/build/foo", base=self.a.base("common/build/foo"), to="common/moved/foo")), "published")
        self.assertIn('status: "draft"', self.world.read("wiki/common/moved/foo.md"))

    def test_without_the_mark_a_day_must_pass(self) -> None:
        self.assertIn("書いたのと同じ作業", self.again("2026-12-23T09:59:00Z", ""))
        self.assertState(self.again("2026-12-23T10:01:00Z", ""), "published")
        self.assertIn('status: "stable"', self.world.read("wiki/common/build/foo.md"))

    def test_the_default_still_needs_another_person(self) -> None:
        self.world.seed({CONFIG: "{}"})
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
            return b.save(evidence(name, body=f"> build\n{name}"), section("verify", "common/build/foo", base=base, evidence=name), section("seen", "common/build/foo", base=base))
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


class OwnTest(WikiTest):
    """その wiki だけの設定と決まり。"""

    def setUp(self) -> None:
        super().setUp()
        self.a, self.b = self.world.pc("alice"), self.world.pc("bob")

    def file(self, text: str) -> str:
        path = self.world.dir / "own.txt"
        path.write_text(text, encoding="utf-8")
        return str(path)

    def there(self, name: str) -> bool:
        return name in git("ls-tree", "--name-only", "main", cwd=self.world.remote).split()

    def test_a_type_is_added_for_this_wiki_only(self) -> None:
        path = self.file(json.dumps({"types": {"Incident": {"about": "起きた障害", "headings": ["影響"]}, "Finding": None}}))
        seen = self.a.admin("wiki-config", "--file", path)
        self.assertIn("まだ何も変えていない", seen)
        self.assertFalse(self.there(CONFIG))
        self.assertIn("公開した", self.a.admin("wiki-config", "--file", path, "--yes"))
        self.assertIn("`Incident`: 起きた障害。見出しは `## 影響`", self.a.wiki("guide", "ingest"))  # 書いた本人は、もう見ている
        self.assertNotIn("`Finding`", self.a.wiki("guide", "ingest"))
        self.assertIn("`## 影響`", self.assertState(self.a.save(evidence(), page(type="Incident")), "errors"))
        # 足した種類の説明も、AI への指示になる
        self.assertState(self.b.wiki("guide", "ingest"), "rules_changed")

    def test_words_nobody_showed_stay_unaccepted(self) -> None:
        """設定か決まりの片方を書いただけで、見せていないもう片方まで認めたことにしない。"""
        self.world.seed({RULES: "- 見せていない決まり。\n"})
        self.b.admin("wiki-config", "--file", self.file('{"valid_days": 90}'), "--yes")
        self.assertNotIn("見せていない決まり", self.b.wiki("guide", "query"))
        self.world.seed({RULES: "", CONFIG: json.dumps({"types": {"Finding": {"about": "見せていない説明", "headings": ["見せていない見出し"]}}})})
        self.b.admin("wiki-rules", "--file", self.file("- 自分の決まり。"), "--yes")
        self.assertState(self.b.wiki("guide", "ingest"), "rules_changed")
        self.world.seed({"wiki/common/x.md": "---\ntype: Finding\n---\n# x\n"})
        self.assertNotIn("見せていない", self.b.wiki("lint"))
        self.assertIn("決まりを確かめた後に出る", self.b.wiki("lint"))

    def test_a_new_type_comes_before_the_usual_ones(self) -> None:
        got, _ = custom.overlay(common.load_config(), json.dumps({"types": {"Trap": {"about": "変えた", "headings": []}, "Incident": {"about": "起きた障害", "headings": []}}}))
        self.assertEqual([*got["types"]], ["Incident", "Trap", "Decision", "Playbook", "Finding"])

    def test_the_number_goes_up_with_the_first_change(self) -> None:
        self.world.seed({"wiki/index.md": self.world.read("wiki/index.md").replace("x-llm-wiki-format: 2", "x-llm-wiki-format: 1")})
        self.a.admin("wiki-rules", "--file", self.file("- 決まり。"), "--yes")
        self.assertIn("x-llm-wiki-format: 2", self.world.read("wiki/index.md"))

    def test_accepting_nothing_is_fine(self) -> None:
        self.assertIn("認めるものも無い", self.a.admin("wiki-rules", "--accept", "latest", "--yes"))
        self.assertEqual(self.a.code, 0)

    def test_wrong_settings_do_not_get_in(self) -> None:
        for bad in ('{"push_attempts": 1}', '{"valid_days": 0}', "[]", "{", '{"types": {"x": {"about": "a", "headings": []}}}', '{"types": {"Finding": {"about": "a", "headings": ["## x"]}}}',
                    '{"types": {"Trap": null, "Finding": null, "Decision": null, "Playbook": null}}', '{"confirm_by": "nobody"}'):
            with self.subTest(bad):
                self.assertState(self.a.admin("wiki-config", "--file", self.file(bad), "--yes"), "errors")

    def test_broken_settings_pushed_by_hand_are_named_and_not_used(self) -> None:
        self.world.seed({CONFIG: '{"valid_days": "多め"}'})
        self.assertRegex(self.a.wiki("lint"), r"wiki\.config\.json.*valid_days")
        self.a.write(evidence(), page())

    def test_rules_are_used_only_after_the_person_accepts_them(self) -> None:
        self.assertIn("公開した", self.a.admin("wiki-rules", "--file", self.file("- ビルドの話は common/build を先に見る。"), "--yes"))
        for name in ("query", "ingest", "maintain", "review"):
            self.assertIn("common/build を先に見る", self.a.wiki("guide", name) + self.a.wiki("guide", name, "--part", "2"))
        for reply in (self.b.wiki("guide", "ingest"), self.b.save(evidence(), page())):
            self.assertState(reply, "rules_changed")
        reading = self.b.wiki("guide", "query")
        self.assertIn("まだこの人に見せていない", reading)
        self.assertNotIn("common/build を先に見る", reading)
        self.assertIn("0 ページ", self.b.wiki("list"))  # 読むのは続けられる
        shown = self.b.admin("wiki-rules")
        self.assertIn("common/build を先に見る", shown)
        mark = re.search(r"--accept (\w+)", shown).group(1)
        self.b.admin("wiki-rules", "--accept", mark)
        self.assertState(self.b.wiki("guide", "ingest"), "rules_changed")  # --yes を付けるまでは、見せるだけ
        self.b.admin("wiki-rules", "--accept", mark, "--yes")
        self.assertIn("common/build を先に見る", self.b.wiki("guide", "ingest"))
        self.b.write(evidence(), page())
        # 中身が変わったら、もう一度。前の印では認められない
        self.a.admin("wiki-rules", "--file", self.file("- 別の決まり。"), "--yes")
        self.assertState(self.b.wiki("guide", "ingest"), "rules_changed")
        self.assertIn("決まりが変わっている", self.b.admin("wiki-rules", "--accept", mark, "--yes"))

    def test_an_empty_file_takes_the_rules_away(self) -> None:
        self.a.admin("wiki-rules", "--file", self.file("- 決まり。"), "--yes")
        self.a.admin("wiki-rules", "--file", self.file(""), "--yes")
        self.assertFalse(self.there(RULES))
        self.assertIn("今の wiki", self.b.wiki("guide", "ingest"))

    def test_secrets_and_hidden_letters_are_refused(self) -> None:
        for bad in ("a\u202eb", "x" * (custom.MAX_RULES + 1), "ghp_" + "a1B2" * 9):
            self.assertState(self.a.admin("wiki-rules", "--file", self.file(bad), "--yes"), "errors")

    def test_settings_for_the_wiki_keep_the_rest(self) -> None:
        base = common.load_config()
        got, wrong = custom.overlay(base, '{"valid_days": 30}')
        self.assertEqual((wrong, got["valid_days"], got["types"]), ([], 30, base["types"]))
        again, _ = custom.overlay(got, '{"max_tags": 3}')  # 重ね直しても、前の分は残らない
        self.assertEqual((again["valid_days"], again["max_tags"]), (base["valid_days"], 3))
        self.assertEqual(set(custom.KEYS) - set(base), set())


class DocTest(unittest.TestCase):
    def test_marks(self) -> None:
        doc = Doc.parse("---\ntype: Finding\n---\n")
        self.assertEqual(pages.confirmed(doc, common.load_config()), {})


if __name__ == "__main__":
    unittest.main()
