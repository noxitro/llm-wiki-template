"""OKF の読む側: ほかの道具や人が書いた、この wiki の書き方ではないページを、読めて、取り違えないか。"""
from __future__ import annotations

import unittest

from helpers import NOW, WikiTest, page, section
from llm_wiki import pages
from llm_wiki.browse import query, views
from llm_wiki.check import broad_tags
from llm_wiki.common import parse_time
from llm_wiki.frontmatter import Doc, YamlError
from test_browse_wiki import _Seen
from test_pages import CONFIG, T0, at, check, doc

PROOF = '---\ntype: "Evidence"\ntitle: "出力"\nx-llm-wiki-kind: "command"\n---\nok\n'
RAW = "wiki/raw/2026/12/01/log-11111111.md"


def theirs(title: str, body: str = "話。", **more: str) -> str:
    """ほかの道具が書いたページ。"""
    head = {"type": "Finding", "title": title, "description": f"{title}のこと", "status": "stable", "generated": f'{{ by: "claude-code/x", at: "{NOW}", x-llm-wiki-user: "mio" }}',
            "verified": f'[{{ by: "claude-code/x", at: "{NOW}", x-llm-wiki-user: "ren" }}]', "sources": f'[{{ id: "log-11111111", resource: "/{RAW.removeprefix("wiki/")}", title: "出力" }}]', **more}
    return "---\n" + "".join(f"{k}: {v}\n" for k, v in head.items() if v) + f"---\n# {title}\n\n{body}\n"


class KeyTest(unittest.TestCase):
    def test_any_plain_key(self) -> None:
        got = Doc.parse('---\n担当 チーム: build\n"a: b": 1\nurl:x: 2\nlist:\n  - 名 前: x\n    値: y\n  - http://a/b\n---\n')
        self.assertEqual((got.get("担当 チーム"), got.get("a: b"), got.get("url:x"), got.get("list")), ("build", 1, 2, [{"名 前": "x", "値": "y"}, "http://a/b"]))

    def test_what_is_not_a_key(self) -> None:
        for head in ("? a: 1", "*a: 1", "&a b: 1", "# a", "just words", "a #b: 1", ": 1", "- a: 1"):
            with self.subTest(head=head):
                if head == "# a":
                    self.assertEqual(Doc.parse(f"---\n{head}\n---\n").fields, {})
                else:
                    self.assertRaises(YamlError, Doc.parse, f"---\n{head}\n---\n")

    def test_an_untouched_key_keeps_its_text(self) -> None:
        got = Doc.parse("---\ntype: Finding\n担当 チーム:   build # x\n---\nb\n")
        got.set("title", "題")
        self.assertIn("\n担当 チーム:   build # x\n", got.render())


class LimitTest(unittest.TestCase):
    """期限(stale_after)と、知らない status。"""

    def expect(self, page: Doc, status: str, limit: object, **config: int) -> None:
        self.assertEqual(pages.expected_status(page, {**CONFIG, **config}), (status, limit))

    def test_a_day_is_midnight(self) -> None:
        self.assertEqual(parse_time("2026-12-22"), parse_time("2026-12-22T00:00:00Z"))
        self.assertIsNone(parse_time("2026-12-22", date_ok=False))

    def test_an_earlier_limit_is_kept(self) -> None:
        early = "2027-01-01T00:00:00Z"
        self.expect(doc([check("bob", at(1))], stale_after=early), "stable", early)
        self.expect(doc([check("bob", at(1))], stale_after="2027-01-01"), "stable", "2027-01-01")
        self.assertEqual(pages.state_of(doc([check("bob", at(1))], stale_after="2027-01-01"), CONFIG), ("stable", early))

    def test_a_later_limit_is_not_used(self) -> None:
        self.expect(doc([check("bob", at(1))], stale_after="2099-01-01T00:00:00Z"), "stable", at(181))

    def test_what_we_wrote_follows_the_settings(self) -> None:
        """日数の設定を延ばしたら、前の日数で書いた期限は使わない。"""
        self.expect(doc([check("bob", at(1))], stale_after=at(31)), "stable", at(181))

    def test_what_cannot_be_read_is_over(self) -> None:
        state, limit = pages.state_of(doc([check("bob", at(1))], stale_after="来年"), CONFIG)
        self.assertEqual((state, limit, pages.is_stale(limit, T0)), ("stable", "来年", True))

    def test_an_unknown_status_is_never_settled(self) -> None:
        for value in ("experimental", "Stable", 3, ["stable"]):
            with self.subTest(value=value):
                got = doc([check("bob", at(1))], status=value)
                self.assertEqual(pages.state_of(got, CONFIG)[0], "unchecked")
                pages.settle(got, CONFIG)
                self.assertEqual(str(got.get("status")), str(value) if not isinstance(value, list) else "['stable']")


class PathTest(unittest.TestCase):
    def test_both_forms(self) -> None:
        here = "wiki/common/build/a.md"
        for value, target in (("/common/B_c.md", "wiki/common/B_c.md"), ("../x.md", "wiki/common/x.md"), ("b.md", "wiki/common/build/b.md"), ("/top.md", "wiki/top.md"),
                              ("/raw/2026/12/01/a-1.md", ""), ("index.md", ""), ("https://a/b.md", ""), ("", ""), ("../../../x.md", "")):
            with self.subTest(value=value):
                self.assertEqual(pages.page_at(here, value), target)

    def test_a_source_that_is_not_a_file(self) -> None:
        here = "wiki/common/build/a.md"
        for value, target in (("../../raw/2026/12/01/a-1.md", "/raw/2026/12/01/a-1.md"), ("https://a/b.md", "https://a/b.md"), ("all queries in project X", "all queries in project X"), ("", "")):
            with self.subTest(value=value):
                self.assertEqual(pages.source_at(here, value), target)


class ReferenceTest(unittest.TestCase):
    def test_written_in_place(self) -> None:
        got = pages.inline_references("[表示][n] と [N][] と [n]、[無い][x]、[^n]、`[n]`\n\n```\n[n]: in code\n[n]\n```\n\n[n]: ../b.md \"題\"\n[p]: <c d.md>\n[^n]: 注")
        self.assertEqual(got, "[表示](../b.md) と [N](../b.md) と [n](../b.md)、[無い][x]、[^n]、`[n]`\n\n```\n[n]: in code\n[n]\n```\n\n\n\n[^n]: 注")

    def test_nothing_to_do(self) -> None:
        for text in ("[a](b.md) [x] [ ]", "- [x] 済\n\n[^a]: 注", "[a](b.md)\n\n[a]: c.md"):
            with self.subTest(text=text):
                self.assertIn("[a](b.md)" if "[a]" in text else text, pages.inline_references(text))

    def test_long_lines_do_not_slow_down(self) -> None:
        for unit in ("[", "[a]", "[a][", "\\[", "[[a]", "]["):
            pages.inline_references(unit * 5000 + "\n\n[a]: b.md")


class PageTextTest(unittest.TestCase):
    def test_which_is_a_page(self) -> None:
        for text, expected in (("# README\n", False), ("---\ntitle: a\n---\nx", False), ("---\ntype: Finding\n---\nx", True), ("---\na: [\n---\n", True)):
            with self.subTest(text=text):
                self.assertEqual(pages.is_page_text(text), expected)


class BroadFolderTest(unittest.TestCase):
    def test_the_name_of_a_folder_is_not_too_broad(self) -> None:
        paths = [f"wiki/common/builds/p{i}.md" for i in range(100)]
        self.assertEqual(broad_tags({"build": 40, "wide": 40}, paths), ["wide"])


class ScreenTest(_Seen):
    """画面。"""

    files = {
        RAW: PROOF,
        "wiki/common/README.md": "# 置き場の説明\n\n読み物。\n",
        "wiki/common/notes.md": "---\ntitle: 控え\n---\n控え。\n",
        "wiki/common/build/new_one.md": theirs("新しい方", "[説明][r] と [前の方](old.md)。\n\n[r]: ../README.md", tags="[msvc]"),
        "wiki/common/build/old.md": theirs("前の方", status="deprecated", superseded_by="new_one.md"),
        "wiki/common/shader/far.md": theirs("離れた所", "[参照][b]。\n\n[b]: ../build/new_one.md", tags="[build]", sources=f'[{{ resource: "../../{RAW.removeprefix("wiki/")}", title: "出力" }}, {{ id: u, resource: "https://example.com/a.md" }}, {{ id: p, resource: "../build/new_one.md" }}, {{ id: s, resource: "all queries" }}]'),
        "wiki/common/shader/odd.md": theirs("知らない状態", status="experimental"),
        "wiki/common/shader/early.md": theirs("早い期限", stale_after="2026-12-01"),
    }

    def found(self, text: str) -> list[str]:
        return sorted(self.library.rows[i]["path"] for i in query.select(query.read(text), self.library.facts, self.library.now))

    def test_only_pages_are_listed(self) -> None:
        self.assertEqual(sorted(r["path"] for r in self.library.rows), ["common/build/new_one", "common/build/old", "common/shader/early", "common/shader/far", "common/shader/odd"])
        self.assertEqual(views.page(self.library, "common/build/new_one")["broken"], [], "ページではないファイルへのリンクは、リンク切れではない")
        self.assertEqual(views.linker(self.library, "wiki/common/build/new_one.md")("../README.md")["t"], "file")

    def test_the_states(self) -> None:
        self.assertEqual([self.row(f"common/shader/{n}")["state"] for n in ("odd", "early", "far")], ["unchecked", "stale", "stable"])
        self.assertEqual(views.page(self.library, "common/shader/odd")["odd"], "experimental")
        self.assertEqual([views.page(self.library, f"common/shader/{n}")["trust"]["given"] for n in ("early", "far")], [True, False])

    def test_the_links(self) -> None:
        self.assertEqual(self.row("common/build/old")["next"], "common/build/new_one")
        self.assertEqual(views.page(self.library, "common/build/new_one")["moved"], ["common/build/old"])
        self.assertIn("common/shader/far", [b["path"] for b in views.page(self.library, "common/build/new_one")["back"]])

    def test_the_sources(self) -> None:
        got = {s["id"]: s for s in views.page(self.library, "common/shader/far")["sources"]}
        self.assertEqual((got["(1)"]["path"], got["(1)"]["missing"]), (RAW[5:-3], False))
        self.assertEqual((got["u"]["outside"], got["s"]["outside"], got["p"]["page"]), ("https://example.com/a.md", "all queries", True))

    def test_a_folder_is_one_of_the_tags(self) -> None:
        self.assertEqual(self.found("tag:build"), ["common/build/new_one", "common/build/old", "common/shader/far"])
        self.assertEqual(self.found("tag:common"), [], "scope は、scope: で探す")
        self.assertEqual(self.row("common/build/old")["tag"], [], "ページの札は、付いているタグのまま")


class CommandTest(WikiTest):
    """探す・読む・書く。"""

    def setUp(self) -> None:
        super().setUp()
        self.a = self.world.pc("ren")

    def seed(self, **files: str) -> None:
        self.world.seed({RAW: PROOF, **{f"wiki/{name.replace('__', '/')}.md": text for name, text in files.items()}})

    def test_the_successor_is_followed(self) -> None:
        self.seed(common__build__New_one=theirs("静的リンクの新しい話"), common__build__old=theirs("静的リンクの前の話", status="deprecated", superseded_by="New_one.md"))
        got = self.a.wiki("search", "静的リンク")
        self.assertIn("common/build/New_one", got)
        self.assertNotRegex(got, r"(?m)^\d+\. .*common/build/old\(")

    def test_files_that_are_not_pages(self) -> None:
        self.seed(common__README="# 読み物\n", common__a=theirs("甲", "[説明](README.md)"), common__bad="---\na: [\n---\n")
        for args in (("search", "読み物"), ("list",)):
            self.assertNotIn("README", self.a.wiki(*args))
        lint = self.a.wiki("lint")
        self.assertRegex(lint, r"WARN +common/README +frontmatter が無いので、ページとして扱わない")
        self.assertNotRegex(lint, r"ERROR +common/README")

    def test_an_early_limit_ends_when_it_is_checked(self) -> None:
        self.seed(common__a=theirs("甲", "**要点**: 話。[^log-11111111]", tags="[msvc]", stale_after="2026-12-23", **{"x-llm-wiki-created": '"2026-12-01"', "x-llm-wiki-confidence": '"◎"'}))
        self.a.now = "2026-12-25T10:00:00Z"
        self.assertIn("要再確認", self.a.wiki("search", "甲"))
        self.assertState(self.a.verify("common/a"), "published")
        self.assertEqual(self.world.doc("common/a").get("stale_after"), "2027-06-23T10:00:00Z")

    def test_an_unknown_status_is_shown_and_fixed_by_writing(self) -> None:
        self.seed(common__a=theirs("甲", "**要点**: 話。[^log-11111111]", tags="[msvc]", status="experimental", **{"x-llm-wiki-created": '"2026-12-01"', "x-llm-wiki-confidence": '"◎"'}))
        self.assertIn("status: experimental", self.a.wiki("search", "甲"))
        self.assertIn("知らない値「experimental」", self.a.wiki("show", "common/a"))
        self.assertIn("確定にはならない", self.a.verify("common/a"))
        self.assertEqual(self.world.doc("common/a").get("status"), "experimental")
        self.a.write(page("common/a", base=self.a.base("common/a"), title="甲", body="**要点**: 直した話。[^log-11111111]", keywords="x"))
        self.assertEqual(self.world.doc("common/a").get("status"), "draft")

    def test_moving_a_page_with_references(self) -> None:
        self.seed(common__build__a=theirs("甲", "**要点**: [乙][b]。[^log-11111111]\n\n[b]: b.md", tags="[msvc]", **{"x-llm-wiki-created": '"2026-12-01"', "x-llm-wiki-confidence": '"◎"'}),
                  common__build__b=theirs("乙", "**要点**: 話。[^log-11111111]", tags="[msvc]", **{"x-llm-wiki-created": '"2026-12-01"', "x-llm-wiki-confidence": '"◎"'}))
        self.assertState(self.a.save(section("move", "common/build/a", to="common/link/a", base=self.a.base("common/build/a")), maintain=True), "published")
        self.assertIn("[乙](../build/b.md)", self.world.read("common/link/a"))


if __name__ == "__main__":
    unittest.main()
