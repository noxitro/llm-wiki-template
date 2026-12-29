"""新しいページの書き方(自動・提案・頼んだときだけ)、PC 全体での利用、フォルダごとの設定。"""
from __future__ import annotations

import json
import time
import unittest

from helpers import WikiTest, World, evidence, page, section
from llm_wiki import common

TWO = (evidence("two"), page("common/two", title="影がちらつく", keywords="shadow", body="**要点**: 影。[^two]"))


class WriteTest(WikiTest):
    def setUp(self) -> None:
        super().setUp()
        self.a = self.world.pc("alice")
        self.setting(write="propose")

    def setting(self, pc=None, **values: object) -> None:
        path = (pc or self.a).home / ".llm-wiki.json"
        path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), **values}), encoding="utf-8")

    def test_new_pages_are_chosen_first(self) -> None:
        reply = self.assertState(self.a.save(evidence(), page(), *TWO), "ask")
        for text in ("これらの知見を wiki に新しく書きますか?", "foo のリンクが止まる — foo には", "影がちらつく", f"--id {reply.id} --pick", "--later"):
            self.assertIn(text, reply)
        self.assertEqual(self.world.files().count("wiki/common/two.md"), 0)
        picked = self.assertState(self.a.wiki("save", "--id", reply.id, "--pick", "common/two", stdin=""), "review")
        self.assertState(self.a.approve(picked), "published")
        self.assertIn("wiki/common/two.md", self.world.files())
        self.assertNotIn("wiki/common/build/foo.md", self.world.files())
        self.assertFalse([f for f in self.world.files() if "/log-" in f])  # 選ばれなかった分の根拠も出さない

    def test_a_fix_after_the_choice_does_not_ask_again(self) -> None:
        reply = self.a.save(evidence(), page())
        self.assertState(self.a.wiki("save", "--id", reply.id, "--pick", "common/build/foo", stdin=""), "review")
        self.assertState(self.a.save(page(description="直した説明。", body=None), draft=reply.id), "review")

    def test_nothing_chosen(self) -> None:
        reply = self.a.save(evidence(), page())
        self.assertIn("書かないことになった", self.assertState(self.a.wiki("save", "--id", reply.id, "--pick", stdin=""), "published"))
        self.assertState(self.a.save_again(reply.id), "errors")  # もう無い
        self.assertState(self.a.wiki("save", "--id", self.a.save(evidence(), page()).id, "--pick", "common/none", stdin=""), "errors")

    def test_changes_to_a_page_are_not_asked(self) -> None:
        self.a.approve(self.a.save(evidence(), page(), args=("--asked",)))  # 頼まれて書くなら聞かない
        base = self.a.base("common/build/foo")
        self.assertState(self.a.save(page(base=base, description="直した。", body=None)), "review")
        # 新しいページと一緒なら聞く。選ばれなければ、直しだけを進める
        reply = self.assertState(self.a.save(page(base=base, description="直した。", body=None), *TWO), "ask")
        self.assertState(self.a.approve(self.a.wiki("save", "--id", reply.id, "--pick", stdin="")), "published")
        self.assertIn("直した。", self.world.read("common/build/foo"))
        self.assertNotIn("wiki/common/two.md", self.world.files())

    def test_what_nobody_could_answer_is_kept_for_a_while(self) -> None:
        reply = self.a.save(evidence(), page())
        self.assertState(self.a.wiki("save", "--id", reply.id, "--later", stdin=""), "later")
        self.assertNotIn("まだ人に選んでもらっていない", self.a.wiki("search", "zzz"))  # いま残した本人には、すぐには言わない
        path = next((self.a.repo.dir / "drafts").glob("*.json"))

        def age(seconds: float) -> None:
            path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), "updated": time.time() - seconds}), encoding="utf-8")
        age(3600)
        self.assertIn(f"- {reply.id}: common/build/foo", self.a.wiki("search", "zzz"))
        self.assertState(self.a.save_again(reply.id), "ask")
        age(13 * 86400)
        self.assertIn(reply.id, self.a.wiki("search", "zzz"))
        age(15 * 86400)
        self.assertNotIn(reply.id, self.a.wiki("search", "zzz"))
        self.assertFalse(path.exists())

    def test_reviewing_the_whole_wiki_does_not_ask(self) -> None:
        self.assertState(self.a.save(evidence(), page(), maintain=True), "review")

    def test_only_when_asked(self) -> None:
        self.setting(write="ask")
        for reply in (self.a.wiki("guide", "ingest"), self.a.save(evidence(), page())):
            self.assertState(reply, "off")
        self.assertEqual(self.a.code, 0)
        self.assertIn("今の wiki", self.a.wiki("guide", "ingest", "--asked"))
        self.assertState(self.a.save(evidence(), page(), args=("--asked",)), "review")
        self.assertNotIn("state: off", self.a.wiki("search", "zzz"))  # 探すのは止めない

    def test_the_project_comes_before_the_person(self) -> None:
        self.a.project.joinpath(".llm-wiki.json").write_text(json.dumps({"wiki": self.world.url, "write": "auto"}), encoding="utf-8")
        self.assertState(self.a.save(evidence(), page()), "review")
        self.setting(folders=[{"path": str(self.a.project), "write": "ask"}])
        self.assertState(self.a.save(evidence(), page()), "off")


class FolderTest(WikiTest):
    def setUp(self) -> None:
        super().setUp()
        self.other = World()
        self.addCleanup(self.other.close)
        self.other.start()
        self.a = self.world.pc("alice")

    def add(self, *args: str) -> str:
        return self.a.admin("settings", *args, "--yes")

    def test_a_folder_uses_its_own_wiki(self) -> None:
        self.assertIn("登録していない wiki は選べない", self.add("--folder", str(self.a.project), "--wiki", self.other.url))
        self.a.admin("setup-user", "--user", "alice", "--email", "alice@users.noreply.github.com", "--wiki", self.other.url, "--yes")
        self.assertIn("変えた", self.add("--folder", str(self.a.project.parent), "--off"))
        self.assertState(self.a.wiki("search", "x"), "off")
        self.assertIn("当たり", self.a.wiki("search", "x", "--asked"))
        # いちばん深いフォルダの設定が効く。プロジェクトの設定(scope も)より先
        self.add("--folder", str(self.a.project), "--wiki", self.other.url)
        self.a.write(evidence(), page())
        self.assertIn("wiki/common/build/foo.md", self.other.files())
        self.assertNotIn("wiki/common/build/foo.md", self.world.files())
        self.assertState(self.a.save(evidence(), page("render/x", title="別の話", keywords="q")), "errors")
        # 1 回だけ、別の方を使う
        name = self.world.url.rstrip("/").replace("\\", "/").rsplit("/", 1)[-1].removesuffix(".git")
        if name != self.other.url.rstrip("/").replace("\\", "/").rsplit("/", 1)[-1].removesuffix(".git"):
            self.assertIn("当たり 0", self.a.wiki("search", "foo", "--wiki", name))
        reply = self.a.wiki("search", "foo", "--wiki", self.world.url)
        self.assertNotIn("common/build/foo", reply)
        self.assertIn("`--wiki", reply)
        self.assertIn(self.other.url, self.a.admin("wiki-config"))  # 管理の操作も、同じ wiki に対して行う
        self.add("--folder", str(self.a.project), "--forget")
        self.assertState(self.a.wiki("search", "x"), "off")

    def test_settings_are_checked(self) -> None:
        path = self.world.dir / "s.json"
        for bad in ({"write": "x"}, {"unknown": 1}, {"everywhere": "yes"}, {"wikis": []}, {"folders": [{"path": "relative"}]}, {"folders": [{"path": str(self.world.dir), "write": "x"}]},
                    {"folders": [{"path": str(self.world.dir)}] * 2}, [1]):
            path.write_text(json.dumps(bad), encoding="utf-8")
            with self.subTest(bad):
                self.assertState(self.add("--file", str(path)), "errors")
        now = json.loads(self.a.admin("settings", "--json"))
        self.assertEqual((now["write"], now["everywhere"], now["wikis"]), ("auto", False, [self.world.url]))
        self.assertIn("変わる所", self.add("--write", "propose", "--mark", now["mark"]))
        self.assertState(self.add("--write", "ask", "--mark", now["mark"]), "conflict")  # 見せたときから変わっている
        self.assertIn("まだ何も変えていない", self.a.admin("settings", "--write", "ask"))
        self.assertEqual(json.loads(self.a.admin("settings", "--json"))["write"], "propose")


class EverywhereTest(WikiTest):
    def test_guides_for_the_whole_pc(self) -> None:
        a = self.world.pc("alice")
        a.project.joinpath(".llm-wiki.json").unlink()
        claude, copilot = a.home / ".claude/rules/llm-wiki.md", a.home / ".copilot/instructions/llm-wiki.instructions.md"
        self.assertIn(str(claude), a.admin("settings", "--everywhere", "on"))
        self.assertFalse(claude.exists())
        a.admin("settings", "--everywhere", "on", "--yes")
        self.assertIn("`llm-wiki:wiki-query`", claude.read_text(encoding="utf-8"))
        self.assertTrue(copilot.read_text(encoding="utf-8").startswith('---\napplyTo: "**"\n---\n'))
        self.assertIn("PC 全体", a.wiki("status"))
        a.write(evidence(), page())  # scope を決めていなくても、common に書ける
        a.admin("settings", "--everywhere", "off", "--yes")
        self.assertFalse(claude.exists() or copilot.exists())

    def test_a_project_without_a_scope(self) -> None:
        a = self.world.pc("alice")
        self.assertIn("決めない", a.admin("setup-project", "--write", "ask", "--yes"))
        self.assertEqual(json.loads(a.project.joinpath(".llm-wiki.json").read_text(encoding="utf-8")), {"wiki": self.world.url, "write": "ask"})
        guide = a.project.joinpath(".claude/rules/llm-wiki.md").read_text(encoding="utf-8")
        self.assertIn("LLM Wiki を使う。", guide)
        self.assertNotIn("scope", guide)


class PersonFileTest(unittest.TestCase):
    def test_defaults(self) -> None:
        self.assertEqual(common.load_config()["candidate_days"], 14)


if __name__ == "__main__":
    unittest.main()
