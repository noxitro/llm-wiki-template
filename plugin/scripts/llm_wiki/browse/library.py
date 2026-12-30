"""ある読む位置の、wiki の全ページ。画面と検索が使う形で、メモリに持つ。

作ったら変えない。読む位置が進んだら、変わったページだけを読み直した、新しい Library を作って差し替える(読んでいる途中の返事が、古い分と新しい分の混ぜ物にならない)。
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
from collections import Counter
from functools import cached_property
from typing import Callable, Iterable

from .. import pages
from ..common import COMMON, HOME_PAGE, X_USER, is_evidence, one_line, path_of_resource, reveal, scope_of, short
from ..custom import KEYS
from ..frontmatter import Doc, YamlError, dicts_of, strings_of, text_of
from ..publish import layers_of
from ..repo import is_page
from ..report import unreviewed
from ..search import disagreeing, meta_of
from ..session import Session
from .query import fold, folded

UNREADABLE = "手元の写しを、いまは読めません"
# 読む人が困る状態と印。どれか 1 つでもあれば、見直しが要る(入口・分類・一覧・検索の、どの画面でも同じ決まりで数える)
TROUBLED = ("stale", "unchecked")
TROUBLES = ("contradiction", "unreviewed", "broken", "unreadable")

_TABLE_RE = re.compile(r"^ {0,3}\|?(?: *:?-+:? *\|)+ *(?::?-+:? *)?$", re.MULTILINE)


class Page:
    """1 ページ。ページの中身だけで決まるもの(ほかのページとの関係は Library が持つ)。"""

    def __init__(self, path: str, oid: str, text: str | None, config: dict) -> None:
        self.path = path
        self.oid = oid
        self.name = short(path)
        self.source = text  # None は、中身を取り寄せられなかったもの
        found = meta_of(path, text, config) if text is not None else None
        self.readable = bool(found)
        self.meta, self.doc = found or ({**dict.fromkeys(("type", "description", "stale_after", "superseded_by", "confidence", "updated", "user", "created", "seen", "recheck_when", "closed_at", "closed_user", "closed_why", "odd"), ""), "title": self.name.rsplit("/", 1)[-1],
                                         "tags": [], "keywords": [], "authors": [], "unused": [], "rivals": [], "contradictions": 0, "question": False, "status": "unchecked"}, Doc())
        self.own = self.meta  # ファイルに書いてあるとおりの項目。meta は、閉じた scope にあると読み替わる(within)
        self.body = reveal(pages.clean_text(pages.inline_references(self.doc.body), text_of(self.doc.get("title"))))
        prose = pages.prose(self.body)
        links = [m[3] for m in pages.LINK_RE.finditer(prose)]
        self.targets = [t for t in (pages.resolve(path, link) for link in links) if t is not None]
        self.outside = [link for link in links if pages.resolve(path, link) is None and not link.startswith("#")]
        self.table = bool(_TABLE_RE.search(prose))
        self.code = "```" in self.body or "~~~" in self.body
        self.heads: dict[int, tuple[str, str]] | None = None  # 本文の見出し。使うときに作る(views.py)
        # 根拠: 名前 → (場所, 題名)
        self.sources = {i: (pages.source_at(path, text_of(s.get("resource"))), one_line(text_of(s.get("title")))) for n, s in enumerate(dicts_of(self.doc.get("sources")), 1) if (i := text_of(s.get("id")) or f"({n})")}
        names = {text_of(e.get(X_USER)).lower(): one_line(text_of(e.get(X_USER))) for e in dicts_of(self.doc.get("verified"))}
        self.checkers = sorted(names[user] for user in pages.confirmed(self.doc, config))

    def within(self, shut: dict[str, dict]) -> "Page":
        """閉じた scope(shut)にあるなら、「使わない」ページと同じに読んだもの。このページは前の Library も使っているので、書き換えずに写しを返す。"""
        meta = pages.as_closed(self.own, shut.get(scope_of(self.path)))
        if meta == self.meta:
            return self
        page = copy.copy(self)
        page.meta = meta
        return page

    @property
    def deprecated(self) -> bool:
        return self.meta["status"] == "deprecated"

    @property
    def closed(self) -> bool:
        """「使わない」ページか(まとめ先への案内ではなく、本文が残っている)。"""
        return pages.is_closed(self.meta["status"], self.meta["superseded_by"])

    @cached_property
    def props(self) -> dict[str, list[str]]:
        """frontmatter の項目と、その値(中に入っている値も、平らに並べる)。"""
        def flat(value: object) -> Iterable[str]:
            if isinstance(value, dict):
                value = list(value.values())
            if isinstance(value, list):
                return [t for v in value for t in flat(v)]
            return [] if value is None else [str(value).lower() if isinstance(value, bool) else str(value)]
        return {fold(str(key)): list(flat(value)) for key, value in self.doc.fields.items()}


class Library:
    def __init__(self, session: Session, before: "Library | None" = None, tell: Callable[[int, int], None] | None = None) -> None:
        """tell には、読み終えたページの数と、全部の数を、ときどき渡す。"""
        self.session = session
        self.repo = session.repo
        self.now = session.now
        self.tree = session.open()
        self.config = session.config  # その wiki だけの設定は、開いてから重なる
        old = before.pages if before else {}
        paths = self.tree.pages()
        kept = {p: old[p] for p in paths if p in old and old[p].oid == self.tree.oids[p] and old[p].source is not None and before.config == self.config}
        texts = self.tree.read_many(p for p in paths if p not in kept)
        self.index = self.tree.read(HOME_PAGE)
        self.shut = pages.closed_scopes(self.index or "")
        self.pages: dict[str, Page] = {}
        for i, p in enumerate(paths):
            page = kept.get(p) or Page(p, self.tree.oids[p], texts.get(p), self.config)
            if page.readable or page.source is None or pages.is_page_text(page.source):
                self.pages[p] = page.within(self.shut)
            if tell and i % 100 == 0:
                tell(i, len(paths))
        # この PC で書いて、まだ公開していないのに、今の wiki に重ねて読めないもの。ページは、中身を取り寄せられなかったものとして見せる
        self.hidden = {p for p in session.hidden if p not in self.tree}
        self.behind = {p for p in session.hidden if p in self.tree}  # こちらは、公開済みの、前の文章が見えている
        self.pages |= {p: Page(p, "", None, self.config).within(self.shut) for p in sorted(self.hidden) if is_page(p)}
        self.pending = set(layers_of(self.tree))

        # 中身を取り寄せられなかったもの
        self.absent = {p for p, page in self.pages.items() if page.source is None} | ({HOME_PAGE} if self.index is None and HOME_PAGE in self.tree else set())
        self.tip = self.repo.tip()
        self.heading = "\n".join(filter(None, [session.heading(), *session.unread()]))
        # 審査を通らずに入ったページと、入った時刻
        same = before and before.tip == self.tip and before.absent == self.absent
        self.unreviewed = before.unreviewed if same else unreviewed(session, {p: page.meta for p, page in self.pages.items()}, self.tip)
        self._link()
        self.states = {p: self._state(page) for p, page in self.pages.items()}
        # 期限は時間がたつだけで切れ、取り寄せられなかった中身は後から届き、読む人の登録も変わるので、読む位置だけからは作らない
        self.version = hashlib.sha256(json.dumps([self.tree.commit, sorted(self.states.items()), sorted(self.absent), self.heading, session.registered, session.user, [self.config[k] for k in KEYS]]).encode()).hexdigest()[:12]

    def _state(self, page: Page) -> str:
        if page.source is None and not page.deprecated:  # 閉じた scope のページは、中身が無くても、使わないと分かる
            return "away"
        status = page.meta["status"]
        return "stale" if status == "stable" and pages.is_stale(page.meta["stale_after"], self.now) else status

    def _link(self) -> None:
        """リンク・根拠・移った先から、ページどうしの関係を作る。"""
        self.links: dict[str, Counter[str]] = {p: Counter() for p in self.pages}
        self.back: dict[str, list[str]] = {p: [] for p in self.pages}
        self.broken: dict[str, list[str]] = {}
        self.users: dict[str, list[str]] = {}  # 根拠の場所 → それを使うページ
        self.moved: dict[str, list[str]] = {}  # 代わりのページ → 元のページ
        for path, page in self.pages.items():
            for target in page.targets:
                target = self.place(target)
                if target in self.pages:
                    self.links[path][target] += target != path
                elif not self.has(target):
                    self.broken.setdefault(path, []).append(target)
            for resource, _ in page.sources.values():
                if resource.startswith("/"):
                    self.users.setdefault(path_of_resource(resource), []).append(path)
            if page.deprecated and (target := path_of_resource(page.meta["superseded_by"])) in self.pages:
                self.moved.setdefault(target, []).append(path)
        for path, targets in self.links.items():
            for target in +targets:
                self.back[target].append(path)

    def place(self, target: str) -> str:
        """`.md` を省いたリンクも、ページを指しているものとして読む。"""
        return target if self.has(target) or not self.has(target + ".md") else target + ".md"

    def has(self, path: str) -> bool:
        """中身を読めるかは別にして、あるか。"""
        return path in self.tree or path in self.hidden

    # -- 画面に渡すもの

    @cached_property
    def scopes(self) -> list[dict]:
        """scope の名前と説明と、閉じてあれば、その日・人・理由。common のほかは、`wiki/index.md` に足した順(後から増えても、色が変わらない)。"""
        listed = pages.scope_rows(self.index or "")
        there = {*self.tree.scopes(), *(scope_of(p) for p in self.hidden if not is_evidence(p))}
        names = [n for n in dict.fromkeys([COMMON, *listed, *sorted(there)]) if n in there]
        return [{"name": n, "description": listed.get(n, ("", None))[0], "closed": closing_of(self.shut.get(n))} for n in names]

    @cached_property
    def against(self) -> dict[str, list[str]]:
        """ページ → そのページと食い違うと書いてある、ほかのページ。"""
        return disagreeing({p: page.meta for p, page in self.pages.items()})

    @cached_property
    def rows(self) -> list[dict]:
        """全ページの、一覧・図・素早い切り替えに使う項目。名前は、検索の書き方の項目と同じ。"""
        return [self._row(page) for page in self.pages.values()]

    def _row(self, page: Page) -> dict:
        path, meta = page.path, page.meta
        links, back, state = len(+self.links[path]), len(self.back[path]), self.states[path]
        has = {"contradiction": meta["contradictions"], "unreviewed": path in self.unreviewed and meta["seen"] <= self.unreviewed[path], "broken": path in self.broken, "unreadable": not page.readable,
               "orphan": not links and not back and not self.absent, "unused": meta["unused"], "pending": path in self.pending, "code": page.code, "table": page.table}
        if page.deprecated:  # 案内だけが残っているページは、直すものではない
            has |= dict.fromkeys((*TROUBLES, "orphan", "unused"), False)
        if state == "away":  # まだ中身を見ていないだけで、ページが悪いのではない
            has = {"pending": has["pending"]}
        flags = [name for name, there in has.items() if there]
        if state in TROUBLED or any(name in TROUBLES for name in flags):
            flags.insert(0, "care")
        return {"path": page.name, "title": meta["title"], "description": meta["description"], "type": meta["type"], "scope": scope_of(path), "tag": meta["tags"], "keyword": meta["keywords"],
                "state": state, "confidence": meta["confidence"], "user": meta["user"], "verified": page.checkers, "checks": len(page.checkers), "updated": meta["updated"], "created": meta["created"],
                "until": meta["stale_after"], "links": links, "backlinks": back, "sources": len(page.sources), "size": len(page.body), "has": flags, "oid": page.oid[:12],
                "next": short(path_of_resource(meta["superseded_by"])) if page.deprecated and meta["superseded_by"].startswith("/") else "",
                **({"behind": True} if path in self.behind else {})}

    @cached_property
    def facts(self) -> list[dict]:
        """検索の書き方を当てる形。rows と同じ並び。"""
        out = []
        for row, page in zip(self.rows, self.pages.values()):  # タグには、話題(scope の下のフォルダ)の名前も入れる。フォルダと同じ名前のタグは、ページに付けないため
            top = "\n".join([row["title"], row["path"], *row["keyword"], *row["tag"]])
            whole = f"{top}\n{row['description']}\n{page.body if page.readable else page.source or ''}"
            folded(whole)  # 最初の検索が待たされないように、見比べる形を、ここで作って覚えておく
            out.append({**row, "tag": [*row["path"].split("/")[1:-1], *row["tag"]], "user": page.meta["authors"], "body": page.body, "top": fold(top), "all": whole,
                        "to": [short(p) for p in +self.links[page.path]], "from": [short(p) for p in self.back[page.path]], "evidence": [t for resource, title in page.sources.values() for t in (title, resource)],
                        "proofs": [path_of_resource(resource) for resource, _ in page.sources.values() if resource.startswith("/")], "prop": page.props})
        return out

    @cached_property
    def paths(self) -> list[str]:
        """rows の番号から、ページの場所。"""
        return list(self.pages)

    @cached_property
    def numbers(self) -> dict[str, int]:
        """ページの場所から、rows の番号。"""
        return {path: i for i, path in enumerate(self.pages)}

    @cached_property
    def edges(self) -> list[list[int]]:
        """リンク。[元の番号, 先の番号]。"""
        return [[self.numbers[path], self.numbers[target]] for path, targets in self.links.items() for target in +targets]

    # -- 引く

    def successor(self, path: str) -> str:
        """廃止のページなら、いま生きている代わりのページ。"""
        found = pages.successor(path, lambda p: self.pages[p].doc if p in self.pages else None)
        return found if found in self.pages else path

    def used_by(self, evidence: str) -> list[str]:
        return list(dict.fromkeys(self.users.get(evidence, [])))


def closing_of(info: dict | None) -> dict | None:
    """「使わない」にした日・人・理由を、画面に渡す形で。"""
    return {"at": info["closed_at"], "user": info["closed_user"], "why": info["closed_why"]} if info else None


def parse(text: str) -> Doc | None:
    try:
        return Doc.parse(text)
    except (YamlError, RecursionError):
        return None


def names(value: object) -> list[str]:
    return [one_line(v) for v in strings_of(value)]
