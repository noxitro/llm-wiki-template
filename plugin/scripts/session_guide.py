#!/usr/bin/env python3
"""セッションの初めに、AI への短い案内を渡す。フックから動かす(Copilot は com.github.copilot/hooks/hooks.json、Claude Code は mod/settings.tsx)。

使い方: `python session_guide.py <claude か copilot>`。標準入力の JSON の `cwd` が、作業フォルダ。案内があれば `{"additionalContext": "..."}` を 1 行で返し、
無ければ何も出さない。どんな失敗でも、何も出さずに終わる(案内が無いだけで、セッションは止めない。設定が壊れているときの直し方は、スキルの返事に出る)。
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def main(tool: str) -> str:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from llm_wiki.setup import session_guide

    try:
        given = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
    except ValueError:
        given = {}
    # フックはプラグインのフォルダで動くので、今のフォルダは当てにしない
    folder = given.get("cwd") if isinstance(given, dict) else None
    folder = folder or os.environ.get("COPILOT_PROJECT_DIR") or os.environ.get("CLAUDE_PROJECT_DIR")
    return session_guide(Path(folder), tool) if isinstance(folder, str) and os.path.isabs(folder) else ""


if __name__ == "__main__":
    try:
        text = main(sys.argv[1])
        if text:
            print(json.dumps({"additionalContext": text}))  # 日本語も `\u3042` の形にする(Windows の文字コードに左右されない)
    except Exception as e:  # noqa: BLE001
        print(f"LLM Wiki の案内を渡せなかった: {type(e).__name__}: {e}".encode("ascii", "backslashreplace").decode("ascii"), file=sys.stderr)
