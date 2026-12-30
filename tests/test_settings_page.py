"""設定の画面から頼まれること(settings.handle)。ブラウザ・canvas・pane が、同じものを使う。"""
from __future__ import annotations

import json
import shutil
import threading
import unittest
from unittest import mock

from helpers import Pc, Reply, WikiTest, evidence, git, page, swapped
import wiki_admin
from llm_wiki import manage, setup
from llm_wiki.browse import process
from llm_wiki.repo import Repo

class PageCase(WikiTest):
    """設定の画面から頼むことを、同じ形で頼む。"""

    def ask(self, pc: Pc, yes: bool = False, **asked: object) -> dict:
        text = self.refused(pc, yes, **asked)
        self.assertTrue(text.startswith("{"), text)
        return json.loads(text)

    def refused(self, pc: Pc, yes: bool = False, **asked: object) -> Reply:
        return pc.admin("settings", "--json", *(["--yes"] if yes else []), *(["--file", "-"] if asked else []), stdin=json.dumps(asked) if asked else None)

    def fresh(self) -> Pc:
        pc = self.world.pc("mio", scope=None)
        (pc.home / ".llm-wiki.json").unlink()
        return pc

    def empty(self) -> str:
        path = self.world.dir / "empty.git"
        git("init", "-q", "--bare", "-b", "main", str(path), cwd=self.world.dir)
        return path.as_uri()


class PageTest(PageCase):
    def test_from_nothing_to_a_project(self) -> None:
        """AI を使わずに、最初の設定から、プロジェクトで使うところまで済む。"""
        pc, url = self.fresh(), self.empty()
        self.assertFalse(self.ask(pc)["ready"])
        got = self.ask(pc, yes=True, do="register", wiki=url, user="mio")
        self.assertEqual((got["ready"], got["wikis"], got["empty"]), (True, [url], True))
        self.assertFalse(self.ask(pc, do="wiki", wiki=url)["started"])
        self.assertIn("最初の中身", self.refused(pc, do="project", folder=str(pc.project), wiki=url))
        self.assertEqual(self.ask(pc, yes=True, do="init", wiki=url, confirm_by="self")["scopes"], ["common"])
        self.assertEqual(self.ask(pc, yes=True, do="scope", wiki=url, name="tool", description="道具の知見")["scopes"], ["common", "tool"])
        self.assertIn("もうある", self.refused(pc, yes=True, do="scope", wiki=url, name="tool", description="別の説明"))
        asked = {"do": "project", "folder": str(pc.project), "wiki": url, "scope": "tool", "write": "propose"}
        shown = self.ask(pc, **asked)
        self.assertEqual((shown["exists"], len(shown["changed"])), (False, 1))
        self.assertFalse((pc.project / setup.PROJECT_FILE).exists(), "見せるだけでは、書かない")
        self.ask(pc, yes=True, **asked)
        self.assertEqual(json.loads((pc.project / setup.PROJECT_FILE).read_text(encoding="utf-8")), {"wiki": url, "scope": "tool", "write": "propose"})
        again = self.ask(pc, do="project", folder=str(pc.project))
        self.assertEqual((again["exists"], again["wiki"], again["scope"], again["write"]), (True, url, "tool", "propose"))
        # 選び直して、どちらも決めないことにできる
        self.ask(pc, yes=True, **{**asked, "scope": "", "write": ""})
        self.assertEqual(json.loads((pc.project / setup.PROJECT_FILE).read_text(encoding="utf-8")), {"wiki": url})

    def test_nothing_is_written_when_it_cannot_connect(self) -> None:
        pc = self.fresh()
        self.assertIn("つながらない", self.refused(pc, yes=True, do="register", wiki=(self.world.dir / "none.git").as_uri(), user="mio"))
        self.assertFalse((pc.home / ".llm-wiki.json").exists())
        with mock.patch.object(setup, "guess_user", return_value={}):
            self.assertIn("ユーザー名が分かりません", self.refused(pc, yes=True, do="register", wiki=self.world.url))
        self.assertFalse((pc.home / ".llm-wiki.json").exists())

    def test_adding_a_wiki_keeps_the_usual_one(self) -> None:
        pc, other = self.world.pc("mio"), self.empty()
        with mock.patch.object(setup, "guess_user", return_value={"user": "someone", "email": "someone@users.noreply.github.com"}):
            got = self.ask(pc, yes=True, do="register", wiki=other)
        self.assertEqual((got["wikis"], got["user"]), ([self.world.url, other], "mio"))

    def test_changes_need_a_press(self) -> None:
        pc = self.world.pc("mio")
        before = (self.world.commits(), (pc.home / ".llm-wiki.json").read_text(encoding="utf-8"))
        for asked in ({"do": "register", "wiki": self.empty()}, {"do": "scope", "wiki": self.world.url, "name": "x", "description": "x"}, {"do": "init", "wiki": self.world.url, "confirm_by": "self"}, {"do": "confirm", "wiki": self.world.url, "confirm_by": "self"}, {"do": "policy", "wiki": self.world.url, "name": "common", "text": "x"}, {"do": "icon", "put": True}, {"do": "history", "wiki": self.world.url, "mark": "x"}):
            with self.subTest(asked=asked):
                self.assertIn("押したときだけ", self.refused(pc, **asked))
        self.assertEqual((self.world.commits(), (pc.home / ".llm-wiki.json").read_text(encoding="utf-8")), before)

    def test_the_condition_must_be_chosen_first(self) -> None:
        pc, url = self.fresh(), self.empty()
        self.ask(pc, yes=True, do="register", wiki=url, user="mio")
        for bad in ({}, {"confirm_by": ""}, {"confirm_by": "nobody"}):
            self.assertIn("確定の条件を選んで", self.refused(pc, yes=True, do="init", wiki=url, **bad))
        self.assertEqual(git("for-each-ref", cwd=self.world.dir / "empty.git"), "", "選ぶまで、何も公開しない")
        got = self.ask(pc, yes=True, do="init", wiki=url, confirm_by="self")
        self.assertEqual((got["rules"]["confirm_by"], got["rules"]["policies"], got["rules"]["problems"]), ("self", {}, []))

    def test_the_condition_someone_else_chose_is_told(self) -> None:
        """まだ空だと見た後に、ほかの人が別の条件で始めていたら、「入れました」で終わらせない。同じ条件なら、できたのと同じ。"""
        pc, url = self.fresh(), self.empty()
        self.ask(pc, yes=True, do="register", wiki=url, user="mio")
        self.assertFalse(self.ask(pc, do="wiki", wiki=url)["started"])
        self.ask(pc, yes=True, do="init", wiki=url, confirm_by="other")
        got = self.assertState(self.refused(pc, yes=True, do="init", wiki=url, confirm_by="self"), "conflict")
        self.assertIn("今は「別の人が確かめたとき」", got)
        self.assertEqual(self.ask(pc, yes=True, do="init", wiki=url, confirm_by="other")["rules"]["confirm_by"], "other")

    def test_the_condition_and_the_policy_are_changed(self) -> None:
        pc, url = self.world.pc("mio"), self.world.url
        seen = self.ask(pc, do="wiki", wiki=url)["rules"]
        self.assertEqual((seen["confirm_by"], seen["min_verifications"], seen["policies"], seen["marks"]), ("other", 1, {}, {}))
        got = self.ask(pc, yes=True, do="confirm", wiki=url, confirm_by="self", min_verifications=2, mark="")["rules"]
        self.assertEqual((got["confirm_by"], got["min_verifications"]), ("self", 2))
        self.assertEqual(json.loads(self.world.rule("wiki.config.json")), {"confirm_by": "self", "min_verifications": 2})
        text = "# render\n\n- 書かない: 見積もり"
        got = self.ask(pc, yes=True, do="policy", wiki=url, name="render", text=text, mark="")["rules"]
        self.assertEqual((got["policies"], self.world.rule("rules/render.md")), ({"render": text}, text + "\n"))
        # 見た後に、ほかの人が変えていたら、上書きしない
        self.world.rules({"rules/render.md": "- ほかの人の文章\n", "wiki.config.json": "{}"})
        for asked in ({"do": "policy", "name": "render", "text": "x", "mark": got["marks"]["rules/render.md"]}, {"do": "confirm", "confirm_by": "other", "mark": got["marks"]["wiki.config.json"]}):
            self.assertState(self.refused(pc, yes=True, wiki=url, **asked), "conflict")
        self.assertEqual((self.world.rule("rules/render.md"), self.world.rule("wiki.config.json")), ("- ほかの人の文章\n", "{}"))
        # 空にすると、消える
        mark = self.ask(pc, do="wiki", wiki=url)["rules"]["marks"]["rules/render.md"]
        self.assertEqual(self.ask(pc, yes=True, do="policy", wiki=url, name="render", text=" \n", mark=mark)["rules"]["policies"], {})
        self.assertIsNone(self.world.rule("rules/render.md"))
        for bad in ({"name": "../x", "text": "x"}, {"name": "none", "text": "x"}, {"name": "common", "text": 5}, {"name": "common", "text": "a\u202eb"}):
            with self.subTest(bad):
                self.assertState(self.refused(pc, yes=True, do="policy", wiki=url, **bad), "errors")

    def test_rules_that_cannot_be_read_are_not_shown_as_none(self) -> None:
        pc = self.world.pc("mio")
        self.world.rules({"wiki.config.json": '{"confirm_by": "self"}'})
        with self.world.out_of_reach(git("rev-parse", "rules:wiki.config.json", cwd=self.world.remote)):
            got = self.ask(pc, do="wiki", wiki=self.world.url)
        self.assertIsNone(got["rules"])
        self.assertIn("確かめられない", got["problem"])

    def test_what_is_not_published_is_told(self) -> None:
        """押し直しただけで、公開できたように見せない。"""
        pc, url = self.fresh(), self.empty()
        self.ask(pc, yes=True, do="register", wiki=url, user="mio")
        with mock.patch.object(Repo, "push", return_value="error: 403"):
            self.assertIn("まだ公開できていない", self.refused(pc, yes=True, do="init", wiki=url, confirm_by="self"))
            self.assertTrue(self.ask(pc, do="wiki", wiki=url)["waiting"])
            self.assertRegex(self.refused(pc, yes=True, do="init", wiki=url, confirm_by="self"), "まだ公開できていない.*確定の条件は、公開できた後に、もう一度選ぶ")
            self.assertTrue(self.ask(pc, do="wiki", wiki=url)["waiting"])
        self.ask(pc, yes=True, do="scope", wiki=url, name="tool", description="道具")
        self.assertFalse(self.ask(pc, do="wiki", wiki=url)["waiting"])

    def test_the_condition_after_the_first_contents_waited(self) -> None:
        """最初の中身を公開できずに手元にあるとき。条件を選ぶと、まずそれを出す。出せないうちは、そう伝える。"""
        a, url = self.fresh(), self.empty()
        self.ask(a, yes=True, do="register", wiki=url, user="mio")
        remote = self.world.dir / "empty.git"
        git("config", "receive.hideRefs", "refs/heads/main", cwd=remote)
        self.refused(a, yes=True, do="init", wiki=url, confirm_by="self")
        for asked in ({"do": "confirm", "confirm_by": "self", "mark": ""}, {"do": "policy", "name": "common", "text": "- 方針", "mark": ""}):
            self.assertIn("最初の中身を、まだ公開できていない", self.refused(a, wiki=url, yes=True, **asked))
        git("config", "receive.hideRefs", "refs/none", cwd=remote)
        got = self.ask(a, yes=True, do="confirm", wiki=url, confirm_by="self", mark="")
        self.assertEqual((got["waiting"], got["rules"]["confirm_by"]), (False, "self"))

    def test_a_project_of_another_wiki_is_pointed_out(self) -> None:
        pc = self.world.pc("mio")
        theirs = "https://example.com/team/wiki.git"
        (pc.project / setup.PROJECT_FILE).write_text(json.dumps({"wiki": theirs, "scope": "render"}), encoding="utf-8")
        got = self.ask(pc, do="project", folder=str(pc.project))
        self.assertEqual((got["foreign"], got["wiki"]), (True, theirs))
        shown = self.ask(pc, do="project", folder=str(pc.project), wiki=self.world.url)
        self.assertIn(f"{theirs} から {self.world.url} に替わる", shown["changed"][0])

    def test_wide_spaces_can_be_typed(self) -> None:
        pc = self.world.pc("mio")
        self.assertIn("tool", self.ask(pc, yes=True, do="scope", wiki=self.world.url, name="tool", description="道具\u3000の知見")["scopes"])
        folder = pc.project / "全角\u3000の名前"
        folder.mkdir()
        self.assertEqual(self.ask(pc, do="project", folder=str(folder))["folder"], str(folder.resolve()))
        for bad in ("a\nb", "a\u202eb", "a\x1bb"):
            self.assertIn("scope の説明", self.refused(pc, yes=True, do="scope", wiki=self.world.url, name="x", description=bad))

    def test_a_server_that_cannot_connect_says_so(self) -> None:
        """環境を直して開き直したときに、入れ替わるように。"""
        pc, cut = self.world.pc("mio"), threading.Event()
        change = process._changing(cut)
        with swapped(LLM_WIKI_HOME=str(pc.home)):
            with self.assertRaises(manage.Unreachable):
                change({"do": "register", "wiki": (self.world.dir / "none.git").as_uri(), "user": "mio", "yes": True})
            self.assertTrue(cut.is_set())
            change({"do": "wiki", "wiki": self.world.url})
            self.assertFalse(cut.is_set())

    def test_looking_does_not_publish(self) -> None:
        """画面を開いただけで、ためてある書き込みを送り出さない。"""
        pc = self.world.pc("mio", submit="manual")
        self.assertState(pc.approve(pc.save(evidence(), page())), "queued")
        before = self.world.commits()
        self.ask(pc, do="wiki", wiki=self.world.url)
        self.ask(pc, do="project", folder=str(pc.project))
        self.assertEqual((self.world.commits(), len(pc.outbox())), (before, 1))


class WarningTest(PageCase):
    """人に知らせてから決めてもらうこと。"""

    def test_only_what_is_registered(self) -> None:
        pc = self.world.pc("mio")
        for do in ("wiki", "init", "scope", "confirm", "policy", "history"):
            with self.subTest(do=do):
                self.assertIn("登録していない wiki", self.refused(pc, yes=True, do=do, wiki="https://example.com/other/wiki.git"))
        self.assertIn("分からない", self.refused(pc, yes=True, do="purge", wiki=self.world.url))
        self.assertIn("外すものが無い", self.refused(pc, yes=True, do="remove", wiki="https://example.com/other/wiki.git"))

    def test_a_wiki_anyone_can_read_is_told(self) -> None:
        pc, url = self.world.pc("mio"), self.world.url
        for answer, told in ((True, True), (False, False), (None, False)):
            with self.subTest(answer), mock.patch.object(manage, "open_to_all", return_value=answer), mock.patch.object(wiki_admin, "open_to_all", return_value=answer):
                self.assertEqual(bool(self.ask(pc, do="wiki", wiki=url)["public"]), told)
                self.assertEqual("だれにでも見えます" in pc.admin("setup-user", "--user", "mio", "--email", "mio@users.noreply.github.com", "--wiki", url), told)
        with mock.patch.object(manage, "open_to_all", side_effect=AssertionError("つながらないのに確かめた")), mock.patch.object(Repo, "sync", return_value="つながらない"):
            self.assertEqual(self.ask(pc, do="wiki", wiki=url)["public"], "")

    def test_a_project_anyone_can_read_is_told_before_writing(self) -> None:
        pc, url, theirs = self.world.pc("mio", scope=None), self.world.url, "https://example.com/someone/tool.git"
        asked = {"do": "project", "folder": str(pc.project), "wiki": url}

        def told(project: bool | None, wiki: bool | None) -> bool:
            with mock.patch.object(manage, "open_to_all", side_effect=lambda place: project if place == theirs else wiki):
                shown = bool(self.ask(pc, **asked)["exposed"])
                self.assertEqual("注意: このプロジェクトは" in pc.admin("setup-project"), shown)
                return shown
        shutil.rmtree(pc.project / ".git")
        self.assertFalse(told(True, False), "git のフォルダでなければ、分からない")
        git("init", "-q", str(pc.project), cwd=pc.project)
        self.assertFalse(told(True, False), "origin が無い")
        git("remote", "add", "origin", theirs, cwd=pc.project)
        self.assertEqual([told(*both) for both in ((True, False), (True, True), (True, None), (False, False), (None, False))], [True, False, False, False, False])
        with mock.patch.object(manage, "open_to_all", side_effect=AssertionError("書くときにも確かめた")):
            self.assertEqual(json.loads(pc.screen(**asked))["exposed"], "")

    def test_old_guides_are_taken_away(self) -> None:
        pc = self.world.pc("mio")
        self.ask(pc, yes=True, everywhere=True)
        guides, person = [pc.home / ".claude/rules/llm-wiki.md", pc.home / ".copilot/instructions/llm-wiki.instructions.md"], pc.home / ".llm-wiki.json"
        self.assertEqual((self.ask(pc)["old_guides"], [g.exists() for g in guides]), ([], [False, False]))
        for guide in guides:
            guide.parent.mkdir(parents=True)
            guide.write_text("前の版の文", encoding="utf-8")
        person.write_text(json.dumps({**json.loads(person.read_text(encoding="utf-8")), "guides": {str(g): setup._hash("前の版の文") for g in guides}}), encoding="utf-8")
        self.assertEqual(self.ask(pc)["old_guides"], list(map(str, guides)))
        self.assertIn("案内のファイルが残っている", pc.admin("settings"))
        guides[1].write_text("自分で直した文", encoding="utf-8")
        self.assertEqual(self.ask(pc)["old_guides"], [str(guides[0])], "人が直したものは、消すと言わない")
        self.assertEqual(self.ask(pc, yes=True, everywhere=True)["old_guides"], [])
        self.assertEqual((guides[0].exists(), guides[1].read_text(encoding="utf-8")), (False, "自分で直した文"))

    def test_old_guides_of_a_project_are_shown_at_once(self) -> None:
        pc = self.world.pc("mio", scope=None)
        asked = {"do": "project", "folder": str(pc.project)}
        self.ask(pc, yes=True, **asked, wiki=self.world.url, scope="render")
        self.assertEqual(self.ask(pc, **asked)["changed"], [])
        guide, mine = pc.project / setup.CLAUDE_GUIDE, pc.project / setup.COPILOT_GUIDE
        for file, text in ((guide, "# LLM Wiki\n\n前の版の文"), (mine, "同じ名前の、別のもの")):
            file.parent.mkdir(parents=True)
            file.write_text(text, encoding="utf-8")
        with mock.patch.object(Repo, "sync", side_effect=AssertionError("通信した")):
            changed = self.ask(pc, **asked)["changed"]
        self.assertEqual(([c.split(":")[0] for c in changed], guide.exists()), ([setup.CLAUDE_GUIDE], True))
        self.ask(pc, yes=True, **asked, wiki=self.world.url, scope="render")
        self.assertEqual((guide.exists(), mine.exists()), (False, True))

    def test_the_same_wiki_written_another_way_is_left(self) -> None:
        """https で登録した人と ssh で登録した人が、プロジェクトのファイルを書き換え合わない。"""
        pc = self.world.pc("mio", scope=None)
        other = self.world.url.removesuffix(".git")
        file = pc.project / setup.PROJECT_FILE
        file.write_text(json.dumps({"wiki": other}), encoding="utf-8")
        asked = {"do": "project", "folder": str(pc.project)}
        self.assertNotIn(setup.PROJECT_FILE, "".join(self.ask(pc, **asked)["changed"]))
        self.ask(pc, yes=True, **asked, wiki=self.world.url, scope="render")
        self.assertEqual(json.loads(file.read_text(encoding="utf-8")), {"wiki": other, "scope": "render"})

    def test_strange_folders(self) -> None:
        pc = self.world.pc("mio")
        for folder, why in (("", "絶対パス"), ("tool", "絶対パス"), (5, "絶対パス"), (str(pc.home / "none"), "ありません"), (str(pc.home), "ホームのフォルダ")):
            with self.subTest(folder=folder):
                self.assertIn(why, self.refused(pc, yes=True, do="project", folder=folder, wiki=self.world.url))


if __name__ == "__main__":
    unittest.main()
