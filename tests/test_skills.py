"""vault のプラグイン(plugin/)とマニフェストの点検、--skills のリンク、personal のずれの検知、ページとコードの混在の点検のテスト。"""
from __future__ import annotations

import json
import os
import unittest
from pathlib import Path

from helpers import PAGE, RAW, VaultCase, git

SKILLS = ["wiki-ingest", "wiki-lint", "wiki-query", "wiki-setup", "wiki-submit"]
HOMES = (Path(".claude") / "skills", Path(".agents") / "skills")
SKILLS_DIR = Path("plugin") / "skills"


def is_link(path: Path) -> bool:
    try:
        os.readlink(path)
        return True
    except (OSError, ValueError):
        return False


def make_link(link: Path, target: Path) -> None:
    link.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(target, link, target_is_directory=True)


def remove_link(link: Path) -> None:
    os.rmdir(link) if os.name == "nt" else os.unlink(link)


class PluginTest(VaultCase):
    def test_template_has_the_skills_in_the_plugin(self):
        names = sorted(p.name for p in (self.vault / SKILLS_DIR).iterdir() if (p / "SKILL.md").is_file())
        self.assertEqual(names, SKILLS)
        self.assertTrue((self.vault / "plugin" / "scripts" / "wiki_vault.py").is_file())
        self.assertFalse((self.vault / ".claude" / "skills").exists(), "前の置き場所は残さない")

    def test_manifests_agree(self):
        market = json.loads(self.read(".claude-plugin/marketplace.json"))
        plugin = json.loads(self.read("plugin/.claude-plugin/plugin.json"))
        self.assertEqual(market["plugins"][0]["source"], "./plugin")
        self.assertEqual(market["plugins"][0]["name"], plugin["name"])
        self.assertEqual(market["name"], plugin["name"])

    def test_plugin_is_outside_the_bundle_and_clean(self):
        self.assertClean(self.lint())

    def test_empty_repository_is_a_warning(self):
        self.plugin_manifest(repository="")
        result = self.lint()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertFinding(result, "WARN", "repository が空")

    def test_name_mismatch_is_an_error(self):
        self.plugin_manifest(name="other-wiki")
        self.assertFinding(self.lint(), "ERROR", "と違う(install できなくなる)")

    def test_broken_or_reserved_name_is_an_error(self):
        self.plugin_manifest(name="personal")
        self.assertFinding(self.lint(), "ERROR", "name は vault の名前")
        self.write(".claude-plugin/marketplace.json", "{")
        self.assertFinding(self.lint(), "ERROR", "JSON として読めない")

    def test_missing_vault_script_is_an_error(self):
        (self.vault / "plugin" / "scripts" / "wiki_vault.py").unlink()
        self.assertFinding(self.lint(), "ERROR", "wiki_vault.py が無い")

    def test_personal_vault_has_no_plugin(self):
        personal = self.tmp / "personal"
        self.assertEqual(self.setup_script("--personal", str(personal)).returncode, 0)
        self.assertFalse((personal / "plugin" / "skills").exists(), "personal にスキルは写さない")
        self.assertFalse((personal / ".claude-plugin").exists())
        self.assertClean(self.lint(root=personal))

    def test_vault_id_defaults_to_the_plugin_name(self):
        work = self.tmp / "app"
        work.mkdir()
        self.plugin_manifest(name="team-wiki")
        self.write(".claude-plugin/marketplace.json", json.dumps(
            {"name": "team-wiki", "owner": {"name": "t"}, "plugins": [{"name": "team-wiki", "source": "./plugin"}]}))
        result = self.setup_script(str(work))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("team-wiki", json.loads(self.read(".llm-wiki.json", work))["vaults"])

    def test_global_vault_cannot_be_named_personal(self):
        work = self.tmp / "app"
        work.mkdir()
        result = self.setup_script(str(work), "--id", "personal")
        self.assertEqual(result.returncode, 2)
        self.assertIn("personal", result.stderr)


class SkillLinkTest(VaultCase):
    """プラグインを使えないハーネスのための --skills。"""

    def setUp(self) -> None:
        super().setUp()
        self.work = self.tmp / "app"
        self.work.mkdir()
        git(self.work, "init", "-q")

    def link_path(self, home: Path, name: str) -> Path:
        return self.home / home / name

    def assertLinked(self, name: str) -> None:
        for home in HOMES:
            path = self.link_path(home, name)
            self.assertTrue(is_link(path), f"{path} がリンクでない")
            self.assertEqual(path.resolve(), (self.vault / SKILLS_DIR / name).resolve())
            self.assertTrue((path / "SKILL.md").is_file())

    def test_linking_a_work_dir_does_not_link_skills(self):
        result = self.setup_script(str(self.work))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse((self.home / ".claude").exists(), "スキルはプラグインで入れる")

    def test_skills_option_links_and_is_idempotent(self):
        result = self.setup_script("--skills")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for name in SKILLS:
            self.assertLinked(name)
        again = self.setup_script("--skills")
        self.assertNotIn("差し替える", again.stdout)
        self.assertIn("変更なし  スキル", again.stdout)

    def test_dry_run_links_nothing(self):
        self.assertEqual(self.setup_script("--skills", "--dry-run").returncode, 0)
        self.assertFalse((self.home / ".claude").exists())

    def test_replaces_links_to_elsewhere_but_keeps_real_folders(self):
        other = self.tmp / "old-toolkit" / "wiki-query"
        other.mkdir(parents=True)
        self.write("SKILL.md", "---\nname: wiki-query\n---\n", other)
        self.setup_script("--skills")  # 張ってから、片方を別の場所へのリンクに替える
        old = self.link_path(HOMES[0], "wiki-query")
        remove_link(old)
        make_link(old, other)
        real = self.link_path(HOMES[1], "wiki-lint")
        remove_link(real)
        real.mkdir()

        result = self.setup_script("--skills")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("差し替える", result.stdout)
        self.assertEqual(old.resolve(), (self.vault / SKILLS_DIR / "wiki-query").resolve())
        self.assertTrue((other / "SKILL.md").is_file(), "前のリンク先の中身は消さない")
        self.assertIn("リンクでないフォルダなので触っていない", result.stdout)
        self.assertFalse(is_link(real))

    def test_remove_skills_removes_links_to_this_vault_and_the_old_place(self):
        self.setup_script("--skills")
        mine = self.home / HOMES[0] / "my-own-skill"
        mine.mkdir()
        # 前の版は vault の .claude/skills/ を指すリンクだった(プラグインに移るときに外す)
        legacy_target = self.vault / ".claude" / "skills" / "wiki-old"
        legacy_target.mkdir(parents=True)
        legacy = self.home / HOMES[1] / "wiki-old"
        make_link(legacy, legacy_target)
        result = self.setup_script("--remove-skills")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for home in HOMES:
            for name in SKILLS:
                self.assertFalse(os.path.lexists(self.link_path(home, name)), name)
        self.assertFalse(os.path.lexists(legacy), "前の置き場所を指すリンクも外す")
        self.assertTrue(mine.is_dir())
        self.assertTrue((self.vault / SKILLS_DIR / "wiki-query" / "SKILL.md").is_file(), "vault のスキルは消さない")

    def test_links_to_removed_skills_are_cleaned(self):
        self.setup_script("--skills")
        gone = self.vault / SKILLS_DIR / "wiki-submit"
        for child in gone.iterdir():
            child.unlink()
        gone.rmdir()
        result = self.setup_script("--skills")
        self.assertIn("vault にもう無い", result.stdout)
        self.assertFalse(os.path.lexists(self.link_path(HOMES[0], "wiki-submit")))

    def test_alias_to_an_existing_skill_is_kept(self):
        self.setup_script("--skills")
        alias = self.home / ".claude" / "skills" / "wq"
        make_link(alias, self.vault / SKILLS_DIR / "wiki-query")
        result = self.setup_script("--skills")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(is_link(alias), "残っているスキルを別の名前で指すリンクは外さない")

    def test_personal_vault_gets_no_skills(self):
        personal = self.tmp / "personal"
        self.assertEqual(self.setup_script("--personal", str(personal)).returncode, 0)
        result = self.setup_script("--skills", root=personal)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("personal の vault なので、スキルのリンクは張っていない", result.stdout)

    def test_skill_options_are_exclusive(self):
        self.assertEqual(self.setup_script("--skills", "--remove-skills").returncode, 2)


class ShowTest(VaultCase):
    def setUp(self) -> None:
        super().setUp()
        self.work = self.tmp / "app"
        self.work.mkdir()

    def shown(self) -> dict:
        result = self.setup_script("--show", str(self.work))
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_show_reports_outdated_personal(self):
        self.setup_script(str(self.work))
        personal = self.tmp / "personal"
        self.setup_script("--personal", str(personal))
        self.assertFalse(self.shown()["vaults"]["personal"]["outdated"])
        self.write("plugin/schema.md", self.read("plugin/schema.md") + "\n追記\n")
        self.assertTrue(self.shown()["vaults"]["personal"]["outdated"])
        self.setup_script("--personal", str(personal))
        self.assertFalse(self.shown()["vaults"]["personal"]["outdated"])

    def test_show_tells_a_hand_clone_from_the_managed_clone(self):
        self.setup_script(str(self.work))
        self.assertFalse(self.shown()["vaults"]["my-wiki"]["managed"], "手で clone した場所")
        managed = self.home / ".llm-wiki" / "vaults" / "my-wiki"
        managed.parent.mkdir(parents=True)
        self.vault.rename(managed)
        self.vault = managed
        self.setup_script(str(self.work))
        self.assertTrue(self.shown()["vaults"]["my-wiki"]["managed"], "プラグインの作業用 clone")


class ContentOnlyTest(VaultCase):
    def setUp(self) -> None:
        super().setUp()
        git(self.vault, "init", "-q")
        git(self.vault, "add", "-A")
        git(self.vault, "commit", "-q", "-m", "schema: 雛形")
        self.base = git(self.vault, "rev-parse", "HEAD").stdout.strip()

    def commit(self, message: str) -> None:
        git(self.vault, "add", "-A")
        self.assertEqual(git(self.vault, "commit", "-q", "-m", message).returncode, 0)

    def add_page(self) -> None:
        self.write("wiki/build/sdk-link.md", PAGE)
        self.write("raw/2026-10-26-sdk-link.md", RAW)
        self.commit("ingest: SDK のリンク")

    def test_content_only_rejects_other_changes(self):
        self.add_page()
        skill = "plugin/skills/wiki-query/SKILL.md"
        self.write(skill, self.read(skill) + "\n追記\n")
        self.commit("chore: スキルを直す")
        result = self.lint("--base", self.base, "--head", "HEAD", "--content-only")
        self.assertFinding(result, "ERROR", "ページと根拠(vault/wiki/・vault/raw/)以外の変更がある")
        self.assertIn(skill, result.stdout)

    def test_content_only_accepts_pages(self):
        self.add_page()
        self.assertNotIn("以外の変更がある", self.lint("--base", self.base, "--head", "HEAD", "--content-only").stdout)

    def test_without_the_flag_mixing_is_allowed(self):
        """人が出す PR(規約の変更とページの直しを一緒に出すなど)と personal の vault は止めない。"""
        self.add_page()
        self.write("plugin/scripts/README.txt", "メモ\n")
        self.commit("schema: 規約とページ")
        result = self.lint("--base", self.base, "--head", "HEAD", "--require-history")
        self.assertNotIn("以外の変更がある", result.stdout)


if __name__ == "__main__":
    unittest.main()
