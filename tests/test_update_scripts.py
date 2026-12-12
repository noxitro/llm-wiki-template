"""setup.py --update-scripts(テンプレートのスクリプトとフックを、導入先の vault に写す)のテスト。"""
from __future__ import annotations

import shutil
import unittest

from helpers import TEMPLATE, VaultCase, git

SKILL = "plugin/skills/wiki-ingest/SKILL.md"
MANIFEST = "plugin/.claude-plugin/plugin.json"


class UpdateScriptsTest(VaultCase):
    def setUp(self) -> None:
        super().setUp()
        # self.vault がテンプレート(写す元)。導入先は別に作り、vault 固有の決まりとスキルを導入先の好みに直しておく
        self.target = self.tmp / "llm-wiki"
        shutil.copytree(TEMPLATE, self.target)
        self.write("vault/AGENTS.md", self.read("vault/AGENTS.md", self.target) + "\n導入先で足した決まり\n", self.target)
        self.write(SKILL, self.read(SKILL, self.target) + "\n導入先で変えた手順\n", self.target)
        self.plugin_manifest(self.target, repository="https://example.invalid/llm-wiki.git")
        git(self.target, "init", "-q")
        git(self.target, "add", "-A")
        git(self.target, "commit", "-q", "-m", "schema: 導入先を作る")
        # テンプレートの側で、共通の規約とスクリプトを直したことにする
        self.write("plugin/scripts/wiki_search.py", self.read("plugin/scripts/wiki_search.py") + "\n# テンプレートで直した\n")
        self.write("plugin/scripts/new_tool.py", "print('new')\n")
        self.write("plugin/scripts/wiki_vault.py", self.read("plugin/scripts/wiki_vault.py") + "\n# テンプレートで直した\n")
        self.write("plugin/schema.md", self.read("plugin/schema.md") + "\nテンプレートで直した共通の規約\n")

    def test_copies_scripts_but_keeps_rules_and_skills(self):
        result = self.setup_script("--update-scripts", str(self.target))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("テンプレートで直した", self.read("plugin/scripts/wiki_search.py", self.target))
        self.assertIn("テンプレートで直した共通の規約", self.read("plugin/schema.md", self.target), "共通の規約も写す")
        self.assertTrue((self.target / "plugin" / "scripts" / "new_tool.py").is_file())
        self.assertIn("導入先で足した決まり", self.read("vault/AGENTS.md", self.target), "vault 固有の決まりは写さない")
        self.assertIn("導入先で変えた手順", self.read(SKILL, self.target))
        self.assertIn("テンプレートで直した", self.read("plugin/scripts/wiki_vault.py", self.target), "プラグインのスクリプトも写す")
        self.assertIn("llm-wiki.git", self.read(MANIFEST, self.target), "プラグインのマニフェストは導入先のもの")
        # コミットはしない(人が差分を確かめて PR で出す)
        status = git(self.target, "status", "--porcelain").stdout
        self.assertIn("plugin/scripts/wiki_search.py", status)
        self.assertIn("schema: ", result.stdout)
        self.assertClean(self.lint(root=self.target))

    def test_dry_run_writes_nothing(self):
        result = self.setup_script("--update-scripts", str(self.target), "--dry-run")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("wiki_search.py", result.stdout)
        self.assertEqual(git(self.target, "status", "--porcelain").stdout, "")

    def test_nothing_to_copy(self):
        self.setup_script("--update-scripts", str(self.target))
        git(self.target, "add", "-A")
        git(self.target, "commit", "-q", "-m", "schema: スクリプトを写した")
        result = self.setup_script("--update-scripts", str(self.target))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("変更なし", result.stdout)

    def test_refuses_uncommitted_script_changes(self):
        self.write("plugin/scripts/wiki_lint.py", self.read("plugin/scripts/wiki_lint.py", self.target) + "\n# 手元の変更\n", self.target)
        result = self.setup_script("--update-scripts", str(self.target))
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("コミットしていない変更", result.stderr)
        self.assertIn("手元の変更", self.read("plugin/scripts/wiki_lint.py", self.target))

    def test_keeps_and_reports_extra_scripts_and_workflow(self):
        self.write("plugin/scripts/local_tool.py", "print('local')\n", self.target)
        self.write(".github/workflows/wiki-lint.yml", "name: changed\n", self.target)
        git(self.target, "add", "-A")
        git(self.target, "commit", "-q", "-m", "schema: 導入先の道具")
        result = self.setup_script("--update-scripts", str(self.target))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue((self.target / "plugin" / "scripts" / "local_tool.py").is_file())
        self.assertIn("残した", result.stdout)
        self.assertIn("確かめる", result.stdout)
        self.assertEqual(self.read(".github/workflows/wiki-lint.yml", self.target), "name: changed\n")

    def test_refuses_personal_and_self(self):
        self.settings(self.target, role="personal")
        result = self.setup_script("--update-scripts", str(self.target))
        self.assertEqual(result.returncode, 1)
        self.assertIn("--personal", result.stderr)
        result = self.setup_script("--update-scripts", str(self.vault))
        self.assertEqual(result.returncode, 1)
        self.assertIn("この vault 自身", result.stderr)

    def test_refuses_non_vault(self):
        other = self.tmp / "other"
        other.mkdir()
        result = self.setup_script("--update-scripts", str(other))
        self.assertEqual(result.returncode, 1)
        self.assertIn("vault のリポジトリでない", result.stderr)


if __name__ == "__main__":
    unittest.main()
