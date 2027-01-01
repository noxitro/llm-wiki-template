from __future__ import annotations

import http.server
import os
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from helpers import WikiTest, evidence, git, page, repo_module, swapped
from llm_wiki import draft
from llm_wiki.browse import process
from llm_wiki.common import WikiError, write_json
from llm_wiki.repo import EMPTIED, NEXT, REWRITTEN, VIEW, Busy, Done, GitError, Repo, Tree, Unreadable, check_url, file_lock, open_to_all, reason, run_git, ssh_env, wiki_key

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


class FolderTest(WikiTest):
    """この PC に残すフォルダ。"""

    def test_who_can_open_them(self) -> None:
        """Windows では、許可を絞らない(管理者として動かした回が作ると、ふだんの回が入れない)。ほかでは、本人だけが入れる。"""
        def icacls(path: Path, *args: str) -> bytes:
            return subprocess.run(["icacls", str(path), *args], capture_output=True, check=True).stdout

        def check(made: Path) -> None:
            if os.name == "nt":  # 親に足した許可が付いているかで見る(引き継いだ印の `(I)` は、Windows Server 2025 では付かないことがある)
                self.assertIn(b"(RX)", icacls(made))
            else:
                self.assertEqual(made.stat().st_mode & 0o777, 0o700)
        pc = self.world.pc("alice")
        pc.work, top = "one", pc.home / ".llm-wiki"
        top.mkdir()
        if os.name == "nt":
            icacls(top, "/grant", "*S-1-5-11:(OI)(CI)(RX)")
        pc.guide("ingest")
        for made in (pc.home / draft.INBOX, pc.repo.git_dir if os.name == "nt" else pc.repo.dir):  # 下書きを置く所と、wiki の写し(ほかでは、その外側のフォルダで守る)
            with self.subTest(made=made.name):
                check(made)
        with mock.patch.object(process, "elsewhere", return_value=""), mock.patch.object(process, "_spawn", side_effect=WikiError("起動はしない")):
            for command in (("browse", "--no-open"), ("settings", "--no-open"), ("settings", "--panel")):  # 閲覧の画面と、設定の画面
                with self.subTest(command=command):
                    shutil.rmtree(top / "browse", ignore_errors=True)
                    self.assertIn("起動はしない", pc.wiki(*command))
                    check(top / "browse")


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

    def test_follows_a_renamed_branch(self) -> None:
        repo = self.repo()
        git("branch", "-m", "main", "trunk", cwd=self.world.remote)
        self.assertIsNone(repo.sync())
        self.assertEqual(repo.branch, "trunk")
        self.assertIsNone(repo.push(self.put(repo, {"wiki/common/a.md": "a"}).commit))
        self.assertEqual(git("branch", "--format=%(refname:short)", cwd=self.world.remote), "trunk")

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
        self.assertEqual((repo.sync(), repo.rewritten()), (REWRITTEN, EMPTIED))
        self.assertEqual(Tree(repo, repo.tip()).read("wiki/common/old.md"), "捨てる文", "合わせるまでは、前の分を読める")
        self.assertIsNone(repo.follow(EMPTIED))
        self.assertIsNone(repo.sync())
        self.assertIsNone(repo.tip())
        self.assertFalse(repo.unsure())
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
              mock.patch.object(Repo, "_clone", lambda r, agreed=None: made.append(clone(r, agreed)))):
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

    def test_the_login_of_the_person_is_used_when_the_copilot_app_gives_none(self) -> None:
        """Copilot のアプリは、git の資格情報の渡し方を、自分のものに替える。答えなければ、その人がいつも使うもので、もう一度試す。"""
        tools = self.world.dir / "tools"
        tools.mkdir()
        for name, answer in (("copilot", '[ "$1" = get ] && [ -n "$APP_SAYS" ] && printf "username=app\\npassword=x\\n"; echo "no account for host" >&2'), ("other", "exit 0")):
            program = tools / f"git-credential-{name}"
            program.write_text(f"#!/bin/sh\n{answer}\n", encoding="utf-8", newline="\n")
            program.chmod(0o755)
        theirs = '[credential "https://example.invalid"]\n\thelper = "!f() { echo \\"username=me$GH_TOKEN\\"; echo password=$(git config x.y); }; f"\n'

        def user(given: str, settings: str = theirs, **env: str) -> str:
            with swapped(**{**self.person(settings), "SSH_ASKPASS": None, "GIT_ASKPASS": None, "APP_SAYS": None, "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}", "GH_TOKEN": "-app", "GIT_CONFIG_PARAMETERS": given, **env}):
                done = run_git(["credential", "fill"], data=b"protocol=https\nhost=example.invalid\n\n", check=False)
                return " ".join(ln for ln in done.text().splitlines() if ln.startswith(("username=", "password="))) or done.why()

        place = "credential.https://example.invalid.helper"
        for given in (f"'{place}=' '{place}=copilot' 'x.y=it'\\''s'", f"'{place}'='' '{place}'='copilot' 'x.y'='it'\\''s'", "'x.y=it'\\''s' 'credential.helper=' 'credential.helper=copilot'"):
            with self.subTest(given):
                self.assertEqual(user(given, APP_SAYS="1"), "username=app password=x", "アプリが答えたら、それを使う")
                self.assertEqual(user(given), "username=me password=it's", "ほかの設定は残る")
        app, elsewhere = f"'{place}=' '{place}=copilot'", "credential.https://example.com.helper"
        for given in (f"'{place}=' '{place}=other'", f"{app} '{place}='", f"{app} '{place}=' '{place}=other'", f"'{place}=' '{place}=other' {app}", f"{app} 'credential.helper='",
                      f"'{elsewhere}=' '{elsewhere}=copilot' '{place}=' '{place}=other'", f"'credential.helper=' 'credential.helper=copilot' '{place}=' '{place}=other'"):
            with self.subTest(given):
                self.assertIn("could not read Username", user(given), "ほかの道具が止めたものは、迂回しない")
        self.assertRegex(reason(user(app, settings="")), "受け取れなかった: no account for host / fatal: could not read Username", "どちらも答えないときは、アプリの側の理由も出す")

    def test_the_reason_tells_what_the_login_program_said(self) -> None:
        said = "git-credential-copilot: not running\nfatal: could not read Username for 'https://github.com': terminal prompts disabled"
        self.assertEqual(reason(said), "git が、ログインの情報を受け取れなかった: git-credential-copilot: not running / fatal: could not read Username for 'https://github.com': terminal prompts disabled")
        self.assertEqual(reason("remote: x\nfatal: y"), "fatal: y")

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
        for given, shown in ((locked + advice, locked), ("a\nb\nerror: c\nfatal: d\n", "b\nerror: c\nfatal: d"), ("a\nb\nc\nd\n", "b\nc\nd"), ("", "理由の文が無い(終了コード 128)。この PC の空き容量とメモリを確かめる")):
            self.assertEqual(str(GitError(("fetch",), 128, given)), f"git fetch が失敗した: {shown}")
        repo, real = self.repo(), run_git
        with mock.patch.object(repo_module, "run_git", lambda args, *rest, **kwargs: Done(128, b"", said.encode()) if "ls-remote" in args else real(args, *rest, **kwargs)):
            self.assertEqual(repo.sync(), "git@github.com: Permission denied (publickey).")

    def test_a_silent_failure_says_where_to_look(self) -> None:
        """ディスクがいっぱいだと、git は理由の文も書けない。通信や権限のせいに見せたり、理由を空にしたりしない。"""
        repo, real = self.repo(), run_git
        hint = "理由の文が無い(終了コード -25)。この PC の空き容量とメモリを確かめる"

        def silent(*names: str):
            def run(args, *rest, check=True, **kwargs):
                args = tuple(args)
                if not set(names) & set(args):
                    return real(args, *rest, check=check, **kwargs)
                if check:
                    raise GitError(args, -25, "")
                return Done(-25, b"", b"")
            return mock.patch.object(repo_module, "run_git", run)
        with silent("ls-remote"):
            self.assertEqual(repo.sync(), hint)
        there = self.world.rules({"policy.md": "x\n"})
        for name in ("fetch", "update-ref"):
            with self.subTest(name), silent(name), repo.lock():
                self.assertEqual(repo._sync_rules(there), f"`rules` ブランチを取り込めない: {hint}")
        tree = self.put(repo, {"wiki/a.md": "a"})
        with silent("push"):
            self.assertEqual(repo.push(tree.commit), hint)
        with silent("fetch", "ls-remote"), repo.lock():
            self.assertEqual(repo._fetch(repo.last()), hint)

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


class RewrittenTest(WikiTest):
    """main の履歴が書き直されていたら、取り込まずに止まり、人が認めた番号にだけ合わせる。"""

    def setUp(self) -> None:
        super().setUp()
        self.repo = self.on("a")
        for name in ("one", "two"):
            tree = Tree(self.repo, self.repo.tip())
            tree.write(f"wiki/common/{name}.md", name)
            tree.save("x", ME)
            self.assertIsNone(self.repo.push(tree.commit))
        self.old = self.repo.tip()

    def on(self, name: str) -> Repo:
        with swapped(LLM_WIKI_HOME=str(self.world.dir / f"repo-{name}")):
            repo = Repo(self.world.url)
        repo.ensure_clone()
        return repo

    def set_main(self, commit: str) -> None:
        git("update-ref", "refs/heads/main", commit, cwd=self.world.remote)

    def assertHalted(self, repo: Repo, there: str) -> None:
        self.assertEqual(repo.sync(), REWRITTEN)
        self.assertEqual((repo.rewritten(), repo.tip()), (there, self.old))
        self.assertEqual(Tree(repo, repo.tip()).read("wiki/common/two.md"), "two")

    def test_stops_and_is_released_when_it_is_put_back(self) -> None:
        for what, make in (("前のコミットに戻された", lambda: self.set_main(f"{self.old}~1")), ("途中から書き直された", lambda: self.world.rewrite({"wiki/common/x.md": "x"}, back=f"{self.old}~1")),
                           ("つながりの無い履歴に替わった", lambda: self.world.rewrite({"wiki/common/x.md": "x"}))):
            with self.subTest(what):
                make()
                there = git("rev-parse", "main", cwd=self.world.remote)
                self.assertHalted(self.repo, there)
                with mock.patch.object(Repo, "_fetch", side_effect=AssertionError("同じものを、もう一度取り寄せた")):
                    self.assertHalted(self.repo, there)
                self.set_main(self.old)
                self.assertIsNone(self.repo.sync())
                self.assertEqual((self.repo.rewritten(), self.repo.tip()), ("", self.old))
        self.assertIsNone(self.on("b").sync(), "初めて取り込む PC は、比べる相手が無いので止まらない")

    def test_more_commits_do_not_stop_it(self) -> None:
        self.world.seed({"wiki/common/three.md": "3"})
        git("branch", "trunk", cwd=self.world.remote)
        self.world.seed({"wiki/common/four.md": "4"})
        self.assertIsNone(self.repo.sync())
        git("update-ref", "refs/heads/trunk", "main", cwd=self.world.remote)
        git("symbolic-ref", "HEAD", "refs/heads/trunk", cwd=self.world.remote)
        self.assertIsNone(self.repo.sync(), "続きのあるブランチへの切り替えは、書き直しではない")
        self.assertEqual((self.repo.branch, self.repo.rewritten()), ("trunk", ""))

    def test_a_default_branch_with_no_connection(self) -> None:
        """既定のブランチを、つながりの無いブランチに替えたときも同じ。出す先の名前は、合わせるまで前のまま。"""
        there = self.world.rewrite({"wiki/common/x.md": "x"})
        git("update-ref", "refs/heads/other", there, cwd=self.world.remote)
        self.set_main(self.old)
        git("symbolic-ref", "HEAD", "refs/heads/other", cwd=self.world.remote)
        self.assertHalted(self.repo, there)
        self.assertEqual(self.repo.branch, "main")
        self.assertIsNone(self.repo.follow(there))
        self.assertEqual((self.repo.branch, self.repo.tip()), ("other", there))

    def test_a_fetch_cut_off_is_tried_again(self) -> None:
        """気付いた時の取り寄せが途中で切れても、つながれば、何が無くなるかを比べられるようになる。"""
        there, real = self.world.rewrite({"wiki/common/x.md": "x"}), Repo.git

        def cut(repo: Repo, *args: str, **kwargs: object) -> Done:
            return Done(128, b"", b"fatal: early EOF") if args[0] == "fetch" and NEXT in args[-1] else real(repo, *args, **kwargs)

        def no_clone(args: list[str], **kwargs: object) -> Done:
            self.assertNotEqual(args[0], "clone", "全部を、もう一度取り寄せた")
            return run_git(args, **kwargs)
        with mock.patch.object(Repo, "git", cut):
            self.assertHalted(self.repo, there)
            self.assertFalse(self.repo._has(there))
            with mock.patch.object(repo_module, "run_git", no_clone):
                self.assertHalted(self.repo, there)
            again = self.world.rewrite({"wiki/common/y.md": "y"})
            with self.assertRaises(WikiError) as e:  # 押した時に先端が変わっていて、また切れても、見せ直す
                self.repo.follow(there)
            self.assertEqual(e.exception.state, "conflict")
        self.assertHalted(self.repo, again)
        self.assertTrue(self.repo._has(again))

    def test_where_it_was_is_kept_outside_the_copy(self) -> None:
        """番号を覚えていない写しでも、取り込めた時に覚える。後で写しが壊れても、比べられる。"""
        self.repo.update_state(main=None)
        self.assertIsNone(self.repo.sync())
        self.assertEqual(self.repo.state()["main"], self.old)

    def test_a_copy_made_again_is_compared_too(self) -> None:
        """写しが壊れていて作り直すときも、写しだけを消した後も、黙って新しい履歴にしない。"""
        there = self.world.rewrite({"wiki/common/x.md": "x"})
        with mock.patch.object(Repo, "torn", return_value=True):
            self.assertEqual(self.repo.sync(), REWRITTEN)
        self.assertHalted(self.repo, there)
        shutil.rmtree(self.repo.git_dir, onerror=repo_module._force_remove)
        for seen in ("", there):  # 初めて気づくときと、もう気づいているとき
            self.repo.update_state(rewritten=seen)
            with self.assertRaises(WikiError) as e:
                self.repo.ensure_clone()
            self.assertEqual((e.exception.state, self.repo.rewritten(), self.repo.exists()), ("rewritten", there, False))
        self.assertIsNone(self.repo.follow(there), "写しが無くても、合わせられる")
        self.assertEqual((self.repo.tip(), self.repo.rewritten()), (there, ""))

    def test_the_mark_that_moved_ahead_is_noticed(self) -> None:
        """先端の印だけが新しい履歴に進んでいても、最後に取り込んだ番号と比べる。"""
        there = self.world.rewrite({"wiki/common/x.md": "x"})
        self.repo.git("fetch", "--quiet", "origin", "+HEAD:refs/llm-wiki/main")
        self.assertEqual((self.repo.sync(), self.repo.rewritten()), (REWRITTEN, there))

    def test_the_rules_still_follow(self) -> None:
        self.world.rules({"rules/common.md": "- 1\n"})
        self.assertIsNone(self.repo.sync())
        self.world.rewrite({"wiki/common/x.md": "x"})
        new = self.world.rules({"rules/common.md": "- 2\n"}, afresh=True)
        self.assertEqual((self.repo.sync(), self.repo.rules_tip()), (REWRITTEN, new))
        self.set_main(self.old)
        self.world.rules({"rules/common.md": "- 3\n"}, afresh=True)
        self.assertIsNone(self.repo.sync(), "rules だけの書き直しでは止まらない")

    def test_follows_only_what_was_shown(self) -> None:
        first = self.world.rewrite({"wiki/common/x.md": "x"})
        self.assertHalted(self.repo, first)
        write_json(self.repo.dir / "search-9.sqlite", {})
        second = self.world.rewrite({"wiki/common/y.md": "y"}, back=first)  # 見せた後に、書き足された
        with self.assertRaises(WikiError) as e:
            self.repo.follow(first)
        self.assertEqual((e.exception.state, self.repo.rewritten(), self.repo.tip()), ("conflict", second, self.old))
        with mock.patch.object(repo_module, "_continues", return_value=False), mock.patch.object(repo_module, "_rename", side_effect=OSError("使用中")):
            self.assertIn("使用中", self.repo.follow(second))
        self.assertEqual((self.repo.rewritten(), self.repo.tip()), (second, self.old), "途中で失敗しても、前の写しが残る")
        self.assertIsNone(self.repo.follow(second))
        self.assertEqual((self.repo.rewritten(), self.repo.tip(), self.repo.sync()), ("", second, None))
        self.assertFalse((self.repo.dir / "search-9.sqlite").exists())
        self.assertTrue(self.repo.git("cat-file", "-e", self.old, env={"GIT_NO_LAZY_FETCH": "1"}, check=False).code, "前の履歴は、この PC の写しにも残らない")

    def test_nothing_changes_when_it_cannot_connect(self) -> None:
        there = self.world.rewrite({"wiki/common/x.md": "x"})
        self.assertHalted(self.repo, there)
        away = self.world.remote.with_name("away.git")
        os.rename(self.world.remote, away)
        self.assertNotIn(self.repo.follow(there), (None, REWRITTEN))
        self.assertEqual((self.repo.rewritten(), self.repo.tip()), (there, self.old))
        os.rename(away, self.world.remote)
        self.set_main(self.old)
        self.assertIsNone(self.repo.follow(there), "元に戻っていれば、合わせずに解ける")
        self.assertEqual((self.repo.rewritten(), self.repo.tip()), ("", self.old))


class PermissionTest(WikiTest):
    """下書きと審査に手間をかける前に、書く権限があるかを確かめる。"""

    def setUp(self) -> None:
        super().setUp()
        with swapped(LLM_WIKI_HOME=str(self.world.dir / "repo-a")):
            self.repo = Repo(self.world.url)
        self.repo.ensure_clone()

    @staticmethod
    def said(code: int, text: str) -> object:
        return mock.patch.object(Repo, "_send", return_value=Done(code, b"", text.encode()))

    def test_only_a_clear_refusal_counts(self) -> None:
        for text in ("remote: Permission to acme/team-wiki.git denied to mio.\nfatal: unable to access 'https://github.com/acme/team-wiki/': The requested URL returned error: 403",
                     "ERROR: Permission to acme/team-wiki.git denied to mio.\nfatal: Could not read from remote repository.", "remote: Write access to repository not granted.\nfatal: unable to access 'x': The requested URL returned error: 403",
                     "fatal: could not read Username for 'https://github.com': terminal prompts disabled", "remote: This repository was archived so it is read-only.\nfatal: unable to access 'x': The requested URL returned error: 403",
                     "git@github.com: Permission denied (publickey).\nfatal: Could not read from remote repository.",
                     "ERROR: The key you are authenticating with has been marked as read only.\nfatal: Could not read from remote repository."):
            with self.subTest(text), self.said(128, text):
                self.assertTrue(self.repo.unwritable())
                with mock.patch.object(Repo, "reachable", return_value=False):
                    self.assertEqual(self.repo.unwritable(), "", "つながらないだけかもしれない")
                self.repo.update_state(unanswered=None)
        for text in ("fatal: unable to access 'x': Could not resolve host: github.com", "fatal: the remote end hung up unexpectedly", "fatal: unable to access 'x': The requested URL returned error: 503"):
            with self.subTest(text), self.said(128, text):
                self.assertEqual(self.repo.unwritable(), "")
        with mock.patch.object(Repo, "_send", side_effect=GitError(("push",), -1, "30 秒待っても終わらなかった")):
            self.assertEqual(self.repo.unwritable(), "")
        self.assertNotIn("writable", self.repo.state(), "書けると分かったときだけ覚える")

    def test_no_answer_is_waited_for_only_once(self) -> None:
        """送る方だけが返事をしない所で、コマンドのたびに 30 秒待たない。"""
        late = mock.patch.object(Repo, "_send", side_effect=GitError(("push",), -1, "30 秒待っても終わらなかった"))
        tree = Tree(self.repo, self.repo.tip())
        tree.write("wiki/common/a.md", "a")
        tree.save("x", ME)
        for ask in (self.repo.unwritable, lambda: self.repo.push(tree.commit)):
            self.repo.update_state(unanswered=None)
            with late as sent, mock.patch.object(repo_module, "WAITED_SECONDS", 0):
                ask()
                self.assertEqual((self.repo.unwritable(), self.repo.unwritable(), sent.call_count), ("", "", 1))
        self.assertFalse(self.repo.writable())
        self.repo.update_state(unanswered={**self.repo.state()["unanswered"], "at": time.time() - repo_module.UNANSWERED_SECONDS - 1})
        with self.said(128, "ERROR: Permission to a/b denied to mio."):
            self.assertTrue(self.repo.unwritable(), "少したてば、確かめ直す")
        self.assertIsNone(self.repo.push(tree.commit))
        self.assertEqual((self.repo.writable(), self.repo.state()["unanswered"]), (True, None))

    def test_a_line_that_gives_up_by_itself(self) -> None:
        """ssh は、返事の無い相手を、時間切れより前にあきらめる。そのたびに待たない。"""
        tree = Tree(self.repo, self.repo.tip())
        tree.write("wiki/common/a.md", "a")
        tree.save("x", ME)
        for ask in (self.repo.unwritable, lambda: self.repo.push(tree.commit)):
            self.repo.update_state(unanswered=None)
            with self.said(128, "ssh: connect to host github.com port 22: Connection timed out\nfatal: Could not read from remote repository.") as sent, mock.patch.object(repo_module, "WAITED_SECONDS", 0):
                ask()
                self.assertEqual((self.repo.unwritable(), self.repo.unwritable(), sent.call_count), ("", "", 1))
        self.repo.update_state(unanswered=None)
        with self.said(1, "! x:refs/heads/main [rejected] (stale info)"):
            self.assertIn("rejected", self.repo.push(tree.commit))
        self.assertIsNone(self.repo.state()["unanswered"], "届いて断られただけなら、覚えない")

    def test_a_quick_failure_is_not_remembered(self) -> None:
        """すぐに失敗したときと、断られたときは、覚えない。直した後の次の確かめで、すぐに書けると分かる。"""
        tree = Tree(self.repo, self.repo.tip())
        tree.write("wiki/common/a.md", "a")
        tree.save("x", ME)
        for seconds, text in ((repo_module.WAITED_SECONDS, "fatal: unable to access 'x': Could not resolve host: github.com"), (0, "git@github.com: Permission denied (publickey).")):
            for ask in (self.repo.unwritable, lambda: self.repo.push(tree.commit)):
                with self.subTest(text), self.said(128, text), mock.patch.object(Repo, "reachable", return_value=False), mock.patch.object(repo_module, "WAITED_SECONDS", seconds):
                    ask()
                self.assertFalse(self.repo.state().get("unanswered"))
        self.assertEqual((self.repo.unwritable(), self.repo.writable()), ("", True))

    def test_nothing_is_sent_and_the_answer_is_kept(self) -> None:
        before = git("for-each-ref", cwd=self.world.remote)
        self.assertEqual(self.repo.unwritable(), "")
        self.assertEqual(git("for-each-ref", cwd=self.world.remote), before)
        with mock.patch.object(Repo, "_send", side_effect=AssertionError("もう一度確かめた")):
            self.assertEqual(self.repo.unwritable(), "")
        self.repo.update_state(writable={**self.repo.state()["writable"], "at": time.time() - repo_module.WRITABLE_SECONDS - 1})
        with self.said(128, "ERROR: Permission to a/b denied to mio."):
            self.assertTrue(self.repo.unwritable(), "日がたてば、確かめ直す")

    def test_a_tip_that_is_behind_is_not_a_refusal(self) -> None:
        self.world.seed({"wiki/common/a.md": "a"})
        self.assertEqual(self.repo.unwritable(), "")
        self.assertIn("writable", self.repo.state())

    def test_not_kept_while_someone_writes(self) -> None:
        with file_lock(self.repo.dir / "lock", 1):
            self.assertEqual(self.repo.unwritable(), "")
        self.assertNotIn("writable", self.repo.state())

    def test_a_push_tells_it_too(self) -> None:
        tree = Tree(self.repo, self.repo.tip())
        tree.write("wiki/common/a.md", "a")
        tree.save("x", ME)
        self.assertEqual(self.repo.push(tree.commit), None)
        self.assertIn("writable", self.repo.state())
        tree.write("wiki/common/a.md", "b")
        tree.save("x", ME)
        with self.said(128, "ERROR: Permission to a/b denied to mio."):
            self.assertIn("denied", self.repo.push(tree.commit))
        self.assertIsNone(self.repo.state()["writable"])

    def test_the_real_refusal_of_a_server(self) -> None:
        """受け取る側のプログラムが、始まる前に断ったとき(git の終わり方が、思っているとおりか)。"""
        self.repo.git("config", "remote.origin.receivepack", "echo 'ERROR: Permission to a/b denied to mio.' >&2; false")
        self.assertIn("denied to mio", self.repo.unwritable())


class OpenTest(unittest.TestCase):
    """ログインしなくても読めるリポジトリかを、この PC の中のサーバーで試す。"""

    def setUp(self) -> None:
        seen = self.seen = []

        class Answer(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                seen.append((self.path, dict(self.headers)))
                code, kind = {"open": (200, "application/x-git-upload-pack-advertisement"), "page": (200, "text/html")}.get(name := self.path.split("/")[1], (int(name) if name.isdigit() else 500, "text/plain"))
                self.send_response(code)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *_: object) -> None:
                pass
        self.server = http.server.HTTPServer(("127.0.0.1", 0), Answer)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.at = f"http://127.0.0.1:{self.server.server_port}"

    def test_the_answer_of_the_server(self) -> None:
        for name, want in (("open", True), ("401", False), ("404", False), ("403", None), ("429", None), ("500", None), ("page", None)):
            with self.subTest(name):
                self.assertIs(open_to_all(f"{self.at}/{name}/wiki.git"), want)
        self.assertEqual(self.seen[0][0], "/open/wiki.git/info/refs?service=git-upload-pack")
        self.assertFalse([h for _, h in self.seen if "Authorization" in h])
        self.server.shutdown()
        self.server.server_close()
        self.assertIsNone(open_to_all(f"{self.at}/open/wiki.git"))

    def test_the_place_to_ask(self) -> None:
        for url, want in (("https://h/a/b.git", "https://h/a/b.git"), ("https://h/a/b/", "https://h/a/b"), ("https://me@h/a/b.git", "https://h/a/b.git"), ("http://me:key@h:81/a/b", "http://h:81/a/b"), ("ssh://git@h:22/a/b", "https://h/a/b"), ("git@h:a/b.git", "https://h/a/b.git"), ("file:///x/y", ""), ("C:/x/y", ""), ("/x/y", "")):
            with self.subTest(url):
                self.assertEqual(repo_module._https(url), want)
        with mock.patch("urllib.request.urlopen", side_effect=AssertionError("つないだ")):
            self.assertIsNone(open_to_all("file:///x/y"))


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
