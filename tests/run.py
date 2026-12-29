#!/usr/bin/env python3
"""テストを、クラスごとに別のプロセスで同時に動かす。`python tests/run.py [名前に含む語 ...]`

1 つずつ動かすとき: `python -m unittest discover -s tests`

画面に出す文字だけを UTF-8 にし、ファイルの読み書きは PC の既定の文字コードのまま動かす
(日本語の Windows では cp932。encoding の書き忘れが、ここで見つかる)。
"""
from __future__ import annotations

import concurrent.futures
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
# 1 つのクラスに待つ秒数
LIMIT = int(os.environ.get("TEST_LIMIT", "600"))
# 何番目の組か / 組の数。CI では、組ごとに別の機械で動かす
PART, PARTS = map(int, os.environ.get("TEST_PART", "1/1").split("/"))


def classes(words: list[str]) -> list[str]:
    names = []
    for f in sorted(HERE.glob("test_*.py")):
        for name, body in re.findall(r"^class (\w+)(.*?)(?=^class |\Z)", f.read_text(encoding="utf-8"), re.MULTILINE | re.DOTALL):
            if name.endswith("Test"):
                names.append(f"{f.stem}.{name}")
            elif "\n    def test_" in body:
                raise SystemExit(f"{f.name} の {name}: テストがあるのに、名前が Test で終わらない")
    unknown = [w for w in words if not any(w in n for n in names)]
    if unknown:
        raise SystemExit(f"名前に「{'」「'.join(unknown)}」を含むクラスが無い")
    return [n for n in names if not words or any(w in n for w in words)][PART - 1::PARTS]


def run(name: str) -> tuple[str, int, str, float]:
    started = time.monotonic()
    env = {**{k: v for k, v in os.environ.items() if k != "PYTHONUTF8"}, "PYTHONIOENCODING": "utf-8"}
    with tempfile.TemporaryFile() as log:  # パイプで受けると、止まったテストが残した git の終わりまで待ってしまう
        try:
            code, late = subprocess.run([sys.executable, "-m", "unittest", "-v", name], cwd=HERE, stdout=subprocess.DEVNULL, stderr=log, env=env, timeout=LIMIT).returncode, ""
        except subprocess.TimeoutExpired:
            code, late = 1, f"\n{LIMIT} 秒たっても終わらない(すぐ上の行のテストで止まっている)"
        log.seek(0)
        return name, code, log.read().decode("utf-8", "replace") + late, time.monotonic() - started


def main(words: list[str]) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    names, count, failed = classes(words), 0, 0
    with concurrent.futures.ThreadPoolExecutor(min(8, max(2, os.cpu_count() or 2))) as pool:
        for job in concurrent.futures.as_completed([pool.submit(run, name) for name in names]):
            name, code, text, seconds = job.result()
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
