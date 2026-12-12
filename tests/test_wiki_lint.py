"""wiki_lint.py(機械の点検)のテスト。"""
from __future__ import annotations

import importlib.util
import sys
import unittest

from helpers import PAGE, TEMPLATE, VaultCase, git

spec = importlib.util.spec_from_file_location("wiki_lint", TEMPLATE / "plugin" / "scripts" / "wiki_lint.py")
wiki_lint = importlib.util.module_from_spec(spec)
sys.modules["wiki_lint"] = wiki_lint  # dataclass が自分のモジュールを引けるように
spec.loader.exec_module(wiki_lint)


class ParseYamlTest(unittest.TestCase):
    def parse(self, text: str):
        return wiki_lint.parse_yaml(text.split("\n"))

    def test_forms_used_by_the_schema(self):
        fm = self.parse(
            "type: Finding\n"
            "title: \"題名: コロン入り\"\n"
            "tags: [a, b]\n"
            "generated: { by: claude-code/opus, at: 2026-10-26T14:30:00+09:00 }\n"
            "verified:\n"
            "  - { by: human:alice, at: 2026-10-27T09:00:00Z }\n"
            "sources:\n"
            "  - id: x\n"
            "    resource: /raw/a.md\n"
            "watch:\n"
            "- repo@abc123:src/a.cpp  # コメント\n"
            "nested:\n"
            "  k: v\n"
        )
        self.assertEqual(fm["title"], "題名: コロン入り")
        self.assertEqual(fm["tags"], ["a", "b"])
        self.assertEqual(fm["generated"], {"by": "claude-code/opus", "at": "2026-10-26T14:30:00+09:00"})
        self.assertEqual(fm["verified"], [{"by": "human:alice", "at": "2026-10-27T09:00:00Z"}])
        self.assertEqual(fm["sources"], [{"id": "x", "resource": "/raw/a.md"}])
        self.assertEqual(fm["watch"], ["repo@abc123:src/a.cpp"])
        self.assertEqual(fm["nested"], {"k": "v"})

    def test_rejects_unsupported_forms(self):
        for text in ("a: |\n  x", "a: [b", "a: { b }", "  a: b", "a: b\na: c", "a: b\n    c: d"):
            with self.subTest(text=text), self.assertRaises(wiki_lint.YamlError):
                self.parse(text)


class LintTest(VaultCase):
    def test_empty_template_is_clean(self):
        self.assertClean(self.lint())

    def test_valid_page_is_clean(self):
        self.add_valid_page()
        result = self.lint()
        self.assertClean(result)
        self.assertIn("ページ 1 件", result.stdout)

    def test_every_md_needs_type(self):
        self.write("vault/notes.md", "# 型の無いメモ\n")
        self.assertFinding(self.lint(), "ERROR", "frontmatter が無い")
        self.write("vault/notes.md", "---\ntitle: x\n---\n# x\n")
        self.assertFinding(self.lint(), "ERROR", "type が無いか空")

    def test_dot_folders_are_outside_the_bundle(self):
        self.write(".obsidian/notes.md", "# 型の無いメモ\n")
        self.assertClean(self.lint())

    def test_page_frontmatter_errors(self):
        self.add_valid_page()
        cases = [
            ("confidence: ◎", "confidence: △", "confidence が ◎ か ○ でない"),
            ("resource: /raw/2026-10-26-sdk-link.md", "resource: https://example.com", "/raw/ で始まっていない"),
            ("resource: /raw/2026-10-26-sdk-link.md", "resource: /raw/none.md", "根拠ファイルが無い"),
            ("at: 2026-10-26T14:30:00+09:00 }\nverified", "at: 2026-10-26 }\nverified", "generated.at が時差つき"),
            ("by: claude-code/claude-opus-5-5, at: 2026-10-26T14:30:00+09:00 }\nconfidence", "by: alice, at: 2026-10-26T14:30:00+09:00 }\nconfidence", "verified.by が"),
            ("created: 2026-10-26", "created: 2026-10-27", "generated.at が created より前"),
            ("type: Finding", "type: Evidence", "type: Evidence は使わない"),
            ("status: stable", "status: old", "status が draft"),
            ("status: stable\n", "", "status が無い"),
        ]
        for old, new, message in cases:
            with self.subTest(message=message):
                self.assertIn(old, PAGE)
                self.write("wiki/build/sdk-link.md", PAGE.replace(old, new, 1))
                result = self.lint()
                self.assertEqual(result.returncode, 1)
                self.assertFinding(result, "ERROR", message)

    def test_body_errors(self):
        self.add_valid_page()
        cases = [
            ("[^sdk-link]\n", "[^other]\n", "脚注 [^other]"),
            ("- 確かめた日と環境: 2026-10-26", "- 関係: [[別のページ]]", "[[別のページ]] の形は使わない"),
            ("- 確かめた日と環境: 2026-10-26", "- 関係: [無い](missing.md)", "リンク先が無い"),
            ("- 確かめた日と環境: 2026-10-26", "- 関係: [外](../../../outside.md)", "バンドルの外"),
            ("- 確かめた日と環境: 2026-10-26", "- 推定: ▲ たぶん速い", "推定のラベル「▲」"),
            ("**要点**:", "要点:", "**要点** の行が無い"),
        ]
        for old, new, message in cases:
            with self.subTest(message=message):
                self.write("wiki/build/sdk-link.md", PAGE.replace(old, new, 1))
                self.assertFinding(self.lint(), "ERROR", message)

    def test_links_resolve_relative_and_absolute_and_count_inbound(self):
        self.add_valid_page()
        other = PAGE.replace("SDK のリンクに要るライブラリ", "SDK の入れ方").replace(
            "- 確かめた日と環境: 2026-10-26",
            "- 関係: [リンク](sdk-link.md) と [ルートから](/wiki/build/sdk-link.md) と [空白入り](<sdk-link.md>)")
        self.write("wiki/build/sdk-install.md", other)
        result = self.lint()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertFinding(result, "WARN", "wiki/build/sdk-install.md  孤立ページ")
        self.assertNotIn("sdk-link.md  孤立ページ", result.stdout)

    def test_generated_files_belong_at_the_root_only(self):
        self.write("wiki/index.md", "# x\n")
        self.assertFinding(self.lint(), "ERROR", "直下にだけ生成される")

    def test_generated_files_must_not_be_tracked(self):
        git(self.vault, "init", "-q")
        self.assertEqual(self.update().returncode, 0)
        self.assertClean(self.lint())
        git(self.vault, "add", "-f", "vault/index.md")
        self.assertFinding(self.lint(), "ERROR", "生成物が git で管理されている")

    def test_raw_errors(self):
        self.add_valid_page()
        self.write("raw/2026-10-26-sdk-link.md", self.read("raw/2026-10-26-sdk-link.md").replace("type: Evidence", "type: Finding"))
        self.assertFinding(self.lint(), "ERROR", "type が Evidence でない")
        self.write("raw/2026-10-26-sdk-link.md", self.read("raw/2026-10-26-sdk-link.md").replace("type: Finding", "type: Evidence").replace("kind: command", "kind: chat"))
        self.assertFinding(self.lint(), "ERROR", "kind が command")
        self.write("raw/2026-10-27-orphan.md", "---\ntype: Evidence\ndate: 2026-10-27\nkind: doc\n---\n# x\n")
        self.assertFinding(self.lint(), "WARN", "どのページの sources にも挙がっていない")

    def test_stale_after(self):
        self.add_valid_page()
        self.write("wiki/build/sdk-link.md", PAGE.replace("confidence: ◎", "confidence: ◎\nstale_after: 2026-10-01T00:00:00Z"))
        self.assertFinding(self.lint(), "WARN", "要再確認: stale_after")
        self.assertFinding(self.lint("--fail-on-stale"), "ERROR", "要再確認: stale_after")

    def test_secrets(self):
        self.add_valid_page()
        self.write("raw/2026-10-26-sdk-link.md", self.read("raw/2026-10-26-sdk-link.md") + "token ghp_" + "a" * 36 + "\n")
        self.assertFinding(self.lint(), "ERROR", "GitHub トークン")


class HistoryTest(VaultCase):
    def commit_all(self, repo):
        git(repo, "add", "-A")
        result = git(repo, "commit", "-qm", "snapshot")
        self.assertEqual(result.returncode, 0, result.stderr)

    def check_history(self, repo, vault):
        self.add_valid_page()
        self.commit_all(repo)
        self.assertClean(self.lint("--base", "HEAD", root=vault))

        self.write("raw/2026-10-26-sdk-link.md", self.read("raw/2026-10-26-sdk-link.md") + "追記\n")
        self.assertFinding(self.lint("--base", "HEAD", root=vault), "ERROR", "raw/2026-10-26-sdk-link.md  既存の根拠ファイルが変えられている")

        git(repo, "checkout", "-q", "--", ".")
        for rules in ("plugin/schema.md", "vault/AGENTS.md"):
            self.write(rules, self.read(rules) + "\n追記\n")
            self.assertFinding(self.lint("--base", "HEAD", root=vault), "WARN", f"{rules}  規約が変わっているが、schema: で始まるコミットになっていない")

        git(repo, "add", "-A")
        self.assertEqual(git(repo, "commit", "-qm", "schema: 規約を変えた").returncode, 0)
        self.assertClean(self.lint("--base", "HEAD~1", root=vault))

    def test_vault_at_repository_root(self):
        git(self.vault, "init", "-q")
        self.check_history(self.vault, self.vault)

    def test_vault_in_a_subfolder(self):
        git(self.tmp, "init", "-q")
        self.check_history(self.tmp, self.vault)


if __name__ == "__main__":
    unittest.main()
