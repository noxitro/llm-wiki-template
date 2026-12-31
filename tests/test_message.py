"""ページのリポジトリに残る、コミットの文。形・今あるページを直す理由・読んだ側が動く書き方。"""
from __future__ import annotations

import re
import unittest
from typing import Callable
from unittest import mock

from helpers import BY, Pc, Reply, WikiTest, evidence, git, page, section
from test_check import FAKE_KEY
from llm_wiki import check
from llm_wiki.apply import Outcome
from llm_wiki.publish import VERBS, _still, message, places
from llm_wiki.save import DONE

FOO, TITLE = "common/build/foo", "foo のリンクが止まる"
WHY = "3.3 では bar.lib が要らなくなったので、版ごとに分けた。"
SHADOW = {"title": "影がちらつく", "description": "影は 1 フレーム遅れる。", "keywords": "shadow"}


class Pages(dict):
    """message に渡す、場所 → 中身だけの木。"""
    read = dict.get


class MessageCase(WikiTest):
    def setUp(self) -> None:
        super().setUp()
        self.a, self.b = self.world.pc("alice"), self.world.pc("bob")

    def assertNote(self, *lines: str) -> None:
        """最後のコミットの文の、末尾の記録より前。"""
        self.assertEqual(git("log", "-1", "--format=%B", "main", cwd=self.world.remote).split("\n\nWiki-Change: ")[0], "\n".join(lines))

    def stem(self, name: str = FOO) -> str:
        return self.world.doc(name).get("sources")[0]["id"]

    def ask(self, text: str, name: str = FOO) -> None:
        """人が見ていない見直しで、ページに質問を残す。"""
        self.a.env = {"CLAUDE_CODE_SESSION_ATTENDED": "0"}
        self.assertState(self.a.save(section("question", name, base=self.a.base(name), text=text), maintain=True), "published")
        self.a.env = {}


class PageTest(MessageCase):
    def test_a_new_page_says_what_it_is_about(self) -> None:
        self.a.write(evidence(), evidence("ok", title="bar.lib も足した出力"), page(body="**要点**: 止まる。[^log] bar.lib で通る。[^ok]"))
        self.assertNote(f"wiki: 新しく書く「{TITLE}」", "", "foo には bar.lib が要る。", "", f"- 新しく書く: {FOO}", "  根拠: ビルドの出力 / bar.lib も足した出力")

    def test_the_answer_has_a_word_for_each(self) -> None:
        """公開した後の返事にも、呼び名のどれにも、言い方がある。無いのは、知らせが別に言うものと、管理の操作だけ。"""
        self.assertEqual(VERBS.keys() ^ DONE.keys(), {"leave", "question", "answered", "shut", "unshut", "scope", "init", "purge"})

    def test_an_edit_says_why(self) -> None:
        self.a.write(evidence(), page())
        self.a.write(evidence("new", title="3.3 で試した出力"), page(base=self.a.base(FOO), title="foo 3.2 のリンクが止まる", body=f"**要点**: 3.2 は要る。[^{self.stem()}] 3.3 は要らない。[^new]", why=WHY))
        # 題名は直した後のもの。前からある根拠は、足していないので出さない
        self.assertNote("wiki: 直す「foo 3.2 のリンクが止まる」", "", WHY, "", f"- 直す: {FOO}", "  根拠: 3.3 で試した出力")

    def test_an_edit_that_keeps_the_text(self) -> None:
        """タグや日数だけ・行き先の無くなったリンクだけの直しは、文章の直しと見分けられる。理由は、書かなくても通る。"""
        self.a.write(evidence(), page("common/gone", title="音が途切れる", keywords="gone"))
        self.a.write(evidence(), page(body="**要点**: [前](/common/gone.md) を見る。[^log]"))
        for fields in ({"tags": "linker"}, {"keywords": "abi"}):
            with self.subTest(fields=fields):
                self.assertState(self.a.save(section("page", FOO, base=self.a.base(FOO), **fields)), "published")
                self.assertNote(f"wiki: タグや日数を直す「{TITLE}」", "", f"- タグや日数を直す: {FOO}")
        self.a.admin("purge", "common/gone", "--yes")
        for fields, *lines in (({}, f"wiki: リンクを直す「{TITLE}」", "", f"- リンクを直す: {FOO}"),
                               ({"tags": "msvc"}, f"wiki: リンクを直す「{TITLE}」(ほか 1 件)", "", f"- リンクを直す: {FOO}「{TITLE}」", f"- タグや日数を直す: {FOO}「{TITLE}」")):
            with self.subTest(fields=fields):
                self.world.seed({f"wiki/{FOO}.md": self.world.read(FOO).replace("前 を見る", "[前](/common/gone.md) を見る")})
                self.assertState(self.a.save(section("page", FOO, base=self.a.base(FOO), **fields) + f"\n---\n**要点**: 前 を見る。[^{self.stem()}]"), "published")
                self.assertNote(*lines)

    def test_a_check(self) -> None:
        self.a.write(evidence(), page(recheck_when="foo 4.0 が出たとき"))
        self.assertState(self.b.verify(FOO), "published")
        self.assertNote(f"wiki: 確かめて、確定にする「{TITLE}」", "", f"- 確かめて、確定にする: {FOO}", "  根拠: ビルドの出力")
        c = self.world.pc("carol")
        c.now = "2026-12-25T10:00:00Z"
        self.assertState(c.verify(FOO, "more"), "published")  # きっかけが起きて、期限の前に確かめ直した。もう確定なので、期限が延びるだけ
        self.assertNote(f"wiki: 確かめる「{TITLE}」", "", f"- 確かめる: {FOO}", "  根拠: ビルドの出力")

    def test_a_page_that_moves_or_is_closed(self) -> None:
        self.a.write(evidence("two"), page("common/two", body="**要点**: 影。[^two]", **SHADOW))
        self.assertState(self.a.save(section("move", "common/two", base=self.a.base("common/two"), to="render/two")), "published")
        self.assertNote("wiki: 移す「影がちらつく」", "", "- 移す: common/two → render/two")
        asked = self.assertState(self.a.save(section("close", "render/two", base=self.a.base("render/two"), why="影の仕組みを変えた。")), "ask")
        self.assertState(self.a.wiki("save", "--id", asked.id, "--answered", stdin=""), "published")
        self.assertNote("wiki: 使わないことにする「影がちらつく」", "", "影の仕組みを変えた。", "", "- 使わないことにする: render/two")
        self.assertState(self.a.save(section("reopen", "render/two", base=self.a.base("render/two"))), "published")
        self.assertNote("wiki: また使う「影がちらつく」", "", "- また使う: render/two")

    def test_a_question_for_a_person(self) -> None:
        self.a.write(evidence(), page())
        self.ask("甲と乙の、どちらを残すか")
        self.assertNote(f"wiki: 人に聞くことを残す「{TITLE}」", "", "甲と乙の、どちらを残すか", "", f"- 人に聞くことを残す: {FOO}")

    def test_several_pages_at_once(self) -> None:
        """2 つ以上なら、ページごとに、題名・理由・根拠を並べる。"""
        self.a.write(evidence(), page())
        self.a.write(evidence("two", title="影の出力"), page("common/two", body="**要点**: 影。[^two]", **SHADOW), page(base=self.a.base(FOO), body=f"**要点**: bar.lib と baz.lib が要る。[^{self.stem()}]", why=WHY))
        self.assertNote("wiki: 新しく書く「影がちらつく」(ほか 1 件)", "",
                        "- 新しく書く: common/two「影がちらつく」", "  影は 1 フレーム遅れる。", "  根拠: 影の出力",
                        f"- 直す: {FOO}「{TITLE}」", f"  {WHY}")

    def test_pages_put_together(self) -> None:
        self.a.write(evidence(), page())
        self.a.write(evidence(), page("common/two", title="32 ビット版のビルドが落ちる", description="x86 の話。", keywords="x86"))
        self.a.write(page(base=self.a.base(FOO), body=f"**要点**: bar.lib が要る。[^{self.stem()}] 32 ビット版も同じ。[^{self.stem('common/two')}]", why="重なっていたページの、32 ビット版の話を足した。"),
                     section("retire", "common/two", base=self.a.base("common/two"), to=FOO))
        self.assertNote(f"wiki: 直す「{TITLE}」(ほか 1 件)", "",
                        f"- 直す: {FOO}「{TITLE}」", "  重なっていたページの、32 ビット版の話を足した。",
                        f"- まとめる: common/two → {FOO}「32 ビット版のビルドが落ちる」")


class WrittenCase(MessageCase):
    """alice の書いたページが、1 つある。"""

    def setUp(self) -> None:
        super().setUp()
        self.a.write(evidence(), page())


class LeftOutTest(WrittenCase):
    """したことと、点検か審査を通した文字だけを書く。公開した後は直せない。"""

    def later(self, send: Callable[[], Reply], meanwhile: Callable[[], Reply], who: Pc | None = None) -> None:
        """who(ふつうは alice)が出す分(send)がつながらずに残り、ほかの人の分(meanwhile)が先に入って、後で送り直される。"""
        gone, who = self.world.dir / "gone", who or self.a
        self.world.remote.rename(gone)
        self.assertState(send(), "pending")
        gone.rename(self.world.remote)
        self.assertState(meanwhile(), "published")
        who.repo.update_state(retry_after=0)
        who.wiki("search", "x")

    def test_a_check_that_did_not_count(self) -> None:
        """数えなかった確かめた記録は、したことにも、根拠にも書かない。その根拠は置かれず、点検も通っていない。"""
        self.assertState(self.b.verify(FOO), "published")
        for pc, told, tag in ((self.a, "今の文章を書いた本人なので、確かめた記録は足さない", "linker"), (self.world.pc("carol"), "すでに確定していて期限内なので、足さない", "abi")):
            with self.subTest(told=told):
                base = pc.base(FOO)
                reply = pc.save(evidence("more", title=f"鍵は {FAKE_KEY} だった"), section("verify", FOO, base=base, evidence="more"), section("page", FOO, base=base, tags=tag))
                self.assertIn(told, self.assertState(reply, "published"))
                self.assertNote(f"wiki: タグや日数を直す「{TITLE}」", "", f"- タグや日数を直す: {FOO}")

    def test_an_edit_that_changed_nothing(self) -> None:
        """今と同じタグを渡しただけの直しは、確かめた記録と一緒でも、数えない。"""
        base = self.b.base(FOO)
        self.assertState(self.b.approve(self.b.save(evidence("ok"), section("verify", FOO, base=base, evidence="ok"), section("page", FOO, base=base, tags="msvc"))), "published")
        self.assertNote(f"wiki: 確かめて、確定にする「{TITLE}」", "", f"- 確かめて、確定にする: {FOO}", "  根拠: ビルドの出力")

    def test_what_someone_did_first(self) -> None:
        """出すのを待つ間に、ほかの人が先に済ませていた分は、数えない。"""
        def close(pc, *names: str) -> str:
            return self.assertState(pc.save(*(section("close", name, base=pc.base(name), why=f"{name} の理由") for name in names)), "ask").id
        self.a.write(evidence("two"), page("common/two", body="**要点**: 影。[^two]", **SHADOW))
        both = close(self.a, FOO, "common/two")
        self.later(lambda: self.a.wiki("save", "--id", both, "--answered", stdin=""), lambda: self.b.wiki("save", "--id", close(self.b, FOO), "--answered", stdin=""))
        self.assertNote("wiki: 使わないことにする「影がちらつく」", "", "common/two の理由", "", "- 使わないことにする: common/two")

    def test_the_place_it_went_to(self) -> None:
        """待つ間に相手のページが動いていたら、頼まれた場所ではなく、実際に入った場所を書く。"""
        def later(reply: Reply, name: str, to: str) -> None:
            token = self.a.review(reply)
            self.later(lambda: self.a.approve(reply, token), lambda: self.b.save(section("move", name, base=self.b.base(name), to=to)))
        self.b.write(evidence("two"), page("common/two", body="**要点**: 影。[^two]", **SHADOW))
        later(self.a.save(evidence("more", title="影を見直した出力"), section("verify", "common/two", base=self.a.base("common/two"), evidence="more")), "common/two", "render/two")
        self.assertNote("wiki: 根拠だけを残す「影がちらつく」", "", "- 根拠だけを残す: render/two", "  根拠: 影を見直した出力", "", "今のページに合わず、入れなかった操作: 確かめる common/two")
        later(self.a.save(section("retire", "render/two", base=self.a.base("render/two"), to=FOO, to_base=self.a.base(FOO))), FOO, "common/build/bar")
        self.assertNote("wiki: まとめる「影がちらつく」", "", "- まとめる: render/two → common/build/bar")

    def test_an_answer_that_came_late(self) -> None:
        """待つ間に文章が変わって外せなかった質問も、見直しとは書かない。"""
        self.ask("甲と乙の、どちらを残すか")
        draft = (section("seen", FOO, base=self.a.base(FOO)), evidence("two", title="影の出力"), page("common/two", body="**要点**: 影。[^two]", **SHADOW))
        reply = self.a.save(*draft)
        token = self.a.review(reply)
        self.later(lambda: self.a.approve(reply, token), lambda: self.b.approve(self.b.save(section("page", FOO, base=self.b.base(FOO), description="直した説明。", why=WHY))))
        self.assertNote("wiki: 新しく書く「影がちらつく」", "", "影は 1 フレーム遅れる。", "", "- 新しく書く: common/two", "  根拠: 影の出力", "", f"今のページに合わず、入れなかった操作: 答えの済んだ質問を外す {FOO}")

    def test_evidence_that_is_not_needed(self) -> None:
        """文章の直しと一緒の seen は、使われていない根拠の印を外すだけ。新しい文章は、まだ見直していない。"""
        def edit(what: str, *rest: str, **kwargs: bool) -> Reply:
            return self.a.approve(self.a.save(page(base=self.a.base(FOO), body=f"**要点**: {what} が要る。[^{self.stem()}]", why=f"{what} だと分かった。"), *rest, **kwargs))
        reply = self.b.save(evidence("ok"), section("verify", FOO, base=self.b.base(FOO), evidence="ok"))
        token = self.b.review(reply)
        self.later(lambda: self.b.approve(reply, token), lambda: edit("baz.lib"), self.b)  # 確かめた文章が変わっていたので、根拠だけがページに残る
        self.assertState(edit("qux.lib", section("seen", FOO, base=self.a.base(FOO)), maintain=True), "published")
        self.assertNote(f"wiki: 直す「{TITLE}」(ほか 1 件)", "", f"- 直す: {FOO}「{TITLE}」", "  qux.lib だと分かった。", f"- 使わない根拠の印を外す: {FOO}「{TITLE}」")

    def test_a_reason_nobody_reviewed(self) -> None:
        """理由を書くのは、文章を直したページの分だけ。タグだけの直しに付いた理由は、審査役に見せていない。"""
        self.assertState(self.a.save(section("page", FOO, base=self.a.base(FOO), tags="linker", why="タグをそろえた。")), "published")
        self.assertNote(f"wiki: タグや日数を直す「{TITLE}」", "", f"- タグや日数を直す: {FOO}")
        self.a.write(evidence("two", title="影の出力"), page("common/two", body="**要点**: 影。[^two]", **SHADOW), section("page", FOO, base=self.a.base(FOO), tags="msvc", why="タグを戻した。"))
        self.assertNote("wiki: 新しく書く「影がちらつく」(ほか 1 件)", "",
                        "- 新しく書く: common/two「影がちらつく」", "  影は 1 フレーム遅れる。", "  根拠: 影の出力", f"- タグや日数を直す: {FOO}「{TITLE}」")

    def test_a_title_that_would_not_pass(self) -> None:
        """道具を通さずに入った題名は、点検に通らないことがある。そのときは、場所で呼ぶ。"""
        self.world.seed({f"wiki/{FOO}.md": self.world.read(FOO).replace(TITLE, "taro@example.co.jp に聞いた話")})
        self.assertState(self.a.save(section("page", FOO, base=self.a.base(FOO), tags="linker")), "published")
        self.assertNote(f"wiki: タグや日数を直す「{FOO}」", "", f"- タグや日数を直す: {FOO}")


class TurnedTest(WrittenCase):
    """頼まれた操作の名前ではなく、ページのどこが変わったかを書く。"""

    def by_hand(self, pattern: str, new: str) -> None:
        """道具を通さずに、ページを書き替える。"""
        text = re.sub(pattern, new, was := self.world.read(FOO), flags=re.MULTILINE)
        self.assertNotEqual(text, was)
        self.world.seed({f"wiki/{FOO}.md": text})

    def leaves_alone(self, told: str, kind: str, **fields: str) -> None:
        """手で直したページに、することの無い操作を渡しても、項目の並びをそろえるだけのコミットは作らない。"""
        self.by_hand(r"(?s)\A---\n(.+?\n)(.*?)---\n", r"---\n\2\1---\n")
        before = self.world.commits()
        self.assertIn(told, self.a.save(section(kind, FOO, base=self.a.base(FOO), **fields)))
        self.assertEqual(self.world.commits(), before)

    def test_a_question_that_was_answered(self) -> None:
        """ふだんの作業の seen は、答えの済んだ質問を外すだけ。見直したとは書かない。"""
        self.ask("甲と乙の、どちらを残すか")
        self.assertState(self.a.save(section("seen", FOO, base=self.a.base(FOO))), "published")
        self.assertNote(f"wiki: 答えの済んだ質問を外す「{TITLE}」", "", "甲と乙の、どちらを残すか", "", f"- 答えの済んだ質問を外す: {FOO}")
        self.leaves_alone("質問は付いていない", "seen")
        self.a.now = "2026-12-23T10:00:00Z"
        self.ask("丙は要るか")
        self.a.now = "2026-12-24T10:00:00Z"
        self.assertState(self.a.save(section("seen", FOO, base=self.a.base(FOO)), maintain=True), "published")  # 見直しの作業の seen は、見直した印も付ける
        self.assertNote(f"wiki: 見直す「{TITLE}」(ほか 1 件)", "", f"- 見直す: {FOO}「{TITLE}」", f"- 答えの済んだ質問を外す: {FOO}「{TITLE}」", "  丙は要るか")

    def test_an_answer_put_in_the_text(self) -> None:
        """人の答えのとおりに文章を直し、`seen` も渡すと、質問も外れる。直しただけなら残るので、外したとは書かない。"""
        self.ask("甲と乙の、どちらを残すか")
        self.assertState(self.a.approve(self.a.save(section("page", FOO, base=self.a.base(FOO), description="書き方を直した。", why="読みにくかった。"))), "published")
        self.assertNote(f"wiki: 直す「{TITLE}」", "", "読みにくかった。", "", f"- 直す: {FOO}")
        base = self.a.base(FOO)
        self.assertState(self.a.approve(self.a.save(section("page", FOO, base=base, description="甲だけを残した。", why="甲を残すと決めた。"), section("seen", FOO, base=base))), "published")
        self.assertNote(f"wiki: 直す「{TITLE}」(ほか 1 件)", "", f"- 直す: {FOO}「{TITLE}」", "  甲を残すと決めた。", f"- 答えの済んだ質問を外す: {FOO}「{TITLE}」", "  甲と乙の、どちらを残すか")

    def test_an_answer_that_put_pages_together(self) -> None:
        """まとめて無くなるページに残っていた質問も、人の答えが出てまとめたなら、外したと書く。"""
        self.a.write(evidence("two"), page("common/two", body="**要点**: 影。[^two]", **SHADOW))
        self.ask("foo とまとめるか", "common/two")
        two = self.a.base("common/two")
        self.a.write(page(base=self.a.base(FOO), body=f"**要点**: bar.lib が要る。[^{self.stem()}] 影も同じ。[^{self.stem('common/two')}]", why="影の話を足した。"), section("retire", "common/two", base=two, to=FOO), section("seen", "common/two", base=two))
        self.assertNote(f"wiki: 直す「{TITLE}」(ほか 2 件)", "", f"- 直す: {FOO}「{TITLE}」", "  影の話を足した。", f"- まとめる: common/two → {FOO}「影がちらつく」", "- 答えの済んだ質問を外す: common/two「影がちらつく」", "  foo とまとめるか")

    def test_an_answer_and_another_question(self) -> None:
        """残す方の質問に答えながらまとめ、そこへ、まとめる方の質問が移ってきても、外した質問は書く。"""
        self.a.write(evidence("two"), page("common/two", body="**要点**: 影。[^two]", **SHADOW))
        self.ask("甲と乙の、どちらを残すか")
        foo, two = self.a.base(FOO), self.a.base("common/two")
        self.ask("丙は要るか", "common/two")  # 読んだ後に付いたので、まだ答えていない
        self.assertState(self.a.approve(self.a.save(section("retire", "common/two", base=two, to=FOO, to_base=foo), section("seen", FOO, base=foo), maintain=True)), "published")
        self.assertIn("丙は要るか", self.world.read(FOO))
        self.assertNote("wiki: まとめる「影がちらつく」(ほか 2 件)", "", f"- まとめる: common/two → {FOO}「影がちらつく」", f"- 答えの済んだ質問を外す: {FOO}「{TITLE}」", "  甲と乙の、どちらを残すか", f"- 見直す: {FOO}「{TITLE}」")

    def test_answers_to_both_questions(self) -> None:
        """両方のページの質問に答えてまとめたら、それぞれのページの質問を外したと書く。"""
        self.a.write(evidence("two"), page("common/two", body="**要点**: 影。[^two]", **SHADOW))
        self.ask("甲と乙の、どちらを残すか")
        self.ask("foo とまとめるか", "common/two")
        foo, two = self.a.base(FOO), self.a.base("common/two")
        self.assertState(self.a.approve(self.a.save(section("retire", "common/two", base=two, to=FOO, to_base=foo), section("seen", "common/two", base=two), section("seen", FOO, base=foo), maintain=True)), "published")
        self.assertNote("wiki: まとめる「影がちらつく」(ほか 3 件)", "", f"- まとめる: common/two → {FOO}「影がちらつく」", "- 答えの済んだ質問を外す: common/two「影がちらつく」", "  foo とまとめるか",
                        f"- 見直す: {FOO}「{TITLE}」", f"- 答えの済んだ質問を外す: {FOO}「{TITLE}」", "  甲と乙の、どちらを残すか")

    def test_a_question_that_only_moves(self) -> None:
        """残す方に質問が無ければ、まとめる方の質問が移ってきても、外した質問は無い。"""
        self.a.write(evidence("two"), page("common/two", body="**要点**: 影。[^two]", **SHADOW))
        self.ask("丙は要るか", "common/two")
        self.assertState(self.a.approve(self.a.save(section("retire", "common/two", base=self.a.base("common/two"), to=FOO, to_base=self.a.base(FOO)), maintain=True)), "published")
        self.assertIn("丙は要るか", self.world.read(FOO))
        self.assertNote("wiki: まとめる「影がちらつく」", "", f"- まとめる: common/two → {FOO}")

    def test_a_question_that_was_not_put(self) -> None:
        """前の質問が残っていれば、新しい質問はページに入らず、見直しの作業で、見直した印だけが付く。"""
        for text in ("甲と乙の、どちらを残すか", "丙は要るか"):
            self.assertState(self.a.save(section("question", FOO, base=self.a.base(FOO), text=text), maintain=True), "published")
            self.a.now = "2026-12-23T10:00:00Z"
        self.assertNote(f"wiki: 見直す「{TITLE}」", "", f"- 見直す: {FOO}")
        self.leaves_alone("上書きしていない", "question", text="丁は要るか")

    def test_a_status_put_right(self) -> None:
        """この wiki が知らない status を、記録から決め直しただけの直し。"""
        def put_right(tags: str = "msvc", status: str = "on-hold", *rest: str) -> Reply:
            self.by_hand(r"^status: .*$", f'status: "{status}"')
            return self.a.save(section("page", FOO, base=self.a.base(FOO), tags=tags, why="だれも見ない理由。"), *rest)
        self.assertState(put_right(), "published")
        self.assertNote(f"wiki: 状態を決め直す「{TITLE}」", "", f"- 状態を決め直す: {FOO}")
        self.assertState(put_right("linker"), "published")  # ほかも変えたら、両方を書く
        self.assertNote(f"wiki: タグや日数を直す「{TITLE}」(ほか 1 件)", "", f"- タグや日数を直す: {FOO}「{TITLE}」", f"- 状態を決め直す: {FOO}「{TITLE}」")
        self.assertState(self.b.verify(FOO), "published")
        self.assertState(self.a.approve(put_right("linker")), "published")
        self.assertNote(f"wiki: 状態を決め直して、確定にする「{TITLE}」", "", f"- 状態を決め直して、確定にする: {FOO}")
        self.assertState(put_right("linker", "draft"), "published")  # 知っている値でも、記録と合わなければ決め直す
        self.assertNote(f"wiki: 状態を決め直して、確定にする「{TITLE}」", "", f"- 状態を決め直して、確定にする: {FOO}")
        self.a.env = {"CLAUDE_CODE_SESSION_ATTENDED": "0"}  # 人が見ていない実行は、知らない status を残す
        self.assertState(put_right("msvc"), "published")
        self.assertNote(f"wiki: タグや日数を直す「{TITLE}」", "", f"- タグや日数を直す: {FOO}")
        self.a.env, self.a.now = {}, "2028-01-01T00:00:00Z"  # 残っていた status を人が決め直しても、期限が切れていれば、確定にはならない
        self.assertState(self.a.save(section("page", FOO, base=self.a.base(FOO), tags="msvc")), "published")
        self.assertNote(f"wiki: 状態を決め直す「{TITLE}」", "", f"- 状態を決め直す: {FOO}")

    def test_the_days_decide_the_deadline(self) -> None:
        """日数を変えると期限も変わるが、書くのは日数の方だけ。知らない status を残すときも、前の日数で決めた期限は残さない。"""
        def edit(what: str, stale_after: str | None, **fields: str) -> None:
            with self.subTest(fields=fields):
                reply = self.a.save(section("page", FOO, base=self.a.base(FOO), **fields))
                self.assertState(self.a.approve(reply) if reply.state == "review" else reply, "published")
                self.assertNote(f"wiki: {what}「{TITLE}」", "", f"- {what}: {FOO}")
                self.assertEqual(self.world.doc(FOO).get("stale_after"), stale_after)
        self.assertState(self.b.verify(FOO), "published")
        edit("タグや日数を直す", "2027-01-21T10:00:00Z", valid_days="30")
        self.by_hand(r"^status: .*$", 'status: "on-hold"')
        self.a.env = {"CLAUDE_CODE_SESSION_ATTENDED": "0"}
        edit("タグや日数を直す", "2027-01-21T10:00:00Z", tags="linker")
        edit("タグや日数を直す", None, valid_days="180")
        self.a.env = {}
        edit("状態を決め直して、確定にする", "2027-06-20T10:00:00Z", tags="linker")

    def test_a_status_put_right_and_checked(self) -> None:
        """確定にしたのは、確かめた記録だけ。"""
        self.by_hand(r"^status: .*$", 'status: "on-hold"')
        base = self.b.base(FOO)
        self.assertState(self.b.approve(self.b.save(section("page", FOO, base=base, tags="msvc"), evidence("ok"), section("verify", FOO, base=base, evidence="ok"))), "published")
        self.assertNote(f"wiki: 状態を決め直す「{TITLE}」(ほか 1 件)", "", f"- 状態を決め直す: {FOO}「{TITLE}」", f"- 確かめて、確定にする: {FOO}「{TITLE}」", "  根拠: ビルドの出力")

    def test_what_was_written_by_hand(self) -> None:
        """同じタグを渡しただけでも、手で直した所は決まりの形に戻る。タグを直したとは書かない。"""
        self.assertState(self.b.verify(FOO), "published")
        for pattern, new, what in ((r"^stale_after: .*$", 'stale_after: "2099-01-01T00:00:00Z"', "期限を決め直す"), (r'resource: "/raw/', 'resource: "../../raw/', "書き方をそろえる")):
            with self.subTest(what=what):
                self.by_hand(pattern, new)
                self.assertState(self.a.save(section("page", FOO, base=self.a.base(FOO), tags="msvc")), "published")
                self.assertNote(f"wiki: {what}「{TITLE}」", "", f"- {what}: {FOO}")


class OwnTest(MessageCase):
    """管理の操作と、題名を書けないとき。"""

    def test_scopes(self) -> None:
        self.a.admin("add-scope", "gpu", "--description", "GPU まわり", "--yes")
        self.assertNote("wiki: scope gpu を足す", "", "GPU まわり")
        self.a.admin("close-scope", "gpu", "--why", "もう作っていない", "--yes")
        self.assertNote("wiki: scope gpu を閉じる", "", "もう作っていない")
        self.a.admin("open-scope", "gpu", "--yes")
        self.assertNote("wiki: scope gpu を開ける")

    def test_what_a_scope_is_for_is_checked(self) -> None:
        """説明は、`wiki/index.md` にも、コミットの文にも残る。どこから足しても、同じ確かめをする。"""
        before, add = self.world.commits(), ("add-scope", "gpu", "--description")
        for text, told in ((f"鍵は {FAKE_KEY}", "AWS のアクセスキー"), ("taro@example.co.jp が見る", "メールアドレス"), ("", "1〜200 文字"), (" ", "1〜200 文字"), ("あ" * 201, "1〜200 文字")):
            for name, got in (("試し", self.a.admin(*add, text)), ("コマンド", self.a.admin(*add, text, "--yes")), ("画面", self.a.screen(do="scope", wiki=self.world.url, name="gpu", description=text))):
                with self.subTest(text=text[:10], name=name):
                    self.assertIn(told, self.assertState(got, "errors"))
                    self.assertNotRegex(got, f"{FAKE_KEY}|taro@")
        self.assertEqual(self.world.commits(), before)

    def test_ones_own_name_can_be_written(self) -> None:
        """PC のユーザー名が GitHub の名前と同じ人は、ページの文章と同じように、自分のリポジトリのことを書ける。"""
        text = "https://gitlab.com/alice/app の話"
        with mock.patch.object(check, "local_names", return_value=["alice"]):
            for args, head in ((("add-scope", "gpu", "--description"), "wiki: scope gpu を足す"), (("close-scope", "gpu", "--why"), "wiki: scope gpu を閉じる")):
                with self.subTest(head=head):
                    self.assertIn("この PC のユーザー名", self.assertState(self.b.admin(*args, text, "--yes"), "errors"))
                    self.a.admin(*args, text, "--yes")
                    self.assertNote(head, "", text)

    def test_what_is_erased_is_not_named(self) -> None:
        """消すものの題名は、履歴に写さない。"""
        self.a.write(evidence("two", title="消したい根拠"), page("common/two", body="**要点**: 影。[^two]", **SHADOW))
        [path] = [f for f in self.world.files() if "/raw/" in f]
        self.a.admin("purge", path, "--yes")
        self.assertNote(f"wiki: {path[5:-3]} を消す")
        self.assertState(self.a.save(section("move", "common/two", base=self.a.base("common/two"), to="render/two")), "published")
        self.a.admin("purge", "render/two", "--yes")  # 移した跡の案内も、一緒に消える
        self.assertNote("wiki: render/two を消す(ほか 1 件)", "", "- 消す: render/two", "- 消す: common/two")

    def test_a_title_that_cannot_be_read(self) -> None:
        for text in (None, "---\ntitle: [\n---\n", "本文だけ"):
            with self.subTest(text=text):
                outcome, op = Outcome(), {"op": "seen", "path": "wiki/common/one.md"}
                outcome.did = [{**op, "did": "seen"}]
                told = message({"id": "1", "by": BY, "plugin": "", "ops": [op]}, outcome, Pages({op["path"]: text}))
                self.assertEqual(told.split("\n\nWiki-Change: ")[0], "wiki: 見直す「common/one」\n\n- 見直す: common/one")


class WhyTest(WrittenCase):
    def edit(self, **fields: str):
        return self.a.save(section("page", FOO, base=self.a.base(FOO), **fields))

    def test_a_change_of_the_text_needs_it(self) -> None:
        for given in ({"title": "別の題"}, {"confidence": "○"}, {"recheck_when": "foo 4.0 が出たとき"}, {"description": "直した説明。"}):
            with self.subTest(given=given):
                reply = self.assertState(self.edit(**given), "errors")
                self.assertIn(f"- {FOO}: 今あるページの文章を直すなら、`page` の項目に `why: ", reply)
        # 理由だけを足して渡し直せる
        self.assertState(self.a.approve(self.a.save(section("page", FOO, why=WHY), draft=reply.id)), "published")
        self.assertNote(f"wiki: 直す「{TITLE}」", "", WHY, "", f"- 直す: {FOO}")
        self.assertNotIn(WHY, self.world.read(FOO))  # ページには出ない

    def test_it_is_checked_like_the_text(self) -> None:
        for why, told in (("あ" * 201, "why は 200 文字までにする"), (f"鍵は {FAKE_KEY} だった", "AWS のアクセスキー")):
            with self.subTest(told=told):
                reply = self.assertState(self.edit(description="直した説明。", why=why), "errors")
                self.assertIn(told, reply)
                self.assertNotIn(FAKE_KEY, reply)

    def test_the_reviewer_judges_it(self) -> None:
        reply = self.edit(description="直した説明。", why=WHY)
        self.assertIn(WHY, self.a.wiki("packet", reply.id))
        token = self.a.review(reply)
        again = self.a.save(section("page", FOO, why="別の理由。"), draft=reply.id)
        # 審査の後に理由を変えたら、前の合格では出せない
        self.assertState(self.a.wiki("save", "--id", reply.id, "--review", token, "--reviewer", "claude-code/claude-sonnet-5-6"), "review")
        self.assertState(self.a.approve(again), "published")
        self.assertNote(f"wiki: 直す「{TITLE}」", "", "別の理由。", "", f"- 直す: {FOO}")

    def test_a_reason_that_is_not_kept(self) -> None:
        """リンクだけの直しに付いた理由は、どこにも残らないので、審査役にも見せない。"""
        self.a.write(evidence(), page("common/gone", title="音が途切れる", keywords="gone"))
        self.a.write(page(base=self.a.base(FOO), body=f"**要点**: [前](/common/gone.md) を見る。[^{self.stem()}]", why=WHY))
        self.a.admin("purge", "common/gone", "--yes")
        shown = self.a.wiki("packet", self.a.save(evidence("two"), page("common/two", body="**要点**: 影。[^two]", **SHADOW), section("page", FOO, base=self.a.base(FOO), why="リンクを外した。") + f"\n---\n**要点**: 前 を見る。[^{self.stem()}]").id)
        self.assertIn("行き先の無くなったリンクだけを直し", shown)
        self.assertNotIn("リンクを外した。", shown)

    def test_it_does_not_pass_for_a_place(self) -> None:
        """理由が、場所の行と同じ形で始まっていても、`history` は、場所と読まない。"""
        self.a.approve(self.edit(description="直した説明。", why="- 版: 3.3 では要らないと分かった。"))
        self.assertIn(f"直す「{TITLE}」 — {FOO}\n", self.a.wiki("history"))

    def test_it_does_not_pass_for_the_last_lines(self) -> None:
        """理由に、末尾の記録と同じ形の行を書いても、公開した印とは読まない。"""
        self.a.approve(self.edit(description="直した説明。", why="Wiki-Change: 20261222100000-aaaaaaaa"))
        text = git("log", "-1", "--format=%B", "main", cwd=self.world.remote)
        self.assertEqual(len(re.findall(r"^Wiki-Change: ", text, re.MULTILINE)), 1)
        self.assertIn("\n Wiki-Change: 20261222100000-aaaaaaaa\n", text)


class MissedTest(unittest.TestCase):
    def test_what_did_not_go_in(self) -> None:
        """入れなかった操作も、しようとしたことの名前で書く。入っていても何も変わらなかったものは、書かない。"""
        asked, answered = ({"op": "seen", "question": {"text": "甲か乙か"}, "attended": person} for person in (False, True))
        for given, more, expected in (({"op": "verify"}, {}, "確かめる"), (answered, {"draft": {"maintain": True}}, "見直す"), (answered, {}, "答えの済んだ質問を外す"),
                                      ({**answered, "question": {}}, {}, None), (asked, {}, None), (answered, {"unattended": True}, None)):  # 人のいない実行の `seen` では、質問は外れない
            with self.subTest(given=given, more=more):
                outcome = Outcome()
                outcome.did, outcome.dropped = [{"op": "page", "did": "tags", "path": "wiki/common/one.md"}], [{**given, "path": "wiki/common/two.md"}]
                told = message({"id": "1", "by": BY, "plugin": "", "ops": [], **more}, outcome, Pages()).split("\n\nWiki-Change: ")[0]
                self.assertEqual(told.split("\n\n")[2:], [f"今のページに合わず、入れなかった操作: {expected} common/two"] if expected else [])


class StillTest(unittest.TestCase):
    """コミットの文にあると、GitHub や GitLab が動く書き方。"""

    def test_jobs_are_not_skipped(self) -> None:
        for text in ("[skip ci]", "[ci skip]", "[no ci]", "[skip actions]", "[actions skip]", "[CI-SKIP]", "[skip_ci]", "[skip-ci]"):
            with self.subTest(text=text):
                self.assertEqual(_still(f"検査は、{text}で飛ばす"), f"検査は、[ {text[1:-1]} ]で飛ばす")
        for text, expected in (("skip-checks: true", "skip- checks: true"), ("Skip-Checks:true", "Skip- Checks:true"), ("skip-checks : true", "skip- checks : true")):
            with self.subTest(text=text):
                self.assertEqual(_still(text), expected)

    def test_issues_are_not_touched(self) -> None:
        for text, expected in (("Fixes #12", "Fixes # 12"), ("closes: acme/app#12", "closes: acme/app# 12"), ("gh-12 を直した", "gh- 12 を直した"), ("https://github.com/acme/app/issues/12", "https://github.com/acme/app/issues/ 12"),
                               ("https://github.com/acme/app/pull/3 の話", "https://github.com/acme/app/pull/ 3 の話"), ("https://gitlab.com/acme/app/-/merge_requests/4", "https://gitlab.com/acme/app/-/merge_requests/ 4"),
                               ("Fixes GL-12", "Fixes GL- 12"), ("Closes [issue:12]", "Closes [issue: 12]"), ("Closes [issue:acme/app/12]", "Closes [issue: acme/app/12]"), ("Resolves [work_item:12]", "Resolves [work_item: 12]"),
                               ("https://gitlab.com/acme/app/-/work_items/12", "https://gitlab.com/acme/app/-/work_items/ 12"), ("https://gitlab.com/acme/app/-/issues/incident/12", "https://gitlab.com/acme/app/-/issues/incident/ 12"),
                               ("#12で直った", "# 12で直った"), ("[手順](https://docs.example.com/a)#12", "[手順](https://docs.example.com/a)# 12"), ("`https://docs.example.com/a`#12", "`https://docs.example.com/a`# 12"), ("https://#12", "https://# 12"),
                               ("https://docs.example.com/a#2-b と #12", "https://docs.example.com/a#2-b と # 12")):
            with self.subTest(text=text):
                self.assertEqual(_still(text), expected)

    def test_the_rest_of_gitlab_is_not_touched(self) -> None:
        """GitLab が、触れたという記録を残す、MR・epic・別のリポジトリのコミット。"""
        for text, expected in (("!12 で直った", "! 12 で直った"), ("!12a と &34b", "! 12a と & 34b"), ("#012 と !007", "# 012 と ! 007"), ("acme/app!34 で直り、acme/app#56 で戻った", "acme/app! 34 で直り、acme/app# 56 で戻った"), ("&12 の分", "& 12 の分"), ("acme&amp;34", "acme&amp; 34"), ("[epic:12]", "[epic: 12]"),
                               ("https://gitlab.com/groups/acme/-/epics/12", "https://gitlab.com/groups/acme/-/epics/ 12"), ("acme/app@1a2b3c4 で直った", "acme/app@ 1a2b3c4 で直った"),
                               ("https://gitlab.com/acme/app/-/commit/1a2b3c4d", "https://gitlab.com/acme/app/-/commit/ 1a2b3c4d"), ("https://git.example.com/acme/app/commit/1a2b3c4dの直し", "https://git.example.com/acme/app/commit/ 1a2b3c4dの直し"),
                               (f"acme/app@{'1a2b3c4d' * 8}", f"acme/app@ {'1a2b3c4d' * 8}"),
                               ("手順(https://docs.example.com/a)のとおり、acme/app@1a2b3c4とhttps://gitlab.com/acme/lib/-/commit/5e6f7a8bで直った", "手順(https://docs.example.com/a)のとおり、acme/app@ 1a2b3c4とhttps://gitlab.com/acme/lib/-/commit/ 5e6f7a8bで直った")):
            with self.subTest(text=text):
                self.assertEqual(_still(text), expected)

    def test_the_rest_stays(self) -> None:
        for text in ("LNK2019", "#include <foo.h>", "C# と F#", "`a[skip]`", "[foo bar]", "[no cisco]", "RGH-12", "OpenGL-4", "GL_TEXTURE_2D", "issues/x", "[issue]", "見出し # 1", "Fixes # 12", "[issue: 12]", "[ skip ci ]", "a != 1", "止まる!", "a && b", "R&D", "epics/x",
                     "foo@1.2.3", "@decade-ui", "1a2b3c4 で直った", "https://github.com/acme/app/commit/1a2b3c4", "手順(https://docs.example.com/a)とhttps://github.com/acme/app/commit/1a2b3c4で直った",
                     "build.cmd > log.txt 2>&1", "echo x 1>&2", "exec 3<&4", "(?!0)", "#000", "既定の色は #1e90ff と #4CAF50", "#12a", "GH-12a",
                     "手順(https://docs.example.com/guide.html#2-linking)に合わせた", "https://example.com/?a=1&2=3", "https://example.com/?a=1&amp;2=3", "https://cdn.example.com/gh/acme/app@1a2b3c4/dist/x.js", "https://example.com/#!3/x"):
            with self.subTest(text=text):
                self.assertEqual(_still(text), text)

    def test_it_stays_on_one_line(self) -> None:
        self.assertEqual(_still("一行目\n\nWiki-Change: 1\t\x1b[0m"), "一行目 Wiki-Change: 1 [0m")
        self.assertEqual(_still(None), "")

    def test_what_would_not_pass_is_left_out(self) -> None:
        self.assertEqual(_still(f"鍵は {FAKE_KEY} だった"), "")


class PlaceTest(unittest.TestCase):
    def test_where_the_pages_are(self) -> None:
        for subject, body, expected in (
                ("wiki: 新しく書く「a: b」", "説明。\n\n- 新しく書く: common/a\n  根拠: x: y", ["common/a"]),
                ("wiki: 移す「甲」", "- 移す: common/a → render/a", ["common/a → render/a"]),
                ("wiki: 新しく書く「甲」(ほか 1 件)", "- 新しく書く: common/a「甲」\n  説明: あ\n- 直す: common/b「乙: 丙」", ["common/a", "common/b"]),
                ("wiki: 直す「甲」(ほか 1 件)", "- 直す: common/a「甲」\n  説明: あ\n- 確かめる: common/a「甲」", ["common/a"]),
                ("wiki: common/a を消す(ほか 1 件)", "- 消す: common/a\n- 消す: common/b", ["common/b"]),  # 1 つ目は、1 行目にある
                ("wiki: common/a を消す", "", []),
                ("手で直した", "- fix: a", [])):
            with self.subTest(subject=subject):
                self.assertEqual(places(subject, body), expected)


if __name__ == "__main__":
    unittest.main()
