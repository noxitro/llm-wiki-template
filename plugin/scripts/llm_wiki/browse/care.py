"""見直しの要るページ(見直しの候補の全部)と、機械の点検の結果。"""
from __future__ import annotations

import time
from typing import Iterable

from .. import check
from ..common import WikiError, short
from ..report import candidates, lint_findings
from ..repo import Tree
from .library import UNREADABLE, Library

# 1 ページごとに休む秒数。休まないと、点検している間、画面の返事が 3 倍ほど遅くなる
REST = 0.001


class _Sure(Tree):
    """読めるはずの中身を読めなければ、失敗にする木。読めた分だけで点検すると、「問題なし」という間違った結果が残る。"""

    def __init__(self, library: Library) -> None:
        super().__init__(library.repo, library.tip, library.tree.oids if library.tree.commit == library.tip else None)  # まだ出していない分を重ねて読んでいれば、公開済みの木を読む
        self.known = {library.tree.oids[p] for p in library.absent if p in library.tree}

    def read_many(self, paths: Iterable[str]) -> dict[str, str]:
        wanted = [p for p in paths if p in self]
        found = super().read_many(wanted)
        if any(p not in found and self.oids[p] not in self.known for p in wanted):
            raise WikiError(UNREADABLE)
        return found


class Checked:
    """点検の結果を、ページの中身ごとに覚えておく。

    ほかのページに左右されるのは、リンクの先があるかだけなので、その問いと答えも一緒に覚える。1 万ページを初めから点検すると 40 秒ほどかかるが、
    覚えておけば、書き込みのたびに見直すのは、変わったページと、消えたページへのリンク元だけになる。
    """

    def __init__(self) -> None:
        self._kept: dict[str, tuple[str, dict[str, bool], list[check.Finding]]] = {}
        self._day = ""

    def look(self, library: Library) -> dict:
        """点検するのは、公開済みの分だけ。先端は Library の読んだものを使う(いま読み直すと、読めない一瞬に「空の wiki」の点検になる)。"""
        tree, config, now = _Sure(library), library.config, library.now
        if self._day != (day := f"{now:%Y-%m-%d} {config}"):  # 設定が変わっても、初めから。 点検には、日時が先のことになっていないかも入っている
            self._kept, self._day = {}, day

        def page(path: str, text: str) -> list[check.Finding]:
            old = self._kept.get(path)
            if old and old[0] == tree.oids[path] and all((target in tree) == there for target, there in old[1].items()):
                return old[2]
            asked: dict[str, bool] = {}

            def exists(target: str) -> bool:
                asked[target] = target in tree
                return asked[target]
            found = check.check_page(path, text, exists, config, now, published=True)
            self._kept[path] = (tree.oids[path], asked, found)
            time.sleep(REST)
            return found
        findings = lint_findings(library.session, with_evidence=False, page=page, main=tree)
        self._kept = {p: kept for p, kept in self._kept.items() if p in tree}
        return {"rows": [{"path": short(path), "why": why, "what": what} for path, found in candidates(library.session, 100_000, findings, library.tip) for why, what in found], "findings": [f._asdict() for f in findings]}
