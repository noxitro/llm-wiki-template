from __future__ import annotations

import os
import re
import shutil
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from helpers import WikiTest, evidence, git, page, repo_module, swapped
from llm_wiki.common import WikiError, write_json
from llm_wiki.repo import VIEW, Busy, Done, GitError, Repo, Tree, Unreadable, check_url, file_lock, run_git, ssh_env, wiki_key

ME = ("alice", "alice@example.com")


class UrlTest(unittest.TestCase):
    def test_same_place_same_key(self) -> None:
        for url in ("https://github.com/Acme/team-wiki.git", "git@github.com:acme/team-wiki.git", "ssh://git@github.com/acme/team-wiki", "ssh://git@github.com:22/acme/team-wiki/"):
            self.assertEqual(wiki_key(url), "github.com/acme/team-wiki")
        self.assertNotEqual(wiki_key("https://github.com/acme/other"), wiki_key("https://github.com/acme/team-wiki"))

    def test_urls_from_a_project_are_limited(self) -> None:
        for url in ("https://github.com/a/b", "git@github.com:a/b.git", "ssh://git@host/a/b"):
            self.assertEqual(check_url(url), url)
        for url in ("", "-oProxyCommand=x", "ext::sh -c x", "file:///tmp/x", "http://h/a", "C:/x/y", "/tmp/x", "https://user:pw@h/a", "https://h/a b", "https://-x/a",
                    "https://[::1/a", "https://h:99999999/a", "ssh://h:-oProxyCommand=x/a", "https://h/a\nb", "https://h/\ud800"):
            with self.subTest(url=url):
                self.assertRaises(WikiError, check_url, url)
        self.assertEqual(check_url("file:///tmp/x", trusted=True), "file:///tmp/x")


class PlaceTest(unittest.TestCase):
    # 印の先頭の 8 桁が同じになる、別々の wiki
    MINE, OTHER = "https://example.com/a36439/team-wiki", "https://example.org/b13923/team-wiki"

    def setUp(self) -> None:
        self.home = Path(tempfile.mkdtemp(prefix="llm-wiki-test-"))
        self.addCleanup(shutil.rmtree, self.home)

    def place(self, url: str) -> Path:
        with swapped(LLM_WIKI_HOME=str(self.home)):
            return Repo(url).dir

    def test_two_wikis_never_share_a_copy(self) -> None:
        self.assertNotEqual(self.place(self.MINE), self.place(self.OTHER))
        self.assertEqual(self.place(self.MINE), self.place("git@example.com:a36439/team-wiki.git"))
        write_json(self.place(self.MINE) / "state.json", {"url": self.OTHER})
        self.assertRaises(WikiError, self.place, self.MINE)

    def test_a_state_in_an_unknown_shape_does_not_stop_the_wiki(self) -> None:
        place = self.place(self.MINE)
        for data in ({"url": 5}, {}, []):
            write_json(place / "state.json", data)
            self.assertEqual(self.place(self.MINE), place)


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

    def test_one_missing_text_does_not_hide_the_rest(self) -> None:
        """git は、取り寄せられないものが 1 つあると、そこで終わる。その後ろにある、手元の分は読む。"""
        files = {f"wiki/common/{name}.md": name * 9 for name in "abcde"}
        self.world.seed(files)
        repo = self.repo()
        tree = Tree(repo, repo.tip())
        have = [f"wiki/common/{name}.md" for name in "bd"]
        self.assertEqual(len(tree.read_many(have)), 2)
        away = self.world.remote.with_name("away.git")
        self.world.remote.rename(away)
        self.addCleanup(away.rename, self.world.remote)
        self.assertEqual(tree.read_many(files), {path: files[path] for path in have})
        self.assertEqual(tree.read_many(["wiki/common/a.md"]), {})

    def test_a_server_that_never_answers(self) -> None:
        """つながったまま返事が来ないと、時間切れになる。取り寄せられなかったのと同じに扱い、同じコマンドの間は、もう待たない。"""
        files = {f"wiki/common/{name}.md": name * 9 for name in "abc"}
        self.world.seed(files)
        repo = self.repo()
        tree, real = Tree(repo, repo.tip()), Repo.git
        self.assertEqual(len(tree.read_many(["wiki/common/b.md"])), 1)
        lost = tree.oids["wiki/common/a.md"].encode()

        waits = []

        def slow(repo: Repo, *args: str, **kwargs) -> Done:
            if "fetch" not in args and not (args == ("cat-file", "--batch") and lost in kwargs["data"]):
                return real(repo, *args, **kwargs)
            waits.append(args)
            raise GitError(args, -1, "180 秒待っても終わらなかった")

        with mock.patch.object(Repo, "git", slow):
            for wanted in (files, ["wiki/common/a.md"], files):
                self.assertEqual(tree.read_many(wanted), {p: files[p] for p in wanted if p == "wiki/common/b.md"})
            self.assertEqual(len(waits), 1)
            self.assertRaises(Unreadable, tree.read_all, files)
            repo.stalled = False
            self.assertEqual((tree.read_many(["wiki/common/a.md"]), len(waits)), ({}, 2))
        repo.stalled = False
        self.assertEqual(tree.read_many(files), files)

    def test_history_needs_no_texts(self) -> None:
        """名前の読み替え(.mailmap)や、その人の git の設定で、履歴を読むのに、取り寄せていない中身が要るようにしない。"""
        self.world.seed({".mailmap": "Alice <alice@example.com> <a@example.com>\n", "wiki/common/a.md": "a\n" * 9})
        self.world.seed({"wiki/common/a.md": None, "wiki/common/b.md": "a\n" * 9 + "b\n"})
        repo = self.repo()
        away = self.world.remote.with_name("away.git")
        self.world.remote.rename(away)
        self.addCleanup(away.rename, self.world.remote)
        git("config", "log.follow", "true", cwd=repo.git_dir)
        self.assertEqual(len(repo.log("--format=%H", repo.tip(), "--", "wiki/common/b.md", check=True).split()), 1)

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

    def test_folders_whose_names_have_a_newline(self) -> None:
        """名前を 1 行に 1 つずつ git に渡すと、ずれて、別のフォルダの中身を取り違える。"""
        odd = {"wiki/common/two\nlines/x.md": "x", "wiki/common/two\nlines/y.md": "y", "wiki/common/two\nlines/deep/z.md": "z", "wiki/a\n\nb/v.md": "v"}
        self.world.seed(odd)
        repo = self.repo()
        before = Tree(repo, repo.tip()).paths()
        gone = {"wiki/common/two\nlines/x.md", "wiki/a\n\nb/v.md"}
        self.assertIsNone(repo.push(self.put(repo, {**dict.fromkeys(gone), "wiki/common/two\nlines/new.md": "new", "wiki/net/ok.md": "ok"}).commit))
        self.assertEqual(set(Tree(repo, repo.tip()).paths()), set(before) - gone | {"wiki/common/two\nlines/new.md", "wiki/net/ok.md"})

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

    def test_a_rename_just_before_a_push_makes_no_old_branch(self) -> None:
        repo = self.repo()
        tree = self.put(repo, {"wiki/common/a.md": "a"})
        git("branch", "-m", "main", "trunk", cwd=self.world.remote)
        self.assertRegex(repo.push(tree.commit), r"\[rejected\]")
        self.assertEqual(git("branch", "--format=%(refname:short)", cwd=self.world.remote), "trunk")

    def test_never_pushes_over_what_it_did_not_build_on(self) -> None:
        a, b = self.repo("a"), self.repo("b")
        mine = self.put(a, {"wiki/common/a.md": "a"})
        self.assertIsNone(b.push(self.put(b, {"wiki/common/b.md": "b"}).commit))
        self.assertIsNone(a.sync())
        self.assertRegex(a.push(mine.commit), r"\[rejected\]")
        self.assertIn("wiki/common/b.md", self.world.files())

    def test_a_remote_made_again_from_nothing(self) -> None:
        """履歴を捨てるために空で作り直したリポジトリへ、この PC に残っている前の履歴を出さない。"""
        repo = self.repo()
        self.assertIsNone(repo.push(self.put(repo, {"wiki/common/old.md": "捨てる文"}).commit))
        self.world.make_remote()
        self.assertIsNone(repo.sync())
        self.assertIsNone(repo.tip())
        self.assertIsNone(repo.push(self.put(repo, {"wiki/common/new.md": "n"}).commit))
        self.assertEqual((self.world.files(), self.world.commits()), (["wiki/common/new.md"], 1))

    def test_a_broken_tree_is_fetched_again(self) -> None:
        """リモートが進まなくても直る。書いた直後に電源が落ちると、最後のコミットの中身が空になることがある。"""
        repo = self.repo()
        self.assertIsNone(repo.push(self.put(repo, {"wiki/common/a.md": "a"}).commit))
        oid = repo.git("rev-parse", repo.tip() + "^{tree}").text()
        broken = repo.git_dir / "objects" / oid[:2] / oid[2:]
        broken.chmod(0o600)
        broken.write_bytes(b"")
        self.assertIsNone(repo.sync())
        self.assertIn("wiki/common/a.md", Tree(repo, repo.tip()))
        # つながらなければ、直せないので、理由を伝える
        with mock.patch.object(repo, "_rows", side_effect=GitError(("ls-tree",), 128, "fatal: not a tree object")), mock.patch.object(repo, "_clone", side_effect=OSError("x")):
            with self.assertRaisesRegex(GitError, "not a tree object"):
                Tree(repo, repo.tip())

    def test_a_head_that_points_at_no_branch(self) -> None:
        """空なのではない。写しを捨てず、本当の理由を伝える。"""
        repo = self.repo()
        self.assertIsNone(repo.push(self.put(repo, {"wiki/common/a.md": "a"}).commit))
        tip = repo.tip()
        git("update-ref", "refs/heads/trunk", "main", cwd=self.world.remote)
        git("update-ref", "-d", "refs/heads/main", cwd=self.world.remote)
        self.assertIn("既定ブランチが、無いブランチを指している", repo.sync())
        self.assertIn("既定ブランチが、無いブランチを指している", self.repo("b").sync())
        self.assertEqual(repo.tip(), tip)
        git("symbolic-ref", "HEAD", "refs/heads/trunk", cwd=self.world.remote)
        self.assertIsNone(repo.sync())
        self.assertEqual((repo.tip(), repo.branch), (tip, "trunk"))

    def test_a_broken_page_is_fetched_again(self) -> None:
        for broken in (b"", b"\0" * 100, None):  # None は、途中で切れたもの
            with self.subTest(broken=broken):
                repo = self.repo()
                text = f"{broken!r}" + "a" * 3000
                self.assertIsNone(repo.push(self.put(repo, {"wiki/common/a.md": text}).commit))
                oid = Tree(repo, repo.tip()).oids["wiki/common/a.md"]
                path = repo.git_dir / "objects" / oid[:2] / oid[2:]
                path.chmod(0o600)
                path.write_bytes(path.read_bytes()[:30] if broken is None else broken)
                self.assertEqual(Tree(repo, repo.tip()).read("wiki/common/a.md"), text)

    def test_a_broken_file_is_put_again(self) -> None:
        """git は、同じ番号のファイルがあれば、壊れていても置き直さない。"""
        for n, broken in enumerate((b"", b"\0" * 100, None)):  # None は、途中で切れたもの
            with self.subTest(broken=broken):
                repo, path, text = self.repo(str(n)), f"wiki/raw/2026/12/22/log-{n}.md", f"{n}" + "a" * 3000
                self.put(repo, {path: text})
                for file in (repo.git_dir / "objects").glob("??/*"):
                    file.chmod(0o600)
                    file.write_bytes(file.read_bytes()[:30] if broken is None else broken)
                self.assertIsNone(repo.push(self.put(repo, {path: text}).commit))
                self.assertEqual(git("show", f"main:{path}", cwd=self.world.remote), text)

    def test_a_copy_mended_while_waiting_is_not_made_again(self) -> None:
        repo = self.repo()
        self.assertIsNone(repo.push(self.put(repo, {"wiki/common/a.md": "a"}).commit))
        real, broken = repo._rows, [GitError(("ls-tree",), 128, "fatal: not a tree object")]

        def rows(commit, *options):
            if broken:
                raise broken.pop()
            return real(commit, *options)

        with mock.patch.object(repo, "_rows", rows), mock.patch.object(repo, "_clone") as clone:
            self.assertIn("wiki/common/a.md", Tree(repo, repo.tip()))
            broken += [GitError(("ls-tree",), 128, "fatal: not a tree object")] * 2
            with self.assertRaises(GitError):  # 読む位置でなくなったコミットは、作り直しても戻らない
                Tree(repo, "0" * 40)
        clone.assert_not_called()

    def test_a_broken_copy_is_made_again(self) -> None:
        repo = self.repo()
        self.world.seed({"wiki/common/new.md": "n"})
        (repo.git_dir / "refs/llm-wiki/main.lock").write_text("")
        self.assertIsNone(repo.sync())
        self.assertIn("wiki/common/new.md", Tree(repo, repo.tip()))

    def test_the_copy_stays_when_a_new_one_cannot_be_made(self) -> None:
        """取り込みも作り直しも途中で切れる回線で、手元にある分まで失わない。"""
        repo, real = self.repo(), repo_module.run_git
        self.world.seed({"wiki/common/new.md": "n"})
        before = repo.tip()

        def cut(args, *rest, **kwargs):
            args = list(args)
            if "clone" in args:
                raise GitError(("clone",), 128, "fatal: early EOF")
            return Done(128, b"", b"error: RPC failed\nfatal: early EOF") if "fetch" in args else real(args, *rest, **kwargs)

        with mock.patch.object(repo_module, "run_git", cut):
            self.assertIn("early EOF", repo.sync())
        self.assertEqual((repo.tip(), list(repo.dir.glob("clone-*"))), (before, []))
        self.assertIsNone(repo.sync())
        self.assertIn("wiki/common/new.md", Tree(repo, repo.tip()))
        # 写しとみなせないほど壊れたものも、作り直せる
        (repo.git_dir / "HEAD").unlink()
        repo.ensure_clone()
        self.assertIn("wiki/common/new.md", Tree(repo, repo.tip()))

    def test_a_lock_file_left_by_a_stopped_git(self) -> None:
        repo = self.repo()
        tree = self.put(repo, {"wiki/common/a.md": "a"})
        repo.outbox.mkdir()
        waiting = repo.outbox / "x.json"
        waiting.write_text("{}")
        left = repo.git_dir / f"{VIEW}.lock"
        left.write_text("")
        self.assertRaises(GitError, repo.set_view, tree.commit)  # 今、ほかの git が使っているのかもしれない
        os.utime(left, (time.time() - 60,) * 2)
        repo.set_view(tree.commit)
        self.assertEqual(repo.view(), tree.commit)
        # 読む位置を消せなくても、重ねる分が無くなれば main を読む
        left.write_text("")
        repo.set_view(None)
        waiting.unlink()
        self.assertEqual(repo.view(), repo.tip())
        # 公開した後に、手元の main を進められないまま止まらない
        main = repo.git_dir / "refs/llm-wiki/main.lock"
        main.write_text("")
        os.utime(main, (time.time() - 60,) * 2)
        self.assertIsNone(repo.push(tree.commit))
        self.assertEqual(repo.tip(), tree.commit)

    def test_a_wrong_url_in_the_copy_is_mended(self) -> None:
        # 登録した URL が変わったが(同じ場所の、別の書き方)、途中で止まった git の鍵が残っている / 写しに書いてある URL だけが違う
        for before, locked in ((self.world.url.removesuffix(".git"), True), (self.world.url, False)):
            with self.subTest(locked=locked):
                repo = self.repo()
                repo.git("remote", "set-url", "origin", (self.world.dir / "gone.git").as_uri())
                repo.update_state(url=before)
                if locked:
                    (repo.git_dir / "config.lock").write_text("")
                self.assertIsNone(repo.sync())
                self.assertEqual((repo.git("config", "--get", "remote.origin.url").text(), repo.state()["url"]), (self.world.url, self.world.url))
                self.assertIn("wiki/index.md", Tree(repo, repo.tip()))

    def test_a_torn_pack_is_never_read(self) -> None:
        """git は、壊れた pack の中のものを読むと、同じものの取り寄せを繰り返して、戻らないことがある。"""
        self.world.seed({"wiki/common/a.md": "a" * 3000})
        hole = lambda b: b[:20] + bytes(len(b) - 40) + b[-20:]  # 頭と終わりは無事
        for n, (suffix, tear) in enumerate((s, t) for t in (lambda b: b"", lambda b: bytes(len(b)), lambda b: b[:len(b) // 2], hole) for s in (".pack", ".idx")):
            with self.subTest(n=n):
                repo = self.repo()
                self.assertTrue(Tree(repo, repo.tip()).read("wiki/common/a.md"))
                packs = sorted((repo.git_dir / "objects/pack").glob("*" + suffix), key=lambda f: f.stat().st_size)
                self.assertEqual(len(packs), 2)  # 写しを作ったときのものと、読んだときに取り寄せたもの
                torn = packs[n // 2 % 2]
                torn.chmod(0o600)
                torn.write_bytes(tear(torn.read_bytes()))
                again = self.repo()
                self.assertIsNone(again.tip())
                self.assertIsNone(again.sync())
                self.assertTrue(Tree(again, again.tip()).read("wiki/common/a.md"))

    def test_a_history_that_cannot_be_compared(self) -> None:
        """前に出したコミットが壊れていると、比べられない。「先端が進んだ」と取り違えて、だれも書いていないのに、出せないままにしない。"""
        repo, git_, clone, made = self.repo(), Repo.git, Repo._clone, []
        tree = self.put(repo, {"wiki/common/a.md": "a"})
        with (mock.patch.object(Repo, "git", lambda r, *args, **kwargs: Done(128, b"", b"fatal: bad object") if args[0] == "merge-base" and not made else git_(r, *args, **kwargs)),
              mock.patch.object(Repo, "_clone", lambda r: made.append(clone(r)))):
            self.assertRegex(repo.push(tree.commit), r"\[rejected\]")
            self.assertIsNone(repo.push(self.put(repo, {"wiki/common/a.md": "a"}).commit))
        self.assertEqual(len(made), 1)

    def test_a_silent_server_does_not_keep_anyone_waiting(self) -> None:
        """写しを作るのは、相手が返事をしないと何分も待つ。先に、短く確かめる。"""
        repo, real = self.repo(), run_git
        (repo.git_dir / "config").write_bytes(b"")

        def silent(args, *rest, **kwargs):
            self.assertNotIn("clone", args)
            if "ls-remote" in args and "origin" not in args:
                self.assertLessEqual(kwargs["timeout"], 30)
                raise GitError(tuple(args), -1, "終わらなかった")
            return real(args, *rest, **kwargs)

        with mock.patch.object(repo_module, "run_git", silent):
            self.assertIn("終わらなかった", repo.sync())
            with self.assertRaisesRegex(GitError, "終わらなかった"):  # 初めて使うとき
                self.repo("b")
        self.assertIsNone(repo.sync())
        self.assertIn("wiki/index.md", Tree(repo, repo.tip()))

    def test_a_remade_copy_uses_the_ssh_the_person_uses(self) -> None:
        with swapped(**self.person("[core]\n\tsshCommand = ssh -i work\n")):
            repo = self.repo()
            ssh_env.cache_clear()
            (repo.git_dir / "config").write_bytes(b"\0" * 300)  # ここからは、その人の設定も読めない
            self.assertIsNone(repo.sync())
            self.assertIn("ssh -i work", ssh_env(repo.url, repo.git_dir).get("GIT_SSH_COMMAND", ""))

    def person(self, settings: str) -> dict[str, str | None]:
        """その人の git の設定が settings だけになる環境変数。"""
        home = self.world.dir / "person"
        home.mkdir(exist_ok=True)
        (home / ".gitconfig").write_text(settings, encoding="utf-8")
        ssh_env.cache_clear()
        self.addCleanup(ssh_env.cache_clear)
        return {"HOME": str(home), "XDG_CONFIG_HOME": None, "GIT_CONFIG_GLOBAL": None, "GIT_CONFIG_NOSYSTEM": "1", "GIT_SSH": None, "GIT_SSH_COMMAND": None}

    def test_the_settings_of_the_person_do_not_matter(self) -> None:
        with swapped(**self.person("[clone]\n\tdefaultRemoteName = upstream\n[i18n]\n\tcommitEncoding = cp932\n\tlogOutputEncoding = cp932\n")):
            repo = self.repo()
            self.world.seed({"wiki/common/new.md": "n"})
            self.assertIsNone(repo.sync())
            tree = Tree(repo, repo.tip())
            tree.write("wiki/common/a.md", "a")
            tree.save("日本語の題", ME)
            self.assertIsNone(repo.push(tree.commit))
            self.assertEqual(repo.log("-1", "--format=%s", tree.commit).strip(), "日本語の題")
        self.assertNotRegex(git("cat-file", "-p", "main", cwd=self.world.remote), r"(?m)^encoding ")

    def test_no_window_asks_for_a_password(self) -> None:
        """Git Bash は、入力の窓を出すプログラムを SSH_ASKPASS に入れている。その人が決めたものは、鍵を返すプログラムかもしれないので、今までどおり使う。"""
        asked, ask, window = (self.world.dir / name for name in ("asked", "ask.sh", "git-askpass"))
        for program in (ask, window):
            program.write_text(f"#!/bin/sh\necho \"$1\" >> '{asked.as_posix()}'\necho x\n", encoding="utf-8", newline="\n")
            program.chmod(0o755)
        theirs = f"[core]\n\taskPass = {ask.as_posix()}\n"
        for settings, given, code in (("", {"SSH_ASKPASS": str(window)}, 128), ("", {"SSH_ASKPASS": str(ask)}, 0), ("", {"GIT_ASKPASS": str(ask)}, 0), (theirs, {"SSH_ASKPASS": str(window)}, 0)):
            asked.unlink(missing_ok=True)
            with self.subTest(settings=settings, given=given), swapped(**{**self.person(settings), "SSH_ASKPASS": None, "GIT_ASKPASS": None, **given}):
                got = run_git(["credential", "fill"], data=b"protocol=https\nhost=example.invalid\n\n", check=False)
                self.assertEqual((got.code, asked.exists()), (code, not code))

    def test_uses_the_ssh_the_person_uses(self) -> None:
        ours, batch = "[core]\n\tsshCommand = ssh -i work\n", " -oBatchMode=yes"

        def used(settings: str = "", url: str = "git@github.com:acme/wiki.git", **env: str) -> str:
            with swapped(**{**self.person(settings), **env}):
                return ssh_env(url).get("GIT_SSH_COMMAND", "")

        self.assertEqual(used(), "")
        self.assertEqual(used(ours), "ssh -i work" + batch)
        self.assertEqual(used(GIT_SSH="C:/Program Files/OpenSSH/ssh.exe"), "'C:/Program Files/OpenSSH/ssh.exe'" + batch)
        self.assertEqual(used(GIT_SSH="C:/PuTTY/plink.exe"), "C:/PuTTY/plink.exe")
        self.assertEqual(used(ours, GIT_SSH_COMMAND="ssh -v"), "")  # この環境変数は、そのまま git に渡る
        if [int(n) for n in re.findall(r"\d+", git("--version", cwd=self.world.dir))[:2]] >= [2, 36]:
            (self.world.dir / "acme").write_text(ours, encoding="utf-8")
            by_url = f'[includeIf "hasconfig:remote.*.url:git@github.com:acme/**"]\n\tpath = {(self.world.dir / "acme").as_posix()}\n'
            self.assertEqual((used(by_url), used(by_url, "git@github.com:other/wiki.git")), ("ssh -i work" + batch, ""))
        # 外とつなぐどの操作にも渡る
        real, given = repo_module.run_git, {}

        def run_git(args, *rest, **kwargs):
            args = list(args)
            given.update({a: (kwargs.get("env") or {}).get("GIT_SSH_COMMAND") for a in args if a in ("clone", "ls-remote", "fetch", "push")})
            return real(args, *rest, **kwargs)

        with swapped(**self.person(ours)), mock.patch.object(repo_module, "run_git", run_git):
            repo = self.repo("ssh")
            self.world.seed({"wiki/common/new.md": "n"})
            self.assertIsNone(repo.sync())
            self.assertIsNone(repo.push(self.put(repo, {"wiki/common/a.md": "a"}).commit))
        self.assertEqual(given, dict.fromkeys(("clone", "ls-remote", "fetch", "push"), "ssh -i work" + batch))

    def test_the_reason_is_not_the_closing_words_of_git(self) -> None:
        said = "git@github.com: Permission denied (publickey).\r\nfatal: Could not read from remote repository.\n\nPlease make sure you have the correct access rights\nand the repository exists.\n"
        self.assertEqual(str(GitError(("--git-dir=x", "-c", "a.b=c", "fetch", "origin"), 128, said)), "git fetch が失敗した: git@github.com: Permission denied (publickey).")
        locked = "fatal: Unable to create 'x.lock': File exists."
        advice = "\n\nAnother git process seems to be running in this repository, e.g.\nan editor opened by 'git commit'. Please make sure all processes\nare terminated then try again.\n"
        for given, shown in ((locked + advice, locked), ("a\nb\nerror: c\nfatal: d\n", "b\nerror: c\nfatal: d"), ("a\nb\nc\nd\n", "b\nc\nd"), ("", "128")):
            self.assertEqual(str(GitError(("fetch",), 128, given)), f"git fetch が失敗した: {shown}")
        repo, real = self.repo(), run_git
        with mock.patch.object(repo_module, "run_git", lambda args, *rest, **kwargs: Done(128, b"", said.encode()) if "ls-remote" in args else real(args, *rest, **kwargs)):
            self.assertEqual(repo.sync(), "git@github.com: Permission denied (publickey).")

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

    def test_the_lock_is_held_by_one_thread(self) -> None:
        """同じ Repo を 2 つのスレッドで使っても、片方が持っている間は、もう片方は待つ(持っているスレッドは、重ねて取れる)。"""
        repo, got = self.repo(), []

        def other() -> None:
            try:
                with repo.lock(0.3):
                    got.append("取れた")
            except Busy:
                got.append("待った")
        for held in (True, False):
            thread = threading.Thread(target=other)
            if held:
                with repo.lock(), repo.lock():
                    thread.start()
                    thread.join()
            else:
                thread.start()
                thread.join()
        self.assertEqual(got, ["待った", "取れた"])

    def test_missing_contents_come_in_one_trip(self) -> None:
        """git の版が古くても新しくても、手元に無い中身を、1 件ずつでなく、まとめて取りに行く。"""
        self.world.seed({f"wiki/raw/2026/12/01/log{i}-1111111{i}.md": f"出力 {i}\n" for i in range(6)})
        for version in ((2, 31), repo_module.git_version()):
            with self.subTest(version), swapped(LLM_WIKI_HOME=str(self.world.dir / f"home-{version[1]}")), mock.patch.object(repo_module, "git_version", return_value=version):
                repo = Repo(self.world.url)
                repo.ensure_clone()
                with repo.lock():
                    repo.sync()
                tree, real, fetched = Tree(repo, repo.tip()), repo_module.run_git, []

                def run_git(args, *more, **kwargs):
                    fetched.extend(a for a in args if a == "fetch")
                    return real(args, *more, **kwargs)
                paths = [p for p in tree.paths() if "/raw/" in p]
                with mock.patch.object(repo_module, "run_git", run_git):
                    texts = tree.read_many(paths)
                self.assertEqual(sorted(texts.values()), [f"出力 {i}\n" for i in range(6)])
                self.assertEqual(len(fetched), 1)
                with mock.patch.object(repo_module, "run_git", run_git):
                    tree.read_many(paths)
                self.assertEqual(len(fetched), 1, "手元にある分は、取りに行かない")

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
