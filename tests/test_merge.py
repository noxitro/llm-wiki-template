"""重なったページのまとめ方・食い違うページ・置き場所の移し方・リンクだけの直し。"""
from __future__ import annotations

import unittest
from datetime import datetime, timezone
from unittest import mock

from helpers import MARK, WikiTest, evidence, page, plain, section
from llm_wiki import pages, save as save_module
from llm_wiki.check import can_merge, merge_problem, which_stays
from llm_wiki.common import load_config
from llm_wiki.repo import Repo
from llm_wiki.search import similarity, topic_tokens

SAME = {"title": "foo のリンクが止まる", "keywords": "LNK2019, bar.lib"}


class StaysTest(unittest.TestCase):
    """どちらを残すかの順番。"""

    def setUp(self) -> None:
        self.config, self.now = plain(load_config()), datetime(2026, 12, 22, tzinfo=timezone.utc)

    def stays(self, one: str, two: str, first: dict | None = None, second: dict | None = None) -> tuple[str, str]:
        meta = {"status": "draft", "stale_after": "", "checks": 0, "created": "2026-12-01"}
        metas = {one: {**meta, **(first or {})}, two: {**meta, **(second or {})}}
        got = which_stays(one, two, metas, self.config, self.now)
        self.assertEqual(which_stays(two, one, metas, self.config, self.now), got)  # 渡す順では変わらない
        return got

    def test_each_rule_beats_the_ones_after_it(self) -> None:
        a, b, scoped = "wiki/common/a.md", "wiki/common/b.md", "wiki/render/a.md"
        settled = {"status": "stable", "stale_after": "2027-01-01T00:00:00Z", "checks": 1, "created": "2026-12-20"}
        best = {**settled, "checks": 9, "created": "2020-01-01"}
        self.assertEqual(self.stays("wiki/common/A_b.md", scoped, best), (scoped, "置き場所と名前が決まりに合っている"))
        self.assertEqual(self.stays(scoped, b, best), (b, "common/ にある"))
        self.assertEqual(self.stays(a, b, {"checks": 5, "created": "2020-01-01"}, settled), (b, "確定している"))
        self.assertEqual(self.stays(a, b, {"created": "2020-01-01"}, {"checks": 1}), (b, "確かめた人が多い"))
        self.assertEqual(self.stays(a, b, {}, {"created": "2026-11-30"}), (b, "先に書かれた"))
        self.assertEqual(self.stays(a, b), (a, "名前の順で先に来る"))

    def test_an_expired_check_does_not_settle(self) -> None:
        old = {"status": "stable", "stale_after": "2026-12-21T00:00:00Z", "checks": 3}
        self.assertEqual(self.stays("wiki/common/a.md", "wiki/common/b.md", old, {"status": "stable", "stale_after": "2027-01-01T00:00:00Z", "checks": 1}), ("wiki/common/b.md", "確定している"))

    def test_an_odd_date_is_the_newest(self) -> None:
        for odd in ("", "いつか", "0000"):
            with self.subTest(odd=odd):
                self.assertEqual(self.stays("wiki/common/a.md", "wiki/common/b.md", {"created": odd})[0], "wiki/common/b.md")

    def test_pages_of_two_scopes_stay_apart(self) -> None:
        for one, two, together in (("render/a", "audio/a", False), ("render/a", "render/deep/b", True), ("render/a", "common/a", True), ("common/a", "common/b", True), ("Render/a", "audio/a", True)):
            with self.subTest(one=one, two=two):
                self.assertEqual(can_merge(f"wiki/{one}.md", f"wiki/{two}.md", self.config), together)
                self.assertEqual(can_merge(f"wiki/{two}.md", f"wiki/{one}.md", self.config), together)


class RefusalTest(unittest.TestCase):
    """移しながらまとめるときの、直し方。"""

    def told(self, path: str, origin: str, target: str) -> tuple[str, list[tuple[str, str]]]:
        meta = {"status": "draft", "stale_after": "", "checks": 0, "created": "2026-12-01"}
        settled = {"status": "stable", "stale_after": "2027-01-01T00:00:00Z", "checks": 1, "created": "2026-12-01"}
        paths = [f"wiki/{p}.md" for p in (path, target, origin)]
        got = merge_problem(paths[0], paths[1], {paths[0]: settled, paths[1]: meta}, plain(load_config()), datetime(2026, 12, 22, tzinfo=timezone.utc), paths[2])
        return got.why.split("、`")[1].split("`")[0], [kind for kind, _ in got.undo]

    def test_what_to_retire(self) -> None:
        for path, origin, target, retire, undo in (
                ("common/zoo", "render/ant", "common/ant", "retire render/ant", ["retire", "page", "move"]),  # 移すまでもない
                ("render/zoo", "audio/ant", "render/ant", "retire render/ant", ["retire", "page"]),  # 移す前は scope が別
                ("render/ant", "common/zoo", "render/zoo", "retire render/zoo", ["retire", "page"])):  # 移すのをやめると、common/ の方が残ることになる
            with self.subTest(path=path, origin=origin):
                self.assertEqual(self.told(path, origin, target), (retire, undo))


class MergeCase(WikiTest):
    def check(self, pc, name: str):
        """別の人が確かめる。"""
        return pc.verify(name)

    def retire(self, pc, name: str, to: str, **kwargs):
        return pc.save(section("retire", name, base=pc.base(name), to=to, to_base=pc.base(to)), **kwargs)

    def stem(self, name: str) -> str:
        return self.world.doc(name).get("sources")[0]["id"]


class MergeTest(MergeCase):
    def test_a_settled_common_page_is_not_retired_for_a_draft(self) -> None:
        a, b = self.world.pc("alice"), self.world.pc("bob")
        a.write(evidence(), page("common/foo", **SAME))
        self.assertState(self.check(b, "common/foo"), "published")
        a.write(evidence("two"), page("render/foo", body="**要点**: 別の書き方。[^two]", different_from="common/foo", **SAME))
        a.write(evidence("three"), page("common/early", body="**要点**: 三つ目。[^three]", different_from="common/foo, render/foo", **SAME))
        for loser, why in (("render/foo", "common/ にある"), ("common/early", "確定している")):
            with self.subTest(loser=loser):
                wrong = self.assertState(self.retire(b, "common/foo", loser), "errors")
                self.assertIn(f"残すのは common/foo の方({why})", wrong)
                self.assertIn(f"`retire {loser}` に `to: common/foo` を付ける", wrong)
                self.assertIn("`remove retire common/foo` で取り消す", wrong)
                # 案内のとおりに直せば通る
                fixed = b.save(f"===== {MARK} remove retire common/foo", section("retire", loser, base=b.base(loser), to="common/foo", to_base=b.base("common/foo")), draft=wrong.id)
                self.assertState(b.approve(fixed), "published")
                self.assertEqual((self.world.doc("common/foo").get("status"), self.world.doc(loser).get("superseded_by")), ("stable", "/common/foo.md"))

    def test_adding_the_facts_does_not_change_which_page_stays(self) -> None:
        """残す方に文章を足すと、その確認は数えられなくなる。それでも、足す前の記録で決める。"""
        a, b, c = (self.world.pc(n) for n in ("alice", "bob", "carol"))
        a.write(evidence(), page("common/zoo", **SAME))
        self.assertState(self.check(b, "common/zoo"), "published")
        a.write(evidence("two"), page("common/ant", body="**要点**: もう 1 つの事実。[^two]", different_from="common/zoo", **SAME))
        s, t = (self.world.doc(n).get("sources")[0]["id"] for n in ("common/zoo", "common/ant"))
        both = page("common/zoo", base=b.base("common/zoo"), body=f"**要点**: bar.lib が要る。[^{s}]\n\n- もう 1 つの事実。[^{t}]")
        b.write(both, section("retire", "common/ant", base=b.base("common/ant"), to="common/zoo"))
        self.assertEqual(self.world.doc("common/ant").get("superseded_by"), "/common/zoo.md")
        # 逆にまとめようとしたら、書き足した page も一緒に取り消させる
        a.write(evidence("three"), page("common/bee", body="**要点**: 三つ目。[^three]", different_from="common/zoo", **SAME))
        self.assertState(self.check(c, "common/zoo"), "published")
        wrong = b.save(page("common/bee", base=b.base("common/bee"), body=None, tags="x"), section("retire", "common/zoo", base=b.base("common/zoo"), to="common/bee"))
        self.assertIn("`remove page common/bee` と `remove retire common/zoo` で取り消す", self.assertState(wrong, "errors"))

    def test_pages_of_two_scopes_are_not_merged(self) -> None:
        a = self.world.pc("alice")
        a.admin("add-scope", "audio", "--description", "音", "--yes")
        c = self.world.pc("carol", scope="audio")
        a.write(evidence(), page("render/foo", **SAME))
        c.write(evidence("two"), page("audio/foo", body="**要点**: 別の書き方。[^two]", different_from="render/foo", **SAME))
        for pc, one, two in ((c, "render/foo", "audio/foo"), (a, "audio/foo", "render/foo")):
            told = self.assertState(self.retire(pc, one, two), "errors")
            self.assertIn("scope が別なので、まとめない", told)
            self.assertIn(f"`remove retire {one}` で取り消す", told)
        # 見直しの候補にも、組としては挙げない
        self.assertNotIn("同じ話題かもしれない", c.wiki("maintain"))
        # 同じ scope に相手があれば、そちらと組にする
        a.write(evidence("three"), page("render/early", body="**要点**: 三つ目。[^three]", different_from="render/foo, audio/foo", **SAME))
        # 残す方に書き足した分も、一緒に取り消させる
        told = self.assertState(c.save(page("audio/foo", base=c.base("audio/foo"), body=None, tags="x"), section("retire", "render/foo", base=c.base("render/foo"), to="audio/foo")), "errors")
        self.assertIn("`remove page audio/foo` と `remove retire render/foo` で取り消す", told)
        told = c.wiki("maintain")
        self.assertRegex(told, r"render/early\n   理由: render/foo と同じ話題かもしれない\n   すること: 読み比べ、同じなら、残す render/early\(名前の順で先に来る\)に足りない事実を足し、render/foo を retire。")
        self.assertNotIn("audio/foo と同じ話題", told)

    def test_pages_that_could_not_be_compared_while_writing(self) -> None:
        """つながらない間に書くと、ほかの人の似たページに気づけない。書くときに知らせる近さの組は、見直しでも挙げる。"""
        one, two = {"title": "foo のリンクが LNK2019 で止まる", "keywords": "LNK2019, bar_open, foo, bar.lib"}, {"title": "bar_open が未解決になる", "keywords": "LNK2019, bar_open, dumpbin, unresolved external symbol"}
        near = similarity(*(topic_tokens(p["title"], p["keywords"].split(", ")) for p in (one, two)))
        self.assertTrue(self.config["similar_threshold"] <= near < self.config["similar_threshold"] + 0.1, near)  # 知らせるぎりぎりの近さ
        a, b, c = (self.world.pc(n) for n in ("alice", "bob", "carol"))
        b.wiki("list")
        a.write(evidence(), page("common/build/foo-lnk2019", **one))
        gone = self.world.dir / "gone"
        self.world.remote.rename(gone)
        self.assertState(b.approve(b.save(evidence("two"), page("common/cpp/bar-open", body="**要点**: bar.lib が要る。[^two]", **two))), "pending")
        gone.rename(self.world.remote)
        self.assertState(b.wiki("submit"), "published")
        told = c.wiki("maintain")
        self.assertRegex(told, r"common/build/foo-lnk2019\n   理由: common/cpp/bar-open と同じ話題かもしれない")
        self.assertEqual(told.count("と同じ話題かもしれない"), 1)
        # 別の話題だと決めれば、しばらく挙がらない
        self.assertState(c.save(section("seen", "common/build/foo-lnk2019", base=c.base("common/build/foo-lnk2019")), args=("--maintain",)), "published")
        self.assertNotIn("同じ話題かもしれない", c.wiki("maintain"))

    def test_a_double_that_came_after_the_other_page_was_looked_at(self) -> None:
        a, c = self.world.pc("alice"), self.world.pc("carol")
        a.write(evidence(), page("common/ant", **SAME))
        self.assertState(c.save(section("seen", "common/ant", base=c.base("common/ant")), args=("--maintain",)), "published")
        a.now = c.now = "2026-12-24T09:00:00Z"
        a.write(evidence("two"), page("common/zoo", body="**要点**: 別の書き方。[^two]", different_from="common/ant", **SAME))
        self.assertRegex(c.wiki("maintain"), r"common/zoo\n   理由: common/ant と同じ話題かもしれない")
        self.assertState(c.save(section("seen", "common/zoo", base=c.base("common/zoo")), args=("--maintain",)), "published")
        self.assertNotIn("同じ話題かもしれない", c.wiki("maintain"))

    def test_a_double_that_is_listed_for_another_reason(self) -> None:
        """そこで付いた「見た」印で、似た相手と比べないまま、候補から外れないように。"""
        a, c = self.world.pc("alice"), self.world.pc("carol")
        a.write(evidence(), page("common/ant", **SAME))
        a.now = c.now = "2026-12-24T09:00:00Z"
        a.write(evidence("two"), page("common/zoo", body="**要点**: 別の書き方。[^two]\n\n> ⚠️ 矛盾: 要らないとする記述がある。", different_from="common/ant", **SAME))
        told = c.wiki("maintain")
        double = r"   理由: common/ant と同じ話題かもしれない\n   すること: 読み比べ、同じなら、残す common/ant\(先に書かれた\)に足りない事実を足し、common/zoo を retire。別なら seen\n"
        self.assertRegex(told, rf"common/zoo\n   理由: ⚠️ 矛盾 が残っている\n   すること: 印に別の.*決められなければ question\n{double}")
        self.assertEqual(told.count("と同じ話題かもしれない"), 1)
        # 逆も同じ。似た相手があっても、だれも確かめていない下書きは、確かめてもらう
        c.now = "2027-03-01T09:00:00Z"
        self.assertRegex(c.wiki("maintain"), rf"{double}   理由: 下書きのまま、だれも確かめていない\n   すること: 確かめて verify")

    def test_every_page_that_is_alike_is_named(self) -> None:
        """いちばん似た相手だけを挙げると、それが別の話題のとき、2 番目に似た本当の重複が、いつまでも挙がらない。"""
        a, c = self.world.pc("alice"), self.world.pc("carol")
        a.write(evidence(), page("common/ant", title="foo のリンクが止まる", keywords="LNK2019, bar_open"))
        a.write(evidence("two"), page("common/bee", title="foo の起動が止まる", keywords="LNK2019, bar_open, baz", body="**要点**: 起動。[^two]", different_from="common/ant"))
        a.now = c.now = "2026-12-24T09:00:00Z"
        a.write(evidence("three"), page("common/cat", title="foo の起動が止まる", keywords="LNK2019, baz", body="**要点**: 三つ目。[^three]", different_from="common/ant, common/bee"))
        told = c.wiki("maintain")
        self.assertRegex(told, r"common/cat\n   理由: common/bee、common/ant と同じ話題かもしれない\n   すること: それぞれと読み比べ、同じものがあれば、残す方に足りない事実を足し、もう一方を retire\(3 ページが続けて似ている。.*最後に残す common/ant へまとめる\)。"
                         r"残すのは、common/bee となら common/bee\(先に書かれた\)、common/ant となら common/ant\(先に書かれた\)。どれとも別なら seen\n")
        # ant と bee の組も、1 回だけ挙がる
        self.assertEqual((told.count("と同じ話題かもしれない"), told.count("理由: common/bee と同じ話題かもしれない")), (2, 1))

    def test_many_pages_that_are_alike(self) -> None:
        a = self.world.pc("alice")
        a.write(evidence(), page("common/p0", **SAME))
        self.world.seed({f"wiki/common/p{i}.md": self.world.read("common/p0") for i in range(1, 8)})
        told = a.wiki("maintain", "--top", "50")
        self.assertRegex(told, r"common/p0\n   理由: common/p1、common/p2、common/p3、common/p4、common/p5 ほか 2 ページ と同じ話題かもしれない\n   すること: それぞれと読み比べ")
        self.assertRegex(told, r"common/p6\n   理由: 審査を通らずに入った\n   すること: .*\n   理由: common/p7 と同じ話題かもしれない\n   すること: 読み比べ")
        self.assertNotIn("1 つの下書きで", told)  # 8 ページは、1 つの下書きには収まらない

    def test_every_row_names_the_same_last_page(self) -> None:
        """両端は似ていなくても、続けて似ていれば、どのページの行でも、最後に残すのは同じ 1 つ。"""
        a, b = self.world.pc("alice"), self.world.pc("bob")
        words = ["aa bb cc dd", "cc dd ee ff", "ee ff gg hh", "gg hh ii jj"]
        for i, title in enumerate(words):
            a.write(evidence(f"e{i}"), page(f"common/p{i}", title=title, keywords=title.replace(" ", ", "), body=f"**要点**: a。[^e{i}]", different_from=f"common/p{i - 1}" if i else ""))
        self.assertState(self.check(b, "common/p3"), "published")
        told = b.wiki("maintain")
        self.assertEqual((told.count("(4 ページが続けて似ている。"), told.count("最後に残す common/p3 へまとめる")), (3, 3))

    def test_a_page_that_moved_to_common_first(self) -> None:
        """同じ下書きで common/ に移すなら、移した先の場所で決める。"""
        a = self.world.pc("alice")
        a.write(evidence(), page("render/zoo", **SAME))
        a.write(evidence("two"), page("render/ant", body="**要点**: 別の書き方。[^two]", different_from="render/zoo", **SAME))
        base = a.base("render/zoo")
        both = a.save(section("move", "render/zoo", base=base, to="common/zoo"), section("retire", "render/ant", base=a.base("render/ant"), to="common/zoo", to_base=base))
        self.assertState(a.approve(both), "published")
        self.assertEqual(self.world.doc("render/ant").get("superseded_by"), "/common/zoo.md")

    def test_everyday_work_does_not_merge(self) -> None:
        a = self.world.pc("alice")
        a.write(evidence(), page("common/ant", **SAME))
        a.write(evidence("two"), page("common/zoo", body="**要点**: 別の書き方。[^two]", different_from="common/ant", **SAME))
        told = self.assertState(self.retire(a, "common/zoo", "common/ant", maintain=False), "errors")
        self.assertIn("まとめるのは、見直しのときだけ", told)
        self.assertIn(f"`discard {told.id}`", told)
        self.assertIn("`save --maintain`", told)
        self.assertState(a.approve(self.retire(a, "common/zoo", "common/ant")), "published")

    def test_the_other_page_is_checked_while_merging(self) -> None:
        """下書きどうしをまとめる間に、廃止する方だけが確かめられたら、残す方が入れ替わる。"""
        a, b, c = (self.world.pc(n) for n in ("alice", "bob", "carol"))
        for late, keep, drop, titles in ((False, "common/ant", "common/bee", ("音が途切れる", "影がちらつく")), (True, "common/cat", "common/dog", ("ビルドが遅い", "起動で落ちる"))):
            with self.subTest(late=late):
                a.write(evidence(), page(keep, title=titles[0], keywords=keep))
                a.write(evidence("two"), page(drop, title=titles[1], keywords=drop, body="**要点**: 別の書き方。[^two]"))
                merge = self.assertState(self.retire(b, drop, keep), "review")
                token = b.review(merge)
                if late:  # 出せないでいる間に確かめられた
                    with mock.patch.object(Repo, "sync", return_value="つながらない"):
                        self.assertState(b.approve(merge, token), "pending")
                    self.assertState(self.check(c, drop), "published")
                    b.repo.update_state(retry_after=0)
                    self.assertIn(f"`save --id {merge.id}`", b.wiki("search", "x"))
                    told = b.wiki("save", "--id", merge.id)
                else:
                    self.assertState(self.check(c, drop), "published")
                    told = self.assertState(b.approve(merge, token), "errors")
                self.assertIn(f"残すのは {drop} の方(確定している)", told)
                self.assertEqual((self.world.doc(drop).get("status"), self.world.doc(keep).get("status"), b.outbox()), ("stable", "draft", []))
                b.wiki("discard", merge.id)

    def test_the_page_that_stays_is_picked_from_the_records(self) -> None:
        a, b, c = (self.world.pc(n) for n in ("alice", "bob", "carol"))
        a.write(evidence(), page("common/zoo", title="音が途切れる", keywords="zoo"))
        a.now = "2026-12-23T09:00:00Z"
        a.write(evidence("two"), page("common/ant", title="影がちらつく", keywords="ant", body="**要点**: 別の書き方。[^two]"))
        self.assertIn("残すのは common/zoo の方(先に書かれた)", self.assertState(self.retire(a, "common/zoo", "common/ant"), "errors"))
        # 期限が切れてから、別の人がもう 1 度確かめた
        for pc, now in ((b, "2026-12-23T09:00:00Z"), (c, "2028-01-10T09:00:00Z")):
            pc.now = now
            self.assertState(self.check(pc, "common/zoo"), "published")
        self.assertState(self.check(c, "common/ant"), "published")
        self.assertIn("残すのは common/zoo の方(確かめた人が多い)", self.assertState(self.retire(c, "common/zoo", "common/ant"), "errors"))


class MergeTogetherTest(MergeCase):
    """まとめる間に、ほかの人が先に動いたとき。同じ下書きに、ほかの操作も入れたとき。"""

    def setUp(self) -> None:
        super().setUp()
        self.a, self.b, self.c = (self.world.pc(n) for n in ("alice", "bob", "carol"))

    def settled(self, name: str, title: str = "音が途切れる") -> None:
        self.a.write(evidence(), page(name, title=title, keywords=title))
        self.assertState(self.check(self.b, name), "published")

    def draft(self, name: str, title: str = "影がちらつく", fact: str = "版 3.3 では baz.lib も要る") -> None:
        self.a.write(evidence("two"), page(name, title=title, keywords=title, body=f"**要点**: {fact}。[^two]"))

    def both(self, pc, keep: str, *drops: str) -> tuple[str, ...]:
        """残す方に事実を足して、まとめる。"""
        facts = "".join(f"\n\n- {drop} にあった事実。[^{self.stem(drop)}]" for drop in drops)
        return (page(keep, base=pc.base(keep), body=f"**要点**: bar.lib が要る。[^{self.stem(keep)}]{facts}"), *(section("retire", drop, base=pc.base(drop), to=keep) for drop in drops))

    def test_someone_has_already_merged_them(self) -> None:
        """残した方は、書き足されて下書きに戻っている。それを見て、逆にまとめ直させない。"""
        self.settled("common/zoo")
        self.draft("common/ant")
        first, second = (pc.save(*self.both(pc, "common/zoo", "common/ant")) for pc in (self.b, self.c))
        token = self.c.review(second)
        self.assertState(self.b.approve(first), "published")
        told = self.assertState(self.c.approve(second, token), "conflict")
        self.assertIn("同じことを、ほかの人がもう済ませている。`remove retire common/ant` で取り消す", told)
        self.assertNotIn("残すのは", told)

    def test_someone_has_already_moved_the_page_that_stays(self) -> None:
        self.settled("render/zoo")
        self.draft("common/ant")
        base = self.c.base("render/zoo")
        merge = self.c.save(section("move", "render/zoo", base=base, to="common/zoo"), section("retire", "common/ant", base=self.c.base("common/ant"), to="common/zoo", to_base=base))
        token = self.c.review(merge)
        self.assertState(self.b.save(section("move", "render/zoo", base=self.b.base("render/zoo"), to="common/zoo")), "published")
        told = self.assertState(self.c.approve(merge, token), "conflict")
        self.assertIn("`remove move render/zoo` で取り消す", told)
        self.assertNotIn("残すのは", told)
        self.assertState(self.c.approve(self.c.save(f"===== {MARK} remove move render/zoo", draft=merge.id)), "published")
        self.assertEqual(self.world.doc("common/ant").get("superseded_by"), "/common/zoo.md")

    def test_the_page_that_stays_moved_before_it_was_sent(self) -> None:
        self.settled("common/zoo")
        self.draft("common/ant")
        merge = self.retire(self.c, "common/ant", "common/zoo")
        token = self.c.review(merge)
        with mock.patch.object(Repo, "sync", return_value="つながらない"):
            self.assertState(self.c.approve(merge, token), "pending")
        self.assertState(self.b.save(section("move", "common/zoo", base=self.b.base("common/zoo"), to="common/deep/zoo")), "published")
        self.c.repo.update_state(retry_after=0)
        self.c.wiki("search", "x")
        self.assertEqual(self.world.doc("common/ant").get("superseded_by"), "/common/deep/zoo.md")

    def test_the_other_page_is_checked_at_the_last_moment(self) -> None:
        """点検の後、出す直前に入れ替わったときも、取り消す区切りを全部挙げる。"""
        self.a.write(evidence(), page("common/ant", title="音が途切れる", keywords="ant"))
        self.draft("common/bee")
        merge = self.c.save(*self.both(self.c, "common/ant", "common/bee"))
        token, build, checked = self.c.review(merge), save_module.build, []

        def and_then(*args, **kwargs):
            got = build(*args, **kwargs)
            if not checked:
                checked.append(True)
                self.assertState(self.check(self.b, "common/bee"), "published")
            return got

        with mock.patch.object(save_module, "build", and_then):
            told = self.assertState(self.c.approve(merge, token), "conflict")
        self.assertIn("残すのは common/bee の方(確定している)", told)
        self.assertIn("この下書きの分は、`remove page common/ant` と `remove retire common/bee` で取り消す", told)

    def test_a_page_that_is_not_there(self) -> None:
        self.settled("common/zoo")
        self.draft("common/bee")
        base = {"base": self.c.base("common/bee"), "to_base": self.c.base("common/zoo")}
        told = self.assertState(self.c.save(section("retire", "common/bee", to="common/zooo", **base)), "conflict")
        self.assertIn("common/zooo: ページが無くなっている", told)
        self.assertNotIn("残すのは", told)
        told = self.assertState(self.c.save(section("retire", "common/bee", **base)), "errors")
        self.assertIn("to が無い", told)
        self.assertNotIn("残すのは", told)

    def test_into_a_page_that_is_not_written_yet(self) -> None:
        """まだ無いページを廃止するようには言わない。"""
        self.settled("common/zoo")
        self.draft("common/ant")
        new = page("common/new", title="起動で落ちる", keywords="new", body=f"**要点**: 両方の事実。[^{self.stem('common/zoo')}][^{self.stem('common/ant')}]")
        wrong = self.assertState(self.c.save(new, *(section("retire", n, base=self.c.base(n), to="common/new") for n in ("common/zoo", "common/ant"))), "errors")
        self.assertIn("新しいページ common/new は作らずに、今あるページへまとめる", wrong)
        self.assertNotIn("`retire common/new`", wrong)
        fixed = self.c.save(*(f"===== {MARK} remove {what}" for what in ("page common/new", "retire common/zoo", "retire common/ant")), *self.both(self.c, "common/zoo", "common/ant"), draft=wrong.id)
        self.assertState(self.c.approve(fixed), "published")

    def test_two_pages_into_one(self) -> None:
        """1 つずつまとめると、2 つ目では、書き足した方が下書きに戻っていて、残す方が入れ替わる。"""
        self.a.write(evidence(), page("common/zoo", **SAME))
        self.assertState(self.check(self.b, "common/zoo"), "published")
        for name in ("common/ant", "common/bee"):
            self.a.write(evidence("two"), page(name, body=f"**要点**: {name}。[^two]", different_from="common/zoo, common/ant", **SAME))
        told = self.c.wiki("maintain")
        self.assertEqual(told.count("(3 ページが続けて似ている。ほかの組も同じ話題なら、1 つの下書きで、最後に残す common/zoo へまとめる)"), 2)
        self.c.write(*self.both(self.c, "common/zoo", "common/ant", "common/bee"))
        self.assertEqual([self.world.doc(n).get("superseded_by") for n in ("common/ant", "common/bee")], ["/common/zoo.md"] * 2)

    def test_a_page_that_is_moved_only_to_be_merged(self) -> None:
        self.settled("common/zoo")
        self.draft("render/ant")
        base = self.c.base("render/ant")
        move = section("move", "render/ant", base=base, to="common/ant")
        wrong = self.assertState(self.c.save(move, section("retire", "common/zoo", base=self.c.base("common/zoo"), to="common/ant", to_base=base)), "errors")
        self.assertIn("`retire render/ant` に `to: common/zoo` を付ける", wrong)
        self.assertIn("この下書きの分は、`remove move render/ant` と `remove retire common/zoo` で取り消す", wrong)
        # 移してからまとめても、審査役には、消える文章が見える
        merge = self.c.save(move, section("retire", "common/ant", base=base, to="common/zoo", to_base=self.c.base("common/zoo")))
        self.assertIn("版 3.3 では baz.lib も要る", self.c.wiki("packet", self.assertState(merge, "review").id))
        self.c.wiki("discard", merge.id)
        fixed = self.c.save(f"===== {MARK} remove move render/ant", f"===== {MARK} remove retire common/zoo", section("retire", "render/ant", base=base, to="common/zoo", to_base=self.c.base("common/zoo")), draft=wrong.id)
        self.assertState(self.c.approve(fixed), "published")


class DisagreeTest(WikiTest):
    def test_the_other_page_is_named_to_the_writer_and_the_reviewer(self) -> None:
        a = self.world.pc("alice")
        a.write(evidence(), page("common/foo", **SAME))
        told = self.assertState(a.save(evidence("two"), page("common/bar", body="**要点**: bar.lib は要らない。[^two]", **SAME)), "similar")
        self.assertIn("`page common/bar` の本文に `> ⚠️ 矛盾: ` の行を足し", told)
        self.assertIn("相手のページは直さない)。前に渡した項目(tags と keywords も)と本文は、全部渡し直す", told)
        body = "**要点**: bar.lib は要らない。[^two]\n\n> ⚠️ 矛盾: 要るとする記述がある。\n> [foo](/common/foo.md)\n\n[別の話](/common/other.md)"
        a.write(evidence(), page("common/other", title="別の話題", keywords="zzz"))
        reply = a.save(page("common/bar", body=body, different_from="common/foo", **SAME), draft=told.id)
        packet = a.wiki("packet", self.assertState(reply, "review").id)
        self.assertRegex(packet, r"`⚠️ 矛盾` の行\(消したものも\)が指しているページ:\n- 次のコマンドで読む: `[^`]* show --quiet common/foo`\n")
        self.assertState(a.approve(reply), "published")
        self.assertRegex(a.wiki("maintain"), r"common/bar\n   理由: ⚠️ 矛盾 が残っている\n   すること: 印に別のページへのリンクがあれば、そのページも読む。")
        # 印を消すときも、審査役は、相手のページを読める
        b = self.world.pc("bob")
        reply = b.save(page("common/bar", base=b.base("common/bar"), body=f"**要点**: 版 9 では bar.lib は要らない。[^{self.world.doc('common/bar').get('sources')[0]['id']}]"), maintain=True)
        self.assertRegex(b.wiki("packet", self.assertState(reply, "review").id), r"次のコマンドで読む: `[^`]* show --quiet common/foo`")

    def test_the_other_page_is_in_the_same_draft(self) -> None:
        """まだ公開していない場所は、審査役には読めない。"""
        a = self.world.pc("alice")
        a.write(evidence(), page("render/foo", title="音が途切れる", keywords="foo"))
        body = "**要点**: 要らない。[^two]\n\n> ⚠️ 矛盾: 要るとする記述がある。[相手](/common/foo.md) [新しい](/common/new.md)"
        reply = a.save(evidence("two"), section("move", "render/foo", base=a.base("render/foo"), to="common/foo"), page("common/bar", title="影がちらつく", keywords="bar", body=body),
                       page("common/new", title="起動で落ちる", keywords="new", body="**要点**: 要る。[^two]"))
        packet = a.wiki("packet", self.assertState(reply, "review").id)
        self.assertRegex(packet, r"次のコマンドで読む: `[^`]* show --quiet render/foo`\(common/foo は、この下書きで render/foo から移すページ\)")
        self.assertIn("- 上に出した文章で見る: common/new\n", packet)
        self.assertIn("bar.lib", a.wiki("show", "render/foo"))
        # 印を残したまま直しても、移すページだと分かる
        self.assertState(a.approve(a.save(page("common/bar", body=body.replace("/common/foo.md", "/render/foo.md").replace(" [新しい](/common/new.md)", ""), title="影がちらつく", keywords="bar"), f"===== {MARK} remove move render/foo", draft=reply.id)), "published")
        stem = self.world.doc("common/bar").get("sources")[0]["id"]
        reply = a.save(section("move", "render/foo", base=a.base("render/foo"), to="common/foo"), page("common/bar", base=a.base("common/bar"), body=f"**要点**: 今は要らない。[^{stem}]\n\n> ⚠️ 矛盾: 要るとする記述がある。[相手](/render/foo.md)"))
        self.assertIn("(common/foo は、この下書きで render/foo から移すページ)", a.wiki("packet", self.assertState(reply, "review").id))

    def test_rivals(self) -> None:
        body = "> ⚠️ 矛盾: a。\n> [x](../common/x.md)\n\n[y](../common/y.md)\n\n> 引用 [z](../common/z.md)\n\n```\n> ⚠️ 矛盾: [w](w.md)\n```\n> ⚠️ 矛盾: [外](https://example.com) [v](v.md)"
        self.assertEqual(pages.rivals(body, "wiki/render/a.md"), ["wiki/common/x.md", "wiki/render/v.md"])


class PlaceTest(WikiTest):
    def test_a_page_in_the_wrong_place_is_moved_while_reviewing(self) -> None:
        a, b = self.world.pc("alice"), self.world.pc("bob")
        a.write(evidence(), page("render/foo"))
        self.assertRegex(b.wiki("maintain"), r"render/foo\n   理由: 最近入ったページの抜き取り\n   すること: .*置き場所が逆なら move")
        base = b.base("render/foo")
        self.assertState(b.save(section("move", "render/foo", base=base, to="common/foo"), section("seen", "common/foo", base=base), maintain=True), "published")
        self.assertEqual(self.world.doc("render/foo").get("superseded_by"), "/common/foo.md")
        self.assertIn("見直すページは無い", b.wiki("maintain"))
        self.assertIn("「どこに置くか」の決まりと逆なら", b.wiki("guide", "maintain"))
        # 設定の無い所で見直しても、移せる scope が分かる
        n = self.world.pc("nora", scope=None)
        self.assertIn("置ける所: `common/`、`net/`、`render/`(見直しの下書きでは", n.guide("maintain"))
        self.assertIn("置ける所: `common/`(このプロジェクトには scope の設定が無い)", n.guide("ingest"))


class LinkCase(WikiTest):
    TEXT = "**要点**: [前](/common/gone.md) と [今](/common/live.md) を見る。"

    def setUp(self) -> None:
        super().setUp()
        self.a, self.b = self.world.pc("alice"), self.world.pc("bob")
        self.a.write(evidence(), page("common/gone", title="音が途切れる", keywords="gone"))
        self.a.write(evidence(), page("common/live", title="影がちらつく", keywords="live"))
        self.a.write(evidence("own"), page("common/foo", body=f"{self.TEXT}[^own]"))
        self.assertState(self.b.verify("common/foo", "x"), "published")
        self.stem = self.world.doc("common/foo").get("sources")[0]["id"]
        self.settled = self.world.doc("common/foo")

    def new(self, text: str, **fields: str) -> str:
        return page("common/foo", base=self.b.base("common/foo"), body=f"{text}[^{self.stem}]", **fields)

    def fix(self, text: str, **fields: str):
        return self.b.save(self.new(text, **fields))

    def stem_of(self, name: str) -> str:
        return self.world.doc(name).get("sources")[0]["id"]

    def assertKept(self) -> None:
        """文章は変わらないので、確かめた記録は数え続け、書いた人も替わらない。"""
        doc = self.world.doc("common/foo")
        self.assertEqual((doc.get("status"), doc.get("generated"), doc.get("verified")), ("stable", self.settled.get("generated"), self.settled.get("verified")))


class LinkTest(LinkCase):
    def test_a_broken_link_is_fixed_without_a_review(self) -> None:
        self.world.seed({"wiki/common/gone.md": None})
        self.assertIn("リンクの先が無い: common/gone", self.b.wiki("lint"))
        for text in ("**要点**: [前](/common/live.md) と [今](/common/live.md) を見る。", "**要点**: 前 と [今](/common/live.md) を見る。"):
            with self.subTest(text=text):
                self.world.seed({"wiki/common/foo.md": self.settled.render(pages.PAGE_ORDER)})
                self.assertIn("common/foo: リンクを直した", self.assertState(self.fix(text), "published"))
                self.assertKept()
                self.assertIn("エラー 0 件", self.b.wiki("lint"))
        # ほかの操作と一緒でも、それぞれが分かる
        self.world.seed({"wiki/common/foo.md": self.settled.render(pages.PAGE_ORDER)})
        told = self.b.save(self.new("**要点**: 前 と [今](/common/live.md) を見る。"), section("seen", "common/foo", base=self.b.base("common/foo")), maintain=True)
        self.assertIn("- common/foo: リンクを直した\n- common/foo: 見直した", self.assertState(told, "published"))

    def test_other_changes_are_still_reviewed(self) -> None:
        def reviewed(text: str, **fields: str) -> None:
            with self.subTest(text=text, **fields):
                self.b.wiki("discard", self.assertState(self.fix(text, **fields), "review").id)

        reviewed("**要点**: [前](/common/live.md) と [今](/common/live.md) を見る。")  # 生きているリンクの行き先を替えた
        reviewed("**要点**: 前 と [今](/common/live.md) を見る。")  # 生きているリンクを外した
        reviewed("**要点**: [前](/common/gone.md) と [今](/common/live.md#こちらが正しい) を見る。")  # 行き先の後ろに書いた
        self.world.seed({"wiki/common/gone.md": None})
        reviewed("**要点**: 前 と [今](/common/live.md) を見る。", description="説明も変えた。")
        reviewed("**要点**: 前 と [今](/common/live.md) を読む。")
        self.assertIn("リンクの先が無い", self.assertState(self.fix("**要点**: [前](/common/nowhere.md) と [今](/common/live.md) を見る。"), "errors"))

    def test_a_fix_that_settles_the_page(self) -> None:
        """リンクだけの直しでも、知らない status を決め直して確定に戻すなら、そうと分かるように見せる。"""
        self.world.seed({"wiki/common/gone.md": None})
        self.settled.set("status", "on-hold")
        self.world.seed({"wiki/common/foo.md": self.settled.render(pages.PAGE_ORDER)})
        packet = self.b.wiki("packet", self.assertState(self.fix("**要点**: 前 と [今](/common/live.md) を見る。"), "review").id)
        self.assertIn("## ページ common/foo(行き先の無くなったリンクだけを直し。状態を決め直して、確定にする)", packet)
        self.assertIn("status: on-hold → stable", packet)

    def test_a_link_to_a_page_that_moved(self) -> None:
        self.assertState(self.a.save(section("move", "common/gone", base=self.a.base("common/gone"), to="common/deep/gone")), "published")
        self.assertState(self.fix("**要点**: [前](/common/deep/gone.md) と [今](/common/live.md) を見る。"), "published")
        self.assertIn("](deep/gone.md)", self.world.read("common/foo"))
        self.assertKept()

    def test_only_links_fixed(self) -> None:
        homes = {"wiki/common/live.md": "wiki/common/live.md", "wiki/common/old.md": "wiki/common/live.md"}
        for old, new, expected in (("[a](old.md) b", "[a](live.md) b", True),  # 廃止のページから、移った先へ
                                   ("[a](old.md) b", "a b", False),
                                   ("[a](gone.md)", "a", True),
                                   ("[a](gone.md)", "[b](live.md)", False),  # 表示の文字を変えた
                                   ("[a](gone.md) b", "[a](live.md) [b](live.md)", False),  # 新しく張った
                                   ("[a](gone.md) b", "[a b](live.md)", False),  # リンクになる文字を変えた
                                   ("[a](live.md) b", "[a b](live.md)", False),
                                   ("[a](live.md#x)", "[a](live.md#y)", False),
                                   ("[a](live.md#x)", "[a](live.md)", False),
                                   ("[a](live.md)", "[a](live.md?文)", False),
                                   ("[a](old.md#x)", "[a](live.md#x)", True),
                                   ("[a](old.md#x)", "[a](live.md)", True),
                                   ("[a](old.md#x)", "[a](live.md#y)", False),
                                   ("[a](gone.md#x)", "[a](live.md)", True),
                                   ("[a](gone.md)", "[a](live.md#文)", False),
                                   ("[a](gone.md#[^n])", "[a](live.md)", False),  # 引用が減った
                                   ("[a](gone.md)", "[a](https://example.com)", False),
                                   ("[a](https://example.com)", "a", False),
                                   ("![a](gone.png)", "a", False),
                                   ("[a](gone.md \"説明\")", "a", False),
                                   ("[](gone.md)a", "a", False),
                                   ("[ ](live.md)[a](gone.md)", "[ ](gone.md)a", False),  # 見えないリンクも、同じ所に重ねて隠せない
                                   ("`[a](gone.md)`", "`a`", False),
                                   ("```\n[a](gone.md)\n```", "```\na\n```", False),
                                   ("[a](../../x.md)", "a", True),  # wiki の外へ出る、行き先の無いリンク
                                   ("[a](gone.md) [a](live.md)", "[a](live.md) a", False),
                                   ("- 前。[なぜ？](gone.md) を見る。[今](live.md)", "- 前。なぜ？ を見る。[今](live.md)", True),  # 外すと、文の分け方が変わる
                                   ("**[前。](gone.md)** を見る", "**前。** を見る", True)):
            with self.subTest(old=old, new=new):
                saved = map(pages.one_sentence_per_line, (old, new))  # 保存するときの形
                self.assertEqual(pages.only_links_fixed(*saved, "wiki/common/foo.md", homes.get), expected)


class LinkTogetherTest(LinkCase):
    """リンクを直す間に行き先が変わったとき。行き先のページも、同じ下書きで動かすとき。"""

    def test_the_missing_page_comes_back(self) -> None:
        """審査なしで受け取った直しは、出す時にも、リンクだけの直しでなければ出さない。"""
        self.world.seed({"wiki/common/gone.md": None})
        self.b.wiki("search", "x")  # 消えたことを、先に取り込んでおく
        with mock.patch.object(Repo, "sync", return_value="つながらない"):
            reply = self.assertState(self.fix("**要点**: 前 と [今](/common/live.md) を見る。"), "pending")
        self.a.write(evidence(), page("common/gone", title="音が二重に鳴る", keywords="gone"))
        self.b.repo.update_state(retry_after=0)
        self.assertIn(f"`save --id {reply.id}`", self.b.wiki("search", "x"))
        self.assertIn("[前](gone.md)", self.world.read("common/foo"))
        self.assertKept()

    def test_the_missing_page_comes_back_during_a_review(self) -> None:
        """リンクを直しただけだったページが、審査の間に、文章を変えるページになったら、審査をやり直す。"""
        self.world.seed({"wiki/common/gone.md": None})
        reply = self.b.save(evidence("n"), page("common/other", title="起動で落ちる", keywords="other", body="**要点**: 別。[^n]"), self.new("**要点**: 前 と [今](/common/live.md) を見る。"))
        token = self.b.review(reply)
        self.a.write(evidence(), page("common/gone", title="音が二重に鳴る", keywords="gone"))
        self.assertIn("まだ審査していない中身がある", self.assertState(self.b.approve(reply, token), "review"))
        self.assertKept()

    def test_the_text_changed_during_a_review(self) -> None:
        """リンクを直しただけのページも、審査に通ったと残す。審査の後に文章が変わったら、もう一度見せる。"""
        rest = f"を見る。[^{self.stem}]\n\n- 一つ目。[^{self.stem}]\n\n- 二つ目。"
        self.a.write(self.new(f"**要点**: [前](/common/gone.md) と [今](/common/live.md) {rest}"))
        self.world.seed({"wiki/common/gone.md": None})
        reply = self.b.save(evidence("n"), page("common/other", title="起動で落ちる", keywords="other", body="**要点**: 別。[^n]"), self.new(f"**要点**: 前 と [今](/common/live.md) {rest}"))
        token = self.b.review(reply)
        self.world.seed({"wiki/common/foo.md": self.world.read("common/foo").replace("二つ目。", "二つ目。根拠の無い文。")})
        self.assertState(self.b.approve(reply, token), "review")
        self.assertIn("根拠の無い文。", self.b.wiki("packet", reply.id))
        self.assertState(self.b.approve(reply), "published")

    def test_what_the_reviewer_did_not_see_is_not_counted_as_reviewed(self) -> None:
        """審査を通らずに入ったページの、リンクだけを直す。ほかに審査の要るページがあれば、一緒に見せる。"""
        self.world.seed({"wiki/common/foo.md": self.world.read("common/foo").replace("を見る。", "を見る。根拠の無い文。")})
        self.world.seed({"wiki/common/gone.md": None})
        fixed = self.new("**要点**: 前 と [今](/common/live.md) を見る。根拠の無い文。")
        other = page("common/other", title="起動で落ちる", keywords="other", body="**要点**: 別。[^n]")
        both = self.assertState(self.b.save(evidence("n"), other, fixed), "review")
        packet = self.b.wiki("packet", both.id)
        self.assertIn("## ページ common/foo(行き先の無くなったリンクだけを直し)", packet)
        self.assertIn("根拠の無い文。", packet)
        self.b.wiki("discard", both.id)
        self.assertState(self.b.save(fixed), "published")
        self.assertIn("審査を通らずに入った", self.b.wiki("maintain"))

    def test_the_page_is_merged_into_a_new_one(self) -> None:
        """渡した順が逆でも、生きているリンクを外したことが、審査役に見える。"""
        self.a.write(evidence(), page("render/snd", title="起動で落ちる", keywords="snd"))
        self.a.write(page("common/foo", base=self.a.base("common/foo"), body=f"**要点**: [音](/render/snd.md) を見る。[^{self.stem}]"))
        base = self.b.base("render/snd")
        reply = self.b.save(self.new("**要点**: 音 を見る。"), page("common/snd", title="起動で落ちる", keywords="snd", body=f"**要点**: bar.lib が要る。[^{self.stem_of('render/snd')}]", different_from="render/snd"),
                            section("retire", "render/snd", base=base, to="common/snd"))
        self.b.review(reply)
        self.assertIn("- common/foo: 書いた", self.assertState(self.b.approve(reply), "published"))

    def test_the_page_is_merged_in_the_same_draft(self) -> None:
        self.b.write(section("retire", "common/live", base=self.b.base("common/live"), to="common/gone", to_base=self.b.base("common/gone")),
                     self.new("**要点**: [前](/common/gone.md) と [今](/common/gone.md) を見る。"))
        self.assertEqual(self.world.read("common/foo").count("](gone.md)"), 2)
        self.assertKept()

    def test_the_page_it_moved_to_is_gone(self) -> None:
        self.assertState(self.a.save(section("move", "common/gone", base=self.a.base("common/gone"), to="common/moved")), "published")
        self.world.seed({"wiki/common/moved.md": None})
        self.assertState(self.fix("**要点**: 前 と [今](/common/live.md) を見る。"), "published")
        self.assertKept()
