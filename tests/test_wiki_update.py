"""wiki_update.py(index.md と log.md の生成)のテスト。"""
from __future__ import annotations

import unittest

from helpers import PAGE, VaultCase, git


def page(title: str, *replacements: tuple[str, str]) -> str:
    text = PAGE.replace("SDK のリンクに要るライブラリ", title)
    for old, new in replacements:
        text = text.replace(old, new, 1)
    return text


class IndexTest(VaultCase):
    def generate(self) -> str:
        result = self.update()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return self.read("index.md")

    def test_empty_vault(self):
        text = self.generate()
        self.assertTrue(text.startswith('---\nokf_version: "0.2"\n---\n'))
        self.assertIn("ページはまだ無い", text)

    def test_page_line_keeps_the_okf_form_and_adds_metadata(self):
        self.add_valid_page()
        self.write("wiki/build/sdk-link.md", PAGE.replace("tags: [build]", "tags: [build, sdk]"))
        text = self.generate()
        self.assertIn("## build\n\n* [SDK のリンクに要るライブラリ](wiki/build/sdk-link.md) - SDK 3.2 の静的リンクには foo.lib と bar.lib が要る。\n"
                      "  * ◎ / stable / 更新 2026-10-26 / #build #sdk\n", text)
        self.assertIn("ページ 1 件(◎ 1 / ○ 0)", text)
        self.assertIn("タグ: #build (1) #sdk (1)", text)

    def test_status_and_stale_are_shown_and_counted(self):
        self.add_valid_page()
        self.write("wiki/build/a-old.md", page("A 古い", ("status: stable", "status: deprecated")))
        self.write("wiki/build/b-draft.md", page("B 下書き", ("status: stable", "status: draft"), ("confidence: ◎", "confidence: ○")))
        self.write("wiki/build/c-stale.md", page("C 期限切れ", ("confidence: ◎", "confidence: ◎\nstale_after: 2026-10-01T00:00:00Z")))
        text = self.generate()
        self.assertIn("ページ 4 件(◎ 3 / ○ 1) ・ draft 1 ・ deprecated 1 ・ **要再確認 1**", text)
        self.assertIn("* ○ / draft / 更新", text)
        self.assertIn("* ◎ / stable / **要再確認** / 更新", text)
        self.assertLess(text.index("[C 期限切れ]"), text.index("[A 古い]"), "deprecated はまとまりの最後")

    def test_groups_by_folder_with_ungrouped_last(self):
        self.add_valid_page()
        self.write("wiki/top.md", page("直下のページ"))
        self.write("wiki/api/auth.md", page("認証"))
        text = self.generate()
        self.assertLess(text.index("## api"), text.index("## build"))
        self.assertLess(text.index("## build"), text.index("## その他"))

    def test_unreadable_frontmatter_does_not_stop_generation(self):
        self.write("wiki/broken.md", "---\ntitle: [閉じていない\n---\n# x\n")
        self.write("wiki/plain.md", "# frontmatter なし\n")
        text = self.generate()
        self.assertIn("* [broken](wiki/broken.md)\n  * 確度なし / stable", text)
        self.assertIn("* [plain](wiki/plain.md)", text)

    def test_path_with_space_is_bracketed(self):
        self.write("wiki/別の ページ.md", page("空白"))
        self.assertIn("[空白](<wiki/別の ページ.md>)", self.generate())

    def test_is_reproducible(self):
        self.add_valid_page()
        self.assertEqual(self.generate(), self.generate())

    def test_rejects_a_folder_that_is_not_a_vault(self):
        self.assertEqual(self.update(root=self.tmp).returncode, 2)


class LogTest(VaultCase):
    def commit(self, message: str, at: str, repo=None, *flags: str) -> None:
        repo = repo or self.vault
        git(repo, "add", "-A")
        result = git(repo, "commit", "-q", "-m", message, f"--date={at}", *flags)
        self.assertEqual(result.returncode, 0, result.stderr)

    def generate(self, root=None) -> str:
        result = self.update(root=root)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return self.read("log.md", root)

    def test_without_git(self):
        self.assertIn("git のリポジトリでない", self.generate())

    def test_without_commits(self):
        git(self.vault, "init", "-q")
        self.assertIn("記録はまだ無い", self.generate())

    def test_entries_from_commits_newest_first(self):
        git(self.vault, "init", "-q")
        self.add_valid_page()
        self.commit("ingest: SDK のリンク\n\n- 見送り: 速度の推測 — 裏取りが無い\n\nCo-Authored-By: x <x@example.com>\n",
                    "2026-10-27T14:05:00+09:00")
        self.write("wiki/build/sdk-link.md", PAGE + "\n追記\n")
        self.commit("lint: 表記を直した", "2026-10-28T09:00:00+09:00")
        self.write("x.txt", "x")
        self.commit("chore: 関係ない", "2026-10-28T09:30:00+09:00")
        self.commit("schema: 確度を決めた", "2026-10-27T10:00:00+09:00", None, "--allow-empty")
        text = self.generate()
        lines = text.split("\n")
        start = lines.index("## 2026-10-28")
        hash_of = lambda rev: git(self.vault, "rev-parse", "--short", rev).stdout.strip()
        self.assertEqual(lines[start:], [
            "## 2026-10-28",
            f"* **Lint** 09:00 表記を直した (`{hash_of('HEAD~2')}`)",
            "  * 更新: [SDK のリンクに要るライブラリ](wiki/build/sdk-link.md)",
            "",
            "## 2026-10-27",
            f"* **Ingest** 14:05 SDK のリンク (`{hash_of('HEAD~3')}`)",
            "  * 作成: [SDK のリンクに要るライブラリ](wiki/build/sdk-link.md)",
            "  * 見送り: 速度の推測 — 裏取りが無い",
            f"* **Schema** 10:00 確度を決めた (`{hash_of('HEAD')}`)",
            "",
        ])
        self.assertNotIn("関係ない", text)
        self.assertNotIn("Co-Authored-By", text)

    def test_deleted_page_has_no_link(self):
        git(self.vault, "init", "-q")
        self.add_valid_page()
        self.commit("ingest: 足した", "2026-10-27T09:00:00+09:00")
        (self.vault / "vault/wiki/build/sdk-link.md").unlink()
        self.commit("lint: 消した", "2026-10-28T09:00:00+09:00")
        text = self.generate()
        self.assertIn("  * 削除: wiki/build/sdk-link.md", text)
        self.assertIn("  * 作成: wiki/build/sdk-link.md", text)
        self.assertNotIn("](wiki/build/sdk-link.md)", text)

    def test_skip_only_ingest_is_recorded_with_an_empty_commit(self):
        git(self.tmp, "init", "-q")
        self.commit("chore: 土台", "2026-10-26T09:00:00+09:00", self.tmp)
        self.commit("ingest: すべて見送り\n\n- 見送り: x — 裏取りが無い", "2026-10-27T09:00:00+09:00", self.tmp, "--allow-empty")
        text = self.generate()
        self.assertIn("**Ingest** 09:00 すべて見送り", text)
        self.assertIn("  * 見送り: x — 裏取りが無い", text)

    def test_vault_in_a_subfolder_ignores_commits_outside_it(self):
        git(self.tmp, "init", "-q")
        self.add_valid_page()
        self.commit("ingest: vault の中", "2026-10-27T09:00:00+09:00", self.tmp)
        self.write("other/lint.txt", "x", self.tmp)
        self.commit("lint: vault の外", "2026-10-28T09:00:00+09:00", self.tmp)
        text = self.generate()
        self.assertIn("vault の中", text)
        self.assertIn("  * 作成: [SDK のリンクに要るライブラリ](wiki/build/sdk-link.md)", text)
        self.assertNotIn("vault の外", text)

    def test_generated_files_stay_out_of_git(self):
        git(self.vault, "init", "-q")
        self.generate()
        self.assertEqual(git(self.vault, "check-ignore", "-q", "vault/index.md").returncode, 0)
        self.assertEqual(git(self.vault, "check-ignore", "-q", "vault/log.md").returncode, 0)


class HookTest(LogTest):
    def setUp(self) -> None:
        super().setUp()
        git(self.vault, "init", "-q")
        git(self.vault, "config", "core.hooksPath", ".githooks")

    def test_commit_rebuilds_both_files(self):
        self.add_valid_page()
        self.commit("ingest: SDK のリンク", "2026-10-27T14:05:00+09:00")
        self.assertIn("[SDK のリンクに要るライブラリ]", self.read("index.md"))
        self.assertIn("**Ingest** 14:05 SDK のリンク", self.read("log.md"))

    def test_checkout_and_merge_rebuild_both_files(self):
        self.commit("chore: 土台", "2026-10-26T09:00:00+09:00")
        main = git(self.vault, "symbolic-ref", "--short", "HEAD").stdout.strip()
        (self.vault / "vault" / "log.md").unlink()
        self.assertEqual(git(self.vault, "checkout", "-q", "-b", "topic").returncode, 0)
        self.assertTrue((self.vault / "vault" / "log.md").is_file(), "checkout で作り直されていない")

        self.add_valid_page()
        self.commit("ingest: ブランチで足した", "2026-10-27T09:00:00+09:00")
        git(self.vault, "checkout", "-q", main)
        self.assertNotIn("ブランチで足した", self.read("log.md"))
        self.assertEqual(git(self.vault, "merge", "-q", "--ff-only", "topic").returncode, 0)
        self.assertIn("ブランチで足した", self.read("log.md"))

    def test_amend_rebuilds_log(self):
        self.commit("ingest: 書き間違い", "2026-10-27T09:00:00+09:00")
        self.assertEqual(git(self.vault, "commit", "-q", "--amend", "-m", "ingest: 直した").returncode, 0)
        self.assertIn("直した", self.read("log.md"))


# HookTest は LogTest の土台(commit)だけを使う。LogTest のテストを 2 回走らせない
for _name in [n for n in vars(LogTest) if n.startswith("test_")]:
    setattr(HookTest, _name, None)


if __name__ == "__main__":
    unittest.main()
