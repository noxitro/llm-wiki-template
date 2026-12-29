from __future__ import annotations

import time
import unittest
from datetime import timedelta
from unittest import mock

from helpers import NOW, plain
from llm_wiki import pages
from llm_wiki.common import format_time, load_config, parse_time
from llm_wiki.frontmatter import Doc

CONFIG = plain(load_config())
T0 = parse_time(NOW)


def at(days: float) -> str:
    return format_time(T0 + timedelta(days=days))


def doc(verified: list[dict], user: str = "alice", others: list[str] | None = None, written: str = NOW, **fields: object) -> Doc:
    generated = {"by": "a/b", "at": written, "x-llm-wiki-user": user, **({"x-llm-wiki-with": others} if others else {})}
    return Doc({"type": "Finding", "status": "stable", "generated": generated, "verified": verified, "sources": [{"id": "x"}], **fields}, "")


def check(user: str, when: str, read: str | None = NOW) -> dict:
    return {"by": "a/b", "at": when, "x-llm-wiki-user": user, **({"x-llm-wiki-read": read} if read else {})}


class StatusTest(unittest.TestCase):
    def expect(self, page: Doc, status: str, stale_after: str | None = None, **config: int) -> None:
        self.assertEqual(pages.expected_status(page, {**CONFIG, **config}), (status, stale_after))

    def test_another_person_makes_it_stable(self) -> None:
        self.expect(doc([]), "draft")
        self.expect(doc([check("Alice", at(1))]), "draft")
        self.expect(doc([check("bob", at(1))]), "stable", at(181))

    def test_everyone_who_wrote_it_does_not_count(self) -> None:
        self.expect(doc([check("bob", at(1))], others=["bob"]), "draft")
        self.expect(doc([check("bob", at(1)), check("carol", at(2))], others=["bob"]), "stable", at(182))

    def test_a_check_of_an_older_text_does_not_count(self) -> None:
        self.expect(doc([check("bob", at(1), read=at(-1))]), "draft")
        # 別の道具の記録には、読んだ版が無い。日時で決める
        self.expect(doc([check("bob", at(-1), read=None)]), "draft")
        self.expect(doc([check("bob", at(1), read=None)]), "stable", at(181))

    def test_the_limit_counts_from_the_nth_newest(self) -> None:
        both = [check("bob", at(10)), check("carol", at(200))]
        self.expect(doc(both), "stable", at(380))
        self.expect(doc(both), "stable", at(190), min_verifications=2)
        self.expect(doc([check("bob", at(10)), check("bob", at(200))]), "draft", min_verifications=2)

    def test_valid_days_only_shortens(self) -> None:
        self.expect(doc([check("bob", at(0))], **{"x-llm-wiki-valid-days": 30}), "stable", at(30))
        self.expect(doc([check("bob", at(0))], **{"x-llm-wiki-valid-days": 99999999999}), "stable", at(180))

    def test_a_date_that_cannot_be_reached(self) -> None:
        with mock.patch.object(pages, "counted", return_value=[parse_time("9999-12-31T00:00:00Z")]):
            self.assertEqual(pages.expected_status(Doc.parse("---\nstatus: stable\n---\n"), CONFIG), ("draft", None))

    def test_labels(self) -> None:
        self.assertEqual(pages.label("stable", False), "確定")
        self.assertEqual(pages.label("stable", True), "要再確認")
        self.assertTrue(pages.is_stale(at(-1), T0))
        self.assertTrue(pages.is_stale("読めない", T0))
        self.assertFalse(pages.is_stale("", T0))
        bare = Doc({"type": "Finding", "status": "stable"}, "")
        self.assertEqual(pages.state_of(bare, CONFIG), ("unchecked", ""))


class TextTest(unittest.TestCase):
    def test_one_sentence_per_line_is_stable(self) -> None:
        text = "**要点**: A は B。C「あ。い」は D。[^x] 次。\n- 項目 1。続き(中。中)です。`a。b` 終わり。\n> ⚠️ 矛盾: 甲。乙。\n\n```\nx。y。\n```\n| a。b |\n"
        once = pages.one_sentence_per_line(text)
        self.assertEqual(once.split("\n")[:6], ["**要点**: A は B。", "C「あ。い」は D。[^x]", "次。", "- 項目 1。", "  続き(中。中)です。", "  `a。b` 終わり。"])
        self.assertIn("> 乙。", once)
        self.assertIn("x。y。\n```\n| a。b |", once)
        self.assertEqual(pages.one_sentence_per_line(once), once)

    def test_marks_stay_with_their_sentence(self) -> None:
        """「。」のすぐ後に太字などが始まるとき、始まりの印だけを前の行に残すと、公開したページで太字にならない。"""
        for text, expected in (
            ("- 既定は無効。**ただし** CI では有効。", ["- 既定は無効。", "  **ただし** CI では有効。"]),
            ("> A。*強調* B。_強調_ C。[^x]**注意**: D。", ["> A。", "> *強調* B。", "> _強調_ C。[^x]", "> **注意**: D。"]),
            ("**結論。**続き。**A。B。**C", ["**結論。**", "続き。", "**A。", "B。**", "C"]),
            ("**a *b。***続き。~~c。~~d", ["**a *b。***", "続き。", "~~c。~~", "d"]),
            ("**前の行から\n続く。**次。", ["**前の行から", "続く。**", "次。"]),
            ("値は \"a\"。\"b\" も可。'c'。'd'。it's e。'f'。", ["値は \"a\"。", "\"b\" も可。", "'c'。", "'d'。", "it's e。", "'f'。"]),
            ("foo_bar。_強調_ は 2 * 3。*x* \\*。*y* は。", ["foo_bar。", "_強調_ は 2 * 3。", "*x* \\*。", "*y* は。"]),
            ("すごい！！次。本当？！「はい。」", ["すごい！！", "次。", "本当？！", "「はい。」"]),
            ("__太字__ は a。__init__ は b。snake__case と x_y。___c___ は。", ["__太字__ は a。", "__init__ は b。", "snake__case と x_y。", "___c___ は。"]),
            ("__init__は a。__main__は b。_WIN32 を c。[^x]_DEBUG も d。__e。__ f。", ["__init__は a。", "__main__は b。", "_WIN32 を c。[^x]", "_DEBUG も d。", "__e。__", "f。"]),
            ("~/a が先。~/b は後。5~10 分。[^x]~20 分も。~~古い。~~新。", ["~/a が先。", "~/b は後。", "5~10 分。[^x]", "~20 分も。", "~~古い。~~", "新。"]),
            ("- **開いたまま。\n- 別の項目。**太字** は。", ["- **開いたまま。", "- 別の項目。", "  **太字** は。"]),
        ):
            with self.subTest(text=text):
                once = pages.one_sentence_per_line(text)
                self.assertEqual(once.split("\n"), expected)
                self.assertEqual(pages.one_sentence_per_line(once), once)

    def test_a_note_after_a_space_stays_with_its_sentence(self) -> None:
        """脚注が次の行の頭に移り、後ろに `:` が続くと、脚注の定義とみなされて、文ごと消える。"""
        once = pages.one_sentence_per_line("原因は 2 つある。 [^log]: 設定の順番と、版の違い。[^log] **次。** [^b] 別。")
        self.assertEqual(once.split("\n"), ["原因は 2 つある。 [^log]", ": 設定の順番と、版の違い。[^log]", "**次。** [^b]", "別。"])
        self.assertIn("版の違い", pages.clean_text(once, "題"))

    def test_a_line_that_would_turn_into_something_else_is_not_divided(self) -> None:
        for text in ("> | Windows | 止まる。毎回。 |", "a。 | b。c。", "--- | ---", "- x。| y。z。", "要る。# は要らない。", "直った。- ただし遅い。", "a。1. b", "a。2) b", "a。> b", "a。---", "a。===",
                     "a。* * *", "a。<details>", "a。```b", "> # 見出し。次。", "    コード。次。", "```a。b` c"):
            with self.subTest(text=text):
                self.assertEqual(pages.one_sentence_per_line(text), text)
        self.assertEqual(pages.one_sentence_per_line("`a|b` は。- 5 は。-5 も。`c`。"), "`a|b` は。- 5 は。\n-5 も。\n`c`。")

    def test_heading_and_notes_come_and_go(self) -> None:
        body = pages.build_body("題", "**要点**: a[^x-1]", [{"id": "x-1", "title": "[t] *x*"}, {"id": "y", "title": "使わない"}])
        self.assertEqual(body, "# 題\n\n**要点**: a[^x-1]\n\n[^x-1]: \\[t\\] \\*x\\*")
        self.assertEqual(pages.clean_text(body, "題"), "**要点**: a[^x-1]")
        kept = "```\n# 題\n[^x]: コードの中\n\n\n```"
        self.assertEqual(pages.clean_text(kept, "題"), kept)

    def test_code_is_not_prose(self) -> None:
        self.assertEqual(pages.cited_ids("a[^x] `[^y]`\n```\n[^z]\n```\n[^x]"), ["x"])
        self.assertTrue(pages.fence_open("```\nx"))
        self.assertFalse(pages.fence_open("````\n```\n````"))
        # 箇条書きの印と同じ行で始まる囲み
        self.assertTrue(pages.fence_open("- ```text\n  [^a]"))
        self.assertEqual(pages.cited_ids("1. ```\n   [^a]\n   ```\n[^b]"), ["b"])

    def test_a_citation_before_a_colon(self) -> None:
        self.assertEqual(pages.cited_ids("原因[^a]: 設定。\n[^b]: 定義の行"), ["a"])


class PatternTest(unittest.TestCase):
    def test_long_pages_do_not_slow_down(self) -> None:
        """空行ばかりの長いページ 1 件で、全員の検索と点検を待たせない。"""
        for body in ("\n" * 200000, " \n" * 100000, "[" * 200000, "[x\n" * 60000, ("a" + "`" * 1990 + "b" * 1990 + "\n") * 50):
            started = time.perf_counter()
            text = pages.prose(body)
            for pattern in (pages.CONTRADICTION_RE, pages.WIKILINK_RE, pages.REFERENCE_LINK_RE):
                self.assertIsNone(pattern.search(text))
            self.assertLess(time.perf_counter() - started, 5, ascii(body[:6]))
        for body in ("\\[" * 30000, "[\\]" * 20000):
            started = time.perf_counter()
            self.assertEqual(pages.links_in(body), [])
            self.assertLess(time.perf_counter() - started, 5, body[:6])

    def test_marks_are_found_within_a_line(self) -> None:
        for line in ("> ⚠️ 矛盾: a と b", ">⚠矛盾", "  >\u3000⚠️ \t矛盾"):
            self.assertEqual(len(pages.CONTRADICTION_RE.findall(f"a\n\n{line}\n{line}\nb")), 2, line)
        self.assertEqual(pages.CONTRADICTION_RE.findall("> a\n>\n\n⚠️ 矛盾"), [])
        self.assertTrue(pages.WIKILINK_RE.search("a [[b]] c"))
        for line in ("[a][b]", "[a][]", "  [a]: https://example.com"):
            self.assertTrue(pages.REFERENCE_LINK_RE.search(f"x\n{line}"), line)

    def test_code_starts_at_a_whole_run_of_backticks(self) -> None:
        self.assertEqual([pages.prose(t) for t in ("a `b` c", "a ``b`c`` d", "a ```b` c", "`a` `b`")], ["a  c", "a  d", "a ```b` c", " "])


class LinkTest(unittest.TestCase):
    def test_links_become_relative(self) -> None:
        exists = {"wiki/common/b/c.md", "wiki/render/x.md"}.__contains__
        text = "[a](/common/b/c) `[x](/common/b/c)` [z](https://a.b) [q](../x.md#h) [r](/render/x.md)"
        self.assertEqual(pages.rewrite_links(text, "wiki/render/z/p.md", exists), "[a](../../common/b/c.md) `[x](/common/b/c)` [z](https://a.b) [q](../x.md#h) [r](../x.md)")

    def test_code_in_the_words_of_a_link(self) -> None:
        exists = {"wiki/common/a.md", "wiki/common/x/b.md"}.__contains__
        for text, expected in (("[`foo.h` の使い方](/common/a.md)", "[`foo.h` の使い方](../a.md)"), ("[`a[`](/common/a.md) と [普通](/common/a.md)", "[`a[`](../a.md) と [普通](../a.md)"),
                               ("`[x](/common/a.md)`", None), ("[ `a](/common/a.md)`", None), ("```\n[x](/common/a.md)\n```", None)):
            with self.subTest(text=text):
                self.assertEqual(pages.rewrite_links(text, "wiki/common/x/b.md", exists), expected or text)
        self.assertEqual(pages.rewrite_links("[`foo.h`](../a.md)", "wiki/common/x/y/b.md", exists, old_source="wiki/common/x/b.md"), "[`foo.h`](../../a.md)")

    def test_moving_keeps_the_target(self) -> None:
        self.assertEqual(pages.rewrite_links("[a](b.md)", "wiki/common/new/p.md", lambda p: True, old_source="wiki/render/old/p.md"), "[a](../../render/old/b.md)")

    def test_links_out_of_the_wiki(self) -> None:
        self.assertEqual(pages.resolve("wiki/common/a.md", "../../README.md"), "")
        self.assertIsNone(pages.resolve("wiki/common/a.md", "https://x.y/z"))
        self.assertIsNone(pages.resolve("wiki/common/a.md", "#h"))

    def test_successor_stops_at_a_loop(self) -> None:
        made = {n: Doc({"status": "deprecated", "superseded_by": f"/common/{t}.md"}) for n, t in (("a", "b"), ("b", "a"), ("c", "d"))}
        made["d"] = Doc({"status": "draft"})
        self.assertEqual(pages.successor("wiki/common/a.md", lambda p: made.get(p[12:-3])), "wiki/common/a.md")
        self.assertEqual(pages.successor("wiki/common/c.md", lambda p: made.get(p[12:-3])), "wiki/common/d.md")


if __name__ == "__main__":
    unittest.main()
