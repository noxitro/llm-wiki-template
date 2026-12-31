"""設定・scope・最初の中身・消す、と、一覧や見直しの候補。"""
from __future__ import annotations

import json
import re
import shutil
import time
import unittest
from pathlib import Path
from unittest import mock

from helpers import Reply, WikiTest, World, evidence, git, page, repo_module, section, swapped
from llm_wiki import manage, report, setup
from llm_wiki.browse import wikis
from llm_wiki.common import WikiError
from llm_wiki.repo import GitError, Repo
from test_browse_wiki import raw
from test_check import FAKE_KEY

NOREPLY = "1+alice@users.noreply.github.com"


def setup_of(pc) -> dict:
    return json.loads((pc.home / ".llm-wiki.json").read_text(encoding="utf-8"))


class EmptyTest(WikiTest):
    started = False

    def test_from_an_empty_repository_to_the_first_page(self) -> None:
        a = self.world.pc("alice")
        for path in (a.home, a.project):
            path.joinpath(".llm-wiki.json").unlink()
        self.assertEqual(a.wiki("search", "x").state, "not_set_up")
        # --yes を付けるまでは、何も変えない
        shown = a.admin("setup-user", "--user", "alice", "--email", NOREPLY, "--wiki", self.world.url)
        self.assertIn("まだ何も変えていない", shown)
        self.assertFalse((a.home / ".llm-wiki.json").exists())
        a.admin("setup-user", "--user", "alice", "--email", NOREPLY, "--wiki", self.world.url, "--yes")
        self.assertEqual(json.loads((a.home / ".llm-wiki.json").read_text(encoding="utf-8")), {"user": "alice", "email": NOREPLY, "submit": "auto", "wikis": [self.world.url]})
        self.assertIn("まだ何も変えていない", a.admin("init-wiki"))
        a.admin("init-wiki", "--confirm-by", "self", "--yes")
        self.assertEqual(self.world.files(), ["README.md", "wiki/common/.gitkeep", "wiki/index.md"])
        self.assertIn("もうある", a.admin("init-wiki", "--confirm-by", "self", "--yes"))
        self.assertIn("無い", a.admin("setup-project", "--scope", "render", "--yes"))
        self.assertIn("まだ何も変えていない", a.admin("add-scope", "render", "--description", "描画"))
        self.assertIn("公開した", a.admin("add-scope", "render", "--description", "描画", "--yes"))
        self.assertEqual(a.admin("scopes").split(), ["wiki:", self.world.url, "common", "render"])
        self.assertIn("render", self.world.read("wiki/index.md"))
        self.assertIn("まだ何も変えていない", a.admin("setup-project", "--scope", "render"))
        self.assertFalse((a.project / ".llm-wiki.json").exists())
        a.admin("setup-project", "--scope", "render", "--yes")
        self.assertEqual(json.loads((a.project / ".llm-wiki.json").read_text(encoding="utf-8")), {"wiki": self.world.url, "scope": "render"})
        self.assertIn("(変わらない)", a.admin("setup-project", "--scope", "render", "--yes"))
        a.write(evidence(), page("render/foo"))
        self.assertIn("wiki/render/foo.md", self.world.files())
        self.assertIn("エラー 0 件 / 警告 0 件", a.wiki("lint"))

    def test_the_first_contents_go_out_even_if_the_copy_broke(self) -> None:
        """空の wiki を見た後に写しが壊れても、1 回目で作り直して、最初の中身を公開する。"""
        for name in ("config", "HEAD"):
            world = World()
            self.addCleanup(world.close)
            with self.subTest(name):
                a = world.pc("alice")
                a.wiki("search", "x")
                (a.repo.git_dir / name).write_bytes(b"")
                self.assertIn("公開した", a.admin("init-wiki", "--confirm-by", "self", "--yes"))
                self.assertIn("wiki/index.md", world.files())

    def test_the_answer_for_the_first_contents_does_not_come(self) -> None:
        """最初の中身は届いたのに、サーバーの返事だけが届かなくても、ふだんと同じ返事になる。"""
        a, real, sent = self.world.pc("alice"), Repo.push, []

        def push(repo: Repo, commit: str, rules: bool = False) -> str | None:
            reason = real(repo, commit, rules)
            sent.append(rules)
            return "fatal: the remote end hung up unexpectedly" if sent.count(False) == 1 and not rules else reason

        with mock.patch.object(Repo, "push", push):
            got = a.admin("init-wiki", "--confirm-by", "self", "--yes")
        self.assertEqual(("公開した" in got, "もう公開されていた" in got, sent.count(False)), (True, False, 1), got)
        self.assertIn("wiki/index.md", self.world.files())

    def test_an_empty_repository_is_explained(self) -> None:
        a = self.world.pc("alice")
        got = a.wiki("search", "x")
        self.assertIn("まだ空", got)
        # つながらないだけのときに、空だとは言わない(最初の中身を作りに行かせない)
        self.world.remote.rename(self.world.dir / "gone")
        got = a.wiki("search", "x")
        self.assertIn("まだ取り込めていない", got)
        self.assertNotIn("まだ空", got)
        self.assertIn("まだ取り込めていない", self.assertState(a.save(evidence(), page()), "git_error"))
        for args in (("scopes",), ("setup-project", "--scope", "render"), ("add-scope", "render", "--description", "描画")):
            with self.subTest(args=args):
                self.assertIn("まだ取り込めていない", self.assertState(a.admin(*args), "git_error"))

    def test_a_default_branch_that_is_not_there_is_not_an_empty_wiki(self) -> None:
        self.world.start()
        git("symbolic-ref", "HEAD", "refs/heads/gone", cwd=self.world.remote)
        a = self.world.pc("alice")
        a.fetch_interval = 20
        got = a.wiki("search", "x")
        self.assertIn("無いブランチを指している", got)
        self.assertNotIn("まだ空", got)

    def test_refused_first_contents_are_not_sent_at_every_search(self) -> None:
        a = self.world.pc("alice")
        with mock.patch.object(Repo, "push", return_value="! [remote rejected] main -> main (pre-receive hook declined)") as push:
            self.assertIn("push が通らなかった", a.admin("init-wiki", "--confirm-by", "self", "--yes"))
            push.reset_mock()
            self.assertIn("まだ空", a.wiki("search", "x"))
            a.fetch_interval = 20
            with mock.patch.object(Repo, "sync", side_effect=AssertionError("取り込み直した")):
                self.assertIn("まだ空", a.wiki("search", "x"))
            push.assert_not_called()
            a.repo.update_state(retry_after=0)
            self.assertIn("まだ空", a.wiki("search", "x"))
            push.assert_called()

    def test_only_a_readme_is_still_empty(self) -> None:
        self.world.seed({"README.md": "# 見出しだけ\n"})
        a = self.world.pc("alice")
        self.assertIn("まだ空", a.wiki("search", "x"))
        self.assertIn("まだ空", self.assertState(a.save(evidence(), page()), "not_set_up"))

    def test_a_wiki_made_again_starts_from_the_first_contents(self) -> None:
        """履歴を捨てるために空で作り直した後、前に使っていた PC から始められる。前の履歴は戻さない。"""
        for files in ({}, {"README.md": "# 見出しだけ\n"}):
            with self.subTest(files=files):
                self.world.start()
                a = self.world.pc("alice")
                a.write(evidence(body="> x\n捨てる行"), page())
                reply = a.save(evidence("two"), page("render/two", title="別の話", keywords="two", body="**要点**: 別。[^two]"))
                token = a.review(reply)
                with mock.patch.object(Repo, "push", return_value="通信できない"):
                    self.assertState(a.approve(reply, token), "pending")
                a.repo.update_state(retry_after=0)
                self.world.make_remote()
                if files:
                    self.world.seed(files)
                self.assertIn("履歴が書き直されている", a.wiki("search", "x"))
                self.assertTrue(a.outbox(), "合わせるまで、残っていた分は、そのまま")
                shown = json.loads(a.screen(do="wiki", wiki=self.world.url))["rewritten"]
                self.assertEqual((shown["gone_count"] >= 1, shown["waiting"], shown["empty"]), (True, 1, not files))
                self.assertIn("新しい履歴に合わせた", a.screen(do="history", wiki=self.world.url, mark=shown["mark"]))
                for _ in range(2):  # つながっていて、空だと分かっている。続けて使っても、次にすることを、残りの無い PC と同じように言う
                    got = a.wiki("search", "x")
                    self.assertIn("まだ出せていない書き込みがある: wiki がまだ空", got)
                    self.assertIn("注意: wiki がまだ空", got)
                self.assertIn("先に init-wiki で", self.assertState(a.admin("scopes"), "not_set_up"))
                self.assertIn("まだ空", self.assertState(a.save(evidence("three"), page("common/three", title="三", keywords="three", body="**要点**: 三。[^three]")), "not_set_up"))
                self.assertNotIn("もうある", a.admin("init-wiki"))
                self.assertIn("公開した", a.admin("init-wiki", "--confirm-by", "self", "--yes"))
                self.assertIn("wiki/render/two.md", self.world.files())  # 出せずに残っていた分は、最初の中身の後に出る
                self.assertIn("公開した", a.admin("add-scope", "render", "--description", "描画", "--yes"))  # その分が、フォルダを先に作っていても
                self.assertIn("](render/)", self.world.read("wiki/index.md"))
                self.assertNotIn("wiki/common/build/foo.md", self.world.files())
                self.assertNotIn("捨てる行", git("log", "-p", "--all", cwd=self.world.remote))

    def test_scopes_come_after_the_first_contents(self) -> None:
        orders = (("scopes",), ("setup-project", "--scope", "render"), ("add-scope", "render", "--description", "描画"), ("add-scope", "render", "--description", "描画", "--yes"))
        for files in ({}, {"README.md": "# 見出しだけ\n"}):  # GitHub の画面で README を付けて作ったときも
            if files:
                self.world.seed(files)
            a = self.world.pc("alice")  # 少し前に取り込んだ分を見ないよう、新しい PC で始める
            for args in orders:
                with self.subTest(files=files, args=args):
                    self.assertIn("先に init-wiki で", self.assertState(a.admin(*args), "not_set_up"))
        a.admin("init-wiki", "--confirm-by", "self", "--yes")
        self.assertIn("公開した", a.admin(*orders[-1]))
        self.assertEqual(a.admin("scopes").split()[2:], ["common", "render"])


class RewrittenCase(WikiTest):
    """main の履歴が書き直された後の、AI の側。合わせるのは、人が画面で見て押したときだけ。"""

    def setUp(self) -> None:
        super().setUp()
        self.a = self.world.pc("alice")
        self.a.write(evidence(), page())
        self.old_tip = self.a.repo.tip()

    def press(self, mark: str) -> Reply:
        return self.a.screen(do="history", wiki=self.world.url, mark=mark)


class RewrittenTest(RewrittenCase):
    def test_reading_goes_on_and_writing_stops(self) -> None:
        a = self.a
        reply = a.save(evidence("two"), page("render/two", title="別の話", keywords="two", body="**要点**: 別。[^two]"))
        self.world.rewrite({"wiki/common/x.md": "x\n", "wiki/index.md": self.world.read("wiki/index.md")})
        with mock.patch.object(Repo, "push", side_effect=AssertionError("出そうとした")):
            for _ in range(2):  # 2 回目は、取り込みを休んでいる間
                shown = a.wiki("show", "common/build/foo")
                self.assertIn("bar.lib が要る", shown)
                self.assertEqual(shown.count("履歴が書き直されている"), 1)
                self.assertNotIn("最新を取り込めない", shown)
            for got in (a.wiki("guide", "ingest"), a.save(evidence("three"), page("common/three")), a.wiki("packet", reply.id), a.wiki("submit")):
                self.assertState(got, "rewritten")
                self.assertEqual(a.code, 0)
            self.assertIn("書けるか: いいえ", a.wiki("status"))
            self.assertState(a.admin("add-scope", "x", "--description", "x", "--yes"), "rewritten")
        self.assertEqual(a.outbox(), [])

    def test_only_a_person_at_the_screen_follows(self) -> None:
        a, there = self.a, self.world.rewrite({"wiki/index.md": self.world.read("wiki/index.md"), "wiki/common/build/foo.md": self.world.read("common/build/foo").replace("bar.lib", "baz.lib")})
        shown = json.loads(a.screen(do="wiki", wiki=self.world.url))
        got = shown["rewritten"]
        self.assertEqual((got["mark"], got["empty"], got["lost"], got["gone"], got["changed"], got["changed_count"], got["waiting"]), (there, False, 2, [], ["common/build/foo"], 1, 0))
        self.assertEqual((shown["problem"], shown["scopes"]), ("", ["common", "net", "render"]))
        for args in (("--yes",), ()):  # AI も動かせるコマンドからは、押したことにしても、できない
            text = a.admin("settings", "--json", *args, "--file", "-", stdin=json.dumps({"do": "history", "wiki": self.world.url, "mark": there}))
            self.assertState(text, "errors")
        self.assertState(a.screen(do="history", wiki=self.world.url, mark=there, yes=False), "errors")
        self.assertState(self.press(""), "errors")
        self.assertIn("bar.lib が要る", a.wiki("show", "common/build/foo"))
        # 見せた後に、また書き直されたら、見せ直す
        again = self.world.rewrite({"wiki/index.md": self.world.read("wiki/index.md"), "wiki/common/.gitkeep": ""})
        self.assertState(self.press(there), "conflict")
        self.assertEqual(json.loads(a.screen(do="wiki", wiki=self.world.url))["rewritten"]["gone"], ["common/build/foo"])
        done = json.loads(self.press(again))
        self.assertEqual((done["rewritten"], done["done"]), (None, "新しい履歴に合わせた"))
        self.assertNotIn("が要る", a.wiki("show", "common/build/foo"))
        a.write(evidence("four"), page("common/four", title="四", keywords="four", body="**要点**: 四。[^four]"))
        self.assertIn("wiki/common/four.md", self.world.files())
        self.assertIn("合わせるものは無い", self.press(again))

    def test_what_was_waiting_is_put_on_the_new_history(self) -> None:
        a = self.a
        fits = a.save(evidence("two"), page("render/two", title="別の話", keywords="two", body="**要点**: 別。[^two]"))
        with mock.patch.object(Repo, "push", return_value="通信できない"):
            self.assertState(a.approve(fits, a.review(fits)), "pending")
        there = self.world.rewrite({"wiki/index.md": self.world.read("wiki/index.md"), "wiki/render/.gitkeep": ""})
        a.repo.update_state(retry_after=0)
        a.wiki("search", "x")
        self.assertEqual(len(a.outbox()), 1)
        self.assertEqual(json.loads(self.press(there))["done"], "新しい履歴に合わせた")
        a.wiki("search", "x")
        self.assertEqual((a.outbox(), "wiki/render/two.md" in self.world.files()), ([], True))

    def test_a_copy_that_is_gone_can_still_follow(self) -> None:
        there = self.world.rewrite({"wiki/index.md": self.world.read("wiki/index.md")})
        shutil.rmtree(self.a.repo.git_dir, onerror=repo_module._force_remove)
        self.assertState(self.a.wiki("search", "x"), "rewritten")
        shown = json.loads(self.a.screen(do="wiki", wiki=self.world.url))["rewritten"]
        self.assertEqual((shown["mark"], shown["lost"]), (there, None))
        self.assertIsNone(json.loads(self.press(there))["rewritten"])

    def test_commands_cannot_get_around_it(self) -> None:
        """外して足し直すと、比べる相手が無くなる。止まっている wiki は、コマンドからは、下見でも外せない。"""
        a, url, index = self.a, self.world.url, self.world.read("wiki/index.md")
        person = a.home / ".llm-wiki.json"
        before = person.read_text(encoding="utf-8")
        there = self.world.rewrite({"wiki/index.md": index})  # まだ、この PC は気付いていない
        for left in (False, True):
            if left:
                self.world.restore(self.old_tip)
                a.wiki("search", "x")
                a.save(evidence("two"), page("render/two", title="別の話", keywords="two", body="**要点**: 別。[^two]"))
                there = self.world.rewrite({"wiki/index.md": index})
            for args in ((), ("--yes",), ("--erase",), ("--erase", "--yes")):
                with self.subTest(left=left, args=args):
                    self.assertIn("設定の画面", self.assertState(a.admin("remove-wiki", "--wiki", url, *args), "rewritten"))
            asked = json.dumps({"do": "remove", "wiki": url, "erase": True})
            self.assertState(a.admin("settings", "--json", "--yes", "--file", "-", stdin=asked), "rewritten")
        self.assertEqual((person.read_text(encoding="utf-8"), a.repo.rewritten()), (before, there))
        self.assertIn("bar.lib が要る", a.wiki("show", "common/build/foo"))

    def test_what_was_left_after_taking_it_off(self) -> None:
        """登録を外した wiki は、画面に出ない。残した分を消すには、先に足し直すと案内する。"""
        a, url = self.a, self.world.url
        a.save(evidence("two"), page("render/two", title="別の話", keywords="two", body="**要点**: 別。[^two]"))
        self.world.rewrite({"wiki/index.md": self.world.read("wiki/index.md")})
        a.wiki("search", "x")
        shown = json.loads(a.screen(do="remove", wiki=url, yes=False))
        a.screen(do="remove", wiki=url, seen=shown["seen"])
        self.assertIn(f"setup-user --wiki {url}", self.assertState(a.admin("remove-wiki", "--wiki", url, "--erase", "--yes"), "rewritten"))
        self.assertIn("設定した", a.admin("setup-user", "--user", "alice", "--wiki", url, "--yes"))
        self.assertTrue(a.repo.rewritten())
        a.screen(do="remove", wiki=url, erase=True)
        self.assertFalse(a.repo.exists())

    def test_a_person_can_take_it_off_at_the_screen(self) -> None:
        a, url = self.a, self.world.url
        there = self.world.rewrite({"wiki/index.md": self.world.read("wiki/index.md")})
        a.wiki("search", "x")
        shown = json.loads(a.screen(do="remove", wiki=url, yes=False))
        self.assertIn("もう一度足したときは、新しい履歴を使う", "\n".join(shown["told"]))
        self.assertFalse(json.loads(a.screen(do="remove", wiki=url, seen=shown["seen"]))["ready"])
        a.screen(do="register", wiki=url)
        a.wiki("search", "x")
        self.assertEqual((a.repo.tip(), a.repo.rewritten()), (there, ""))

    def test_the_old_history_does_not_come_back(self) -> None:
        """出しかけの書き込みは、捨てられた前の先端を覚えている。合わせた後に出し直しても、それをサーバーから取り寄せない。"""
        a, real = self.a, Repo.push
        old, index, made = a.repo.tip(), self.world.read("wiki/index.md"), []

        def late(repo: Repo, commit: str, rules: bool = False) -> str | None:
            if not made:
                made.append(self.world.rewrite({"wiki/index.md": index, "wiki/render/.gitkeep": ""}))
            return real(repo, commit, rules)
        reply = a.save(evidence("two"), page("render/two", title="別の話", keywords="two", body="**要点**: 別。[^two]"))
        with mock.patch.object(Repo, "push", late):
            self.assertState(a.approve(reply, a.review(reply)), "pending")
        self.assertTrue(json.loads(a.outbox()[0].read_text(encoding="utf-8")).get("tried"))
        self.assertEqual(json.loads(self.press(a.repo.rewritten()))["done"], "新しい履歴に合わせた")
        self.assertFalse(a.repo._has(old))
        a.wiki("search", "x")
        self.assertEqual((a.outbox(), "wiki/render/two.md" in self.world.files(), a.repo._has(old)), ([], True, False))


class AnotherNameTest(RewrittenCase):
    """別の書き方の URL で、同じ wiki を足そうとしたとき。"""

    def test_the_same_repository_by_another_name(self) -> None:
        """別の書き方の URL は、別の wiki として扱うので、足すと、止まらずに新しい履歴を取り込んでしまう。"""
        self.world.rewrite({"wiki/index.md": self.world.read("wiki/index.md")})
        self.assertState(self.a.wiki("guide", "ingest"), "rewritten")
        other = self.world.url.replace("/team-wiki.git", "/./team-wiki.git")
        self.assertNotEqual(repo_module.wiki_key(other), self.a.repo.key)
        for args in ((), ("--yes",), ("--default", "--yes")):
            self.assertState(self.a.admin("setup-user", "--user", "alice", "--wiki", other, *args), "rewritten")
        self.assertState(self.a.screen(do="register", wiki=other), "rewritten")
        self.assertIn("設定した", self.a.admin("setup-user", "--user", "alice", "--wiki", self.world.url, "--yes"))
        self.assertState(self.a.wiki("guide", "ingest"), "rewritten")

    def test_another_name_before_it_is_noticed(self) -> None:
        """この PC が、まだ書き直しに気付いていなくても、別の書き方の URL では足せない。"""
        other = self.world.url.replace("/team-wiki.git", "/./team-wiki.git")
        self.world.rewrite({"wiki/index.md": self.world.read("wiki/index.md")})
        for args in ((), ("--default", "--yes")):
            self.a.repo.update_state(rewritten="")
            self.assertState(self.a.admin("setup-user", "--user", "alice", "--wiki", other, *args), "rewritten")
            self.assertTrue(self.a.repo.rewritten())

    def test_another_name_of_one_made_empty_again(self) -> None:
        """空に作り直されたときは、先端を比べられない。空の URL は、同じリポジトリかもしれないので足せない。"""
        a, other = self.a, self.world.url.replace("/team-wiki.git", "/./team-wiki.git")
        git("update-ref", "-d", "refs/heads/main", cwd=self.world.remote)
        git("update-ref", "-d", "refs/heads/rules", cwd=self.world.remote)
        self.assertState(a.wiki("guide", "ingest"), "rewritten")
        self.assertEqual(a.repo.rewritten(), repo_module.EMPTIED)
        for args in ((), ("--default", "--yes")):
            self.assertIn("同じリポジトリかもしれない", self.assertState(a.admin("setup-user", "--user", "alice", "--wiki", other, *args), "rewritten"))
        self.assertState(a.screen(do="register", wiki=other), "rewritten")
        there = World()
        self.addCleanup(there.close)
        there.start()
        self.assertTrue(json.loads(a.screen(do="register", wiki=there.url))["ready"], "空でない、ほかの wiki は足せる")

    def test_another_name_of_one_that_is_empty_now(self) -> None:
        """空に作り直されたことに、まだ気付いていないときと、別の書き直しで止まった後に空にされたとき。"""
        other, index = self.world.url.replace("/team-wiki.git", "/./team-wiki.git"), self.world.read("wiki/index.md")
        for halted in (False, True):
            with self.subTest(halted=halted):
                if halted:
                    self.world.restore(self.old_tip)
                    self.a.wiki("search", "x")
                    self.world.rewrite({"wiki/index.md": index})
                    self.assertState(self.a.wiki("guide", "ingest"), "rewritten")
                for name in ("main", *(["rules"] if not halted else [])):
                    git("update-ref", "-d", f"refs/heads/{name}", cwd=self.world.remote)
                self.assertNotEqual(self.a.repo.rewritten(), repo_module.EMPTIED)
                self.assertState(self.a.admin("setup-user", "--user", "alice", "--wiki", other, "--default", "--yes"), "rewritten")
                self.assertEqual(self.a.repo.rewritten(), repo_module.EMPTIED)
        self.world.restore(self.old_tip)
        away = self.world.remote.with_name("away.git")
        git("init", "--bare", "-q", "-b", "main", "new.git", cwd=self.world.dir)
        self.a.repo.update_state(rewritten="")
        self.assertState(self.a.admin("setup-user", "--user", "alice", "--wiki", (self.world.dir / "new.git").as_uri()), "")  # 登録してある方が空でなければ、空の wiki を足せる
        self.world.remote.rename(away)
        self.assertState(self.a.admin("setup-user", "--user", "alice", "--wiki", (self.world.dir / "new.git").as_uri()), "")  # つながらなくても足せる

    def test_another_name_of_one_taken_off(self) -> None:
        """つながらない間に外した wiki の写しが残っている。外している間に書き直されていても、別の URL では足せない。"""
        a, other = self.a, self.world.url.replace("/team-wiki.git", "/./team-wiki.git")
        with mock.patch.object(Repo, "sync", return_value="通信できない"):
            a.admin("remove-wiki", "--wiki", self.world.url, "--yes")
        self.world.rewrite({"wiki/index.md": self.world.read("wiki/index.md")})
        self.assertIn(f"`setup-user --wiki {self.world.url}` で足し直し", self.assertState(a.admin("setup-user", "--user", "alice", "--wiki", other, "--yes"), "rewritten"))
        self.assertTrue(a.repo.state()["left"])
        self.assertIn("設定した", a.admin("setup-user", "--user", "alice", "--wiki", self.world.url, "--yes"))
        self.assertFalse(a.repo.state()["left"])
        self.assertState(a.wiki("guide", "ingest"), "rewritten")

    def read_as(self, pc, *urls: str) -> None:
        """プロジェクトの設定が指す wiki を、登録しないで読む。"""
        place = pc.project / ".llm-wiki.json"
        for url in urls:
            place.write_text(json.dumps({"wiki": url, "scope": "render"}), encoding="utf-8")
            pc.wiki("search", "foo")
            self.assertTrue(self.copy(pc, url).last())
        place.unlink()

    def named(self, *names: str) -> None:
        """git の設定で、同じ wiki を指す別の URL を作る。"""
        file = self.world.dir / "gitconfig"
        file.write_text(f'[url "{self.world.url}"]\n' + "".join(f"\tinsteadOf = {name}\n" for name in names), encoding="utf-8")
        change = swapped(GIT_CONFIG_GLOBAL=str(file))
        change.__enter__()
        self.addCleanup(change.__exit__, None, None, None)

    def copy(self, pc, url: str) -> Repo:
        """その PC にある、url の写し。"""
        with swapped(LLM_WIKI_HOME=str(pc.home)):
            return Repo(url)

    def test_two_names_that_were_only_read(self) -> None:
        """登録せずに 2 通りの URL で読んだだけなら、書き直された後でも、どちらも足せて、足した所で止まる。"""
        b, one, two = self.world.pc("bob"), "https://wiki.test/acme/team.git", "https://other.test/acme/team.git"
        self.named(one, two)
        b.admin("remove-wiki", "--wiki", self.world.url, "--yes")
        self.read_as(b, one, two)
        self.world.rewrite({"wiki/index.md": self.world.read("wiki/index.md")})
        for url in (one, two):
            self.assertIn("設定した", b.admin("setup-user", "--user", "bob", "--wiki", url, "--yes"))
            self.assertTrue(self.copy(b, url).rewritten())

    def test_two_names_taken_off(self) -> None:
        """外した印のある写しが 2 つあっても、どちらも足し直せる。写しの無い URL と、書き直された後に初めて読んだ URL では、足せない。"""
        a, one, two = self.a, "https://wiki.test/acme/team.git", "https://other.test/acme/team.git"
        self.named(one, two)
        self.assertIn("設定した", a.admin("setup-user", "--user", "alice", "--wiki", one, "--yes"))
        a.wiki("search", "foo", "--wiki", one)
        self.read_as(a, one)
        with mock.patch.object(Repo, "sync", return_value="通信できない"):
            for url in (one, self.world.url):
                a.admin("remove-wiki", "--wiki", url, "--yes")
        self.world.rewrite({"wiki/index.md": self.world.read("wiki/index.md")})
        self.assertState(a.admin("setup-user", "--user", "alice", "--wiki", two, "--yes"), "rewritten")
        self.read_as(a, two)
        self.assertEqual(self.copy(a, two).rewritten(), "")
        self.assertState(a.admin("setup-user", "--user", "alice", "--wiki", two, "--yes"), "rewritten")
        for url in (self.world.url, one):
            self.assertIn("設定した", a.admin("setup-user", "--user", "alice", "--wiki", url, "--yes"))
            self.assertTrue(self.copy(a, url).rewritten())

    def test_an_empty_wiki_after_one_only_read(self) -> None:
        """読んだだけの wiki が空になっても、関係の無い空の wiki を足せる。"""
        b, name = self.world.pc("bob"), "https://wiki.test/acme/team.git"
        self.named(name)
        b.admin("remove-wiki", "--wiki", self.world.url, "--yes")
        self.read_as(b, name)
        for branch in ("main", "rules"):
            git("update-ref", "-d", f"refs/heads/{branch}", cwd=self.world.remote)
        git("init", "--bare", "-q", "-b", "main", "new.git", cwd=self.world.dir)
        self.assertIn("設定した", b.admin("setup-user", "--user", "bob", "--wiki", (self.world.dir / "new.git").as_uri(), "--yes"))


class NoPermissionTest(WikiTest):
    def test_stops_before_the_draft(self) -> None:
        a, said = self.world.pc("alice"), "ERROR: Permission to acme/team-wiki.git denied to alice."
        with mock.patch.object(Repo, "unwritable", return_value=said) as asked:
            for got in (a.wiki("guide", "delegate"), a.wiki("guide", "ingest"), a.wiki("guide", "maintain"), a.save(evidence(), page())):
                self.assertIn("書く権限が無いか、GitHub にログインしていない", self.assertState(got, "stopped"))
                self.assertIn(said, got)
            self.assertEqual(asked.call_count, 4)
            self.assertNotIn("書く権限が無い", a.wiki("search", "x"))
            self.assertEqual(asked.call_count, 4, "読むだけなら確かめない")
            a.repo.update_state(retry_after=time.time() + 60)
            self.assertState(a.wiki("guide", "ingest"), "stopped")  # 出せずに休んでいる理由が、権限のこともある
            self.assertEqual(asked.call_count, 5)
            with mock.patch.object(Repo, "sync", return_value="通信できない"):
                a.repo.update_state(unsynced=True)
                self.assertNotIn("書く権限が無い", a.wiki("guide", "ingest"))
            self.assertEqual(asked.call_count, 5, "つながらなかった直後は、確かめない")
        self.assertEqual(list((a.repo.dir / "drafts").glob("*.json")), [])

    def test_a_person_who_only_asks_is_not_told_every_time(self) -> None:
        """「頼んだときだけ」の人には、頼まれていない作業の区切りで、権限のことを言わない。"""
        a = self.world.pc("alice")
        a.screen(set={"write": "ask"})
        with mock.patch.object(Repo, "unwritable", return_value="ERROR: Permission to a/b denied to alice.") as asked:
            for got in (a.wiki("guide", "delegate"), a.wiki("guide", "ingest"), a.save(evidence(), page())):
                self.assertState(got, "off")
            asked.assert_not_called()
            for got in (a.wiki("guide", "ingest", "--asked"), a.save(evidence(), page(), args=("--asked",))):
                self.assertState(got, "stopped")

    def test_the_status_says_why(self) -> None:
        """困ったときに最初に見る所が、止まった理由と逆のことを言わない。"""
        a = self.world.pc("alice")
        self.assertIn("書けるか: 確かめられていない(まだ取り込んでいない)", a.wiki("status"))
        a.wiki("search", "x")
        self.assertIn("書けるか: はい", a.wiki("status"))
        a.repo.update_state(writable=None)
        with mock.patch.object(Repo, "unwritable", return_value="ERROR: Permission to a/b denied to alice."):
            self.assertRegex(a.wiki("status"), r"書けるか: いいえ\(書く権限が無いか、GitHub にログインしていない。git の返事: ERROR: Permission to a/b denied to alice\.\)")
        with mock.patch.object(Repo, "_send", side_effect=GitError(("push",), -1, "30 秒待っても終わらなかった")):
            self.assertIn("書けるか: 確かめられていない(送る方から", a.wiki("status"))

    def test_the_status_tries_once_more(self) -> None:
        """つながるように直した後も、「つながらない」と言い続けない。取り込めない本当の理由も出す。"""
        a, away = self.world.pc("alice"), self.world.remote.with_name("away.git")
        a.wiki("search", "x")
        self.world.remote.rename(away)
        a.wiki("search", "x")
        with mock.patch.object(Repo, "sync", side_effect=AssertionError("休まずに、もう一度つないだ")):
            self.assertIn("書けるか: 確かめられていない(前に取り込んだとき、できなかった", a.wiki("status"))
        a.repo.update_state(retry_after=0)
        self.assertIn("書けるか: 確かめられていない(最新を取り込めない: ", a.wiki("status"))
        with mock.patch.object(Repo, "sync", side_effect=AssertionError("休まずに、もう一度つないだ")):
            self.assertIn("前に取り込んだとき、できなかった", a.wiki("status"))
        away.rename(self.world.remote)
        a.repo.update_state(retry_after=0)
        self.assertIn("書けるか: はい", a.wiki("status"))
        git("update-ref", "refs/heads/rules", "main", cwd=self.world.remote)
        git("symbolic-ref", "HEAD", "refs/heads/rules", cwd=self.world.remote)
        a.wiki("search", "x")
        a.repo.update_state(retry_after=0)
        self.assertRegex(a.wiki("status"), "書けるか: 確かめられていない.*既定ブランチが、決まりを置く")


class RemoveTest(WikiTest):
    """登録した wiki を、この PC から外す。"""

    def setUp(self) -> None:
        super().setUp()
        self.a = self.world.pc("alice")
        self.other = World()
        self.addCleanup(self.other.close)
        self.other.start()

    def person(self) -> dict:
        return json.loads((self.a.home / ".llm-wiki.json").read_text(encoding="utf-8"))

    def test_nothing_left_means_the_copy_goes_too(self) -> None:
        a, before = self.a, self.world.commits()
        a.wiki("search", "x")
        a.screen(do="register", wiki=self.other.url)
        shown = json.loads(a.screen(do="remove", wiki=self.world.url, yes=False))
        self.assertEqual((shown["left"], self.person()["wikis"]), (0, [self.world.url, self.other.url]))
        self.assertIn(f"いつもの wiki が、{self.other.url} に替わる", "\n".join(shown["told"]))
        got = json.loads(a.screen(do="remove", wiki=self.world.url, seen=shown["seen"]))
        self.assertEqual((got["ready"], got["wikis"]), (True, [self.other.url]))
        self.assertEqual(sorted(p.name for p in a.repo.dir.iterdir()), ["drafts.lock", "lock"])
        self.assertEqual(self.world.commits(), before)
        self.assertState(a.screen(do="remove", wiki=self.world.url), "errors")

    def test_what_is_not_published_is_kept_unless_told(self) -> None:
        a, url = self.a, self.world.url
        a.screen(set={"submit": "manual"})
        reply = a.save(evidence(), page())
        self.assertState(a.approve(reply, a.review(reply)), "queued")
        a.save(evidence("two"), page("render/two", title="別の話", keywords="two", body="**要点**: 別。[^two]"))
        shown = json.loads(a.screen(do="remove", wiki=url, yes=False))
        self.assertEqual(shown["left"], 2)
        self.assertIn("まだ公開していない書き込みが 1 件(common/build/foo)、書きかけの下書きが 1 件", shown["told"][0])
        a.save(evidence("three"), page("render/three", title="三", keywords="three", body="**要点**: 三。[^three]"))
        self.assertState(a.screen(do="remove", wiki=url, seen=shown["seen"], erase=True), "conflict")
        self.assertEqual((self.person()["wikis"], len(a.outbox())), ([url], 1))
        text = a.admin("remove-wiki", "--wiki", url)
        self.assertIn("--erase", text)
        self.assertIn("外した", a.admin("remove-wiki", "--wiki", url, "--yes"))
        self.assertEqual((self.person()["wikis"], len(a.outbox())), ([], 1))
        self.assertIn("まだ出していない書き込み 1 件", "\n".join(json.loads(a.screen(do="register", wiki=url))["told"]), "もう一度足すと、続きから出せる")
        a.admin("remove-wiki", "--wiki", url, "--yes")
        self.assertIn("外した", a.admin("remove-wiki", "--wiki", url, "--erase", "--yes"), "外した後からでも、残した分を消せる")
        self.assertEqual((a.outbox(), (a.repo.dir / "drafts").exists()), ([], False))
        self.assertState(a.admin("remove-wiki", "--wiki", url, "--erase", "--yes"), "errors")
        self.assertState(a.admin("remove-wiki", "--yes"), "errors")

    def test_settings_changed_after_they_were_shown(self) -> None:
        """見せた後に設定が変わると、起きることも変わる。見せ直す。"""
        a = self.a
        a.screen(do="register", wiki=self.other.url)
        a.screen(set={"everywhere": True})
        seen = json.loads(a.screen(do="remove", wiki=self.world.url, yes=False))["seen"]
        a.screen(do="remove", wiki=self.other.url)
        before = self.person()
        self.assertState(a.screen(do="remove", wiki=self.world.url, seen=seen), "conflict")
        self.assertEqual(self.person(), before)

    def test_adding_another_wiki_asks_as_little_as_it_can(self) -> None:
        """登録してある wiki につなぐのは、続きかを比べる要るときだけ。つながらない wiki があっても足せる。"""
        a, asked = self.a, []
        self.other.seed({"wiki/common/x.md": raw("別の wiki", "x")})
        with mock.patch.object(manage, "head_of", side_effect=lambda url: asked.append(url) or ""):
            a.screen(do="register", wiki=self.other.url)  # まだ何も取り込んでいないので、比べるものが無い
            self.assertEqual((asked, len(self.person()["wikis"])), ([], 2))
            a.wiki("search", "x")
            a.screen(do="register", wiki=self.other.url)  # もう登録してある
            self.assertEqual(asked, [])
            a.screen(do="remove", wiki=self.other.url)
            a.screen(do="register", wiki=self.other.url)  # いつもの wiki は、返事をしない
        self.assertEqual((asked, len(self.person()["wikis"])), ([self.world.url], 2))
        self.world.seed({"wiki/common/x.md": raw("続き", "続き。")})  # まだ取り込んでいない続きがあるだけ
        a.admin("setup-user", "--user", "alice", "--wiki", self.world.url.replace("/team-wiki.git", "/./team-wiki.git"), "--yes")
        self.assertEqual(len(self.person()["wikis"]), 3, "書き直されていなければ、止めない")

    def test_looking_does_not_hide_a_new_page(self) -> None:
        """外す前の下見で取り込んだ後も、ほかの人が足したページが見つかる。"""
        a, b = self.a, self.world.pc("bob")
        a.screen(set={"submit": "manual"})
        reply = a.save(evidence(), page())
        self.assertState(a.approve(reply, a.review(reply)), "queued")
        a.fetch_interval = 20
        b.write(evidence("two"), page("render/two", title="窓の影の話", keywords="shadow", body="**要点**: 影。[^two]"))
        self.assertIn("まだ公開していない書き込みが 1 件", a.admin("remove-wiki", "--wiki", self.world.url))
        self.assertIn("render/two", a.wiki("search", "窓の影"))

    def test_a_command_keeps_the_copy_when_it_cannot_compare(self) -> None:
        """つながらない間に外して、後で足し直しても、書き直しに気付ける。"""
        a, url = self.a, self.world.url
        a.write(evidence(), page())
        with mock.patch.object(Repo, "sync", return_value="通信できない"):
            self.assertIn("写しは残す", a.admin("remove-wiki", "--wiki", url))
            self.assertIn("外した", a.admin("remove-wiki", "--wiki", url, "--yes"))
        self.assertEqual((self.person()["wikis"], a.repo.exists()), ([], True))
        self.world.rewrite({"wiki/index.md": self.world.read("wiki/index.md")})
        a.admin("setup-user", "--user", "alice", "--wiki", url, "--yes")
        self.assertState(a.wiki("guide", "ingest"), "rewritten")

    def test_a_wiki_opened_before_it_was_registered_is_forgotten(self) -> None:
        """覚えたままだと、開いている閲覧の画面が、消した写しを裏で作り直す。"""
        a = self.a
        with swapped(LLM_WIKI_HOME=str(a.home)), mock.patch("llm_wiki.setup.foreign_url", side_effect=lambda url: url):
            wikis.process.folder().mkdir(parents=True, exist_ok=True)
            wikis._write(lambda old: {**old, "others": [self.world.url, self.other.url]})
            place = next(p for p in wikis.places() if p.registered)
            a.screen(do="remove", wiki=self.world.url)
            self.assertEqual([p.url for p in wikis.places()], [self.other.url])
            with self.assertRaisesRegex(WikiError, "登録を外してあります"):
                wikis.Wiki(place)._read()
        self.assertFalse(a.repo.exists())

    def test_the_last_one_turns_everywhere_off(self) -> None:
        a = self.a
        a.screen(set={"everywhere": True})
        got = json.loads(a.screen(do="remove", wiki=self.world.url))
        self.assertFalse(got["ready"])
        self.assertIn("「設定を置いたプロジェクトだけ」に戻す", "\n".join(got["told"]))
        self.assertFalse(self.person()["everywhere"])

    def test_its_folders_do_not_fall_to_the_usual_one(self) -> None:
        a, up = self.a, self.a.project.parent / "folders"
        (up / "deep").mkdir(parents=True)
        (up / "own").mkdir()
        a.screen(do="register", wiki=self.other.url)
        for rule in ({"path": str(up), "wiki": self.other.url}, {"path": str(up / "deep"), "write": "propose"}, {"path": str(up / "own"), "wiki": self.world.url}):
            a.screen(set={"folder": rule})
        told = "\n".join(json.loads(a.screen(do="remove", wiki=self.other.url, yes=False))["told"])
        self.assertIn("「使わない」にする", told)
        a.screen(do="remove", wiki=self.other.url)
        rules = {Path(r["path"]).name: r for r in json.loads(a.screen(set={"write": "ask"}))["folders"]}  # この後も、設定を変えられる
        self.assertEqual({n: (r["used"], r["wiki"]) for n, r in rules.items()}, {"folders": (False, ""), "deep": (False, ""), "own": (True, self.world.url)})


class SetupTest(WikiTest):
    def test_only_the_noreply_address(self) -> None:
        a = self.world.pc("alice")
        self.assertIn("noreply", a.admin("setup-user", "--user", "alice", "--email", "alice@example.com", "--yes"))
        self.assertIn("使えない", a.admin("setup-user", "--user", "a b", "--email", NOREPLY, "--yes"))

    def test_changing_one_setting_keeps_the_others(self) -> None:
        a = self.world.pc("alice")
        with mock.patch.object(setup, "guess_user", return_value={}):
            a.admin("setup-user", "--submit", "manual", "--yes")
        self.assertEqual(json.loads((a.home / ".llm-wiki.json").read_text(encoding="utf-8")), {"user": "alice", "email": "alice@users.noreply.github.com", "submit": "manual", "wikis": [self.world.url]})

    def test_another_user_does_not_inherit_the_address(self) -> None:
        a = self.world.pc("alice")
        with mock.patch.object(setup, "guess_user", return_value={}):
            a.admin("setup-user", "--user", "Alice", "--yes")
            self.assertEqual(setup_of(a)["email"], "alice@users.noreply.github.com")
            a.admin("setup-user", "--user", "bob", "--yes")
        self.assertEqual((setup_of(a)["user"], setup_of(a)["email"]), ("bob", "bob@users.noreply.github.com"))

    def test_a_new_destination_is_pointed_out(self) -> None:
        a = self.world.pc("alice")
        other = self.world.dir / "other.git"
        git("init", "-q", "--bare", str(other), cwd=self.world.dir)
        got = a.admin("setup-user", "--user", "alice", "--email", NOREPLY, "--wiki", other.as_uri())
        self.assertIn("別の場所", got)
        self.assertIn("まだ空", got)

    def test_the_default_wiki_changes_only_when_asked(self) -> None:
        """プロジェクトの設定が無い所からの書き先が、黙って別の wiki に替わらないこと。"""
        a = self.world.pc("alice", scope=None)
        other = self.other()
        user = ("setup-user", "--user", "alice", "--email", NOREPLY)
        self.assertIn(f"wiki: {self.world.url}(既定", a.admin(*user, "--wiki", other))
        a.admin(*user, "--wiki", other, "--yes")
        self.assertEqual(setup_of(a)["wikis"], [self.world.url, other])
        # 別の wiki のプロジェクトの中で、公開の仕方だけを変える
        a.project.joinpath(".llm-wiki.json").write_text(json.dumps({"wiki": other}), encoding="utf-8")
        a.admin(*user, "--submit", "manual", "--yes")
        a.admin(*user, "--submit", "auto", "--wiki", other, "--yes")
        self.assertEqual(setup_of(a)["wikis"], [self.world.url, other])
        self.assertIn("--wiki に", a.admin(*user, "--default", "--yes"))
        self.assertIn(f"{self.world.url} から {other} に替わる", a.admin(*user, "--wiki", other, "--default"))
        self.assertEqual(setup_of(a)["wikis"], [self.world.url, other])
        a.admin(*user, "--wiki", other, "--default", "--yes")
        self.assertEqual(setup_of(a)["wikis"], [other, self.world.url])

    def test_a_second_wiki_is_prepared_without_touching_the_first(self) -> None:
        a = self.world.pc("alice", scope=None)
        other = self.other()
        self.assertIn(f"`init-wiki --wiki {other}`", a.admin("setup-user", "--user", "alice", "--email", NOREPLY, "--wiki", other, "--yes"))
        self.assertIn(f"wiki: {self.world.url}\n最初の中身は、もうある", a.admin("init-wiki"))
        self.assertIn(f"公開した({other})", a.admin("init-wiki", "--wiki", other, "--confirm-by", "self", "--yes"))

    def test_what_was_left_is_told_when_the_wiki_is_registered_again(self) -> None:
        a = self.world.pc("alice")
        reply = a.save(evidence(), page())
        token = a.review(reply)
        gone = self.world.dir / "gone"
        self.world.remote.rename(gone)
        self.assertState(a.approve(reply, token), "pending")
        gone.rename(self.world.remote)
        a.home.joinpath(".llm-wiki.json").write_text(json.dumps({"user": "alice", "email": NOREPLY, "submit": "auto", "wikis": []}), encoding="utf-8")
        again = ("setup-user", "--user", "alice", "--email", NOREPLY, "--wiki", self.world.url)
        self.assertIn("まだ出していない書き込み 1 件(common/build/foo)は、次に wiki を使うときに公開する", a.admin(*again))
        self.assertIn("頼まれるまで出さない", a.admin(*again, "--submit", "manual", "--yes"))
        self.assertTrue(json.loads(a.outbox()[0].read_text(encoding="utf-8"))["held"])

    def other(self) -> str:
        """もう 1 つの、空の wiki。"""
        path = self.world.dir / "other.git"
        git("init", "-q", "--bare", str(path), cwd=self.world.dir)
        return path.as_uri()

    def test_a_project_of_a_wiki_that_is_not_registered(self) -> None:
        """既定の wiki に落として、読んでいるのとは別の wiki を変えないこと。"""
        a = self.world.pc("alice")
        a.write(evidence(), page())
        a.project.joinpath(".llm-wiki.json").write_text(json.dumps({"wiki": "https://example.com/team/wiki.git", "scope": "render"}), encoding="utf-8")
        before = self.world.commits()
        for args in (("add-scope", "gpu", "--description", "計算", "--yes"), ("scopes",), ("setup-project", "--scope", "render", "--yes")):
            with self.subTest(args=args):
                self.assertIn("example.com/team/wiki)は、この人が登録していない", a.admin(*args))
        self.assertEqual(self.world.commits(), before)
        # 選べば動き、どの wiki のことかが出る
        self.assertIn(f"{self.world.url} に scope `gpu`", a.admin("add-scope", "gpu", "--description", "計算", "--wiki", self.world.url))
        self.assertIn(f"公開した({self.world.url})", a.admin("add-scope", "gpu", "--description", "計算", "--wiki", self.world.url, "--yes"))

    def test_a_broken_personal_setting_can_be_made_again(self) -> None:
        a = self.world.pc("alice")
        file = a.home / ".llm-wiki.json"
        good = file.read_text(encoding="utf-8")
        for bad in ("[]", good[:-20], "", '{"wikis": 5}', '{"wikis": [5]}', json.dumps({**json.loads(good), "user": 5})):
            with self.subTest(bad=bad):
                file.write_text(bad, encoding="utf-8")
                for args in (("search", "x"), ("status",)):
                    self.assertIn("setup-user", a.wiki(*args))
                told = a.admin("setup-user", "--user", "alice", "--email", NOREPLY, "--wiki", self.world.url)
                self.assertIn(".llm-wiki.json.bak に残して、作り直す", told)
                self.assertIn("自分から使う所: 設定を置いたプロジェクトだけ", told)
                self.assertEqual(file.read_text(encoding="utf-8"), bad)
                a.admin("setup-user", "--user", "alice", "--email", NOREPLY, "--wiki", self.world.url, "--yes")
                self.assertEqual(setup_of(a)["wikis"], [self.world.url])
                self.assertEqual((a.home / ".llm-wiki.json.bak").read_text(encoding="utf-8"), bad)
        # 開けないだけなら、中身を捨てない
        with mock.patch("llm_wiki.setup.read_json", side_effect=WikiError("読めない")) as failing:
            failing.side_effect.__cause__ = PermissionError()
            self.assertIn("読めない", a.admin("setup-user", "--user", "alice", "--email", NOREPLY, "--wiki", self.world.url, "--yes"))
        self.assertEqual(setup_of(a)["wikis"], [self.world.url])

    def test_a_broken_project_setting_can_be_made_again(self) -> None:
        a = self.world.pc("alice")
        file = a.project / ".llm-wiki.json"
        for bad in ('<<<<<<< HEAD\n{"scope": "net"}\n', "[]", "{}", '{"scope": "net"}', '{"wiki": 123}', '{"wiki": ["x"]}', '{"wiki": "https://example.com:x/y"}'):
            with self.subTest(bad=bad):
                file.write_text(bad, encoding="utf-8")
                self.assertRegex(a.wiki("search", "x"), "作り直す|bad_url")
                told = a.admin("setup-project", "--scope", "render", "--wiki", self.world.url, "--yes")
                self.assertRegex(told, r"- \.llm-wiki\.json: (今の中身は使えないので、作り直す|wiki・scope・書き方だけ)")
                self.assertEqual(json.loads(file.read_text(encoding="utf-8")), {"wiki": self.world.url, "scope": "render"})

    def test_setting_up_a_project_again_keeps_or_tells(self) -> None:
        a = self.world.pc("alice")
        a.admin("setup-project", "--scope", "render", "--yes")
        file = a.project / ".llm-wiki.json"
        file.write_text(json.dumps({"note": "x", "scope": "render", "wiki": self.world.url}), encoding="utf-8")
        self.assertIn("(変わらない)", a.admin("setup-project", "--scope", "render"))
        told = a.admin("setup-project", "--scope", "net")
        self.assertIn(f"書く場所: {a.project.resolve()}", told)
        self.assertIn("ほかの項目は残す", told)
        a.admin("setup-project", "--scope", "net", "--yes")
        self.assertEqual(json.loads(file.read_text(encoding="utf-8")), {"note": "x", "scope": "net", "wiki": self.world.url})

    def test_setting_up_in_a_subfolder_is_pointed_out(self) -> None:
        a = self.world.pc("alice")
        (a.project / "src").mkdir()
        self.assertNotIn("注意", a.admin("setup-project", "--scope", "net"))
        told = a.admin("setup-project", "--scope", "net", "--dir", "src")
        self.assertIn(f"git のルート({a.project.resolve()})ではない", told)
        self.assertIn("もう設定がある", told)

    def test_a_place_that_cannot_be_reached_is_not_registered(self) -> None:
        a = self.world.pc("alice")
        before = (a.home / ".llm-wiki.json").read_text(encoding="utf-8")
        got = a.admin("setup-user", "--user", "alice", "--email", NOREPLY, "--wiki", (self.world.dir / "none.git").as_uri(), "--yes")
        self.assertIn("つながらない", got)
        self.assertEqual((a.home / ".llm-wiki.json").read_text(encoding="utf-8"), before)


    def test_the_project_is_found_from_a_subfolder_only_up_to_the_repository(self) -> None:
        a = self.world.pc("alice")
        deep = a.project / "x" / "y"
        deep.mkdir(parents=True)
        self.assertEqual(setup.find_project(deep)[0], a.project.resolve())
        (a.project / "x" / ".git").mkdir()
        self.assertEqual(setup.find_project(deep), (None, {}))

    def test_a_project_without_a_scope_writes_to_common_only(self) -> None:
        a = self.world.pc("alice", scope=None)
        self.assertIn("scope の設定が無い", a.wiki("guide", "ingest"))
        self.assertIn("置けるのは common だけ", a.save(evidence(), page("render/x")))
        a.write(evidence(), page())

    def test_scope_names(self) -> None:
        a = self.world.pc("alice")
        for name in ("Raw", "raw", "common", "aux", "a/b", "日本語", "-x", "a" * 81):
            with self.subTest(name=name):
                try:
                    got = a.admin("add-scope", "--description", "d", "--yes", "--", name)
                except SystemExit:
                    continue
                self.assertNotIn("公開した", got)
        self.assertIn("もうある", a.admin("add-scope", "render", "--description", "d", "--yes"))


class LeftoverTest(WikiTest):
    """まだ公開していないものや、手で置かれたものが残っているとき。"""

    def test_a_clock_that_steps_back_does_not_hide_a_draft(self) -> None:
        """時計が戻っても、書いたばかりの下書きを「無い」とみなして、黙っていたり、wiki を外すときに消したりしない。"""
        a, real = self.world.pc("alice"), time.time
        reply = self.assertState(a.save(evidence(), page()), "review")
        with mock.patch("time.time", lambda: real() - 30):
            self.assertIn("書きかけの下書きが 1 件ある", a.admin("remove-wiki", "--wiki", self.world.url, "--yes"))
        self.assertTrue((a.repo.dir / "drafts" / f"{reply.id}.json").exists())

    def test_nothing_is_claimed_while_the_copy_cannot_be_read(self) -> None:
        """写しが壊れて、つながらない。「最初の中身が無い」「scope が無い」と答えない。"""
        a = self.world.pc("alice", submit="manual")
        self.world.pc("bob").write(evidence(), page())
        self.assertState(a.verify("common/build/foo", "chk", "> build\nもう一度"), "queued")
        (a.repo.git_dir / "HEAD").write_bytes(b"")
        self.world.remote.rename(self.world.dir / "gone")
        for command in (("init-wiki",), ("scopes",)):
            told = self.assertState(a.admin(*command), "git_error")
            self.assertIn("まだ取り込めていない", told)
            self.assertNotIn("discard", told)  # 頼まれるまで出さない分は、search をしても公開されない
        self.assertIn("まだ取り込めていない", a.wiki("history"))
        self.assertEqual(len(a.outbox()), 1)

    def test_the_first_push_did_not_go_through(self) -> None:
        self.world.seed({path: None for path in self.world.files()})
        a = self.world.pc("alice")
        with mock.patch.object(Repo, "push", return_value="error: failed to push some refs"):
            self.assertIn("push が通らなかった", a.admin("init-wiki", "--confirm-by", "self", "--yes"))
            self.assertIn("まだ公開できていない", a.admin("init-wiki", "--confirm-by", "self", "--yes"))
            # 上に重ねた分も、一緒に待つ
            self.assertIn("push が通らなかった", a.admin("add-scope", "gpu", "--description", "計算", "--yes"))
            self.assertIn("もうある。ただし、まだ公開できていない", a.admin("add-scope", "gpu", "--description", "計算", "--yes"))
        a.repo.update_state(retry_after=0)
        self.assertEqual(a.admin("scopes").split()[-2:], ["common", "gpu"])
        self.assertEqual(self.world.files(), ["README.md", "wiki/common/.gitkeep", "wiki/gpu/.gitkeep", "wiki/index.md"])
        self.assertEqual(a.outbox(), [])

    def test_a_guide_to_a_page_that_is_gone(self) -> None:
        a = self.world.pc("alice")
        guide = "---\ntype: Finding\ntitle: x\nstatus: deprecated\nsuperseded_by: /common/none.md\n---\n\n# x\n"
        self.world.seed({"wiki/common/lost.md": guide})
        self.assertIn("# common/lost", a.wiki("show", "common/lost"))

    def test_the_wiki_of_the_project_comes_first(self) -> None:
        a = self.world.pc("alice")
        a.write(evidence(), page())
        file = a.home / ".llm-wiki.json"
        person = json.loads(file.read_text(encoding="utf-8"))
        file.write_text(json.dumps({**person, "wikis": ["https://example.com/other/wiki.git", *person["wikis"]]}), encoding="utf-8")
        self.assertIn("render", a.admin("scopes"))

    def test_a_name_that_is_not_utf8(self) -> None:
        bad = b"wiki/common/\x83\x81\x83\x82.md"
        stream = b"commit refs/heads/main\ncommitter x <x@example.com> 1798000000 +0000\ndata 1\nx\nfrom refs/heads/main^0\nM 100644 inline " + bad + b"\ndata 1\nx\n\n"
        git("fast-import", "--quiet", cwd=self.world.remote, data=stream)
        self.assertRegex(self.world.pc("alice").wiki("lint"), r"wiki/common/\S*udc83\S*\.md\s+名前に、表示できない文字がある")

    def test_the_title_does_not_come_back_with_an_old_text(self) -> None:
        """根拠の題名を git で書き換えた後に、前に読んだ文章から直しても、前の題名はページに戻らない。"""
        a, b = self.world.pc("alice"), self.world.pc("bob")
        a.write(evidence(), evidence("two", title="消したい題名"), page(body="**要点**: bar.lib が要る。[^log]\n\n- 一つ目。[^log]\n\n- 二つ目。[^two]"))
        (log, _), (two, raw) = ((s["id"], s["resource"][1:]) for s in self.world.doc("common/build/foo").get("sources"))
        base = b.base("common/build/foo")
        a.write(page(base=a.base("common/build/foo"), body=f"**要点**: bar.lib が要る。[^{log}]\n\n- 一つ目。[^{log}]"))
        self.world.seed({f"wiki/{raw}": self.world.read(f"wiki/{raw}").replace("消したい題名", "直した題名")})
        b.write(page(base=base, body=f"**要点**: bar.lib と baz.lib が要る。[^{log}][^{two}]\n\n- 一つ目。[^{log}]\n\n- 二つ目。[^{two}]"))
        text = self.world.read("common/build/foo")
        self.assertEqual(("直した題名" in text, "消したい題名" in text), (True, False))

    def test_a_clock_that_steps_back_keeps_resting(self) -> None:
        """出せなかった直後に、時計が合わせ直されて少し戻っても、出すのを休んだままにする。"""
        a, real = self.world.pc("alice"), time.time
        reply = a.save(evidence(), page())
        token = a.review(reply)
        with mock.patch.object(Repo, "push", return_value="通信できない"):
            self.assertState(a.approve(reply, token), "pending")
        with mock.patch("time.time", lambda: real() - 30):
            a.wiki("search", "LNK2019")
        self.assertEqual(len(a.outbox()), 1)

    def test_another_session_failed_while_waiting_for_the_turn(self) -> None:
        """順番を待つ間に、別のセッションが、出せないのを確かめたら、続けて出そうとしない。"""
        a, lock, seen = self.world.pc("alice"), Repo.lock, []
        reply = a.save(evidence(), page())
        token = a.review(reply)
        with mock.patch.object(Repo, "push", return_value="通信できない"):
            self.assertState(a.approve(reply, token), "pending")
        a.repo.update_state(retry_after=0)

        def late(repo: Repo, timeout: float = 90):
            if not seen:
                seen.append(True)
                with mock.patch.object(Repo, "lock", lock):
                    repo.update_state(retry_after=time.time() + 60)
            return lock(repo, timeout)

        with mock.patch.object(Repo, "lock", late):
            a.wiki("search", "LNK2019")
        self.assertEqual((seen, len(a.outbox())), ([True], 1))

    def test_a_file_whose_name_cannot_be_shown(self) -> None:
        self.world.seed({"wiki/common/a\nb.md": "x", "wiki/common/two\nlines/x.md": "x", "wiki/common/two\nlines/y.md": "y"})
        a = self.world.pc("alice")
        for name in ("wiki/common/a\\nb.md", "wiki/common/two\\nlines/x.md", "wiki/common/two\\nlines/y.md"):
            self.assertIn(name, a.wiki("lint"))


class MaintainTest(WikiTest):
    def test_pages_are_picked_with_a_reason(self) -> None:
        a, b = self.world.pc("alice"), self.world.pc("bob")
        a.write(evidence(), page())
        a.write(evidence(), page("common/build/two", title="二つ目の題", keywords="two", body="**要点**: b。[^log]\n\n> ⚠️ 矛盾: 甲と乙。[^log]"))
        a.write(evidence(), page("render/three", title="描画が毎回おそい", description="毎回作り直していた。", keywords="three"))
        b.verify("render/three", "x")
        b.now = "2027-08-01T00:00:00Z"
        got = b.wiki("maintain")
        for expected in ("矛盾", "期限が切れた", "だれも確かめていない"):
            self.assertIn(expected, got)
        self.assertLess(got.index("矛盾"), got.index("期限が切れた"))
        # 見直した印を付けると、しばらく出てこない
        self.assertState(b.save(section("seen", "common/build/foo", base=b.base("common/build/foo")), args=("--maintain",)), "published")
        self.assertNotIn("common/build/foo", b.wiki("maintain"))
        self.assertEqual(self.world.doc("common/build/foo").get("status"), "draft")
        # 1 つのページに当てはまる理由は、全部出す(「見た」印は、全部を見た印になる)
        self.assertRegex(b.wiki("maintain", "--top", "1"), r"見直すページ 1 件.*\n1\. common/build/two\n   理由: ⚠️ 矛盾.*\n   すること: .*\n   理由: 下書きのまま.*\n   すること: 確かめて verify.*\s*$")

    def test_a_few_recent_pages_are_always_sampled(self) -> None:
        a = self.world.pc("alice")
        titles = ("描画が遅い", "リンクで止まる", "証明書の期限", "文字が化ける", "音が出ない")
        for i, title in enumerate(titles):
            a.now = f"2026-12-22T1{i}:00:00Z"
            a.write(evidence(), page(f"common/p{i}", title=title, description=f"{title}ときの直し方。", keywords=f"k{i}"))
        got = a.wiki("maintain")
        self.assertEqual(got.count("抜き取り"), self.config["maintain_samples"])
        self.assertIn("common/p4", got)
        self.assertNotIn("common/p0", got)
        # 根拠と読み比べて印を付けたら、書き換わるまで選ばれない
        a.now = "2026-12-22T20:00:00Z"
        self.assertState(a.save(section("seen", "common/p4", base=a.base("common/p4")), args=("--maintain",)), "published")
        self.assertNotIn("common/p4", a.wiki("maintain"))

    def test_a_clock_that_runs_ahead_hides_nothing(self) -> None:
        a = self.world.pc("alice")
        a.write(evidence(), page())
        ahead = self.world.pc("bob")
        ahead.now = "2036-12-22T10:00:00Z"
        self.assertState(ahead.save(section("seen", "common/build/foo", base=ahead.base("common/build/foo")), args=("--maintain",)), "published")
        a.now = "2027-03-01T00:00:00Z"
        self.assertIn("common/build/foo", a.wiki("maintain"))

    def test_a_page_from_the_future_does_not_keep_the_sample(self) -> None:
        a, ahead = self.world.pc("alice"), self.world.pc("bob")
        ahead.now = "2028-12-22T10:00:00Z"
        ahead.write(evidence(), page())
        self.assertState(a.save(section("seen", "common/build/foo", base=a.base("common/build/foo")), args=("--maintain",)), "published")
        self.assertNotIn("抜き取り", a.wiki("maintain"))

    def test_every_page_gets_its_turn(self) -> None:
        """見直しきれないほど候補があっても、いつも同じページばかりにはならない。"""
        a = self.world.pc("alice")
        a.write(evidence(), page())
        text = self.world.read("common/build/foo")
        stem = self.world.doc("common/build/foo").get("sources")[0]["id"]
        event = f'{{ by: "claude-code/x", at: "2026-01-02T00:00:00Z", x-llm-wiki-user: "bob", x-llm-wiki-read: "2026-01-01T00:00:00Z", x-llm-wiki-evidence: ["{stem}"] }}'
        old = re.sub(r'at: "[^"]+"', 'at: "2026-01-01T00:00:00Z"', text)
        files = {f"wiki/common/s{i:02}.md": old.replace("foo のリンクが止まる", f"題{i}番{i * 7}号").replace("LNK2019", f"k{i}").replace('status: "draft"', 'status: "stable"\nstale_after: "2026-07-01T00:00:00Z"')
                 .replace("generated:", f"verified:\n  - {event}\ngenerated:") for i in range(14)}
        self.world.seed({**files, "wiki/common/draft.md": old.replace("foo のリンクが止まる", "古い下書きの題").replace("LNK2019", "zz")})
        shown: set[str] = set()
        with mock.patch.object(report, "unreviewed", return_value={}):
            for week in range(5):
                a.now = f"2026-12-{23 + week}T00:00:00Z"
                rows = re.findall(r"^\d+\. (\S+)", a.wiki("maintain", "--top", "5"), re.MULTILINE)
                if not rows:
                    break
                self.assertFalse(shown & set(rows))
                shown |= set(rows)
                self.assertState(a.save(*(section("seen", p, base=a.base(p)) for p in rows), args=("--maintain",)), "published")
        self.assertEqual({p for p in shown if p != "common/build/foo"}, {"common/draft", *(f"common/s{i:02}" for i in range(14))})

    def test_a_page_that_skipped_the_review(self) -> None:
        a = self.world.pc("alice")
        a.write(evidence(), page())
        self.assertNotIn("審査を通らずに", a.wiki("maintain"))
        self.world.seed({"wiki/common/build/foo.md": self.world.read("common/build/foo").replace("bar.lib が要る。[", "baz.lib が要る。[")})
        self.assertIn("審査を通らずに入った", a.wiki("maintain"))
        # 確かめた記録を足しても残り、審査を通して書き直せば消える
        b = self.world.pc("bob")
        b.verify("common/build/foo", "x")
        self.assertIn("審査を通らずに入った", a.wiki("maintain"))
        # 読み比べて印を付けたら、日がたっても挙がり直さない
        c = self.world.pc("carol")
        c.now = "2027-12-22T00:00:00Z"
        self.assertState(c.save(section("seen", "common/build/foo", base=c.base("common/build/foo")), args=("--maintain",)), "published")
        c.now = "2028-03-22T00:00:00Z"
        self.assertNotIn("審査を通らずに入った", c.wiki("maintain"))
        stem = self.world.doc("common/build/foo").get("sources")[0]["id"]
        a.write(page(base=a.base("common/build/foo"), body=f"**要点**: 直した。[^{stem}]"))
        self.assertNotIn("審査を通らずに入った", a.wiki("maintain"))

    def test_moving_does_not_hide_that_it_skipped_the_review(self) -> None:
        a = self.world.pc("alice")
        a.write(evidence(), page())
        self.world.seed({"wiki/common/build/foo.md": self.world.read("common/build/foo").replace("bar.lib が要る。[", "baz.lib が要る。[")})
        for old, new in (("common/build/foo", "common/two"), ("common/two", "common/three")):
            self.assertState(a.save(section("move", old, base=a.base(old), to=new)), "published")
        self.assertRegex(a.wiki("maintain"), r"common/three\n   理由: 審査を通らずに入った")
        # 審査を通して書き直した後は、移しても挙がらない
        stem = self.world.doc("common/three").get("sources")[0]["id"]
        a.write(page("common/three", base=a.base("common/three"), body=f"**要点**: 直した。[^{stem}]"))
        self.assertState(a.save(section("move", "common/three", base=a.base("common/three"), to="common/four")), "published")
        self.assertNotIn("審査を通らずに入った", a.wiki("maintain"))

    def test_a_page_that_skipped_the_review_long_ago(self) -> None:
        """その後にどれだけ書き込みがあっても、だれも見ていないままなら挙がる。"""
        a = self.world.pc("alice")
        a.write(evidence(), page())
        self.world.seed({"wiki/common/build/foo.md": self.world.read("common/build/foo").replace("bar.lib が要る。[", "baz.lib が要る。[")})
        note = "wiki: 新しく書く「x」\n\n- 新しく書く: net/x\n\nWiki-Change: 20261222000000-aaaaaaaa\nWiki-Review: pass a/b\n"
        stream = "".join(f"commit refs/heads/main\ncommitter b <b@x.y> {1798000000 + i} +0000\ndata {len(note.encode())}\n{note}" + ("from refs/heads/main^0\n" if not i else "")
                         + f"M 100644 inline wiki/net/n{i % 9}.txt\ndata {len(str(i))}\n{i}\n\n" for i in range(700))
        git("fast-import", "--quiet", cwd=self.world.remote, data=stream.encode())
        self.assertIn("審査を通らずに入った", a.wiki("maintain"))


class MaintainPageTest(WikiTest):
    """候補に挙がったページを直すときと、使われていない根拠。"""

    def test_files_that_are_not_pages(self) -> None:
        self.world.seed({"wiki/common/plain.md": "# 手で置いたメモ\n", "wiki/common/untyped.md": "---\ntitle: x\n---\n# x\n"})
        a = self.world.pc("alice")
        for name in ("common/plain", "common/untyped"):
            self.assertRegex(a.wiki("maintain"), name + r"\n   理由: ページの形になっていない")
            self.assertNotIn(name, a.wiki("list") + a.wiki("list", "--state", "unchecked"))
        a.write(evidence(), page("common/plain", base=a.base("common/plain"), title="手で置いた話", type="Finding", description="d", tags="build", confidence="◎"))
        self.assertIn("common/plain", a.wiki("list"))
        self.assertNotIn("common/plain\n   理由: ページの形になっていない", a.wiki("maintain"))

    def test_a_name_that_breaks_the_rules_is_moved(self) -> None:
        a = self.world.pc("alice")
        a.write(evidence(), page())
        text = self.world.read("common/build/foo")
        self.world.seed({"wiki/common/build/Foo_Bar.md": text.replace("foo のリンク", "別のリンク"), "wiki/common/Both_Wrong.md": text.replace("foo のリンク", "二重に違う話").replace("**要点**: ", "")})
        self.assertRegex(a.wiki("maintain"), r"common/build/Foo_Bar\n   理由: 点検のエラー: 名前.*\n   すること: move")
        self.assertState(a.save(section("move", "common/build/Foo_Bar", base=a.base("common/build/Foo_Bar"), to="common/build/foo-bar")), "published")
        # ほかの誤りもあれば、新しい場所に書いて、元を案内にする
        move = a.save(section("move", "common/Both_Wrong", base=a.base("common/Both_Wrong"), to="common/both"))
        self.assertState(move, "errors")
        a.wiki("discard", move.id)
        a.write(evidence(), page("common/both", title="二重に違う話", keywords="both"), section("retire", "common/Both_Wrong", base=a.base("common/Both_Wrong"), to="common/both"))
        got = a.wiki("lint")
        self.assertIn("エラー 0 件 / 警告 2 件", got)
        self.assertEqual(got.count("git で消す"), 2)
        self.assertNotIn("点検のエラー", a.wiki("maintain"))

    def test_names_that_cannot_simply_be_moved(self) -> None:
        a = self.world.pc("alice")
        a.write(evidence(), page())
        text = self.world.read("common/build/foo")
        self.world.seed({"wiki/common/a b.md": text.replace("foo のリンク", "空白の話"), "wiki/common/Setup.md": text.replace("foo のリンク", "準備の手順"), "wiki/common/Memo.md": "# 手で置いたメモ\n"})
        self.assertState(a.save(section("move", "common/a b", base=a.base("common/a b"), to="common/a-b")), "published")
        # 大文字と小文字だけが違う案内が残ると、Windows で両方を置けない
        self.assertIn("大文字と小文字だけが違う common/Setup がある", self.assertState(a.save(section("move", "common/Setup", base=a.base("common/Setup"), to="common/setup")), "errors"))
        self.assertState(a.save(section("move", "common/Setup", base=a.base("common/Setup"), to="common/set-up")), "published")
        # frontmatter が無ければ、移すことも、廃止することもできない
        told = a.wiki("maintain")
        self.assertRegex(told, r"common/Memo\n   理由: ページの形になっていない.*\n   すること: 根拠を取れることだけを、決まりに合う新しい場所に page で書く")

    def test_pages_seen_before_wait_for_the_others(self) -> None:
        """期限の切れたページは、見ただけでは候補から無くならない。戻ってきても、まだ見ていないページより後にする。"""
        a = self.world.pc("alice")
        a.write(evidence(), page())
        text = re.sub(r'at: "[^"]+"', 'at: "2026-01-01T00:00:00Z"', self.world.read("common/build/foo"))
        stem = self.world.doc("common/build/foo").get("sources")[0]["id"]
        event = f'{{ by: "claude-code/x", at: "2026-01-02T00:00:00Z", x-llm-wiki-user: "bob", x-llm-wiki-read: "2026-01-01T00:00:00Z", x-llm-wiki-evidence: ["{stem}"] }}'
        other = lambda i, name: text.replace("foo のリンクが止まる", f"題{i}番{i * 7}号{name}").replace("LNK2019", f"{name}{i}")
        old = {f"wiki/common/old{i}.md": other(i, "old").replace('status: "draft"', 'status: "stable"\nstale_after: "2026-07-01T00:00:00Z"').replace("generated:", f"verified:\n  - {event}\ngenerated:")
               .replace("x-llm-wiki-created", 'x-llm-wiki-seen: "2026-10-01T00:00:00Z"\nx-llm-wiki-created') for i in range(6)}
        self.world.seed({**old, **{f"wiki/common/draft{i}.md": other(i, "draft") for i in range(4)}})
        with mock.patch.object(report, "unreviewed", return_value={}):
            rows = re.findall(r"^\d+\. common/([a-z]+)", a.wiki("maintain", "--top", "6"), re.MULTILINE)
        self.assertEqual((rows.count("draft"), rows.count("old")), (4, 1), rows)

    def test_the_writer_is_not_asked_to_verify(self) -> None:
        a, b = self.world.pc("alice"), self.world.pc("bob")
        a.write(evidence(), page())
        a.now = b.now = "2027-03-01T00:00:00Z"
        self.assertIn("verify はできない", a.wiki("maintain"))
        self.assertIn("確かめて verify", b.wiki("maintain"))
        reply = a.verify("common/build/foo", "x", args=("--maintain",))
        self.assertIn("seen を渡す", reply)

    def test_evidence_added_after_reading_is_kept(self) -> None:
        a, b = self.world.pc("alice"), self.world.pc("bob")
        a.write(evidence(), page())
        text = self.world.read("common/build/foo")
        raw = "/raw/2026/12/22/late-1.md"
        base = b.base("common/build/foo")
        self.world.seed({"wiki" + raw: "---\ntype: Evidence\ntitle: t\n---\nx\n", "wiki/common/build/foo.md": text.replace("x-llm-wiki-created", f'x-llm-wiki-unused: ["{raw}"]\nx-llm-wiki-created')})
        self.assertState(b.save(section("seen", "common/build/foo", base=base), args=("--maintain",)), "published")
        self.assertEqual(self.world.doc("common/build/foo").get("x-llm-wiki-unused"), [raw])

    def test_one_evidence_is_used_and_the_other_is_not(self) -> None:
        """使う分を文章に足すのと、要らない分の印を外すのを、一緒に渡せる。直した文章は、見直したことにならない。"""
        a, b = self.world.pc("alice"), self.world.pc("bob")
        a.write(evidence(), page())
        raws = ["/raw/2026/12/22/late-1.md", "/raw/2026/12/22/late-2.md"]
        head = '---\ntype: "Evidence"\ntitle: "t"\ngenerated: { by: "a/b", at: "2026-12-22T09:00:00Z", x-llm-wiki-user: "carol" }\nx-llm-wiki-kind: "command"\n---\nx\n'
        self.world.seed({**{"wiki" + raw: head for raw in raws}, "wiki/common/build/foo.md": self.world.read("common/build/foo").replace("x-llm-wiki-created", f"x-llm-wiki-unused: {json.dumps(raws)}\nx-llm-wiki-created")})
        stem, base = self.world.doc("common/build/foo").get("sources")[0]["id"], b.base("common/build/foo")
        b.write(page(base=base, body=f"**要点**: a。[^{stem}]\n\n- 足した。[^late-1]"), section("seen", "common/build/foo", base=base), args=("--maintain",))
        doc = self.world.doc("common/build/foo")
        self.assertEqual((len(doc.get("sources")), doc.get("x-llm-wiki-unused"), doc.get("x-llm-wiki-seen")), (2, None, None))
        self.assertIn("抜き取り", b.wiki("maintain"))

    def test_evidence_not_used_yet_follows_a_merge(self) -> None:
        a = self.world.pc("alice")
        a.write(evidence(), page("common/old", title="古い方の話", keywords="old"))
        a.write(evidence(), page("common/new", title="別の新しい方", keywords="new", different_from="common/old"))
        raw = "/raw/2026/12/22/later-1.md"
        self.world.seed({"wiki" + raw: "---\ntype: Evidence\ntitle: t\n---\nx\n", "wiki/common/old.md": self.world.read("common/old").replace("x-llm-wiki-created", f'x-llm-wiki-unused: ["{raw}"]\nx-llm-wiki-created')})
        self.assertState(a.approve(a.save(section("retire", "common/old", base=a.base("common/old"), to="common/new", to_base=a.base("common/new")))), "published")
        self.assertEqual(self.world.doc("common/new").get("x-llm-wiki-unused"), [raw])

    def test_evidence_that_was_rewritten(self) -> None:
        a = self.world.pc("alice")
        a.write(evidence(), page())
        path = next(f for f in self.world.files() if "/raw/" in f)
        self.world.seed({path: self.world.read(path).replace("LNK2019", "LNK2020")})
        self.assertIn("直接書き換えられたか消された", a.wiki("lint"))
        self.assertNotIn("AWS のアクセスキー", a.wiki("lint"))
        self.world.seed({path: self.world.read(path).replace("LNK2020", FAKE_KEY)})
        self.assertIn("AWS のアクセスキー", a.wiki("lint"))

    def test_lists_and_history(self) -> None:
        a = self.world.pc("alice")
        a.write(evidence(), page())
        a.write(evidence(), page("render/three", title="描画が毎回おそい", description="毎回作り直していた。", keywords="three", type="Trap"))
        self.assertIn("\n2 ページ\n", a.wiki("list"))
        for args, count in ((("--scope", "render"), 1), (("--type", "trap"), 1), (("--user", "ALICE"), 2), (("--user", "bob"), 0), (("--state", "stable"), 0), (("--state", "draft"), 2)):
            with self.subTest(args=args):
                self.assertRegex(a.wiki("list", *args), rf"(?m)^{count} ページ")
        got = a.wiki("history", "render/three")
        self.assertEqual(len(re.findall(r"^- ", got, re.MULTILINE)), 1)
        self.assertRegex(got, "(?m)alice: wiki: 新しく書く「描画が毎回おそい」$")
        self.assertRegex(a.wiki("history"), "(?m)alice: wiki: 新しく書く「描画が毎回おそい」 — render/three$")  # 題名だけでは開けないので、場所を添える


if __name__ == "__main__":
    unittest.main()
