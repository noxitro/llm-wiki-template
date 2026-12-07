"""vault に入ったスキル(.claude/skills)のリンク、personal のずれの検知、ページとコードの混在の点検のテスト。"""
from __future__ import annotations

import json
import os
import unittest
from pathlib import Path

from helpers import PAGE, RAW, VaultCase, git

SKILLS = ["wiki-ingest", "wiki-lint", "wiki-query", "wiki-setup", "wiki-submit"]
HOMES = (Path(".claude") / "skills", Path(".agents") / "skills")


def is_link(path: Path) -> bool:
    try:
        os.readlink(path)
        return True
    except (OSError, ValueError):
        return False


def make_link(link: Path, target: Path) -> None:
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(target, link, target_is_directory=True)


def remove_link(link: Path) -> None:
    os.rmdir(link) if os.name == "nt" else os.unlink(link)


class SkillLinkTest(VaultCase):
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
            self.assertEqual(path.resolve(), (self.vault / ".claude" / "skills" / name).resolve())
            self.assertTrue((path / "SKILL.md").is_file())

    def test_template_has_the_skills(self):
        names = sorted(p.name for p in (self.vault / ".claude" / "skills").iterdir() if (p / "SKILL.md").is_file())
        self.assertEqual(names, SKILLS)

    def test_skills_are_outside_the_bundle(self):
        self.assertClean(self.lint())

    def test_setup_links_skills_and_is_idempotent(self):
        result = self.setup_script(str(self.work))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for name in SKILLS:
            self.assertLinked(name)
        again = self.setup_script(str(self.work))
        self.assertNotIn("差し替える", again.stdout)
        self.assertIn("変更なし  スキル", again.stdout)

    def test_skills_only_and_no_skills(self):
        self.assertEqual(self.setup_script(str(self.work), "--no-skills").returncode, 0)
        self.assertFalse((self.home / ".claude").exists())
        result = self.setup_script("--skills")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertLinked("wiki-query")

    def test_dry_run_links_nothing(self):
        self.assertEqual(self.setup_script(str(self.work), "--dry-run").returncode, 0)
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
        self.assertEqual(old.resolve(), (self.vault / ".claude" / "skills" / "wiki-query").resolve())
        self.assertTrue((other / "SKILL.md").is_file(), "前のリンク先の中身は消さない")
        self.assertIn("リンクでないフォルダなので触っていない", result.stdout)
        self.assertFalse(is_link(real))

    def test_remove_skills_removes_only_links_to_this_vault(self):
        self.setup_script("--skills")
        mine = self.home / HOMES[0] / "my-own-skill"
        mine.mkdir()
        result = self.setup_script("--remove-skills")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for home in HOMES:
            for name in SKILLS:
                self.assertFalse(os.path.lexists(self.link_path(home, name)), name)
        self.assertTrue(mine.is_dir())
        self.assertTrue((self.vault / ".claude" / "skills" / "wiki-query" / "SKILL.md").is_file(), "vault のスキルは消さない")

    def test_links_to_removed_skills_are_cleaned(self):
        self.setup_script("--skills")
        gone = self.vault / ".claude" / "skills" / "wiki-submit"
        for child in gone.iterdir():
            child.unlink()
        gone.rmdir()
        result = self.setup_script("--skills")
        self.assertIn("vault にもう無い", result.stdout)
        self.assertFalse(os.path.lexists(self.link_path(HOMES[0], "wiki-submit")))

    def test_personal_vault_gets_no_skills(self):
        personal = self.tmp / "personal"
        self.assertEqual(self.setup_script("--personal", str(personal)).returncode, 0)
        self.assertFalse((personal / ".claude").exists(), "personal にスキルは写さない")
        result = self.setup_script(str(self.work), root=personal)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("personal の vault なので、スキルのリンクは張っていない", result.stdout)


class PersonalOutdatedTest(VaultCase):
    def test_show_reports_outdated_personal(self):
        work = self.tmp / "app"
        work.mkdir()
        self.setup_script(str(work), "--no-skills")
        personal = self.tmp / "personal"
        self.setup_script("--personal", str(personal))

        def outdated() -> bool:
            result = self.setup_script("--show", str(work))
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)["vaults"]["personal"]["outdated"]

        self.assertFalse(outdated())
        self.write("AGENTS.md", self.read("AGENTS.md") + "\n追記\n")
        self.assertTrue(outdated())
        self.setup_script("--personal", str(personal))
        self.assertFalse(outdated())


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
        skill = ".claude/skills/wiki-query/SKILL.md"
        self.write(skill, self.read(skill) + "\n追記\n")
        self.commit("chore: スキルを直す")
        result = self.lint("--base", self.base, "--head", "HEAD", "--content-only")
        self.assertFinding(result, "ERROR", "ページと根拠(wiki/・raw/)以外の変更がある")
        self.assertIn(skill, result.stdout)

    def test_content_only_accepts_pages(self):
        self.add_page()
        self.assertNotIn("以外の変更がある", self.lint("--base", self.base, "--head", "HEAD", "--content-only").stdout)

    def test_without_the_flag_mixing_is_allowed(self):
        """人が出す PR(規約の変更とページの直しを一緒に出すなど)と personal の vault は止めない。"""
        self.add_page()
        self.write("scripts/README.txt", "メモ\n")
        self.commit("schema: 規約とページ")
        result = self.lint("--base", self.base, "--head", "HEAD", "--require-history")
        self.assertNotIn("以外の変更がある", result.stdout)


class WorktreeAndOptionsTest(VaultCase):
    def setUp(self) -> None:
        super().setUp()
        self.work = self.tmp / "app"
        self.work.mkdir()

    def test_linked_worktree_does_not_take_over_skills(self):
        git(self.vault, "init", "-q")
        git(self.vault, "add", "-A")
        git(self.vault, "commit", "-q", "-m", "schema: 雛形")
        self.assertEqual(self.setup_script("--skills").returncode, 0)
        dev = self.tmp / "my-wiki-dev"
        self.assertEqual(git(self.vault, "worktree", "add", "-q", str(dev), "-b", "dev").returncode, 0)
        result = self.setup_script(str(self.work), root=dev)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("worktree の作業フォルダなので", result.stdout)
        link = self.home / ".claude" / "skills" / "wiki-query"
        self.assertEqual(link.resolve(), (self.vault / ".claude" / "skills" / "wiki-query").resolve())

    def test_alias_to_an_existing_skill_is_kept(self):
        self.setup_script("--skills")
        alias = self.home / ".claude" / "skills" / "wq"
        make_link(alias, self.vault / ".claude" / "skills" / "wiki-query")
        result = self.setup_script("--skills")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(is_link(alias), "残っているスキルを別の名前で指すリンクは外さない")

    def test_skill_options_are_exclusive(self):
        self.assertEqual(self.setup_script("--skills", "--remove-skills").returncode, 2)
        self.assertEqual(self.setup_script(str(self.work), "--skills", "--no-skills").returncode, 2)

    def test_show_reports_skills_missing_after_pull(self):
        self.setup_script(str(self.work))

        def missing():
            result = self.setup_script("--show", str(self.work))
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)["vaults"]["my-wiki"].get("skills_missing")

        self.assertEqual(missing(), [])
        self.write(".claude/skills/wiki-new/SKILL.md", "---\nname: wiki-new\ndescription: 試し\n---\n")
        self.assertEqual(missing(), ["wiki-new"])
        self.setup_script("--skills")
        self.assertEqual(missing(), [])

    def test_no_skills_vault_reports_nothing(self):
        self.setup_script(str(self.work), "--no-skills")
        shown = json.loads(self.setup_script("--show", str(self.work)).stdout)
        self.assertNotIn("skills_missing", shown["vaults"]["my-wiki"], "リンクを張っていない vault では知らせない")


if __name__ == "__main__":
    unittest.main()
