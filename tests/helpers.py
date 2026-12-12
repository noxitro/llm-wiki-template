"""テストの共通部品: vault-template を一時フォルダに写して、スクリプトを実行する。"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
TEMPLATE = REPO / "vault-template"
NOW = "2026-10-28T12:00:00+09:00"
# vault のリポジトリの形: 中身は vault/(OKF のバンドル)、スクリプトは plugin/scripts/
BUNDLE = "vault"
SCRIPTS = Path("plugin") / "scripts"
# バンドルの中にしか無いもの。write と read は、これらで始まるパスをバンドルからのパスとして扱う
# (点検の出力もバンドルからのパスなので、テストでは同じ書き方で書ける)
BUNDLE_NAMES = ("wiki", "raw", "index.md", "log.md", "llm-wiki.vault.json")


def repo_rel(rel: str) -> str:
    """テストに書いたパスを、vault のリポジトリのルートからのパスにする。"""
    return f"{BUNDLE}/{rel}" if rel.split("/", 1)[0] in BUNDLE_NAMES else rel

PAGE = textwrap.dedent("""\
    ---
    type: Finding
    title: SDK のリンクに要るライブラリ
    description: SDK 3.2 の静的リンクには foo.lib と bar.lib が要る。
    tags: [build]
    created: 2026-10-26
    generated: { by: claude-code/claude-opus-5-5, at: 2026-10-26T14:30:00+09:00 }
    verified:
      - { by: claude-code/claude-opus-5-5, at: 2026-10-26T14:30:00+09:00 }
    confidence: ◎
    sources:
      - { id: sdk-link, resource: /raw/2026-10-26-sdk-link.md }
    status: stable
    ---
    # SDK のリンクに要るライブラリ

    **要点**: SDK 3.2 の静的リンクには foo.lib と bar.lib が要る。[^sdk-link]

    - 確かめた日と環境: 2026-10-26

    [^sdk-link]: raw/2026-10-26-sdk-link.md
    """)

RAW = textwrap.dedent("""\
    ---
    type: Evidence
    title: bar.lib 無しでリンクした出力
    date: 2026-10-26
    kind: command
    ---
    # bar.lib 無しでリンクした出力

    ```text
    error LNK2019
    ```
    """)


def run(*args: str, cwd: Path | None = None, stdin: str | None = None, env: dict | None = None) -> subprocess.CompletedProcess:
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "GIT_CONFIG_NOSYSTEM": "1", **(env or {})}
    return subprocess.run(list(args), cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", input=stdin, env=env)


def git(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    return run("git", "-c", "user.name=test", "-c", "user.email=test@example.com", "-c", "commit.gpgsign=false",
               "-c", "core.autocrlf=false", *args, cwd=cwd)


class VaultCase(unittest.TestCase):
    """一時フォルダに vault を作るテストの土台。"""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="llm-wiki-test-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.vault = self.tmp / "my-wiki"
        shutil.copytree(TEMPLATE, self.vault)
        # 昇格の条件は専用のテストで確かめる。ほかのテストは 1 件の確認で stable にできる形で書いている
        self.settings(promote={"min_verifications": 1})
        # 雛形の plugin.json の repository は空(vault を作る人が書く)。テストでは書いたものとして扱う
        self.plugin_manifest(repository="https://example.invalid/my-wiki.git")
        self.home = self.tmp / "home"
        self.home.mkdir()

    def settings(self, root: Path | None = None, **changes) -> None:
        """vault の llm-wiki.vault.json の一部を書き換える。"""
        data = json.loads(self.read("llm-wiki.vault.json", root))
        data.update(changes)
        self.write("llm-wiki.vault.json", json.dumps(data, ensure_ascii=False, indent=2) + "\n", root)

    def plugin_manifest(self, root: Path | None = None, **changes) -> None:
        """vault の plugin/.claude-plugin/plugin.json の一部を書き換える。"""
        rel = "plugin/.claude-plugin/plugin.json"
        data = json.loads(self.read(rel, root))
        data.update(changes)
        self.write(rel, json.dumps(data, ensure_ascii=False, indent=2) + "\n", root)

    def write(self, rel: str, text: str, root: Path | None = None) -> Path:
        path = (root or self.vault) / repo_rel(rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8", newline="\n") as f:  # write_text(newline=) は 3.10 以降
            f.write(text)
        return path

    def read(self, rel: str, root: Path | None = None) -> str:
        return ((root or self.vault) / repo_rel(rel)).read_text(encoding="utf-8")

    def add_valid_page(self) -> None:
        self.write("wiki/build/sdk-link.md", PAGE)
        self.write("raw/2026-10-26-sdk-link.md", RAW)

    def lint(self, *args: str, root: Path | None = None) -> subprocess.CompletedProcess:
        vault = root or self.vault
        return run(sys.executable, str(vault / SCRIPTS / "wiki_lint.py"), "--root", str(vault), "--now", NOW, *args)

    def update(self, *args: str, root: Path | None = None) -> subprocess.CompletedProcess:
        vault = root or self.vault
        return run(sys.executable, str(vault / SCRIPTS / "wiki_update.py"), "--root", str(vault), "--now", NOW, *args)

    def setup_script(self, *args: str, stdin: str | None = None, root: Path | None = None) -> subprocess.CompletedProcess:
        # ~/.llm-wiki.json はテストの一時フォルダに置く。コミットの書き手も一時的に決める
        env = {"LLM_WIKI_HOME": str(self.home), "GIT_AUTHOR_NAME": "test", "GIT_AUTHOR_EMAIL": "test@example.com",
               "GIT_COMMITTER_NAME": "test", "GIT_COMMITTER_EMAIL": "test@example.com"}
        return run(sys.executable, str((root or self.vault) / SCRIPTS / "setup.py"), *args, stdin=stdin, env=env)

    def assertFinding(self, result: subprocess.CompletedProcess, level: str, fragment: str) -> None:
        lines = [line for line in result.stdout.splitlines() if line.startswith(level) and fragment in line]
        self.assertTrue(lines, f"{level} に「{fragment}」が無い:\n{result.stdout}{result.stderr}")

    def assertClean(self, result: subprocess.CompletedProcess) -> None:
        bad = [line for line in result.stdout.splitlines() if line.startswith(("ERROR", "WARN"))]
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(bad, [], result.stdout)
