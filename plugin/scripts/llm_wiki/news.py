"""必ず 1 回は伝える知らせ。公開した分がどう変わったかは、後からでは分からないので、返事に出し終えるまで、この PC に残す。

出すのは、書く AI のコマンド(wiki.py・wiki_admin.py)の返事だけ。審査役のコマンドと、人が見る画面では、出さず、消しもしない。
"""
from __future__ import annotations

from contextlib import suppress
from pathlib import Path
from typing import ContextManager, Iterable

from .common import WikiError, read_json, remove_file, write_json
from .repo import Repo, file_lock


class News(str):
    """残してある知らせの 1 行。"""

    repo: Repo


def _file(repo: Repo) -> Path:
    return repo.dir / "news.json"


def _lock(repo: Repo) -> ContextManager[None]:
    return file_lock(repo.dir / "news.lock", 30)


def _rows(repo: Repo) -> list[str]:
    try:
        rows = read_json(_file(repo))
    except WikiError as e:
        if isinstance(e.__cause__, OSError):  # 今、ほかのプログラムが使っているなど。空とみなすと、残してある分を消してしまう
            raise
        rows = None  # 壊れているので、作り直す
    return [r for r in rows if isinstance(r, str)] if isinstance(rows, list) else []


def keep(repo: Repo, rows: Iterable[str]) -> None:
    with _lock(repo):
        write_json(_file(repo), list(dict.fromkeys([*_rows(repo), *rows])))


def waiting(repo: Repo) -> list[str]:
    """まだ伝えていない知らせ。伝え終えたら、forget に渡す。今は読めないだけなら、次の返事に出す。"""
    out = []
    with suppress(WikiError):
        for row in _rows(repo):
            out.append(News(row))
            out[-1].repo = repo
    return out


def forget(told: Iterable[str]) -> None:
    """伝え終えた知らせを消す(ほかの知らせが混ざっていてもよい)。消せなければ、次の返事にもう一度出る。"""
    gone = [row for row in told if isinstance(row, News)]
    if not gone:
        return
    repo = gone[0].repo
    with suppress(OSError, WikiError), _lock(repo):
        if left := [row for row in _rows(repo) if row not in gone]:
            write_json(_file(repo), left)
        else:
            remove_file(_file(repo))
