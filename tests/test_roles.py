"""global / personal の vault、scope、昇格の条件のテスト。"""
from __future__ import annotations

import json
import unittest

from helpers import PAGE, RAW, VaultCase, git, repo_rel

SCOPES = {"project": {"unity": "Unity を使うプロジェクト", "ue5": "UE5 を使うプロジェクト"},
          "role": {"ta": "テクニカルアーティスト", "tools": "ツール開発"}}


def two_sources(page: str) -> str:
    """根拠を 2 つにし、verified の evidence でそれぞれを確かめた形にする。"""
    return (page
            .replace("  - { by: claude-code/claude-opus-5-5, at: 2026-10-26T14:30:00+09:00 }\n",
                     "  - { by: claude-code/claude-opus-5-5, at: 2026-10-26T14:30:00+09:00, evidence: sdk-link }\n"
                     "  - { by: copilot-cli/gpt-6-luna, at: 2026-10-27T10:00:00+09:00, evidence: sdk-link-2 }\n")
            .replace("  - { id: sdk-link, resource: /raw/2026-10-26-sdk-link.md }\n",
                     "  - { id: sdk-link, resource: /raw/2026-10-26-sdk-link.md }\n"
                     "  - { id: sdk-link-2, resource: /raw/2026-10-27-sdk-link.md }\n"))


class PromotionTest(VaultCase):
    def setUp(self) -> None:
        super().setUp()
        self.settings(promote={"min_verifications": 2})
        self.write("raw/2026-10-26-sdk-link.md", RAW)
        self.write("raw/2026-10-27-sdk-link.md", RAW)

    def test_stable_needs_enough_evidence(self):
        self.write("wiki/build/sdk-link.md", PAGE)
        result = self.lint()
        self.assertEqual(result.returncode, 1)
        self.assertFinding(result, "ERROR", "2 件要る(今は 0 件)")

    def test_draft_is_allowed_with_one_verification(self):
        self.write("wiki/build/sdk-link.md", PAGE.replace("status: stable", "status: draft"))
        result = self.lint()
        self.assertNotIn("件要る", result.stdout)

    def test_two_different_evidences_make_stable(self):
        self.write("wiki/build/sdk-link.md", two_sources(PAGE))
        self.assertClean(self.lint())

    def test_same_evidence_twice_counts_once(self):
        page = two_sources(PAGE).replace("evidence: sdk-link-2 }", "evidence: sdk-link }")
        self.write("wiki/build/sdk-link.md", page)
        self.assertFinding(self.lint(), "ERROR", "(今は 1 件)")

    def test_evidence_must_name_a_source(self):
        page = two_sources(PAGE).replace("evidence: sdk-link-2 }", "evidence: nothing }")
        self.write("wiki/build/sdk-link.md", page)
        self.assertFinding(self.lint(), "ERROR", "evidence が sources の id を指していない: nothing")


class SettingsTest(VaultCase):
    def test_template_settings_are_valid(self):
        self.assertClean(self.lint())

    def test_old_role_name_is_read_as_global(self):
        self.settings(role="public")
        result = self.lint()
        self.assertClean(result)
        self.assertIn("、global)", result.stdout)

    def test_bad_settings_are_errors(self):
        self.settings(role="team", promote={"min_verifications": 0}, scopes={"project": {"Bad Name": "x"}})
        result = self.lint()
        self.assertEqual(result.returncode, 1)
        self.assertFinding(result, "ERROR", "role が global / personal のどれでもない")
        self.assertFinding(result, "ERROR", "min_verifications が 1 以上の整数でない")
        self.assertFinding(result, "ERROR", "英小文字・数字・- だけ")

    def test_missing_settings_fall_back_to_old_behavior(self):
        (self.vault / "vault" / "llm-wiki.vault.json").unlink()
        self.add_valid_page()
        self.assertClean(self.lint())


class PersonalInfoTest(VaultCase):
    def setUp(self) -> None:
        super().setUp()
        self.add_valid_page()

    def add_raw_line(self, line: str) -> None:
        self.write("raw/2026-10-26-sdk-link.md", RAW.replace("error LNK2019", line))

    def test_global_rejects_user_folders_and_mail(self):
        for line in ("C:\\Users\\taro\\src\\app.sln", "/home/taro/src/app", "/Users/taro/src", "連絡先 taro@corp.example.jp"):
            with self.subTest(line=line):
                self.add_raw_line(line)
                result = self.lint()
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertFinding(result, "ERROR", "個人の情報らしき文字列")

    def test_global_allows_placeholders(self):
        for line in ("C:\\Users\\<ユーザー>\\src", "C:\\Users\\Public\\x", "%USERPROFILE%\\x", "~/src/app",
                     "git@github.com:owner/repo.git", "test@example.com", "myapp@1a2b3c4:src/a.cpp"):
            with self.subTest(line=line):
                self.add_raw_line(line)
                self.assertNotIn("個人の情報", self.lint().stdout)

    def test_personal_vault_allows_user_folders(self):
        self.settings(role="personal")
        self.add_raw_line("C:\\Users\\taro\\src\\app.sln")
        self.assertClean(self.lint())


class MaxChangedPagesTest(VaultCase):
    def test_too_many_changed_pages(self):
        git(self.vault, "init", "-q")
        git(self.vault, "add", "-A")
        git(self.vault, "commit", "-q", "-m", "schema: 雛形")
        base = git(self.vault, "rev-parse", "HEAD").stdout.strip()
        self.settings(max_changed_pages=1)
        self.write("raw/2026-10-26-sdk-link.md", RAW)
        for name in ("a", "b"):
            self.write(f"wiki/build/{name}.md", PAGE.replace("SDK のリンクに要るライブラリ", f"ページ {name}"))
        result = self.lint("--base", base)
        self.assertFinding(result, "ERROR", "1 回で変わったページが 2 件ある(上限 1 件")


class SetupRolesTest(VaultCase):
    def setUp(self) -> None:
        super().setUp()
        self.settings(scopes=SCOPES)
        self.work = self.tmp / "app"
        self.work.mkdir()
        git(self.work, "init", "-q")

    def show(self) -> dict:
        result = self.setup_script("--show", str(self.work))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def test_project_scope_is_shared_and_validated(self):
        result = self.setup_script(str(self.work), "--scope", "unity")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        project = json.loads(self.read(".llm-wiki.project.json", self.work))
        self.assertEqual(project, {"vault": "my-wiki", "scope": ["unity"]})
        self.assertNotIn(self.tmp.as_posix(), self.read(".llm-wiki.project.json", self.work), "共有するファイルにパスを書かない")
        self.assertNotEqual(git(self.work, "check-ignore", "-q", ".llm-wiki.project.json").returncode, 0, "共有するファイルは無視しない")
        bad = self.setup_script(str(self.work), "--scope", "godot")
        self.assertEqual(bad.returncode, 1)
        self.assertIn("scopes.project に無い", bad.stderr)

    def test_my_scope_goes_to_home_and_is_merged(self):
        self.setup_script(str(self.work), "--scope", "unity")
        result = self.setup_script("--my-scope", "ta")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(self.read(".llm-wiki.json", self.home))["scope"], ["ta"])
        shown = self.show()
        self.assertEqual(shown["scope"], {"project": ["unity"], "role": ["ta"], "effective": ["unity", "ta"]})
        self.assertEqual(shown["default"], "my-wiki")
        self.assertEqual(shown["vaults"]["my-wiki"]["role"], "global")
        self.assertEqual(self.setup_script("--my-scope", "unity").returncode, 1, "プロジェクトの scope は担当にできない")

    def test_personal_vault_is_created_registered_and_shown(self):
        git(self.vault, "init", "-q")
        self.setup_script(str(self.work))
        personal = self.tmp / "personal"
        result = self.setup_script("--personal", str(personal))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for rel in ("AGENTS.md", "plugin/schema.md", "vault/AGENTS.md", "plugin/scripts/wiki_lint.py", ".githooks/pre-push", "wiki/.gitkeep", "raw/.gitkeep", "index.md"):
            self.assertTrue((personal / repo_rel(rel)).is_file(), rel)
        self.assertFalse((personal / ".github").exists(), "personal に CI は写さない")
        self.assertEqual(json.loads(self.read("llm-wiki.vault.json", personal))["role"], "personal")
        self.assertEqual(git(personal, "log", "--format=%s").stdout.strip(), "schema: personal の vault を作った")
        self.assertEqual(git(personal, "config", "--get", "core.hooksPath").stdout.strip(), ".githooks")
        self.assertClean(self.lint(root=personal))

        shown = self.show()
        self.assertEqual(shown["personal"], ["personal"])
        self.assertEqual(shown["default"], "my-wiki", "プロジェクトでは global が既定のまま")
        self.assertTrue(shown["vaults"]["personal"]["found"])
        for key, rel in (("bundle", "vault"), ("schema", "plugin/schema.md"), ("rules", "vault/AGENTS.md")):
            self.assertEqual(shown["vaults"]["personal"][key], (personal / rel).resolve().as_posix(), key)
        self.assertEqual(shown["vaults"]["personal"]["submit"], "none")

    def test_personal_vault_follows_global_rules(self):
        personal = self.tmp / "personal"
        self.setup_script("--personal", str(personal))
        self.write("plugin/schema.md", self.read("plugin/schema.md") + "\n- 足した決まり\n")
        result = self.setup_script("--personal", str(personal))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("足した決まり", self.read("plugin/schema.md", personal))
        self.assertEqual(json.loads(self.read("llm-wiki.vault.json", personal))["role"], "personal", "personal の設定は上書きしない")
        self.assertIn("schema: 規約とスクリプトを global の vault", git(personal, "log", "-1", "--format=%s").stdout)

    def test_personal_refuses_non_empty_folder(self):
        other = self.tmp / "other"
        self.write("memo.txt", "x", other)
        result = self.setup_script("--personal", str(other))
        self.assertEqual(result.returncode, 1)
        self.assertIn("空でなく", result.stderr)

    def test_dry_run_writes_nothing_for_personal(self):
        personal = self.tmp / "personal"
        result = self.setup_script("--personal", str(personal), "--my-scope", "ta", "--dry-run")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(personal.exists())
        self.assertFalse((self.home / ".llm-wiki.json").exists())

    def test_unlink_removes_project_file(self):
        self.setup_script(str(self.work), "--scope", "unity")
        self.setup_script(str(self.work), "--unlink")
        self.assertFalse((self.work / ".llm-wiki.project.json").exists())


if __name__ == "__main__":
    unittest.main()
