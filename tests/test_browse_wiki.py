"""閲覧の中身: 検索の書き方と当たり方、ページの変換、つながり、変更の記録、画面への返事。"""
from __future__ import annotations

import json
import re
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from helpers import NOW, WikiTest, World, evidence, git, page, section, swapped
from llm_wiki import repo as repo_module, setup
from llm_wiki.browse import find, history, markup, process, query, views, wikis
from llm_wiki.browse.care import Checked
from llm_wiki.browse.library import Library, Page
from llm_wiki.browse.related import Related, _starts, plain, together
from llm_wiki.browse.wikis import Shelf, places
from llm_wiki.common import WikiError, load_config, parse_time
from llm_wiki.repo import Busy, Repo, Tree
from llm_wiki.session import Session


LOG = "wiki/raw/2026/12/01/link-log-11111111.md"
OTHER = "wiki/raw/2026/12/02/other-log-22222222.md"
SOURCES = f'\n  - {{ id: "other-log-22222222", resource: "/{OTHER.removeprefix("wiki/")}", title: "ほかの出力" }}'


def raw(title: str, body: str, *, status: str = "stable", user: str = "mio", sources: str = "", created: str = "2026-10-01", at: str = "2026-12-01T00:00:00Z", **more: str) -> str:
    """道具を通さずに置くページ。"""
    head = {"type": '"Finding"', "title": f'"{title}"', "description": f'"{title}のこと"', "tags": "[]", "status": f'"{status}"', "stale_after": '"2027-06-01T00:00:00Z"',
            "generated": f'{{ by: "claude-code/x", at: "{at}", x-llm-wiki-user: "{user}" }}', "verified": f'\n  - {{ by: "claude-code/x", at: "{at}", x-llm-wiki-user: "ren" }}', "sources": sources or SOURCES,
            "x-llm-wiki-created": f'"{created}"', "x-llm-wiki-confidence": '"◎"', "x-llm-wiki-keywords": "[]", **{k.replace("_", "-") if k.startswith("x_") else k: v for k, v in more.items()}}
    return "---\n" + "".join(f"{k}: {v}\n" if v[:1] != "\n" else f"{k}:{v}\n" for k, v in head.items()) + f"---\n# {title}\n\n{body}\n"


FILES: dict[str, str | None] = {
    "wiki/common/build/static-link.md": raw("静的リンクで記号が足りない", "**要点**: `bar.lib` を足す。[^link-log-11111111]\n\n## 手順\n\n1. [リンク順](link-order.md)を見る\n\n```console\nc++ -shared a.o -lz\n```\n\n| 名前 | 値 |\n| --- | --- |\n| `a|b` | 1 |", sources=SOURCES.replace("other-log-22222222", "link-log-11111111").replace("12/02", "12/01").replace("ほかの", "リンクの"), tags='["build", "cmake"]', x_llm_wiki_keywords='["LNK2019", "未解決の外部シンボル"]'),
    "wiki/common/build/link-order.md": raw("リンク順の決まり", "後ろのライブラリほど、先に要る。\n\nLNK20190 とは関係が無い。[無い所](nowhere.md) [まとまり](/common/build)", tags='["build"]', user="hina", at="2026-11-01T00:00:00Z"),
    "wiki/common/build/old-link.md": raw("前のリンクの話", "[新しい方](static-link.md)に、`-lz` のことも移した。", status="deprecated", superseded_by='"/common/build/static-link.md"'),
    "wiki/render/shader/shadow-gap.md": raw("影が欠ける", "ファイルの大文字と小文字を区別しない環境で、影が欠ける。静的リンクで記号が足りない ときと似ている。", type='"Trap"', tags='["shader"]', status="draft", verified="[]"),
    "wiki/render/shader/late.md": raw("期限の切れたページ", "vulkan の話。", at="2026-01-10T00:00:00Z", created="2026-01-10"),
    "wiki/net/tls/broken.md": "---\ntitle: [壊れた\n---\n# 読めない\n\nmoltenvk の話。\n",
    OTHER: '---\ntype: "Evidence"\ntitle: "ほかの出力"\nx-llm-wiki-kind: "command"\n---\nok\n',
    LOG: '---\ntype: "Evidence"\ntitle: "リンクの出力"\nx-llm-wiki-kind: "command"\ngenerated: { by: "claude-code/x", at: "2026-12-01T00:00:00Z", x-llm-wiki-user: "mio" }\n---\n> link a.obj\nfoo.obj : error LNK2019: unresolved external symbol _bar\n',
}


class _Seen(unittest.TestCase):
    """同じ wiki を、クラスで 1 回だけ作って読む。"""

    files = FILES

    @classmethod
    def setUpClass(cls) -> None:
        cls.world = World()
        cls.addClassCleanup(cls.world.close)
        cls.world.start()
        cls.world.seed(cls.files)
        cls.pc = cls.world.pc("mio")
        env = swapped(LLM_WIKI_HOME=str(cls.pc.home), LLM_WIKI_NOW=NOW)
        env.__enter__()
        cls.addClassCleanup(env.__exit__, None, None, None)
        cls.library = cls.read()
        cls.proofs = find.Proofs()
        cls.proofs.follow(cls.library)
        while cls.proofs.step(cls.library):
            pass

    @classmethod
    def read(cls, before: Library | None = None) -> Library:
        session = Session(local=True, url=cls.world.url)
        session.repo.ensure_clone()
        with session.repo.lock():
            session.repo.sync()
        return Library(Session(local=True, url=cls.world.url), before)

    def row(self, name: str) -> dict:
        return next(r for r in self.library.rows if r["path"] == name)


# ---------------------------------------------------------------------------
# 検索
# ---------------------------------------------------------------------------

class QueryTest(unittest.TestCase):
    def shape(self, text: str) -> object:
        def of(n: query.Node) -> object:
            return n.text if n.kind == "word" else (n.kind, *([n.text] if n.text else []), *map(of, n.parts))
        return of(query.read(text))

    def test_shapes(self) -> None:
        for text, want in {
            "a b": ("all", "a", "b"), '"a b" c': ("all", "a b", "c"), "a OR b c": ("any", "a", ("all", "b", "c")), "-a": ("not", "a"), '-"a b"': ("not", "a b"),
            "tag:build": ("field", "tag", "build"), "タグ:build": ("field", "tag", "build"), "タグ：build": ("field", "tag", "build"), "title:(a OR b)": ("field", "title", ("any", "a", "b")),
            "line:(a -b)": ("field", "line", ("all", "a", ("not", "b"))), "/LNK\\d+/": ("regex", "LNK\\d+"), "[status:draft]": ("field", "prop", "status", "draft"), "[aliases]": ("field", "prop", "aliases", ("all",)),
            "": ("all",), "   ": ("all",), "(a": "a", "a)": "a", '"a': "a", "tag:": ("all",), "-": "-", "C:/work/a.cpp": "C:/work/a.cpp", "OR": ("all",), "a OR": "a", "ORDER": "ORDER", "cmake --build": ("all", "cmake", "--build"), "-----": "-----", "-lz": ("not", "lz"), 'keyword:"-legacy"': ("field", "keyword", "-legacy"), "https://example.com": "https://example.com",
        }.items():
            with self.subTest(text):
                self.assertEqual(self.shape(text), want)

    def test_places_point_back(self) -> None:
        """札は、元の文のその部分だけを消して外す。"""
        text = '影 tag:build -"a b" state:下書き (x OR y)'
        self.assertEqual([text[n.start:n.end] for n in query.top(query.read(text))], ["影", "tag:build", '-"a b"', "state:下書き", "(x OR y)"])

    def test_explain(self) -> None:
        self.assertEqual(query.explain(query.read("a b")), "「a」と「b」を含む")
        self.assertEqual(query.explain(query.read("state:draft updated:<30d -tag:x")), "状態が「下書き」、更新が 30 日以内、タグが「x」のものを除く")
        for text in ("type:Trap", "種類:trap"):  # ファイルに書いてある名前と、画面の呼び名が、同じものだと分かるように
            self.assertEqual(query.explain(query.read(text)), "種類が「Trap(はまりどころ)」", text)

    def test_every_type_has_its_name(self) -> None:
        """種類を足したら、画面の呼び名と、検索の例と、画面の言葉の表にも足す。"""
        types = load_config()["types"]
        self.assertEqual(set(query.KINDS), set(types))
        [example] = re.findall(r"^  \['type:(.*)\],$", (process.PLUGIN_ROOT / "browse" / "find.js").read_text(encoding="utf-8"), re.MULTILINE)
        [told] = re.findall(r"^\| .* \| ページの種類。.*$", (process.PLUGIN_ROOT.parent / "PRODUCT.md").read_text(encoding="utf-8"), re.MULTILINE)
        for name, called in query.KINDS.items():
            self.assertIn(name, example)
            self.assertIn(f"`{name}`", told)
            self.assertIn(called, told)

    def test_every_state_has_its_place(self) -> None:
        """状態を足したら、検索の並べ方と、画面の並べ方・印・説明にも足す。"""
        screen = (process.PLUGIN_ROOT / "browse" / "parts.js").read_text(encoding="utf-8")
        order = re.search(r"const ORDER = \[(.*?)\]", screen)[1]
        self.assertEqual(find._STATES, tuple(re.findall(r"'(\w+)'", order)))
        for block in ("MARKS", "MEANS"):
            self.assertEqual(set(re.findall(r"^  (\w+): ", re.search(rf"const {block} = {{\n(.*?)^}};", screen, re.DOTALL | re.MULTILINE)[1], re.MULTILINE)), set(query.STATES), block)
        self.assertEqual(set(find._STATES), set(query.STATES))

    def test_bad_input_is_told(self) -> None:
        for text in ("/(/", "backlinks:many", "updated:soon", "has:見直", "-has:(矛盾 OR x)"):
            with self.subTest(text), self.assertRaises(WikiError):
                query.select(query.read(text), [{"all": "", "backlinks": 0, "updated": "", "path": "a"}], parse_time(NOW))

    def test_days_are_local(self) -> None:
        """画面は、この PC の時刻で日付を出す。見えている日付で探せる。"""
        for at in ("2026-12-04T23:30:00Z", "2026-12-04T00:30:00Z", "2026-11-30T20:00:00Z"):
            day = f"{parse_time(at).astimezone():%Y-%m-%d}"
            for text in (f"updated:{day}", f"updated:{day[:7]}", f"updated:>={day} updated:<={day}"):
                with self.subTest(text, at=at):
                    self.assertTrue(query.select(query.read(text), [{"all": "", "updated": at}], parse_time(NOW)))

    def test_day_out_of_range(self) -> None:
        """この PC の時刻に直せない日付が 1 件あっても、ほかのページの検索は止まらない。"""
        for at in ("0001-01-01T00:00:00Z", "9999-12-31T23:59:59Z", "1960-05-01T00:00:00Z"):
            with self.subTest(at):
                self.assertTrue(query.select(query.read("updated:>=0001"), [{"all": "", "updated": at}], parse_time(NOW)))

    def test_forms(self) -> None:
        for word, want in {"ふぁいる": ["ふぁいる", "ファイル"], "さーばー": ["さーばー", "サーバ"], "サーバー": ["サーバ"], "コピー": ["コピー"], "リンク": ["リンク"]}.items():
            with self.subTest(word):
                self.assertEqual(query.forms(word), want)

    def test_inside_of_inside(self) -> None:
        """重ねた条件は、外の条件が選んだ所の中だけを見る。"""
        row = {"all": "", "title": "影が欠ける", "body": "影の話\n\n```\ncmake OBJECT\nld -lz\n```\nld の話", "state": "draft", "evidence": [], "prop": {"aliases": ["影"]}}
        for text, want in {
            "line:(code:(cmake OBJECT))": True, "line:(code:(cmake lz))": False, "line:(code:ld 話)": False, "code:(line:(ld -lz))": False, "code:(line:(ld \"-lz\"))": True, "code:(line:影)": False,
            "title:(line:話)": False, "title:(line:影)": True, "title:(match-case:話)": False, "[aliases:line:話]": False, "state:(match-case:draft)": True, "state:(match-case:dra)": False, "state:(match-case:Draft)": False,
        }.items():
            with self.subTest(text):
                self.assertEqual(bool(query.select(query.read(text), [row], parse_time(NOW))), want)

    def test_lines_of_evidence(self) -> None:
        proofs = [query.Proof("出力", "link a.obj\nfoo.obj : error LNK2019", "link a.obj\nfoo.obj : error lnk2019")]
        for text, want in {"evidence:(line:(foo LNK2019))": True, "evidence:(line:(link LNK2019))": False, "evidence:(link LNK2019)": True}.items():
            with self.subTest(text):
                self.assertEqual(bool(query.select(query.read(text), [{"all": "", "body": "", "evidence": ["出力"]}], parse_time(NOW), lambda _: proofs)), want)

    def test_odd_input_ends_soon(self) -> None:
        for unit in ("(", '"', "a:", "-", "-(", "tag:", "[a:", "/a", "\\", "OR ", "： ", "(-"):
            started = time.perf_counter()
            query.explain(query.read((unit * 5000)[:5000]))
            self.assertLess(time.perf_counter() - started, 0.5, repr(unit))
        body = "\n".join(f"{i} 行目の文" for i in range(200))
        for text in ("line:" * 18 + "の", "line:(-無 " * 9 + "の", "section:(line:(block:(code:の OR 199)))"):
            started = time.perf_counter()
            query.select(query.read(text), [{"all": body, "body": body}], parse_time(NOW))
            self.assertLess(time.perf_counter() - started, 1, text)


class MatchTest(_Seen):
    def found(self, text: str) -> list[str]:
        return [p.rsplit("/", 1)[-1] for p in find.match(self.library, self.proofs, text)["paths"]]

    def test_words(self) -> None:
        for text, want in {
            "静的リンク": {"static-link", "shadow-gap"}, "影が欠ける": {"shadow-gap"}, "ＬＮＫ２０１９": {"static-link", "link-order"}, "ふぁいる": {"shadow-gap"}, "VULKAN": {"late"}, "vulkan OR 影": {"late", "shadow-gap"}, "リンク -影 tag:build": {"static-link", "link-order"},
            "moltenvk": {"broken"}, "/LNK\\d{4}\\b/": {"static-link"}, "match-case:lnk2019": set(), "match-case:LNK2019": {"static-link", "link-order"},
        }.items():
            with self.subTest(text):
                self.assertEqual(set(self.found(text)), want)

    def test_fields(self) -> None:
        for text, want in {
            "state:下書き": {"shadow-gap"}, "state:要再確認": {"late"}, "state:未点検": {"broken"}, "state:廃止": {"old-link"}, "type:はまりどころ": {"shadow-gap"}, "tag:cmake": {"static-link"}, "scope:common": {"static-link", "link-order"},
            "user:hina": {"link-order"}, "verified:ren": {"static-link", "link-order", "late", "old-link"} - {"old-link"}, "to:common/build/static-link": {"old-link"}, "from:common/build/static-link": {"link-order"}, "backlinks:0 state:draft": {"shadow-gap"}, "has:リンク切れがある": {"link-order"}, "has:リンク切れ": {"link-order"}, "has:broken": {"link-order"}, "has:見直し state:未点検": {"broken"},
            "has:table": {"static-link"}, "code:shared": {"static-link"}, "code:bar.lib": set(), "evidence:unresolved": {"static-link"}, "updated:2026-11": {"link-order"}, "until:<30d": set(), "line:(LNK20190 関係)": {"link-order"}, "line:(要る 関係)": set(), "section:(手順 順)": {"static-link"}, "section:(line:(リンク順 見る) 手順)": {"static-link"}, "section:(line:(リンク順 手順))": set(),
        }.items():
            with self.subTest(text):
                self.assertEqual(set(self.found(text)), want)

    def test_screens_write_queries_that_work(self) -> None:
        """画面が見せる探し方の例と、画面の中に直に書いてある条件は、どれも、そのとおりに読める。"""
        app = Path(process.PLUGIN_ROOT) / "browse"
        shown = re.findall(r"^  \['((?:[^'\\]|\\.)+)', '", (app / "find.js").read_text(encoding="utf-8").partition("const WAYS")[2].partition("];")[0], re.MULTILINE)
        self.assertGreater(len(shown), 10)
        written = {m for path in app.glob("*.js") for m in re.findall(r"\b(?:has|until|updated|backlinks):[^\s'`$)}]+", path.read_text(encoding="utf-8"))}
        for text in [*(t.replace("\\\\", "\\") for t in shown), *written, *(f"has:{sign}" for sign in query.SIGNS.values())]:
            with self.subTest(text):
                find.match(self.library, self.proofs, text)
        self.assertEqual(query.SIGNS.keys(), query.FLAGS.keys())

    def test_readme_shows_queries_that_work(self) -> None:
        """README の「検索の書き方」の例と、印の名前は、どれも、そのとおりに読める。"""
        readme = (Path(process.PLUGIN_ROOT).parent / "README.md").read_text(encoding="utf-8")
        table = readme.partition("| 書き方 | 意味 |\n")[2].partition("\n\n")[0]
        shown = [code for row in table.splitlines() for code in re.findall(r"`([^`]+)`", row)]
        self.assertGreater(len(shown), 12)
        signs = re.search(r"印は、([^|]+?) \|", table)[1].split("・")
        self.assertEqual(sorted(signs), sorted(query.SIGNS.values()))
        for text in [*shown, *(f"印:{sign}" for sign in signs)]:
            with self.subTest(text):
                find.match(self.library, self.proofs, text)

    def test_evidence_is_searched(self) -> None:
        """エラーの全文は、ページでなく根拠にある。"""
        got = find.find(self.library, self.proofs, "unresolved external symbol")
        self.assertEqual(got["paths"], ["common/build/static-link"])
        self.assertIn("unresolved", got["hits"][0]["proof"]["lines"][0]["x"])

    def test_pasted_line(self) -> None:
        """端末の行を貼る。記号を書き方として読むと当たらないので、文字として読み直す。"""
        got = find.find(self.library, self.proofs, "foo.obj : error LNK2019: unresolved external symbol _baz")
        self.assertEqual(got["hits"][0]["path"], "common/build/static-link")
        self.assertEqual(got["total"], 0)
        self.assertTrue(got["loose"])

    def test_left_out_words_stay_out(self) -> None:
        """除いた語のあるページは、「一部の語だけに当たる」方にも出さない。"""
        self.assertIn("render/shader/shadow-gap", [h["path"] for h in find.find(self.library, self.proofs, "リンク 決まり")["hits"]])
        for text in ("決まり -影", "リンク 決まり -影", "リンク (決まり OR 手順)", "リンク /決まり|手順/"):
            got = find.find(self.library, self.proofs, text)
            self.assertTrue(got["total"])
            self.assertNotIn("render/shader/shadow-gap", [h["path"] for h in got["hits"]], text)

    def test_evidence_is_read_again_after_a_failure(self) -> None:
        proofs = find.Proofs()
        proofs.follow(self.library)
        with mock.patch.object(type(self.library.tree), "read_many", side_effect=WikiError("時間切れ")), self.assertRaises(WikiError):
            proofs.step(self.library)
        self.assertEqual(proofs.left, 2)
        self.assertTrue(proofs.step(self.library))
        self.assertEqual((proofs.left, proofs.missing, len(proofs.of(self.library.facts[self.library.numbers["wiki/common/build/static-link.md"]]))), (0, 0, 1))

    def test_number_is_not_a_piece(self) -> None:
        self.assertEqual([h["path"] for h in find.find(self.library, self.proofs, "LNK2019 zzz")["hits"]][0], "common/build/static-link")
        self.assertFalse(find.there(find.units("LNK2019")[0], "lnk20190"))
        self.assertEqual([u.need for u in find.units("ファイルサーバーが落ちるのを直して")], ["ファイルサーバ", "落ち", "直し"])

    def test_deprecated_leads_to_successor(self) -> None:
        got = find.find(self.library, self.proofs, "前のリンクの話")
        self.assertEqual((got["hits"][0]["path"], got["hits"][0]["was"]["path"]), ("common/build/static-link", "common/build/old-link"))
        self.assertNotIn("old-link", self.found("scope:common"), "まとまりを指す条件だけなら、出さない")
        self.assertIn("old-link", self.found("state:deprecated"))

    def test_others_is_what_comes_out(self) -> None:
        """「文字として探すと N ページ」の N は、押した後に出る件数と同じ。"""
        with mock.patch.object(find, "_plainly", return_value=None):  # 読み直しはさせない
            for text, want in (("リンク -lz", 1), ("リンク -影", 0)):
                with self.subTest(text):
                    self.assertEqual((find.find(self.library, self.proofs, text)["others"], find.find(self.library, self.proofs, text, plain=True)["total"]), (want, want))

    def test_lines_show_the_words(self) -> None:
        """リンクの行き先・脚注の名前・コードの囲みだけに当たった行は、画面のどこにも語が出ないので、見せない。見出しの行は、見出しだけを出す。"""
        page = "common/build/static-link"
        self.assertEqual(find.lines(self.library, page, ["link-order.md"]), [])
        self.assertEqual(find.lines(self.library, page, ["11111111"]), [])
        self.assertEqual(find.lines(self.library, page, ["console"]), [])
        self.assertEqual([l["line"] for l in find.lines(self.library, page, ["-lz"])], [["c++ -shared a.o -lz"]])
        self.assertEqual([(l["heading"], l["line"]) for l in find.lines(self.library, page, ["手順"])], [("手順", [])])
        [hit] = [h for h in find.find(self.library, self.proofs, "link-order")["hits"] if h["path"] == page]
        self.assertEqual((hit["lines"], hit["more"]), ([], 0))
        self.assertEqual(len(find.lines(self.library, page, ["リンク順"])), 1)

    def test_visible_words(self) -> None:
        """行の中のコードは、リンクや脚注に似た形でも、画面にそのまま出る。"""
        for body, want in {
            "型は `[](zebra)` と `[^/]+` で書く": "型は `[](zebra)` と `[^/]+` で書く", "[`cmake -B`](../build/quokka.md) を見る": "[`cmake -b`]( ) を見る",
            "![図](a.png \"題\") と[^log-1]": "![図](  \"題\") と ", "`a[0](x)` の [話](b.md)[^c]": "`a[0](x)` の [話]( ) ", "- ```sh\n[a](b)\n```": "\n[a](b)\n",
        }.items():
            with self.subTest(body):
                self.assertEqual(find._visible(mock.Mock(body=body)), want)

    def test_order_and_pages(self) -> None:
        got = find.find(self.library, self.proofs, "リンク", sort="-updated", most=1)
        self.assertEqual((len(got["hits"]), got["paths"][-1]), (1, "common/build/link-order"))
        second = find.find(self.library, self.proofs, "リンク", sort="-updated", start=1, most=1)
        self.assertEqual(second["hits"][0]["path"], got["paths"][1])
        self.assertNotIn("paths", second)

    def test_nothing(self) -> None:
        got = find.find(self.library, self.proofs, "zzzz qqqq")
        self.assertEqual((got["total"], got["hits"]), (0, []))
        self.assertEqual(find.find(self.library, self.proofs, "   ")["hits"], [])

    def test_slow_regex_is_stopped(self) -> None:
        with mock.patch.object(query, "REGEX_SECONDS", 0.5), self.assertRaises(WikiError):
            query.select(query.read("/(a+)+$/"), [{"all": "a" * 40 + "b"}], parse_time(NOW))


# ---------------------------------------------------------------------------
# 本文の変換
# ---------------------------------------------------------------------------

class MarkupTest(unittest.TestCase):
    def blocks(self, text: str, **more: object) -> list[dict]:
        return markup.read(text, link=lambda target: {"t": "a", "href": target}, **more)["blocks"]

    def test_never_html(self) -> None:
        text = json.dumps(markup.read('<script>alert(1)</script>\n\n<img src=x onerror=alert(1)>\n\n[x](javascript:alert(1)) <https://a.test>\n', link=views_link), ensure_ascii=False)
        self.assertNotIn('"href": "javascript', text)
        kinds = set()

        def walk(value: object) -> None:
            if isinstance(value, dict):
                kinds.add(value.get("t"))
                [walk(v) for v in value.values()]
            elif isinstance(value, list):
                [walk(v) for v in value]
        walk(json.loads(text)["blocks"])
        self.assertNotIn("html", kinds)

    def test_inline(self) -> None:
        def inline(text: str) -> list:
            return self.blocks(text)[0]["c"]
        self.assertEqual(inline("a **b** *c* `d` ~~e~~"), ["a ", {"t": "b", "c": ["b"]}, " ", {"t": "i", "c": ["c"]}, " ", {"t": "code", "x": "d"}, " ", {"t": "s", "c": ["e"]}])
        self.assertEqual(inline("snake_case_name と 2 * 3 * 4"), ["snake_case_name と 2 * 3 * 4"])
        self.assertEqual(inline("これは**太字**です")[1], {"t": "b", "c": ["太字"]})
        self.assertEqual(inline("`a|b` \\*そのまま\\*")[0], {"t": "code", "x": "a|b"})

    def test_table_and_lists(self) -> None:
        table = self.blocks("| a | b |\n| --- | ---: |\n| `x\\|y` | 1 |\n| 2 |\n")[0]
        self.assertEqual((table["t"], len(table["rows"])), ("table", 2))
        nested = self.blocks("- a\n  - b\n    1. c\n- d\n\n  続き\n")
        self.assertEqual(len(nested), 1)
        self.assertEqual(len(nested[0]["c"]), 2)

    def test_headings(self) -> None:
        got = markup.read("# 題\n\n## 手順\n\n## 手順\n\n### `a` b\n", "題")
        self.assertEqual([(h["n"], h["id"]) for h in got["outline"]], [(2, "手順"), (2, "手順-1"), (3, "a-b")])

    def test_notes(self) -> None:
        got = markup.read("a[^b] c[^a] d[^b]\n\n[^x]: ここだけの文\n", known={"a", "b"})
        self.assertEqual(got["notes"], ["b", "a"])

    def test_time_grows_with_length_only(self) -> None:
        for unit in ("*", "_", "`", "[", "![", "](", "> ", "- ", "| ", "<https://a.", "&#", "**a ", "~~", "1. ", "[^a", "\\", "\t", "  \n", "|-", "(((", "a_b*", "https://a.b("):
            took = []
            for size in (8_000, 32_000):
                text = (unit * size)[:size]
                started = time.perf_counter()
                markup.read(text)
                took.append(time.perf_counter() - started)
            self.assertLess(took[1], 0.1 + took[0] * 10, repr(unit))


def views_link(target: str) -> dict | None:
    return {"t": "a", "href": target} if target.startswith(("https://", "http://")) else None


# ---------------------------------------------------------------------------
# ページ・つながり・見直し
# ---------------------------------------------------------------------------

class PageTest(_Seen):
    def test_rows(self) -> None:
        row = self.row("common/build/static-link")
        self.assertEqual((row["state"], row["scope"], row["backlinks"], row["links"], row["sources"], row["created"], row["verified"]), ("stable", "common", 1, 1, 1, "2026-10-01", ["ren"]))
        self.assertEqual(self.row("render/shader/late")["state"], "stale")
        self.assertIn("care", self.row("render/shader/late")["has"])
        self.assertIn("broken", self.row("common/build/link-order")["has"])
        self.assertEqual(self.row("common/build/old-link")["next"], "common/build/static-link")
        self.assertFalse({"care", "broken", "orphan"} & set(self.row("common/build/old-link")["has"]))
        broken = self.row("net/tls/broken")
        self.assertEqual((broken["state"], broken["title"], "unreadable" in broken["has"]), ("unchecked", "broken", True))
        self.assertEqual([s["name"] for s in self.library.scopes][0], "common")

    def test_page(self) -> None:
        got = views.page(self.library, "common/build/static-link")
        self.assertEqual([b["path"] for b in got["back"]], ["common/build/old-link"])
        self.assertEqual([(s["id"], s["n"], s["missing"]) for s in got["sources"]], [("link-log-11111111", 1, False)])
        self.assertEqual(got["moved"], ["common/build/old-link"])
        self.assertTrue(got["trust"]["checks"][0]["counted"])
        self.assertEqual(views.page(self.library, "common/build/old-link")["successor"], "common/build/static-link")
        self.assertEqual(views.page(self.library, "net/tls/broken")["blocks"][0]["t"], "pre", "読めないページも、書いてあるまま見せる")
        json.dumps(got)

    def test_broken_is_what_the_page_shows(self) -> None:
        """本文で「行き先が無い」と出るリンクは、フォルダへのものも、リンク切れに数える。"""
        link = views.linker(self.library, "wiki/common/build/link-order.md")
        self.assertEqual({link(t)["t"] for t in ("nowhere.md", "/common/build")}, {"gone"})
        self.assertEqual(views.page(self.library, "common/build/link-order")["broken"], ["common/build/nowhere", "common/build"])
        self.assertEqual(link("/index.md"), {"t": "home"})

    def test_lines_point_to_the_shown_headings(self) -> None:
        """当たった行の見出しは、画面に出る見出しと同じ名前になる。"""
        body = "はじめ\n\n下線の見出し\n===\n\nA1\n\n> ## 引用の中\n>\n> A2\n\n## 節\n\n    # 字下げの中\n\nA3\n\n```\n# コードの中\n```\n\n## 節\n\nA4\n\n- ### `x` の [話](static-link.md)\n  A5\n\n- 項目\n\n      ## 二行の 見出し\n\n二行の\n見出し\n---\nA6"
        page = Page("wiki/common/build/x.md", "", raw("見出し", body), self.library.config)
        lines = page.body.split("\n")
        got = views.lines_at(self.library, page, [n for n, line in enumerate(lines) if re.search(r"A\d$|はじめ", line)])
        outline = markup.read(page.body, link=views.linker(self.library, page.path))["outline"]
        self.assertEqual([(g["heading"], g["at"]) for g in got], [("", ""), *((h["x"], h["id"]) for h in outline)])
        self.assertEqual([h["id"] for h in outline], ["下線の見出し", "引用の中", "節", "節-1", "x-の-話", "二行の見出し"])
        self.assertEqual({lines[h["line"]] for h in outline}, {"下線の見出し", "> ## 引用の中", "## 節", "- ### `x` の [話](static-link.md)", "二行の"})

    def test_names_cannot_leave_the_wiki(self) -> None:
        for name in ("", "../../etc/passwd", "common/build/none", "wiki/index", "raw/2026/12/01/link-log-11111111", "a\0b"):
            with self.subTest(name), self.assertRaises(WikiError):
                views.page(self.library, name)
        for name in ("common/build/static-link", "index", "../README", "raw/../common/build/static-link"):
            with self.subTest(name):
                got = views.evidence(self.library, [name])[0]
                self.assertFalse(got["fetched"], "根拠のほかは、読み出さない")

    def test_evidence(self) -> None:
        got = views.evidence(self.library, ["raw/2026/12/01/link-log-11111111"])[0]
        self.assertEqual((got["title"], got["kind"], got["pages"], got["user"]), ("リンクの出力", "command", ["common/build/static-link"], "mio"))
        self.assertIn("LNK2019", got["text"])

    def test_related(self) -> None:
        related = Related(self.library)
        path = "wiki/common/build/static-link.md"
        self.assertFalse(_starts("0.21 秒かかる", 2), "数の途中からは始まらない")
        self.assertTrue(_starts("約 21 秒かかる", 2))
        for word in ("30 秒", "120ms", "強制終了", "上書き", "開き直す", "見つからない", "レビュー", "zip", "TLS"):
            self.assertTrue(plain(word), f"{word} は、どのページのことか分からないので、言及とみなさない")
        for word in ("LNK2019", "MoltenVK", "静的リンク", "影が欠ける", "3DS", "x64", "vk_layout"):
            self.assertFalse(plain(word), word)
        self.assertEqual([other for other, _, _ in related.said_by(path)], ["wiki/render/shader/shadow-gap.md"], "題名が、リンクになっていない形で書いてある")
        rows = related.around(path, together(self.library.repo, self.library.tree.commit, self.library), 10)
        self.assertTrue(rows)
        for kind in ("topic", "mention", "evidence", "tag"):
            for edge in related.edges(kind):
                self.assertTrue(all(0 <= i < len(self.library.rows) for i in edge[:2]))

    def test_care(self) -> None:
        got = Checked().look(self.library)
        self.assertIn("render/shader/late", {r["path"] for r in got["rows"]})
        self.assertEqual(len(got["rows"]), len({(r["path"], r["why"]) for r in got["rows"]}))
        self.assertTrue(all(r["why"] and r["what"] for r in got["rows"]))
        self.assertTrue(any("nowhere" in json.dumps(f, ensure_ascii=False) for f in got["findings"]))

    def test_reading_again_keeps_unchanged_pages(self) -> None:
        fresh = self.read(self.library)
        self.assertEqual(fresh.version, self.library.version)
        path = "wiki/common/build/static-link.md"
        self.assertIs(fresh.pages[path], self.library.pages[path])


# ---------------------------------------------------------------------------
# 変更の記録と、wiki ごとの返事
# ---------------------------------------------------------------------------

class HistoryTest(_Seen):
    files: dict[str, str | None] = {}

    def test_changes_and_diff(self) -> None:
        pc = self.world.pc("hina")
        first = pc.write(evidence("log"), page("render/shader/gap", body="**要点**: 1 行目。[^log]\n\n2 行目。"))
        pc.write(section("page", "render/shader/gap", base=pc.base("render/shader/gap"), title="題を変えた", why="題を直した。"))
        library = self.read(self.library)
        found = views.changes(library, "render/shader/gap")
        self.assertEqual([(c["user"], c["files"][-1]["how"]) for c in found], [("hina", "M"), ("hina", "A")], first)
        file = next(f for f in found[0]["files"] if not f["evidence"])
        got = history.diff(library.repo, file["old"], file["new"])
        self.assertIn({"name": "題名", "old": "foo のリンクが止まる", "new": "題を変えた"}, got["fields"])
        self.assertEqual([c["commit"] for c in views.changes(library, only=found[1]["commit"])], [found[1]["commit"]])
        self.assertEqual(views.changes(library, only="0" * 40), [], "この wiki に無い変更")
        self.assertTrue(history.diff(library.repo, "0" * 40, file["new"])["missing"])

    def test_what_it_was_checked_with_is_listed(self) -> None:
        """確かめた記録の根拠は、場所ではなく名前(id)。画面は、根拠の一覧から同じ名前を探して開く。"""
        self.world.pc("hina").write(evidence("seen"), page("render/shader/seen", title="境目が見える", keywords="seen", description="境目。", body="**要点**: 1 行目。[^seen]"))
        self.world.pc("ren").verify("render/shader/seen")
        got = views.page(self.read(self.library), "render/shader/seen")
        [check] = got["trust"]["checks"]
        self.assertTrue(check["evidence"])
        self.assertEqual([s["id"] for s in got["sources"] if s["id"] in check["evidence"] and s["path"] and not s["missing"]], check["evidence"])

    def test_touched_but_not_reviewed(self) -> None:
        """ほかのページの直しと一緒に、文章を変えずに触れたページの記録に、審査を通ったと出さないための印。"""
        pc = self.world.pc("hina")
        pc.write(evidence("log"), evidence("n"), page("render/shader/crack", title="ひびが入る", keywords="crack", description="ひび。"), page("render/shader/seam", title="継ぎ目が出る", keywords="seam", body="**要点**: 継ぎ目。[^n]"))
        pc.write(page("render/shader/crack", base=pc.base("render/shader/crack"), title="題を変えた", body=None), page("render/shader/seam", base=pc.base("render/shader/seam"), body=None, tags="gpu"))
        library = self.read(self.library)
        for name, expected in (("crack", [False, False]), ("seam", [True, False])):
            found = views.changes(library, f"render/shader/{name}")
            self.assertTrue(found[0]["review"].startswith("pass"))
            self.assertEqual([c["files"][0]["unread"] for c in found], expected, name)

    def test_merge_by_hand(self) -> None:
        """人が手で合わせたときに直した中身も、記録に出る。"""
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder) / "w"
            git("clone", "-q", self.world.url, str(work), cwd=Path(folder))
            for name in ("user.name", "user.email"):
                git("config", name, "x@example.com", cwd=work)
            at = work / "wiki/common/build/merged.md"

            def write(text: str, title: str) -> None:
                at.parent.mkdir(parents=True, exist_ok=True)
                at.write_text(raw(title, text), encoding="utf-8", newline="\n")
                git("add", ".", cwd=work)
                git("commit", "-qm", title, cwd=work)
            write("初め", "初め")
            git("checkout", "-qb", "side", cwd=work)
            write("枝の文", "枝")
            git("checkout", "-q", "-", cwd=work)
            write("本筋の文", "本筋")
            git("merge", "-q", "side", cwd=work, check=False)
            write("両方の文", "合わせた")
            git("push", "-q", "origin", "HEAD", cwd=work)
        library = self.read(self.library)
        found = views.changes(library, "common/build/merged")
        self.assertEqual([c["title"] for c in found][0], "合わせた")
        [file] = found[0]["files"]
        self.assertEqual((file["path"], file["how"]), ("common/build/merged", "M"))
        self.assertIn("本筋の文", str(history.diff(library.repo, file["old"], file["new"])["lines"]), "前の版は、本筋の方")
        self.assertEqual([c["title"] for c in views.changes(library)][0], "合わせた")

    def test_diff_lines(self) -> None:
        got = history.lines([f"{i}" for i in range(20)] + ["古い行です"], [f"{i}" for i in range(20)] + ["新しい行です"])
        self.assertEqual([g["how"] for g in got], ["skip", "same", "same", "same", "gone", "new"])
        self.assertEqual(got[0]["count"], 17)


class ShelfTest(_Seen):
    def ask(self, shelf: Shelf, name: str, **args: str) -> object:
        end = time.monotonic() + 30
        while True:
            try:
                got = shelf.answer(name, {k: [v] for k, v in args.items()})
                return json.loads(got) if isinstance(got, bytes) else got
            except WikiError as e:
                if e.state != "loading" or time.monotonic() > end:
                    raise
                time.sleep(0.02)

    def test_answers(self) -> None:
        shelf = Shelf()
        id = places()[0].id
        self.assertEqual(id, "team-wiki")
        start = self.ask(shelf, "start")
        self.assertEqual((start["wikis"][0]["id"], start["user"], start["moved"]), (id, "mio", 0))
        whole = self.ask(shelf, f"{id}/wiki")
        self.assertEqual(len(whole["rows"]), 6)
        self.assertEqual(whole["types"], load_config()["types"], "種類の一覧に出す、説明と見出し")
        self.assertEqual(list(whole["types"]), list(load_config()["types"]), "並びも、決まりの順のまま")
        self.assertEqual(self.ask(shelf, f"{id}/state")["step"], "ready")
        self.assertEqual(self.ask(shelf, f"{id}/find", q="影が欠ける")["paths"], ["render/shader/shadow-gap"])
        self.assertTrue(self.ask(shelf, f"{id}/near", path="common/build/static-link")["rows"])
        for name, args in ((f"{id}/none", {}), ("other/wiki", {}), ("", {}), (f"{id}/page", {"path": "../x"}), (f"{id}/ties", {"kind": "x"}), (f"{id}/find", {"q": "/(/"})):
            with self.subTest(name, **args), self.assertRaises(WikiError):
                self.ask(shelf, name, **args)
        for args in ({"from": "-1"}, {"from": "9" * 30, "most": "x"}, {"sort": "nothing"}, {"q": "a" * 5000}, {"q": "\ud800"}):
            self.ask(shelf, f"{id}/find", **{"q": "リンク", **args})
        self.assertEqual(self.ask(shelf, f"{id}/changes", at="--output=x"), [], "git への指示にならない")

    def test_ties_are_made_again_after_a_failure(self) -> None:
        """つながりの計算が 1 回失敗しても、次の周で作り直す。「いま」も、周ごとに進む。"""
        wiki = wikis.Wiki(places()[0])
        with mock.patch.object(wikis, "together", side_effect=WikiError("時間切れ")), self.assertRaises(WikiError):
            wiki._read()
        self.assertIsNone(wiki._related)
        wiki._read()
        self.assertIs(wiki._related[0], wiki.library)
        library = wiki.library
        with swapped(LLM_WIKI_NOW="2026-12-20T00:00:00Z"):
            wiki._read()
        self.assertIs(wiki.library, library)
        self.assertEqual(wiki.library.now, parse_time("2026-12-20T00:00:00Z"))

    def test_a_copy_taken_away_while_it_waited(self) -> None:
        """取り込む順番を待つ間に、wiki を外して写しを消した。登録の無い wiki の写しを、作り直さない。"""
        wiki, file = wikis.Wiki(places()[0]), setup.person_file()
        wiki._read()
        mine, repo = file.read_text(encoding="utf-8"), wiki.library.repo
        self.addCleanup(repo.ensure_clone)
        self.addCleanup(file.write_text, mine, encoding="utf-8")
        file.write_text(json.dumps({**json.loads(mine), "wikis": []}), encoding="utf-8")
        shutil.rmtree(repo.git_dir, onerror=repo_module._force_remove)
        waits = wiki._fetch()
        self.assertFalse(repo.exists())
        self.assertEqual((waits, wiki.problem), (wikis.REFUSED, wikis.LEFT))

    def test_failed_fetch_stays_here(self) -> None:
        """取り込めないのが、このサーバーの環境のせいでも、AI の側の取り込みと公開は止めない。AI の側の失敗も、ここへは持ち込まない。"""
        wiki = wikis.Wiki(places()[0])
        wiki._read()
        repo = wiki.library.session.repo
        shared = {k: v for k, v in repo.state().items() if k in ("retry_after", "unsynced")}
        with mock.patch.object(type(repo), "_sync", return_value="fatal: 断られた"):
            self.assertEqual(wiki._fetch(), wikis.REFUSED)
        self.assertIn("断られた", wiki.problem)
        self.assertEqual({k: v for k, v in repo.state().items() if k in ("retry_after", "unsynced")}, shared)
        with mock.patch.object(type(repo), "lock", side_effect=Busy()):
            self.assertEqual(wiki._fetch(), wikis.AGAIN)
        self.assertIn("断られた", wiki.problem, "順番が来なかっただけでは、直ったとも、壊れたともしない")
        with repo.lock():
            repo.update_state(retry_after=time.time() + 100, unsynced=True)
        self.assertEqual((wiki._fetch(), wiki.problem), (wikis.FETCH, ""))
        self.assertGreater(repo.state()["retry_after"], time.time(), "出すのを休んでいる残りは、変えない")
        with repo.lock():
            repo.update_state(retry_after=0)

    def test_unreadable_copy_is_not_empty(self) -> None:
        """手元の写しから先端を読めないときは、取り込み直す。それもできなければ、空の wiki を見せずに、前の中身を残す。"""
        wiki = wikis.Wiki(places()[0])
        wiki._read()
        before, repo = wiki.library, wiki.library.session.repo
        shared = {k: v for k, v in repo.state().items() if k in ("retry_after", "unsynced")}
        with repo.lock():
            repo.git("update-ref", "-d", wikis.MAIN)
        with mock.patch.object(type(repo), "_sync", return_value="fatal: 断られた"), self.assertRaisesRegex(WikiError, "断られた"):
            wiki._read()
        self.assertIs(wiki.library, before)
        self.assertEqual({k: v for k, v in repo.state().items() if k in ("retry_after", "unsynced")}, shared)
        wiki._read()
        self.assertEqual((len(wiki.library.pages), wiki.library.version), (len(before.pages), before.version))

    def test_many_at_once(self) -> None:
        """読み込みの途中に、いくつも聞かれても、同じ中身を返す。"""
        shelf, got = Shelf(), []
        threads = [threading.Thread(target=lambda: got.append(self.ask(shelf, "team-wiki/wiki")["version"])) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(got, [got[0]] * 8)

    def test_record_survives_a_busy_moment(self) -> None:
        """記録を一瞬読めなかっただけで、「記録なし」とみなして、空で上書きしない。"""
        record = process.folder() / "wikis.json"
        places()
        wikis._write(lambda old: {**old, "others": ["https://example.com/a/b.git"]})
        before, real, left = record.read_text(encoding="utf-8"), wikis.read_json, [PermissionError(), PermissionError()]

        def read(path: object) -> object:
            if path == record and left:
                raise WikiError("読めない") from left.pop()
            return real(path)
        with mock.patch.object(wikis, "read_json", read):
            self.assertIn("b", [p.id for p in places()])
        self.assertEqual({**json.loads(before), "ids": 0}, {**json.loads(record.read_text(encoding="utf-8")), "ids": 0})
        record.write_text("{壊れた", encoding="utf-8")
        self.assertEqual([p.id for p in places()], ["team-wiki"])

    def test_ids_do_not_meet(self) -> None:
        """名前を決めている間に、別のプログラムが同じ名前を使っても、2 つの wiki が同じ名前にならない。"""
        record, real = process.folder() / "wikis.json", wikis._write
        record.unlink(missing_ok=True)

        def late(change: object) -> dict:
            real(lambda old: {**old, "others": ["https://example.com/other/team-wiki.git"], "ids": {"example.com/other/team-wiki": "team-wiki"}})
            return real(change)
        with mock.patch.object(wikis, "_write", late):
            ids = [p.id for p in places()]
        self.assertEqual((len(ids), len(set(ids))), (2, 2))
        self.assertEqual([p.id for p in places()], ids)
        with mock.patch.object(wikis, "file_lock", side_effect=Busy()), self.assertRaises(WikiError):
            real(lambda old: old)
        record.unlink()

    def test_ids_stay(self) -> None:
        """同じ名前の wiki が増えても、しおりの指す先は変わらない。"""
        before = {p.url: p.id for p in places()}
        person = json.loads(self.pc.home.joinpath(".llm-wiki.json").read_text(encoding="utf-8"))
        try:
            self.pc.home.joinpath(".llm-wiki.json").write_text(json.dumps({**person, "wikis": ["https://example.com/other/team-wiki.git", *person["wikis"]]}), encoding="utf-8")
            found = {p.url: p.id for p in places()}
            self.assertEqual({k: found[k] for k in before}, before)
            self.assertEqual(found["https://example.com/other/team-wiki.git"], "team-wiki-other")
        finally:
            self.pc.home.joinpath(".llm-wiki.json").write_text(json.dumps(person), encoding="utf-8")


class OutageTest(_Seen):
    """つながらない間や、写しを読めない間のこと。直った後まで、その間の答えを持ち越さない。"""

    def setUp(self) -> None:
        self.wiki = wikis.Wiki(places()[0])
        self.addCleanup(setattr, self.wiki, "_seen", -1e9)  # 裏のスレッドを休ませる
        self.read()  # ほかのテストの書き込みを、先に取り込む
        self.wiki._read()

    def whole(self) -> dict:
        with mock.patch.object(self.wiki, "look"):
            return json.loads(self.wiki.everything())

    def test_lost_copy_comes_back(self) -> None:
        """写しのフォルダが消えても、読めている中身は見せ続ける。戻った後に開いた画面も、「写しています」で止まらない。"""
        before = self.wiki.library
        shutil.rmtree(before.repo.dir, onerror=repo_module._force_remove)
        with mock.patch.object(Repo, "_clone", side_effect=WikiError("つながらない")), self.assertRaises(WikiError):
            self.wiki._read()
        for _ in range(2):
            with mock.patch.object(self.wiki, "look"):
                self.assertEqual((self.wiki.state()["step"], self.wiki.state()["version"]), ("ready", before.version))
            self.wiki._read()
        self.assertTrue(before.repo.exists())

    def test_a_wiki_taken_off_is_not_copied_again(self) -> None:
        before = self.wiki.library
        shutil.rmtree(before.repo.dir, onerror=repo_module._force_remove)
        with mock.patch.object(wikis, "places", return_value=[]), mock.patch.object(Repo, "_clone", side_effect=AssertionError("写しを作り直した")), self.assertRaisesRegex(WikiError, "登録を外して"):
            self.wiki._read()
        self.wiki._read()  # もう一度足せば、読める

    def test_bad_moment_is_not_remembered(self) -> None:
        """先端を読めない一瞬に作った答えを、覚えない。"""
        library, usual = self.wiki.library, Checked().look(self.wiki.library)
        with mock.patch.object(Repo, "tip", return_value=None):
            self.wiki._check(library)
            self.assertEqual(self.whole()["heading"], "")
            with mock.patch.object(Repo, "sync", return_value=None), self.assertRaises(WikiError):
                self.wiki._read()
        self.assertIs(self.wiki.library, library)
        self.assertEqual(self.whole()["heading"], "")
        self.assertEqual(self.wiki._care[1], usual)

    def test_failed_check_is_tried_again(self) -> None:
        """点検が 1 回失敗しても、次に開いたときに、やり直す。"""
        with mock.patch.object(self.wiki, "look"), mock.patch.object(wikis, "AGAIN", 0.2):
            with mock.patch.object(Checked, "look", side_effect=WikiError("時間切れ")):
                self.wiki._check(self.wiki.library)
            self.assertEqual((self.wiki.care()["ready"], self.wiki.care()["failed"]), (True, "時間切れ"), "続けては、試さない")
            time.sleep(0.3)
            self.assertFalse(self.wiki.care()["ready"], "やり直している")
            end = time.monotonic() + 30
            while not (got := self.wiki.care())["ready"] and time.monotonic() < end:
                time.sleep(0.02)
        self.assertNotIn("failed", got)
        self.assertTrue(got["rows"])

    def test_check_without_texts_is_a_failure(self) -> None:
        """読めていたページの中身を読めないまま点検しても、「問題なし」「index.md が無い」という結果にしない。"""
        for lost in (lambda path: True, lambda path: path.endswith("/link-order.md"), lambda path: path.endswith("/index.md")):
            real = Tree.read_many
            with mock.patch.object(Tree, "read_many", lambda tree, paths: {p: t for p, t in real(tree, paths).items() if not lost(p)}):
                self.wiki._check(self.wiki.library)
            self.assertIn("いまは読めません", self.wiki._care[1].get("failed", ""))

    def test_a_page_that_never_arrives(self) -> None:
        """1 ページの取り寄せが時間切れになっても、ほかのページは開ける。"""
        path, real = "wiki/common/build/static-link.md", Repo.git
        lost = self.wiki.library.tree.oids[path].encode()
        self.addCleanup(self.wiki._read)

        def slow(repo: Repo, *args: str, **kwargs) -> repo_module.Done:
            if args == ("cat-file", "--batch") and lost in kwargs["data"]:
                raise repo_module.GitError(args, -1, "180 秒待っても終わらなかった")
            done = real(repo, *args, **kwargs)
            return done._replace(stdout=done.stdout.replace(lost, b"")) if "--batch-all-objects" in args else done

        with mock.patch.object(Repo, "git", slow), mock.patch.object(self.wiki, "library", None):  # 初めて開くとき
            self.wiki._read()
            self.assertEqual([r["path"] for r in self.wiki.library.rows if r["state"] == "away"], ["common/build/static-link"])

    def test_history_of_a_lost_copy(self) -> None:
        """写しを読めないときに、「まだ、だれも書いていない」と言わない。"""
        library, first = self.wiki.library, views.changes(self.wiki.library)[-1]["commit"]
        self.addCleanup(library.repo.ensure_clone)
        shutil.rmtree(library.repo.git_dir, onerror=repo_module._force_remove)
        for args in ({}, {"name": "common/build/static-link"}, {"only": first}):
            with self.subTest(**args), self.assertRaisesRegex(WikiError, "いまは読めません"):
                views.changes(library, **args)

    def test_registering_is_noticed(self) -> None:
        """登録していない wiki を開いた後で登録したら、「登録していない」という注意が消える。"""
        mine, file = setup.load_person(), setup.person_file()
        self.addCleanup(file.write_text, file.read_text(encoding="utf-8"), encoding="utf-8")
        with mock.patch.object(setup, "foreign_url", lambda url: url):
            file.write_text(json.dumps({**mine, "wikis": []}), encoding="utf-8")
            before = self.wiki._marks()
            self.wiki._read()
            self.assertIn("登録していない", self.whole()["heading"])
            file.write_text(json.dumps(mine), encoding="utf-8")
            self.assertNotEqual(self.wiki._marks(), before)
            self.wiki._read()
        self.assertEqual((self.whole()["heading"], self.whole()["registered"]), ("", True))

    def test_check_follows_the_published_text(self) -> None:
        """まだ出していない書き換えがある間に点検しても、出した後に、前の文章の結果を使い回さない。"""
        path, checked = "wiki/common/build/link-order.md", Checked()

        def told() -> bool:
            return any("nowhere" in f["message"] for f in checked.look(library)["findings"])
        library, old = self.read(), self.library.tip
        self.assertTrue(told())
        self.world.seed({path: FILES[path].replace("[無い所](nowhere.md) ", "")})
        self.addCleanup(self.world.seed, {path: FILES[path]})
        library = self.read(library)
        new, library.tip = library.tip, old  # 重ねて読んでいるだけで、公開済みの先端は、まだ前のまま
        with mock.patch.object(Repo, "tip", return_value=old):
            self.assertTrue(told())
        library.tip = new
        self.assertFalse(told())

    def test_page_without_text_is_read_again(self) -> None:
        """中身を取り寄せられなかったページは、つながったところで読み直す。壊れているとも、見直しが要るとも言わない。"""
        paths, real, left = ("wiki/common/build/static-link.md", "wiki/net/tls/broken.md"), Tree.read_many, [1, 1]

        def read(tree: Tree, wanted: object) -> dict[str, str]:
            found = real(tree, wanted)
            if paths[0] in found and left:
                left.pop()
                return {p: text for p, text in found.items() if p not in paths}
            return found
        usual, wiki = self.whole(), wikis.Wiki(places()[0])
        self.addCleanup(setattr, wiki, "_seen", -1e9)
        with mock.patch.object(Tree, "read_many", read):
            wiki._read()
            rows = {r["path"]: r for r in wiki.library.rows}
            self.assertEqual((rows["net/tls/broken"]["state"], rows["net/tls/broken"]["has"], views.page(wiki.library, "net/tls/broken")["fetched"]), ("away", [], False))
            self.assertNotIn("orphan", rows["common/build/link-order"]["has"], "リンク元を、まだ読めていないだけかもしれない")
            self.assertEqual((find.find(wiki.library, wiki.proofs, "bar.lib")["away"], find.match(wiki.library, wiki.proofs, "state:未点検")["paths"], len(find.match(wiki.library, wiki.proofs, "state:取り寄せ待ち")["paths"])), (2, [], 2))
            self.assertNotEqual(wiki.library.version, usual["version"])
            first = wiki.library
            wiki._read()
            self.assertIs(wiki.library, first, "同じものが足りないままなら、差し替えない")
            left.append(1)
            wiki.library = None
            wiki.look()
            end = time.monotonic() + 20
            while (wiki.library is None or wiki.library.version != usual["version"] or wiki._related[0] is not wiki.library or wiki.proofs.left) and time.monotonic() < end:  # 裏の仕事が終わるまで
                time.sleep(0.02)
        self.assertEqual(json.loads(wiki.everything())["rows"], usual["rows"])

    def test_git_settings_are_read_again(self) -> None:
        """取り込めないのを見て、git の設定を直したら、開いたままのサーバーでも取り込める。"""
        repo = self.wiki.library.repo
        repo_module.ssh_env(repo.url, repo.git_dir)
        with mock.patch.object(Repo, "_sync", return_value="fatal: 断られた"):
            self.wiki._fetch()
        self.assertEqual(repo_module.ssh_env.cache_info().currsize, 0)


class WaitingTest(WikiTest):
    """この PC で書いて、まだ公開していないページを、今の wiki に重ねて読めない間のこと。"""

    def setUp(self) -> None:
        super().setUp()
        self.a, self.b = self.world.pc("alice"), self.world.pc("bob")
        self.a.write(evidence(), page())
        self.a.write(evidence("three", title="起動の記録"), page("common/three", title="起動で落ちる", keywords="boot", body="**要点**: 起動。[^three]"))
        stem, three = (self.world.doc(name).get("sources")[0]["id"] for name in ("common/build/foo", "common/three"))
        with mock.patch.object(Repo, "push", return_value="error: 403"):
            self.b.approve(self.b.save(page(base=self.b.base("common/build/foo"), description="bob の説明。", body=None), evidence("two"), page("common/two", title="影がちらつく", keywords="shadow", body="**要点**: 影。[^two]")))
        self.raw = re.findall(r"raw/2026/12/22/two-[0-9a-f]{8}", self.b.wiki("show", "common/two"))[0]
        # 公開済みのページが、まだ公開していないページと根拠を指している
        text = self.world.read("common/three").replace("起動。", "起動。[影](two.md)と[影](two)と[影の記録](/" + self.raw + ".md)を見る。")
        self.world.seed({"wiki/common/three.md": text})
        env = swapped(LLM_WIKI_HOME=str(self.b.home), LLM_WIKI_NOW=NOW)
        env.__enter__()
        self.addCleanup(env.__exit__, None, None, None)
        self.wiki = wikis.Wiki(places()[0])
        self.addCleanup(setattr, self.wiki, "_seen", -1e9)
        config = mock.patch("llm_wiki.session.load_config", return_value=self.config)
        config.start()
        self.addCleanup(config.stop)
        self.fetch()
        self.assertEqual({r["path"]: r["state"] for r in self.wiki.library.rows}["common/two"], "draft")
        self.a.write(page(base=self.a.base("common/build/foo"), body=f"**要点**: alice の文。[^{stem}]"))

    def fetch(self) -> dict[str, dict]:
        self.wiki._read()
        self.wiki._fetch()
        self.wiki._read()
        return {r["path"]: r for r in self.wiki.library.rows}

    def test_one_that_does_not_come_does_not_hold_the_rest(self) -> None:
        """1 件の根拠が時間切れになっても、同時に来た、ほかの求めには、取り寄せて答える。"""
        self.fetch()
        library = self.wiki.library
        foo, three = (self.world.doc(name).get("sources")[0]["resource"][1:-3] for name in ("common/build/foo", "common/three"))
        got = {}
        with self.world.silent(foo) as waits:
            for name in (foo, three):  # サーバーは、1 つの求めに 1 つのスレッドで答える
                asked = threading.Thread(target=lambda: got.update({name: views.evidence(library, [name])[0]["fetched"]}))
                asked.start()
                asked.join()
        self.assertEqual((got, len(waits)), ({foo: False, three: True}, 1))

    def test_it_is_waiting_not_gone(self) -> None:
        with self.world.out_of_reach("common/build/foo"):
            rows, library = self.fetch(), self.wiki.library
            self.assertEqual((rows["common/two"]["state"], rows["common/two"]["has"]), ("away", []))
            self.assertFalse(views.page(library, "common/two")["fetched"])
            self.assertEqual([(e["there"], e["fetched"]) for e in views.evidence(library, [self.raw])], [(True, False)])
            self.assertEqual((views.page(library, "common/three")["broken"], "broken" in rows["common/three"]["has"]), ([], False), "リンクが切れているとは言わない")
            self.assertGreaterEqual(find.find(library, self.wiki.proofs, "shadow")["away"], 1)
            self.assertNotIn("failed", Checked().look(library))
            while self.wiki.proofs.step(library):
                pass
            self.assertIn("common/two", library.heading)
            with mock.patch.object(self.wiki, "look"):  # 裏のスレッドを動かさない。先に取り込みの順番を握られると、下の fetch が、取り込まずに戻る
                self.wiki.near("common/two")
            self.assertEqual([views.source(library, name)["fetched"] for name in ("common/two", "common/three")], [False, True])
            self.assertEqual([name for name, row in rows.items() if row.get("behind")], ["common/build/foo"], "公開済みの、前の文章が見えている")
        rows = self.fetch()
        self.assertEqual((rows["common/two"]["state"], views.page(self.wiki.library, "common/two")["fetched"], self.wiki.library.heading), ("draft", True, ""))
        self.assertFalse([name for name, row in rows.items() if "behind" in row])

    def test_the_turn_is_not_held_for_long(self) -> None:
        """返事が来ない間に取り込んでも、書く順番を握ったまま、何度も時間切れまで待たない。つながれば、また取り寄せる。"""
        with self.world.silent("common/build/foo") as waits:
            self.wiki._fetch()
            self.assertEqual(len(waits), 1)
            self.wiki._fetch()
            self.assertEqual(len(waits), 2)
        self.assertEqual(self.fetch()["common/two"]["state"], "draft")


if __name__ == "__main__":
    unittest.main()
