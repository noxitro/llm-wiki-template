"""ページの本文(Markdown)を、画面で組み立てるための小さな木(JSON にできる辞書と一覧)にする。HTML は作らない。

ブロック: {"t": 種類, ...}。行内: 文字列か {"t": 種類, ...} の一覧。
画面の側は、種類ごとに決まった要素だけを createElement で作り、文字は textContent(append)で入れる。

コードブロックの範囲と、行内コードが 1 行の中で閉じることは、点検(pages.mark_code・pages.prose)と同じにする。
点検が「コードの外」と見た所だけに、リンクと脚注ができる。
"""
from __future__ import annotations

import re
import unicodedata
from bisect import bisect_left
from functools import lru_cache
from html import unescape
from typing import Callable

Line = tuple[str, str, int]  # (種別, 行, 元の文の中の行番号)

# 入れ子の深さの上限。超えた分は、印を付けずに中身だけを残す(json と画面の再帰を浅く保つ)
MAX_BLOCK_DEPTH = 10
MAX_INLINE_DEPTH = 10
# これより列の多い表は、表とみなさない(足りないセルは、ここでは埋めない)
MAX_COLUMNS = 40

# 点検と同じ囲みの見分け方(pages.FENCE_RE・pages.FENCE_START_RE の写し)
_FENCE = re.compile(r"^\s*(?:>\s*)*(`{3,}|~{3,})(.*)$")
_FENCE_START = re.compile(r"^\s*(?:(?:>|[-*+]\s|\d{1,9}[.)]\s)\s*)*(`{3,}|~{3,})(.*)$")
_NOTE_DEF = re.compile(r"^ {0,3}\[\^([^\]\s]+)\]:(.*)$")
_CONFLICT = re.compile(r"[^\S\n]*⚠️?[^\S\n]*矛盾")

# GitHub の `> [!NOTE]` と、Obsidian の `> [!warning]- 題`
_ALERT = re.compile(r" {0,3}\[!([A-Za-z]{1,20})\][+-]?(?: +|$)")
_ALERTS = {"tip": "tip", "hint": "tip", "success": "tip", "important": "important", "warning": "warning", "attention": "warning", "caution": "caution", "danger": "caution", "error": "caution", "bug": "caution", "failure": "caution"}

_ITEM = re.compile(r"( {0,3})([-+*]|\d{1,9}[.)])( +|$)")
_QUOTE = re.compile(r" {0,3}> ?")
_RULE = re.compile(r" {0,3}(?:(?:\* *){3,}|(?:- *){3,}|(?:_ *){3,})$")
HEADING = re.compile(r" {0,3}(#{1,6})(?: +|$)")
_UNDERLINE = re.compile(r" {0,3}(?:=+|-+) *$")
_DELIMITER = re.compile(r" {0,3}\|?(?: *:?-+:? *\|)* *:?-+:? *(?:\| *)?$")  # ` *\|? *$` と書くと、長い空白で 2 乗の時間がかかる
_TASK = re.compile(r"\[([ xX])\] +(?=\S)")

_TOKEN = re.compile(
    r"\\(?P<esc>[!-/:-@\[-`{-~])"
    r"|(?P<tick>`+)"
    r"|(?P<run>\*+|_+|~+)"
    r"|(?P<note>\[\^[^\]\s]{1,120}\])"
    r"|(?P<open>!\[(?!\^)|\[)"
    r"|(?P<close>\])"
    r"|(?P<br><[bB][rR] {0,2}/?>|\\\n)"
    r"|<(?P<angle>https?://[^\s<>]{1,2000})>"
    r"|(?<![A-Za-z0-9])(?P<url>https?://[A-Za-z0-9\-._~:/?#@!$&'()*+,;=%]{1,2000})"
    r"|(?P<ent>&(?:#[0-9]{1,7}|#[xX][0-9a-fA-F]{1,6}|[A-Za-z][A-Za-z0-9]{1,31});)"
    r"|(?P<nl>\n)")
# 行き先。点検(pages.LINK_RE)と同じ形に、前後の空白だけを足したもの
_TARGET = re.compile(r"\([ \n]*(<[^<>\n]{0,2000}>|[^\s()<]{1,2000}(?:\([^\s()]{0,500}\)[^\s()]{0,2000}){0,9})(?:[ \n]+(?:\"[^\"]{0,500}\"|'[^']{0,500}'))?[ \n]*\)")
_TAGS = {("*", 1): "i", ("_", 1): "i", ("*", 2): "b", ("_", 2): "b", ("~", 2): "s"}


# ---------------------------------------------------------------------------
# 文字の種類
# ---------------------------------------------------------------------------

@lru_cache(maxsize=8192)
def _class(ch: str) -> tuple[bool, bool, bool]:
    """(空白か, 記号か, 日本語などの全角か)。行の端(空文字)は空白とみなす。"""
    if not ch or ch.isspace():
        return True, False, False
    return False, unicodedata.category(ch)[0] in "PS", unicodedata.east_asian_width(ch) in "WFH"


def _flank(char: str, before: str, after: str) -> tuple[bool, bool]:
    """印の並びが、(開けるか, 閉じられるか)。

    CommonMark 0.31.2 §6.2 の規則に、「全角の記号は、記号とみなさない」「半角の記号の外側が全角の文字なら、空白と同じに扱う」の 2 つを足したもの
    (markdown-cjk-friendly の案)。半角だけの文章では、CommonMark と同じになる。
    """
    (space_b, punct_b, wide_b), (space_a, punct_a, wide_a) = _class(before), _class(after)
    left = not space_a and (not punct_a or wide_a or space_b or punct_b or wide_b)
    right = not space_b and (not punct_b or wide_b or space_a or punct_a or wide_a)
    if char == "_":  # snake_case を斜体にしない
        return left and (not right or punct_b), right and (not left or punct_a)
    return left, right


def _gap(before: str, after: str) -> str:
    """段落の中の改行を、空白にするか、つなげるか。文ごとに改行してあるので、日本語の文の間に、半角の空白を入れない。"""
    (_, punct_b, wide_b), (_, punct_a, wide_a) = _class(before), _class(after)
    return "" if (wide_b and wide_a) or (wide_b and punct_b) or (wide_a and punct_a) else " "


# ---------------------------------------------------------------------------
# 行内
# ---------------------------------------------------------------------------

class _Run:
    """`*` `_` `~` の並び。"""

    __slots__ = ("char", "count", "size", "opens", "closes", "can_open", "can_close", "number")

    def __init__(self, text: str, can_open: bool, can_close: bool, number: int) -> None:
        self.char, self.count, self.size = text[0], len(text), len(text)
        self.can_open, self.can_close, self.number = can_open, can_close, number
        self.opens: list[str] = []
        self.closes: list[str] = []


class _Break:
    """段落の中の改行。次に見える文字が決まるまで、空白にするかが決まらない。"""

    __slots__ = ("before", "text")

    def __init__(self, before: str) -> None:
        self.before, self.text = before, ""


def _pair(runs: list[_Run]) -> None:
    """開く印と閉じる印を組にする(CommonMark の process emphasis)。同じ所を二度探さないので、印の数に比例した時間で終わる。"""
    stack: list[_Run] = []
    floor: dict[tuple, int] = {}
    for run in runs:
        while run.can_close and run.count:
            key = (run.char, run.can_open, run.size % 3)
            low, at = floor.get(key, -1), len(stack) - 1
            while at >= 0 and stack[at].number > low:
                o = stack[at]
                if o.char == run.char and (o.count == run.count if run.char == "~" else
                                           not ((o.can_close or run.can_open) and (o.size + run.size) % 3 == 0 and (o.size % 3 or run.size % 3))):
                    break
                at -= 1
            else:
                floor[key] = stack[-1].number if stack else low
                break
            opener, use = stack[at], 2 if min(stack[at].count, run.count) >= 2 else 1
            del stack[at + 1:]
            for side, marks in ((opener, opener.opens), (run, run.closes)):
                side.count -= use
                marks.append(_TAGS[run.char, use])
            if not opener.count:
                stack.pop()
        if run.can_open and run.count:
            stack.append(run)


def _nest(items: list) -> list:
    """印の並びを組にして、入れ子の木にする。"""
    _pair([x for x in items if isinstance(x, _Run)])
    levels: list[list] = [[]]
    for x in items:
        if isinstance(x, _Run):
            for _ in x.closes:
                levels.pop()
            if x.count:
                levels[-1].append(x.char * x.count)
            for tag in reversed(x.opens):
                if len(levels) > MAX_INLINE_DEPTH:
                    levels.append(levels[-1])
                    continue
                node = {"t": tag, "c": []}
                levels[-1].append(node)
                levels.append(node["c"])
        else:
            levels[-1].append(x.text if isinstance(x, _Break) else x)
    _merge(levels[0])
    return levels[0]


def _merge(nodes: list) -> None:
    """続いた文字列を 1 つにする。"""
    out: list = []
    piece: list[str] = []
    for x in [*nodes, None]:
        if isinstance(x, str):
            piece.append(x)
            continue
        if text := "".join(piece):
            out.append(text)
        piece = []
        if x is not None:
            if x["t"] in ("b", "i", "s"):
                _merge(x["c"])
            out.append(x)
    nodes[:] = out


def plain(nodes: list) -> str:
    """木の、見える文字だけ。"""
    return "".join(x if isinstance(x, str) else " " if x["t"] == "br" else x.get("x") or x.get("alt") or plain(x.get("c", [])) for x in nodes)


def _unlink(nodes: list, notes: list) -> list:
    """リンクの文字の中の、押せるものを外す(リンクの中にリンクは置けない)。自動リンクと画像は文字に戻し、脚注は notes に移す。"""
    out: list = []
    for x in nodes:
        if isinstance(x, str):
            out.append(x)
        elif x["t"] == "note":
            notes.append(x)
        elif x["t"] == "img":
            out.append(x["alt"] or "画像")
        elif x["t"] in ("b", "i", "s"):
            out.append({**x, "c": _unlink(x["c"], notes)})
        else:
            out += x["c"] if "c" in x else [x]
    return out


def heading_text(text: str) -> str:
    """見出しの印の後ろから、終わりの印(`## 題 ##`)を外す。`## C#` の # は残す。"""
    text = text.strip(" ")
    bare = text.rstrip("#")
    return bare.rstrip(" ") if not bare or bare.endswith(" ") else text


def heading_id(shown: str, seen: dict[str, int]) -> str:
    """見出しの、ページの中での名前。GitHub と同じ作り方で、同じ名前の 2 つ目からは番号を付ける。"""
    name = re.sub(r"[^\w\- ]", "", shown.strip().lower()).replace(" ", "-") or "section"  # 記号だけの見出し
    n = seen.get(name, 0)
    found = f"{name}-{n}" if n else name
    while n and found in seen:  # 「a」が 2 つと「a-1」があるとき
        n += 1
        found = f"{name}-{n}"
    seen[name] = n + 1
    seen.setdefault(found, 1)
    return found


class Reader:
    """1 ページを読む。link は、リンクの行き先(書かれたままの文字)を、木に置く項目にするもの。使わせない行き先なら None を返す。"""

    def __init__(self, link: Callable[[str], dict | None], known: set[str]) -> None:
        self.link = link
        self.known = known  # 根拠か定義のある脚注
        self.notes: dict[str, int] = {}
        self.outline: list[dict] = []
        self._ids: dict[str, int] = {}

    def inline(self, text: str) -> list:
        out: list = []
        runs = 0
        brackets: list[tuple[int, bool]] = []  # (out の中の場所, 画像か)
        floor = 0  # 外から数えて、もうリンクになれない [ の数(中にリンクができたもの)
        ticks: dict[int, list[int]] | None = None
        last, waiting = "", []  # 最後に見えた文字と、次に見える文字を待っている改行
        pos, size = 0, len(text)

        def show(piece: str) -> None:
            nonlocal last
            for b in waiting:
                b.text = _gap(b.before, piece[0])
            waiting.clear()
            last = piece[-1]

        while m := _TOKEN.search(text, pos):
            if m.start() > pos:
                out.append(text[pos:m.start()])
                show(out[-1])
            kind, start, pos = m.lastgroup, m.start(), m.end()
            piece = m.group(kind)
            if kind == "tick":
                if ticks is None:
                    ticks = {}
                    for t in re.finditer(r"`+", text):
                        ticks.setdefault(len(t.group()), []).append(t.start())
                places = ticks.get(len(piece), [])
                at = bisect_left(places, pos)
                end = text.find("\n", pos)
                if at < len(places) and (end < 0 or places[at] < end):
                    code = text[pos:places[at]]
                    pos = places[at] + len(piece)
                    if code.strip(" ") and code[0] == code[-1] == " ":
                        code = code[1:-1]
                    out.append({"t": "code", "x": code})
                    show(code)
                    continue
            elif kind == "run":
                if piece[0] != "~" or len(piece) == 2:
                    can_open, can_close = _flank(piece[0], text[start - 1:start], text[pos:pos + 1])
                    if can_open or can_close:
                        out.append(_Run(piece, can_open, can_close, runs))
                        runs += 1
                        continue
            elif kind == "note":
                name = piece[2:-1]
                if name in self.known:
                    out.append({"t": "note", "id": name, "n": self.notes.setdefault(name, len(self.notes) + 1)})
                    continue
            elif kind == "open":
                brackets.append((len(out), piece == "!["))
                out.append(piece)
                show(piece)
                continue
            elif kind == "close" and brackets:
                (at, image), usable = brackets.pop(), len(brackets) >= floor
                floor = min(floor, len(brackets))
                target = _TARGET.match(text, pos) if image or usable else None
                node = self.link(_unescape(target.group(1))) if target else None
                if node:
                    inside, notes = _nest(out[at + 1:]), []
                    del out[at:]
                    if image:
                        node = {"t": "img", "alt": plain(inside), **{k: v for k, v in node.items() if k != "t"}}
                    else:
                        node["c"] = _unlink(inside, notes)
                        floor = len(brackets)
                    out += [node, *notes]
                    pos = target.end()
                    continue
            elif kind == "br":
                out.append({"t": "br"})
                last = ""
                continue
            elif kind == "nl":
                out.append(_Break(last))
                waiting.append(out[-1])
                continue
            elif kind in ("angle", "url"):
                if kind == "url":  # 文の終わりの記号と、対になっていない閉じ括弧は、URL に入れない
                    piece = _trim(piece)
                    pos = start + len(piece)
                node = self.link(piece)
                if node and node["t"] == "a":
                    node["c"] = [piece]
                    out.append(node)
                    show(piece)
                    continue
            elif kind == "ent":
                piece = _reveal(unescape(piece)) or piece  # `&#1;` は、html.unescape が空にする
            elif kind == "esc":
                out.append(piece)
                show(piece)
                continue
            out.append(piece)
            show(piece)
        if pos < size:
            out.append(text[pos:])
            show(out[-1])
        for b in waiting:
            b.text = " "
        return _nest(out)

    # -- ブロック

    def blocks(self, lines: list[Line], depth: int = 0) -> list[dict]:
        out: list[dict] = []
        i, count = 0, len(lines)
        while i < count:
            kind, line, at = lines[i]
            m = None
            if not kind and not line.strip(" "):
                i += 1
            elif depth < MAX_BLOCK_DEPTH and kind in ("", "<") and _QUOTE.match(line):
                inner, i = self._quoted(lines, i)
                kind = "conflict" if _CONFLICT.match(inner[0][1]) else ""
                if not inner[0][0] and (m := _ALERT.match(inner[0][1])):
                    kind = _ALERTS.get(m[1].lower(), "note")
                    title = inner[0][1][m.end():]
                    inner[:1] = [("", title, at), ("", "", at)] if title else []  # 題は、1 つ目の段落にする
                out.append({"t": "quote", **({"k": kind} if kind else {}), "c": self.blocks(inner, depth + 1)})
            elif depth < MAX_BLOCK_DEPTH and kind in ("", "<") and not _RULE.match(line) and (m := _ITEM.match(line)):
                node, i = self._listed(lines, i, m[2], depth)
                out.append(node)
            elif kind:
                node, i = _fenced(lines, i)
                out.append(node)
            elif line.startswith("    "):
                j = i
                while j < count and not lines[j][0] and (lines[j][1].startswith("    ") or not lines[j][1].strip(" ")):
                    j += 1
                body = [line[4:] for _, line, _ in lines[i:j]]
                while not body[-1].strip(" "):
                    body.pop()
                out.append({"t": "pre", "x": "\n".join(body)})
                i = j
            elif m := HEADING.match(line):
                self._heading(out, at, len(m[1]), heading_text(line[m.end():]))
                i += 1
            elif _RULE.match(line):
                out.append({"t": "hr"})
                i += 1
            elif columns := self._columns(lines, i):
                node, i = self._table(lines, i, columns)
                out.append(node)
            else:
                j = i + 1
                while j < count and not lines[j][0] and lines[j][1].strip(" ") and not _UNDERLINE.match(lines[j][1]) and not self._starts(lines, j):
                    j += 1
                text = "\n".join(line.strip(" ") for _, line, _ in lines[i:j])
                if j < count and not lines[j][0] and _UNDERLINE.match(lines[j][1]):
                    self._heading(out, at, 1 if "=" in lines[j][1] else 2, text)
                    j += 1
                else:
                    out.append({"t": "p", "c": self.inline(text)})
                i = j
        return out

    def _heading(self, out: list[dict], at: int, level: int, text: str) -> None:
        """題名が h1 なので、本文の見出しは h2 から。"""
        inside = self.inline(text)
        shown = plain(inside)
        node = {"t": "h", "n": max(level, 2), "id": heading_id(shown, self._ids)}
        self.outline.append({**node, "x": shown, "line": at})
        out.append({**node, "c": inside})

    def _starts(self, lines: list[Line], i: int) -> bool:
        """段落の途中でも、別のブロックが始まる行か。"""
        kind, line, _ = lines[i]
        if kind or HEADING.match(line) or _QUOTE.match(line) or _RULE.match(line):
            return True
        m = _ITEM.match(line)
        return bool(m and line[m.end():].strip(" ") and (m[2] in "-+*" or m[2][:-1] == "1")) or bool(self._columns(lines, i))

    def _goes_on(self, before: str, lines: list[Line], i: int) -> bool:
        """引用や箇条書きの、印を省いた続きの行か。"""
        while m := _QUOTE.match(before) or _ITEM.match(before):
            before = before[m.end():]
        return bool(before.strip(" ")) and "|" not in before and not HEADING.match(before) and not _RULE.match(before) and not _ITEM.match(lines[i][1]) and not self._starts(lines, i)

    def _quoted(self, lines: list[Line], i: int) -> tuple[list[Line], int]:
        inner: list[Line] = []
        while i < len(lines):
            kind, line, at = lines[i]
            m = _QUOTE.match(line)
            if m:
                rest = line[m.end():]
                if inner and not kind and _CONFLICT.match(rest):  # 矛盾は 1 件ずつ分ける(数が、点検と一覧に出る数と同じになる)
                    break
                inner.append((kind, rest, at))
            elif kind in (".", ">") or not kind and line.strip(" ") and not inner[-1][0] and self._goes_on(inner[-1][1], lines, i):
                inner.append(lines[i])
            else:
                break
            i += 1
        return inner, i

    def _listed(self, lines: list[Line], i: int, mark: str, depth: int) -> tuple[dict, int]:
        ordered = mark[-1] if mark[-1] in ".)" else ""
        node: dict = {"t": "ol", "n": int(mark[:-1]), "c": []} if ordered else {"t": "ul", "c": []}
        while i < len(lines):
            kind, line, at = lines[i]
            m = _ITEM.match(line) if kind in ("", "<") else None
            if not m or _RULE.match(line) or (m[2][-1] if ordered else m[2]) != (ordered or mark) or (m[2][-1] in ".)") != bool(ordered):
                break
            after = line[m.end():]
            width = m.end() if after and len(m[3]) <= 4 else m.end(2) + 1
            inner = [(kind, line[width:], at)]
            i += 1
            while i < len(lines):
                kind, line, at = lines[i]
                if kind in (".", ">"):
                    inner.append((kind, _cut(line, width), at))
                elif not line.strip(" "):
                    if len(inner) == 1 and not inner[0][1].strip(" "):  # 印だけの項目は、空行で終わる
                        break
                    inner.append((kind, "", at))
                elif line[:width].strip(" ") == "":
                    inner.append((kind, line[width:], at))
                elif not inner[-1][0] and self._goes_on(inner[-1][1], lines, i):
                    inner.append(lines[i])
                else:
                    break
                i += 1
            item: dict = {}
            if not inner[0][0] and (task := _TASK.match(inner[0][1])):
                item["done"] = task[1] != " "
                inner[0] = ("", inner[0][1][task.end():], inner[0][2])
            node["c"].append({**item, "c": self.blocks(inner, depth + 1)})
            while i < len(lines) and not lines[i][0] and not lines[i][1].strip(" "):
                i += 1
        return node, i

    def _columns(self, lines: list[Line], i: int) -> list[str] | None:
        """i 行目から表が始まるなら、列ごとのそろえ方。"""
        if i + 1 >= len(lines) or lines[i + 1][0] or "|" not in lines[i][1] or "-" not in lines[i + 1][1] or not _DELIMITER.match(lines[i + 1][1]):
            return None
        marks = _cells(lines[i + 1][1])
        if len(marks) > MAX_COLUMNS or len(_cells(lines[i][1])) != len(marks):
            return None
        return [{(True, True): "c", (True, False): "l", (False, True): "r"}.get((c[0] == ":", c[-1] == ":"), "") for c in marks]

    def _table(self, lines: list[Line], i: int, columns: list[str]) -> tuple[dict, int]:
        head = [self.inline(c) for c in _cells(lines[i][1])]
        rows, i = [], i + 2
        while i < len(lines) and not lines[i][0] and "|" in lines[i][1]:
            rows.append([self.inline(c) for c in _cells(lines[i][1], len(columns))])
            i += 1
        return {"t": "table", "align": columns, "head": head, "rows": rows}, i


def _cells(line: str, most: int = 0) -> list[str]:
    """表の 1 行を分ける。`\\|` は、コードの中でも、区切りにしない(GFM)。

    most 列より多い分は、最後の列に入れる。GFM では捨てるが、たいていは、コードの中の `a|b` を逃がし忘れたものなので、捨てると中身が消える。
    """
    line = line.strip(" ")
    cuts = [m.start() for m in re.finditer(r"\\.|\|", line) if m.group() == "|"]
    start, end = 0, len(line)
    if cuts and cuts[0] == 0:
        start = cuts.pop(0) + 1
    if cuts and cuts[-1] == end - 1:
        end = cuts.pop()
    if most:
        cuts = cuts[:most - 1]
    edges = [start - 1, *cuts, end]
    return [line[a + 1:b].strip(" ").replace("\\|", "|") for a, b in zip(edges, edges[1:])]


def _fenced(lines: list[Line], i: int) -> tuple[dict, int]:
    first = lines[i][1]
    width = len(first) - len(first.lstrip())
    info = first.strip().lstrip("`~").strip()
    body, i = [], i + 1
    while i < len(lines) and lines[i][0] in (".", ">"):
        i += 1
        if lines[i - 1][0] == ">":
            break
        body.append(_cut(lines[i - 1][1], width))
    lang = re.match(r"[\w+#.-]{1,30}", info)
    return {"t": "pre", **({"lang": lang.group().lower()} if lang else {}), "x": "\n".join(body)}, i


def _cut(line: str, width: int) -> str:
    """行の頭の空白を、width 桁まで落とす。"""
    if not width:
        return line
    lead = len(line) - len(line.lstrip(" \t"))
    return line[:lead].expandtabs(4)[width:] + line[lead:]


def _unescape(target: str) -> str:
    target = target[1:-1] if target.startswith("<") else target
    return re.sub(r"\\([!-/:-@\[-`{-~])", r"\1", target)


def _trim(url: str) -> str:
    """GFM の autolink と同じに、終わりの記号を落とす。"""
    end, opened, closed = len(url), url.count("("), url.count(")")
    while end:
        c = url[end - 1]
        if c == ")" and closed > opened:
            closed -= 1
        elif c not in "?!.,:;*_~'":
            break
        end -= 1
    return url[:end]


# common.HIDDEN_RE の写し
_HIDDEN = re.compile("(?![\t\n])[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069\U000e0000-\U000e007f]")


def _reveal(text: str) -> str:
    return _HIDDEN.sub(lambda m: m.group().encode("unicode_escape", "surrogatepass").decode("ascii"), text)


def mark(text: str, first: int = 0) -> list[Line]:
    """種別は、コードブロックの始まり `<`・中 `.`・終わり `>`、コードの外は空。first は、1 行目の番号。"""
    out: list[Line] = []
    fence = ""
    for at, line in enumerate(text.split("\n"), first):
        m = (_FENCE if fence else _FENCE_START).match(line)
        if fence:
            ends = m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence) and not m.group(2).strip()
            out.append((">" if ends else ".", line, at))
            fence = "" if ends else fence
        elif m and not (m.group(1)[0] == "`" and "`" in m.group(2)):
            fence = m.group(1)
            out.append(("<", line, at))
        else:
            out.append(("", line.expandtabs(4) if "\t" in line else line, at))
    return out


def read(body: str, title: str = "", known: set[str] | frozenset[str] = frozenset(), link: Callable[[str], dict | None] = lambda target: None) -> dict:
    """本文を読む。返すのは {blocks, notes(出てきた順の脚注の id), defs(根拠の一覧に無い脚注の定義), outline(見出し。line は、body の中の行番号)}。"""
    text = _reveal(body.replace("\r\n", "\n").replace("\r", "\n"))
    lines = mark(text.strip("\n"), len(text) - len(text.lstrip("\n")))
    if lines and not lines[0][0] and lines[0][1].strip() == f"# {title}".strip():
        lines = lines[1:]
    defs: dict[str, str] = {}
    kept = []
    for kind, line, at in lines:
        m = None if kind else _NOTE_DEF.match(line)
        if m:
            defs.setdefault(m[1], m[2].strip())
        else:
            kept.append((kind, line, at))
    reader = Reader(link, set(known) | set(defs))
    blocks = reader.blocks(kept)
    return {"blocks": blocks, "notes": list(reader.notes), "defs": {i: reader.inline(t) for i, t in defs.items() if i not in known and i in reader.notes}, "outline": reader.outline}
