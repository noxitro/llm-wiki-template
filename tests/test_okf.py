"""OKF の読む側: ほかの道具や人が書いた、この wiki の書き方ではないページを、読めて、取り違えないか。"""
from __future__ import annotations

import json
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
        """この道具が書いた期限(どれかの記録 + 今の日数)なら、記録から決め直す。そうでない早い期限は、丸 N 日でも、ほかの人が決めたもの。"""
        both = [check("bob", at(1)), check("carol", at(20))]
        self.expect(doc(both, stale_after=at(181)), "stable", at(200))
        self.expect(doc(both, stale_after=at(181), **{"x-llm-wiki-valid-days": 30}), "stable", at(50))
        self.expect(doc(both, stale_after=at(31)), "stable", at(31))
        midnight = "2026-12-01T00:00:00Z"
        self.expect(doc([check("bob", midnight, read=None)], written=midnight, stale_after="2027-05-30"), "stable", "2027-05-30T00:00:00Z")

    def test_what_cannot_be_read_is_over(self) -> None:
        state, limit = pages.state_of(doc([check("bob", at(1))], stale_after="来年"), CONFIG)
        self.assertEqual((state, limit, pages.is_stale(limit, T0)), ("stable", "来年", True))
        for value in (False, 0, "  "):
            with self.subTest(value=value):
                limit = pages.state_of(doc([check("bob", at(1))], stale_after=value), CONFIG)[1]
                self.assertTrue(limit and pages.is_stale(limit, T0))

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
        for value, target in (("../../raw/2026/12/01/a-1.md", "/raw/2026/12/01/a-1.md"), ("https://a/b.md", "https://a/b.md"), ("all queries in project X", "all queries in project X"), ("", ""),
                              ("acme.sales.orders", "acme.sales.orders"), ("v1.2", "v1.2"), ("see notes.md", "see notes.md"), ("./data.csv", "/common/build/data.csv"), ("b.md", "/common/build/b.md"), ("/x.csv", "/x.csv")):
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

    def test_only_at_the_start_of_a_paragraph(self) -> None:
        """段落の途中の行は、定義ではない。"""
        for text in ("ログ:\n[warn]: disk/full\n\n[warn] が出る", "- 甲\n[a]: b.md\n\n[a]"):
            with self.subTest(text=text):
                self.assertEqual(pages.inline_references(text), text)
        for before in ("# 題\n", "---\n", "```\nx\n```\n", "<!-- links -->\n", "<!--\nlinks\n-->\n", "題\n===\n", "[z]: z.md\n", "[^n]: 注\n"):
            with self.subTest(before=before):
                self.assertTrue(pages.inline_references(f"{before}[a]: b.md\n\n[a]").endswith("[a](b.md)"))

    def test_what_follows(self) -> None:
        for text, expected in (("[甲][a][^n]", "[甲](b.md)[^n]"), ("[a][^n]", "[a](b.md)[^n]"), ("[a]: と", "[a](b.md): と"), ("[a](c.md)", "[a](c.md)"), ("[a][無い]", "[a][無い]")):
            with self.subTest(text=text):
                self.assertEqual(pages.inline_references(f"話 {text}\n\n[a]: b.md").split("\n")[0], f"話 {expected}")

    def test_a_checkbox_is_not_a_link(self) -> None:
        for mark in ("- [x] ", "> 1. [X] "):
            with self.subTest(mark=mark):
                self.assertEqual(pages.inline_references(f"{mark}済 [x]\n\n[x]: b.md").split("\n")[0], f"{mark}済 [x](b.md)")

    def test_a_comment_is_not_read(self) -> None:
        self.assertTrue(pages.inline_references("<!-- 前:\n\n[b]: old.md\n[b]\n-->\n[乙][b]\n\n[b]: b.md").startswith("<!-- 前:\n\n[b]: old.md\n[b]\n-->\n[乙](b.md)"))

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
        self.assertEqual(broad_tags({"common": 40}, paths), ["common"], "scope の名前は、話題ではない")


class ScreenTest(_Seen):
    """画面。"""

    files = {
        RAW: PROOF,
        "wiki/common/README.md": "# 置き場の説明\n\n読み物。\n",
        "wiki/common/notes.md": "---\ntitle: 控え\n---\n控え。\n",
        "wiki/common/build/new_one.md": theirs("新しい方", "[説明][r] と [前の方](old.md)。\n\n[r]: ../README.md", tags="[msvc]"),
        "wiki/common/build/old.md": theirs("前の方", status="deprecated", superseded_by="new_one.md"),
        "wiki/common/shader/far.md": theirs("離れた所", "[参照][b]。\n\n[b]: ../build/new_one.md", tags="[build]", sources=f'[{{ resource: "../../{RAW.removeprefix("wiki/")}", title: "出力" }}, {{ id: u, resource: "https://example.com/a.md" }}, {{ id: p, resource: "../build/new_one.md" }}, {{ id: s, resource: "all queries" }}, {{ id: f, resource: "../README.md" }}, {{ id: c, resource: "./data.csv" }}, {{ id: g, resource: "./gone.csv" }}, {{ id: t, resource: "/raw/2026/12/01/out.txt" }}]'),
        "wiki/raw/2026/12/01/out.txt": "x\n",
        "wiki/common/shader/data.csv": "a,b\n",
        "wiki/top.md": theirs("ルートのページ", tags="[Build]"),
        "wiki/common/shader/unread.md": theirs("読めない期限", stale_after="next year"),
        "wiki/common/shader/odd.md": theirs("知らない状態", status="experimental"),
        "wiki/common/shader/early.md": theirs("早い期限", stale_after="2026-12-01"),
    }

    def found(self, text: str) -> list[str]:
        return sorted(self.library.rows[i]["path"] for i in query.select(query.read(text), self.library.facts, self.library.now))

    def test_only_pages_are_listed(self) -> None:
        self.assertEqual(sorted(r["path"] for r in self.library.rows), ["common/build/new_one", "common/build/old", "common/shader/early", "common/shader/far", "common/shader/odd", "common/shader/unread", "top"])
        self.assertEqual(views.page(self.library, "common/build/new_one")["broken"], [], "ページではないファイルへのリンクは、リンク切れではない")
        self.assertEqual(views.linker(self.library, "wiki/common/build/new_one.md")("../README.md")["t"], "file")

    def test_the_states(self) -> None:
        self.assertEqual([self.row(f"common/shader/{n}")["state"] for n in ("odd", "early", "far")], ["unchecked", "stale", "stable"])
        self.assertEqual(views.page(self.library, "common/shader/odd")["odd"], "experimental")
        self.assertEqual([[views.page(self.library, f"common/shader/{n}")["trust"][k] for k in ("given", "malformed")] for n in ("early", "far", "unread")], [[True, False], [False, False], [True, True]])

    def test_the_links(self) -> None:
        self.assertEqual(self.row("common/build/old")["next"], "common/build/new_one")
        self.assertEqual(views.page(self.library, "common/build/new_one")["moved"], ["common/build/old"])
        self.assertIn("common/shader/far", [b["path"] for b in views.page(self.library, "common/build/new_one")["back"]])

    def test_the_sources(self) -> None:
        got = {s["id"]: s for s in views.page(self.library, "common/shader/far")["sources"]}
        self.assertEqual((got["(1)"]["path"], got["(1)"]["missing"]), (RAW[5:-3], False))
        self.assertEqual((got["f"]["file"], got["c"]["file"], got["g"]["missing"]), ("common/README.md", "common/shader/data.csv", True))
        self.assertEqual(got["t"]["file"], "raw/2026/12/01/out.txt")
        self.assertEqual((got["u"]["outside"], got["s"]["outside"], got["p"]["page"]), ("https://example.com/a.md", "all queries", True))

    def test_a_folder_is_one_of_the_tags(self) -> None:
        self.assertEqual(self.found("tag:build"), ["common/build/new_one", "common/build/old", "common/shader/far", "top"])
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

    def ours(self, title: str, body: str = "**要点**: 話。[^log-11111111]", **more: str) -> str:
        """項目のそろったページ。"""
        return theirs(title, body, **{"tags": "[msvc]", "x-llm-wiki-created": '"2026-12-01"', "x-llm-wiki-confidence": '"◎"', **more})

    def test_an_early_limit_needs_everyone(self) -> None:
        """2 人が要る wiki では、1 人が確かめ直しただけでは、早められた期限は終わらない。"""
        self.world.rules({"wiki.config.json": json.dumps({"min_verifications": 2})})
        twice = f'[{{ by: "a/b", at: "{NOW}", x-llm-wiki-user: "ren" }}, {{ by: "a/b", at: "{NOW}", x-llm-wiki-user: "kai" }}]'
        self.seed(common__a=self.ours("甲", stale_after="2026-12-23", verified=twice), common__b=self.ours("乙", stale_after="来年", verified=twice))
        self.a.now = "2026-12-25T10:00:00Z"
        for name, kept in (("common/a", "2026-12-23"), ("common/b", self.a.now)):
            with self.subTest(name=name):
                self.assertState(self.a.verify(name), "published")
                self.assertEqual(self.world.doc(name).get("stale_after"), kept)
        other = self.world.pc("kai")
        other.now = "2026-12-26T10:00:00Z"
        for name in ("common/a", "common/b"):
            with self.subTest(name=name):
                self.assertState(other.verify(name, "more"), "published")
                self.assertEqual(self.world.doc(name).get("stale_after"), "2027-06-23T10:00:00Z")

    def test_closing_keeps_what_the_records_do_not_say(self) -> None:
        self.seed(common__a=self.ours("甲", stale_after="2026-12-23"), common__b=self.ours("乙", status="experimental"), common__c=self.ours("丙"))
        for name, key, value in (("common/a", "stale_after", "2026-12-23"), ("common/b", "status", "experimental"), ("common/c", "status", "stable")):
            with self.subTest(name=name):
                asked = self.assertState(self.a.save(section("close", name, base=self.a.base(name), why="もう使わない")), "ask")
                self.assertState(self.a.wiki("save", "--id", asked.id, "--answered", stdin=""), "published")
                self.assertEqual("was" in self.world.doc(name).get("x-llm-wiki-closed"), name != "common/c")
                self.assertState(self.a.save(section("reopen", name, base=self.a.base(name))), "published")
                self.assertEqual(self.world.doc(name).get(key), value)

    def test_the_days_of_a_page_do_not_leave_the_old_limit(self) -> None:
        self.seed(common__a=self.ours("甲"), common__b=self.ours("乙", stale_after='"2027-01-05"'))
        for days, limit in (("30", "2027-01-21T10:00:00Z"), ("60", "2027-02-20T10:00:00Z")):
            self.assertState(self.a.save(page("common/a", base=self.a.base("common/a"), body=None, valid_days=days)), "published")
            self.assertEqual(self.world.doc("common/a").get("stale_after"), limit)

    def test_a_robot_does_not_undo_a_status(self) -> None:
        self.seed(common__a=self.ours("甲", status="experimental"))
        self.a.env = {"CLAUDE_CODE_SESSION_ATTENDED": "0"}
        self.assertNotIn("status は", self.a.wiki("maintain"))
        fix = page("common/a", base=self.a.base("common/a"), body=None, tags="linker")
        self.assertIn("人が見ていない実行なので、残した", self.assertState(self.a.save(fix, maintain=True), "published"))
        self.assertEqual((self.world.doc("common/a").get("status"), self.world.doc("common/a").get("tags")), ("experimental", ["linker"]))

    def test_a_page_with_a_bad_status_or_limit_can_be_moved(self) -> None:
        self.seed(common__build__a=self.ours("甲", status="experimental"), common__build__b=self.ours("乙", stale_after="来年"))
        self.assertRegex(self.a.wiki("maintain"), r"common/build/b\n   理由: 点検のエラー: stale_after を日時として読めない\n   すること: 確かめ直して verify")
        for name, key, value in (("a", "status", "experimental"), ("b", "stale_after", "来年")):
            with self.subTest(name=name):
                self.assertState(self.a.save(section("move", f"common/build/{name}", to=f"common/link/{name}", base=self.a.base(f"common/build/{name}")), maintain=True), "published")
                self.assertEqual(self.world.doc(f"common/link/{name}").get(key), value)

    def test_a_limit_beside_an_unknown_status_is_kept(self) -> None:
        """知らない status のページでは、早められた期限も残し、status を直したときに使う。"""
        self.seed(**{f"common__build__{n}": self.ours(t, status="experimental", stale_after="2026-12-23") for n, t in (("a", "甲"), ("b", "乙"), ("c", "丙"))})
        asked = self.assertState(self.a.save(section("close", "common/build/a", base=self.a.base("common/build/a"), why="もう使わない")), "ask")
        self.assertState(self.a.wiki("save", "--id", asked.id, "--answered", stdin=""), "published")
        self.assertState(self.a.save(section("reopen", "common/build/a", base=self.a.base("common/build/a"))), "published")
        self.assertState(self.a.save(section("move", "common/build/b", to="common/link/b", base=self.a.base("common/build/b")), maintain=True), "published")
        self.a.env = {"CLAUDE_CODE_SESSION_ATTENDED": "0"}
        self.assertState(self.a.save(page("common/build/c", base=self.a.base("common/build/c"), body=None, tags="linker"), maintain=True), "published")
        self.a.env, self.a.now = {}, "2026-12-25T10:00:00Z"
        for name in ("common/build/a", "common/link/b", "common/build/c"):
            with self.subTest(name=name):
                self.assertEqual([self.world.doc(name).get(k) for k in ("status", "stale_after")], ["experimental", "2026-12-23"])
                self.assertState(self.a.save(page(name, base=self.a.base(name), body=None, tags="cmake")), "published")
                self.assertEqual([self.world.doc(name).get(k) for k in ("status", "stale_after")], ["stable", "2026-12-23"])

    def test_a_draft_with_a_bad_limit_is_fixed_by_page(self) -> None:
        self.seed(common__a=self.ours("甲", status="draft", verified="", stale_after="来年"))
        self.assertRegex(self.a.wiki("maintain"), r"stale_after を日時として読めない\n   すること: page で直す")
        self.assertState(self.a.save(page("common/a", base=self.a.base("common/a"), body=None, tags="linker")), "published")
        self.assertIsNone(self.world.doc("common/a").get("stale_after"))

    def test_relative_sources_that_are_not_evidence(self) -> None:
        """前からあった、直せない根拠では、文章を変えない操作を止めない。"""
        for n, (at, t) in enumerate((("../link/b.md", "甲"), ("./data.csv", "乙"), ("../../raw/2026/12/01/gone-1.md", "丙"))):
            name = f"common/build/p{n}"
            self.seed(**{f"common__build__p{n}": self.ours(t, "**要点**: 話。[^log-11111111] 続き。[^more]", sources=f'[{{ id: "log-11111111", resource: "/{RAW.removeprefix("wiki/")}", title: "出力" }}, {{ id: "more", resource: "{at}", title: "ほか" }}]')})
            with self.subTest(at=at):
                self.a.now = "2027-07-25T10:00:00Z"
                self.assertState(self.a.save(page(name, base=self.a.base(name), body=None, tags="linker")), "published")
                self.assertState(self.a.save(section("question", name, base=self.a.base(name), text="残す?")), "published")
                self.assertState(self.a.verify(name, f"again{n}"), "published")
                self.assertEqual(len(self.world.doc(name).get("verified")), 2)
        self.assertState(self.a.save(section("move", "common/build/p1", to="common/link/p1", base=self.a.base("common/build/p1")), maintain=True), "published")
        self.assertIn("/common/build/data.csv", [s["resource"] for s in self.world.doc("common/link/p1").get("sources")])

    def test_moving_only_changes_where_links_go(self) -> None:
        """参照形のリンクは、書き方を変えず、行き先だけを直す。"""
        for n, (body, expected) in enumerate((
                ("See the [build\nguide][b] first.\n\n[b]: b.md", "See the [build\nguide][b] first.\n\n[b]: ../build/b.md"),
                ("[詳しくは][`Foo`] と [`Foo`]。\n\n[`Foo`]: b.md", "[詳しくは][`Foo`] と [`Foo`]。\n\n[`Foo`]: ../build/b.md"),
                ("> [乙][b]\n>\n> [b]: b.md", "> [乙][b]\n>\n> [b]: ../build/b.md"),
                ("[乙][b]\n\n[b]:\n  b.md \"題\"", "[乙][b]\n\n[b]:\n  ../build/b.md \"題\""),
                ("<!-- 前:\n\n[b]: old.md\n-->\n[乙][b]\n\n[b]: <b.md>", "<!-- 前:\n\n[b]: old.md\n-->\n[乙][b]\n\n[b]: ../build/b.md"),
                ("> [補足]: b は先に止める。\n\n- 出力\n      [info]: b started\n\n> [注意]:\n> b を止める。", "> [補足]: b は先に止める。\n\n- 出力\n      [info]: b started\n\n> [注意]:\n> b を止める。"),
                ("[b]: b.md 'x'\n\n[c]:\n```\nb.md\n```\nb.md", "[b]: ../build/b.md 'x'\n\n[c]:\n```\nb.md\n```\nb.md"),
                ("[乙][b]\n\n```\n[b]: b.md\n```\n\n[b]: b.md", "[乙][b]\n\n```\n[b]: b.md\n```\n\n[b]: ../build/b.md"))):
            with self.subTest(body=body):
                self.assertEqual(pages.rewrite_links(body, "wiki/common/link/a.md", {"wiki/common/build/b.md"}.__contains__, old_source="wiki/common/build/a.md"), expected)

    def test_an_unknown_status_with_a_bad_limit(self) -> None:
        self.seed(common__a=self.ours("甲", status="experimental", stale_after="来年"), common__build__b=self.ours("乙", status="", stale_after="来年"))
        for name in ("common/a", "common/build/b"):
            with self.subTest(name=name):
                self.assertState(self.a.save(page(name, base=self.a.base(name), body=None, tags="linker")), "published")
                self.assertEqual([self.world.doc(name).get(k) for k in ("status", "stale_after")], ["stable", "来年"])
        self.assertState(self.a.save(section("move", "common/build/b", to="common/link/b", base=self.a.base("common/build/b")), maintain=True), "published")

    def test_a_bad_limit_is_moved_while_reopening(self) -> None:
        self.seed(common__build__a=self.ours("甲", stale_after="来年"))
        asked = self.assertState(self.a.save(section("close", "common/build/a", base=self.a.base("common/build/a"), why="もう使わない")), "ask")
        self.assertState(self.a.wiki("save", "--id", asked.id, "--answered", stdin=""), "published")
        base = self.a.base("common/build/a")
        self.assertState(self.a.save(section("reopen", "common/build/a", base=base), section("move", "common/build/a", to="common/link/a", base=base)), "published")
        self.assertEqual([self.world.doc("common/link/a").get(k) for k in ("status", "stale_after")], ["stable", "来年"])

    def test_moving_keeps_unused_lines(self) -> None:
        self.seed(common__build__a=self.ours("甲", "**要点**: [乙][b]。[^log-11111111]\n\n[b]: b.md\n[c]: b.md\n[//]: # (控え)\n[d]: disk/full"), common__build__b=self.ours("乙"))
        self.assertState(self.a.save(section("move", "common/build/a", to="common/link/a", base=self.a.base("common/build/a")), maintain=True), "published")
        text = self.world.read("common/link/a")
        for line in ("[乙][b]", "\n[b]: ../build/b.md\n", "\n[c]: ../build/b.md\n", "\n[//]: # (控え)\n", "\n[d]: disk/full\n"):
            self.assertIn(line, text)

    def test_relative_sources_are_written_from_the_root(self) -> None:
        near = f'[{{ id: "log-11111111", resource: "../../{RAW.removeprefix("wiki/")}", title: "出力" }}]'
        self.seed(**{f"common__build__{n}": self.ours(t, sources=near) for n, t in (("a", "甲"), ("b", "乙"), ("c", "丙"))})
        self.a.now = "2027-07-25T10:00:00Z"
        self.a.write(page("common/build/a", base=self.a.base("common/build/a"), title="甲", body="**要点**: 直した話。[^log-11111111]", keywords="x"))
        self.assertState(self.a.verify("common/build/b"), "published")
        self.assertState(self.a.save(section("move", "common/build/c", to="common/link/c", base=self.a.base("common/build/c")), maintain=True), "published")
        for name in ("common/build/a", "common/build/b", "common/link/c"):
            with self.subTest(name=name):
                self.assertEqual(self.world.doc(name).get("sources")[0]["resource"], "/" + RAW.removeprefix("wiki/"))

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
        self.assertIn("[乙][b]。[^log-11111111]\n\n[b]: ../build/b.md\n", self.world.read("common/link/a"))


if __name__ == "__main__":
    unittest.main()
