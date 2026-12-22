#!/usr/bin/env python3
"""テストを、クラスごとに別のプロセスで同時に動かす。`python tests/run.py [名前に含む語 ...]`

1 つずつ動かすとき: `python -m unittest discover -s tests`
"""
from __future__ import annotations

import concurrent.futures
import os
import re
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent


def classes(words: list[str]) -> list[str]:
    names = [f"{f.stem}.{c}" for f in sorted(HERE.glob("test_*.py")) for c in re.findall(r"^class (\w+Test)\(", f.read_text(encoding="utf-8"), re.MULTILINE)]
    return [n for n in names if not words or any(w in n for w in words)]


def run(name: str) -> tuple[str, int, str, float]:
    started = time.monotonic()
    done = subprocess.run([sys.executable, "-m", "unittest", name], cwd=HERE, capture_output=True, text=True, encoding="utf-8", errors="replace", env={**os.environ, "PYTHONUTF8": "1"})
    return name, done.returncode, done.stderr, time.monotonic() - started


def main(words: list[str]) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    names, count, failed = classes(words), 0, 0
    with concurrent.futures.ThreadPoolExecutor(min(8, max(2, os.cpu_count() or 2))) as pool:
        for name, code, text, seconds in pool.map(run, names):
            ran = re.search(r"^Ran (\d+) test", text, re.MULTILINE)
            count += int(ran.group(1)) if ran else 0
            print(f"{'FAIL' if code else 'ok  '} {name} ({seconds:.0f} 秒)", flush=True)
            if code:
                failed += 1
                print(text, flush=True)
    print(f"{count} 件、落ちたクラス {failed}")
    return 1 if failed or not count else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
