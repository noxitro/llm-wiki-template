"""見直しの要るページ(見直しの候補の全部)と、機械の点検の結果。"""
from __future__ import annotations

import time

from .. import check
from ..common import short
from ..report import candidates, lint_findings
from .library import Library

# 1 ページごとに休む秒数。休まないと、点検している間、画面の返事が 3 倍ほど遅くなる
REST = 0.001


class Checked:
    """点検の結果を、ページの中身ごとに覚えておく。

    ほかのページに左右されるのは、リンクの先があるかだけなので、その問いと答えも一緒に覚える。1 万ページを初めから点検すると 40 秒ほどかかるが、
    覚えておけば、書き込みのたびに見直すのは、変わったページと、消えたページへのリンク元だけになる。
    """

    def __init__(self) -> None:
        self._kept: dict[str, tuple[str, dict[str, bool], list[check.Finding]]] = {}
        self._day = ""

    def look(self, library: Library) -> dict:
        tree, config, now = library.tree, library.config, library.now
        if self._day != (day := now.strftime("%Y-%m-%d")):  # 点検には、日時が先のことになっていないかも入っている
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
        findings = lint_findings(library.session, with_evidence=False, page=page)
        self._kept = {p: kept for p, kept in self._kept.items() if p in library.pages}
        return {"rows": [{"path": short(path), "why": why, "what": what} for path, why, what in candidates(library.session, 100_000, findings)], "findings": [f._asdict() for f in findings]}
