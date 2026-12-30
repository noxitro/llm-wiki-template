"""画面が受け取る返事を、Library から組み立てる。どれも、読むだけ。"""
from __future__ import annotations

import re
from typing import Callable
from urllib.parse import unquote

from .. import pages
from ..common import BUNDLE, HOME_PAGE, INDEX, X_AUTO, X_EVIDENCE, X_FROM, X_KIND, X_PURGED, X_RECHECK_WHEN, X_USER, X_WITH, WikiError, format_time, is_evidence, one_line, page_path, parse_time, path_of_resource, reveal, scope_of, short
from ..frontmatter import dicts_of, text_of
from . import history, markup
from .library import Library, Page, closing_of, names, parse

# リンク元の 1 ページから見せる行の数と、行も一緒に返すリンク元の数(これより後ろは、場所だけ)
LINES, BACK_LINES = 3, 50


class NotFound(WikiError):
    def __init__(self, name: str) -> None:
        super().__init__(f"{one_line(name)[:200]} は無い", state="not_found")


def path_in(library: Library, name: str) -> str:
    path = page_path(name)
    if path not in library.pages:
        raise NotFound(name)
    return path


# ---------------------------------------------------------------------------
# ページ
# ---------------------------------------------------------------------------

def linker(library: Library, path: str) -> Callable[[str], dict | None]:
    """本文のリンクの行き先を、画面の行き先にする。"""
    def link(target: str) -> dict | None:
        found = pages.resolve(path, target)
        if found is None:
            return {"t": "a", "href": target} if re.match(r"(?:https?://|mailto:)", target, re.IGNORECASE) else {"t": "page", "to": "", "at": unquote(target[1:])} if target.startswith("#") else None
        found, at = library.place(found), unquote(target.partition("#")[2])
        if found in library.pages or is_evidence(found) and library.has(found):
            return {"t": "page", "to": short(found), "at": at}
        if found == f"{BUNDLE}/{INDEX}":
            return {"t": "home"}
        if library.has(found):  # ページではないファイル。画面には出さないが、リンク切れではない
            return {"t": "file", "to": found}
        return {"t": "gone", "to": short(found)}
    return link


def page(library: Library, name: str) -> dict:
    path = path_in(library, name)
    found = library.pages[path]
    doc = found.doc
    if found.readable:
        # found.body は、題名と脚注の定義を落としたもの。根拠の一覧に無い定義は、ここに書いてある文でしか読めない
        body = markup.read(reveal(pages.inline_references(doc.body)), one_line(text_of(doc.get("title"))), set(found.sources), linker(library, path))
    else:
        body = {"blocks": [{"t": "pre", "x": reveal(found.source or "")}] if found.source else [], "notes": [], "defs": {}, "outline": []}
    order = {i: n for n, i in enumerate(body["notes"], 1)}
    used = pages.used_ids(doc)
    sources = [{"id": i, "title": title, "n": order.get(i, 0), "used": i in used, **_source(library, resource)}
               for i, (resource, title) in found.sources.items()]
    return {**library.rows[library.numbers[path]], "readable": found.readable, "fetched": found.source is not None, **body, "sources": sources, "trust": trust(library, found), "back": backlinks(library, path),
            "out": [{"path": short(p), "count": n} for p, n in (+library.links[path]).items()], "broken": [short(p) for p in library.broken.get(path, [])], "outside": found.outside,
            "moved": [short(p) for p in library.moved.get(path, [])], "successor": short(library.successor(path)) if found.deprecated and not found.closed else "",
            # 使わないことにした日・人・理由。scope は、scope ごと閉じてあるときの、その名前
            "closed": {**closing_of(found.meta), "scope": "" if pages.closed(doc) else scope_of(path)} if found.closed else None,
            "against": [short(p) for p in library.against.get(path, [])], "question": "" if found.closed else one_line(text_of(pages.question_of(doc).get("text"))),
            "unused": [short(path_of_resource(r)) for r in found.meta["unused"] if library.has(path_of_resource(r))], "odd": found.meta["odd"], "props": {k: v for k, v in doc.fields.items()}}


def _source(library: Library, resource: str) -> dict:
    """根拠の場所。ほかの道具が書いたページでは、記録のファイルではなく、wiki のページ(page)か、外の URL・場所でない説明(outside)のことがある(OKF §5.1)。"""
    path = path_of_resource(resource)
    if not resource.startswith("/"):
        return {"path": "", "missing": False, "outside": resource}
    there = library.has(path)
    return {"path": short(path), "missing": not there, **({"page": True} if path in library.pages else {"file": resource[1:]} if there and not (is_evidence(path) and path.endswith(".md")) else {})}


def trust(library: Library, found: Page) -> dict:
    """だれが書き、だれが確かめ、どれが数えられるか。"""
    doc, config = found.doc, library.config
    written = doc.get("generated") if isinstance(doc.get("generated"), dict) else {}
    authors, confirmed = pages.authors_of(doc), pages.confirmed(doc, config)
    checks = []
    for event in dicts_of(doc.get("verified")):
        user, at = one_line(text_of(event.get(X_USER))), parse_time(event.get("at"))
        auto = bool(event.get(X_AUTO))
        counted = not auto and confirmed.get(user.lower()) == at is not None
        checks.append({"user": user, "by": one_line(text_of(event.get("by"))), "at": format_time(at) if at else "", "evidence": names(event.get(X_EVIDENCE)), "counted": counted,
                       "why": "" if counted else "自動の見直しの確認(期限だけを延ばす)" if auto else ("書いたのと同じ作業の中での確認" if config["confirm_by"] == "self" else "書いた人の確認は数えない") if user.lower() in authors else "前の文章のときの確認"})
    return {"user": one_line(text_of(written.get(X_USER))), "with": names(written.get(X_WITH)), "by": one_line(text_of(written.get("by"))), "at": found.meta["updated"],
            "checks": sorted(checks, key=lambda c: c["at"], reverse=True), "own": config["confirm_by"] == "self", "when": one_line(text_of(doc.get(X_RECHECK_WHEN))), "needed": config["min_verifications"], "days": pages.valid_days(doc, config), "until": found.meta["stale_after"],
            # 期限が、確かめた日からの日数ではなく、ファイルに書いてあるものか
            "malformed": bool(found.meta["stale_after"]) and parse_time(found.meta["stale_after"]) is None,  # ブラウザは、この wiki が読めない形も日時とみなす
            "given": (limit := pages.expected_status(doc, config)[1]) is not None and limit is doc.get("stale_after")}


def backlinks(library: Library, path: str) -> list[dict]:
    """このページへのリンクと、それが書いてある行。"""
    out = []
    for i, source in enumerate(library.back[path]):
        page = library.pages[source]
        found = [] if i >= BACK_LINES else [n for n, line in enumerate(page.body.split("\n")) if any((t := pages.resolve(source, m[3])) and library.place(t) == path for m in pages.LINK_RE.finditer(line))]
        out.append({"path": page.name, "lines": lines_at(library, page, found[:LINES]), "more": max(0, len(found) - LINES)})
    return out


def _headings(library: Library, page: Page) -> dict[int, tuple[str, str]]:
    """本文の何行目に、どの見出しがあるか。見出しとその名前は、画面に出るもの(markup.read)と同じになる。"""
    if page.heads is None:  # 同時に 2 つの要求が来ても、作りかけを見せないように、でき上がってから置く
        page.heads = {h["line"]: (h["x"], h["id"]) for h in markup.read(page.body, "", set(page.sources), linker(library, page.path))["outline"]}
    return page.heads


_LEAD_RE = re.compile(r"^\s*(?:(?:[-*+]|\d{1,9}[.)]|>)\s+)*")


def lines_at(library: Library, page: Page, numbers: list[int]) -> list[dict]:
    """本文の、その番号の行を、すぐ上の見出し(と、その場所)と一緒に。見出しそのものの行なら、line は空(同じ文を 2 回見せない)。"""
    if not numbers:
        return []
    out, heading, at, wanted = [], "", "", set(numbers)
    link = linker(library, page.path)
    heads = _headings(library, page)
    for number, (inside, line) in enumerate(pages.mark_code(page.body)):
        heading, at = heads.get(number, (heading, at))
        if number in wanted:
            text = "" if number in heads else line if inside else " / ".join(cell for c in _LEAD_RE.sub("", line).split(" | ") if (cell := c.strip(" |")))
            out.append({"heading": heading, "at": at, "code": inside, "line": [text[:600]] if inside else markup.Reader(link, set(page.sources)).inline(text[:600])})
            if len(out) == len(wanted):
                break
    return out


def mentions(library: Library, found: list[tuple[str, str, int]], page: str = "") -> list[dict]:
    """リンクになっていない言及 [(相手のページ, 語, 行)] を、書いてある行と一緒に。page は、行のあるページ(無ければ、相手のページ)。"""
    return [{"path": short(other), "word": word, "lines": lines_at(library, library.pages[page or other], [at])} for other, word, at in found]


def source(library: Library, name: str) -> dict:
    """ページのファイルに書いてあるまま。"""
    text = library.pages[path_in(library, name)].source
    return {"text": reveal(text or ""), "fetched": text is not None}


# ---------------------------------------------------------------------------
# 根拠
# ---------------------------------------------------------------------------

def evidence(library: Library, wanted: list[str]) -> list[dict]:
    """根拠の中身。手元に無い分は、ここで 1 回にまとめて取り寄せる。"""
    paths = [page_path(name) for name in wanted]
    texts = library.tree.read_many(p for p in paths if is_evidence(p))
    return [_evidence(library, path, texts.get(path)) for path in paths]


def _evidence(library: Library, path: str, text: str | None) -> dict:
    users = [short(p) for p in library.used_by(path)]
    title = next((t for p in library.used_by(path) for r, t in library.pages[p].sources.values() if path_of_resource(r) == path), "")
    base = {"path": short(path), "title": title, "pages": users, "there": library.has(path), "fetched": text is not None}
    doc = parse(text) if text is not None else None
    if not doc:
        return {**base, "kind": "", "blocks": [{"t": "pre", "x": reveal(text)}] if text else []}
    written = doc.get("generated") if isinstance(doc.get("generated"), dict) else {}
    urls = [u for s in dicts_of(doc.get("sources")) if re.match(r"https?://", u := text_of(s.get("resource")))]
    # 根拠は、見たままの記録。Markdown として飾らずに、書かれたとおりに見せる
    return {**base, "title": one_line(text_of(doc.get("title"))) or title, "kind": text_of(doc.get(X_KIND)), "from": one_line(text_of(doc.get(X_FROM))), "urls": urls, "purged": doc.get(X_PURGED) is True,
            "user": one_line(text_of(written.get(X_USER))), "by": one_line(text_of(written.get("by"))), "at": text_of(written.get("at")), "text": reveal(doc.body.strip("\n"))}


# ---------------------------------------------------------------------------
# 変更
# ---------------------------------------------------------------------------

def _file(library: Library, file: history.File) -> dict:
    return {"path": short(file.path), "how": file.how, "old": file.old, "new": file.new, "evidence": is_evidence(file.path), "there": library.has(file.path)}


def changes(library: Library, name: str = "", limit: int = 200, only: str = "") -> list[dict]:
    paths = [page_path(name)] if name else []
    paths += [p for p in library.moved.get(paths[0], [])] if paths else []  # 場所を移す前の履歴も
    out = []
    for c in history.changes(library.repo, library.tree.commit, paths, limit, only):
        files = [{**_file(library, f), "unread": f.path in c.unread} for f in c.files if f.path.endswith(".md") and f.path != f"{BUNDLE}/index.md"]
        out.append({"commit": c.commit, "user": c.user, "at": c.at, "title": c.title, "by": c.by, "review": c.review, "pending": c.pending, "files": files, "home": any(f.path == HOME_PAGE for f in c.files)})
    return out
