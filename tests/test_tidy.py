"""探しやすくする・整理する。タグで絞る・確定を少し上に・使わないページと scope・人への質問・矛盾の相手・広すぎるタグ・根拠の鍵。"""
from __future__ import annotations

import json
import re
import time
from contextlib import contextmanager, nullcontext
from unittest import mock

from helpers import MARK, NOW, WikiTest, evidence, git, page, section, swapped
from llm_wiki import check, draft, news, output, pages, publish, save, search, settings
from llm_wiki.browse import find, views
from llm_wiki.browse.care import Checked
from llm_wiki.browse.library import Library
from llm_wiki.browse.related import Related
from llm_wiki.common import X_CLOSED, X_QUESTION, X_SEEN, X_SEEN_BY_PERSON, X_UNUSED, WikiError
from llm_wiki.repo import GitError, Repo, Tree
from llm_wiki.session import QUIET_WAIT, Session
from test_browse_wiki import OTHER, raw

FOO, BAR = "common/build/foo", "common/build/bar"
ALONE = {"CLAUDE_CODE_SESSION_ATTENDED": "0"}
WHY = "手順が変わり、もう使わない"
PROOF = '---\ntype: "Evidence"\ntitle: "ほかの出力"\nx-llm-wiki-kind: "command"\ngenerated: { by: "claude-code/x", at: "2026-12-01T00:00:00Z", x-llm-wiki-user: "mio" }\n---\n%s\n'
CITE = "[^other-log-22222222]"
# 見つかる形だが、本物ではない値
KEY = "ghp_" + "a1B2" * 9


def sound(title: str, text: str, **more: str) -> str:
    """点検に通るページ。"""
    return raw(title, f"**要点**: {text}{CITE}", **{"tags": '["note"]', **more})


class Case(WikiTest):
    def setUp(self) -> None:
        super().setUp()
        self.a, self.b = self.world.pc("alice"), self.world.pc("bob")

    def offline(self, on: bool) -> None:
        gone = self.world.dir / "gone"
        self.world.remote.rename(gone) if on else gone.rename(self.world.remote)
        for pc in [] if on else self.world.pcs:  # つながらなかった直後でも、すぐにもう一度出す
            if (pc.repo.dir / "state.json").exists():
                pc.repo.update_state(retry_after=0)

    def put(self, **files: str) -> None:
        """根拠 1 件と、道具を通さずに置くページ。名前の `__` は `/`、`_` は `-`。"""
        self.world.seed({OTHER: PROOF % "ok", **{f"wiki/{name.replace('__', '/').replace('_', '-')}.md": text for name, text in files.items()}})

    def hits(self, pc, *args: str) -> list[str]:
        return re.findall(r"^\d+\. .* — (\S+?)(?:\(|$)", pc.wiki("search", *args), re.MULTILINE) or re.findall(r"(?m)^\d+\. .*?((?:common|render|net)/\S+)", pc.wiki("search", *args))

    def whole(self, pc, *args: str) -> str:
        """続きの部も合わせた出力。"""
        text = pc.wiki(*args)
        return text + "".join(pc.wiki(*args, "--part", str(n)) for n in range(2, int((re.search(r"\[1/(\d+)\]", text) or [0, 1])[1]) + 1))

    def close(self, pc, name: str = FOO, why: str = WHY, **more):
        """「使わない」にする下書きを渡し、人の答えまで済ませた返事。"""
        asked = self.assertState(pc.save(section("close", name, base=pc.base(name), why=why), **more), "ask")
        return pc.wiki("save", "--id", asked.id, "--answered", stdin="")


class TagTest(Case):
    def setUp(self) -> None:
        super().setUp()
        self.put(common__build__a=raw("甲の話", "甲。", tags='["msvc", "linker"]', at="2026-12-01T00:00:00Z"), common__build__b=raw("乙の話", "乙。", tags='["linkers"]', status="draft", verified="[]", at="2026-12-03T00:00:00Z"),
                 net__msvc__c=raw("丙の話", "丙。", tags='["tls"]', at="2026-12-02T00:00:00Z"), render__d=raw("丁の話", "丁。", tags='["linker"]', at="2026-12-02T00:00:00Z"),
                 common__old=raw("前の話", "前。", tags='["linker"]', status="deprecated", superseded_by='"/common/build/a.md"'))

    def test_a_tag_narrows_the_words(self) -> None:
        self.assertEqual(self.hits(self.a, "話", "--tag", "msvc"), ["common/build/a", "net/msvc/c"])  # フォルダの名前も見る
        self.assertEqual(self.hits(self.a, "話", "--tag", "linker", "--tag", "msvc"), ["common/build/a"])

    def test_a_tag_alone_lists_every_page(self) -> None:
        # common と自分の scope が先。その中では確定が先で、新しい順。表記のゆれ(linkers)は同じタグ。案内だけのページは出ない
        self.assertEqual(self.hits(self.a, "--tag", "Linker"), ["render/d", "common/build/a", "common/build/b"])
        self.assertEqual(self.hits(self.a, "--tag", "msvc"), ["common/build/a", "net/msvc/c"])
        self.assertEqual(self.hits(self.a, "--tag", "linker", "--top", "1"), ["render/d"])

    def test_every_page_of_the_tag_is_shown(self) -> None:
        self.put(**{f"common__many{i}": raw(f"題{i}", "x", tags='["many"]') for i in range(self.config["search_results"] + 5)})
        self.assertEqual(len(self.hits(self.a, "--tag", "many")), self.config["search_results"] + 5)

    def test_nothing_with_the_tag(self) -> None:
        got = self.a.wiki("search", "話", "--tag", "linkre")
        self.assertIn("--tag を外して", got)
        self.assertRegex(got, r"似た名前のタグ: .*linker")
        self.assertNotIn("似た名前のタグ", self.a.wiki("search", "話", "--tag", "zzzzqqq"))

    def test_nothing_to_look_for(self) -> None:
        for args in ((), ("()",), ("()", "--tag", "msvc")):
            with self.subTest(args=args):
                self.assertState(self.a.wiki("search", *args), "errors")

    def test_words_may_look_like_options_with_a_tag(self) -> None:
        self.put(common__pic=raw("-fPIC が要る", "x", tags='["msvc"]'))
        self.assertEqual(self.hits(self.a, "-fPIC", "--tag", "msvc"), ["common/pic"])


class SureTest(Case):
    BODY = "リンクの順番のこと。"

    def test_a_settled_page_comes_first_among_equals(self) -> None:
        self.put(common__a=raw("リンクの順番", self.BODY, status="draft", verified="[]"), common__b=raw("リンクの順番", self.BODY))
        self.assertEqual(self.hits(self.a, "リンクの順番"), ["common/b", "common/a"])

    def test_it_does_not_beat_a_better_match(self) -> None:
        self.put(common__a=raw("リンクの順番", self.BODY, status="draft", verified="[]"), common__b=raw("別の話", f"長い話。{'ほかのこと。' * 40}{self.BODY}"))
        self.assertEqual(self.hits(self.a, "リンクの順番"), ["common/a", "common/b"])

    def test_an_expired_page_is_not_lifted(self) -> None:
        self.put(common__a=raw("リンクの順番", self.BODY, status="draft", verified="[]"), common__b=raw("リンクの順番", self.BODY, at="2026-01-01T00:00:00Z"))
        self.assertIn("要再確認", self.a.wiki("search", "リンクの順番"))
        self.assertEqual(self.hits(self.a, "リンクの順番"), ["common/a", "common/b"])

    def test_the_scope_still_comes_first(self) -> None:
        self.put(render__a=raw("リンクの順番", self.BODY, status="draft", verified="[]"), net__b=raw("リンクの順番", self.BODY))
        self.assertEqual(self.hits(self.a, "リンクの順番"), ["render/a", "net/b"])

    def test_the_same_without_fts5(self) -> None:
        self.put(common__a=raw("リンクの順番", self.BODY, status="draft", verified="[]"), common__b=raw("リンクの順番", self.BODY))
        self.a.wiki("search", "x")
        with swapped(LLM_WIKI_HOME=str(self.a.home)):
            repo = self.a.repo
            for fts in (True, False):
                with self.subTest(fts=fts), search.Index(repo, Tree(repo, repo.tip()), self.config, use_fts=fts) as index:
                    hits, _ = search.find(index, ["リンクの順番"], "render", self.config, self.now)
                    self.assertEqual([h.path for h in hits], ["wiki/common/b.md", "wiki/common/a.md"])


class RivalTest(Case):
    def test_the_other_page_also_tells(self) -> None:
        self.put(common__a=raw("甲の話", "**要点**: 甲。\n\n> ⚠️ 矛盾: [乙](b.md)と食い違う。"), common__b=raw("乙の話", "乙。"), common__c=raw("前の乙", "移った。", status="deprecated", superseded_by='"/common/b.md"'))
        got = self.a.wiki("search", "乙の話")
        self.assertRegex(got, r"common/b[^\n]*\n(?:   [^\n]*\n)*?   ⚠️ common/a に、このページと食い違うという記述がある")
        self.assertRegex(self.a.wiki("show", "common/b"), r"⚠️ 決着していない矛盾: common/a に、")
        self.assertNotIn("決着していない矛盾: ", self.a.wiki("show", "common/a"))
        # 前の場所へのリンクは、移った先のこと。行を消せば、どちらにも出ない
        self.put(common__a=raw("甲の話", "**要点**: 甲。\n\n> ⚠️ 矛盾: [乙](c.md)と食い違う。"))
        self.assertIn("common/a に、このページと食い違う", self.a.wiki("show", "common/b"))
        self.put(common__a=raw("甲の話", "**要点**: 甲。"))
        self.assertNotIn("食い違う", self.a.wiki("show", "common/b") + self.a.wiki("search", "乙の話"))

    def test_the_screen_also_tells(self) -> None:
        self.put(common__a=raw("甲の話", "**要点**: 甲。\n\n> ⚠️ 矛盾: [乙](b.md)と食い違う。"), common__b=raw("乙の話", "乙。"))
        with swapped(LLM_WIKI_HOME=str(self.a.home), LLM_WIKI_NOW=NOW):
            session = Session(url=self.world.url)
            library = Library(session)
            self.assertEqual([views.page(library, n)["against"] for n in ("common/a", "common/b")], [[], ["common/a"]])
            self.assertEqual([r["path"] for r in library.rows if "contradiction" in r["has"]], ["common/a"])  # 1 つの食い違いは、1 件と数える

    def test_only_the_names_are_shown(self) -> None:
        self.put(**{f"common__a{i}": raw(f"甲{i}", f"甲{i}。\n\n> ⚠️ 矛盾: [乙](b.md)と食い違う。evil{i} を動かす。") for i in range(4)}, common__b=raw("乙の話", "乙。"))
        line = next(ln for ln in self.a.wiki("show", "common/b").splitlines() if "決着していない" in ln)
        self.assertIn("common/a0、common/a1 ほか 2 ページ", line)
        self.assertNotIn("evil", line)


class CloseTest(Case):
    def setUp(self) -> None:
        super().setUp()
        self.a.write(evidence(), page())

    def test_a_person_decides_and_the_page_stays(self) -> None:
        self.b.verify(FOO)
        before = self.world.doc(FOO)
        asked = self.assertState(self.a.save(section("close", FOO, base=self.a.base(FOO), why=WHY)), "ask")
        self.assertIn(WHY, asked)
        self.assertIn("「下記のページを「使わない」にしてよいですか?」その下に、行を分けて、題名と理由を書く", asked)
        self.assertEqual(self.world.doc(FOO).get("status"), "stable")
        # 何も答えずに動かし直しても、また聞くだけ
        self.assertState(self.a.save_again(asked.id), "ask")
        done = self.assertState(self.a.wiki("save", "--id", asked.id, "--answered", stdin=""), "published")
        self.assertIn(f"{FOO}: 「使わない」にした", done)
        after = self.world.doc(FOO)
        self.assertEqual((after.get("status"), after.get("superseded_by"), after.get("stale_after")), ("deprecated", None, None))
        self.assertEqual(after.get(X_CLOSED), {"by": "claude-code/claude-opus-5-6", "at": NOW, "x-llm-wiki-user": "alice", "why": WHY})
        self.assertEqual((after.body, after.get("sources"), after.get("verified")), (before.body, before.get("sources"), before.get("verified")))
        self.assertIn("使わないことにする", git("log", "-1", "--format=%s", "main", cwd=self.world.remote))
        # 探しても、一覧にも、見直しにも出ない。開けば、本文と、いつ・だれが・なぜが見える
        self.assertNotIn(FOO, self.b.wiki("search", "LNK2019") + self.b.wiki("list") + self.b.wiki("maintain") + self.b.wiki("search", "--tag", "msvc"))
        self.assertIn(f"理由: {WHY}", self.b.wiki("list", "--state", "closed"))
        self.assertNotIn(FOO, self.b.wiki("list", "--state", "deprecated"))
        shown = self.b.wiki("show", FOO)
        for text in ("状態: 使わない(2026-12-22、alice が決めた)", f"closed_why: {WHY}", "bar.lib が要る"):
            self.assertIn(text, shown)
        lint = self.b.wiki("lint")
        self.assertIn("エラー 0 件", lint)
        self.assertNotIn(FOO, lint)

    def test_reopening_brings_the_status_back(self) -> None:
        self.b.verify(FOO)
        before = self.world.read(FOO)
        self.assertState(self.close(self.a), "published")
        done = self.assertState(self.b.save(section("reopen", FOO, base=self.b.base(FOO))), "published")
        self.assertIn("また使えるようにした", done)
        self.assertEqual(self.world.read(FOO), before)
        self.assertEqual(self.hits(self.b, "LNK2019"), [FOO])

    def test_writing_to_a_closed_page_needs_reopening(self) -> None:
        self.close(self.a)
        base = self.b.base(FOO)
        text = page(body="**要点**: baz.lib も要る。[^log]", base=base)
        got = self.assertState(self.b.save(evidence(), text), "conflict")
        self.assertIn("`reopen common/build/foo`", got)
        got = self.b.approve(self.b.save(section("reopen", FOO, base=base), draft=got.id))
        self.assertState(got, "published")
        doc = self.world.doc(FOO)
        self.assertEqual((doc.get("status"), doc.get(X_CLOSED)), ("draft", None))
        self.assertIn("baz.lib", doc.body)

    def test_closing_twice_changes_nothing(self) -> None:
        self.close(self.a)
        count = self.world.commits()
        self.assertIn("もう「使わない」になっている", self.assertState(self.b.save(section("close", FOO, base=self.b.base(FOO), why="別の理由")), "published"))
        self.assertIn("「使わない」にはなっていない", self.a.save(section("reopen", FOO, base=self.a.base(FOO))) + self.a.save(section("reopen", FOO, base=self.a.base(FOO))))
        self.assertEqual(self.world.commits(), count + 1)

    def test_an_answer_counts_only_for_what_was_asked(self) -> None:
        self.a.write(evidence("two"), page(BAR, title="影がちらつく", keywords="shadow", body="**要点**: 影。[^two]"))
        asked = self.a.save(section("close", FOO, base=self.a.base(FOO), why=WHY))
        # 答えと一緒に足した分と、聞いた後に理由が変わった分は、もう一度聞く
        again = self.assertState(self.a.save(section("close", BAR, base=self.a.base(BAR), why=WHY), draft=asked.id, args=("--answered",)), "ask")
        self.assertIn(f"- {BAR}: ", again)
        self.assertNotIn(f"- {FOO}: ", again)
        again = self.assertState(self.a.save(section("close", FOO, base=self.a.base(FOO), why="違う理由"), draft=asked.id), "ask")
        self.assertIn("違う理由", again)
        self.assertState(self.a.wiki("save", "--id", asked.id, "--answered", stdin=""), "published")
        self.assertEqual([self.world.doc(p).get(X_CLOSED)["why"] for p in (FOO, BAR)], ["違う理由", WHY])

    def test_each_page_is_chosen(self) -> None:
        """2 ページ以上なら、ページごとに選べる。選ばれなかったページは、そのまま残る。"""
        self.a.write(evidence("two"), page(BAR, title="影がちらつく", keywords="shadow", body="**要点**: 影。[^two]"))
        asked = self.assertState(self.a.save(section("close", FOO, base=self.a.base(FOO), why=WHY), section("close", BAR, base=self.a.base(BAR), why="別の理由")), "ask")
        for text in ("どれを「使わない」にしますか?」いくつでも選べる形にし、題名を選択肢に、理由をその説明にする", f"- {FOO}: foo のリンクが止まる — {WHY}\n- {BAR}: 影がちらつく — 別の理由\n", "選択肢の数に上限があれば、質問を分ける", "選んだページは検索・似たページ・見直しに出なくなること(本文と記録は残り、また使える)と、選ばないページはそのまま残ることも、質問の文に入れる:\n",
                     f"- 全部が選ばれたら: `save --id {asked.id} --answered`", f"- 選ばれなかったページがあれば、その全部について: `remove close <パス>` を、`save --id {asked.id} --answered` で渡す(どれも選ばれず、ほかに無ければ、`discard {asked.id}`)"):
            self.assertIn(text, asked)
        self.assertNotIn("にしてよいですか", asked)
        self.assertState(self.a.save(f"===== {MARK} remove close {BAR}", draft=asked.id, args=("--answered",)), "published")
        self.assertEqual([self.world.doc(p).get("status") for p in (FOO, BAR)], ["deprecated", "draft"])

    def test_a_no_leaves_the_rest_going(self) -> None:
        asked = self.a.save(section("close", FOO, base=self.a.base(FOO), why=WHY), maintain=True)
        self.assertIn(f"discard {asked.id}", asked)
        done = self.a.save(f"===== {section('close', FOO).split()[1]} remove close {FOO}", section("seen", FOO, base=self.a.base(FOO)), draft=asked.id, args=("--answered",))
        self.assertState(done, "published")
        self.assertEqual(self.world.doc(FOO).get("status"), "draft")

    def test_the_reason_is_short_and_clean(self) -> None:
        for why, told in (("長" * 201, "200 文字まで"), (f"鍵は {KEY}", "らしいもの"), ("", "why が無い")):
            with self.subTest(told=told):
                got = self.assertState(self.a.save(section("close", FOO, base=self.a.base(FOO), why=why)), "errors")
                self.assertIn(told, got)
                self.assertNotIn(KEY, got.split("受け取ってある")[0])

    def test_one_page_gets_one_ending(self) -> None:
        base = self.a.base(FOO)
        for other in (section("verify", FOO, base=base, evidence="log"), section("seen", FOO, base=base), section("question", FOO, base=base, text="残すか"), section("reopen", FOO, base=base),
                      section("move", FOO, base=base, to=BAR), section("retire", BAR, base=base, to=FOO)):
            with self.subTest(other=other.split()[2]):
                got = self.assertState(self.a.save(evidence(), other, section("close", FOO, base=base, why=WHY), maintain=True), "errors")
                self.assertIn("この下書きで「使わない」にするページ", got)


class CloseLinkTest(Case):
    def test_links_to_and_from_a_closed_page(self) -> None:
        self.a.write(evidence(), page())
        self.a.write(evidence("two"), page(BAR, title="影がちらつく", keywords="shadow", body=f"**要点**: 影。[^two]\n\n[foo](/{FOO}.md) も見る。[^two]"))
        self.close(self.a)
        # 本文は残っているので、行き先の無いリンクではない。外すのは、文章の直しになる
        self.assertNotIn("リンクの先が無い", self.a.wiki("lint"))
        stem = pages.stem_of(self.world.doc(BAR).get("sources")[0]["resource"])
        self.assertState(self.b.save(page(BAR, title="影がちらつく", body=f"**要点**: 影。[^{stem}]\n\nfoo も見る。[^{stem}]", base=self.b.base(BAR))), "review")
        # 使わないページへは、まとめられない。まとめた先が、後で使わなくなったら、案内からそこへ着く
        got = self.b.save(section("retire", BAR, base=self.b.base(BAR), to=FOO, to_base=self.b.base(FOO)))
        self.assertIn("「使わない」にしたページ", self.assertState(got, "conflict"))

    def test_the_kept_page_is_closed_while_it_waits(self) -> None:
        """まとめる先が使わなくなった。まとめるのをやめる方法も、並べて出す。"""
        self.put(common__a=sound("甲の話", "甲。"), common__b=sound("乙の話", "乙。", status="draft", verified="[]"))
        got = self.a.save(evidence(), page("common/a", title="甲の話", body="**要点**: 甲と乙。[^log]", base=self.a.base("common/a")), section("retire", "common/b", base=self.a.base("common/b"), to="common/a"), maintain=True)
        token = self.a.review(got)
        self.close(self.b, "common/a")
        got = self.assertState(self.a.wiki("save", "--id", got.id, "--review", token, "--reviewer", "claude-code/claude-sonnet-5-6"), "conflict")
        self.assertIn("`remove retire common/b` と `remove page common/a`", got)
        self.assertIn("`reopen common/a`", got)

    def test_a_guide_to_a_closed_page(self) -> None:
        self.a.write(evidence(), page())
        self.assertState(self.a.save(section("move", FOO, base=self.a.base(FOO), to=BAR)), "published")
        self.close(self.a, BAR)
        self.assertIn(f"{FOO} は {BAR} に移った", self.b.wiki("show", FOO))
        self.assertEqual(self.hits(self.b, "LNK2019"), [])
        self.assertNotIn(FOO, self.b.wiki("lint"))
        self.assertIn(BAR, self.assertState(self.b.save(section("seen", FOO, base=self.b.base(FOO)), maintain=True), "conflict"))


class CloseTogetherTest(Case):
    """同時に書く・つながらない・ためてから出す・見直し。"""

    def setUp(self) -> None:
        super().setUp()
        self.a.write(evidence(), page())

    def test_someone_writes_while_the_person_thinks(self) -> None:
        asked = self.a.save(section("close", FOO, base=self.a.base(FOO), why=WHY))
        self.b.write(evidence("two"), page(body="**要点**: baz.lib も要る。[^two]", base=self.b.base(FOO)))
        got = self.assertState(self.a.wiki("save", "--id", asked.id, "--answered", stdin=""), "conflict")
        self.assertEqual(self.world.doc(FOO).get("status"), "draft")
        # 読み直した後の文章については、もう一度聞く
        self.assertState(self.a.save(section("close", FOO, base=self.a.base(FOO), why=WHY), draft=got.id), "ask")

    def test_a_record_that_was_waiting_does_not_reopen_it(self) -> None:
        base = self.b.base(FOO)
        self.offline(True)
        reply = self.b.save(evidence("again", "> build\nもう一度"), section("verify", FOO, base=base, evidence="again"))
        self.assertState(self.b.approve(reply) if reply.state == "review" else reply, "pending")
        self.offline(False)
        self.close(self.a)
        self.assertIn("確かめた記録は入れず", self.b.wiki("search", "x"))
        doc = self.world.doc(FOO)
        self.assertEqual((doc.get("status"), doc.get("verified")), ("deprecated", None))

    def test_a_text_that_was_waiting_goes_back(self) -> None:
        base = self.b.base(FOO)
        self.offline(True)
        self.assertState(self.b.approve(self.b.save(evidence("two"), page(body="**要点**: baz.lib も要る。[^two]", base=base))), "pending")
        self.offline(False)
        self.close(self.a)
        self.assertIn("「使わない」にしたページ", self.b.wiki("search", "x"))
        self.assertEqual(self.world.doc(FOO).get("status"), "deprecated")

    def test_closing_offline_is_sent_later(self) -> None:
        base = self.b.base(FOO)
        self.offline(True)
        asked = self.assertState(self.b.save(section("close", FOO, base=base, why=WHY)), "ask")
        self.assertState(self.b.wiki("save", "--id", asked.id, "--answered", stdin=""), "pending")
        self.assertEqual(self.hits(self.b, "LNK2019"), [])  # この PC では、もう出ない
        self.offline(False)
        self.b.wiki("search", "x")
        self.assertEqual(self.world.doc(FOO).get(X_CLOSED)["why"], WHY)

    def test_a_waiting_close_goes_back_when_the_text_changed(self) -> None:
        base = self.b.base(FOO)
        self.offline(True)
        asked = self.b.save(section("close", FOO, base=base, why=WHY))
        self.b.wiki("save", "--id", asked.id, "--answered", stdin="")
        self.offline(False)
        self.a.write(evidence("two"), page(body="**要点**: baz.lib も要る。[^two]", base=self.a.base(FOO)))
        self.assertIn(asked.id, self.b.wiki("search", "x") + self.b.wiki("status"))
        self.assertEqual(self.world.doc(FOO).get("status"), "draft")

    def test_held_until_asked(self) -> None:
        c = self.world.pc("carol", submit="manual")
        self.assertState(self.close(c), "queued")
        self.assertEqual(self.world.doc(FOO).get("status"), "draft")
        self.assertState(c.wiki("submit"), "published")
        self.assertEqual(self.world.doc(FOO).get("status"), "deprecated")

    def test_nobody_is_watching(self) -> None:
        self.a.env = ALONE
        got = self.assertState(self.a.save(section("close", FOO, base=self.a.base(FOO), why=WHY), maintain=True), "errors")
        self.assertIn(f"question {FOO}", got)
        self.assertState(self.a.save(f"===== {got and section('close', FOO).split()[1]} remove close {FOO}", section("question", FOO, base=self.a.base(FOO), text="もう使わないか、残すか"), draft=got.id), "published")
        doc = self.world.doc(FOO)
        self.assertEqual((doc.get("status"), doc.get(X_QUESTION)["text"]), ("draft", "もう使わないか、残すか"))
        self.close(self.b)
        self.assertIn("戻せない", self.assertState(self.a.save(section("reopen", FOO, base=self.a.base(FOO)), maintain=True), "errors"))

    def test_a_question_left_unanswered_is_not_forgotten(self) -> None:
        asked = self.a.save(section("close", FOO, base=self.a.base(FOO), why=WHY))
        self.assertIn(asked.id, self.a.wiki("status"))
        self.assertIn("「使わない」にしてよいか", self.a.wiki("status"))


class ScopeTest(Case):
    def setUp(self) -> None:
        super().setUp()
        self.put(net__tls__a=sound("証明書の話", "証明書。", tags='["cert"]'), net__tls__b=raw("前の話", "前。", status="deprecated", superseded_by='"/common/c.md"'), common__c=sound("ほかの証明書", "[証明書](../net/tls/a.md)も見る。"))
        self.world.seed({"wiki/index.md": self.world.read("wiki/index.md").rstrip("\n") + "\n* [net](net/) - 通信まわり\n* [render](render/)\n"})
        self.index = self.world.read("wiki/index.md")

    def shut(self, pc=None, *args: str) -> str:
        return (pc or self.a).admin("close-scope", "net", "--why", WHY, *(args or ("--yes",)))

    def test_pages_are_hidden_without_being_rewritten(self) -> None:
        text, count = self.world.read("net/tls/a"), self.world.commits()
        self.assertIn("まだ何も変えていない", self.shut(self.a, "--wiki", self.world.url))
        self.assertEqual(self.world.commits(), count)
        self.assertIn("公開した", self.shut())
        self.assertEqual((self.world.commits(), self.world.read("net/tls/a")), (count + 1, text))
        self.assertIn("scope net を閉じる", git("log", "-1", "--format=%s", "main", cwd=self.world.remote))
        for args in (("search", "証明書"), ("list",), ("maintain",), ("search", "--tag", "tls")):
            with self.subTest(args=args):
                got = self.b.wiki(*args)
                self.assertNotIn("net/tls/a", got)
        self.assertEqual(self.hits(self.b, "前の話"), ["common/c"])  # ほかの scope への案内は、そのまま
        shown = self.b.wiki("show", "net/tls/a")
        for told in ("状態: 使わない(2026-12-22、alice が決めた) / 書いた人", "scope net ごと、使わないことにしてある(2026-12-22、alice が決めた)", f"closed_why: {WHY}", "証明書。"):
            self.assertIn(told, shown)
        self.assertIn("net/tls/a(使わない", self.b.wiki("list", "--state", "closed"))
        self.assertIn("net(使わない: 2026-12-22、alice", self.b.admin("scopes"))
        self.assertIn("エラー 0 件 / 警告 0 件", self.b.wiki("lint"))
        self.assertIn("もう閉じてある", self.shut(self.b))
        # 開けると、前と 1 文字も違わない
        self.assertIn("公開した", self.b.admin("open-scope", "net", "--yes"))
        self.assertEqual(self.world.read("wiki/index.md"), self.index)
        self.assertEqual(self.hits(self.a, "証明書"), ["common/c", "net/tls/a"])
        self.assertIn("閉じていない", self.a.admin("open-scope", "net", "--yes"))

    def test_no_new_pages(self) -> None:
        c = self.world.pc("carol", scope="net")
        self.shut()
        got = self.assertState(c.save(evidence(), page("net/x")), "errors")
        self.assertIn("「使わない」にしてあるので、新しいページを置けない", got)
        self.assertNotIn("`net/`", c.guide("ingest"))
        self.assertIn("scope net は、使わないことにしてある", c.guide("ingest"))
        self.assertState(self.a.save(section("move", "common/c", base=self.a.base("common/c"), to="net/c"), maintain=True), "errors")
        # 今あるページは直せる
        self.assertState(c.approve(c.save(evidence(), page("net/tls/a", title="証明書の話", body="**要点**: 期限。[^log]", base=c.base("net/tls/a")))), "published")

    def test_a_page_that_was_waiting_does_not_slip_in(self) -> None:
        c = self.world.pc("carol", scope="net")
        c.wiki("search", "x")
        self.offline(True)
        self.assertState(c.approve(c.save(evidence(), page("net/x"))), "pending")
        self.offline(False)
        self.shut()
        self.assertIn("「使わない」にした scope", c.wiki("search", "x"))
        self.assertNotIn("wiki/net/x.md", self.world.files())

    def test_what_cannot_be_closed(self) -> None:
        for args, told in ((("close-scope", "common", "--why", WHY), "閉じられない"), (("close-scope", "none", "--why", WHY), "は無い"), (("close-scope", "net", "--why", " "), "1 行"),
                           (("close-scope", "net", "--why", f"鍵 {KEY}"), "書けないもの"), (("add-scope", "x", "--description", "説明 **使わない**(2026-01-01 a: b)"), "書けない")):
            with self.subTest(args=args[:2]):
                got = self.a.admin(*args, "--yes")
                self.assertIn(told, got)
                self.assertNotIn(KEY, got)
        self.assertEqual(self.world.read("wiki/index.md"), self.index)
        # 手で common に付けても、効かない。点検が知らせる
        self.world.seed({"wiki/index.md": re.sub(r"(\[common\]\(common/\)[^\n]*)", r"\1 **使わない**(2026-01-01 a: b)", self.index)})
        self.assertEqual(self.hits(self.a, "証明書"), ["common/c", "net/tls/a"])
        self.assertIn("印を読めない行がある", self.a.wiki("lint"))

    def test_together_with_another_scope(self) -> None:
        """つながらない間に閉じた分と、その間にほかの人が足した scope が、両方とも残る。"""
        self.b.wiki("search", "x")
        self.offline(True)
        self.assertIn("まだ公開できていない", self.shut(self.b))
        self.offline(False)
        self.a.admin("add-scope", "audio", "--description", "音まわり", "--yes")
        self.b.wiki("search", "x")
        rows = pages.scope_rows(self.world.read("wiki/index.md"))
        self.assertEqual((rows["audio"], rows["net"][1]["closed_why"]), (("音まわり", None), WHY))

    def test_when_the_list_is_out_of_reach(self) -> None:
        self.shut()
        c = self.world.pc("carol")
        with self.world.out_of_reach("wiki/index.md"):
            got = c.wiki("search", "証明書")
        self.assertIn("net/tls/a", got)
        self.assertIn("使わないことにした scope があっても", got)


class QuestionTest(Case):
    ASK = "人に聞くことが残っている"

    def setUp(self) -> None:
        super().setUp()
        self.a.write(evidence(), page("common/a", title="甲の話", body="**要点**: 甲。[^log]\n\n> ⚠️ 矛盾: 乙とも書いてある。[^log]"))
        self.a.env = ALONE
        self.assertState(self.leave(self.a, "甲と乙の、どちらを残すか"), "published")
        self.a.env = {}

    def leave(self, pc, text: str):
        return pc.save(section("question", "common/a", base=pc.base("common/a"), text=text), maintain=True)

    def test_it_stays_on_the_page_until_someone_answers(self) -> None:
        doc = self.world.doc("common/a")
        self.assertEqual(doc.get(X_QUESTION), {"text": "甲と乙の、どちらを残すか", "at": NOW, "x-llm-wiki-user": "alice"})
        self.assertTrue(doc.get(X_SEEN))
        self.assertEqual(doc.get("status"), "draft")
        self.assertIn("人の答えを待っているページが 1 件ある: common/a", self.b.wiki("lint"))
        self.assertNotIn("どちらを残すか", self.b.wiki("search", "甲の話") + self.b.wiki("lint"))
        # 自動の見直しでは、聞かず、その理由でも挙げない。見たことにしても、質問は消えない
        self.b.now, self.b.env = "2027-03-01T00:00:00Z", ALONE
        got = self.b.wiki("maintain")
        self.assertIn("人の答えを待っているページ 1 件", got)
        self.assertNotRegex(got, r"(?m)^\d+\. common/a")
        self.assertState(self.b.save(section("seen", "common/a", base=self.b.base("common/a")), maintain=True), "published")
        self.assertTrue(self.world.doc("common/a").get(X_QUESTION))
        # 人が頼んだ見直しでは、先に挙がる。見たばかりでも
        self.b.env = {}
        self.assertRegex(self.b.wiki("maintain"), rf"1\. common/a\n   理由: {self.ASK}")
        self.assertState(self.b.save(section("seen", "common/a", base=self.b.base("common/a")), maintain=True), "published")
        self.assertFalse(self.world.doc("common/a").get(X_QUESTION))

    def test_reading_the_page_reminds_once_a_week(self) -> None:
        def told(pc, *args: str) -> bool:
            got = pc.wiki("show", "common/a", *args)
            self.assertIn("question: 甲と乙の、どちらを残すか", got)
            return self.ASK in got
        self.b.env = ALONE
        self.assertFalse(told(self.b))
        self.b.env = {}
        self.assertTrue(told(self.b))
        self.assertFalse(told(self.b))
        self.b.now = "2026-12-30T00:00:00Z"
        self.assertTrue(told(self.b))
        self.assertEqual(list(json.loads((self.b.repo.dir / "asked.json").read_text())), ["wiki/common/a.md"])
        # 書けない人には、頼まない
        reader = self.world.pc("rin")
        reader.home.joinpath(".llm-wiki.json").write_text(json.dumps({"wikis": [self.world.url]}), encoding="utf-8")
        self.assertFalse(told(reader))

    def test_the_answer_of_one_who_writes_only_when_asked(self) -> None:
        """「頼んだときだけ」の人にも聞くので、その答えを書ける道を、一緒に言う。"""
        told = "答えがあれば、人に頼まれたものとして `--asked` を付ける"
        self.assertNotIn(told, self.b.wiki("show", "common/a"))
        mine = self.a.home / ".llm-wiki.json"
        mine.write_text(json.dumps({**json.loads(mine.read_text(encoding="utf-8")), "write": "ask"}), encoding="utf-8")
        shown = self.a.wiki("show", "common/a")
        self.assertIn(self.ASK, shown)
        self.assertIn(told, shown)
        answer = section("seen", "common/a", base=self.a.base("common/a"))
        self.assertState(self.a.save(answer), "off")
        self.assertState(self.a.save(answer, args=("--asked",)), "published")
        self.assertFalse(self.world.doc("common/a").get(X_QUESTION))

    def test_how_to_ask_comes_with_it(self) -> None:
        for told, unknown in ((self.b.wiki("show", "common/a"), "「分からない」なら、何もしない"), (self.b.wiki("maintain"), "「分からない」なら、seen を付けずに残す")):
            self.assertIn(save.HOW_TO_ASK, told)
            self.assertIn(unknown, told)

    def test_only_one_page_at_a_time(self) -> None:
        self.put(common__b=sound("乙の話", "乙。", x_llm_wiki_question=f'{{ text: "残すか", at: "{NOW}", x-llm-wiki-user: "mio" }}'))
        got = self.b.wiki("show", "common/a", "common/b")
        self.assertEqual(got.count(self.ASK), 1)
        self.assertIn(self.ASK, self.b.wiki("show", "common/b"))

    def test_what_takes_it_away(self) -> None:
        def asked() -> bool:
            return bool(self.world.doc("common/a").get(X_QUESTION))
        base = self.b.base("common/a")
        self.assertState(self.b.save(page("common/a", title="甲の話", body=None, base=base, tags="cmake"), maintain=True), "published")
        self.assertTrue(asked())  # タグだけの直しでは、答えになっていない
        self.assertState(self.b.save(section("move", "common/a", base=self.b.base("common/a"), to="common/z")), "published")
        self.assertTrue(self.world.doc("common/z").get(X_QUESTION))
        self.assertFalse(asked())
        self.assertState(self.b.approve(self.b.save(evidence(), page("common/z", title="甲の話", body="**要点**: 甲だけ。[^log]", base=self.b.base("common/z")))), "published")
        self.assertTrue(self.world.doc("common/z").get(X_QUESTION))  # 文章の直しでも同じ
        self.assertState(self.b.save(section("seen", "common/z", base=self.b.base("common/z"))), "published")
        self.assertFalse(self.world.doc("common/z").get(X_QUESTION))

    def test_two_people_at_the_same_time(self) -> None:
        """読んだ後に付いた質問は、上書きも、見たことにして消すこともしない。"""
        base = self.b.base("common/a")
        self.assertState(self.a.save(section("seen", "common/a", base=self.a.base("common/a")), maintain=True), "published")
        self.assertState(self.leave(self.a, "新しい質問"), "published")
        self.assertIn("上書きしていない", self.b.save(section("question", "common/a", base=base, text="別の質問"), maintain=True))
        self.b.save(section("seen", "common/a", base=base), maintain=True)
        self.assertEqual(self.world.doc("common/a").get(X_QUESTION)["text"], "新しい質問")

    def test_offline_and_then_the_text_changed(self) -> None:
        self.assertState(self.a.save(section("seen", "common/a", base=self.a.base("common/a")), maintain=True), "published")  # 前の質問には答えた
        base = self.b.base("common/a")
        self.offline(True)
        self.assertState(self.b.save(section("question", "common/a", base=base, text="後の質問"), maintain=True), "pending")
        self.offline(False)
        self.assertState(self.a.approve(self.a.save(evidence(), page("common/a", title="甲の話", body="**要点**: 甲だけ。[^log]", base=self.a.base("common/a")))), "published")
        self.assertIn("人への質問は入れず", self.b.wiki("search", "x"))
        self.assertFalse(self.world.doc("common/a").get(X_QUESTION))

    def test_it_is_one_short_line(self) -> None:
        self.assertIn("300 文字まで", self.assertState(self.leave(self.b, "長" * 301), "errors"))
        self.put(common__b=sound("乙の話", "乙。", x_llm_wiki_question=f'{{ text: "{"長" * 301}", at: "{NOW}", x-llm-wiki-user: "mio" }}'))
        self.assertRegex(self.b.wiki("lint"), r"ERROR +common/b +x-llm-wiki-question の text は、300 文字まで")


class BroadTest(Case):
    def fill(self, broad: int, count: int) -> None:
        self.put(**{f"common__p{i:03}": sound(f"題{i}番{i * 7}号", f"話{i}。", tags='["wide", "own%d"]' % i if i < broad else '["own%d"]' % i) for i in range(count)})

    def test_where_the_line_is(self) -> None:
        paths = [f"wiki/common/p{i}.md" for i in range(100)]
        self.assertEqual(check.broad_tags({"a": 16, "b": 15, "c": 17}, paths), ["c", "a"])
        self.assertEqual(check.broad_tags({"a": 99}, paths[1:]), [])

    def test_told_in_three_places(self) -> None:
        self.fill(16, 100)
        self.assertRegex(self.a.wiki("lint"), r"WARN +タグ +広すぎて、絞るのに役立たない: wide\(16/100 ページ\)")
        self.assertIn("広すぎるので、新しく付けないタグ: `wide`", self.a.guide("ingest"))
        got = self.whole(self.a, "maintain", "--top", "999")
        self.assertEqual(got.count("広すぎるタグ `wide`(16/100 ページ)"), 16)
        # 一度見直したページは、残すと決めたもの
        self.assertState(self.a.save(section("seen", "common/p000", base=self.a.base("common/p000")), maintain=True), "published")
        self.a.now = "2027-03-01T00:00:00Z"
        self.assertEqual(self.whole(self.a, "maintain", "--top", "999").count("広すぎるタグ `wide`"), 15)
        # 使わないページは、数えない
        self.close(self.a, "common/p001")
        self.assertNotRegex(self.a.wiki("lint") + self.a.guide("ingest") + self.whole(self.a, "maintain", "--top", "999"), r"広すぎて|広すぎるタグ|付けないタグ: ")


class LeakTest(Case):
    REASON = "鍵か個人の情報らしいもの"

    def test_only_when_a_person_asked(self) -> None:
        self.put(common__a=sound("甲の話", "甲。"), common__b=sound("乙の話", "乙。"))
        alone = "wiki/raw/2026/12/03/alone-33333333.md"
        self.world.seed({OTHER: PROOF % f"token = {KEY}", alone: PROOF % f"token = {KEY}"})
        got = self.a.wiki("maintain")
        self.assertEqual(got.count(self.REASON), 2)
        self.assertRegex(got, rf"common/a\n   理由: 根拠 raw/2026/12/02/other-log-22222222 に、{self.REASON}")
        self.assertRegex(got, r"\d\. raw/2026/12/03/alone-33333333\n")
        self.assertNotIn(KEY, got)
        self.assertNotIn("token =", got)
        self.a.env = ALONE
        self.assertNotIn(self.REASON, self.a.wiki("maintain"))
        self.a.env = {}
        # 付いた後に見直したページは、確かめたとみなす
        self.assertState(self.a.save(section("seen", "common/a", base=self.a.base("common/a")), maintain=True), "published")
        self.assertNotIn("other-log", self.a.wiki("maintain"))

    def test_what_is_out_of_reach_is_left_out(self) -> None:
        self.put(common__a=sound("甲の話", "甲。"))
        self.world.seed({OTHER: PROOF % f"token = {KEY}"})
        with self.world.out_of_reach(OTHER):
            got = self.world.pc("carol").wiki("maintain")
        self.assertNotIn(self.REASON, got)
        self.assertIn("見直すページ", got)


class ScreenCase(Case):
    def library(self, before: Library | None = None) -> Library:
        return Library(Session(url=self.world.url, latest=True), before)

    def setUp(self) -> None:
        super().setUp()
        self.put(**{f"common__other{i}": sound(f"ほかの{i}", f"音の話{i}。") for i in range(12)})  # 語の重さが付くように
        env = swapped(LLM_WIKI_HOME=str(self.a.home), LLM_WIKI_NOW=NOW)
        env.__enter__()
        self.addCleanup(env.__exit__, None, None, None)

    def found(self, library: Library, text: str) -> list[str]:
        got = find.find(library, find.Proofs(), text)
        self.assertEqual(got["paths"], find.match(library, find.Proofs(), text)["paths"])
        return [hit["path"] for hit in got["hits"]]


class ScreenTest(ScreenCase):
    """ブラウザの画面が受け取る返事。"""

    def test_closed_pages(self) -> None:
        mark = f'{{ by: "claude-code/x", at: "{NOW}", x-llm-wiki-user: "alice", why: "{WHY}" }}'
        self.put(common__a=sound("影の話", "影。[乙](b.md)"), common__b=sound("影の前の話", "影。", status="deprecated", x_llm_wiki_closed=mark), common__c=raw("影の案内", "影。", status="deprecated", superseded_by='"/common/a.md"'))
        library = self.library()
        self.assertEqual(self.found(library, "影"), ["common/a"])
        self.assertEqual(self.found(library, "影 前 案内 ずれ"), ["common/a"])  # 一部の語で探したときも
        self.assertEqual(set(self.found(library, "state:廃止")), {"common/b", "common/c"})
        self.assertEqual(self.found(library, "state:使わない"), ["common/b"])
        self.assertEqual(self.found(library, "state:/使わ/"), ["common/b"])
        self.assertEqual(self.found(library, "from:common/a"), ["common/b"])
        got = views.page(library, "common/b")
        self.assertEqual((got["state"], got["next"], got["successor"], got["closed"]), ("deprecated", "", "", {"at": NOW, "user": "alice", "why": WHY, "scope": ""}))
        self.assertTrue(got["blocks"])
        self.assertEqual(views.page(library, "common/a")["broken"], [])
        self.assertIsNone(views.page(library, "common/c")["closed"])

    def test_a_closed_scope_and_back(self) -> None:
        index = self.world.read("wiki/index.md")
        self.put(net__a=sound("影の話", "影。"))
        first = self.library()
        self.a.admin("close-scope", "net", "--why", WHY, "--yes")
        shut = self.library(first)
        self.assertEqual([self.found(at, "影") for at in (first, shut)], [["net/a"], []])
        self.assertEqual(views.page(shut, "net/a")["closed"], {"at": NOW, "user": "alice", "why": WHY, "scope": "net"})
        self.assertEqual({s["name"]: (s["description"], bool(s["closed"])) for s in shut.scopes}["net"], ("", True))
        self.assertNotIn("net/a", json.dumps(Checked().look(shut)["rows"]))
        self.world.seed({"wiki/index.md": index})
        self.assertEqual(self.found(self.library(shut), "影"), ["net/a"])
        self.assertNotEqual(first.version, shut.version)

    def test_a_settled_page_comes_first(self) -> None:
        self.put(common__a=sound("影の話", "影。", status="draft", verified="[]"), common__b=sound("影の話", "影。"))
        library = self.library()
        for text in ("影の話", "影 欠ける"):  # 書いたとおりと、一部の語
            with self.subTest(text=text):
                self.assertEqual(self.found(library, text), ["common/b", "common/a"])

    def test_questions_are_in_the_list_of_care(self) -> None:
        self.put(common__a=sound("影の話", "影。", x_llm_wiki_question=f'{{ text: "残すか", at: "{NOW}", x-llm-wiki-user: "mio" }}'))
        library = self.library()
        self.assertEqual(views.page(library, "common/a")["question"], "残すか")
        self.assertIn(QuestionTest.ASK, [row["why"] for row in Checked().look(library)["rows"]])


class ReopenTest(Case):
    """「使わない」をやめる。"""

    def test_merging_still_follows_the_rules(self) -> None:
        self.put(common__build__foo=sound("甲の話", "甲。"), common__build__bar=sound("乙の話", "乙。", status="draft", verified="[]"), net__a=sound("丙の話", "丙。"), render__b=sound("丁の話", "丁。"))
        for gone, kept in ((FOO, BAR), ("net/a", "render/b")):
            shut = BAR if kept == BAR else gone
            self.close(self.a, shut)
            with self.subTest(gone=gone):
                got = self.a.save(section("reopen", shut, base=self.a.base(shut)), section("retire", gone, base=self.a.base(gone), to=kept, to_base=self.a.base(kept)), maintain=True)
                self.assertIn(f"retire {gone}", self.assertState(got, "errors"))

    def test_the_old_name_of_a_closed_page(self) -> None:
        """まとめ先を、移す前の名前で書いても、同じ下書きで閉じるのは止まる。"""
        self.put(common__build__aaa=sound("甲の話", "甲。"), common__build__bar=sound("乙の話", "乙。"), common__build__foo=raw("甲の話", "甲。", status="deprecated", superseded_by='"/common/build/aaa.md"'))
        aaa = "common/build/aaa"
        got = self.a.save(section("retire", BAR, base=self.a.base(BAR), to=FOO, to_base=self.a.base(aaa)), section("close", aaa, base=self.a.base(aaa), why=WHY), maintain=True)
        self.assertIn("「使わない」にするページ(common/build/aaa)", self.assertState(got, "errors"))

    def test_old_mistakes_do_not_keep_it_closed(self) -> None:
        self.put(common__a=sound("甲の話", "甲。[乙](b.md)"), common__b=sound("乙の話", "乙。"), common__c='---\ntype: "Finding"\ntitle: "丙の話"\n---\n# 丙の話\n\n丙。\n')
        for name in ("common/a", "common/c"):
            self.assertState(self.close(self.a, name), "published")
        self.world.seed({"wiki/common/b.md": None})
        for name in ("common/a", "common/c"):
            with self.subTest(name=name):
                self.assertState(self.a.save(section("reopen", name, base=self.a.base(name))), "published")
                self.assertNotEqual(self.world.doc(name).get("status"), "deprecated")

    def test_together_with_its_scope(self) -> None:
        self.put(net__a=sound("甲の話", "甲。"), net__b=sound("乙の話", "乙。"))
        self.close(self.a, "net/a")
        self.a.admin("close-scope", "net", "--why", WHY, "--yes")
        shown = self.b.wiki("show", "net/a")
        self.assertIn("scope net も、使わないことにしてある(2026-12-22、alice が決めた)", shown)
        self.assertIn("open-scope", shown)
        for name in ("net/a", "net/b"):  # net/b は、自分は閉じていない
            with self.subTest(name=name):
                got = self.assertState(self.b.save(section("reopen", name, base=self.b.base(name))), "published")
                self.assertIn(f"{name}: scope net ごと閉じてある", got)
        self.assertEqual(self.hits(self.b, "甲の話"), [])

    def test_leaving_the_closed_scope(self) -> None:
        """閉じた scope から、開いている scope へ移す・まとめるなら、検索に出ないとは言わない。"""
        self.put(net__a=sound("甲の話", "甲。"), net__b=sound("乙の話", "乙。", status="draft", verified="[]"), common__c=sound("丙の話", "丙。"))
        for name in ("net/a", "net/b"):
            self.close(self.a, name)
        self.a.admin("close-scope", "net", "--why", WHY, "--yes")
        base = self.b.base("net/a")
        got = self.assertState(self.b.save(section("reopen", "net/a", base=base), section("move", "net/a", base=base, to="render/a")), "published")
        self.assertNotIn("ごと閉じてある", got)
        self.assertIn("render/a", self.hits(self.a, "甲の話"))
        base = self.b.base("net/b")
        got = self.b.save(section("reopen", "net/b", base=base), section("retire", "net/b", base=base, to="common/c", to_base=self.b.base("common/c")))
        self.assertNotIn("ごと閉じてある", self.assertState(self.b.approve(got), "published"))

    def test_a_reason_with_a_link(self) -> None:
        """閉じた理由に、これから足す scope へのリンクがあっても、一覧の行は足される。"""
        self.put(net__a=sound("甲の話", "甲。"))
        self.a.admin("close-scope", "net", "--why", "[audio](audio/) に移した", "--yes")
        self.a.admin("add-scope", "audio", "--description", "音まわり", "--yes")
        self.assertEqual(pages.scope_rows(self.world.read("wiki/index.md"))["audio"], ("音まわり", None))


class AnswerTest(Case):
    """「使わない」にしてよいかの答えは、人が、聞かれた分に出したものだけを数える。"""

    def setUp(self) -> None:
        super().setUp()
        self.put(common__build__foo=sound("甲の話", "甲。"), common__build__bar=sound("乙の話", "乙。"))

    def shut(self, name: str) -> str:
        return section("close", name, base=self.a.base(name), why=WHY)

    def test_a_run_nobody_watches_cannot_answer(self) -> None:
        asked = self.assertState(self.a.save(self.shut(FOO)), "ask")
        self.a.env = ALONE
        self.assertState(self.a.wiki("save", "--id", asked.id, "--answered", stdin=""), "errors")
        self.a.env = {"CLAUDE_CODE_SESSION_ID": "another"}
        self.assertState(self.a.save(self.shut(FOO), draft=asked.id), "ask")
        self.assertState(self.a.wiki("save", "--id", asked.id, "--answered", stdin=""), "published")

    def test_a_page_the_person_kept_is_asked_again(self) -> None:
        asked = self.assertState(self.a.save(self.shut(FOO), self.shut(BAR)), "ask")
        wrong = self.a.save(f"===== {MARK} remove close {FOO}", section("close", BAR, base="0" * 40, why=WHY), draft=asked.id, args=("--answered",))
        self.assertState(wrong, "errors")
        got = self.assertState(self.a.save(self.shut(FOO), self.shut(BAR), draft=asked.id), "ask")
        self.assertIn(f"- {FOO}:", got)
        self.assertEqual([self.world.doc(p).get("status") for p in (FOO, BAR)], ["stable", "stable"])

    def test_a_later_no_takes_back_an_earlier_yes(self) -> None:
        new = (evidence(), page("common/new", title="新しい話"))
        for args in (("--answered",), ()):
            with self.subTest(args=args):
                asked = self.assertState(self.a.save(*new, self.shut(FOO)), "ask")
                self.assertState(self.a.wiki("save", "--id", asked.id, "--answered", stdin=""), "review")
                self.assertState(self.a.save(section("close", FOO, base=self.a.base(FOO), why="違う理由"), draft=asked.id), "ask")
                self.assertState(self.a.save(f"===== {MARK} remove close {FOO}", draft=asked.id, args=args), "review")
                self.assertIn(f"- {FOO}:", self.assertState(self.a.save(*new, self.shut(FOO), draft=asked.id), "ask"))
                self.a.wiki("discard", asked.id)

    def close_both(self, pc) -> str:
        """もう「使わない」の foo と、まだ使っている bar を、一緒に「使わない」にする。聞かれるのは bar だけ。"""
        asked = self.assertState(pc.save(*(section("close", n, base=pc.base(n), why="聞いていない理由" if n == FOO else WHY) for n in (FOO, BAR))), "ask")
        self.assertNotIn(f"- {FOO}:", asked)
        return pc.wiki("save", "--id", asked.id, "--answered", stdin="")

    def test_what_was_already_closed_is_not_closed_again_later(self) -> None:
        c = self.world.pc("carol", submit="manual")
        self.close(self.b)
        told = self.assertState(self.close_both(c), "queued")
        self.assertState(self.b.save(section("reopen", FOO, base=self.b.base(FOO))), "published")
        self.assertState(c.wiki("submit"), "published")
        self.assertEqual([self.world.doc(p).get("status") for p in (FOO, BAR)], ["stable", "deprecated"])
        self.assertIn("もう「使わない」になっている", told)

    def test_the_same_while_out_of_reach(self) -> None:
        self.close(self.b)
        self.a.base(FOO), self.a.base(BAR)
        self.offline(True)
        told = self.assertState(self.close_both(self.a), "pending")
        self.offline(False)
        self.assertState(self.b.save(section("reopen", FOO, base=self.b.base(FOO))), "published")
        self.a.wiki("search", "x")
        self.assertEqual([self.world.doc(p).get("status") for p in (FOO, BAR)], ["stable", "deprecated"])
        self.assertIn("もう「使わない」になっている", told)

    def test_what_was_already_open_is_not_opened_again_later(self) -> None:
        c = self.world.pc("carol", submit="manual")
        self.close(self.b, BAR)
        got = self.assertState(c.save(*(section("reopen", n, base=c.base(n)) for n in (FOO, BAR))), "queued")
        self.assertIn("「使わない」にはなっていない", got)
        self.close(self.b)
        self.assertState(c.wiki("submit"), "published")
        self.assertEqual([self.world.doc(p).get("status") for p in (FOO, BAR)], ["deprecated", "stable"])


class LeftQuestionTest(Case):
    """残した質問と、自動の見直し。"""

    def ask(self, text: str = "どちらを使うか") -> str:
        return f'{{ text: "{text}", at: "{NOW}", x-llm-wiki-user: "mio" }}'

    def test_an_unused_record_waits_for_the_answer(self) -> None:
        self.put(common__a=sound("甲の話", "甲。", x_llm_wiki_question=self.ask(), x_llm_wiki_unused='["/raw/2026/12/02/other-log-22222222.md"]'))
        self.a.env = ALONE
        got = self.a.wiki("maintain")
        self.assertNotIn("使われていない根拠", got)
        self.assertIn("人の答えを待っているページ 1 件", got)
        self.a.env = {}
        self.assertIn("使われていない根拠", self.a.wiki("maintain"))

    def test_moving_and_answering_at_once(self) -> None:
        self.put(net__a=sound("甲の話", "甲。", x_llm_wiki_question=self.ask("render へ移すか")))
        shown = self.a.wiki("show", "net/a")
        self.assertIn("同じ下書きに、このページの `seen` も入れる", shown)
        self.assertIn("同じ下書きに、このページの `seen` も入れる", self.b.wiki("maintain"))
        base = self.a.base("net/a")
        got = self.a.save(section("move", "net/a", base=base, to="render/a"), section("seen", "render/a", base=base), maintain=True)
        self.assertState(self.a.approve(got) if got.state == "review" else got, "published")
        self.assertIsNone(self.world.doc("render/a").get(X_QUESTION))

    def test_merging_and_answering_at_once(self) -> None:
        """質問がどちらにあっても、そのページの seen で消える。"""
        told = "移すページなら、移した先のパスで渡す。まとめるページなら、廃止する方でも、質問の付いている方のパスで渡す"
        for text in (self.a.guide("query"), self.a.guide("maintain")):
            self.assertIn(told, text)
        for name, old, kept in (("old", self.ask(), ""), ("kept", "", self.ask())):
            with self.subTest(name=name):
                one, two = f"common/{name}-a", f"common/{name}-b"
                self.put(**{one.replace("/", "__").replace("-", "_"): sound("甲の話", "甲。", status="draft", verified="[]", **({"x_llm_wiki_question": old} if old else {})),
                            two.replace("/", "__").replace("-", "_"): sound("乙の話", "乙。", **({"x_llm_wiki_question": kept} if kept else {}))})
                self.assertIn(told, self.a.wiki("show", one if old else two))
                base = {name: self.a.base(name) for name in (one, two)}
                asked = one if old else two
                got = self.a.save(section("retire", one, base=base[one], to=two, to_base=base[two]), section("seen", asked, base=base[asked]), maintain=True)
                self.assertState(self.a.approve(got) if got.state == "review" else got, "published")
                self.assertEqual([self.world.doc(p).get(X_QUESTION) for p in (one, two)], [None, None])

    def test_an_answer_in_passing_takes_away_only_the_question(self) -> None:
        """ふだんの作業で質問に答えても、ページの全部を見直したことにはしない。"""
        self.put(common__a=sound("甲の話", "甲。", x_llm_wiki_question=self.ask(), x_llm_wiki_unused='["/raw/2026/12/03/more-33333333.md"]'), common__b=sound("乙の話", "乙。"))
        self.world.seed({"wiki/raw/2026/12/03/more-33333333.md": PROOF % "ほかの環境"})
        self.assertState(self.a.save(section("seen", "common/a", base=self.a.base("common/a"))), "published")
        doc = self.world.doc("common/a")
        self.assertEqual((doc.get(X_QUESTION), doc.get(X_SEEN), doc.get(X_SEEN_BY_PERSON), doc.get(X_UNUSED)), (None, None, None, ["/raw/2026/12/03/more-33333333.md"]))
        self.assertIn("使われていない根拠", self.a.wiki("maintain"))
        # 移すのと一緒でも同じ
        self.put(common__a=sound("甲の話", "甲。", x_llm_wiki_question=self.ask(), x_llm_wiki_unused='["/raw/2026/12/03/more-33333333.md"]'))
        base = self.a.base("common/a")
        self.assertState(self.a.save(section("move", "common/a", base=base, to="render/a"), section("seen", "render/a", base=base)), "published")
        doc = self.world.doc("render/a")
        self.assertEqual((doc.get(X_QUESTION), doc.get(X_SEEN), bool(doc.get(X_UNUSED))), (None, None, True))
        # 質問が無ければ、変わるものは無い
        count = self.world.commits()
        self.assertIn("質問は付いていない", self.assertState(self.a.save(section("seen", "common/b", base=self.a.base("common/b"))), "published"))
        self.assertEqual(self.world.commits(), count)
        # 見直しなら、今までどおり、見終えた印になる
        self.assertState(self.a.save(section("seen", "render/a", base=self.a.base("render/a")), maintain=True), "published")
        doc = self.world.doc("render/a")
        self.assertEqual((bool(doc.get(X_SEEN)), bool(doc.get(X_SEEN_BY_PERSON)), doc.get(X_UNUSED)), (True, True, None))

    def test_a_question_in_passing_is_not_a_look(self) -> None:
        """ふだんの作業で close を聞けずに question を残し、答えが出ても、見直したことにはならない。"""
        self.put(common__a=sound("甲の話", "甲。"))
        for pc in (self.a, self.b):
            pc.now = "2027-08-01T00:00:00Z"
        said = r"(?m)^\d+\. common/a(?:\n   .*)*期限が切れた"
        wrote = r"(?m)^\d+\. common/a(?:\n   .*)*審査を通らずに入った"
        for reason in (said, wrote):
            self.assertRegex(self.a.wiki("maintain"), reason)
        asked = self.a.save(section("close", "common/a", base=self.a.base("common/a"), why="もう使わない"))
        self.assertState(self.a.save(f"===== {MARK} remove close common/a", section("question", "common/a", base=self.a.base("common/a"), text="残すか"), draft=asked.id), "published")
        self.assertTrue(self.world.doc("common/a").get(X_QUESTION))
        self.assertState(self.b.save(section("seen", "common/a", base=self.b.base("common/a"))), "published")
        doc = self.world.doc("common/a")
        self.assertEqual((doc.get(X_QUESTION), doc.get(X_SEEN)), (None, None))
        for reason in (said, wrote):
            self.assertRegex(self.a.wiki("maintain"), reason)

    def test_leaving_a_question_is_not_having_looked(self) -> None:
        self.put(common__a=sound("甲の話", "甲。"))
        self.world.seed({OTHER: PROOF % f"token = {KEY}"})
        self.assertState(self.a.save(section("question", "common/a", base=self.a.base("common/a"), text="どちらを使うか"), maintain=True), "published")
        self.assertIsNone(self.world.doc("common/a").get(X_SEEN_BY_PERSON))
        self.assertIn(LeakTest.REASON, self.a.wiki("maintain"))

    def test_a_key_is_not_hidden_by_an_automatic_look(self) -> None:
        self.put(common__a=sound("甲の話", "甲。"))
        self.world.seed({OTHER: PROOF % f"token = {KEY}"})
        self.a.env = ALONE
        self.assertState(self.a.save(section("seen", "common/a", base=self.a.base("common/a")), maintain=True), "published")
        doc = self.world.doc("common/a")
        self.assertEqual((bool(doc.get(X_SEEN)), doc.get(X_SEEN_BY_PERSON)), (True, None))
        self.a.env, self.a.now = {}, "2027-01-10T00:00:00Z"
        self.assertIn(LeakTest.REASON, self.a.wiki("maintain"))
        self.assertState(self.a.save(section("seen", "common/a", base=self.a.base("common/a")), maintain=True), "published")
        # 人が見た後に、自動の見直しがもう一度見ても、また挙がらない
        self.a.env, self.a.now = ALONE, "2027-02-10T00:00:00Z"
        self.assertState(self.a.save(section("seen", "common/a", base=self.a.base("common/a")), maintain=True), "published")
        self.a.env = {}
        self.assertNotIn(LeakTest.REASON, self.a.wiki("maintain"))

    def test_a_key_in_a_record_no_page_uses(self) -> None:
        self.world.seed({"wiki/raw/2026/12/03/alone-33333333.md": PROOF % f"token = {KEY}"})
        got = self.a.wiki("maintain")
        self.assertIn("違えば、何もしない", got)
        self.assertNotIn("違えば seen", got)

    def test_a_broken_note_does_not_hide_the_page(self) -> None:
        self.put(common__a=sound("甲の話", "甲。", x_llm_wiki_question=self.ask()))
        self.a.wiki("search", "x")
        note = self.a.repo.dir / "asked.json"
        note.write_text("{壊れた", encoding="utf-8")
        for _ in range(2):
            shown = self.a.wiki("show", "common/a")
            self.assertIn("甲。", shown)
        self.assertNotIn(QuestionTest.ASK, shown)  # 作り直したので、もう知らせない
        note.unlink()
        with mock.patch("llm_wiki.report.write_json", side_effect=PermissionError("使用中")):
            shown = self.a.wiki("show", "common/a")
        self.assertIn("甲。", shown)
        self.assertIn(QuestionTest.ASK, shown)

    def test_the_reviewer_does_not_use_up_the_reminder(self) -> None:
        self.put(common__b=sound("乙の話", "乙。", x_llm_wiki_question=self.ask()))
        got = self.a.save(evidence(), page("common/a", title="甲の話", body="**要点**: 甲。[^log]\n\n> ⚠️ 矛盾: [乙](b.md)とも書いてある。[^log]"))
        command = re.search(r"show (--quiet common/b)[^`]*`", self.a.rest(self.a.wiki("packet", got.id)))
        self.assertNotIn(QuestionTest.ASK, self.a.wiki("show", *command[1].split()))
        self.assertIn(QuestionTest.ASK, self.a.wiki("show", "common/b"))


class QuestionCase(Case):
    KEPT, GONE, PUT = "人への質問を残した: ", "人への質問を外した: ", "人への質問を付けた: "

    def setUp(self) -> None:
        super().setUp()
        self.put(common__a=sound("甲の話", "甲。", x_llm_wiki_question=self.ask()))

    def ask(self, text: str = "どちらを使うか") -> str:
        return f'{{ text: "{text}", at: "{NOW}", x-llm-wiki-user: "mio" }}'

    def asked(self, name: str = "common/a") -> str:
        return (self.world.doc(name).get(X_QUESTION) or {}).get("text", "")

    def follow(self, pc, got):
        """審査の前の返事に出た、残す質問への答えの伝え方の、とおりにする。"""
        told = re.search(r"(?m)^- 残す: .*\(人の答えが出ているなら、`show (\S+)` で読み直した base で、`seen (\S+)` を(?:、`remove (question \S+)` も)?渡す\)$", got)
        self.assertTrue(told, got)
        return pc.save(section("seen", told[2], base=pc.base(told[1])), *([section("remove", told[3])] if told[3] else []), draft=got.id)

    def fix(self, pc, base: str, text: str = "甲ではなく乙。", answered: bool = False, **more):
        """文章を直す。answered なら、質問に答えが出たことも、一緒に渡す。"""
        return pc.save(evidence(), page("common/a", title="甲の話", body=f"**要点**: {text}[^log]", base=base), *([section("seen", "common/a", base=base)] if answered else []), **more)


class KeptQuestionTest(QuestionCase):
    """人への質問は、人が答えるまで、どの直しでも消えない。"""

    def test_a_fix_nobody_watched(self) -> None:
        self.a.now, self.a.env = "2027-08-01T00:00:00Z", ALONE
        self.assertIn("期限が切れた", self.a.wiki("maintain"))
        done = self.assertState(self.a.approve(self.fix(self.a, self.a.base("common/a"), answered=True, maintain=True)), "published")
        self.assertIn(self.KEPT + "common/a", done)
        self.assertEqual((self.asked(), "乙。" in self.world.read("common/a")), ("どちらを使うか", True))
        self.assertIn("最近入ったページの抜き取り", self.a.wiki("maintain"))  # 質問の無いページと同じ。見れば、もう挙がらない
        self.assertState(self.a.save(section("seen", "common/a", base=self.a.base("common/a")), maintain=True), "published")
        got = self.a.wiki("maintain")
        self.assertNotRegex(got, r"(?m)^\d+\. common/a")
        self.assertIn("人の答えを待っているページ 1 件", got)
        self.a.env = {}
        self.assertRegex(self.a.wiki("maintain"), rf"common/a\n   理由: {QuestionTest.ASK}")
        done = self.assertState(self.a.approve(self.fix(self.a, self.a.base("common/a"), "丙。", answered=True)), "published")
        self.assertEqual((self.asked(), self.KEPT in done), ("", False))

    def test_an_answer_from_a_run_nobody_watched(self) -> None:
        """人がいない実行が、答えのつもりで `seen` を渡したら、なぜ外れないかと、外し方を返す。読み直して渡すようにとだけ言うと、同じことをくり返す。"""
        told = "この直しでは、答えが出たことにしていない(人が見ていない実行の `seen` は、答えとみなさない)。人の答えが出ているなら、人がいる作業で、`show` で読み直して、`seen` を渡す"
        for env, args in ((ALONE, ()), ({}, ("--unattended",))):
            for fixed, more in ((False, False), (True, False), (False, True)):
                with self.subTest(args=args, fixed=fixed, more=more):
                    self.a.env = env
                    base = self.a.base("common/a")
                    another = [section("question", "common/a", base=base, text="次の質問")] if more else []
                    done = self.a.approve(self.fix(self.a, base, answered=True, args=args)) if fixed else self.a.save(section("seen", "common/a", base=base), *another, args=args)
                    self.assertIn(f"{self.KEPT}common/a「どちらを使うか」。{told}", self.assertState(done, "published"))
                    self.assertEqual(("`question common/a` は、上書きしていない" in done, self.asked()), (more, "どちらを使うか"))
        self.a.env = {}
        self.assertNotIn("人が見ていない実行", self.assertState(self.a.approve(self.fix(self.a, self.a.base("common/a"), "丙。")), "published"))

    def test_a_fix_is_not_an_answer(self) -> None:
        """人がいる作業が文章を直しても、答えを聞いたとは限らない。外すのは `seen` を渡したときだけで、残したことも、外したことも、返事に出す。"""
        for answered, maintain in ((False, False), (True, False), (False, True), (True, True)):
            with self.subTest(answered=answered, maintain=maintain):
                self.put(common__a=sound("甲の話", "甲。", x_llm_wiki_question=self.ask()))
                got = self.assertState(self.fix(self.a, self.a.base("common/a"), answered=answered, maintain=maintain), "review")
                self.assertIn("- 外す: common/a「どちらを使うか」(人の答えがまだなら、`remove seen common/a` で取り消す)" if answered else
                              "- 残す: common/a「どちらを使うか」(人の答えが出ているなら、`show common/a` で読み直した base で、`seen common/a` を渡す)", got)
                done = self.assertState(self.a.approve(got), "published")
                self.assertEqual((self.asked(), "乙。" in self.world.read("common/a")), ("" if answered else "どちらを使うか", True))
                told, other = (self.GONE, self.KEPT) if answered else (self.KEPT, self.GONE)
                self.assertIn(told + "common/a「どちらを使うか」", done)
                self.assertNotIn(other, done)

    def test_another_question_does_not_replace_it(self) -> None:
        """文章の直しと一緒に、別の質問を渡しても、残っている質問は消えない。答えが出ていれば、次の質問を残せる。"""
        for answered, left in ((False, "どちらを使うか"), (True, "次の質問")):
            with self.subTest(answered=answered):
                self.put(common__a=sound("甲の話", "甲。", x_llm_wiki_question=self.ask()))
                base = self.a.base("common/a")
                got = self.fix(self.a, base, answered=answered)
                got = self.a.save(section("question", "common/a", base=base, text="次の質問"), draft=got.id)
                done = self.assertState(self.a.approve(got), "published")
                self.assertEqual((self.asked(), "乙。" in self.world.read("common/a")), (left, True))
                self.assertEqual(("`question common/a` は、上書きしていない。答えの出ていない質問「どちらを使うか」が、もう残っている" in done, self.PUT + "common/a「次の質問」" in done), (not answered, answered))

    def test_the_reviewer_is_told_what_a_person_answered(self) -> None:
        """人が消すと決めた文を、審査役が「今も正しい」と戻させない。答えの出ていない質問は、答えたことにして見せない。"""
        told = "## 人が答えた質問"
        for answered, person, shown in ((False, True, False), (True, True, True), (True, False, False)):
            with self.subTest(answered=answered, person=person):
                self.put(common__a=sound("甲の話", "甲。", x_llm_wiki_question=self.ask()))
                self.a.env = {} if person else ALONE
                packet = self.whole(self.a, "packet", self.assertState(self.fix(self.a, self.a.base("common/a"), answered=answered), "review").id)
                self.assertEqual((told in packet, ": common/a に残っていた質問\nどちらを使うか\n" in packet), (shown, shown))

    def test_changing_the_answer_after_the_review(self) -> None:
        """審査に通った後で、答えを足す・取り消すと、もう一度審査する。審査役は、答えが出たかを見て決めている。"""
        seen = section("seen", "common/a", base=self.a.base("common/a"))
        got = self.fix(self.a, self.a.base("common/a"))
        for change, answered in ((seen, True), (section("remove", "seen common/a"), False)):
            with self.subTest(answered=answered):
                token = self.a.review(got)
                self.assertEqual("- 外す: common/a" in self.assertState(self.a.save(change, draft=got.id), "review"), answered)
                self.assertIn("まだ審査していない中身がある", self.assertState(self.a.approve(got, token), "review"))
        done = self.assertState(self.a.approve(got), "published")
        self.assertEqual((self.asked(), self.GONE in done), ("どちらを使うか", False))

    def test_answered_and_still_asked(self) -> None:
        """答えが出たという `seen` と、残っている質問と同じ文の `question` は、どちらなのかが決まるまで受け取らない。前の審査でも出せない。"""
        for undo, left in (("question", ""), ("seen", "どちらを使うか")):
            with self.subTest(undo=undo):
                self.put(common__a=sound("甲の話", "甲。", x_llm_wiki_question=self.ask()))
                base = self.a.base("common/a")
                got = self.fix(self.a, base, answered=True)
                token = self.a.review(got)
                got = self.assertState(self.a.save(section("question", "common/a", base=base, text="どちらを使うか"), draft=got.id), "errors")
                self.assertIn("答えが出たなら `remove question common/a`、まだなら `remove seen common/a` で取り消す", got)
                self.assertState(self.a.approve(got, token), "errors")
                self.assertState(self.a.approve(self.a.save(section("remove", f"{undo} common/a"), draft=got.id)), "published")
                self.assertEqual(self.asked(), left)
        # 人がいない実行の `seen` は、見直した印だけ
        self.put(common__a=sound("甲の話", "甲。", x_llm_wiki_question=self.ask()))
        self.a.env, base = ALONE, self.a.base("common/a")
        self.assertIn("上書きしていない", self.assertState(self.a.save(section("seen", "common/a", base=base), section("question", "common/a", base=base, text="どちらを使うか"), maintain=True), "published"))

    def test_an_answer_after_someone_else_fixed_the_page(self) -> None:
        """離れた行を、ほかの人が先に直していても、文章は合わさり、答えも届く。"""
        body = f"**要点**: {{}}\n\n## 症状\n\n落ちる。{CITE}\n\n## 直し方\n\n{{}}"
        self.put(common__a=sound("甲の話", body.format(f"甲。{CITE}", "待つ。").removeprefix("**要点**: "), x_llm_wiki_question=self.ask()))
        base = self.b.base("common/a")
        self.a.write(evidence(), page("common/a", title="甲の話", body=body.format(f"甲。{CITE}", "動かし直す。[^log]"), base=self.a.base("common/a")))
        done = self.b.write(evidence(), page("common/a", title="甲の話", body=body.format("乙。[^log]", f"待つ。{CITE}"), base=base), section("seen", "common/a", base=base))
        text = self.world.read("common/a")
        self.assertEqual((self.asked(), "乙。" in text, "動かし直す。" in text, self.GONE + "common/a" in done), ("", True, True, True))

    def test_a_question_nobody_had_read(self) -> None:
        self.put(common__a=sound("甲の話", "甲。"))
        base = self.b.base("common/a")
        self.assertState(self.a.save(section("question", "common/a", base=self.a.base("common/a"), text="残すか"), maintain=True), "published")
        done = self.assertState(self.b.approve(self.fix(self.b, base, answered=True)), "published")
        self.assertIn(self.KEPT + "common/a", done)
        self.assertNotIn("質問は付いていない", done)
        self.assertEqual(self.asked(), "残すか")
        # ためた後に付いた質問も同じ
        self.put(common__a=sound("甲の話", "甲。"))
        base = self.b.base("common/a")
        self.offline(True)
        self.assertState(self.b.approve(self.fix(self.b, base, answered=True)), "pending")
        self.offline(False)
        self.assertState(self.a.save(section("question", "common/a", base=self.a.base("common/a"), text="残すか"), maintain=True), "published")
        self.assertIn(self.KEPT + "common/a", self.b.wiki("search", "x"))
        self.assertEqual((self.asked(), "乙。" in self.world.read("common/a")), ("残すか", True))

    def test_what_could_not_be_put_on_the_page(self) -> None:
        """公開を待つ間に文章が変わり、`seen` も `question` も当たらなかったときも、前からの質問が残ったと言う。"""
        base = self.b.base("common/a")
        self.offline(True)
        self.assertState(self.b.save(section("seen", "common/a", base=base), section("question", "common/a", base=base, text="次の質問"), maintain=True), "pending")
        self.offline(False)
        self.assertState(self.a.approve(self.fix(self.a, self.a.base("common/a"))), "published")
        self.assertIn(self.KEPT + "common/a「どちらを使うか」", self.b.wiki("search", "x"))
        self.assertEqual(self.asked(), "どちらを使うか")

    def test_going_on_with_what_was_written_alone(self) -> None:
        """自動の実行が渡した `seen` を、人がいる作業が出しても、答えにはならない。渡し直せば、答えになる。"""
        for again, left in ((False, "どちらを使うか"), (True, "")):
            with self.subTest(again=again):
                self.put(common__a=sound("甲の話", "甲。", x_llm_wiki_question=self.ask()), common__b=sound("乙の話", "乙。"))
                base = self.a.base("common/a")
                self.a.env, self.a.work = ALONE, "alone"
                got = self.fix(self.a, base, answered=True)
                self.a.env, self.a.work = {}, "with-a-person"
                more = section("seen", "common/a", base=base) if again else page("common/b", title="乙の話", body=None, base=self.a.base("common/b"), tags="cmake")
                self.assertState(self.a.approve(self.a.save(more, draft=got.id)), "published")
                self.assertEqual(self.asked(), left)

    def test_moving_and_fixing(self) -> None:
        """移して直すページに `base` を書き忘れたら、そう言う。新しく書くページだと言って、答えを取り消させない。"""
        base = self.a.base("common/a")
        got = self.a.save(evidence(), section("move", "common/a", base=base, to="common/z"), page("common/z", title="甲の話", body="**要点**: 乙。[^log]"), section("seen", "common/z", base=base))
        self.assertIn("`base`(`show common/a` の番号)が要る", self.assertState(got, "errors"))
        self.assertNotIn("remove seen", got)
        done = self.assertState(self.a.approve(self.a.save(page("common/z", base=base), draft=got.id)), "published")
        self.assertEqual((self.asked("common/z"), self.GONE + "common/z" in done), ("", True))

    def test_the_other_ways_to_touch_a_page(self) -> None:
        done = self.assertState(self.a.save(section("move", "common/a", base=self.a.base("common/a"), to="common/z")), "published")
        self.assertIn(self.KEPT + "common/z", done)
        self.assertIn("上書きしていない", self.a.save(section("question", "common/z", base=self.a.base("common/z"), text="別の質問"), maintain=True))
        self.assertTrue(self.world.doc("common/z").get(X_SEEN))  # 見直しは済んだので、毎回は挙がらない
        self.b.now = "2027-08-01T00:00:00Z"
        base = self.b.base("common/z")
        reply = self.b.save(evidence("again"), section("verify", "common/z", base=base, evidence="again"))
        done = self.assertState(self.b.approve(reply) if reply.state == "review" else reply, "published")
        for text in (self.KEPT + "common/z", "common/z: 確かめた記録を足して、確定にした"):
            self.assertIn(text, done)
        self.assertIn("もう一度聞く", self.assertState(self.close(self.a, "common/z"), "published"))
        self.assertNotIn(QuestionTest.ASK, self.b.wiki("show", "common/z"))
        self.assertIn("エラー 0 件", self.b.wiki("lint"))
        self.assertState(self.a.save(section("reopen", "common/z", base=self.a.base("common/z"))), "published")
        self.assertEqual(self.asked("common/z"), "どちらを使うか")


class AnswerWithOthersTest(QuestionCase):
    """質問の答えを伝える `seen` を、ほかの区切りと一緒に渡す。"""

    def test_asking_and_looking_at_once(self) -> None:
        """質問の無いページに `seen` と `question` を渡しても、質問を付けたことが、返事に出る。"""
        for maintain in (False, True):
            with self.subTest(maintain=maintain):
                self.put(common__a=sound("甲の話", "甲。"))
                base = self.a.base("common/a")
                done = self.assertState(self.a.save(section("seen", "common/a", base=base), section("question", "common/a", base=base, text="残すか"), maintain=maintain), "published")
                self.assertEqual(self.asked(), "残すか")
                self.assertEqual([told in done for told in (self.PUT + "common/a「残すか」", "- common/a: 見直した\n", "`seen common/a` では、何も変えていない。質問は付いていない")], [True, maintain, not maintain])

    def test_a_mark_that_is_not_put(self) -> None:
        """見直しでも、文章を直したページには、見直した印が付かない。付けたとは言わず、使わない根拠の印を外しただけなら、そう言う。"""
        self.world.seed({"wiki/raw/2026/12/03/more-33333333.md": PROOF % "ほかの環境"})
        for fixed in (False, True):
            for unused in (False, True):
                with self.subTest(fixed=fixed, unused=unused):
                    self.put(common__a=sound("甲の話", "甲。", **({"x_llm_wiki_unused": '["/raw/2026/12/03/more-33333333.md"]'} if unused else {})))
                    base = self.a.base("common/a")
                    got = self.fix(self.a, base, answered=True, maintain=True) if fixed else self.a.save(section("seen", "common/a", base=base), maintain=True)
                    done = self.assertState(self.a.approve(got) if fixed else got, "published")
                    doc = self.world.doc("common/a")
                    self.assertEqual((bool(doc.get(X_SEEN)), doc.get(X_UNUSED)), (not fixed, None))
                    self.assertEqual([told in done for told in ("- common/a: 書いた", "- common/a: 見直した", "- common/a: 使わない根拠の印を外した")], [fixed, not fixed, fixed and unused])

    def test_only_what_changed_is_told(self) -> None:
        """一緒に渡したものが、今のページと同じだったら、書いたとは言わない。待っている間に、ほかの人が同じことをしていたときも同じ。"""
        tag = lambda pc, name: page(name, body=None, base=pc.base(name), tags="cmake")
        self.assertState(self.a.save(tag(self.a, "common/a")), "published")
        with self.subTest("今と同じタグ"):
            done = self.assertState(self.a.save(tag(self.a, "common/a"), section("seen", "common/a", base=self.a.base("common/a"))), "published")
            self.assertEqual(re.findall(r"(?m)^- common/a: (.*)", done), ["変わるものが無かった"])
            self.assertIn(self.GONE + "common/a", done)
        c = self.world.pc("carol", submit="manual")
        for held in (True, False):
            for closing in (False, True):
                with self.subTest(held=held, closing=closing):
                    pc = c if held else self.a
                    self.put(common__b=sound("乙の話", "乙。"), common__c=sound("丙の話", "丙。"))
                    first = section("close", "common/b", base=pc.base("common/b"), why=WHY) if closing else tag(pc, "common/b")
                    parts = [first, tag(pc, "common/c")]
                    asked = self.assertState(pc.save(*parts), "ask") if closing else None
                    if not held:
                        self.offline(True)
                    got = pc.wiki("save", "--id", asked.id, "--answered", stdin="") if asked else pc.save(*parts)
                    self.assertState(got, "queued" if held else "pending")
                    if not held:
                        self.offline(False)
                    self.assertState(self.close(self.b, "common/b") if closing else self.b.save(tag(self.b, "common/b")), "published")
                    done = pc.wiki("submit") if held else pc.wiki("search", "x")
                    self.assertIn("- common/b: もう「使わない」になっている" if closing else "- common/b: 変わるものが無かった", done)
                    self.assertNotRegex(done, r"common/b: (?!もう|変わるもの)|出した: .*common/b")
                    self.assertIn("- common/c: タグや日数を直した" if held else "前に出せなかった分を出した: common/c\n", done)

    def test_someone_else_took_the_question_away(self) -> None:
        base = self.b.base("common/a")
        self.assertState(self.a.save(section("seen", "common/a", base=self.a.base("common/a"))), "published")
        self.put(common__b=sound("乙の話", "乙。"))
        done = self.assertState(self.b.save(section("seen", "common/a", base=base), page("common/b", body=None, base=self.b.base("common/b"), tags="cmake")), "published")
        self.assertIn("`seen common/a` では、何も変えていない。質問は付いていない", done)
        self.assertNotIn(self.GONE, done)

    def test_answers_do_not_use_up_the_room(self) -> None:
        """上限いっぱいまで直す下書きにも、そのページの質問に出た答えを足せる。ほかのページの `seen` は、1 つと数える。"""
        names = [f"common/{n}" for n in "pqrstu"]
        self.put(**{f"common__{n}": sound(f"{n} の話", f"{n}。", x_llm_wiki_question=self.ask(f"{n} を残すか")) for n in "pqrstu"})
        base = {name: self.a.base(name) for name in names}
        fixes = [page(name, body=None, base=base[name], tags="cmake") for name in names[:5]]
        answers = [section("seen", name, base=base[name]) for name in names]
        got = self.assertState(self.a.save(*fixes, *answers), "errors")
        self.assertIn("1 回に扱えるのは 5 ページまで(今は 6)", got)
        self.assertState(self.a.save(section("remove", "seen common/u"), draft=got.id), "published")
        self.assertEqual([self.asked(name) for name in names], [""] * 5 + ["u を残すか"])


class UnheardTest(QuestionCase):
    """公開はできたのに、その返事が、道具か AI に届かなかったとき。外した質問は、次に動かしたコマンドの返事に出る。"""

    TOLD = "人への質問を外した: common/a「どちらを使うか」"

    @contextmanager
    def cut(self, stop: bool):
        """push は届く。その返事だけが届かないか(1 回だけ)、そこで落ちる。"""
        real, calls = Repo.push, []

        def push(repo: Repo, commit: str) -> str | None:
            reason = real(repo, commit)
            calls.append(reason)
            if stop:
                raise KeyboardInterrupt
            return reason or ("fatal: the remote end hung up unexpectedly" if len(calls) == 1 else None)

        with mock.patch.object(Repo, "push", push):
            yield

    def ready(self, fixed: bool):
        """質問の答えを渡す所まで進め、公開するところを返す。"""
        self.put(common__a=sound("甲の話", "甲。", x_llm_wiki_question=self.ask()))
        base = self.a.base("common/a")
        if not fixed:
            return lambda: self.a.save(section("seen", "common/a", base=base))
        got = self.fix(self.a, base, answered=True)
        token = self.a.review(got)
        return lambda: self.a.approve(got, token)

    def test_the_answer_of_the_server(self) -> None:
        for fixed in (False, True):
            with self.subTest(fixed=fixed):
                go = self.ready(fixed)
                with self.cut(stop=False):
                    done = self.assertState(go(), "published")
                self.assertEqual((self.TOLD in done, "審査に通った文章を公開した。" in done, self.asked()), (True, fixed, ""))
        with self.subTest("付けた"):
            base = self.a.base("common/a")
            with self.cut(stop=False):
                self.assertIn(self.PUT + "common/a「残すか」", self.assertState(self.a.save(section("question", "common/a", base=base, text="残すか")), "published"))

    def test_the_answer_of_the_tool(self) -> None:
        for fixed in (False, True):
            with self.subTest(fixed=fixed):
                go = self.ready(fixed)
                with self.cut(stop=True), self.assertRaises(KeyboardInterrupt):
                    go()
                got = self.b.wiki("search", "x") + self.a.wiki("search", "x")
                self.assertEqual((got.count("前に出せなかった分を出した: common/a"), got.count(self.TOLD), self.asked()), (1, 1, ""))

    def test_a_question_that_was_put(self) -> None:
        """付けた質問も、後から出したときと、届いた直後に落ちたときに、次の返事に出る。"""
        for stop in (False, True):
            with self.subTest(stop=stop):
                self.put(common__a=sound("甲の話", "甲。"))
                put = section("question", "common/a", base=self.a.base("common/a"), text="残すか")
                if stop:
                    with self.cut(stop=True), self.assertRaises(KeyboardInterrupt):
                        self.a.save(put)
                else:
                    self.offline(True)
                    self.assertState(self.a.save(put), "pending")
                    self.offline(False)
                got = self.a.wiki("search", "x") + self.a.wiki("search", "x")
                self.assertEqual((got.count("前に出せなかった分を出した: common/a\n"), got.count(self.PUT + "common/a「残すか」"), self.asked()), (1, 1, "残すか"))

    def test_the_reviewer_does_not_take_the_news(self) -> None:
        """審査役が根拠を読む間に、待っていた答えが公開されて、外した質問のことが、審査役にだけ伝わることが無い。"""
        self.put(common__a=sound("甲の話", "甲。", x_llm_wiki_question=self.ask()), common__b=sound("乙の話", "乙。"))
        base = self.a.base("common/a")
        got = self.a.save(evidence(), page("common/b", title="乙の話", body="**要点**: 丙。[^log]", base=self.a.base("common/b")))
        token = self.a.review(got)
        self.offline(True)
        self.assertState(self.a.save(section("seen", "common/a", base=base)), "pending")
        self.offline(False)
        shown = self.a.wiki("show", "--quiet", OTHER.removeprefix("wiki/"))
        self.assertEqual(("\nok\n" in shown, "知らせ:" in shown, self.asked()), (True, False, "どちらを使うか"))
        self.assertIn(self.TOLD, self.assertState(self.a.approve(got, token), "published"))
        self.assertEqual(self.asked(), "")

    def test_the_same_command_again(self) -> None:
        """もう公開されていたと言うときは、公開したコミットの文を見せる。片付けまで済んでから落ちたときも同じ。"""
        real = publish.Outbox.remove

        def tidied(outbox: publish.Outbox, change: dict) -> None:
            real(outbox, change)
            raise KeyboardInterrupt

        for when, stop in (("届いた直後", self.cut(stop=True)), ("片付けた後", mock.patch.object(publish.Outbox, "remove", tidied))):
            with self.subTest(when=when):
                go = self.ready(True)
                with stop, self.assertRaises(KeyboardInterrupt):
                    go()
                got = self.assertState(go(), "published")
                self.assertRegex(got, r"もう公開されている。(?:.*\n)+<<<資料 \w+: コミットの文\nwiki: 直す「甲の話」\(ほか 1 件\)\n(?:.*\n)+- 答えの済んだ質問を外す: common/a「甲の話」\n  どちらを使うか\n資料 \w+>>>")
                self.assertNotIn("Wiki-Change", got)

    def test_a_fix_after_it_had_gone_out(self) -> None:
        """届いていた分へ、知らずに直しを渡したら、もう公開されていたことと、外した質問を返す。直しは、読み直して、新しく渡せば入る。"""
        self.put(common__a=sound("甲の話", "甲。", x_llm_wiki_question=self.ask()))
        got = self.fix(self.a, self.a.base("common/a"), answered=True)
        token = self.a.review(got)
        with self.cut(stop=True), self.assertRaises(KeyboardInterrupt):
            self.a.approve(got, token)
        fix = page("common/a", title="甲の話", body="**要点**: 丙。[^log]", base=self.b.base("common/a"))
        self.assertRegex(self.assertState(self.a.save(fix, draft=got.id), "published"),
                         r"もう公開されている。これで終わり\(直すなら、(?:.*\n)+- 答えの済んだ質問を外す: common/a「甲の話」\n  どちらを使うか\n")
        self.assertState(self.a.approve(self.a.save(evidence(), fix)), "published")
        self.assertEqual((self.asked(), "丙。" in self.world.read("common/a")), ("", True))

    def test_what_was_there_before_cannot_be_read(self) -> None:
        go, real = self.ready(False), publish._already_in
        with self.cut(stop=False), mock.patch.object(publish, "_already_in", lambda *args: dict.fromkeys(real(*args), "0" * 40)):
            done = self.assertState(go(), "published")
        self.assertIn("".join(f"- common/a: もう公開されていた。コミットの文: {line}\n" for line in ("wiki: 答えの済んだ質問を外す「甲の話」", "どちらを使うか")), done + "\n")

    def test_much_that_was_there_before_cannot_be_read(self) -> None:
        """1 回で何ページも変えた書き込みでも、途中で切れず、どのページから何を外したかが、残らず出る。"""
        names, real = [f"common/p{i}" for i in range(5)], publish._already_in
        self.world.seed({OTHER: PROOF % "ok", **{f"wiki/{n}.md": sound(f"{n[-2:]} の話", "話。", x_llm_wiki_question=self.ask(f"{n[-2:]} を残すか".ljust(290, "長") + "か")) for n in names}})
        with self.cut(stop=True), self.assertRaises(KeyboardInterrupt):
            self.a.save(*(section("seen", n, base=self.a.base(n)) for n in names))
        with mock.patch.object(publish, "_already_in", lambda *args: dict.fromkeys(real(*args), "0" * 40)):
            got = "".join(self.a.wiki("search", "x") for _ in range(4))
        self.assertEqual([got.count(f"common/p0 など: もう公開されていた。コミットの文: - 答えの済んだ質問を外す: {n}「{n[-2:]} の話」 {n[-2:]} を残すか{'長' * 283}か\n") for n in names], [1] * len(names))


class NewsTest(QuestionCase):
    """待っていた分を出した結果は、返事に出し終えるまで残る。後からは、どこを見ても分からないため。"""

    TOLD = UnheardTest.TOLD
    REFUSED = "! [remote rejected] main -> main (pre-receive hook declined)"

    def wait(self, *more: str, pc=None) -> str:
        """質問の答えが、公開を待っている(more のページにも、それぞれ質問を付けて待たせる)。返すのは、common/b の base。"""
        pc = pc or self.a
        self.put(common__a=sound("甲の話", "甲。", x_llm_wiki_question=self.ask()), common__b=sound("乙の話", "乙。"), **{f"common__{n}": sound(f"{n} の話", f"{n}。") for n in more})
        base = {n: pc.base(f"common/{n}") for n in ("a", "b", *more)}
        self.offline(True)
        for part in (section("seen", "common/a", base=base["a"]), *(section("question", f"common/{n}", base=base[n], text="残すか") for n in more)):
            self.assertIn(pc.save(part).state, ("pending", "queued"))
        self.offline(False)
        return base["b"]

    def after(self, pc=None) -> list[int]:
        """後に動かしたコマンドの返事に、外した質問が出た回数。"""
        return [(pc or self.a).wiki(*words).count(self.TOLD) for words in (("search", "x"), ("status",), ("search", "x"))]

    @contextmanager
    def stop_at(self, name: str, *replies: str | None, when=lambda: True):
        """Repo の name を、replies の分だけ動かした後(when になってから)、次で止める。None なら本当に動かし、文字列なら、それを返す。"""
        real, left = getattr(Repo, name), list(replies)

        def run(repo: Repo, *args, **more):
            if not when():
                return real(repo, *args, **more)
            if not left:
                raise KeyboardInterrupt
            reply = left.pop(0)
            return real(repo, *args, **more) if reply is None else reply

        with mock.patch.object(Repo, name, run), self.assertRaises(KeyboardInterrupt):
            yield

    def test_stopped_before_the_reply(self) -> None:
        """待っていた分を出し終えた後、返事を出す前に止まっても、次の返事に 1 回だけ出る。"""
        gone = lambda: self.asked() == ""
        for name, stop, words in (("自分の push の途中", lambda: self.stop_at("push", None), "save"), ("書けるかの確かめの途中", lambda: self.stop_at("unwritable"), "save"),
                                  ("取り寄せの途中", lambda: self.stop_at("prefetch", when=gone), "search"), ("返事を出す所", lambda: mock.patch("wiki.emit", side_effect=KeyboardInterrupt), "search")):
            with self.subTest(name):
                base = self.wait()
                self.a.repo.update_state(writable=None)
                self.world.seed({f"wiki/common/n-{name}.md".replace("の", ""): sound("別の話", "別。")})  # 取り寄せる中身
                with stop(), self.assertRaises(KeyboardInterrupt) if words == "search" and name == "返事を出す所" else nullcontext():
                    self.a.wiki("search", "x") if words == "search" else self.a.save(page("common/b", title="乙の話", body=None, base=base, tags="cmake"))
                self.assertEqual((self.asked(), self.after()), ("", [1, 0, 0]))

    def test_stopped_between_two_pushes(self) -> None:
        """何件も待っていて、途中で止まったとき。先に出し終えた分も、もう届いていたと分かった分も、次の返事に出る。"""
        for name, first in (("1 件ずつ出し直す途中", None), ("届いていた分の次", UnheardTest.cut)):
            with self.subTest(name):
                self.wait("c")
                if first:
                    with first(self, stop=True), self.assertRaises(KeyboardInterrupt):
                        self.a.wiki("search", "x")
                    self.assertEqual((self.asked(), self.asked("common/c"), len(self.a.outbox())), ("", "残すか", 2))
                    with mock.patch.object(publish, "forget_draft", side_effect=[None, KeyboardInterrupt]), self.assertRaises(KeyboardInterrupt):
                        self.a.wiki("search", "x")
                else:
                    with self.stop_at("push", self.REFUSED, None):
                        self.a.wiki("search", "x")
                    self.assertEqual((self.asked(), self.asked("common/c")), ("", ""))
                got = [self.a.wiki(*words) for words in (("search", "x"), ("status",), ("search", "x"))]
                self.assertEqual([[g.count(told) for g in got] for told in (self.TOLD, self.PUT + "common/c「残すか」")], [[1, 0, 0]] * 2)

    def test_more_than_one_reply_can_hold(self) -> None:
        """1 回の返事に入りきらない分は、次の返事に続く。省かず、2 度は出さず、途中で切りもしない。"""
        names = [f"common/p{i}" for i in range(10)]
        self.world.seed({OTHER: PROOF % "ok", **{f"wiki/{n}.md": sound(f"{n[-2:]} の話", "話。", x_llm_wiki_question=self.ask(f"{n[-2:]} を残すか".ljust(120, "長") + "か")) for n in names}})
        base = {n: self.a.base(n) for n in names}
        self.offline(True)
        for row in (names[:5], names[5:]):
            self.assertState(self.a.save(*(section("seen", n, base=base[n]) for n in row)), "pending")
        self.offline(False)
        got = [self.a.wiki(*words) for words in (("search", "x"), ("status",), ("show", names[0]), ("search", "x"))]
        self.assertRegex(got[0], r"\n- ほか \d+ 件\(公開した分は、次に探すか書くときの返事に出す。")
        ends = [f"{self.GONE}{n}「{n[-2:]} を残すか{'長' * 113}か」。`seen` で、答えが出たとみなした。まだなら、`show {n}` で読み直して、同じ文の `question {n}` を渡す\n" for n in names]
        self.assertEqual(["".join(got).count(end) for end in ends], [1] * len(names))
        self.assertNotIn("知らせ:", got[-1])
        self.assertEqual([self.asked(n) for n in names], [""] * len(names))

    def test_in_the_settings_page(self) -> None:
        """設定の画面の操作のついでに出たとき。画面は、答えが届く前に閉じられることもあるので、そこには出さず、次の AI の返事に出す。"""
        for name in ("newone", "render"):  # 足せたときと、もうあって足せなかったとき
            for screen in (lambda **asked: self.a.screen(**asked), lambda **asked: self.a.admin("settings", "--json", "--yes", "--file", "-", stdin=json.dumps(asked))):
                with self.subTest(name=name):
                    self.wait()
                    got = screen(do="scope", wiki=self.world.url, name=name, description="描画の話")
                    self.assertEqual((self.asked(), got.count(self.TOLD), self.after()), ("", 0, [1, 0, 0]))
                    self.world.seed({"wiki/newone/.gitkeep": None})

    def test_when_a_person_asked_to_send(self) -> None:
        """「wiki を出して」と頼んだ分は、返事の本文に出す(知らせには、くり返さない)。途中で止まるか、1 回で出し切れなければ、次の返事に出る。"""
        pc, split = self.world.pc("carol", submit="manual"), output.split_parts
        for name, stop in (("", None), ("1 件ずつ出し直す途中", lambda: self.stop_at("push", self.REFUSED, None)), ("返事を出す所", lambda: mock.patch("wiki.emit", side_effect=KeyboardInterrupt)),
                           ("長い返事", lambda: mock.patch.object(output, "split_parts", lambda text, limit=200: split(text, limit)))):
            with self.subTest(name):
                self.wait("c", pc=pc)
                if stop:
                    with stop(), self.assertRaises(KeyboardInterrupt) if name == "返事を出す所" else nullcontext():
                        pc.wiki("submit")
                    self.assertEqual((self.asked(), self.after(pc)), ("", [1, 0, 0]))
                    self.assertState(pc.wiki("submit"), "published")
                    continue
                got = self.assertState(pc.wiki("submit"), "published")
                self.assertEqual((got.count(self.TOLD), got.count(self.PUT + "common/c「残すか」"), "知らせ:" in got, self.after(pc)), (1, 1, False, [0, 0, 0]))

    def test_with_something_that_is_not_a_page(self) -> None:
        """頼まれて出した中に、scope を足すなどの操作もあれば、それも本文に出る。"""
        pc = self.world.pc("carol", submit="manual")
        base = pc.base("common/a")
        self.offline(True)
        self.assertState(pc.save(section("seen", "common/a", base=base)), "queued")
        self.assertIn("この PC に残してあり", pc.admin("add-scope", "newone", "--description", "描画の話", "--yes"))
        self.offline(False)
        pc.repo.update_state(retry_after=time.time() + 60)  # つながらなかった直後なので、先に、ひとりでには出ない
        got = self.assertState(pc.wiki("submit"), "published")
        self.assertEqual((got.count(self.TOLD), got.count("出した: scope newone"), self.TOLD in got.partition("知らせ:")[2], self.after(pc)), (1, 1, False, [0, 0, 0]))

    def test_when_it_cannot_be_read_now(self) -> None:
        """ほかのプログラムが使っていて、残してある知らせを今だけ読めないとき。空とみなして、消したり、書き直したりしない。"""
        def busy(path) -> None:
            try:
                raise PermissionError(13, "使用中")
            except OSError as e:
                raise WikiError(f"{path} を読めない: {e}") from e

        repo, rows = self.a.repo, ["一つ目", "二つ目"]
        self.a.wiki("search", "x")
        news.keep(repo, rows)
        told = news.waiting(repo)[:1]
        with mock.patch.object(news, "read_json", busy):
            news.forget(told)
            self.assertEqual(news.waiting(repo), [])
            with self.assertRaises(WikiError):
                news.keep(repo, ["三つ目"])
        self.assertEqual(news.waiting(repo), rows)
        news.forget(news.waiting(repo))
        self.wait()
        with mock.patch.object(news, "read_json", busy):
            self.assertState(self.a.wiki("search", "x"), "error")
        self.assertEqual((self.asked(), self.after()), ("", [1, 0, 0]))
        self.assertEqual((repo.erase(), (repo.dir / "news.lock").exists()), ([], True))  # 待っているかもしれないので、ロックは残す

    def test_the_reviewer_leaves_it(self) -> None:
        """残っている知らせを、審査役が受け取ってしまわない。壊れていても、読むのは止まらない。"""
        base = self.wait()
        got = self.a.save(evidence(), page("common/b", title="乙の話", body="**要点**: 丙。[^log]", base=base))
        with self.subTest("前の返事で、もう出ている"):
            self.assertIn(self.TOLD, got)
        self.wait()
        with mock.patch("wiki.emit", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.a.wiki("search", "x")
        self.assertNotIn("知らせ:", self.a.wiki("packet", got.id) + self.a.wiki("show", "--quiet", "common/a"))
        self.assertEqual(self.after(), [1, 0, 0])
        (self.a.repo.dir / "news.json").write_text("{", encoding="utf-8")
        self.assertEqual(self.after(), [0, 0, 0])


class WaitingTest(QuestionCase):
    """公開を待っている下書きの直しを、つながってから渡す。"""

    def test_a_fix_goes_out_instead(self) -> None:
        """直す前の文章も、取り消した答えも、先に公開されない。待っていたほかの分は、一緒に出る。"""
        for undo in (False, True):
            with self.subTest(undo=undo):
                self.put(common__a=sound("甲の話", "甲。", x_llm_wiki_question=self.ask()), common__b=sound("乙の話", "乙。"))
                base, other = self.a.base("common/a"), section("question", "common/b", base=self.a.base("common/b"), text="残すか")
                got = self.fix(self.a, base, answered=True)
                token = self.a.review(got)
                self.offline(True)
                for reply in (self.a.approve(got, token), self.a.save(other)):
                    self.assertState(reply, "pending")
                self.offline(False)
                again = self.a.save(page("common/a", title="甲の話", body="**要点**: 丙。[^log]", base=base), *([section("remove", "seen common/a")] if undo else []), draft=got.id)
                self.assertIn(f"- {'残す' if undo else '外す'}: common/a「どちらを使うか」", self.assertState(again, "review"))
                self.assertEqual((self.asked(), "甲。" in self.world.read("common/a")), ("どちらを使うか", True))
                done = self.assertState(self.a.approve(again), "published")
                self.assertEqual((self.asked(), "丙。" in self.world.read("common/a"), "乙。" in self.world.read("common/a")), ("どちらを使うか" if undo else "", True, False))
                self.assertEqual((self.asked("common/b"), self.PUT + "common/b「残すか」" in again + done), ("残すか", True))

    def test_something_unreadable_does_not_stop_it(self) -> None:
        """読めないものを渡しても、受け取ってある分は、公開を待ったまま。何も渡さずに見たときは、つながっていれば、そのまま出る。"""
        got = self.fix(self.a, self.a.base("common/a"))
        token = self.a.review(got)
        self.offline(True)
        self.assertState(self.a.approve(got, token), "pending")
        self.offline(False)
        self.assertIn("そのまま公開を待っている", self.assertState(self.a.wiki("save", "--id", got.id, stdin="下書きではない"), "errors"))
        self.assertIn("甲。", self.world.read("common/a"))
        self.assertState(self.a.save_again(got.id), "published")
        self.assertIn("乙。", self.world.read("common/a"))

    def test_only_a_doubt_is_given(self) -> None:
        """直しを渡さずに、迷った所だけを渡しても、公開を止めて、人の答えを待つ。"""
        for submit, waits in (("auto", "pending"), ("manual", "queued")):
            for back in (False, True):
                with self.subTest(submit=submit, back=back):
                    self.a.set_up(submit=submit)
                    self.put(common__a=sound("甲の話", "甲。"))
                    got = self.fix(self.a, self.a.base("common/a"))
                    token = self.a.review(got)
                    self.offline(True)
                    self.assertState(self.a.approve(got, token), waits)
                    if back:
                        self.offline(False)
                    self.assertState(self.a.wiki("save", "--id", got.id, "--later", "版の範囲", stdin=""), "later")
                    if not back:
                        self.offline(False)
                    self.a.wiki("search", "x")
                    if submit == "manual":
                        self.assertIn("出していない書き込みは無い。", self.a.wiki("submit"))
                    self.assertEqual(("甲。" in self.world.read("common/a"), "迷った所: 版の範囲" in self.a.wiki("status")), (True, True))
                    again = self.assertState(self.a.wiki("save", "--id", got.id, "--answered", stdin=""), "review")
                    self.assertState(self.a.approve(again), "published" if submit == "auto" else "queued")
                    if submit == "manual":
                        self.assertState(self.a.wiki("submit"), "published")
                    self.assertIn("乙。", self.world.read("common/a"))


class StoppedCase(QuestionCase):
    """push したのに、届いたかが分からない分に、つながらない間に、直しか `--later` か取り消しを渡されたとき。直す前の文章も、取り消した答えも、もう出さない。"""

    WAYS = ("直し", "後で", "取り消し")

    @contextmanager
    def cut(self, reached: bool):
        """push が届いてから(reached)か、届かずに切れて、つながらなくなる。"""
        real = Repo.push

        def push(repo: Repo, commit: str) -> str:
            if reached:
                real(repo, commit)
            self.offline(True)
            return "fatal: the remote end hung up unexpectedly"

        with mock.patch.object(Repo, "push", push):
            yield

    def tried(self, reached: bool, manual: bool = False, other: bool = True):
        """公開するところで切れて、つながらなくなった下書き。other なら、common/b の質問も、一緒に待っている。"""
        self.a.set_up(submit="manual" if manual else "auto")
        self.put(common__a=sound("甲の話", "甲。", x_llm_wiki_question=self.ask()), common__b=sound("乙の話", "乙。"))
        base, put = self.a.base("common/a"), section("question", "common/b", base=self.a.base("common/b"), text="残すか")
        got = self.fix(self.a, base, answered=True)
        self.token = self.a.review(got)
        with self.cut(reached):
            done = self.a.approve(got, self.token)
            self.assertState(self.a.wiki("submit") if manual else done, "pending")
        if other:
            self.assertState(self.a.save(put), "queued" if manual else "pending")
        return got, base

    def hand(self, got, base: str, way: str):
        """取り消すか、答えを待つことにするか、直しを渡す。"""
        if way == "取り消し":
            return self.a.wiki("discard", got.id)
        if way == "後で":
            return self.a.wiki("save", "--id", got.id, "--later", "版の範囲", stdin="")
        return self.a.save(page("common/a", title="甲の話", body="**要点**: 丙。[^log]", base=base), draft=got.id)

    def give(self, got, base: str, way: str) -> None:
        """つながらない間に渡す。"""
        self.assertIn("もう届いているかもしれない。この PC からは、もう出さない。", self.assertState(self.hand(got, base, way), "errors"))
        self.assertIn(f"- {got.id}: common/a(直しか取り消しを頼まれている。", self.a.wiki("status"))
        self.assertIn("直しか取り消しを頼まれている。", self.assertState(self.a.save_again(got.id), "pending"))
        self.assertIn("直しか取り消しを頼まれている(", self.assertState(self.a.wiki("save", "--id", got.id, stdin="下書きではない"), "errors"))

    def go_on(self, got, base: str, way: str) -> None:
        """下書きに戻った後で、同じものを、もう一度渡す。"""
        again = self.hand(got, base, way)
        if way == "後で":
            self.assertState(again, "later")
            return self.assertIn("迷った所: 版の範囲", self.a.wiki("status"))
        self.assertIn("- 外す: common/a「どちらを使うか」", self.assertState(again, "review"))
        self.assertState(self.a.approve(again), "published")
        self.assertEqual((self.asked(), "丙。" in self.world.read("common/a"), "乙。" in self.world.read("common/a")), ("", True, False))


class StoppedTest(StoppedCase):
    def test_it_had_not_reached(self) -> None:
        for way in self.WAYS:
            with self.subTest(way=way):
                got, base = self.tried(reached=False)
                self.give(got, base, way)
                self.offline(False)
                told = self.a.wiki("search", "x")
                self.assertIn(f"届いたかが分からなかった書き込み(common/a)は、届いていなかったので、公開せずに{'取り消した' if way == '取り消し' else '下書きに戻した(公開する前に、直しか `--later` を渡された)'}", told)
                self.assertEqual((self.asked(), self.asked("common/b"), "甲。" in self.world.read("common/a"), self.PUT + "common/b「残すか」" in told), ("どちらを使うか", "残すか", True, True))
                self.assertEqual((self.a.outbox(), "届いていなかった" in self.a.wiki("search", "x")), ([], False))
                if way == "取り消し":
                    self.assertIn(f"下書き {got.id} が無い", self.a.save_again(got.id))
                    continue
                self.assertIn(f"`save --id {got.id}` を使い、もう一度渡す", told)
                self.go_on(got, base, way)

    def test_it_had_reached(self) -> None:
        for way in self.WAYS:
            with self.subTest(way=way):
                got, base = self.tried(reached=True)
                self.give(got, base, way)
                self.offline(False)
                told = self.a.wiki("search", "x")
                self.assertIn(f"届いたかが分からなかった書き込み(common/a)は、もう公開されていた。{'取り消せていない' if way == '取り消し' else '後から渡された直しか `--later` は、入っていない。直すなら、'}", told)
                self.assertEqual((told.count("前に出せなかった分を出した: common/a\n"), told.count(UnheardTest.TOLD), "届いていなかった" in told), (1, 1, False))
                self.assertEqual((self.asked(), "乙。" in self.world.read("common/a"), self.a.outbox()), ("", True, []))
                self.assertIn("もう公開されている", self.assertState(self.a.save_again(got.id), "published"))

    def test_a_fix_that_cannot_be_read(self) -> None:
        """下書きに戻った後で、読めない直しを渡しても、直しを受け取ったことにはしない。戻った理由も、直しが要ることも残る。"""
        got, base = self.tried(reached=False)
        self.give(got, base, "直し")
        self.offline(False)
        self.a.wiki("search", "x")
        self.assertIn("下書きを読めなかった", self.assertState(self.a.wiki("save", "--id", got.id, stdin="下書きではない"), "errors"))
        for args in ((), ("--review", self.token, "--reviewer", "claude-code/x"), ("--answered",), ("--pick", "common/a")):
            self.assertIn("公開する前に、直しか `--later` を渡された", self.assertState(self.a.wiki("save", "--id", got.id, *args, stdin=""), "errors"))
        self.go_on(got, base, "直し")

    def test_after_changing_when_things_go_out(self) -> None:
        """頼まれるまで出さない設定に変えても、もう出さない分は、頼まれるまで待つ分に入れない。"""
        got, base = self.tried(reached=False)
        self.give(got, base, "直し")
        self.assertIn("まだ出していない書き込み 1 件(common/b)は、頼まれるまで出さない", self.a.screen(set={"submit": "manual"}))
        self.offline(False)
        self.assertIn("届いていなかったので、公開せずに下書きに戻した", self.a.wiki("search", "x"))

    def test_what_was_written_on_top_of_it(self) -> None:
        """上に重ねて書いた分は、土台が無くなるので、下書きに戻る。"""
        for way in ("直し", "取り消し"):
            with self.subTest(way=way):
                got, base = self.tried(reached=False)
                on_top = self.a.save(evidence("more", "> build\nもう一度"), page("common/a", title="甲の話", body="**要点**: 丁。[^more]", base=self.a.base("common/a")))
                self.assertState(self.a.approve(on_top), "pending")
                self.give(got, base, way)
                self.offline(False)
                self.a.wiki("search", "x")
                self.assertEqual(("甲。" in self.world.read("common/a"), self.asked(), self.a.outbox()), (True, "どちらを使うか", []))
                self.assertIn(on_top.id, self.a.wiki("status"))


class StoppedReviewTest(StoppedCase):
    def test_the_same_review_again(self) -> None:
        """何も変えずに、審査に通った同じコマンドをもう一度動かしただけなら、公開を待ったまま。"""
        for manual, reached in ((False, False), (False, True), (True, False), (True, True)):
            with self.subTest(manual=manual, reached=reached):
                got, _ = self.tried(reached, manual)
                self.assertIn("もう受け取ってあり、公開を待っている。", self.assertState(self.a.approve(got, self.token), "queued" if manual else "pending"))
                self.offline(False)
                told = self.a.wiki("submit" if manual else "search", *([] if manual else ["x"]))
                self.assertEqual((self.asked(), "乙。" in self.world.read("common/a"), "届いたかが分からなかった" in told), ("", True, False))
                self.assertState(self.a.approve(got, self.token), "published")

    def test_the_review_before_does_not_let_it_out(self) -> None:
        """もう出さないと返した後は、前の審査の合い言葉を渡されても、直す前の文章は出ない。取り消しは、直しを渡されても、取り消しのまま。"""
        for way in self.WAYS:
            for when in ("つながる前から", "つながってすぐ", "探した後"):
                with self.subTest(way=way, when=when):
                    got, base = self.tried(reached=False)
                    self.give(got, base, way)
                    if when == "つながる前から":
                        self.assertIn("もう出さない", self.assertState(self.a.approve(got, self.token), "pending"))
                        if way == "取り消し":
                            self.assertIn("いま渡したものは受け取らない", self.assertState(self.hand(got, base, "直し"), "errors"))
                    self.offline(False)
                    if when == "つながってすぐ" and way == "取り消し":
                        self.assertIn("取り消しを頼まれていたので、公開せずに消した", self.assertState(self.hand(got, base, "直し"), "errors"))
                    if when == "探した後":
                        self.a.wiki("search", "x")
                    for _ in range(2):
                        self.assertState(self.a.approve(got, self.token), "errors")
                        self.assertState(self.a.wiki("save", "--id", got.id, "--answered"), "errors")
                    self.assertEqual((self.asked(), "甲。" in self.world.read("common/a"), self.a.outbox()), ("どちらを使うか", True, []))
                    if way != "取り消し":
                        self.go_on(got, base, way)


class StoppedRequestTest(StoppedCase):
    def test_when_things_go_out_only_on_request(self) -> None:
        """頼まれるまで出さない設定でも、つながれば、頼まれるのを待たずに確かめる。ほかの分は、頼まれるまで出さない。"""
        for way, reached, first in (("直し", False, "search"), ("取り消し", False, "search"), ("直し", True, "search"), ("直し", False, "submit"), ("取り消し", True, "submit")):
            with self.subTest(way=way, reached=reached, first=first):
                got, base = self.tried(reached, manual=True)
                self.give(got, base, way)
                self.assertNotIn("common/a", re.search(r"出せなかった分は、.*", self.a.wiki("submit"))[0])
                self.offline(False)
                if first == "submit":
                    told = self.assertState(self.a.wiki("submit"), "published")
                    self.assertEqual((told.count("届いていなかった"), told.count("もう公開されていた。取り消せていない"), told.count(UnheardTest.TOLD)), (0, 1, 1) if reached else (1, 0, 0))
                    self.assertEqual((self.asked(), self.asked("common/b"), self.a.outbox(), "知らせ:" in self.a.wiki("search", "x")), ("" if reached else "どちらを使うか", "残すか", [], False))
                    continue
                told = self.a.wiki("search", "x")
                self.assertEqual(("届いていなかった" in told, "前に出せなかった分を出した: common/a\n" in told), (not reached, reached))
                self.assertEqual((self.asked(), self.asked("common/b"), len(self.a.outbox())), ("" if reached else "どちらを使うか", "", 1))
                self.assertIn(self.PUT + "common/b「残すか」", self.assertState(self.a.wiki("submit"), "published"))
                self.assertEqual((self.asked(), "乙。" in self.world.read("common/a")), ("" if reached else "どちらを使うか", reached))
        with self.subTest("ほかに、待っている分が無い"):
            got, base = self.tried(reached=False, manual=True, other=False)
            self.give(got, base, "取り消し")
            told = self.assertState(self.a.wiki("submit"), "pending")
            self.assertEqual(("頼まれている分(common/a)は、この PC からは、もう出さない。" in told, "頼んでもらう" in told), (True, False))


class StoppedPurgeTest(StoppedCase):
    def two(self, reached: bool):
        """同じ新しいページを書いた 2 件が、一緒に出ていくところで切れて、つながらなくなった。"""
        self.put(common__a=sound("甲の話", "甲。", x_llm_wiki_question=self.ask()), common__b=sound("乙の話", "乙。"), common__n=None)
        seen = section("seen", "common/a", base=self.a.base("common/a"))
        self.offline(True)
        first = self.a.save(evidence(), page("common/n", title="新しい話", body="**要点**: 消したい文。[^log]"), seen)
        self.assertState(self.a.approve(first), "pending")
        second = self.a.save(evidence("two", "> build\nもう一度"), page("common/n", title="新しい話", body="**要点**: 消したい文の続き。[^two]", base=self.a.base("common/n")))
        self.assertState(self.a.approve(second), "pending")
        self.offline(False)
        with self.cut(reached):
            self.a.wiki("search", "x")
        self.assertEqual(len(self.a.outbox()), 2)
        return first, second

    def test_what_a_person_wants_to_erase(self) -> None:
        """消したいページに触れている分は、1 つ目で止まらずに、どれも、もう出さない。つながった後は、どうなったかと、消し終えたかの確かめ方が出る。"""
        for reached in (False, True):
            with self.subTest(reached=reached):
                self.two(reached)
                for _ in range(2):
                    told = self.assertState(self.a.admin("purge", "common/n", "--yes"), "errors")
                    self.assertEqual(("つながるようになったら、もう一度 `purge` を行う" in told, "渡す" in told), (True, False))
                self.assertEqual(self.a.wiki("status").count("直しか取り消しを頼まれている。"), 2)
                self.offline(False)
                told = self.a.wiki("search", "x")
                self.assertIn("届いたかが分からなかった書き込み(common/n, common/a)は、" + ("もう公開されていた。消し終えたかを、" if reached else "届いていなかったので、公開せずに取り消した。"), told)
                self.assertIn("もう一度 `purge common/n` を行って確かめる", told)
                self.assertEqual(("wiki/common/n.md" in self.world.files(), self.asked(), self.a.outbox()), (reached, "" if reached else "どちらを使うか", []))
                self.assertIn("消した(" if reached else "が無い", self.a.admin("purge", "common/n", "--yes"))
                self.assertNotIn("wiki/common/n.md", self.world.files())

    def test_erasing_what_had_reached(self) -> None:
        """消す途中で、もう届いていたと分かったら、続けて消す。一緒に届いていた、ほかのページの変わったことも伝える。"""
        self.two(reached=True)
        self.offline(False)
        told = self.a.admin("purge", "common/n", "--yes")
        self.assertEqual(("消した(" in told, told.count(UnheardTest.TOLD), "届いたかが分からなかった" in told), (True, 1, False))
        self.assertEqual(("wiki/common/n.md" in self.world.files(), self.asked(), self.a.outbox(), "知らせ:" in self.a.wiki("search", "x")), (False, "", [], False))

    def test_what_stays_of_what_a_person_wants_to_erase(self) -> None:
        """公開済みのページを消すとき、同じ書き込みで直した、ほかのページの分は、下書きに戻る。取り消しを頼まれていた分は、戻さない。"""
        for undo in (False, True):
            for online in (False, True):
                with self.subTest(undo=undo, online=online):
                    self.put(common__a=sound("甲の話", "甲。"), common__b=sound("乙の話", "乙。"))
                    got = self.a.save(evidence(), *(page(f"common/{n}", title=f"{t}の話", body=f"**要点**: {t}の直し。[^log]", base=self.a.base(f"common/{n}")) for n, t in (("a", "甲"), ("b", "乙"))))
                    token = self.a.review(got)
                    with self.cut(reached=False):
                        self.assertState(self.a.approve(got, token), "pending")
                    if undo:
                        self.assertState(self.a.wiki("discard", got.id), "errors")
                    if online:
                        self.offline(False)
                    told = self.a.admin("purge", "common/b", "--yes")
                    if not online:
                        self.assertState(told, "errors")
                        self.offline(False)
                        told = self.a.wiki("search", "x")
                    self.assertEqual(("取り消した" in told, f"`save --id {got.id}` を使い、中身を読み、残すページの分を渡し直す(common/b の分は、外してある)" in told), (undo, not undo))
                    self.assertEqual(("wiki/common/b.md" in self.world.files(), "甲。" in self.world.read("common/a"), got.id in self.a.wiki("status")), (not online, True, not undo))
                    if not online:
                        self.assertIn("もう一度 `purge common/b` を行って確かめる", told)
                    self.a.wiki("discard", got.id)


class StoppedPageCase(StoppedCase):
    SECRET = "合い鍵は 77312"

    def both(self, tried: bool):
        """a と b を 1 回で直した分が、公開を待っている。b の新しい文が、消したい中身。"""
        self.put(common__a=sound("甲の話", "甲。"), common__b=sound("乙の話", "乙。"))
        self.base = self.a.base("common/a")
        got = self.a.save(evidence(), page("common/a", title="甲の話", body="**要点**: 甲の直し。[^log]", base=self.base), page("common/b", title="乙の話", body=f"**要点**: {self.SECRET}。[^log]", base=self.a.base("common/b")))
        token = self.a.review(got)
        if not tried:
            self.offline(True)
            self.assertState(self.a.approve(got, token), "pending")
            return got
        with self.cut(reached=False):
            self.assertState(self.a.approve(got, token), "pending")
        return got

    def rest(self, got):
        """返事のとおりに、残すページの分だけを渡し直す。"""
        return self.a.save(page("common/a", title="甲の話", body="**要点**: 甲の直し。[^log]", base=self.base), draft=got.id)

    def went(self, way: str, tried: bool, more: bool = False):
        """消すページの文章を、ほかのページにまとめたか移した分が、公開を待っている。more なら、関わりの無いページ(common/d)も、一緒に直してある。"""
        self.put(common__a=sound("甲の話", "甲。"), common__b=sound("乙の話", "乙。"), common__c=None, common__d=sound("丁の話", "丁。"))
        a, b = self.a.base("common/a"), self.a.base("common/b")
        at, title = ("common/a", "甲の話") if way == "まとめる" else ("common/c", "乙の話")
        how = section("retire", "common/b", base=b, to="common/a", to_base=a) if way == "まとめる" else section("move", "common/b", base=b, to="common/c")
        got = self.a.save(evidence(), how, page(at, title=title, body=f"**要点**: {self.SECRET}。[^log]", base=a if way == "まとめる" else b), *([page("common/d", title="丁の話", body="**要点**: 丁の直し。[^log]", base=self.a.base("common/d"))] if more else []), maintain=True)
        token = self.a.review(got)
        if tried:
            with self.cut(reached=False):
                self.assertState(self.a.approve(got, token), "pending")
        else:
            self.offline(True)
            self.assertState(self.a.approve(got, token), "pending")
        self.offline(False)
        return got, at, title


class StoppedPageTest(StoppedPageCase):
    def test_what_a_person_wants_to_erase_is_not_handed_in_again(self) -> None:
        """返事のとおりに、残すページの分を渡し直しても、消すページの分は公開されない。つながらない間に、続けて直しを渡していても同じ。"""
        for tried, hasty, looked in ((False, False, True), (True, False, True), (True, True, True), (True, True, False)):
            with self.subTest(tried=tried, hasty=hasty, looked=looked):
                got = self.both(tried)
                told = self.assertState(self.a.admin("purge", "common/b", "--yes"), "errors") if tried else self.a.admin("purge", "common/b", "--yes")
                if hasty:
                    self.assertState(self.rest(got), "errors")
                self.offline(False)
                if tried and looked:
                    told = self.a.wiki("search", "x")
                    self.assertIn("もう一度 `purge common/b` を行って確かめる", told)
                if looked:
                    self.assertIn(f"`save --id {got.id}` を使い、中身を読み、残すページの分を渡し直す(common/b の分は、外してある)", told)
                    self.assertNotIn(self.SECRET, self.a.save_again(got.id))
                if not looked:  # つながって最初に渡した分は、残りを読ませるために、受け取らない
                    self.assertIn("もう一度 `purge common/b` を行って確かめる", self.assertState(self.rest(got), "errors"))
                again = self.assertState(self.rest(got), "review")
                self.assertState(self.a.approve(again), "published")
                self.assertEqual(("甲の直し" in self.world.read("common/a"), self.SECRET in git("log", "-p", "main", cwd=self.world.remote)), (True, False))
                self.assertIn("消した(", self.a.admin("purge", "common/b", "--yes"))

    def test_how_to_make_sure_it_is_erased(self) -> None:
        """消すように頼んだ後、つながってすぐに、同じ下書きの直しか取り消しを渡しても、消し終えたかの確かめ方は伝わる。"""
        for reached in (True, False):
            for way in ("直し", "取り消し"):
                with self.subTest(reached=reached, way=way):
                    self.put(common__a=sound("甲の話", "甲。"), common__b=sound("乙の話", "乙。"))
                    base = self.a.base("common/a")
                    got = self.a.save(evidence(), *(page(f"common/{n}", title=f"{t}の話", body=f"**要点**: {t}の直し。[^log]", base=self.a.base(f"common/{n}")) for n, t in (("a", "甲"), ("b", "乙"))))
                    token = self.a.review(got)
                    with self.cut(reached):
                        self.a.approve(got, token)
                    self.assertState(self.a.admin("purge", "common/b", "--yes"), "errors")
                    self.offline(False)
                    told = self.hand(got, base, way) + self.a.wiki("search", "x")
                    self.assertRegex(told, r"common/a, common/b: (wiki/common/b\.md を消すために、公開せずに戻した。消したい中身が写っていれば、除いてから渡す。)?消し終えたかを、もう一度 `purge common/b` を行って確かめる")
                    self.assertEqual("除いてから渡す" in told, not reached and way == "直し")
                    self.assertNotIn("知らせ:", self.a.wiki("search", "x"))
                    self.a.wiki("discard", got.id)

    def test_no_review_before_the_fix(self) -> None:
        """取り下げて下書きに戻った分は、直しを受け取るまで、審査もしない。審査に回しても、合格を渡せないので、同じことをくり返す。"""
        got, base = self.tried(reached=False)
        self.give(got, base, "直し")
        self.offline(False)
        self.a.wiki("search", "x")
        for _ in range(2):
            told = self.assertState(self.a.wiki("packet", got.id), "errors")
            self.assertEqual(("直しをまだ受け取っていない(公開する前に、直しか `--later` を渡された)" in told, "合格" in told), (True, False))
            self.assertIn("前に出せなかった理由: 公開する前に、直しか `--later` を渡された", self.assertState(self.a.save_again(got.id), "errors"))
        self.assertState(self.a.approve(self.assertState(self.hand(got, base, "直し"), "review") and self.a.save_again(got.id)), "published")
        self.assertIn("丙。", self.world.read("common/a"))

    def test_taken_back_while_waiting_for_the_turn(self) -> None:
        """公開する順番を待つ間に、別のコマンドが取り下げたら、公開しない。"""
        self.put(common__a=sound("甲の話", "甲。", x_llm_wiki_question=self.ask()))
        got = self.fix(self.a, self.a.base("common/a"), answered=True)
        token, file, real = self.a.review(got), self.a.repo.dir / "drafts" / f"{got.id}.json", save._same

        def same(*args) -> bool:
            file.write_text(json.dumps({**json.loads(file.read_text(encoding="utf-8")), "owed": True, "reason": "公開する前に取り下げた"}), encoding="utf-8")
            return real(*args)

        with mock.patch.object(save, "_same", same):
            self.assertIn("この間に別のコマンドが、公開せずに戻した", self.assertState(self.a.approve(got, token), "errors"))
        self.assertIn("前に出せなかった理由: 公開する前に取り下げた", self.a.save_again(got.id))
        self.assertIn("甲。", self.world.read("common/a"))

    def test_a_scope_asked_for_again_after_canceling(self) -> None:
        """取り消しを頼んだ scope をもう一度頼まれたら、自動で出すとは言わない。"""
        self.a.wiki("search", "x")
        ask = ("add-scope", "again", "--description", "描画の話", "--yes")
        with self.cut(reached=False):
            self.a.admin(*ask)
        number = next(f.stem for f in self.a.outbox())
        self.assertState(self.a.wiki("discard", number), "errors")
        told = self.a.admin(*ask)
        self.assertEqual(("取り消しを頼まれている。この PC からは、もう出さない。" in told, "自動でもう一度出す" in told), (True, False))
        self.offline(False)
        self.a.wiki("search", "x")
        self.assertNotIn("もうある", self.a.admin(*ask))
        self.assertIn("wiki/again/.gitkeep", self.world.files())
        with self.cut(reached=False):
            self.a.admin("close-scope", "again", "--why", "使わない", "--yes")
        self.assertState(self.a.wiki("discard", next(f.stem for f in self.a.outbox())), "errors")
        self.assertIn("取り消しを頼まれている。この PC からは、もう出さない。", self.a.admin("close-scope", "again", "--why", "使わない", "--yes"))
        self.a.admin("open-scope", "again", "--yes")
        self.assertNotIn("取り消しを頼まれている", self.a.admin("open-scope", "again", "--yes"))


class StoppedWayTest(StoppedPageCase):
    def test_where_the_page_to_erase_went(self) -> None:
        """消すページをまとめるか移す書き込みは、消したい中身がほかのページにも入っているので、一緒に書いたページの分も、下書きに戻さずに取り消す。"""
        for way, tried in (("まとめる", True), ("まとめる", False), ("移す", True), ("移す", False)):
            with self.subTest(way=way, tried=tried):
                got, *_ = self.went(way, tried, more=True)
                told = self.a.admin("purge", "common/b", "--yes") + self.a.wiki("search", "x")
                self.assertEqual(("取り消した" in told, got.id in self.a.wiki("status"), self.a.outbox(), "wiki/common/b.md" in self.world.files()), (True, False, [], False))
                self.assertNotIn(self.SECRET, git("log", "-p", "main", cwd=self.world.remote))

    def test_what_was_written_on_top_of_where_it_went(self) -> None:
        """まとめた先か移した先を、続けて直した別の書き込みは、消したい中身が写っているかもしれないと伝えて、下書きに戻す。"""
        for way, tried in (("まとめる", True), ("まとめる", False), ("移す", True), ("移す", False)):
            with self.subTest(way=way, tried=tried):
                _, at, title = self.went(way, tried)
                self.offline(True)
                more = self.a.save(evidence("two", "> build\nもう一度"), page(at, title=title, body=f"**要点**: {self.SECRET}の続き。[^two]", base=self.a.base(at)))
                self.assertState(self.a.approve(more), "pending")
                told = self.a.admin("purge", "common/b", "--yes")
                self.offline(False)
                told += self.a.admin("purge", "common/b", "--yes")
                self.assertIn("を消すために、公開せずに戻した。消したい中身が写っていれば、除いてから渡す", told)
                for state in ("errors", "conflict"):  # 初めは、残りの区切りを読ませるだけ
                    self.assertIn("公開せずに下書きに戻した理由: wiki/common/b.md を消すために、公開せずに戻した。消したい中身が写っていれば、除いてから渡す", self.assertState(self.a.save_again(more.id), state))
                self.assertEqual((self.a.outbox(), "wiki/common/b.md" in self.world.files()), ([], False))
                self.a.wiki("discard", more.id)

    def test_a_fix_right_after_erasing(self) -> None:
        """上に重ねた分も、届いたかが分からないまま消すように頼まれ、つながってすぐに直しを渡されても、消したい中身が写っているかもしれないことを伝える。"""
        for way in ("まとめる", "移す"):
            with self.subTest(way=way):
                _, at, title = self.went(way, False)
                more, text = self.above(at, title), page(at, title=title, body=f"**要点**: {self.SECRET}の言い直し。[^two]", base=self.a.base(at))
                self.assertIn("まだ消し終えていない", self.assertState(self.a.admin("purge", "common/b", "--yes"), "errors"))
                self.offline(False)
                told = self.assertState(self.a.save(text, draft=more.id), "errors")
                self.assertIn("公開せずに下書きに戻した理由: wiki/common/b.md を消すために、公開せずに戻した。消したい中身が写っていれば、除いてから渡す", told)
                self.assertIn(f"{at}: wiki/common/b.md を消すために、公開せずに戻した。消したい中身が写っていれば、除いてから渡す。消し終えたかを、もう一度 `purge common/b` を行って確かめる", told)
                self.assertState(self.a.save(text, draft=more.id), "conflict")
                self.a.wiki("discard", more.id)

    KEPT = "いま渡したものがあれば、受け取っていない"

    def left(self, *rest: str, purge: bool = True):
        """消すページと一緒に書いた、common/a への質問(消したい中身が写っている)が、下書きに戻るところ。rest は、一緒に書いた分。"""
        self.put(common__a=sound("甲の話", "甲。"), common__b=sound("乙の話", "乙。"), common__d=sound("丁の話", "丁。"))
        a, b, d = (self.a.base(f"common/{n}") for n in "abd")
        got = self.a.save(page("common/b", title="乙の話", body=f"**要点**: {self.SECRET}。{'[^log]' if rest else CITE}", base=b), section("question", "common/a", base=a, text=f"{self.SECRET} のままでよいか"), *rest)
        token = self.a.review(got)
        with self.cut(reached=False):
            self.assertState(self.a.approve(got, token), "pending")
        if purge:
            self.assertState(self.a.admin("purge", "common/b", "--yes"), "errors")
        self.offline(False)
        return got, section("question", "common/d", base=d, text="残すか")

    def test_what_is_left_is_read_before_it_goes_out(self) -> None:
        """残りが、審査の要らない質問だけでも、消したい中身が写っているかを読ませる前に、渡された分と一緒に公開しない。どの渡し方でも、読ませた後は受け取る。"""
        for way in ("直し", "後で", "ファイル", "同時", "返事の前に落ちる"):
            with self.subTest(way=way):
                self.a.work = "one" if way == "ファイル" else ""
                got, more = self.left(purge=way != "同時")
                box = self.a.home / draft.INBOX / f"wiki-{got.id}.txt"
                if way == "後で":
                    told = self.a.wiki("save", "--id", got.id, "--later", "版の範囲", stdin="")
                elif way == "ファイル":
                    box.parent.mkdir(parents=True, exist_ok=True)
                    box.write_text(f"===== {MARK} draft あ\n{more}\n===== {MARK} end\n", encoding="utf-8")
                    told = self.a.wiki("save", "--id", got.id, "--file", box.as_posix())
                elif way == "同時":  # 直しを渡したコマンドが順番を待つ間に、別のセッションの purge が、先に下書きへ戻した
                    self.a.repo.update_state(retry_after=9e9)
                    real, before = save.withdraw, [lambda: self.a.admin("purge", "common/b", "--yes")]
                    with mock.patch.object(save, "withdraw", lambda *args: (before and before.pop()(), real(*args))[1]):
                        told = self.a.save(more, draft=got.id)
                else:
                    if way == "返事の前に落ちる":
                        with mock.patch("wiki.emit", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
                            self.a.save(more, draft=got.id)
                    told = self.a.save(more, draft=got.id)
                self.assertState(told, "errors")
                self.assertEqual([t in told for t in ("消したい中身が写っていれば、除いてから渡す", self.KEPT, f"{self.SECRET} のままでよいか")] + [box.exists()], [True, True, True, False])
                self.assertState(self.a.save(f"===== {MARK} remove question common/a", more, draft=got.id), "published")
                self.assertEqual((self.SECRET in git("log", "-p", "main", cwd=self.world.remote), self.asked("common/d")), (False, "残すか"))

    def test_what_is_left_changes_nothing(self) -> None:
        """残りが、もうほかの人が付けた質問だけでも、渡されたものを受け取らないまま、「これで終わり」と返さない。"""
        got, more = self.left()
        self.assertState(self.b.save(section("question", "common/a", base=self.b.base("common/a"), text=f"{self.SECRET} のままでよいか")), "published")
        self.assertIn(self.KEPT, self.assertState(self.a.save(more, draft=got.id), "errors"))
        self.assertState(self.a.save(more, draft=got.id), "published")
        self.assertEqual(self.asked("common/d"), "残すか")

    def test_what_is_left_is_long(self) -> None:
        """1 回で出し切れなければ、終わりまで読むまで、受け取らない。間の行も、抜けない。"""
        rows, real = [f"{n} 行目の出力" for n in range(60)], output.split_parts
        got, more = self.left(evidence(body="> build\n" + "\n".join(rows)))
        cut = mock.patch.object(output, "split_parts", lambda text, limit=900: real(text, limit))
        cut.start()
        self.addCleanup(cut.stop)
        told = self.assertState(self.a.save(more, draft=got.id), "errors")
        many = int(re.search(r"\[1/(\d+)\] 続きは、`save --id", told)[1])
        self.assertGreater(many, 1)
        self.assertIn(self.KEPT, self.assertState(self.a.save(more, draft=got.id), "errors"))
        told += "".join(self.a.wiki("save", "--id", got.id, "--part", str(n), stdin="") for n in range(2, many + 1))
        self.assertEqual([r for r in rows if r not in told], [])
        self.assertNotIn(self.KEPT, self.a.save(more, draft=got.id))

    def test_what_was_canceled_on_top_of_the_page_to_erase(self) -> None:
        """上に重ねた分が、もう取り消しを頼まれていたら、下見でも、下書きに戻すと言わない。取り消したことは、返事に出す。"""
        self.put(common__a=sound("甲の話", "甲。"), common__n=None)
        base = self.a.base("common/a")
        self.offline(True)
        self.assertState(self.a.approve(self.a.save(evidence(), page("common/n", title="新しい話", body=f"**要点**: {self.SECRET}。[^log]"), page("common/a", title="甲の話", body="**要点**: 甲の直し。[^log]", base=base))), "pending")
        self.offline(False)
        more = self.above("common/a", "甲の話", "甲の続き")
        self.assertIn("届いていなければ、そこで取り消す", self.a.wiki("discard", more.id))
        self.offline(False)
        self.assertNotIn("下書きに戻す", self.a.admin("purge", "common/n"))
        self.assertIn(f"この上に重ねて書いた、まだ公開していない書き込み {more.id}(common/a)は、取り消した", self.a.admin("purge", "common/n", "--yes"))
        self.assertEqual((self.a.outbox(), "wiki/common/n.md" in self.world.files()), ([], False))

    def above(self, at: str, title: str, text: str = ""):
        """公開を待っている分の上に重ねて書き、2 つを一緒に出すところで切れて、つながらなくなる。"""
        self.offline(True)
        more = self.a.save(evidence("two", "> build\nもう一度"), page(at, title=title, body=f"**要点**: {text or self.SECRET}の続き。[^two]", base=self.a.base(at)))
        self.assertState(self.a.approve(more), "pending")
        self.offline(False)
        with self.cut(reached=False):
            self.a.wiki("search", "x")
        return more

    def test_two_pages_to_erase(self) -> None:
        """同じ書き込みの 2 ページを、続けて消すように頼まれたら、残るページは無いので取り消す。1 ページ目の確かめ方も、消えない。"""
        for online in (False, True):
            with self.subTest(online=online):
                self.both(True)
                self.assertState(self.a.admin("purge", "common/b", "--yes"), "errors")
                if online:
                    self.offline(False)
                told = self.a.admin("purge", "common/a", "--yes")
                if not online:
                    self.offline(False)
                told += self.a.wiki("search", "x")
                self.assertEqual(("取り消した" in told, "もう一度 `purge common/b` を行って確かめる" in told, self.a.outbox(), "書きかけ" in self.a.wiki("status")), (True, True, [], False))


class MergingCase(QuestionCase):
    def merge(self, pc, answer: str = "", both: bool = False, bases: tuple[str, str] | None = None, turned: bool = False):
        """a を b にまとめる。answer は、同じ下書きで一緒に渡すもの。`page` は残す方の文章の直し、`a` と `b` は、そのページの質問に答えが出たという `seen`。"""
        if not bases:
            self.put(common__a=sound("甲の話", "甲。", status="draft", verified="[]", x_llm_wiki_question=self.ask()),
                     common__b=sound("乙の話", "乙。", **({"x_llm_wiki_question": self.ask("残すか")} if both else {})))
        a, b = bases or (pc.base("common/a"), pc.base("common/b"))
        more = [*([evidence(), page("common/b", title="乙の話", body="**要点**: 甲と乙。[^log]", base=b)] if "page" in answer.split() else []), *(section("seen", f"common/{name}", base=base) for name, base in (("a", a), ("b", b)) if name in answer.split())]
        parts = [section("retire", "common/a", base=a, to="common/b", to_base=b), *more]
        return pc.save(*(parts[::-1] if turned else parts), maintain=True)


class MergedQuestionTest(MergingCase):
    """ページをまとめるときの、人への質問。"""

    def test_merging_is_not_an_answer(self) -> None:
        """まとめても、文章を書き足しても、廃止する方の質問は消えず、残す方へ移る。消えるのは、人がいる作業が、その質問の付いているページに `seen` を渡したときだけ。"""
        moved, kept = "common/a の分: どちらを使うか", "残すか"
        for person, both, answer, left in ((True, False, "", moved), (True, False, "b", moved), (True, False, "a", ""),
                                           (True, True, "", None), (True, True, "a", kept), (True, True, "b", moved), (True, True, "a b", ""),
                                           (False, False, "", moved), (False, False, "b", moved), (False, True, "", None), (False, True, "b", None)):
            for text, turned in ((False, False), (True, False), *([(False, True), (True, True)] if person and answer else [])):
                with self.subTest(person=person, both=both, answer=answer, text=text, turned=turned):
                    self.a.env = {} if person else ALONE
                    got = self.merge(self.a, f"page {answer}" if text else answer, both, turned=turned)
                    if left is None:
                        self.assertIn("`remove retire common/a`", self.assertState(got, "conflict"))
                        self.assertEqual((self.asked("common/a"), self.asked("common/b")), ("どちらを使うか", "残すか"))
                        continue
                    done = self.assertState(self.a.approve(got), "published")
                    self.assertEqual((self.asked("common/a"), self.asked("common/b"), self.KEPT + f"common/b「{left}」" in done), ("", left, bool(left)))
                    self.assertEqual([self.GONE + f"common/{name}「" in done for name in "ab"], ["a" in answer, both and "b" in answer])
                    self.assertNotIn("- common/a: 見直した", done)

    def test_a_mark_on_a_page_that_goes_away(self) -> None:
        """廃止するページの `seen` は、質問の答えを伝えるときだけ受け取る。人がいない実行の `seen` は、答えではない。"""
        for person, question in ((True, False), (False, True)):
            with self.subTest(person=person, question=question):
                self.a.env = {} if person else ALONE
                self.put(common__a=sound("甲の話", "甲。", status="draft", verified="[]", **({"x_llm_wiki_question": self.ask()} if question else {})), common__b=sound("乙の話", "乙。"))
                got = self.merge(self.a, "a", bases=(self.a.base("common/a"), self.a.base("common/b")))
                self.assertIn("`remove seen common/a` で取り消す", self.assertState(got, "errors"))
                self.assertState(self.a.approve(self.a.save(section("remove", "seen common/a"), draft=got.id)), "published")
                self.assertEqual(self.asked("common/b"), "common/a の分: どちらを使うか" if question else "")

    def test_the_same_question_on_both(self) -> None:
        """同じ見直しが、両方に同じ文の質問を付けていても、別の質問として扱う。片方の答えで、もう片方まで外さない(どちらのページのことかは、文からは分からない)。"""
        for text in ("どちらを使うか", "長" * 295):  # 長い文は、どのページの分かを書き足せないので、移した後も同じ質問に見える
            for answer, left in (("", None), ("a", text), ("b", f"common/a の分: {text}" if len(text) < 100 else text), ("a b", "")):
                with self.subTest(answer=answer, length=len(text)):
                    self.put(common__a=sound("甲の話", "甲。", status="draft", verified="[]", x_llm_wiki_question=self.ask(text)), common__b=sound("乙の話", "乙。", x_llm_wiki_question=self.ask(text)))
                    got = self.merge(self.a, answer, bases=(self.a.base("common/a"), self.a.base("common/b")))
                    if left is None:
                        self.assertState(got, "conflict")
                        continue
                    done = self.assertState(self.a.approve(got), "published")
                    self.assertEqual(self.asked("common/b"), left)
                    self.assertEqual([self.GONE + f"common/{name}「" in done for name in "ab"], [name in answer for name in "ab"])


class AnsweredLaterTest(MergingCase):
    """審査を頼む前に、残る質問に、人の答えが出たとき。返事のとおりに渡せば、どの理由で残っていても、1 回で外れる。"""

    def answer(self, pc, got, *names: str) -> None:
        got = self.assertState(self.follow(pc, self.assertState(got, "review")), "review")
        self.assertNotIn("- 残す: ", got)
        done = self.assertState(pc.approve(got), "published")
        self.assertEqual(([self.asked(name) for name in names], self.GONE in done), ([""] * len(names), True))

    def later(self, name: str, text: str = "後の質問") -> None:
        """ほかの人が、読まれた後に質問を付ける。"""
        self.assertState(self.a.save(section("question", name, base=self.a.base(name), text=text), maintain=True), "published")

    def test_on_a_page(self) -> None:
        with self.subTest("答えを待たずに直した"):
            self.answer(self.b, self.fix(self.b, self.b.base("common/a")), "common/a")
        with self.subTest("同じ質問を、もう一度残そうとした"):
            self.put(common__a=sound("甲の話", "甲。", x_llm_wiki_question=self.ask()))
            base = self.b.base("common/a")
            got = self.b.save(evidence(), page("common/a", title="甲の話", body="**要点**: 乙。[^log]", base=base), section("question", "common/a", base=base, text="どちらを使うか"))
            self.answer(self.b, got, "common/a")
        with self.subTest("読んだ後に付いた"):
            self.put(common__a=sound("甲の話", "甲。"))
            base = self.b.base("common/a")
            self.later("common/a")
            self.answer(self.b, self.fix(self.b, base, answered=True), "common/a")
        with self.subTest("移した"):
            self.put(common__a=sound("甲の話", "甲。", x_llm_wiki_question=self.ask()))
            base = self.b.base("common/a")
            got = self.b.save(evidence(), section("move", "common/a", base=base, to="common/z"), page("common/z", title="甲の話", body="**要点**: 乙。[^log]", base=base))
            self.answer(self.b, got, "common/a", "common/z")

    def test_while_merging(self) -> None:
        with self.subTest("答えを待たずにまとめた"):
            self.answer(self.b, self.merge(self.b), "common/a", "common/b")
        with self.subTest("まとめる方は、人がいない実行が渡した"):
            self.b.env, self.b.work = ALONE, "alone"
            got = self.assertState(self.merge(self.b, "page"), "review")
            self.b.env, self.b.work = {}, "with-a-person"
            got = self.b.save(section("seen", "common/b", base=self.b.base("common/b")), draft=got.id)
            self.answer(self.b, got, "common/a", "common/b")
        with self.subTest("まとめる方に、読んだ後に付いた"):
            self.put(common__a=sound("甲の話", "甲。", status="draft", verified="[]"), common__b=sound("乙の話", "乙。"))
            bases = self.b.base("common/a"), self.b.base("common/b")
            self.later("common/a")
            self.answer(self.b, self.merge(self.b, "b", bases=bases), "common/a", "common/b")
        with self.subTest("移した質問を、もう一度残そうとした"):
            got = self.merge(self.b)
            got = self.b.save(section("question", "common/b", base=self.b.base("common/b"), text="どちらを使うか"), draft=got.id)
            self.answer(self.b, got, "common/a", "common/b")

    def test_with_a_moved_page(self) -> None:
        for name in ("a", "b"):
            with self.subTest(asked=name):
                asked = {"x_llm_wiki_question": self.ask()}
                self.put(common__a=sound("甲の話", "甲。", status="draft", verified="[]", **(asked if name == "a" else {})), common__b=sound("乙の話", "乙。", **(asked if name == "b" else {})), common__z=None)
                a, b = self.b.base("common/a"), self.b.base("common/b")
                got = self.b.save(section("move", "common/b", base=b, to="common/z"), section("retire", "common/a", base=a, to="common/z", to_base=b))
                self.answer(self.b, got, "common/a", "common/b", "common/z")


    def test_an_answer_that_was_not_one(self) -> None:
        """公開した後で、答えがまだだったと分かったら、返事のとおりに付け直せる。残す方に別の質問があれば、先にそちらを聞く。"""
        for both in (False, True):
            with self.subTest(both=both):
                done = self.assertState(self.a.approve(self.merge(self.a, "a", both)), "published")
                told = re.search(r"common/a「どちらを使うか」。.*まだなら、`show (\S+)` で読み直して、同じ文の `question (\S+)` を渡す(.*)", done)
                self.assertEqual(told.groups(), ("common/b", "common/b", "(1 ページに 1 つしか残せないので、いま残っている質問に答えが出てから)" if both else ""))
                if both:
                    self.assertState(self.a.save(section("seen", "common/b", base=self.a.base("common/b"))), "published")
                self.assertState(self.a.save(section("question", told[2], base=self.a.base(told[1]), text="どちらを使うか")), "published")
                self.assertEqual(self.asked("common/b"), "どちらを使うか")


class AloneThenPersonTest(QuestionCase):
    """人のいない実行が書いた下書きを、同じ会話のまま、人が続ける。"""

    def go_on(self, *flags: str):
        self.put(common__a=sound("甲の話", "甲。", x_llm_wiki_question=self.ask()))
        self.a.work = "one"
        got = self.assertState(self.fix(self.a, self.a.base("common/a"), args=flags), "review")
        self.assertRegex(got, r"(?m)^- 残す: common/a「どちらを使うか」\(.*公開された後に、人がいる作業で、`show` で読み直して `seen` を渡す\)$")
        self.a.env = {"CLAUDE_CODE_SESSION_ATTENDED": "1"}
        return self.assertState(self.a.save(section("seen", "common/a", base=self.a.base("common/a")), draft=got.id), "review")

    def test_the_answer_is_taken(self) -> None:
        """環境から、人が開いたと分かる(`-p` の続き)。`-p` の中で、AI が人のいない実行だと申告していても同じ。"""
        for flags in ((), ("--unattended",)):
            with self.subTest(flags=flags):
                self.a.env = ALONE
                got = self.go_on(*flags)
                self.assertIn("- 外す: common/a「どちらを使うか」", got)
                self.assertState(self.a.approve(got), "published")
                self.assertEqual(self.asked(), "")

    def test_the_answer_waits(self) -> None:
        """申告しか無ければ、人が来たのか、AI が付け忘れたのかが分からない。公開した後に渡せば外れると、返事に出す。"""
        got = self.go_on("--unattended")
        self.assertIn("- 残す: common/a「どちらを使うか」(人のいない実行が書いた下書きなので、", got)
        self.assertState(self.a.approve(got), "published")
        self.assertEqual(self.asked(), "どちらを使うか")
        self.assertState(self.a.save(section("seen", "common/a", base=self.a.base("common/a"))), "published")
        self.assertEqual(self.asked(), "")


class MergedLaterTest(MergingCase):
    """まとめるときに、質問が後から付いた・両方にある・形が合わない。"""

    def new_page(self, *names: str):
        """質問の残っている `render/<名前>` の全部を、同じ下書きで新しく書く `common/new` へまとめる。"""
        titles = {"a": "描画の順番", "c": "影の付け方"}
        self.put(**{f"render__{n}": sound(titles[n], "描画。", status="draft", verified="[]", x_llm_wiki_question=self.ask(f"質問 {n}")) for n in names}, common__new=None)
        return self.a.save(evidence(), page("common/new", title="描画の順番", body="**要点**: 描画。[^log]"), *(section("retire", f"render/{n}", base=self.a.base(f"render/{n}"), to="common/new") for n in names), maintain=True)

    def seen(self, name: str) -> str:
        return section("seen", name, base=self.a.base(name))

    def test_merging_into_a_new_page(self) -> None:
        """新しく書くページへまとめても、質問は移る。そのページには `seen` を渡せないので、質問の付いているページに渡すと言う。"""
        for answered in (False, True):
            with self.subTest(answered=answered):
                got = self.assertState(self.new_page("a"), "review")
                self.assertIn("- 残す: common/new「render/a の分: 質問 a」(人の答えが出ているなら、`show render/a` で読み直した base で、`seen render/a` を渡す)", got)
                wrong = self.assertState(self.a.save(section("seen", "common/new", base=self.a.base("render/a")), draft=got.id), "errors")
                self.assertIn("(まとめるページの質問に答えが出たのなら、そのページの `seen` を渡す)", wrong)
                got = self.assertState(self.a.save(section("remove", "seen common/new"), draft=got.id), "review")
                if answered:
                    got = self.follow(self.a, got)
                self.assertState(self.a.approve(got), "published")
                self.assertEqual((self.asked("render/a"), self.asked("common/new")), ("", "" if answered else "render/a の分: 質問 a"))

    def test_two_into_a_new_page(self) -> None:
        """質問の残っている 2 ページを、新しいページへまとめても、返事のとおりにすれば、行き止まりにならない。"""
        for answers, left in (("a", "render/c の分: 質問 c"), ("c", "render/a の分: 質問 a"), ("ac", ""), ("", None)):
            with self.subTest(answers=answers):
                got = self.assertState(self.new_page("a", "c"), "conflict")
                self.assertIn(f"`show render/c render/a` で読み、{save.HOW_TO_ASK}。答えが出た方の `seen render/c`・`seen render/a` を", got)
                self.assertIn("`remove retire render/c` と `remove page common/new`(render/a をまとめるのは続けるなら、`page` は消さずに、render/c から足した分だけを除いて、項目と本文の全部を渡し直す) で、まとめるのをやめる", got)
                got = self.a.save(*([self.seen(f"render/{n}") for n in answers] or [section("remove", "retire render/c")]), draft=got.id)
                self.assertState(self.a.approve(got), "published")
                self.assertEqual((self.asked("render/c"), self.asked("common/new")), ("", left) if answers else ("質問 c", "render/a の分: 質問 a"))

    def test_the_way_out_when_both_are_asked(self) -> None:
        """両方に質問があって止まったら、返事のとおりに、答えが出た方だけを渡しても、まとめられる。審査役には、答えの出た質問だけを見せる。"""
        shown = {"a": "common/a に残っていた質問\nどちらを使うか\n", "b": "common/b に残っていた質問\n残すか\n"}
        for answers, left in (("a", "残すか"), ("b", "common/a の分: どちらを使うか"), ("ab", "")):
            for text in ("", "page"):
                with self.subTest(answers=answers, text=text):
                    got = self.assertState(self.merge(self.a, text, both=True), "conflict")
                    self.assertIn(f"`show common/a common/b` で読み、{save.HOW_TO_ASK}。答えが出た方の `seen common/a`・`seen common/b` を", got)
                    self.assertIn(f"聞けないか、どちらの答えも無いか「分からない」なら、`remove retire common/a`{' と `remove page common/b`' if text else ''} で、まとめるのをやめる", got)
                    got = self.a.save(*(self.seen(f"common/{n}") for n in answers), draft=got.id)
                    packet = self.whole(self.a, "packet", self.assertState(got, "review").id)
                    self.assertEqual([told in packet for told in shown.values()], [n in answers for n in shown])
                    self.assertState(self.a.approve(got), "published")
                    self.assertEqual((self.asked("common/a"), self.asked("common/b")), ("", left))

    def test_a_draft_that_takes_no_answers(self) -> None:
        """人のいない実行だと申告した下書きには、答えを足すように言わない。足しても数えないので、まとめるのをやめるか、申告を付けずに渡し直す。"""
        for work in ("one", ""):  # 番号の無い道具どうしは、同じ AI とみなす
            for person in (False, True):
                with self.subTest(work=work, person=person):
                    self.a.work = work
                    self.put(common__a=sound("甲の話", "甲。", status="draft", verified="[]", x_llm_wiki_question=self.ask()), common__b=sound("乙の話", "乙。", x_llm_wiki_question=self.ask("残すか")))
                    merge = section("retire", "common/a", base=self.a.base("common/a"), to="common/b", to_base=self.a.base("common/b"))
                    got = self.assertState(self.a.save(merge, maintain=True, args=("--unattended",)), "conflict")
                    stop = f"  {save.NOT_HEARD}。`remove retire common/a` で、まとめるのをやめる"
                    self.assertIn(f"{stop}\n", got)
                    self.assertNotIn(save.HOW_TO_ASK, got)
                    back = f"。人が、いまここで答えられるなら、`discard {got.id}` で消し、`--unattended` を付けずに、もう一度全部を渡す\n"
                    wrong = self.assertState(self.a.save(self.seen("common/a"), draft=got.id), "errors")
                    self.assertRegex(wrong, rf"{save.NOT_HEARD}。`remove seen common/a` で取り消す.*{back}")
                    self.assertIn(stop + back, self.assertState(self.a.save(section("remove", "seen common/a"), draft=got.id), "conflict"))
                    if person:
                        self.a.wiki("discard", got.id)
                        self.assertState(self.a.approve(self.a.save(merge, self.seen("common/a"), maintain=True)), "published")
                    else:
                        self.assertIn(f"`discard {got.id}`", self.assertState(self.a.save(section("remove", "retire common/a"), draft=got.id), "errors"))
                    self.assertEqual((self.asked("common/a"), self.asked("common/b")), ("" if person else "どちらを使うか", "残すか"))

    def test_pages_that_cannot_be_merged(self) -> None:
        """決まりに合わず、両方を残すなら、答えも取り消すように言う。まとめる向きが逆なだけなら、答えは生かす。"""
        for one, two, undo in (("render", "net", "`remove retire render/a` と `remove seen render/a` と `remove seen net/b` で取り消す"), ("common", "common", "`remove retire common/a` で取り消す")):
            with self.subTest(one=one, two=two):
                a, b = f"{one}/a", f"{two}/b"
                self.put(**{f"{one}__a": sound("甲の話", "甲。", x_llm_wiki_question=self.ask()), f"{two}__b": sound("乙の話", "乙。", status="draft", verified="[]", x_llm_wiki_question=self.ask("残すか"))})
                got = self.a.save(section("retire", a, base=self.a.base(a), to=b, to_base=self.a.base(b)), self.seen(a), self.seen(b), maintain=True)
                self.assertIn(f"この下書きの分は、{undo}", self.assertState(got, "errors"))

    def test_giving_up_a_merge_takes_back_what_was_added(self) -> None:
        """答えが出ずにまとめるのをやめたら、残す方に足した中身も、見直した印も、公開されない。"""
        self.a.env = ALONE
        for answer, kind in (("page", "page"), ("b", "seen")):
            with self.subTest(answer=answer):
                got = self.assertState(self.merge(self.a, answer, both=True), "conflict")
                self.assertIn(f"`remove retire common/a` と `remove {kind} common/b` で、まとめるのをやめる", got)
                before = self.b.base("common/b")
                left = self.assertState(self.a.save(section("remove", "retire common/a"), section("remove", f"{kind} common/b"), draft=got.id, maintain=True), "errors")
                self.assertIn(f"`discard {got.id}`", left)
                self.assertEqual((self.b.base("common/b"), self.asked("common/a"), self.asked("common/b")), (before, "どちらを使うか", "残すか"))

    def test_giving_up_a_merge_takes_back_the_answers(self) -> None:
        """まとめるのをやめたら、一緒に渡した答えも外す。残すと、そのとおりに直していないのに、質問だけが消える。"""
        with self.subTest("読んだ後に、ほかの人が、次の質問に替えた"):
            self.put(common__a=sound("甲の話", "甲。", status="draft", verified="[]", x_llm_wiki_question=self.ask()), common__b=sound("乙の話", "乙。", x_llm_wiki_question=self.ask("残すか")))
            bases = self.b.base("common/a"), self.b.base("common/b")
            base = self.a.base("common/a")
            self.assertState(self.a.save(section("seen", "common/a", base=base), section("question", "common/a", base=base, text="次の質問")), "published")
            self.assertIn("`remove retire common/a` と `remove seen common/a` で、まとめるのをやめる", self.assertState(self.merge(self.b, "a", bases=bases), "conflict"))
        with self.subTest("残す方が、使わなくなった"):
            got = self.assertState(self.merge(self.a, "a b", both=True), "review")
            self.close(self.b, "common/b")
            undo = ["retire common/a", "seen common/a", "seen common/b"]
            got = self.assertState(self.a.approve(got), "conflict")
            self.assertIn(f"まとめるのをやめるなら {' と '.join(f'`remove {key}`' for key in undo)} で取り消す", got)
            self.assertIn(f"`discard {got.id}`", self.assertState(self.a.save(*(section("remove", key) for key in undo), draft=got.id), "errors"))
            self.assertEqual((self.asked("common/a"), self.asked("common/b")), ("どちらを使うか", "残すか"))
        with self.subTest("残す方の文章が変わった"):
            self.put(common__b=sound("乙の話", "乙。"), common__z=sound("甲の話", "甲。", status="draft", verified="[]", x_llm_wiki_question=self.ask()))
            z, b = self.b.base("common/z"), self.b.base("common/b")
            merge, seen = section("retire", "common/z", base=z, to="common/b", to_base=b), section("seen", "common/z", base=z)
            self.a.write(evidence(), page("common/b", title="乙の話", body="**要点**: 丁。[^log]", base=b))
            self.assertIn("まとめるのをやめるなら `remove retire common/z` と `remove seen common/z` で取り消す", self.assertState(self.b.save(merge, seen, maintain=True), "conflict"))
        with self.subTest("ふだんの作業では、まとめられない"):
            for more, undo in (([], ""), ([seen], " と `remove seen common/z`")):
                self.assertIn(f"`remove retire common/z`{undo} で取り消し、片方を直すか、", self.assertState(self.b.save(merge, *more, maintain=False), "errors"))

    def three(self, c_asked: bool = False) -> list[str]:
        """まとめる甲と丙、残す乙。渡すのに使う番号を返す。"""
        self.put(common__a=sound("甲の話", "甲。", status="draft", verified="[]", x_llm_wiki_question=self.ask()), common__b=sound("乙の話", "乙。", x_llm_wiki_question=self.ask("残すか")),
                 common__c=sound("丙の話", "丙。", status="draft", verified="[]", **({"x_llm_wiki_question": self.ask("丙も使うか")} if c_asked else {})))
        return [self.a.base(f"common/{name}") for name in "abc"]

    def merged(self, at: str, base: str) -> str:
        return page(at, title="乙の話", body="**要点**: 甲と乙と丙。[^log]", base=base)

    def test_giving_up_a_merge_into_a_page_that_moves(self) -> None:
        """残す方を、同じ下書きで移すときも、前に移されていて `to` が前の場所のときも、今の場所で案内する。"""
        for before in (False, True):
            with self.subTest(before=before):
                a, b, _ = self.three()
                self.a.env = {}
                move = section("move", "common/b", base=b, to="common/z")
                if before:
                    self.assertState(self.a.save(move, maintain=True), "published")
                self.a.env = ALONE
                got = self.a.save(evidence(), section("retire", "common/a", base=a, to="common/b"), self.merged("common/z", self.a.base("common/z") if before else b), *([] if before else [move]), maintain=True)
                self.assertIn("`remove retire common/a` と `remove page common/z` で、まとめるのをやめる", self.assertState(got, "conflict"))

    def test_giving_up_one_of_the_merges(self) -> None:
        """何ページかをまとめるとき、どれをやめても、全部やめても、足した中身の外し方が分かる。"""
        keep = "(common/%s をまとめるのは続けるなら、`page` は消さずに、common/%s から足した分だけを除いて、項目と本文の全部を渡し直す)"
        self.a.env = ALONE
        for c_asked in (False, True):
            with self.subTest(c_asked=c_asked):
                a, b, c = self.three(c_asked)
                got = self.assertState(self.a.save(evidence(), section("retire", "common/a", base=a, to="common/b"), section("retire", "common/c", base=c, to="common/b"), self.merged("common/b", b), maintain=True), "conflict")
                self.assertIn(f"`remove retire common/a` と `remove page common/b`{keep % ('c', 'a')} で、まとめるのをやめる", got)
                self.assertEqual(f"`remove retire common/c` と `remove page common/b`{keep % ('a', 'c')} で、まとめるのをやめる" in got, c_asked)
                gone = [section("remove", f"{kind} common/{name}") for kind, name in (("retire", "a"), ("retire", "c"), ("page", "b"))]
                self.assertIn(f"`discard {got.id}`", self.assertState(self.a.save(*gone, draft=got.id, maintain=True), "errors"))

    def test_going_on_with_the_other_merge(self) -> None:
        """片方だけをまとめるのを続けるときは、残す方の質問の答えも、そのまま使う。"""
        for text in (True, False):
            with self.subTest(text=text):
                a, b, c = self.three(c_asked=True)
                got = self.assertState(self.a.save(*([evidence(), self.merged("common/b", b)] if text else []), *(section("retire", f"common/{name}", base=base, to="common/b", to_base=b) for name, base in (("a", a), ("c", c))), section("seen", "common/b", base=b), maintain=True), "conflict")
                self.assertIn("`remove retire common/c` と " + ("`remove page common/b` と " if text else "") + "`remove seen common/b`(common/a をまとめるのは続けるなら、"
                              + ("`page` と `seen` は消さずに、common/c から足した分だけを除いて、項目と本文の全部を渡し直す)" if text else "`seen` は消さない)"), got)
                got = self.a.save(section("remove", "retire common/c"), *([self.merged("common/b", b)] if text else []), draft=got.id)
                self.assertState(self.a.approve(got), "published")
                self.assertEqual([self.asked(f"common/{name}") for name in "abc"], ["", "common/a の分: どちらを使うか", "丙も使うか"])

    def test_the_kept_page_of_two_merges_is_closed(self) -> None:
        """2 ページをまとめる先が使わなくなったら、どちらの案内も、足した中身を外すように言う。"""
        a, b, c = self.three()
        got = self.a.save(evidence(), section("retire", "common/a", base=a, to="common/b"), section("retire", "common/c", base=c, to="common/b"), self.merged("common/b", b), section("seen", "common/b", base=b), maintain=True)
        self.close(self.b, "common/b")
        got = self.assertState(self.a.approve(got), "conflict")
        for name in "ac":
            self.assertIn(f"まとめるのをやめるなら `remove retire common/{name}` と `remove page common/b` と `remove seen common/b`(", got)

    def test_merging_with_a_question_nobody_had_read(self) -> None:
        """読んだ後に、廃止する方に付いた質問は、残す方の質問に答えていても、消えずに移る。答えの出た方は、審査役にも、返事にも出る。"""
        for answer in ("b", "page b"):
            with self.subTest(answer=answer):
                self.put(common__a=sound("甲の話", "甲。", status="draft", verified="[]"), common__b=sound("乙の話", "乙。", x_llm_wiki_question=self.ask("残すか")))
                bases = self.b.base("common/a"), self.b.base("common/b")
                self.assertState(self.a.save(section("question", "common/a", base=self.a.base("common/a"), text="後の質問"), maintain=True), "published")
                got = self.assertState(self.merge(self.b, answer, bases=bases), "review")
                self.assertIn("common/b に残っていた質問\n残すか\n", self.whole(self.b, "packet", got.id))
                done = self.assertState(self.b.approve(got), "published")
                for told in (self.KEPT + "common/b「common/a の分: 後の質問」", self.GONE + "common/b「残すか」"):
                    self.assertIn(told, done)
                self.assertEqual(self.asked("common/b"), "common/a の分: 後の質問")

    def test_asking_again_while_merging(self) -> None:
        """答えが出たと伝えた質問と同じ文の `question` を、残す方に渡したら、答えが出たのかを決めてもらう。移した後の文でも同じ。"""
        for text, page_, undo, left in (("どちらを使うか", "a", "question", ""), ("common/a の分: どちらを使うか", "a", "seen", "common/a の分: どちらを使うか"), ("残すか", "b", "question", "")):
            with self.subTest(text=text):
                got = self.assertState(self.merge(self.a, "a b", both=True), "review")
                got = self.assertState(self.a.save(section("question", "common/b", base=self.a.base("common/b"), text=text), draft=got.id), "errors")
                self.assertIn(f"`remove question common/b`、まだなら `remove seen common/{page_}`", got)
                got = self.a.save(section("remove", "question common/b" if undo == "question" else f"seen common/{page_}"), draft=got.id)
                self.assertState(self.a.approve(got), "published")
                self.assertEqual((self.asked("common/a"), self.asked("common/b")), ("", left))

    def test_an_answer_read_before_someone_else_fixed_the_page(self) -> None:
        """どちらのページをほかの人が直した後でも、文章だけを読み直して渡せば、前に渡した答えは届く。"""
        fix = lambda name, title, text, base: page(name, title=title, body=f"**要点**: {text}[^log]", base=base)
        for name, title in (("common/b", "乙の話"), ("common/z", "甲の話")):
            with self.subTest(fixed=name):
                self.put(common__z=sound("甲の話", "甲。", status="draft", verified="[]", x_llm_wiki_question=self.ask()), common__b=sound("乙の話", "乙。"))
                z, b = self.b.base("common/z"), self.b.base("common/b")
                self.a.write(evidence(), fix(name, title, "丙。", self.a.base(name)))
                got = self.b.save(evidence(), fix("common/b", "乙の話", "甲と乙。", b), section("retire", "common/z", base=z, to="common/b"), section("seen", "common/z", base=z), maintain=True)
                again = fix("common/b", "乙の話", "甲と丙。", self.b.base("common/b")) if name == "common/b" else section("retire", "common/z", base=self.b.base("common/z"), to="common/b")
                got = self.b.save(again, draft=self.assertState(got, "conflict").id)
                self.assertIn("- 外す: common/z「どちらを使うか」(人の答えがまだなら、`remove seen common/z` で取り消す)", self.assertState(got, "review"))
                self.assertState(self.b.approve(got), "published")
                self.assertEqual((self.asked("common/z"), self.asked("common/b")), ("", ""))

    def test_a_question_in_a_wrong_form(self) -> None:
        """道具を通さずに付いた、形の合わない質問があっても、自動の見直しは、文章を直せて、まとめられる。質問だけでは挙げ続けない。"""
        wrong, form = self.ask("長" * 301), "点検のエラー: x-llm-wiki-question"
        self.put(common__a=sound("甲の話", "甲。", x_llm_wiki_question=wrong))
        self.assertIn(form, self.a.wiki("maintain"))
        self.a.env = ALONE
        self.assertNotIn(form, self.a.wiki("maintain"))
        self.assertState(self.a.approve(self.fix(self.a, self.a.base("common/a"), maintain=True)), "published")
        self.assertEqual((len(self.asked()), "乙。" in self.world.read("common/a")), (301, True))
        self.assertState(self.a.save(section("seen", "common/a", base=self.a.base("common/a")), maintain=True), "published")
        self.assertNotRegex(self.a.wiki("maintain"), r"(?m)^\d+\. common/a")
        self.put(common__a=sound("甲の話", "甲。", status="draft", verified="[]", x_llm_wiki_question=wrong), common__b=sound("乙の話", "乙。"))
        bases = self.a.base("common/a"), self.a.base("common/b")
        self.assertState(self.a.approve(self.merge(self.a, "page", bases=bases)), "published")
        self.assertEqual(len(self.asked("common/b")), 301)
        self.a.env = {}
        self.assertState(self.a.save(section("seen", "common/b", base=self.a.base("common/b"))), "published")
        self.assertEqual(self.asked("common/b"), "")
        # 聞くことが書かれていないものは、だれが直しても外れる
        for broken in ('"どちら"', f'{{ text: "", at: "{NOW}", x-llm-wiki-user: "mio" }}'):
            self.put(common__c=sound("丙の話", "丙。", x_llm_wiki_question=broken))
            self.assertState(self.a.approve(self.a.save(evidence(), page("common/c", title="丙の話", body="**要点**: 丁。[^log]", base=self.a.base("common/c")))), "published")
            self.assertIsNone(self.world.doc("common/c").get(X_QUESTION))


class FarTest(Case):
    """ほかのページのことを引くのに、長く待たない。"""

    def setUp(self) -> None:
        super().setUp()
        self.names = [f"common/p{i}" for i in range(4)]
        self.put(**{f"common__p{i}": sound(f"題{i}", f"話{i}。") for i in range(4)})
        self.b.wiki("show", *self.names)
        self.put(common__x=sound("新しい話", "x。\n\n> ⚠️ 矛盾: [題0](p0.md)とも書いてある。"), common__y=sound("別の話", "y。"))
        self.b.admin("scopes")  # ページの一覧だけが新しくなる

    @contextmanager
    def fetches(self, lost: bool = False):
        """中身を取り寄せた回数分の、時間切れまでの秒数。"""
        waits, real = [], Repo.git

        def watch(repo: Repo, *args: str, **kwargs):
            if "fetch" in args and "--stdin" in args:
                waits.append(kwargs["timeout"])
                if lost:
                    raise GitError(args, -1, "待っても終わらなかった")
            return real(repo, *args, **kwargs)
        with mock.patch.object(Repo, "git", watch):
            yield waits

    def test_a_server_that_never_answers(self) -> None:
        with self.fetches(lost=True) as waits:
            for _ in range(2):  # 間に合わなかった後しばらくは、待ちもしない
                shown = self.b.wiki("show", *self.names)
                self.assertEqual([f"話{i}。" in shown for i in range(4)], [True] * 4)
                self.assertNotIn("食い違うと書いてある", shown)
        self.assertEqual(waits, [QUIET_WAIT])

    def test_offline(self) -> None:
        self.offline(True)
        with self.fetches() as waits:
            self.b.wiki("search", "題0")
            waits.clear()
            for _ in range(2):
                self.assertIn("話0。", self.b.wiki("show", *self.names))
        self.assertEqual(waits, [])

    def test_the_other_side_is_still_told(self) -> None:
        with self.fetches() as waits:
            shown = self.b.wiki("show", *self.names)
        self.assertEqual(waits, [QUIET_WAIT])
        self.assertRegex(shown, r"決着していない矛盾: .*common/x")

    def test_when_only_sending_is_refused(self) -> None:
        """出すのだけを断られているなら、つながっているので、取り寄せる。"""
        git("config", "receive.maxInputSize", "1", cwd=self.world.remote)
        self.assertState(self.b.save(section("question", "common/p1", base=self.b.base("common/p1"), text="残すか")), "pending")
        git("config", "--unset", "receive.maxInputSize", cwd=self.world.remote)
        self.put(common__v=sound("後の話", "v。\n\n> ⚠️ 矛盾: [題2](p2.md)とも書いてある。"))
        git("config", "receive.maxInputSize", "1", cwd=self.world.remote)
        self.b.repo.update_state(fetched=0)  # 取り込んでから、しばらくたった
        with self.fetches() as waits:
            shown = self.b.wiki("show", "common/p2")
        state = self.b.repo.state()
        self.assertEqual((bool(state.get("unsynced")), state["retry_after"] > time.time()), (False, True))
        self.assertEqual(waits, [QUIET_WAIT])
        self.assertRegex(shown, r"決着していない矛盾: .*common/v")

    def test_a_short_fetch_does_not_start_the_upkeep(self) -> None:
        calls, real = [], Repo.git

        def watch(repo: Repo, *args: str, **kwargs):
            if "fetch" in args:
                calls.append(("--no-auto-maintenance" in args, kwargs.get("timeout") == QUIET_WAIT))
            return real(repo, *args, **kwargs)
        with mock.patch.object(Repo, "git", watch):
            self.b.wiki("show", *self.names)
            self.assertIn((True, True), calls)
            self.put(common__z=sound("また別の話", "z。"), common__w=sound("さらに別の話", "w。"))
            self.b.admin("scopes")
            self.b.wiki("search", "題0")
        self.assertIn((False, False), calls)
        self.assertNotIn((True, False), calls)
        self.assertNotIn((False, True), calls)


class CountTest(Case):
    """使わないページと、未点検のページの数え方。"""

    def test_closed_pages_do_not_crowd_out_a_twin(self) -> None:
        self.put(common__one=sound("Gradle のキャッシュが壊れて止まる", "甲。"), **{f"net__p{i}": sound(f"Gradle のキャッシュが壊れる {i}", "乙。") for i in range(35)})
        self.a.admin("close-scope", "net", "--why", WHY, "--yes")
        got = self.assertState(self.a.save(evidence(), page("common/new", title="Gradle のキャッシュが壊れる", keywords="gradle")), "similar")
        self.assertIn("common/one", got)

    def test_broad_tags_count_only_pages_that_can_be_fixed(self) -> None:
        bare = {f"wiki/common/u{i:03}.md": f'---\ntype: "Finding"\ntitle: "未{i}"\ntags: ["{"wide" if i < 30 else f"t{i}"}"]\n---\n# 未{i}\n\nx\n' for i in range(60)}
        self.world.seed({OTHER: PROOF % "ok", **bare, **{f"wiki/common/p{i:03}.md": sound(f"題{i}番", f"話{i}。", tags='["own%d"]' % i) for i in range(60)}})
        lint = self.a.wiki("lint")  # 合わせると 120 ページだが、下書きと確定は 60
        self.assertNotIn("広すぎて", lint)
        self.assertNotIn("`wide`」", self.a.guide("ingest"))
        self.assertNotIn("広すぎるので、新しく付けないタグ", self.a.guide("ingest"))

    def test_the_tag_itself_is_not_a_similar_one(self) -> None:
        self.put(common__a=sound("甲の話", "甲。", tags='["linker", "linked"]'))
        got = self.a.wiki("search", "どこにも無い語zz", "--tag", "linkers")
        self.assertRegex(got, r"似た名前のタグ: .*linked")
        self.assertNotRegex(got, r"似た名前のタグ: .*linker\b")


class ShutScreenTest(ScreenCase):
    """閉じた scope と、画面の返事・設定。"""

    def test_the_change_is_told(self) -> None:
        self.put(net__a=sound("影の話", "影。"))
        self.a.admin("close-scope", "net", "--why", WHY, "--yes")
        first = views.changes(self.library(), limit=2)
        self.assertEqual([(c["files"], c["home"]) for c in first[:1]], [([], True)])
        self.assertFalse(first[1]["home"])

    def test_a_page_that_cannot_be_read_is_still_closed(self) -> None:
        self.put(net__a=sound("影の話", "影。"))
        self.a.admin("close-scope", "net", "--why", WHY, "--yes")
        with self.world.out_of_reach("net/a"):
            library = Library(Session(url=self.world.url, latest=True))
        self.assertEqual(library.states["wiki/net/a.md"], "deprecated")

    def test_closed_pages_are_not_recommended(self) -> None:
        mark = f'{{ by: "claude-code/x", at: "{NOW}", x-llm-wiki-user: "alice", why: "{WHY}" }}'
        shut = dict(status="deprecated", x_llm_wiki_closed=mark, tags='["shadow"]')
        self.put(common__a=sound("影の話", "影。[丙](c.md)", tags='["shadow"]'), common__b=sound("乙の話", "乙。", **shut), common__c=sound("丙の話", "丙。", **shut), common__d=sound("丁の話", "丁。", tags='["shadow"]'))
        library = self.library()
        got = {row["path"]: [kind for kind, *_ in row["why"]] for row in Related(library).around("wiki/common/a.md", {"wiki/common/a.md": {"wiki/common/b.md": 1.0, "wiki/common/d.md": 1.0, "wiki/common/none.md": 1.0}})}
        self.assertNotIn("common/b", got)
        self.assertEqual(got["common/c"], ["link"])
        self.assertIn("tag", got["common/d"])

    def test_the_project_cannot_start_using_it(self) -> None:
        self.put(net__a=sound("影の話", "影。"))
        folder = self.world.dir / "somewhere"
        folder.mkdir()
        project = {"do": "project", "folder": str(folder), "wiki": self.world.url, "write": ""}
        self.assertTrue(self.ask(**project, scope="net", yes=True)["exists"])
        self.a.admin("close-scope", "net", "--why", WHY, "--yes")
        self.assertEqual(self.ask(do="wiki", wiki=self.world.url)["shut"], ["net"])
        # 前からそうなっているプロジェクトの、ほかの設定は変えられる
        self.assertTrue(self.ask(**{**project, "write": "ask"}, scope="net", yes=True)["changed"])
        self.ask(**project, scope="render", yes=True)
        self.assertRaisesRegex(WikiError, "open-scope net", self.ask, **project, scope="net")
        self.assertIn("open-scope net", self.assertState(self.a.admin("setup-project", "--dir", str(folder), "--scope", "net"), "errors"))
        self.a.admin("open-scope", "net", "--yes")
        self.assertTrue(self.ask(**project, scope="net")["changed"])

    def ask(self, yes: bool = False, **wanted) -> dict:
        return settings.handle({**wanted, "yes": yes})
