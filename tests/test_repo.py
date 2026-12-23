from __future__ import annotations

import os
import socket
import time
import unittest
from pathlib import Path
from unittest import mock

from helpers import WikiTest, evidence, git, page, repo_module, swapped
from llm_wiki.common import WikiError
from llm_wiki.repo import Busy, GitError, Repo, Tree, check_url, file_lock, run_git, wiki_key

ME = ("alice", "alice@example.com")


class UrlTest(unittest.TestCase):
    def test_same_place_same_key(self) -> None:
        for url in ("https://github.com/Acme/team-wiki.git", "git@github.com:acme/team-wiki.git", "ssh://git@github.com/acme/team-wiki", "ssh://git@github.com:22/acme/team-wiki/"):
            self.assertEqual(wiki_key(url), "github.com/acme/team-wiki")
        self.assertNotEqual(wiki_key("https://github.com/acme/other"), wiki_key("https://github.com/acme/team-wiki"))

    def test_urls_from_a_project_are_limited(self) -> None:
        for url in ("https://github.com/a/b", "git@github.com:a/b.git", "ssh://git@host/a/b"):
            self.assertEqual(check_url(url), url)
        for url in ("", "-oProxyCommand=x", "ext::sh -c x", "file:///tmp/x", "http://h/a", "C:/x/y", "/tmp/x", "https://user:pw@h/a", "https://h/a b", "https://-x/a"):
            with self.subTest(url=url):
                self.assertRaises(WikiError, check_url, url)
        self.assertEqual(check_url("file:///tmp/x", trusted=True), "file:///tmp/x")


class RepoTest(WikiTest):
    def repo(self, name: str = "a") -> Repo:
        with swapped(LLM_WIKI_HOME=str(self.world.dir / f"repo-{name}")):
            repo = Repo(self.world.url)
        repo.ensure_clone()
        return repo

    def put(self, repo: Repo, files: dict[str, str | None]) -> Tree:
        tree = Tree(repo, repo.tip())
        for path, text in files.items():
            tree.remove(path) if text is None else tree.write(path, text)
        tree.save("x", ME)
        return tree

    def test_writes_only_what_was_asked(self) -> None:
        repo, before = self.repo(), self.world.files()
        tree = self.put(repo, {"wiki/common/a/b/c.md": "あ\n", "README.md": None})
        self.assertIsNone(repo.push(tree.commit))
        self.assertEqual(sorted(self.world.files()), sorted([*(f for f in before if f != "README.md"), "wiki/common/a/b/c.md"]))
        self.assertEqual(tree.oids, Tree(repo, repo.tip()).oids)
        self.assertEqual(git("log", "-1", "--format=%an %ae %cn %ce", cwd=self.world.remote), "alice alice@example.com alice alice@example.com")

    def test_nothing_changed_makes_no_commit(self) -> None:
        repo = self.repo()
        tree = Tree(repo, repo.tip())
        tree.write("README.md", tree.read("README.md"))
        self.assertFalse(tree.save("x", ME))

    def test_a_folder_disappears_with_its_last_file(self) -> None:
        repo = self.repo()
        self.assertIsNone(repo.push(self.put(repo, {"wiki/net/x/y.md": "1"}).commit))
        self.assertIsNone(repo.push(self.put(repo, {"wiki/net/x/y.md": None, "wiki/net/.gitkeep": None}).commit))
        self.assertFalse([f for f in self.world.files() if f.startswith("wiki/net")])

    def test_names_windows_cannot_use_do_not_block_writing(self) -> None:
        self.world.seed({"why?.md": "x", "wiki/common/aux.md": "x", "wiki/common/a:b.md": "x", "wiki/common/end .md": "x"})
        repo = self.repo()
        self.assertIsNone(repo.push(self.put(repo, {"wiki/common/ok.md": "ok"}).commit))
        self.assertIn("wiki/common/ok.md", self.world.files())
        self.assertIn("why?.md", self.world.files())
        self.assertIsNone(repo.push(self.put(repo, {"why?.md": None}).commit))
        self.assertNotIn("why?.md", self.world.files())

    def test_a_file_and_a_folder_with_one_name(self) -> None:
        self.world.seed({"wiki/common/x": "file"})
        repo = self.repo()
        self.assertRaises(WikiError, self.put, repo, {"wiki/common/x/y.md": "1"})
        self.assertRaises(WikiError, self.put, repo, {"wiki/common": "1"})

    def test_losing_a_race_is_visible_from_the_tip(self) -> None:
        a, b = self.repo("a"), self.repo("b")
        mine, theirs = self.put(a, {"wiki/common/a.md": "a"}), self.put(b, {"wiki/common/b.md": "b"})
        self.assertIsNone(b.push(theirs.commit))
        before = a.tip()
        self.assertTrue(a.push(mine.commit))
        self.assertIsNone(a.sync())
        self.assertNotEqual(a.tip(), before)

    def test_evidence_is_fetched_only_when_read(self) -> None:
        self.world.seed({"wiki/raw/2026/12/22/e-1.md": "根拠\n", "wiki/raw/2026/12/22/e-2.md": "2\n", "wiki/raw/2026/12/22/e-3.md": "3\n"})
        repo = self.repo()
        tree = Tree(repo, repo.tip())
        missing = repo.git("rev-list", "--objects", "--missing=print", "--no-object-names", "--no-walk", repo.tip()).text()
        self.assertIn("?" + tree.oids["wiki/raw/2026/12/22/e-1.md"], missing)
        self.assertEqual(tree.read_many(p for p in tree.paths() if "/raw/" in p), {"wiki/raw/2026/12/22/e-1.md": "根拠\n", "wiki/raw/2026/12/22/e-2.md": "2\n", "wiki/raw/2026/12/22/e-3.md": "3\n"})

    def test_follows_a_renamed_branch_and_a_rewritten_history(self) -> None:
        repo = self.repo()
        git("branch", "-m", "main", "trunk", cwd=self.world.remote)
        self.assertIsNone(repo.sync())
        self.assertEqual(repo.branch, "trunk")
        self.assertIsNone(repo.push(self.put(repo, {"wiki/common/a.md": "a"}).commit))
        self.assertEqual(git("branch", "--format=%(refname:short)", cwd=self.world.remote), "trunk")
        git("update-ref", "refs/heads/trunk", "trunk~1", cwd=self.world.remote)
        self.assertIsNone(repo.sync())
        self.assertEqual(repo.tip(), git("rev-parse", "trunk", cwd=self.world.remote))

    def test_a_broken_copy_is_made_again(self) -> None:
        repo = self.repo()
        self.world.seed({"wiki/common/new.md": "n"})
        (repo.git_dir / "refs/llm-wiki/main.lock").write_text("")
        self.assertIsNone(repo.sync())
        self.assertIn("wiki/common/new.md", Tree(repo, repo.tip()))

    def test_an_unreachable_remote_gives_a_reason(self) -> None:
        repo = self.repo()
        self.world.remote.rename(self.world.dir / "gone")
        self.assertTrue(repo.sync())
        self.assertIn("wiki/index.md", Tree(repo, repo.view()))
        (self.world.dir / "gone").rename(self.world.remote)

    def test_a_silent_server_does_not_hang(self) -> None:
        with socket.socket() as server:
            server.bind(("127.0.0.1", 0))
            server.listen(5)
            started = time.monotonic()
            self.assertRaises(GitError, run_git, ["ls-remote", f"http://127.0.0.1:{server.getsockname()[1]}/x.git"], timeout=2)
            self.assertLess(time.monotonic() - started, 15)

    def test_the_lock_waits_and_then_gives_up(self) -> None:
        path = self.world.dir / "lock"
        with file_lock(path, 1):
            with self.assertRaises(Busy):
                with file_lock(path, 0.3):
                    pass
        with file_lock(path, 0.3):
            pass

    def test_foreign_git_variables_are_ignored(self) -> None:
        repo = self.repo()
        with swapped(GIT_DIR=str(self.world.dir), GIT_INDEX_FILE=os.devnull):
            self.assertTrue(repo.tip())


class PushTest(WikiTest):
    def test_checks_before_a_push_have_a_folder_to_work_in(self) -> None:
        """PC の push 前の検査が `git rev-parse --show-toplevel` を使っても、動く。"""
        a = self.world.pc("alice")
        a.write(evidence(), page())
        real, seen = repo_module.run_git, []

        def run_git(args, cwd=None, **kwargs):
            if "push" in args:
                seen.append(real([*args[:args.index("push")], "rev-parse", "--show-toplevel"], cwd=cwd).text())
            return real(args, cwd=cwd, **kwargs)

        with mock.patch.object(repo_module, "run_git", run_git):
            a.write(evidence("two"), page("common/two", title="別の話", keywords="two", body="**要点**: 別。[^two]"))
        self.assertEqual([Path(p).resolve() for p in seen], [(a.repo.dir / "worktree").resolve()])
        self.assertEqual(list((a.repo.dir / "worktree").iterdir()), [])


if __name__ == "__main__":
    unittest.main()
