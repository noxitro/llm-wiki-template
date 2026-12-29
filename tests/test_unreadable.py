"""取り込みと push は通るのに、一部の中身だけを取り寄せられないとき。読めないページを「無い」と取り違えないこと。"""
from __future__ import annotations

import re
import time
import unittest
from unittest import mock

from helpers import WikiTest, evidence, git, page, section, swapped
from llm_wiki.common import parse_time
from llm_wiki.publish import refresh_view
from llm_wiki.repo import Repo, Tree, Unreadable
from llm_wiki.search import Index, find

LOST = "中身を取り寄せられなかった"
SAME = {"title": "foo のリンクが止まる(LNK2019)", "keywords": "LNK2019, bar.lib"}


class TreeTest(WikiTest):
    def test_all_or_nothing(self) -> None:
        self.world.seed({f"wiki/common/{name}.md": name * 9 for name in "abcdefg"})
        a = self.world.pc("alice")
        a.wiki("status")
        a.repo.ensure_clone()
        tree = Tree(a.repo, a.repo.tip())
        tree.write("wiki/common/new.md", "new")
        wanted = [f"wiki/common/{name}.md" for name in ("a", "b", "none", "new")]
        self.assertEqual(tree.read_all(wanted), {"wiki/common/a.md": "a" * 9, "wiki/common/b.md": "b" * 9, "wiki/common/new.md": "new"})
        with self.world.out_of_reach("common/b"), self.assertRaisesRegex(Unreadable, f"^common/b の{LOST}。つながるときに"):
            tree.read_all(wanted)
        with self.world.out_of_reach(*(f"common/{name}" for name in "abcdefg")), self.assertRaisesRegex(Unreadable, f"^common/a、common/b、common/c、common/d、common/e ほか 2 件 の{LOST}"):
            tree.read_all(tree.pages())

    def test_a_number_the_page_once_had(self) -> None:
        """番号が合っているかは、中身を取り寄せなくても、履歴で分かる。"""
        commits = [self.world.seed({"wiki/common/a.md": text, "wiki/common/b.md": "b"}) for text in ("1", "2", "3")]
        a = self.world.pc("alice")
        a.wiki("status")
        a.repo.ensure_clone()
        old, new = (Tree(a.repo, c).oids["wiki/common/a.md"] for c in (commits[0], commits[2]))
        with mock.patch.object(Repo, "read_blobs", side_effect=AssertionError):
            self.assertTrue(a.repo.had(commits[2], "wiki/common/a.md", old))
            self.assertTrue(a.repo.had(commits[2], "wiki/common/a.md", new))
            self.assertFalse(a.repo.had(commits[1], "wiki/common/a.md", new))
            for args in ((commits[2], "wiki/common/b.md", old), (commits[2], "wiki/common/*.md", old), (commits[2], "wiki/common/a.md", "0" * 40), (commits[2], "wiki/common/a.md", ""), (None, "wiki/common/a.md", old)):
                self.assertFalse(a.repo.had(*args), args)


class PurgeTest(WikiTest):
    def test_a_title_is_not_left_in_a_page_that_was_not_read(self) -> None:
        a = self.world.pc("alice")
        a.write(evidence(title="消したい題名"), page())
        raw = self.world.doc("common/build/foo").get("sources")[0]["resource"][1:]
        with self.world.out_of_reach("common/build/foo"):
            for args in ((), ("--yes",)):
                with self.subTest(args=args):
                    self.assertIn(f"common/build/foo の{LOST}", a.admin("purge", raw, *args))
                    self.assertEqual(a.code, 1)
        self.assertIn("消したい題名", self.world.read(f"wiki/{raw}"))
        self.assertIn("消した(", a.admin("purge", raw, "--yes"))
        for name in (f"wiki/{raw}", "common/build/foo"):
            self.assertNotIn("消したい題名", self.world.read(name))

    def test_what_is_erased_is_not_brought_here(self) -> None:
        """根拠を消すのに、前の中身は要らない。消したい中身をこの PC に取り寄せず、サーバーが渡せなくても消せる。"""
        a, b = self.world.pc("alice"), self.world.pc("bob")
        for lost, name, title in ((True, "three", "起動で落ちる"), (False, "two", "影がちらつく")):
            with self.subTest(lost=lost):
                a.write(evidence(name, body=f"> 消したい中身 {name}"), page(f"common/{name}", title=title, keywords=name, body=f"**要点**: 直す。[^{name}]"))
                raw = self.world.doc(f"common/{name}").get("sources")[0]["resource"][1:]
                oid = git("rev-parse", f"main:wiki/{raw}", cwd=self.world.remote).strip()
                if lost:
                    (self.world.remote / "objects" / oid[:2] / oid[2:]).rename(self.world.dir / "kept")
                self.assertIn("消した(", b.admin("purge", raw, "--yes"))
                self.assertEqual(b.repo._here([oid]), [])
                self.assertIn("(中身を消した根拠)", self.world.read(f"wiki/{raw}"))

    def test_what_waits_is_not_taken_back_for_nothing(self) -> None:
        """消せないのに、消すファイルに触れている未公開の書き込みだけを、下書きに戻さない。"""
        a = self.world.pc("alice")
        a.write(evidence(), page())
        a.write(evidence("two"), page("common/two", title="影がちらつく", keywords="shadow", body="**要点**: 影。[^two]"))
        entry = self.world.doc("common/build/foo").get("sources")[0]
        with mock.patch.object(Repo, "push", return_value="通信できない"):
            a.approve(a.save(page(base=a.base("common/build/foo"), body=f"**要点**: 直した。[^{entry['id']}]")))
        self.world.seed({"wiki/index.md": self.world.read("wiki/index.md") + "\n"})
        for lost, name in (("common/two", "common/two"), ("wiki/index.md", "index")):
            with self.subTest(lost=lost), self.world.out_of_reach(lost):
                told = a.admin("purge", entry["resource"], "--yes")
                self.assertIn(f"何も消していない。{name} の{LOST}", told)
                self.assertNotIn("下書きに戻した", told)
                self.assertEqual(len(a.outbox()), 1)
        self.assertIn("下書きに戻した", a.admin("purge", entry["resource"], "--yes"))
        self.assertEqual(a.outbox(), [])

    def test_what_changes_while_removing(self) -> None:
        """下見の後で読めなくなっても、題名を残したまま「消した」と答えない。"""
        a = self.world.pc("alice")
        a.write(evidence(title="消したい題名"), page())
        raw = self.world.doc("common/build/foo").get("sources")[0]["resource"][1:]
        with self.world.out_of_reach("common/build/foo"), mock.patch("wiki_admin._must_read"), mock.patch("wiki_admin._left_beside", return_value=""):
            told = a.admin("purge", raw, "--yes")
        self.assertIn("まだ消せていない(公開されたまま)", told)
        self.assertIn(f"common/build/foo の{LOST}", told)
        self.assertEqual((a.code, a.outbox()), (1, []))
        self.assertIn("消したい題名", self.world.read(f"wiki/{raw}"))

    def test_pages_that_point_to_the_page(self) -> None:
        a = self.world.pc("alice")
        a.write(evidence(), page())
        a.write(evidence("two"), page("common/two", title="別の話", keywords="two", body="**要点**: [元](/common/build/foo.md) を見る。[^two]"))
        with self.world.out_of_reach("common/two"):
            for args in ((), ("--yes",)):
                self.assertIn(f"common/two の{LOST}", a.admin("purge", "common/build/foo", *args))
        self.assertIn("wiki/common/build/foo.md", self.world.files())
        self.assertIn("リンクが切れるページ: common/two", a.admin("purge", "common/build/foo"))


    def test_the_title_does_not_come_back_with_an_old_text(self) -> None:
        """消した根拠の題名が、前に読んだ文章からの直しで、ページに戻らない。"""
        a, b = self.world.pc("alice"), self.world.pc("bob")
        a.write(evidence(), evidence("two", title="消したい題名"), page(body="**要点**: bar.lib が要る。[^log]\n\n- 一つ目。[^log]\n\n- 二つ目。[^two]"))
        log, two = (s["id"] for s in self.world.doc("common/build/foo").get("sources"))
        base, raw = b.base("common/build/foo"), self.world.doc("common/build/foo").get("sources")[1]["resource"][1:]
        a.write(page(base=a.base("common/build/foo"), body=f"**要点**: bar.lib が要る。[^{log}]\n\n- 一つ目。[^{log}]"))
        self.assertIn("消した(", a.admin("purge", raw, "--yes"))
        b.write(page(base=base, body=f"**要点**: bar.lib と baz.lib が要る。[^{log}][^{two}]\n\n- 一つ目。[^{log}]\n\n- 二つ目。[^{two}]"))
        self.assertIn(f"[^{two}]", self.world.read("common/build/foo"))
        self.assertNotIn("消したい題名", self.world.read("common/build/foo"))


class ReadTest(WikiTest):
    def setUp(self) -> None:
        super().setUp()
        self.a, self.b = self.world.pc("alice"), self.world.pc("bob")
        self.a.write(evidence(), page())
        self.a.write(evidence("two", body="> render\n影"), page("common/two", title="影がちらつく", keywords="shadow", tags="render", body="**要点**: 影。[^two]"))

    def test_the_answer_says_what_is_missing(self) -> None:
        note = f"注意: 1 ページの{LOST}ので、下の答えには入っていない(common/build/foo)。つながるときに、もう一度行う"
        for args in (("search", "LNK2019"), ("search", "shadow"), ("list",), ("maintain",), ("guide", "ingest"), ("guide", "maintain")):
            with self.subTest(args=args):
                with self.world.out_of_reach("common/build/foo"):
                    pc = self.world.pc("carol")
                    self.assertIn(note, pc.wiki(*args))
                self.assertNotIn(LOST, pc.wiki(*args))

    def test_a_server_that_does_not_answer(self) -> None:
        """返事が来ずに時間切れになっても、取り寄せられなかったときと同じに、読めた分で答える。待つのは 1 回だけ。"""
        self.b.wiki("lint")
        for name in ("common/build/foo", "common/three"):
            self.world.seed({f"wiki/{name}.md": self.world.read("common/build/foo") + "\n"})
            for args in (("search", "shadow"), ("list",), ("maintain",), ("lint",), ("guide", "ingest"), ("show", "common/build/foo", "common/two")):
                with self.subTest(args=args), self.world.silent("common/build/foo", *({"common/three"} & {name})) as waits:
                    told = self.b.wiki(*args)
                self.assertEqual((self.b.code, len(waits)), (0, 1), told)
                self.assertIn("common/build/foo", told)
                self.assertIn(LOST, told)
                self.assertTrue(args[0] in ("maintain", "lint", "guide") or "影がちらつく" in told, told)
        self.world.seed({"wiki/index.md": self.world.read("wiki/index.md") + "\n"})
        for args in (("search", "shadow"), ("show", "common/two")):
            with self.world.silent("wiki/index.md"):
                self.assertIn("影がちらつく", self.b.wiki(*args))

    def test_nothing_found_is_not_nothing_there(self) -> None:
        with self.world.out_of_reach("common/build/foo"):
            told = self.b.wiki("search", "LNK2019")
            self.assertIn("当たり 0 件", told)
            self.assertIn("「無い」とは言えない", told)
            self.assertNotIn("wiki には無い", told)
            self.assertIn("common/two", self.b.wiki("search", "shadow"), "読めた分では答える")
        self.assertIn("common/build/foo", self.b.wiki("search", "LNK2019"))
        self.assertIn("それでも無ければ、wiki には無い", self.b.wiki("search", "nowhere"))

    def test_every_row_is_in_some_part(self) -> None:
        """続きを読む間に、取り寄せられるかどうかが変わっても、どちらの部にも出ない行を作らない。読めなかったことは、どの部にも付ける。"""
        text = self.world.read("common/two")
        self.world.seed({f"wiki/common/many/p{i:03}.md": text.replace("影がちらつく", f"題名 {i:03} " + "あ" * 40) for i in range(160)})
        lost = [f"common/many/p{i}" for i in (158, 159)]
        whole = self.b.wiki("list") + self.b.wiki("list", "--part", "2")
        self.assertIn("[2/2]", whole)
        rows = set(re.findall(r"common/many/p\d+", whole))
        for first in (True, False):
            told = []
            for part in ("1", "2"):
                if (part == "1") == first:
                    self.world.seed({f"wiki/{name}.md": self.world.read(name) + f"\n{part}\n" for name in lost})
                    with self.world.out_of_reach(*lost):
                        self.b.wiki("search", "x")  # 続きの部は取り込まない。同じ PC の、ほかのセッションが取り込んだとき
                        told.append(self.b.wiki("list", "--part", part))
                    self.assertIn(f"2 ページの{LOST}", told[-1])
                else:
                    told.append(self.b.wiki("list", "--part", part))
            self.assertEqual(set(re.findall(r"common/many/p\d+", "".join(told))), rows, first)

    def test_the_rest_of_a_list_is_the_rest_of_the_same_list(self) -> None:
        """続きを読む間に、ほかの人がページを消しても、間の行が抜けない。間が空いても同じ。"""
        text = self.world.read("common/two")
        self.world.seed({f"wiki/common/many/p{i:03}.md": text.replace("影がちらつく", f"題名 {i:03} " + "あ" * 40) for i in range(160)})
        self.b.fetch_interval = self.config["fetch_interval_seconds"]
        told = self.b.wiki("list")
        self.world.seed({f"wiki/common/many/p{i:03}.md": None for i in range(4)})
        self.b.repo.update_state(fetched=time.time() - 3600)
        self.assertEqual(len(set(re.findall(r"common/many/p\d+", told + self.b.wiki("list", "--part", "2")))), 160)
        self.assertNotIn("p000", self.b.wiki("list"))

    def test_the_layers_under_a_lost_tip(self) -> None:
        """先端の印が壊れて、つながらない。前に重ねた分があっても、公開済みの分だけを見る点検は、できたことにしない。"""
        with mock.patch.object(Repo, "push", return_value="通信できない"):
            self.b.approve(self.b.save(evidence("three"), page("common/three", title="起動で落ちる", keywords="boot", body="**要点**: 起動。[^three]")))
        self.b.wiki("search", "x")
        self.world.remote.rename(self.world.dir / "gone")
        with mock.patch.object(Repo, "tip", return_value=None), mock.patch.object(Repo, "unsure", return_value=True):
            for command in ("lint", "maintain"):
                self.assertEqual(self.b.wiki(command).state, "git_error")
            self.assertIn("common/build/foo", self.b.wiki("search", "LNK2019"))
            self.b.repo.update_state(empty=True)  # 空の wiki に、最初の中身だけを重ねてある。その後で、ほかの人が書いたかもしれない
            self.assertEqual(self.b.wiki("search", "LNK2019").state, "git_error")

    def test_a_copy_that_was_never_filled_is_not_an_answer(self) -> None:
        """何も取り込めていないのに、「無い」「0 ページ」「見直すページは無い」と答えない。"""
        self.b.wiki("show", "common/two")
        with mock.patch.object(Repo, "tip", return_value=None), mock.patch.object(Repo, "unsure", return_value=True), mock.patch.object(Repo, "view", return_value=None):
            for args in (("search", "LNK2019"), ("show", "common/two"), ("list",), ("maintain",), ("lint",), ("history",)):
                with self.subTest(args=args):
                    told = self.b.wiki(*args)
                    self.assertEqual((told.state, self.b.code), ("git_error", 1))
                    self.assertIn("まだ取り込めていない", told)
                    self.assertNotRegex(told, "無い(?!い)[。(\n]|0 ページ|0 件")
            self.assertIn("探し方", self.b.wiki("guide", "query"))

    def test_the_old_text_is_not_an_answer(self) -> None:
        """前の文章を索引に持っていても、今の文章を取り寄せられなければ、そう言う。"""
        self.assertIn("common/build/foo", self.b.wiki("search", "LNK2019"))
        stem = self.world.doc("common/build/foo").get("sources")[0]["id"]
        self.a.write(page(base=self.a.base("common/build/foo"), body=f"**要点**: 直した。[^{stem}]"))
        with self.world.out_of_reach("common/build/foo"):
            self.assertIn(LOST, self.b.wiki("search", "LNK2019"))

    def test_lint(self) -> None:
        raw = self.world.doc("common/build/foo").get("sources")[0]["resource"][1:]
        with self.world.out_of_reach("common/two", f"wiki/{raw}"):
            told = self.b.wiki("lint")
        self.assertIn(f"common/two  {LOST}", told)
        self.assertIn(f"根拠  1 件の{LOST}ので、点検していない({raw[:-3]})", told)
        self.assertIn("エラー 0 件 / 警告 2 件", told)
        self.assertIn("エラー 0 件 / 警告 0 件", self.b.wiki("lint"))

    def test_another_session_changes_the_index_while_reading(self) -> None:
        """別のセッションが、読む間に索引を書き換えただけなら、読み直す。取り寄せられないとは言わない。"""
        repo = self.b.repo
        self.b.wiki("search", "x")
        self.world.seed({"wiki/common/three.md": self.world.read("common/two").replace("影", "音")})
        with swapped(LLM_WIKI_HOME=str(self.b.home)):
            repo.sync()
            old, new, real, done = Tree(repo, f"{repo.tip()}~1"), Tree(repo, repo.tip()), Tree.read_many, []

            def read(tree: Tree, paths) -> dict[str, str]:
                found = real(tree, list(paths))
                if tree is new and not done:
                    done.append(True)
                    with Index(repo, Tree(repo, f"{repo.tip()}~2"), self.config):  # common/two も無かった頃の木で、索引を合わせ直す
                        pass
                return found
            with mock.patch.object(Tree, "read_many", read), Index(repo, new, self.config) as index:
                self.assertEqual((done, index.absent), ([True], []))
                self.assertEqual(set(index.all()), set(new.pages()))
            with Index(repo, old, self.config) as index:
                self.assertEqual((set(index.all()), index.absent), (set(old.pages()), []))

    def test_another_session_cannot_read_what_i_am_reading(self) -> None:
        """今の文章を取り寄せられない別のセッションが索引を合わせても、前の文章を読んでいるセッションの答えから、ページは消えない。"""
        repo, foo = self.b.repo, "wiki/common/build/foo.md"
        self.b.wiki("search", "x")
        with swapped(LLM_WIKI_HOME=str(self.b.home)), Index(repo, Tree(repo, repo.tip()), self.config) as mine:
            self.world.seed({foo: self.world.read("common/build/foo").replace("LNK2019", "zebra")})
            repo.sync()
            with self.world.out_of_reach("common/build/foo"), Index(repo, Tree(repo, repo.tip()), self.config) as other:
                self.assertEqual((other.absent, foo in other.all(), other.unreadable()), ([foo], False, []))
                self.assertEqual(find(other, ["LNK2019"], None, self.config, self.now)[1], 0)
            self.assertEqual((mine.absent, foo in mine.all()), ([], True))
            self.assertEqual(find(mine, ["LNK2019"], None, self.config, self.now)[1], 1)
            with Index(repo, Tree(repo, repo.tip()), self.config) as later:
                self.assertEqual((later.absent, [find(later, [w], None, self.config, self.now)[1] for w in ("LNK2019", "zebra")]), ([], [0, 1]))


class WriteCase(WikiTest):
    def setUp(self) -> None:
        super().setUp()
        self.a, self.b = self.world.pc("alice"), self.world.pc("bob")
        self.a.write(evidence(), page())

    def pending(self, *sections: str) -> None:
        with mock.patch.object(Repo, "push", return_value="error: 403"):
            reply = self.b.save(*sections)
            self.assertState(self.b.approve(reply) if reply.state == "review" else reply, "pending")


class WriteTest(WriteCase):
    def test_a_similar_page_that_was_not_read(self) -> None:
        with self.world.out_of_reach("common/build/foo"):
            told = self.assertState(self.b.save(evidence(), page("common/zoo", **SAME)), "errors")
            self.assertIn(f"似たページが無いかを、確かめられない。common/build/foo の{LOST}", told)
            self.assertIn(f"`save --id {told.id}` だけを動かす", told)
            draft = told.id
            for _ in range(self.config["max_reviews"] + 6):  # 待っているだけなので、直した回数には数えない
                self.assertState(self.b.save_again(draft), "errors")
        told = self.assertState(self.b.save_again(draft), "similar")
        self.assertIn("- common/build/foo:", told)
        self.assertNotIn("wiki/common/zoo.md", self.world.files())

    def test_what_is_already_judged_does_not_stop(self) -> None:
        """別の話題だと答えたページと、今あるページの直しは、比べる必要が無いので、止めない。"""
        base, stem = self.b.base("common/build/foo"), self.world.doc("common/build/foo").get("sources")[0]["id"]
        self.a.write(evidence("two"), page("common/two", title="影がちらつく", keywords="shadow", body="**要点**: 影。[^two]"))
        with self.world.out_of_reach("common/two"):
            self.assertState(self.b.save(page(base=base, body=f"**要点**: 直した。[^{stem}]")), "review")
            self.assertState(self.b.save(evidence(), page("common/three", title="音が途切れる", keywords="sound", different_from="common/two")), "review")

    def test_the_page_i_read_is_not_gone(self) -> None:
        """今もある番号なのに、写し間違えたように言わない。"""
        base, stem = self.b.base("common/build/foo"), self.world.doc("common/build/foo").get("sources")[0]["id"]
        with self.world.out_of_reach("common/build/foo"):
            told = self.assertState(self.b.save(page(base=base, body=f"**要点**: 直した。[^{stem}]")), "errors")
            self.assertIn(f"common/build/foo の{LOST}", told)
            self.assertNotIn("番号のページが無い", told)
        self.assertState(self.b.approve(self.b.save_again(told.id)), "published")
        told = self.assertState(self.b.save(page(base="0" * 40, body=f"**要点**: 直した。[^{stem}]")), "errors")
        self.assertIn("番号のページが無い", told)

    def test_the_old_text_i_read_is_not_gone(self) -> None:
        """読んだ後に、ほかの人が直した。前の番号を「無い」と言って替えさせると、相手の直しを、知らずに消す。"""
        base, stem = self.b.base("common/build/foo"), self.world.doc("common/build/foo").get("sources")[0]["id"]
        self.a.write(page(base=self.a.base("common/build/foo"), body=f"**要点**: bar.lib が要る。[^{stem}]\n\n- alice の行。[^{stem}]"))
        with self.world.out_of_reach(base):
            told = self.assertState(self.b.save(page(base=base, description="bob の説明。", body=None)), "errors")
        self.assertIn(f"base の番号の文章を読めない。common/build/foo の{LOST}", told)
        self.assertState(self.b.approve(self.b.save_again(told.id)), "published")
        self.assertIn("alice の行", self.world.read("common/build/foo"))
        self.assertIn("bob の説明。", self.world.read("common/build/foo"))

    def test_a_page_written_again_is_not_asked_for_twice(self) -> None:
        """ぶつかった後に全部を書き直して渡した。番号の文章を読めなかっただけで、「番号だけを替えた」と言わない。"""
        base, stem = self.b.base("common/build/foo"), self.world.doc("common/build/foo").get("sources")[0]["id"]
        self.a.write(page(base=self.a.base("common/build/foo"), body=f"**要点**: alice の文。[^{stem}]"))
        told = self.assertState(self.b.save(page(base=base, body=f"**要点**: bob の文。[^{stem}]")), "conflict")
        new = self.b.base("common/build/foo")
        with self.world.out_of_reach("common/build/foo"):
            again = page(base=new, type="Finding", title="foo", description="d。", tags="build", keywords="LNK2019", confidence="◎", body=f"**要点**: 二人の文。[^{stem}]")
            self.assertState(self.b.save(again, draft=told.id), "errors")
        self.assertState(self.b.save_again(told.id), "review")

    def test_old_evidence_keeps_its_title(self) -> None:
        """前からある根拠を引用するとき、題名を取り寄せられないまま、ファイルの名前を題名にしない。"""
        entry = self.world.doc("common/build/foo").get("sources")[0]
        mine = page("common/zoo", title="影がちらつく", keywords="shadow", body=f"**要点**: 影。[^{entry['id']}]")
        with self.world.out_of_reach(f"wiki{entry['resource']}"):
            told = self.assertState(self.b.save(mine), "errors")
        self.assertIn(LOST, told)
        self.assertState(self.b.approve(self.b.save_again(told.id)), "published")
        self.assertEqual(self.world.doc("common/zoo").get("sources")[0]["title"], "ビルドの出力")


class SendTest(WriteCase):
    def test_a_passed_review_is_not_asked_for_again(self) -> None:
        reply = self.b.save(evidence("two"), page("common/two", title="影がちらつく", keywords="shadow", body="**要点**: 影。[^two]"))
        token = self.b.review(reply)
        self.a.write(evidence("three"), page("common/three", title="音が途切れる", keywords="sound", body="**要点**: 音。[^three]"))
        with self.world.out_of_reach("common/three"):
            told = self.assertState(self.b.approve(reply, token), "errors")
        self.assertIn("同じコマンドをもう一度動かす", told)
        self.assertState(self.b.approve(reply, token), "published")

    def test_without_a_connection_the_writing_waits_by_itself(self) -> None:
        """ほかの人の新しいページを、中身を読む前に切れた。つながらない間も書けて、つながれば自動で出る。"""
        reply = self.b.save(evidence("two"), page("common/two", title="影がちらつく", keywords="shadow", body="**要点**: 影。[^two]"))
        token = self.b.review(reply)
        self.a.write(evidence("three"), page("common/three", title="音が途切れる", keywords="sound", body="**要点**: 音。[^three]"))
        self.b.wiki("show", "common/build/foo")
        gone = self.world.dir / "gone"
        self.world.remote.rename(gone)
        told = self.assertState(self.b.approve(reply, token), "pending")
        self.assertIn("つながらないので、次のページとは、似ているかを比べていない: common/three", told)
        self.assertState(self.b.save(evidence(), page("common/zoo", title="起動で落ちる", keywords="boot")), "review")
        gone.rename(self.world.remote)
        self.b.repo.update_state(retry_after=0)
        self.b.wiki("search", "x")
        self.assertIn("wiki/common/two.md", self.world.files())

    def test_old_evidence_can_be_cited_without_a_connection(self) -> None:
        """中身を読んだことのない根拠でも、つながらない間に引用できる。公開するときに、本当の題名になる。"""
        entry = self.world.doc("common/build/foo").get("sources")[0]
        self.b.wiki("show", "common/build/foo")
        gone = self.world.dir / "gone"
        self.world.remote.rename(gone)
        reply = self.b.save(page("common/zoo", title="影がちらつく", keywords="shadow", body=f"**要点**: 影。[^{entry['id']}]"))
        self.assertState(self.b.approve(reply), "pending")
        self.assertIn("影。", self.b.wiki("show", "common/zoo"), "仮の題名で、重ねて読める")
        gone.rename(self.world.remote)
        self.b.repo.update_state(retry_after=0)
        with self.world.out_of_reach(f"wiki{entry['resource']}"):  # つながっても題名を読めなければ、まだ出さない
            self.assertIn("影。", self.b.wiki("show", "common/zoo"))
            self.assertEqual(len(self.b.outbox()), 1)
        self.b.repo.update_state(retry_after=0)
        self.b.wiki("search", "x")
        self.assertEqual(self.world.doc("common/zoo").get("sources")[0]["title"], "ビルドの出力")

    def test_the_evidence_is_not_replaced_by_its_namesake(self) -> None:
        """題名がファイルの名前と同じでも、ページが指している根拠を、同じ名前の別の根拠に替えない。"""
        text = self.world.read(f"wiki{self.world.doc('common/build/foo').get('sources')[0]['resource']}")
        self.world.seed({f"wiki/raw/2026/{day}/spec.md": re.sub("(?m)^title: .*$", f"title: {title}", text) for day, title in (("01/01", "別の資料"), ("02/02", "spec"))})
        foo = self.world.read("common/build/foo")
        entry = self.world.doc("common/build/foo").get("sources")[0]
        self.world.seed({"wiki/common/build/foo.md": foo.replace(entry["resource"], "/raw/2026/02/02/spec.md").replace(entry["id"], "spec").replace("ビルドの出力", "spec")})
        self.a.write(page(base=self.a.base("common/build/foo"), description="説明だけ直す。", body=None))
        found = self.world.doc("common/build/foo")
        self.assertEqual(found.get("description"), "説明だけ直す。")
        self.assertEqual([(s["resource"], s["title"]) for s in found.get("sources")], [("/raw/2026/02/02/spec.md", "spec")])

    def test_the_title_for_now_is_never_published(self) -> None:
        """仮の題名の付いたページを読んで直し、その根拠を、ほかの人が先にページから外していた。"""
        foo, own = "common/build/foo", self.world.doc("common/build/foo").get("sources")[0]["id"]
        self.a.write(evidence("two", title="影の出力"), page("common/two", title="影がちらつく", keywords="shadow", body="**要点**: 影。[^two]"))
        two = self.world.doc("common/two").get("sources")[0]["id"]
        base, shadow, text = self.b.base(foo), f"\n\n- 影の話。[^{two}]", f"\n\n- 一つ目。[^{own}]\n\n- 二つ目。[^{own}]\n\n- 三つ目。[^{own}]"
        point = f"**要点**: bar.lib が要る。[^{own}]"
        gone = self.world.dir / "gone"
        self.world.remote.rename(gone)
        self.assertState(self.b.approve(self.b.save(page(base=base, body=point + shadow + text))), "pending")
        second = self.b.save(page(base=self.b.base(foo), body=f"{point}{shadow}{text}[^{two}]"))
        token = self.b.review(second)
        gone.rename(self.world.remote)
        self.b.repo.update_state(retry_after=0)
        self.b.wiki("search", "x")
        self.assertEqual([s["title"] for s in self.world.doc(foo).get("sources")], ["ビルドの出力", "影の出力"])
        self.a.write(page(base=self.a.base(foo), body=point + text))
        self.assertState(self.b.approve(second, token), "published")
        self.assertEqual([s["title"] for s in self.world.doc(foo).get("sources")], ["ビルドの出力", "影の出力"])

    def test_a_draft_is_kept_when_the_answer_never_comes(self) -> None:
        """つながったまま返事が来ず、時間切れになっても、下書きの番号を返し、審査に通った分は残して後で出す。"""
        stem = self.world.doc("common/build/foo").get("sources")[0]["id"]
        mine = self.b.save(page(base=self.b.base("common/build/foo"), description="bob の説明。", body=None))
        token = self.b.review(mine)
        self.a.write(page(base=self.a.base("common/build/foo"), body=f"**要点**: bar.lib が要る。[^{stem}]\n\n- alice の行。[^{stem}]"))
        with self.world.silent("common/build/foo"):
            told = self.assertState(self.b.save(evidence("two"), page("common/two", title="影がちらつく", keywords="shadow", body="**要点**: 影。[^two]")), "errors")
            self.assertIn(f"`save --id {told.id}` だけを動かす", told)
        before = git("rev-parse", "main~1", cwd=self.world.remote)
        with self.world.silent("common/build/foo"), mock.patch("llm_wiki.session.Session.open", lambda session: Tree(session.repo, before)):
            self.assertState(self.b.approve(mine, token), "pending")
        self.assertEqual(len(self.b.outbox()), 1)
        self.b.repo.update_state(retry_after=0)
        self.b.wiki("search", "x")
        for text in ("alice の行", "bob の説明。"):
            self.assertIn(text, self.world.read("common/build/foo"))

    def test_the_format_that_was_not_read(self) -> None:
        """形の番号を読めないまま、古い版のプラグインから、新しい形の wiki に書かない。"""
        reply = self.b.save(evidence("two"), page("common/two", title="影がちらつく", keywords="shadow", body="**要点**: 影。[^two]"))
        token = self.b.review(reply)
        self.world.seed({"wiki/index.md": self.world.read("wiki/index.md").replace("x-llm-wiki-format: 2", "x-llm-wiki-format: 99")})
        with self.world.out_of_reach("wiki/index.md"):
            self.assertIn(f"ページの形の番号を確かめられない。index の{LOST}", self.assertState(self.b.approve(reply, token), "pending"))
            self.assertIn("common/build/foo", self.b.wiki("search", "LNK2019"))
        self.b.repo.update_state(retry_after=0)
        self.b.wiki("search", "x")
        self.assertEqual(len(self.b.outbox()), 1)
        self.assertNotIn("wiki/common/two.md", self.world.files())
        self.assertState(self.b.save(evidence(), page("common/zoo", title="起動で落ちる", keywords="boot")), "outdated")

    def test_the_format_is_not_needed_to_begin(self) -> None:
        """形の番号を読めないだけなら、決まりを出し、下書きを受け取り、審査まで進む。確かめるのは、公開の直前。"""
        self.b.wiki("search", "x")
        self.world.seed({"wiki/index.md": self.world.read("wiki/index.md") + "\n"})
        with self.world.silent("wiki/index.md"):
            self.assertState(self.b.save(evidence("three"), page("common/three", title="音が途切れる", keywords="sound", body="**要点**: 音。[^three]")), "review")
        with self.world.out_of_reach("wiki/index.md"):
            for name in ("ingest", "maintain"):
                self.assertIn("手順", self.b.wiki("guide", name))
            reply = self.assertState(self.b.save(evidence("two"), page("common/two", title="影がちらつく", keywords="shadow", body="**要点**: 影。[^two]")), "review")
            self.assertState(self.b.approve(reply), "pending")
        self.assertNotIn("wiki/common/two.md", self.world.files())
        self.b.repo.update_state(retry_after=0)
        self.b.wiki("search", "x")
        self.assertIn("wiki/common/two.md", self.world.files())


class WaitingTest(WriteCase):
    def test_what_was_written_together_is_not_gone(self) -> None:
        """まだ公開していない書き込みの、1 ページだけを重ねられないとき、一緒に書いた新しいページを「無い」と言わない。"""
        base, stem = self.b.base("common/build/foo"), self.world.doc("common/build/foo").get("sources")[0]["id"]
        reply = self.b.save(evidence("two"), page(base=base, description="bob の説明。", body=None), page("common/two", title="影がちらつく", keywords="shadow", body="**要点**: 影。[^two]"))
        token = self.b.review(reply)
        with mock.patch.object(Repo, "push", return_value="error: 403"):
            self.assertState(self.b.approve(reply, token), "pending")
        two, raw = self.b.base("common/two"), re.findall(r"raw/2026/12/22/two-[0-9a-f]{8}", self.b.wiki("show", "common/two"))[:1]
        self.a.write(page(base=self.a.base("common/build/foo"), body=f"**要点**: bar.lib が要る。[^{stem}]\n\n- alice の行。[^{stem}]"))
        note = f"注意: まだ公開していない書き込みを、今のページに重ねられない({LOST})。次のページは、その書き込みの前の形か、無いように見える: common/build/foo、common/two。"
        with self.world.out_of_reach("common/build/foo"):
            told = self.b.wiki("show", "common/two")
            self.assertIn(note, told)
            self.assertNotIn("このページは無い", told)
            told = self.b.wiki("search", "shadow")
            self.assertIn(note, told)
            self.assertIn("「無い」とは言えない", told)
            self.assertNotIn("無い\n", self.b.wiki("show", *raw))
            for body in (f"**要点**: [影](/common/two.md) を見る。[^{stem}]", f"**要点**: [影](two) を見る。[^{stem}]", f"**要点**: 影。[^{raw[0][len('raw/2026/12/22/'):]}]"):  # 正しいリンクと引用を、直させない
                told = self.assertState(self.b.save(page("common/three", title="起動で落ちる", keywords="boot", body=body)), "errors")
                self.assertIn("まだ公開していない前の書き込みを、重ねて読めない。", told)
                self.assertNotIn("直す所", told)
                self.b.wiki("discard", told.id)
            told = self.assertState(self.b.save(page("common/two", base=two, title="影がちらつく", description="直した。", body=None)), "errors")
            self.assertIn(f"まだ公開していない前の書き込みを、重ねて読めない。common/two の{LOST}", told)
            self.assertEqual(len(self.b.outbox()), 1)
        self.b.repo.update_state(retry_after=0)
        self.assertNotIn("重ねられない", self.b.wiki("show", "common/two"))
        self.assertIn("alice の行", self.world.read("common/build/foo"))
        self.assertIn("wiki/common/two.md", self.world.files())

    def test_only_what_stands_on_it_is_held_back(self) -> None:
        """重ねられない書き込みと関係の無いページや、scope を足す操作のことで、書くのを止めない。"""
        foo, stem = "common/build/foo", self.world.doc("common/build/foo").get("sources")[0]["id"]
        self.a.write(evidence("two"), page("common/two", title="影がちらつく", keywords="shadow", body="**要点**: 影。[^two]"))
        two = self.world.doc("common/two").get("sources")[0]["id"]
        self.pending(page(base=self.b.base(foo), description="bob の説明。", body=None))
        self.pending(page("common/two", base=self.b.base("common/two"), title="影がちらつく", body=f"**要点**: bob の影。[^{two}]"))
        self.a.write(page(base=self.a.base(foo), body=f"**要点**: alice の文。[^{stem}]"), page("common/two", base=self.a.base("common/two"), title="影がちらつく", body=f"**要点**: alice の影。[^{two}]"))
        with self.world.out_of_reach(foo):
            told = self.b.wiki("show", "common/two")
            self.assertIn("alice の影", told)
            self.assertIn("無いように見える: common/build/foo。", told)
            self.assertState(self.b.save(page("common/two", base=self.b.base("common/two"), title="影がちらつく", body=f"**要点**: 二人の影。[^{two}]")), "review")

    def test_a_scope_that_waits_is_not_a_page(self) -> None:
        with mock.patch.object(Repo, "push", return_value="error: 403"):
            self.b.admin("add-scope", "audio", "--description", "音", "--yes")
        self.assertEqual(len(self.b.outbox()), 1)
        self.world.seed({"wiki/index.md": self.world.read("wiki/index.md") + "\n"})
        with self.world.out_of_reach("wiki/index.md"):
            self.assertNotIn(".gitkeep", self.b.wiki("search", "nowhere"))
            self.assertState(self.b.save(evidence("two"), page("common/two", title="影がちらつく", keywords="shadow", body="**要点**: 影。[^two]")), "review")

    def test_the_record_belongs_to_one_view(self) -> None:
        """重ねられなかったという記録は、その時の読む位置のもの。別の版か別のセッションが重ね直したら、使わない。"""
        foo, stem = "common/build/foo", self.world.doc("common/build/foo").get("sources")[0]["id"]
        self.pending(evidence("two"), page(base=self.b.base(foo), description="bob の説明。", body=None), page("common/two", title="影がちらつく", keywords="shadow", body="**要点**: 影。[^two]"))
        self.a.write(page(base=self.a.base(foo), body=f"**要点**: alice の文。[^{stem}]"))
        with self.world.out_of_reach(foo):
            self.assertIn("重ねられない", self.b.wiki("show", foo))
        with swapped(LLM_WIKI_HOME=str(self.b.home)):
            before = self.b.repo.state()["hidden"]
            self.assertEqual([sorted(files)[:2] for files in before[1].values()], [["wiki/common/build/foo.md", "wiki/common/two.md"]])
            with self.b.repo.lock():
                refresh_view(self.b.repo, self.config, self.now)
            self.assertEqual(self.b.repo.state()["hidden"][1], {})
            self.b.repo.update_state(hidden=before)  # 1.2.0 までは、この記録を書き直さない
        self.assertNotIn("重ねられない", self.b.wiki("show", foo))
        self.assertState(self.b.save(page(base=self.b.base(foo), description="二つ目の説明。", body=None)), "review")

    def test_the_record_ends_with_the_writing(self) -> None:
        """この記録を知らない版(1.2.0 まで)が、書き込みを取り消しても、もう無い書き込みのことで止め続けない。"""
        foo, stem = "common/build/foo", self.world.doc("common/build/foo").get("sources")[0]["id"]
        self.pending(page(base=self.b.base(foo), description="bob の説明。", body=None))
        self.a.write(page(base=self.a.base(foo), body=f"**要点**: alice の文。[^{stem}]"))
        with self.world.out_of_reach(foo):
            self.assertIn("重ねられない", self.b.wiki("show", foo))
        before = self.b.repo.state()["hidden"]
        self.b.wiki("discard", list(before[1])[0].rsplit("-", 1)[-1])
        self.assertEqual(self.b.outbox(), [])
        self.b.repo.update_state(hidden=before)
        self.assertEqual(before[0], self.b.repo.view())
        self.assertNotIn("重ねられない", self.b.wiki("show", foo))
        self.assertState(self.b.save(page(base=self.b.base(foo), description="二つ目の説明。", body=None)), "review")

    def test_what_was_just_published_is_not_gone(self) -> None:
        """1 件ずつ公開している途中に、別のセッションが読む。もう公開した分も、読む位置には、まだ無い。"""
        foo, stem = "common/build/foo", self.world.doc("common/build/foo").get("sources")[0]["id"]
        self.pending(evidence("two"), page(base=self.b.base(foo), description="bob の説明。", body=None), page("common/two", title="影がちらつく", keywords="shadow", body="**要点**: 影。[^two]"))
        self.pending(evidence("three"), page("common/three", title="起動で落ちる", keywords="boot", body="**要点**: 起動。[^three]"))
        self.a.write(page(base=self.a.base(foo), body=f"**要点**: alice の文。[^{stem}]"))
        with self.world.out_of_reach(foo):
            self.assertIn("無いように見える: common/build/foo、common/two。", self.b.wiki("show", foo))
        self.b.repo.update_state(retry_after=0)
        real, told = Repo.push, []

        def push(repo: Repo, commit: str) -> str:
            told.append("" if len(told) < 2 else self.b.wiki("show", "common/two"))
            return "error: 500" if len(told) == 1 else real(repo, commit)

        with mock.patch.object(Repo, "push", push):
            self.b.wiki("search", "x")
        self.assertEqual(len(told), 3)
        self.assertIn("無いように見える: common/build/foo、common/two。", told[2])
        self.assertEqual(self.b.outbox(), [])
        self.assertNotIn("重ねられない", self.b.wiki("show", "common/two"))

    def test_a_check_on_a_page_that_waits(self) -> None:
        """重ねられないページに足した「確かめた記録」の根拠も、「無い」と言わない。"""
        foo, stem = "common/build/foo", self.world.doc("common/build/foo").get("sources")[0]["id"]
        self.a.write(evidence("two"), page("common/two", title="影がちらつく", keywords="shadow", body="**要点**: 影。[^two]"))
        self.pending(page(base=self.b.base(foo), description="bob の説明。", body=None), section("move", "common/two", base=self.b.base("common/two"), to="common/new"))
        self.pending(evidence("again"), section("verify", "common/new", base=self.b.base("common/new"), evidence="again"))
        again = re.findall(r"raw/2026/12/22/again-[0-9a-f]{8}", self.b.wiki("show", "common/new"))[0]
        self.a.write(page(base=self.a.base(foo), body=f"**要点**: alice の文。[^{stem}]"))
        with self.world.out_of_reach(foo):
            self.assertIn(LOST, self.b.wiki("show", again))
            told = self.assertState(self.b.save(page("common/three", title="起動で落ちる", keywords="boot", body=f"**要点**: 起動。[^{again.rsplit('/', 1)[1]}]")), "errors")
            self.assertIn("まだ公開していない前の書き込みを、重ねて読めない。", told)

    def test_a_link_to_a_page_that_is_there(self) -> None:
        """重ねられないページでも、公開済みの文章があれば、リンクは切れない。ほかのページの直しは、つながっていなくても書ける。"""
        foo, stem = "common/build/foo", self.world.doc("common/build/foo").get("sources")[0]["id"]
        text = "**要点**: [前提](/common/build/foo.md) を見る。"
        self.a.write(evidence("three"), page("common/three", title="起動で落ちる", keywords="boot", body=f"{text}[^three]"))
        three = self.world.doc("common/three").get("sources")[0]["id"]
        base = self.b.base("common/three")
        self.pending(page(base=self.b.base(foo), description="bob の説明。", body=None))
        self.a.write(page(base=self.a.base(foo), body=f"**要点**: alice の文。[^{stem}]"))
        with self.world.out_of_reach(foo):
            self.assertIn("重ねられない", self.b.wiki("show", foo))
            reply = self.assertState(self.b.save(page("common/three", base=base, title="起動で落ちる", body=f"{text}もう一度起動する。[^{three}]")), "review")
            gone = self.world.dir / "gone"
            self.world.remote.rename(gone)
            self.assertState(self.b.approve(reply), "pending")
            self.assertState(self.b.save(evidence("four"), page("common/four", title="音が途切れる", keywords="sound", body=f"{text}[^four]")), "review")
        gone.rename(self.world.remote)
        self.b.repo.update_state(retry_after=0)
        self.b.wiki("search", "x")
        self.assertIn("もう一度起動する。", self.world.read("common/three"))

    def test_a_page_that_waits_is_taken_back_with_a_word_about_its_evidence(self) -> None:
        """重ねられない未公開のページを消すとき、公開済みの根拠が残ることを、黙っていない。"""
        entry = self.world.doc("common/build/foo").get("sources")[0]
        self.pending(page(base=self.b.base("common/build/foo"), description="bob の説明。", body=None), page("common/two", title="影がちらつく", keywords="shadow", body=f"**要点**: 影。[^{entry['id']}]"))
        self.pending(section("move", "common/two", base=self.b.base("common/two"), to="common/new"))
        self.a.write(page(base=self.a.base("common/build/foo"), body=f"**要点**: alice の文。[^{entry['id']}]"))
        with self.world.out_of_reach("common/build/foo"):
            for args in (("common/two",), ("common/new",), ("common/new", "--yes")):
                self.assertIn(f"そのまま残る、このページの根拠: {entry['resource'][1:-3]}(", self.b.admin("purge", *args))
        self.assertEqual(self.b.outbox(), [])

    def test_the_evidence_a_later_writing_added(self) -> None:
        """前の書き込みは重ねて読めて、その上に重ねた書き込みだけを読めないときも、後の方が足した公開済みの根拠を、黙っていない。"""
        entry = self.world.doc("common/build/foo").get("sources")[0]
        self.pending(evidence("two"), page("common/two", title="影がちらつく", keywords="shadow", body="**要点**: 影。[^two]"))
        two = re.search(r"\[\^(two-[0-9a-f]{8})\]", self.b.wiki("show", "common/two"))[1]
        self.pending(page(base=self.b.base("common/build/foo"), description="bob の説明。", body=None), page("common/two", base=self.b.base("common/two"), body=f"**要点**: 影。[^{two}] foo も要る。[^{entry['id']}]"))
        self.a.write(page(base=self.a.base("common/build/foo"), body=f"**要点**: alice の文。[^{entry['id']}]"))
        with self.world.out_of_reach("common/build/foo"):
            self.assertNotIn(entry["id"], self.b.wiki("show", "common/two"))
            for args in ((), ("--yes",)):
                self.assertIn(f"そのまま残る、このページの根拠: {entry['resource'][1:-3]}(", self.b.admin("purge", "common/two", *args))
        self.assertEqual(self.b.outbox(), [])

    def test_the_evidence_another_waiting_writing_holds(self) -> None:
        """消すページの根拠を持っているのが、取り消さない、別の未公開の書き込みのときも、黙っていない。"""
        stem = self.world.doc("common/build/foo").get("sources")[0]["id"]
        self.pending(evidence("three"), page("common/three", title="起動で落ちる", keywords="boot", body="**要点**: 起動。[^three]"))
        three = re.search(r"\[\^(three-[0-9a-f]{8})\]", self.b.wiki("show", "common/three"))[1]
        self.pending(page("common/two", title="影がちらつく", keywords="shadow", body=f"**要点**: 影。[^{three}]"))
        self.pending(page(base=self.b.base("common/build/foo"), description="bob の説明。", body=None), page("common/two", base=self.b.base("common/two"), description="もう一度直した。", body=None))
        self.a.write(page(base=self.a.base("common/build/foo"), body=f"**要点**: alice の文。[^{stem}]"))
        with self.world.out_of_reach("common/build/foo"):
            for args in ((), ("--yes",)):
                self.assertRegex(self.b.admin("purge", "common/two", *args), rf"そのまま残る、このページの根拠: raw/[0-9/]+/{three}\(")
        self.assertEqual(len(self.b.outbox()), 1)

    def test_a_page_someone_removed_is_gone(self) -> None:
        """公開されていたページが消されたのは、この PC の書き込みを重ねて読めなくても分かる。「まだ読めない」とは言わない。"""
        self.a.write(evidence("three"), page("common/three", title="起動で落ちる", keywords="boot", body="**要点**: 起動。[^three]"))
        entry = self.world.doc("common/build/foo").get("sources")[0]
        self.pending(*(page(name, base=self.b.base(name), description="bob の説明。", body=None) for name in ("common/build/foo", "common/three")), evidence("two"),
                     page("common/two", title="影がちらつく", keywords="shadow", body="**要点**: 影。[^two]"))
        self.pending(section("move", "common/two", base=self.b.base("common/two"), to="common/new"), page("common/three", base=self.b.base("common/three"), description="もう一度直した。", body=None))
        self.a.write(page(base=self.a.base("common/build/foo"), body=f"**要点**: alice の文。[^{entry['id']}]"))
        self.a.admin("purge", "common/three", "--yes")
        self.b.repo.update_state(retry_after=0)
        with self.world.out_of_reach("common/build/foo"):
            told = self.b.wiki("show", "common/three", "common/two", "common/new")
        self.assertIn("# common/three\n\nこのページは無い", told)
        self.assertEqual(told.count("このページは無い"), 1, told)

    def test_a_scope_that_waits_is_there(self) -> None:
        """足した scope をまだ公開できていなくて、一覧を読めない。「無い」と言って、書く場所を替えさせない。"""
        with mock.patch.object(Repo, "push", return_value="error: 403"):
            self.b.admin("add-scope", "audio", "--description", "音", "--yes")
        self.b.set_up(scope="audio")
        self.world.seed({"wiki/index.md": self.world.read("wiki/index.md") + "\n"})
        with self.world.out_of_reach("wiki/index.md"):
            told = self.assertState(self.b.save(evidence("two"), page("audio/two", title="音が途切れる", keywords="sound", body="**要点**: 音。[^two]")), "errors")
            self.assertIn(f"scope「audio」を足す書き込みは、まだ公開していなくて、重ねて読めない。index の{LOST}", told)
            self.assertNotIn("直す所", told)
            self.assertIn("scope: audio", self.b.admin("setup-project", "--scope", "audio", "--dir", str(self.b.project)))
            self.assertIn("audio", self.b.admin("scopes").splitlines())
            self.assertIn("scope audio は、もうある。ただし、まだ公開できていない", self.b.admin("add-scope", "audio", "--description", "音", "--yes"))
            self.assertIn("scope「video」は無い", self.b.admin("setup-project", "--scope", "video", "--dir", str(self.b.project)))
        self.assertEqual(len(self.b.outbox()), 1)
        self.b.repo.update_state(retry_after=0)
        self.assertState(self.b.save_again(told.id), "review")

    def test_a_page_named_by_its_old_name(self) -> None:
        """まとめる先を前の名前で書いても、自分の未公開の書き込みを読めないだけなのに、ほかの人とぶつかったと言わない。"""
        foo, stem = "common/build/foo", self.world.doc("common/build/foo").get("sources")[0]["id"]
        for name, title, word in (("old", "影がちらつく", "shadow"), ("three", "影がちらつく(起動時)", "shadow")):
            self.a.write(evidence(name), page(f"common/{name}", title=title, keywords=word, tags="render", body=f"**要点**: 影。[^{name}]", different_from="common/old" if name == "three" else ""))
        self.assertState(self.a.save(section("move", "common/old", base=self.a.base("common/old"), to="common/new")), "published")
        new = self.world.doc("common/new").get("sources")[0]["id"]
        self.pending(page(base=self.b.base(foo), description="bob の説明。", body=None), page("common/new", base=self.b.base("common/new"), title="影がちらつく", body=f"**要点**: bob の影。[^{new}]"))
        three, kept = self.b.base("common/three"), self.b.base("common/new")
        self.a.write(page(base=self.a.base(foo), body=f"**要点**: alice の文。[^{stem}]"))
        told = []
        with self.world.out_of_reach(foo):
            for to in ("common/new", "common/old"):
                told.append(self.assertState(self.b.save(section("retire", "common/three", base=three, to=to, to_base=kept)), "errors"))
                self.assertIn(f"まだ公開していない前の書き込みを、重ねて読めない。common/new の{LOST}", told[-1])
        self.b.repo.update_state(retry_after=0)
        self.assertNotIn("ぶつかった", self.b.save_again(told[1].id))

    def test_it_is_not_gone_while_another_session_lays_it_again(self) -> None:
        """重ねられなくなった一瞬に、別のセッションが読む。記録を書き終えるのを待ち、「無い」と言わない。"""
        foo, stem = "common/build/foo", self.world.doc("common/build/foo").get("sources")[0]["id"]
        self.pending(page(base=self.b.base(foo), description="bob の説明。", body=None), evidence("two"), page("common/two", title="影がちらつく", keywords="shadow", body="**要点**: 影。[^two]"))
        self.a.write(page(base=self.a.base(foo), body=f"**要点**: alice の文。[^{stem}]"))
        with self.world.out_of_reach(foo):
            self.b.wiki("show", foo)
        repo, after, told = self.b.repo, self.b.repo.state(), []
        repo.update_state(hidden=[self.world.commits(), {}])  # 読む位置だけが先に進み、記録は、まだ前のまま
        with mock.patch("time.sleep", lambda seconds: seconds and repo.update_state(hidden=after["hidden"])), mock.patch("llm_wiki.session.refresh", return_value=[]):
            told.append(self.b.wiki("show", "common/two"))
        self.assertNotIn("このページは無い", told[0])
        self.assertIn("common/two", told[0].split("無いように見える: ")[1])

    def test_the_page_i_wrote_does_not_change_by_itself(self) -> None:
        """つながらない間に何度重ね直しても、だれも書いていないページの番号と日時は変わらない。"""
        self.a.write(evidence("three", title="音の出力"), page("common/three", title="音が途切れる", keywords="sound", body="**要点**: 音。[^three]"))
        self.b.wiki("show", "common/build/foo")
        three = self.world.doc("common/three").get("sources")[0]["id"]
        gone = self.world.dir / "gone"
        self.world.remote.rename(gone)
        self.assertState(self.b.approve(self.b.save(page("common/two", title="影がちらつく", keywords="shadow", body=f"**要点**: 影。[^{three}]"))), "pending")
        first = self.b.base("common/two")
        for minute in ("02", "04"):
            self.b.now = f"2026-12-22T10:{minute}:00Z"
            with swapped(LLM_WIKI_HOME=str(self.b.home)), self.b.repo.lock():
                refresh_view(self.b.repo, self.config, parse_time(self.b.now))
            self.assertEqual(self.b.base("common/two"), first)
        gone.rename(self.world.remote)
        def again(minute: str) -> str:
            self.b.now = f"2026-12-22T10:{minute}:00Z"
            self.b.repo.update_state(retry_after=0)
            with mock.patch.object(Repo, "push", return_value="error: 403"):
                return self.b.base("common/two")
        first = again("06")  # 根拠の題名が届いて、文章が変わる
        self.world.seed({"wiki/common/four.md": self.world.read("common/three").replace("音が途切れる", "起動で落ちる")})
        self.assertEqual(again("08"), first, "ほかの人が、別のページを書いただけ")
        self.assertIn("common/four", self.b.wiki("list"))
        self.b.repo.update_state(retry_after=0)
        self.b.wiki("search", "x")
        self.assertEqual(self.world.doc("common/two").get("sources")[0]["title"], "音の出力")

    def test_a_page_written_together_does_not_change_either(self) -> None:
        """一緒に書いた別のページを、ほかの人が直した。下が変わっていないページの、番号と日時は変わらない。"""
        self.a.write(evidence("three"), page("common/three", title="起動で落ちる", keywords="boot", body="**要点**: 起動。[^three]"))
        stem = self.world.doc("common/build/foo").get("sources")[0]["id"]
        self.pending(*(page(name, base=self.b.base(name), description="bob の説明。", body=None) for name in ("common/build/foo", "common/three")))
        first = {name: self.b.base(name) for name in ("common/build/foo", "common/three")}
        self.a.write(page(base=self.a.base("common/build/foo"), body=f"**要点**: alice の文。[^{stem}]"))
        self.b.now = "2026-12-22T10:40:00Z"
        self.b.repo.update_state(retry_after=0)
        with mock.patch.object(Repo, "push", return_value="error: 403"):
            self.assertIn("alice の文", self.b.wiki("show", "common/build/foo"))
            self.assertEqual({name for name in first if self.b.base(name) != first[name]}, {"common/build/foo"})

    def test_a_clock_that_was_ahead(self) -> None:
        """時計が進んでいた間に重ねた日時を、時計を直した後まで使い続けない。"""
        self.b.now = "2027-12-22T10:00:00Z"
        self.pending(evidence("two"), page("common/two", title="影がちらつく", keywords="shadow", body="**要点**: 影。[^two]"))
        self.assertIn("2027-12-22", self.b.wiki("show", "common/two"))
        self.b.now = "2026-12-22T11:00:00Z"
        self.world.seed({"wiki/index.md": self.world.read("wiki/index.md") + "\n"})
        self.b.repo.update_state(retry_after=0)
        with mock.patch.object(Repo, "push", return_value="error: 403"):
            self.assertNotIn("2027-12-22", self.b.wiki("show", "common/two"))

    def test_laying_the_same_thing_again_makes_the_same_view(self) -> None:
        """1 件を重ねられない間は、読むたびに重ね直す。何も変わっていなければ、読む位置も変わらない。"""
        stem = self.world.doc("common/build/foo").get("sources")[0]["id"]
        self.pending(evidence("two"), page("common/two", title="影がちらつく", keywords="shadow", body="**要点**: 影。[^two]"))
        self.pending(page(base=self.b.base("common/build/foo"), description="bob の説明。", body=None))
        self.a.write(page(base=self.a.base("common/build/foo"), body=f"**要点**: alice の文。[^{stem}]"))
        views = []
        with self.world.out_of_reach("common/build/foo"):
            for _ in range(2):
                self.b.repo.update_state(retry_after=0)
                self.assertIn("影。", self.b.wiki("show", "common/two"))
                views.append(self.b.repo.view())
                time.sleep(1.1)
        self.assertEqual(views[0], views[1])


class SilentTest(WriteCase):
    """つながったまま、返事が来ずに時間切れになるとき。"""

    def setUp(self) -> None:
        super().setUp()
        self.stem = self.world.doc("common/build/foo").get("sources")[0]["id"]
        self.pending(page(base=self.b.base("common/build/foo"), description="bob の説明。", body=None))
        self.pending(evidence("two"), page("common/two", title="影がちらつく", keywords="shadow", body="**要点**: 影。[^two]"))
        self.two = next(path.stem.split("-", 1)[1] for path in self.b.outbox() if "common/two" in path.read_text(encoding="utf-8"))
        self.a.write(page(base=self.a.base("common/build/foo"), body=f"**要点**: alice の文。[^{self.stem}]"))
        self.b.repo.update_state(retry_after=0)

    def test_a_correction_is_not_lost(self) -> None:
        """公開を待っている書き込みを直して渡す。取り消すだけ取り消して、直した分を落とさない。"""
        new = page("common/two", title="影がちらつく", keywords="shadow", body="**要点**: 直した影。[^two]")
        with self.world.silent("common/build/foo") as waits:
            told = self.assertState(self.b.save(new, draft=self.two), "errors")
        self.assertIn(f"`save --id {self.two}` だけを動かす", told)
        self.assertEqual(len(waits), 1, "1 つのコマンドの間に、何度も時間切れまで待たない")
        self.assertState(self.b.approve(self.b.save_again(self.two)), "published")
        self.assertIn("直した影", self.world.read("common/two"))

    def test_what_can_be_read_is_read(self) -> None:
        with self.world.silent("common/build/foo") as waits:
            self.assertIn("影。", self.b.wiki("show", "common/two"))
        self.assertEqual(len(waits), 1)

    def test_unpublished_writing_is_taken_back(self) -> None:
        """関係の無いページを読めないだけで、消すのを頼まれた未公開の書き込みを残し、後で公開しない。"""
        for args, said in ((("common/build/foo",), f"common/build/foo の{LOST}"), (("common/two",), "取り消す"), (("common/two", "--yes"), "どこにも公開していない")):
            with self.world.silent("common/build/foo") as waits:
                self.assertIn(said, self.b.admin("purge", *args))
            self.assertEqual(len(waits), 1, args)
        self.b.repo.update_state(retry_after=0)
        self.b.wiki("search", "x")
        self.assertNotIn("wiki/common/two.md", self.world.files())

    def test_discard_says_what_it_did(self) -> None:
        with self.world.silent("common/build/foo"):
            self.assertIn(f"まだ公開していない書き込み {self.two} を取り消した", self.b.wiki("discard", self.two))
        self.assertEqual(len(self.b.outbox()), 1)


class LinkTest(WikiTest):
    def setUp(self) -> None:
        super().setUp()
        self.a, self.b = self.world.pc("alice"), self.world.pc("bob")
        self.a.write(evidence(), page("common/old", title="音が途切れる", keywords="old"))
        self.a.write(evidence("own"), page("common/foo", body="**要点**: [前](/common/old.md) を見る。[^own]"))
        self.assertState(self.a.save(section("move", "common/old", base=self.a.base("common/old"), to="common/new")), "published")
        self.stem = self.world.doc("common/foo").get("sources")[0]["id"]

    def test_where_the_page_went(self) -> None:
        """移った先から、さらに移っている。その案内を読めないまま、途中の場所を「今の場所」と教えない。"""
        self.a.write(evidence("three"), page("common/three", title="影がちらつく", keywords="shadow", body="**要点**: 影。[^three]"))
        three, base = self.world.doc("common/three").get("sources")[0]["id"], self.b.base("common/three")
        for name, to in (("three", "mid"), ("mid", "last")):
            self.assertState(self.a.save(section("move", f"common/{name}", base=self.a.base(f"common/{name}"), to=f"common/{to}")), "published")
        with self.world.out_of_reach("common/mid"):
            told = self.assertState(self.b.save(page("common/three", base=base, title="影がちらつく", body=f"**要点**: 直した。[^{three}]")), "errors")
        self.assertIn(f"common/mid の{LOST}", told)
        self.assertIn("今の場所: common/last", self.assertState(self.b.save_again(told.id), "conflict"))

    def test_the_page_that_stays_named_by_its_old_name(self) -> None:
        """まとめ先を前の名前で書いてあり、その案内を読めない。正しい下書きを、「直す所がある」と返さない。"""
        same = {"title": "音が途切れる", "keywords": "old"}
        self.a.write(evidence("three"), page("common/three", body="**要点**: 音。[^three]", different_from="common/new", **same))
        parts = page("common/new", base=self.b.base("common/new"), description="まとめた。", body=None), section("retire", "common/three", base=self.b.base("common/three"), to="common/old")
        with self.world.out_of_reach("common/old"):
            told = self.assertState(self.b.save(*parts), "errors")
        self.assertIn(f"common/old の{LOST}", told)
        self.assertNotIn("直す所", told)
        self.assertNotIn("to_base", self.b.save_again(told.id))

    def test_a_fixed_link_waits_for_the_page_it_pointed_to(self) -> None:
        """移った先へのリンクの直しを、行き先を読めないだけで、ほかの人の書き込みとぶつかったと言わない。"""
        base = self.b.base("common/foo")
        text = f"**要点**: [前](/common/new.md) を見る。[^{self.stem}]"
        with self.world.out_of_reach("common/old"):
            told = self.assertState(self.b.save(page("common/foo", base=base, body=text)), "errors")
        self.assertIn(f"common/old の{LOST}", told)
        self.assertIn("common/foo: リンクを直した", self.assertState(self.b.save_again(told.id), "published"))

    def test_what_waits_is_not_given_back(self) -> None:
        base = self.b.base("common/foo")
        with mock.patch.object(Repo, "push", return_value="error: 403"):
            self.assertState(self.b.save(page("common/foo", base=base, body=f"**要点**: [前](/common/new.md) を見る。[^{self.stem}]")), "pending")
        self.b.repo.update_state(retry_after=0)
        with self.world.out_of_reach("common/old"):
            told = self.b.wiki("search", "x")
        self.assertNotIn("下書きに戻した", told)
        self.assertEqual(len(self.b.outbox()), 1)
        self.b.repo.update_state(retry_after=0)
        self.b.wiki("search", "x")
        self.assertEqual((self.b.outbox(), "new.md" in self.world.read("common/foo")), ([], True))


if __name__ == "__main__":
    unittest.main()
