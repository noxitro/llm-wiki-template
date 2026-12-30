"""閲覧のサーバーの起動・使い回し・停止と、AI を使わずに開く入口。"""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from helpers import PLUGIN, WikiTest, swapped
from llm_wiki import launcher
from llm_wiki.browse import process, server
from llm_wiki.common import WikiError, read_json, write_json

OPENER = PLUGIN / "launcher" / "open.pyw"
HERE = {k: None for k in ("GITHUB_ACTIONS", "CLAUDE_CODE_REMOTE", "SANDBOX_RUNTIME", "SSH_CONNECTION", "SSH_TTY", "BROWSER")}  # 人の PC で動かしている形


def _clear(folder: Path) -> None:
    """止めたばかりのサーバーは、少しの間だけログをつかんでいて、Windows では消せない。"""
    for _ in range(60):
        shutil.rmtree(folder, ignore_errors=True)
        if not folder.exists():
            return
        time.sleep(0.05)


class _Mine(unittest.TestCase):
    """どこで動かしても(CI でも)、人の PC の中のつもりで動く。"""

    def setUp(self) -> None:
        super().setUp()
        env = swapped(**HERE)
        env.__enter__()
        self.addCleanup(env.__exit__, None, None, None)


class _Home(_Mine):
    def setUp(self) -> None:
        super().setUp()
        self.dir = Path(tempfile.mkdtemp(prefix="llm-wiki & 閲覧 한글 '1' "))  # どの国の Windows でも、その PC の文字コードに無い字が入る
        self.addCleanup(_clear, self.dir)
        env = swapped(LLM_WIKI_HOME=str(self.dir))
        env.__enter__()
        self.addCleanup(env.__exit__, None, None, None)
        process.folder().mkdir(parents=True)
        self.addCleanup(process.stop)


class ProcessTest(_Home):
    def test_start_reuse_stop(self) -> None:
        self.assertFalse(process.stop(), "動いていない")
        first = process.ensure()
        self.assertEqual(process.ensure(), first, "動いているものを使う")
        self.assertIsNotNone(process._ping(first))
        self.assertTrue(process.stop())
        self.assertFalse(process._alive())
        self.assertFalse(process.stop())
        again = process.ensure()
        self.assertEqual((again["port"], again["usual"]), (first["port"], first["port"]), "番地は変わらない(しおりと設定は、番地ごとに覚えている)")
        self.assertNotEqual(again["secret"], first["secret"])

    def test_two_at_once(self) -> None:
        got: list[dict] = []
        threads = [threading.Thread(target=lambda: got.append(process.ensure())) for _ in range(3)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len({s["pid"] for s in got}), 1)

    def test_killed_server_is_replaced(self) -> None:
        first = process.ensure()
        os.kill(first["pid"], process.signal.SIGTERM)
        self.assertTrue(process._gone(10))
        self.assertNotEqual(process.ensure()["pid"], first["pid"])

    def test_changed_program_is_replaced_but_newer_is_kept(self) -> None:
        first = process.ensure()
        with mock.patch.object(process, "build", return_value="another"):
            state = {**first, "version": "999.0.0"}
            write_json(process.folder() / process.STATE, state)
            self.assertEqual(process.ensure(), state, "相手の方が新しければ、入れ替えない")
            self.assertFalse(process._usable({**state, "root": str(self.dir / "gone")}), "その版のプラグインが、もう無い")
            write_json(process.folder() / process.STATE, first)
            second = process.ensure()
        self.assertNotEqual(second["pid"], first["pid"])

    def test_usual_port_is_remembered(self) -> None:
        first = process.ensure()
        process.stop()
        with socket.socket() as other:  # ほかのアプリが、いつものポートを使っている
            if os.name != "nt":  # Linux と macOS では、閉じたばかりのポートは、これが無いとしばらく開けない
                other.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            other.bind((server.HOST, first["port"]))
            other.listen()
            away = process.ensure()
            self.assertNotEqual(away["port"], first["port"])
            self.assertEqual(away["usual"], first["port"])
            process.stop()
        self.assertEqual(process.ensure()["port"], first["port"])

    def test_broken_state(self) -> None:
        for text in ("", "{", "[]", '{"pid": 1}', '{"usual": "x", "port": null, "pid": 1, "secret": "", "instance": ""}'):
            with self.subTest(text):
                (process.folder() / process.STATE).write_text(text, encoding="utf-8")
                self.assertIsNotNone(process._ping(process.ensure()))
                process.stop()

    def test_failing_server_is_replaced(self) -> None:
        """最初に起動した道具の環境のせいで取り込めずにいるなら、いまの環境で起動し直す。環境が同じなら、つながらないだけなので、そのまま使う。"""
        first = process.ensure()
        with mock.patch.object(process, "_ping", return_value=process.Pong(1, True)):
            self.assertEqual(process.ensure(), first)
            with swapped(HTTPS_PROXY="http://127.0.0.1:1"):
                self.assertNotEqual(process.ensure()["pid"], first["pid"])

    def test_removed_state_comes_back(self) -> None:
        """動いている間に ~/.llm-wiki を消されても、使えなくも、止められなくもならない。"""
        first = process.ensure()
        (process.folder() / process.STATE).unlink()
        self.assertTrue(process.stop())
        self.assertFalse(process._alive())
        first = process.ensure()
        write_json(process.folder() / process.STATE, {"usual": first["port"], "port": first["port"]})  # 起動した側が、サーバーを始めた直後に止められた
        self.assertTrue(process.stop())
        self.assertFalse(process._alive())
        if os.name != "nt":
            first = process.ensure()
            shutil.rmtree(process.folder())
            end = process.time.monotonic() + 10
            while process._ping(first) and process.time.monotonic() < end:
                process.time.sleep(0.1)
            self.assertIsNone(process._ping(first), "もう見えないので、自分で終わる")

    def test_programs_in_the_work_folder_do_not_run(self) -> None:
        """作業フォルダにある webbrowser.py は、動かさない。"""
        work = self.dir / "work"
        work.mkdir()
        for name in ("webbrowser", "threading", "shlex"):
            (work / f"{name}.py").write_text("open('ran', 'w').close()\n", encoding="utf-8")
        done, popen = [], subprocess.Popen

        def follow(*args: object, **kwargs: object) -> subprocess.Popen:
            done.append(popen(*args, **kwargs))
            return done[-1]
        before = os.getcwd()
        try:
            os.chdir(work)
            with swapped(BROWSER=f'"{sys.executable}" -c "import sys" %s'.replace("\\", "/")), mock.patch.object(process.subprocess, "Popen", follow):
                self.assertTrue(process._launch("http://127.0.0.1:1/"))
            done[0].returncode = None
            self.assertEqual(done[0].wait(30), 0)
        finally:
            os.chdir(before)
        self.assertFalse((work / "ran").exists())

    def test_runs_on_the_python_outside_the_venv(self) -> None:
        with mock.patch.object(process.subprocess, "Popen") as popen, mock.patch.object(sys, "_base_executable", str(self.dir / "python"), create=True):
            process._spawn(["browse"])
        self.assertEqual(popen.call_args.args[0][0], str(self.dir / "python"))

    def test_failure_is_told(self) -> None:
        """起動の途中で終わったら、待ち続けずに、理由を見せる。いつもの番地は忘れない。"""
        usual = process.ensure()["port"]
        process.stop()
        spawn = process._spawn
        with mock.patch.object(process, "_spawn", lambda args: spawn(["browse", "--none"])), self.assertRaises(WikiError) as caught:
            process.ensure()
        self.assertIn("--none", str(caught.exception))
        with mock.patch.object(process, "_spawn", side_effect=PermissionError), self.assertRaises(PermissionError):
            process.ensure()
        self.assertEqual(process.ensure()["port"], usual)

    def test_someone_else_on_the_port(self) -> None:
        """前のポートで、別のアプリが答えても、自分のサーバーとはみなさない。"""
        class Other(server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"0" * 64 + b" 0")

            def log_message(self, *args: object) -> None:
                pass
        with server.HTTPServer((server.HOST, 0), Other) as other:
            threading.Thread(target=other.serve_forever, daemon=True).start()
            self.assertIsNone(process._ping({"port": other.server_port, "secret": "x"}))
            other.shutdown()

    @unittest.skipUnless(os.name == "nt", "窓が出るのは Windows だけ")
    def test_no_window(self) -> None:
        with mock.patch.object(process.subprocess, "Popen") as popen:
            process._spawn(["browse"])
        self.assertTrue(popen.call_args.kwargs["creationflags"] & subprocess.CREATE_NO_WINDOW)

    def test_opened_from_the_settings(self) -> None:
        site = server.Server(0, {}, lambda name, args: None)
        self.addCleanup(site.server_close)
        with mock.patch.object(process, "_screenless", return_value=""), mock.patch.object(process, "_launch", return_value=True) as launch:
            process._open_from(site)
            place, _, ticket = launch.call_args.args[0].partition("#ticket=")
            self.assertEqual(place, f"{site.origin}/")
            self.assertTrue(site.redeem(ticket, "open"))
            launch.return_value = False
            self.assertRaises(WikiError, process._open_from, site)
        with mock.patch.object(process, "_screenless", return_value="SSH で入った先"), mock.patch.object(process, "_launch") as launch:
            self.assertRaises(WikiError, process._open_from, site)
            launch.assert_not_called()

    def test_where_it_cannot_open(self) -> None:
        with swapped(CLAUDE_CODE_REMOTE="true"):
            self.assertIn("自分の PC", process.elsewhere())
        with swapped(SSH_CONNECTION="1 2 3 4"):
            text = process.show("/team/")
            self.assertIn("ssh -L", text)
            self.assertIn("#ticket=", text)


class CommandTest(_Mine, WikiTest):
    """`wiki.py browse` と `wiki_admin.py launcher`。"""

    def test_browse(self) -> None:
        pc = self.world.pc("mio")
        try:
            text = pc.wiki("browse", "common/build/foo", "--no-open")
            self.assertRegex(text, r"http://127\.0\.0\.1:\d+/team-wiki/page/common/build/foo#ticket=")
            self.assertIn("AI を使わない", text)
            self.assertTrue((pc.home / ".llm-wiki" / "open.pyw").exists())
            self.assertEqual(pc.code, 0)
            self.assertIn("止めた", pc.wiki("browse", "--stop"))
            self.assertIn("動いていない", pc.wiki("browse", "--stop"))
        finally:
            pc.wiki("browse", "--stop")

    def test_opening_the_settings_puts_the_opener(self) -> None:
        """端末で開くためのファイルは、設定の画面を 1 回開くだけで使えるようになる。"""
        pc = self.world.pc("mio")
        opener = pc.home / ".llm-wiki" / "open.pyw"
        self.assertFalse(opener.exists())
        try:
            self.assertIn("#ticket=", pc.wiki("settings", "--no-open"))
            self.assertEqual(pc.code, 0)
            self.assertTrue(opener.exists())
        finally:
            pc.wiki("browse", "--stop")

    def test_not_set_up(self) -> None:
        pc = self.world.pc("mio", scope=None)
        (pc.home / ".llm-wiki.json").unlink()
        try:
            text = pc.wiki("browse", "--no-open")
            self.assertEqual(pc.code, 0)
            self.assertIn("まだ使う wiki を決めていない", text)
            self.assertRegex(text, r"/app/settings\.html#ticket=\S+&folder=\S+")
        finally:
            pc.wiki("browse", "--stop")

    def test_launcher_is_shown_before_it_is_put(self) -> None:
        pc = self.world.pc("mio")
        with swapped(LLM_WIKI_HOME=str(pc.home)):
            paths = [path for path, _ in launcher.places()]
        text = pc.admin("launcher")
        self.assertIn("--yes", text)
        self.assertFalse(any(p.exists() for p in paths))
        self.assertTrue(all(p.is_relative_to(pc.home) for p in paths), "試すときに、本物のデスクトップには置かない")
        with mock.patch.object(launcher, "_app", lambda app, python, script: _fake_app(app)):
            self.assertIn("置いた", pc.admin("launcher", "--yes"))
            self.assertTrue(all(p.exists() for p in paths))
            self.assertIn("消すアイコン", pc.admin("launcher", "--remove"))
            self.assertTrue(all(p.exists() for p in paths))
            self.assertIn("消した", pc.admin("launcher", "--remove", "--yes"))
        self.assertFalse(any(p.exists() for p in paths))
        self.assertIn("置いていない", pc.admin("launcher", "--remove"))
        self.assertTrue((pc.home / ".llm-wiki.json").exists())


def _fake_app(app: Path) -> None:
    (app / "Contents").mkdir(parents=True, exist_ok=True)
    (app / "Contents" / "Info.plist").write_bytes(launcher.plistlib.dumps({"CFBundleIdentifier": launcher.APP_ID}))


class LauncherTest(_Home):
    def test_others_are_not_touched(self) -> None:
        path = launcher.places()[0][0]
        path.parent.mkdir(parents=True)
        path.write_text("人が置いた、別のもの", encoding="utf-8")
        with self.assertRaises(WikiError):
            launcher.put()
        self.assertEqual(launcher.remove(), [])
        self.assertEqual(path.read_text(encoding="utf-8"), "人が置いた、別のもの")

    def test_remember_writes_only_when_it_changed(self) -> None:
        launcher.remember()
        self.assertFalse((launcher.folder() / "launcher.json").exists(), "入口を置いていない PC では、何もしない")
        launcher.prepare()
        record = launcher.folder() / "launcher.json"
        self.assertEqual(read_json(record)["roots"][0], str(PLUGIN))
        with mock.patch.object(launcher, "write_json") as write:
            launcher.remember()
            write.assert_not_called()
        record.write_text('{"roots": [1, "D:/gone"], "python": 3}', encoding="utf-8")
        launcher.remember()
        self.assertEqual((read_json(record)["roots"], os.path.exists(read_json(record)["python"])), ([str(PLUGIN)], True))
        record.write_text("{", encoding="utf-8")
        launcher.remember()
        self.assertEqual(read_json(record)["roots"], [str(PLUGIN)])

    def test_newer_opener_is_kept(self) -> None:
        launcher.prepare()
        launcher.opener().write_text("OPENER = 999\n", encoding="utf-8")
        launcher.prepare()
        self.assertEqual(launcher.opener().read_text(encoding="utf-8"), "OPENER = 999\n")
        launcher.opener().write_text("OPENER = 0\n", encoding="utf-8")
        launcher.remember()
        self.assertEqual(launcher.opener().read_bytes(), OPENER.read_bytes())

    def test_any_record_is_fine(self) -> None:
        launcher.prepare()
        for value in (5, [], {"roots": 5}, {"roots": [5], "python": 3, "path": 3}, {"roots": {"a": 1}, "path": [1]}):
            with self.subTest(value):
                write_json(launcher.folder() / "launcher.json", value)
                launcher.remember()
                self.assertEqual(read_json(launcher.folder() / "launcher.json")["roots"], [str(PLUGIN)])

    def test_unknown_desktop_does_not_stop_opening(self) -> None:
        """デスクトップの場所が分からない PC でも、開き方は伝える。"""
        with mock.patch.object(launcher, "places", side_effect=WikiError("分からない")):
            self.assertIn("open.pyw", launcher.hint())

    def test_failure_does_not_stop_the_work(self) -> None:
        launcher.prepare()
        (launcher.folder() / "launcher.json").unlink()
        with mock.patch.object(launcher, "write_json", side_effect=PermissionError):
            launcher.remember()

    @unittest.skipUnless(os.name == "nt", "Windows のアイコン")
    def test_windows_link_opens(self) -> None:
        """空白・日本語・`&`・`'` の入ったフォルダでも、エクスプローラーと同じ読み方で、行き先と引数が取り出せる。"""
        launcher.put()
        # WScript.Shell は、PC の文字コードに無い字がパスに入っていると、何も言わずに空を返すので使わない
        code = ("[Console]::OutputEncoding = [Text.Encoding]::UTF8; $folder = (New-Object -ComObject Shell.Application).NameSpace((Split-Path $env:LINK)); "
                "$s = $folder.ParseName((Split-Path $env:LINK -Leaf)).GetLink; $icon = ''; $null = $s.GetIconLocation([ref]$icon); $s.Path; $s.Arguments; $icon")
        for path, _ in launcher.places():
            done = subprocess.run(["powershell", "-NoProfile", "-Command", code], env={**os.environ, "LINK": str(path)}, capture_output=True)
            got = done.stdout.decode("utf-8").split("\r\n")
            self.assertEqual(got[0].lower(), launcher._python().lower(), done.stderr.decode("utf-8", "replace"))
            self.assertEqual(got[1], f'"{launcher.opener()}"')
            self.assertTrue(got[2].startswith(str(launcher.folder() / "icon.ico")))
        self.assertTrue((launcher.folder() / "icon.ico").read_bytes().startswith(b"\0\0\1\0"))

    def test_other_systems(self) -> None:
        """ほかの OS のアイコンの中身を、文字として確かめる。"""
        self.assertEqual(launcher._exec('a "b$c%d'), '"a \\\\"b\\\\$c%%d"')
        self.assertIn("\nTerminal=false\n", launcher._desktop(Path("python3"), Path("open.pyw"), Path("icon.svg")))
        script = launcher._script(Path("python3"), Path("a'b.pyw"))
        self.assertEqual(script, """do shell script "python3 'a'\\"'\\"'b.pyw' > /dev/null 2>&1 &\"""")

    def test_command_has_no_tilde(self) -> None:
        self.assertNotIn("~", launcher.command().split('"')[0])
        self.assertIn(str(launcher.opener()), launcher.command())


class OpenerTest(unittest.TestCase):
    """`open.pyw` が、どのプラグインを選ぶか。"""

    def setUp(self) -> None:
        self.home = Path(tempfile.mkdtemp(prefix="ホーム &1 "))
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        self.claude, self.copilot, self.mine = self.home / ".claude" / "plugins", self.home / ".copilot", self.home / ".llm-wiki"
        self.mine.mkdir()
        (self.home / ".git").mkdir()  # 一時フォルダの上にある、この PC の人の設定を、プロジェクトの設定として拾わない
        shutil.copyfile(OPENER, self.mine / "open.pyw")

    def plugin(self, root: Path, version: str, browse: bool = True, orphan: bool = False) -> Path:
        write_json(root / ".claude-plugin" / "plugin.json", {"name": "llm-wiki", "version": version})
        (root / "scripts" / "llm_wiki").mkdir(parents=True, exist_ok=True)
        if browse:
            (root / "scripts" / "llm_wiki" / "browse").mkdir()
            (root / "scripts" / "llm_wiki" / "browse" / "__init__.py").touch()
        if orphan:
            (root / ".orphaned_at").touch()
        return root

    def cached(self, version: str, **more: bool) -> Path:
        return self.plugin(self.claude / "cache" / "llm-wiki" / "llm-wiki" / version, version, **more)

    def in_claude(self, *roots: Path) -> None:
        write_json(self.claude / "installed_plugins.json", {"plugins": {"llm-wiki@llm-wiki": [{"installPath": str(r)} for r in roots]}})

    def in_copilot(self, root: Path, enabled: bool = True) -> None:
        self.copilot.mkdir(exist_ok=True)
        (self.copilot / "config.json").write_text("// 説明の行\n" + json.dumps({"installedPlugins": [{"name": "llm-wiki", "enabled": enabled, "cache_path": str(root)}]}), encoding="utf-8")

    def seen(self, *roots: Path) -> None:
        write_json(self.mine / "launcher.json", {"roots": [str(r) for r in roots]})

    def run_opener(self, *args: str, path: Path | None = None) -> subprocess.CompletedProcess:
        browser = f'"{sys.executable}" -c "import sys" %s'.replace("\\", "/")
        env = {**os.environ, "USERPROFILE": str(self.home), "HOME": str(self.home), "BROWSER": browser, "PYTHONIOENCODING": "utf-8", "COPILOT_HOME": str(self.home / "none"), "CLAUDE_CONFIG_DIR": str(self.home / "none")}
        env = {k: v for k, v in env.items() if k not in ("LLM_WIKI_HOME", "CLAUDE_CODE_PLUGIN_CACHE_DIR", *(HERE.keys() - {"BROWSER"}))}
        return subprocess.run([sys.executable, str(path or self.mine / "open.pyw"), *args], env=env, capture_output=True, encoding="utf-8", timeout=60)

    def assertFinds(self, want: Path | None) -> None:
        with swapped(USERPROFILE=str(self.home), HOME=str(self.home), CLAUDE_CONFIG_DIR=None, CLAUDE_CODE_PLUGIN_CACHE_DIR=None, COPILOT_HOME=None):
            loader = importlib.machinery.SourceFileLoader("opener", str(self.mine / "open.pyw"))
            module = importlib.util.module_from_spec(importlib.util.spec_from_loader("opener", loader))
            with mock.patch.object(sys, "dont_write_bytecode", True):
                loader.exec_module(module)
            self.assertEqual(module.find(), want)

    def test_after_update(self) -> None:
        old, new = self.cached("1.0.0", orphan=True), self.cached("1.1.0")
        self.in_claude(new)
        self.seen(old)
        self.assertFinds(new)
        shutil.rmtree(old)
        self.assertFinds(new)

    def test_two_harnesses(self) -> None:
        self.in_claude(self.cached("1.9.0"))
        newer = self.plugin(self.copilot / "installed-plugins" / "llm-wiki" / "llm-wiki", "1.10.0")
        self.in_copilot(newer)
        self.assertFinds(newer)
        self.in_copilot(newer, enabled=False)
        self.assertFinds(self.claude / "cache" / "llm-wiki" / "llm-wiki" / "1.9.0")

    def test_installed_wins_over_clone(self) -> None:
        clone, installed = self.plugin(self.home / "dev" / "plugin", "2.0.0"), self.cached("1.1.0")
        self.seen(clone, installed)
        self.in_claude(installed)
        self.assertFinds(installed)

    def test_only_clone(self) -> None:
        clone = self.plugin(self.home / "dev" / "plugin", "2.0.0")
        self.seen(clone)
        self.assertFinds(clone)

    def test_folder_marketplace(self) -> None:
        """手元のフォルダを登録しているとき、Claude Code は、写しではなく、元のフォルダから読む。"""
        self.in_claude(self.cached("1.1.0"))
        top = self.home / "手元" / "llm-wiki"
        source = self.plugin(top / "plugin", "1.0.5")
        write_json(top / ".claude-plugin" / "marketplace.json", {"plugins": [{"name": "llm-wiki", "source": "./plugin"}]})
        write_json(self.claude / "known_marketplaces.json", {"llm-wiki": {"source": {"source": "directory", "path": str(top)}}})
        self.assertFinds(source)

    def test_nothing_usable(self) -> None:
        self.assertFinds(None)
        self.in_claude(self.cached("0.9.0", browse=False))
        self.assertFinds(None)

    def test_broken_records(self) -> None:
        found = self.cached("1.1.0")
        for path, text in ((self.claude / "installed_plugins.json", "{壊れた"), (self.mine / "launcher.json", "[1, 2]"), (self.claude / "known_marketplaces.json", '{"a": []}')):
            path.write_text(text, encoding="utf-8")
        self.copilot.mkdir()
        (self.copilot / "config.json").write_text('{"installedPlugins": [1]}', encoding="utf-8")
        self.assertFinds(found)

    def test_error_page(self) -> None:
        """AI も端末も見ていないので、開けない理由を、ブラウザの 1 ページで見せる。"""
        self.seen(PLUGIN)
        write_json(self.home / ".llm-wiki.json", {"user": "mio", "wikis": 5})
        done = self.run_opener()
        self.assertEqual(done.returncode, 1, done.stderr)
        text = (self.mine / "open-error.html").read_text(encoding="utf-8")
        self.assertIn("setup-user", text)
        self.assertNotIn("state:", text)

    def test_the_first_time_opens_the_settings(self) -> None:
        self.seen(PLUGIN)
        try:
            done = self.run_opener()
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertFalse((self.mine / "open-error.html").exists())
            self.assertTrue((self.mine / "browse" / "server.json").exists())
        finally:
            self.run_opener("--stop")

    def test_command_answers_where_it_was_asked(self) -> None:
        """引数を付けて呼べば、出力先が端末でなくても(AI の道具・パイプ)、返事がそこに出る。"""
        self.seen(PLUGIN)
        done = self.run_opener("--stop")
        self.assertIn("動いていない", done.stdout)
        self.assertEqual(done.returncode, 0)

    def test_folder_can_be_a_link(self) -> None:
        """設定をまとめて管理している人は、~/.llm-wiki を、ほかの場所へのリンクにしている。"""
        real = self.home / "dotfiles" / "llm-wiki"
        real.parent.mkdir()
        self.mine.rename(real)
        try:
            os.symlink(real, self.mine, target_is_directory=True)
        except OSError:
            self.skipTest("リンクを作れない PC")
        self.seen(PLUGIN)
        write_json(self.home / ".llm-wiki.json", {"user": "mio", "wikis": 5})
        self.run_opener()
        self.assertIn("setup-user", (self.mine / "open-error.html").read_text(encoding="utf-8"))


class FilesTest(unittest.TestCase):
    """画面のファイル。"""

    def test_no_place_for_injection(self) -> None:
        """文字を、そのまま HTML や命令にする書き方を使わない(守りのヘッダーでも止まるが、動かなくなる)。"""
        for path in sorted((PLUGIN / "browse").glob("*.js")):
            text = path.read_text(encoding="utf-8")
            found = re.findall(r"\b(innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval\(|new Function|srcdoc|cssText)\b|setAttribute\('(?:style|on)", text)
            self.assertEqual(found, [], path.name)

    def test_imports_exist(self) -> None:
        folder = PLUGIN / "browse"
        for path in sorted(folder.glob("*.js")):
            text = path.read_text(encoding="utf-8")
            for names, target in re.findall(r"^import (?:\{([^}]*)\} from )?'\./([^']+)'", text, re.MULTILINE):
                there = (folder / target).read_text(encoding="utf-8")
                for name in filter(None, (n.strip().split(" as ")[0] for n in names.split(","))):
                    self.assertRegex(there, rf"export (?:async )?(?:function\*?|const|let|class) {re.escape(name)}\b|export \{{[^}}]*\b{re.escape(name)}\b", f"{path.name}: {target} の {name}")
        self.assertNotRegex("".join(p.read_text(encoding="utf-8") for p in folder.glob("*.*") if p.suffix in (".js", ".css", ".html")), r"(?:src|href|url|import)\s*[=(]?\s*['\"]?https?://(?!www\.w3\.org)", "外のファイルは読まない")

    def test_borrowed_names_are_imported(self) -> None:
        """ほかのファイルの関数を、import せずに呼んでいない(動かすまで分からない)。"""
        texts = {p.name: re.sub(r"//.*|/\*[\s\S]*?\*/", "", p.read_text(encoding="utf-8")) for p in (PLUGIN / "browse").glob("*.js")}
        shared = {name for text in texts.values() for name in re.findall(r"^export (?:async )?(?:function\*?|const) (\w+)", text, re.MULTILINE)}
        for file, text in texts.items():
            imported = {n.strip().split(" as ")[-1] for names in re.findall(r"^import \{([^}]*)\}", text, re.MULTILINE) for n in names.split(",")}
            for name in shared - imported:
                made = re.search(rf"\b(?:function|const|let|async)\s+{name}\b|[{{,(\[]\s*{name}\s*[,}})=\]:]|^ +(?:get )?{name}\(.*\) \{{", text, re.MULTILINE)
                self.assertTrue(made or not re.search(rf"(?<![\w.$'-]){name}\(", text), f"{file}: {name}")

    def test_open_pages_take_a_new_ticket(self) -> None:
        """開いたままの画面に新しい URL が来ても、`#` から後ろが変わるだけなので、読み込みは起きない。画面が自分で受け取る。"""
        for name in ("main.js", "settings.js"):
            self.assertRegex((PLUGIN / "browse" / name).read_text(encoding="utf-8"), r"addEventListener\('hashchange', [\s\S]{0,60}'#ticket='", name)

    @unittest.skipUnless(shutil.which("node"), "node が無い")
    def test_syntax(self) -> None:
        for path in sorted((PLUGIN / "browse").glob("*.js")):
            done = subprocess.run(["node", "--check", str(path)], capture_output=True)
            self.assertEqual(done.returncode, 0, done.stderr.decode("utf-8", "replace"))


if __name__ == "__main__":
    unittest.main()
