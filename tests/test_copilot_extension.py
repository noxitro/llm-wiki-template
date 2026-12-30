"""Copilot の拡張(設定の画面を出す canvas と、それを開くコマンド)。Copilot の代わりに、渡されたものを覚えるだけの SDK で動かす。"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from helpers import PLUGIN

NAME = "llm-wiki-settings"
URL = "http://127.0.0.1:1234/app/settings.html#ticket=once"
OPENED = "ブラウザで開いた: http://127.0.0.1:1234/app/settings.html"
FAILED = "state: error\n\nサーバーを起動できない"

SDK = """
export class CanvasError extends Error { constructor(code, message) { super(message); this.code = code; } }
export const createCanvas = it => it;
export const joinSession = async config => { globalThis.given = config; return globalThis.session; };
"""

# 頼まれた引数を書き残し、決めておいた返事をする
WIKI = """
import json, os, sys
with open(os.environ["CALLS"], "a", encoding="utf-8") as f:
    f.write(json.dumps(sys.argv[1:]) + "\\n")
sys.stdout.reconfigure(encoding="utf-8")
print(os.environ["PANEL" if "--panel" in sys.argv else "BROWSER_REPLY"])
"""

# コマンドを 1 回打って、起きたことを出す
PLAY = """
const [file, canvases] = [process.argv[2], process.argv[3] === 'canvas'];
const did = [];
globalThis.session = {
  capabilities: { ui: { canvases } },
  log: async (text, { ephemeral }) => { did.push(['log', text, ephemeral]); },
  rpc: {
    canvas: { open: async ({ canvasId, instanceId }) => {
      const it = (given.canvases.definitions ?? given.canvases).find(c => c.id === canvasId);
      did.push(['canvas', instanceId, (await it.open({ workingDirectory: 'canvas-folder' })).url]);
      return {};
    } },
    metadata: { snapshot: async () => ({ workingDirectory: 'session-folder' }) },
  },
};
await import(file);
const shape = given.interaction ? 'new' : 'old';
const [{ name, handler }, ...more] = (given.interaction ?? given).commands;
const error = await handler({ command: `/${name}`, commandName: name, args: '' }).then(() => null, e => e.message);
console.log(JSON.stringify({ shape, name, more: more.length, did, error }));
"""


@unittest.skipUnless(shutil.which("node"), "node が無い")
class CopilotExtensionTest(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp(prefix="llm-wiki 拡張 "))
        self.addCleanup(shutil.rmtree, self.dir, True)
        extension = self.dir / "plugin" / "com.github.copilot" / "extensions" / NAME
        shutil.copytree(PLUGIN / "com.github.copilot" / "extensions" / NAME, extension)
        self.file = extension / "extension.mjs"
        self.write("plugin/scripts/wiki.py", WIKI)
        self.write("play.mjs", PLAY)

    def write(self, name: str, text: str) -> None:
        path = self.dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def type(self, where: str, panel: str = URL, browser: str = OPENED, sdk: str = "@microsoft/copilot-sdk") -> tuple[dict, list[list[str]]]:
        """コマンドを打つ。返すのは、起きたことと、wiki.py に頼んだこと。"""
        self.write(f"node_modules/{sdk}/package.json", json.dumps({"name": sdk, "type": "module", "exports": {"./extension": "./extension.js"}}))
        self.write(f"node_modules/{sdk}/extension.js", SDK)
        calls = self.dir / "calls"
        done = subprocess.run(["node", str(self.dir / "play.mjs"), self.file.as_uri(), where], capture_output=True, env={**os.environ, "CALLS": str(calls), "PANEL": panel, "BROWSER_REPLY": browser})
        self.assertEqual(done.returncode, 0, done.stderr.decode("utf-8", "replace"))
        return json.loads(done.stdout.decode("utf-8")), [json.loads(line) for line in calls.read_text(encoding="utf-8").splitlines()]

    def test_the_command_opens_the_canvas(self) -> None:
        got, calls = self.type("canvas")
        self.assertEqual(got, {"shape": "new", "name": "wiki-settings", "more": 0, "did": [["canvas", NAME, URL]], "error": None})
        self.assertEqual(calls, [["settings", "--panel", "--folder", "canvas-folder"]])

    def test_the_browser_is_used_where_no_canvas_can_be_shown(self) -> None:
        got, calls = self.type("none")
        self.assertEqual((got["did"], got["error"]), ([["log", OPENED, True]], None))
        self.assertEqual(calls, [["settings", "--folder", "session-folder"]])

    def test_the_browser_is_used_when_the_canvas_fails(self) -> None:
        got, _ = self.type("canvas", panel=FAILED)
        self.assertEqual((got["did"], got["error"]), ([["log", OPENED, True]], None))

    def test_the_reason_is_told_when_nothing_can_be_opened(self) -> None:
        got, _ = self.type("canvas", panel=FAILED, browser=FAILED)
        self.assertEqual((got["did"], got["error"]), ([], "サーバーを起動できない"))

    def test_older_copilot(self) -> None:
        """SDK の名前と、渡し方が変わる前の Copilot。"""
        got, _ = self.type("canvas", sdk="@github/copilot-sdk")
        self.assertEqual((got["shape"], got["name"], got["did"], got["error"]), ("old", "wiki-settings", [["canvas", NAME, URL]], None))


if __name__ == "__main__":
    unittest.main()
