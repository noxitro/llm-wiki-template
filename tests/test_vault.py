"""plugin/scripts/wiki_vault.py(プラグインが使う作業用 clone と一時 worktree)のテスト。

手元の bare リポジトリを vault のリモートにし、テンプレートの plugin/ をプラグインのキャッシュに見立てて実行する。
"""
from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import sys
import unittest
from pathlib import Path

from helpers import PAGE, RAW, VaultCase, git, run

IDENTITY = {"GIT_AUTHOR_NAME": "test", "GIT_AUTHOR_EMAIL": "test@example.com",
            "GIT_COMMITTER_NAME": "test", "GIT_COMMITTER_EMAIL": "test@example.com"}


class VaultScriptCase(VaultCase):
    def setUp(self) -> None:
        super().setUp()
        self.remote = self.tmp / "origin.git"
        self.plugin_manifest(repository=str(self.remote))
        git(self.vault, "init", "-q", "-b", "main")
        git(self.vault, "add", "-A")
        git(self.vault, "commit", "-q", "-m", "schema: 雛形")
        self.assertEqual(git(self.tmp, "clone", "-q", "--bare", str(self.vault), str(self.remote)).returncode, 0)
        # ほかの人の手元(リモートに直接 push する)
        self.other = self.tmp / "other"
        git(self.tmp, "clone", "-q", str(self.remote), str(self.other))
        self.clone = self.home / ".llm-wiki" / "vaults" / "my-wiki"

    # ---- 実行 ----

    def vault_script(self, *args: str, ok: bool = True) -> dict:
        # テンプレートの plugin/ をプラグインのキャッシュに見立てる(clone の中の同じスクリプトに処理が渡る)
        script = self.vault / "plugin" / "scripts" / "wiki_vault.py"
        result = run(sys.executable, str(script), *args, env={"LLM_WIKI_HOME": str(self.home), **IDENTITY})
        if ok:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        try:
            return json.loads(result.stdout)
        except json.JSONDecodeError:
            self.fail(f"JSON でない出力: {result.stdout}{result.stderr}")

    def sync(self, *args: str) -> dict:
        return self.vault_script("sync", *args)["vaults"][0]

    def commit_in(self, path: Path, rel: str, text: str, message: str) -> None:
        self.write(rel, text, path)
        git(path, "add", "--", "vault/wiki", "vault/raw")
        done = git(path, "commit", "-q", "-m", message)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def write_page(self, worktree: Path, name: str = "sdk-link", body: str = "") -> None:
        self.write(f"raw/2026-10-26-{name}.md", RAW, worktree)
        page = PAGE.replace("sdk-link", name).replace("SDK のリンクに要るライブラリ", f"{name} の知見") + body
        self.commit_in(worktree, f"wiki/build/{name}.md", page, f"ingest: {name}")

    def push_from_other(self, rel: str, text: str, message: str) -> None:
        git(self.other, "pull", "-q")
        self.write(rel, text, self.other)
        git(self.other, "add", "-A")
        git(self.other, "commit", "-q", "-m", message)
        self.assertEqual(git(self.other, "push", "-q", "origin", "HEAD:main").returncode, 0)

    def pending(self) -> str | None:
        done = git(self.clone, "rev-parse", "--verify", "-q", "refs/heads/wiki/pending")
        return done.stdout.strip() or None

    def count(self, a: str, b: str) -> int:
        return int(git(self.clone, "rev-list", "--count", f"{a}..{b}").stdout.strip())


class SyncTest(VaultScriptCase):
    def test_sync_clones_detached_and_registers(self):
        entry = self.sync()
        self.assertEqual(entry["path"], self.clone.resolve().as_posix())
        self.assertEqual(entry["bundle"], (self.clone / "vault").resolve().as_posix(), "ページと根拠の場所も返す")
        self.assertTrue(entry["fetched"])
        self.assertEqual(entry["default_branch"], "main")
        self.assertTrue((self.clone / "plugin" / "schema.md").is_file())
        self.assertEqual(git(self.clone, "symbolic-ref", "-q", "HEAD").returncode, 1, "読む位置は detached")
        self.assertEqual(git(self.clone, "for-each-ref", "refs/heads").stdout.strip(), "", "手元の既定ブランチは作らない")
        self.assertEqual(git(self.clone, "config", "core.hooksPath").stdout.strip(), ".githooks")
        config = json.loads((self.home / ".llm-wiki.json").read_text(encoding="utf-8"))
        self.assertEqual(config["default"], "my-wiki")
        self.assertEqual(config["vaults"]["my-wiki"]["url"], str(self.remote))
        self.assertFalse(entry["plugin_outdated"])

    def test_sync_follows_the_remote(self):
        self.sync()
        self.push_from_other("wiki/build/x.md", PAGE, "ingest: ほかの人")
        entry = self.sync()
        self.assertTrue((self.clone / "vault" / "wiki" / "build" / "x.md").is_file())
        self.assertNotIn("rescued", entry["read"], "書いていないのに退けない")

    def test_fetch_failure_still_reads(self):
        self.sync()
        self.remote.rename(self.tmp / "gone.git")
        entry = self.sync()
        self.assertFalse(entry["fetched"])
        self.assertIn("fetch_error", entry)

    def test_dirty_read_tree_is_reported_not_overwritten(self):
        self.sync()
        self.push_from_other("wiki/build/x.md", PAGE, "ingest: ほかの人")
        self.write("plugin/schema.md", "手で変えた\n", self.clone)
        entry = self.sync()
        self.assertTrue(entry["read"]["dirty"])
        self.assertEqual(self.read("plugin/schema.md", self.clone), "手で変えた\n")

    def test_commits_in_the_read_tree_are_rescued(self):
        self.sync()
        self.commit_in(self.clone, "wiki/build/direct.md", PAGE, "ingest: 読む場所で書いてしまった")
        self.push_from_other("wiki/build/x.md", PAGE, "ingest: ほかの人")
        entry = self.sync()
        rescued = entry["read"]["rescued"]
        self.assertTrue(rescued.startswith("wiki/rescue-"))
        self.assertIn("読む場所で書いてしまった", git(self.clone, "log", "-1", "--format=%s", rescued).stdout)

    def test_outdated_plugin_is_reported(self):
        self.sync()
        skill = "plugin/skills/wiki-query/SKILL.md"
        self.write(skill, self.read(skill) + "\n古い版\n")
        self.assertTrue(self.sync()["plugin_outdated"])

    def test_renamed_default_branch_is_followed(self):
        worktree = Path(self.vault_script("begin")["path"]) if self.sync() else None
        self.write_page(worktree, "mine")
        self.vault_script("end", str(worktree))
        git(self.remote, "branch", "-m", "main", "trunk")
        git(self.remote, "symbolic-ref", "HEAD", "refs/heads/trunk")
        entry = self.sync()
        self.assertEqual(entry["default_branch"], "trunk")
        self.assertEqual(entry["pending"], 1, "まだ出していないコミットを見失わない")
        prepared = self.vault_script("submit-prepare")
        self.assertEqual(prepared["state"], "ready")
        self.assertEqual(prepared["default_branch"], "trunk")

    def test_interrupted_clone_is_finished(self):
        self.clone.parent.mkdir(parents=True)
        git(self.clone.parent, "clone", "-q", "--no-checkout", str(self.remote), self.clone.name)
        self.sync()
        self.assertTrue((self.clone / "plugin" / "schema.md").is_file(), "最初の取り出しの前に止まった clone を取り出し直す")

    def test_a_broken_vault_does_not_stop_the_others(self):
        empty = self.tmp / "empty.git"
        git(self.tmp, "init", "-q", "--bare", str(empty))
        config = self.home / ".llm-wiki.json"
        config.write_text(json.dumps({"vaults": {"broken": {"path": "x", "url": str(empty)}}}), encoding="utf-8")
        for _ in range(2):
            entries = {item["id"]: item for item in self.vault_script("sync")["vaults"]}
            self.assertNotIn("error", entries["my-wiki"])
            self.assertIn("error", entries["broken"])

    def test_broken_script_in_the_clone_falls_back_to_the_plugin(self):
        self.sync()
        (self.clone / "plugin" / "scripts" / "wiki_vault.py").write_text("raise SystemExit(3)\n", encoding="utf-8")
        entry = self.sync()
        self.assertEqual(entry["id"], "my-wiki")
        self.assertNotIn("error", entry)
        self.assertIn("leftovers", entry, "プラグインの版が最後まで動いた")

    def test_clone_failure_is_an_error_entry(self):
        self.remote.rename(self.tmp / "gone.git")
        result = run(sys.executable, str(self.vault / "plugin" / "scripts" / "wiki_vault.py"), "sync",
                     env={"LLM_WIKI_HOME": str(self.home), **IDENTITY})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("clone できない", result.stdout)
        self.assertFalse(self.clone.exists())


class WriteTest(VaultScriptCase):
    def setUp(self) -> None:
        super().setUp()
        self.sync()

    def begin(self) -> Path:
        started = self.vault_script("begin")
        self.assertEqual(started["mode"], "worktree")
        self.assertIn("--base", started["lint"])
        self.assertEqual(Path(started["bundle"]), Path(started["path"]) / "vault")
        return Path(started["path"])

    def test_begin_write_end(self):
        worktree = self.begin()
        self.write_page(worktree)
        ended = self.vault_script("end", str(worktree))
        self.assertEqual(ended["stored"], 1)
        self.assertTrue(ended["removed"])
        self.assertFalse(worktree.exists())
        self.assertEqual(self.count("origin/main", "wiki/pending"), 1)
        self.assertTrue((self.clone / "vault" / "wiki" / "build" / "sdk-link.md").is_file(), "読む位置に未提出のページも出る")
        self.assertEqual(git(self.remote, "branch", "--list", "wiki/*").stdout.strip(), "", "push はしない")

    def test_two_sessions_at_once(self):
        first, second = self.begin(), self.begin()
        self.write_page(first, "first")
        self.write_page(second, "second")
        self.vault_script("end", str(first))
        self.vault_script("end", str(second))
        self.assertEqual(self.count("origin/main", "wiki/pending"), 2)
        self.assertTrue((self.clone / "vault" / "wiki" / "build" / "first.md").is_file())
        self.assertTrue((self.clone / "vault" / "wiki" / "build" / "second.md").is_file())

    def test_conflicting_sessions_keep_the_worktree(self):
        first, second = self.begin(), self.begin()
        self.write_page(first, "same", "\n一つ目\n")
        self.write_page(second, "same", "\n二つ目\n")
        self.vault_script("end", str(first))
        failed = self.vault_script("end", str(second), ok=False)
        self.assertEqual(failed["state"], "conflict")
        self.assertEqual(failed["files"], ["vault/wiki/build/same.md"])
        self.assertTrue(second.exists(), "未提出の知見なので消さない")
        self.assertEqual(self.count("origin/main", "wiki/pending"), 1)
        # 競合を解いて rebase を続け、もう一度 end する
        self.write("wiki/build/same.md", PAGE.replace("sdk-link", "same") + "\n一つ目\n\n二つ目\n", second)
        git(second, "add", "--", "vault/wiki")
        self.assertEqual(git(second, "-c", "core.editor=true", "rebase", "--continue").returncode, 0)
        ended = self.vault_script("end", str(second))
        self.assertEqual(ended["stored"], 1)
        self.assertEqual(self.count("origin/main", "wiki/pending"), 2)
        self.assertIn("二つ目", self.read("wiki/build/same.md", self.clone))

    def test_abort_after_a_conflict_can_end_again(self):
        first, second = self.begin(), self.begin()
        self.write_page(first, "same", "\n一つ目\n")
        self.write_page(second, "same", "\n二つ目\n")
        self.vault_script("end", str(first))
        self.assertEqual(self.vault_script("end", str(second), ok=False)["state"], "conflict")
        git(second, "rebase", "--abort")
        again = self.vault_script("end", str(second), ok=False)
        self.assertEqual(again["state"], "conflict", "元の位置から載せ直しをやり直す(履歴の書き換えと見なさない)")

    def test_end_refuses_uncommitted_changes(self):
        worktree = self.begin()
        self.write("wiki/build/draft.md", PAGE, worktree)
        failed = self.vault_script("end", str(worktree), ok=False)
        self.assertIn("コミットしていない変更", failed["error"])
        self.assertTrue(worktree.exists())

    def test_end_without_commits_just_removes(self):
        worktree = self.begin()
        self.assertEqual(self.vault_script("end", str(worktree))["stored"], 0)
        self.assertIsNone(self.pending())

    def test_end_refuses_other_folders(self):
        failed = self.vault_script("end", str(self.tmp), ok=False)
        self.assertIn("一時 worktree でない", failed["error"])

    def test_personal_vault_is_written_directly(self):
        personal = self.tmp / "personal"
        result = self.setup_script("--personal", str(personal))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        started = self.vault_script("begin", "--vault", "personal")
        self.assertEqual(started["mode"], "direct")
        self.assertEqual(Path(started["path"]).resolve(), personal.resolve())


class PendingTest(VaultScriptCase):
    def setUp(self) -> None:
        super().setUp()
        self.sync()
        worktree = Path(self.vault_script("begin")["path"])
        self.write_page(worktree, "mine")
        self.vault_script("end", str(worktree))

    def test_sync_rebases_pending_onto_new_pages(self):
        self.push_from_other("wiki/build/theirs.md", PAGE, "ingest: ほかの人")
        entry = self.sync()
        self.assertEqual(entry["pending"], 1)
        self.assertNotIn("conflict", entry)
        self.assertEqual(self.count("wiki/pending", "origin/main"), 0, "既定ブランチの最新に載せ直す")
        self.assertTrue((self.clone / "vault" / "wiki" / "build" / "theirs.md").is_file())
        self.assertTrue((self.clone / "vault" / "wiki" / "build" / "mine.md").is_file())

    def test_sync_leaves_conflicts_to_submit(self):
        before = self.pending()
        self.push_from_other("wiki/build/mine.md", PAGE + "\nほかの人の版\n", "ingest: 同じページ")
        entry = self.sync()
        self.assertTrue(entry["conflict"])
        self.assertEqual(self.pending(), before)

    def test_submit_then_merge_cleans_pending(self):
        prepared = self.vault_script("submit-prepare")
        self.assertEqual(prepared["state"], "ready")
        self.assertEqual(prepared["commits"], ["ingest: mine"])
        self.assertIn("--content-only", prepared["lint"])
        worktree = Path(prepared["path"])
        branch = prepared["branch"] + "-mine"
        pushed = git(worktree, "push", "-q", "origin", f"HEAD:refs/heads/{branch}")
        self.assertEqual(pushed.returncode, 0, pushed.stdout + pushed.stderr)
        done = self.vault_script("submit-done", str(worktree))
        self.assertTrue(done["removed"])
        self.assertIsNotNone(self.pending(), "マージされるまでは残す(ページが検索から消えないように)")
        # リモートで merge コミットでマージされたことにする
        git(self.other, "fetch", "-q", "origin")
        git(self.other, "merge", "-q", "--no-ff", "-m", "Merge", f"origin/{branch}")
        self.assertEqual(git(self.other, "push", "-q", "origin", "HEAD:main").returncode, 0)
        entry = self.sync()
        self.assertTrue(entry.get("merged"))
        self.assertIsNone(self.pending())

    def test_submit_conflict_is_resolved_in_the_worktree(self):
        mine = PAGE.replace("sdk-link", "mine").replace("SDK のリンクに要るライブラリ", "mine の知見")
        self.push_from_other("raw/2026-10-26-mine.md", RAW, "ingest: 根拠")
        self.push_from_other("wiki/build/mine.md", mine + "\nほかの人の版\n", "ingest: 同じページ")
        prepared = self.vault_script("submit-prepare")
        self.assertEqual(prepared["state"], "conflict")
        self.assertIn("vault/wiki/build/mine.md", prepared["files"])
        worktree = Path(prepared["path"])
        self.write("wiki/build/mine.md", mine + "\nほかの人の版\n\n自分の版\n", worktree)
        self.write("raw/2026-10-26-mine.md", RAW, worktree)
        git(worktree, "add", "--", "vault/wiki", "vault/raw")
        self.assertEqual(git(worktree, "-c", "core.editor=true", "rebase", "--continue").returncode, 0)
        pushed = git(worktree, "push", "-q", "origin", "HEAD:refs/heads/wiki/x")  # pre-push の点検も通る
        self.assertEqual(pushed.returncode, 0, pushed.stdout + pushed.stderr)
        self.vault_script("submit-done", str(worktree))
        self.assertEqual(self.count("origin/main", "wiki/pending"), 1)
        self.assertEqual(git(self.clone, "merge-base", "--is-ancestor", "origin/main", "wiki/pending").returncode, 0)

    def test_submit_with_nothing(self):
        prepared = self.vault_script("submit-prepare")
        git(Path(prepared["path"]), "push", "-q", "origin", "HEAD:main")
        self.vault_script("submit-done", prepared["path"])
        self.sync()
        self.assertEqual(self.vault_script("submit-prepare")["state"], "nothing")

    def test_writes_during_submit_are_kept(self):
        prepared = self.vault_script("submit-prepare")
        self.push_from_other("wiki/build/theirs.md", PAGE, "ingest: ほかの人")
        worktree = Path(self.vault_script("begin")["path"])
        self.write_page(worktree, "later")
        self.vault_script("end", str(worktree))
        self.vault_script("submit-done", prepared["path"])
        subjects = git(self.clone, "log", "--format=%s", "origin/main..wiki/pending").stdout.split("\n")
        self.assertIn("ingest: mine", subjects)
        self.assertIn("ingest: later", subjects)


class LeftoverTest(VaultScriptCase):
    def setUp(self) -> None:
        super().setUp()
        self.sync()

    def age(self, worktree: Path) -> None:
        gitdir = Path(git(worktree, "rev-parse", "--path-format=absolute", "--git-dir").stdout.strip())
        meta = json.loads((gitdir / "llm-wiki.json").read_text(encoding="utf-8"))
        meta["created"] = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=2)).isoformat(timespec="seconds")
        (gitdir / "llm-wiki.json").write_text(json.dumps(meta), encoding="utf-8")

    def test_old_clean_worktrees_are_removed_and_dirty_ones_reported(self):
        clean = Path(self.vault_script("begin")["path"])
        dirty = Path(self.vault_script("begin")["path"])
        fresh = Path(self.vault_script("begin")["path"])
        self.write("wiki/build/draft.md", PAGE, dirty)
        self.age(clean)
        self.age(dirty)
        entry = self.sync()
        self.assertFalse(clean.exists())
        self.assertTrue(dirty.exists(), "書きかけは人が決めるまで消さない")
        self.assertEqual([item["state"] for item in entry["leftovers"]], ["dirty"])
        self.assertTrue(fresh.exists(), "新しいものは、ほかのセッションが使っているかもしれない")
        self.vault_script("discard", str(dirty))
        self.assertFalse(dirty.exists())

    def test_fresh_folders_without_a_record_are_kept(self):
        """作っている途中(記録を書く前)の worktree を、ほかのセッションの sync が消さない。"""
        folder = self.clone.parent.parent / "worktrees" / "my-wiki" / "making"
        folder.mkdir(parents=True)
        self.write("wiki/build/half.md", PAGE, folder)
        self.sync()
        self.assertTrue(folder.exists())
        old = (dt.datetime.now() - dt.timedelta(days=2)).timestamp()
        os.utime(folder, (old, old))
        self.sync()
        self.assertFalse(folder.exists(), "古いものは、消し切れなかった残りとして片付ける")

    def test_stored_then_rebased_is_not_reported(self):
        worktree = Path(self.vault_script("begin")["path"])
        self.write_page(worktree, "kept")
        git(self.clone, "update-ref", "refs/heads/wiki/pending", git(worktree, "rev-parse", "HEAD").stdout.strip())
        self.push_from_other("wiki/build/theirs.md", PAGE, "ingest: ほかの人")
        self.age(worktree)
        entry = self.sync()
        self.assertEqual(entry["leftovers"], [], "載せ直されても中身は wiki/pending にある")
        self.assertFalse(worktree.exists())

    def test_unsaved_commits_are_reported(self):
        worktree = Path(self.vault_script("begin")["path"])
        self.write_page(worktree, "lost")
        self.age(worktree)
        entry = self.sync()
        self.assertEqual([item["state"] for item in entry["leftovers"]], ["unsaved-commits"])
        self.assertTrue(worktree.exists())


if __name__ == "__main__":
    unittest.main()
