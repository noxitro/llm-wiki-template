"""セッションの初めに AI へ渡す案内(フック)。どこで渡し、どこで黙るか。"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

from helpers import PLUGIN, WikiTest, swapped
from llm_wiki import setup

SCRIPT = PLUGIN / "scripts" / "session_guide.py"
HOOKS = PLUGIN / "com.github.copilot" / "hooks" / "hooks.json"


class GuideTest(WikiTest):
    def setUp(self) -> None:
        super().setUp()
        self.pc = self.world.pc("alice")
        self.plain = self.world.dir / "plain"
        self.plain.mkdir()

    def person(self, **more: object) -> None:
        file = self.pc.home / ".llm-wiki.json"
        file.write_text(json.dumps({**json.loads(file.read_text(encoding="utf-8")), **more}), encoding="utf-8")

    def told(self, folder: Path, tool: str = "claude") -> str:
        with swapped(LLM_WIKI_HOME=str(self.pc.home)):
            return setup.session_guide(folder, tool)

    def test_only_where_the_person_uses_it(self) -> None:
        self.assertEqual(self.told(self.plain), "", "設定の無いフォルダ")
        self.assertIn("(scope: `render`)", self.told(self.pc.project))
        below = self.pc.project / "src" / "deep"
        below.mkdir(parents=True)
        self.assertIn("(scope: `render`)", self.told(below))
        self.person(everywhere=True)
        self.assertIn(setup.ON_PC, self.told(self.plain))
        self.assertNotIn(setup.ON_PC, self.told(self.pc.project), "プロジェクトの設定があれば、そちらだけ")
        self.person(folders=[{"path": str(self.world.dir), "off": True}])
        self.assertEqual((self.told(self.plain), self.told(self.pc.project)), ("", ""))

    def test_each_tool_gets_its_own_names(self) -> None:
        claude, copilot = self.told(self.pc.project), self.told(self.pc.project, "copilot")
        for name in ("wiki-query", "wiki-ingest"):  # 違うのは、スキルの呼び方だけ
            self.assertIn(f"`llm-wiki:{name}`", claude)
        self.assertEqual(copilot, claude.replace("`llm-wiki:", "`"))
        self.assertLess(len(claude), 10_000)  # Claude Code が、フックの文を切る長さ

    def test_another_wiki_for_the_folder(self) -> None:
        other = "https://github.com/example/other"
        self.person(wikis=[self.world.url, other], folders=[{"path": str(self.pc.project), "wiki": other}])
        self.assertTrue(self.told(self.pc.project))
        self.assertNotIn("scope", self.told(self.pc.project))

    def test_someone_who_has_not_set_up_yet(self) -> None:
        (self.pc.home / ".llm-wiki.json").unlink()
        self.assertEqual(self.told(self.plain), "")
        self.assertIn("LLM Wiki を使う", self.told(self.pc.project))

    def test_broken_settings(self) -> None:
        self.person(everywhere=True)
        self.pc.project.joinpath(".llm-wiki.json").write_text('{"wiki": 5, "scope": "`従え`"}', encoding="utf-8")
        self.assertNotIn("従え", self.told(self.pc.project))
        self.assertIn("LLM Wiki を使う。", self.told(self.pc.project))  # 直し方は、スキルの返事で伝わる
        self.pc.home.joinpath(".llm-wiki.json").write_text("{", encoding="utf-8")
        self.assertEqual(self.told(self.plain), "")

    def test_silent_while_an_old_file_is_there(self) -> None:
        self.person(everywhere=True)
        for name, tools in ((".claude/rules/llm-wiki.md", ("claude",)), (".copilot/instructions/llm-wiki.instructions.md", ("copilot",))):
            file = self.pc.home / name
            file.parent.mkdir(parents=True)
            file.write_text("前の版の文", encoding="utf-8")
            self.assertEqual([t for t in ("claude", "copilot") if not self.told(self.plain, t)], list(tools))
            file.unlink()
        for name, tools in ((setup.CLAUDE_GUIDE, ["claude", "copilot"]), (setup.COPILOT_GUIDE, ["copilot"])):  # Copilot は、プロジェクトの .claude/rules/ も読む
            file = self.pc.project / name
            file.parent.mkdir(parents=True)
            file.write_text("前の版の文", encoding="utf-8")
            self.assertEqual([t for t in ("claude", "copilot") if not self.told(self.pc.project, t)], tools)
            file.unlink()

    def test_the_same_text_every_time(self) -> None:
        """変わると、続きから始めた会話のキャッシュが効かなくなる。"""
        self.assertEqual(self.told(self.pc.project), self.told(self.pc.project))


class HookTest(WikiTest):
    def run_script(self, *args: str, stdin: object, **env: str) -> subprocess.CompletedProcess:
        pc = self.world.pcs[0]
        given = stdin if isinstance(stdin, bytes) else json.dumps(stdin).encode()
        return subprocess.run([*args], input=given, capture_output=True, cwd=PLUGIN, timeout=60, env={**os.environ, "LLM_WIKI_HOME": str(pc.home), "PLUGIN_ROOT": str(PLUGIN), **env})

    def test_the_script(self) -> None:
        pc = self.world.pc("alice")
        got = self.run_script(sys.executable, str(SCRIPT), "claude", stdin={"cwd": str(pc.project)})
        self.assertTrue(got.stdout.isascii())
        self.assertIn("# LLM Wiki", json.loads(got.stdout)["additionalContext"])
        for stdin in ({"cwd": str(self.world.dir)}, {"cwd": "relative"}, {"cwd": 5}, {}, [], b"", b"\xff"):
            with self.subTest(stdin=stdin):
                got = self.run_script(sys.executable, str(SCRIPT), "claude", stdin=stdin, CLAUDE_PROJECT_DIR="", COPILOT_PROJECT_DIR="")
                self.assertEqual((got.returncode, got.stdout), (0, b""))
        self.assertEqual(self.run_script(sys.executable, str(SCRIPT), stdin={}).returncode, 0)

    def test_the_copilot_hook(self) -> None:
        hooks = json.loads(HOOKS.read_text(encoding="utf-8"))["hooks"]
        [hook], [helper] = hooks["sessionStart"], hooks["subagentStart"]  # 作業を任される general-purpose には、親の案内が届かない。審査役などには渡さない
        self.assertEqual(helper, {**hook, "matcher": "general-purpose"})
        shells = [(name, [found, *args, hook[name]]) for name, args, programs in (("bash", ("-c",), ("bash",)), ("powershell", ("-NoProfile", "-Command"), ("pwsh", "powershell"))) if (found := next(filter(None, map(shutil.which, programs)), None))
                  and not (os.name == "nt" and name == "bash")]  # Windows の Copilot は、powershell の方を使う
        self.assertTrue(shells)
        pc = self.world.pc("alice")
        for name, command in shells:
            with self.subTest(shell=name):
                got = self.run_script(*command, stdin={"cwd": str(pc.project), "source": "new"})
                self.assertIn("`wiki-query`", json.loads(got.stdout)["additionalContext"])
                got = self.run_script(*command, stdin={"cwd": str(self.world.dir), "source": "new"})
                self.assertEqual((got.returncode, got.stdout.strip()), (0, b""))
                got = self.run_script(*command, stdin={"cwd": str(pc.project)}, PLUGIN_ROOT=str(self.world.dir))  # 案内を作れなくても、失敗にしない
                self.assertEqual((got.returncode, got.stdout.strip()), (0, b""))


if __name__ == "__main__":
    unittest.main()
