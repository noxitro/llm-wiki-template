"""設定の画面から頼まれること(settings.handle)。ブラウザ・canvas・pane が、同じものを使う。"""
from __future__ import annotations

import json
import threading
import unittest
from unittest import mock

from helpers import Pc, Reply, WikiTest, evidence, git, page, swapped
from llm_wiki import manage, setup
from llm_wiki.browse import process
from llm_wiki.repo import Repo

RULES = "# 決まり\n\n先に render を見る\n"


class PageTest(WikiTest):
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

    def test_from_nothing_to_a_project(self) -> None:
        """AI を使わずに、最初の設定から、プロジェクトで使うところまで済む。"""
        pc, url = self.fresh(), self.empty()
        self.assertFalse(self.ask(pc)["ready"])
        got = self.ask(pc, yes=True, do="register", wiki=url, user="mio")
        self.assertEqual((got["ready"], got["wikis"], got["empty"]), (True, [url], True))
        self.assertFalse(self.ask(pc, do="wiki", wiki=url)["started"])
        self.assertIn("最初の中身", self.refused(pc, do="project", folder=str(pc.project), wiki=url))
        self.assertEqual(self.ask(pc, yes=True, do="init", wiki=url)["scopes"], ["common"])
        self.assertEqual(self.ask(pc, yes=True, do="scope", wiki=url, name="tool", description="道具の知見")["scopes"], ["common", "tool"])
        self.assertIn("もうある", self.refused(pc, yes=True, do="scope", wiki=url, name="tool", description="別の説明"))
        asked = {"do": "project", "folder": str(pc.project), "wiki": url, "scope": "tool", "write": "propose"}
        shown = self.ask(pc, **asked)
        self.assertEqual((shown["exists"], len(shown["changed"])), (False, 3))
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
        for asked in ({"do": "register", "wiki": self.empty()}, {"do": "scope", "wiki": self.world.url, "name": "x", "description": "x"}, {"do": "init", "wiki": self.world.url}, {"do": "accept", "wiki": self.world.url, "mark": ""}, {"do": "icon", "put": True}):
            with self.subTest(asked=asked):
                self.assertIn("押したときだけ", self.refused(pc, **asked))
        self.assertEqual((self.world.commits(), (pc.home / ".llm-wiki.json").read_text(encoding="utf-8")), before)

    def test_rules_are_accepted_as_shown(self) -> None:
        pc = self.world.pc("mio")
        self.world.seed({"wiki.rules.md": RULES})
        seen = self.ask(pc, do="wiki", wiki=self.world.url)
        self.assertIn("先に render を見る", seen["words"])
        self.assertFalse(seen["accepted"])
        self.world.seed({"wiki.rules.md": RULES + "\n足した決まり\n"})
        self.assertIn("変わっています", self.refused(pc, yes=True, do="accept", wiki=self.world.url, mark=seen["mark"]))
        after = self.ask(pc, do="wiki", wiki=self.world.url)
        self.assertFalse(after["accepted"])
        self.assertTrue(self.ask(pc, yes=True, do="accept", wiki=self.world.url, mark=after["mark"])["accepted"])

    def test_what_is_not_published_is_told(self) -> None:
        """押し直しただけで、公開できたように見せない。"""
        pc, url = self.fresh(), self.empty()
        self.ask(pc, yes=True, do="register", wiki=url, user="mio")
        with mock.patch.object(Repo, "push", return_value="error: 403"):
            self.assertIn("まだ公開できていない", self.refused(pc, yes=True, do="init", wiki=url))
            self.assertTrue(self.ask(pc, do="wiki", wiki=url)["waiting"])
            again = self.ask(pc, yes=True, do="init", wiki=url)
            self.assertTrue(again["waiting"])
        self.ask(pc, yes=True, do="scope", wiki=url, name="tool", description="道具")
        self.assertFalse(self.ask(pc, do="wiki", wiki=url)["waiting"])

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

    def test_only_what_is_registered(self) -> None:
        pc = self.world.pc("mio")
        for do in ("wiki", "init", "scope", "accept"):
            with self.subTest(do=do):
                self.assertIn("登録していない wiki", self.refused(pc, yes=True, do=do, wiki="https://example.com/other/wiki.git"))
        self.assertIn("分からない", self.refused(pc, yes=True, do="purge", wiki=self.world.url))

    def test_strange_folders(self) -> None:
        pc = self.world.pc("mio")
        for folder, why in (("", "絶対パス"), ("tool", "絶対パス"), (5, "絶対パス"), (str(pc.home / "none"), "ありません"), (str(pc.home), "ホームのフォルダ")):
            with self.subTest(folder=folder):
                self.assertIn(why, self.refused(pc, yes=True, do="project", folder=folder, wiki=self.world.url))


if __name__ == "__main__":
    unittest.main()
