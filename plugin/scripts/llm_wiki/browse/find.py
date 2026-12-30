"""人が語を打って探すための検索。全部のページと、その根拠を、メモリの中で当てて並べる。

端末の行を貼っても、うろ覚えの言葉でも着けるように、2 段で探す。
1. 書いたとおり。全部の条件に当たるページ(ページに無い語は、そのページの根拠の中も見る)。1 つも無ければ、`-lz:` や `[memory]` の記号を、ただの文字として読み直す
2. 一部の語。めったに出ない語ほど重く数えて、よく当たった順

AI の使う search.py とは別のもの。索引を使わないので、作り終えるのを待たずに、開いてすぐ探せる。語の切り方と重さは、見本の 100 ページの根拠にあるエラーの行と、話し言葉の問いで測って決めた。
"""
from __future__ import annotations

import math
import re
from collections import deque
from itertools import islice
from typing import Callable, NamedTuple

from .. import search
from ..common import MAX_LINE, X_PURGED, one_line, path_of_resource, reveal, short
from ..frontmatter import text_of
from ..pages import FENCE_START_RE, FOOTNOTE_REF_RE, LINK_RE, mark_code, mask_code
from . import query, views
from .library import Library, Page, parse
from .query import Node, Proof, fold, folded

# 1 回に返す数と、頼めるいちばん多い数。1 件から見せる行の数
HITS, MOST_HITS = 30, 300
HIT_LINES, PROOF_LINES, ALL_LINES = 3, 2, 200
# 一部の語だけの当たり: 出す数と、出すのに要る割合(語の重さで数えた、当たった分)。書いたとおりのものが ENOUGH 件あれば、出さない
LOOSE, LEAST, ENOUGH = 10, 0.25, 10
# 一部の語で探すときに使う語の数。貼った文が長いときは、名前や番号らしいものを残す
MAX_UNITS = 40
# 当たった所の重さ。題名・場所・探すための語・タグ > 本文 > 根拠
TOP, BODY, INSIDE = 2.0, 1.0, 0.8


# ---------------------------------------------------------------------------
# 根拠を、探せる形で持つ
# ---------------------------------------------------------------------------

class Proofs:
    """エラーの全文や打ったコマンドは、ページでなく根拠にある。最初は手元に無いので、裏で新しい方から取り寄せ、読めた分から探せるようにする。"""

    MOST = 40_000_000  # 持つ文字の数の上限
    BATCH = 300

    def __init__(self) -> None:
        self._kept: dict[str, tuple[str, Proof | None]] = {}  # 場所 → (中身の番号, 根拠)。None は、取り寄せられなかったもの
        self._size = 0
        self._queue: deque[str] = deque()

    @property
    def left(self) -> int:
        """まだ探せない数。"""
        return len(self._queue)

    @property
    def missing(self) -> int:
        return sum(proof is None for _, proof in list(self._kept.values()))

    def follow(self, library: Library) -> None:
        """読む位置が進んだら、増えた分だけを読む。"""
        oids, users = library.tree.oids, library.users
        for path in [p for p, (oid, _) in self._kept.items() if p not in users or oids.get(p) != oid]:
            self._drop(path)
        fresh = {path: max(library.pages[page].meta["updated"] for page in pages) for path, pages in users.items() if path in oids and path not in self._kept}
        self._queue = deque(sorted(fresh, key=lambda p: (fresh[p], p), reverse=True))

    def again(self, library: Library) -> None:
        """つながるようになったら、取り寄せられなかった分を、もう一度読む。"""
        for path in [p for p, (_, proof) in self._kept.items() if proof is None]:
            self._drop(path)
        self.follow(library)

    def _drop(self, path: str) -> None:
        _, old = self._kept.pop(path)
        self._size -= len(old.text) if old else 0

    def step(self, library: Library) -> bool:
        """次の分を読む。読むものが無ければ False。"""
        if not self._queue:
            return False
        if self._size > self.MOST:
            self._queue.clear()
            return False
        batch = list(islice(self._queue, self.BATCH))
        texts = library.tree.read_many(batch)
        for path in batch:
            self._kept[path] = library.tree.oids[path], self._read(texts[path]) if path in texts else None
            self._size += len(texts.get(path, ""))
            self._queue.popleft()  # 読めてから外す。途中で失敗したら、もう一度読む
        return True

    @staticmethod
    def _read(text: str) -> Proof:
        doc = parse(text)
        body = "" if doc and doc.get(X_PURGED) is True else reveal(doc.body.strip("\n") if doc else text)
        return Proof(one_line(text_of(doc.get("title"))) if doc else "", body, fold(body))

    def get(self, path: str) -> Proof | None:
        found = self._kept.get(path)
        return found and found[1]

    def of(self, row: dict) -> list[Proof]:
        """1 ページ(Library.facts の行)の根拠。"""
        return [proof for path in row["proofs"] if (proof := self.get(path))]


# ---------------------------------------------------------------------------
# 書いたとおりに
# ---------------------------------------------------------------------------

class Found(NamedTuple):
    node: Node               # 当てた条件
    plain: bool              # 記号を、ただの文字として読んだか
    hits: dict[int, bool]    # ページの番号と、根拠の中まで見て当たったか


def ask(library: Library, proofs: Proofs, text: str, plain: bool = False) -> Found:
    """書いたとおりの条件で探す。1 つも無ければ、記号の読み方を変えて、もう一度。plain なら、初めから文字として読む。"""
    def tried(node: Node, as_text: bool) -> Found:
        return Found(node, as_text, query.select(node, library.facts, library.now, proofs.of))
    if not text.strip():
        return Found(query.NOTHING, False, {})
    if plain:
        return tried(query.plain(text), True)
    node = query.read(text)
    first = tried(node, False) if query.top(node) != (query.NOTHING,) else Found(node, False, {})
    if first.hits:
        return first
    seen = {_plainly(node)}
    for other in (query.plain(text, _fields(node)), query.plain(text)):
        if _plainly(other) not in seen:
            seen.add(_plainly(other))
            if (found := tried(other, True)).hits:
                return found
    return first


def _fields(node: Node) -> list[Node]:
    """項目つきの条件。`[…]` は、端末の文にもよく出てくるので、条件のつもりだったとはみなさない。"""
    return [n for n in query.top(node) if n.kind == "field" and n.text != "prop"]


def _plainly(node: Node) -> tuple:
    return node.kind, node.text, tuple(map(_plainly, node.parts))


def alive(library: Library, found: Found, order: list[int]) -> dict[int, int | None]:
    """廃止のページは、案内だけなので、まとめた先に置き換える。使わないことにしたページは、除く。{出すページの番号: 当たった、もとのページの番号(そのまま出すなら None)}。

    状態や印やリンクで探したときは、そのまま出す。まとまりを指す条件だけのときは、出さない(画面の件数も、廃止を除いて数えている)。
    """
    if query.uses(found.node, "state", "has", "to", "from"):
        return dict.fromkeys(order)
    if not query.named(found.node):
        return dict.fromkeys(i for i in order if not library.pages[library.paths[i]].deprecated)
    paths, out = library.paths, {}
    for i in order:
        to = library.numbers[library.successor(paths[i])] if library.pages[paths[i]].deprecated else i
        if not library.pages[paths[to]].deprecated:
            out[to] = None if to == i else out.get(to, i)
    return out


# ---------------------------------------------------------------------------
# 一部の語で
# ---------------------------------------------------------------------------

_KANJI, _KATA, _HIRA = search._KANJI_RANGES, r"\u30a1-\u30fa\u30fc", r"\u3041-\u3096\u30fc"
# 端末の文を語に切る。0x… と、. - + # でつながった名前(libengine.so、c++、16-bit)は 1 つの語
_UNIT_RE = re.compile(rf"(?P<name>0x[0-9a-f]+|[a-z0-9_]+(?:[.\-+#]+[a-z0-9_]+)*[+#]*)|(?P<kata>[{_KATA}]+)|(?P<kanji>[{_KANJI}]+)|(?P<hira>[{_HIRA}]+)|(?P<other>[^\W_]+)")
# 語の後ろに付くもの(画面が、起動して)と、活用の終わり
_AFTER_RE = re.compile(r"(?:から|まで|より|には|では|とは|って|ので|のに|けど|して|した|が|を|に|は|の|へ|と|で|も|や)+")
_ENDING_RE = re.compile(r"(?:すぎる|られる|れる|される|する|した|して|しない|ない|ます|です|ている|ていた|いる|ある|なる|った|って|たら|れた|せない|たい)$")


class Unit(NamedTuple):
    """探す語。said は打たれた形、need は当てる形。"""
    said: str
    need: str
    kind: str


def units(text: str) -> list[Unit]:
    text = fold(text)
    out: list[Unit] = []
    ate = -1  # 送り仮名の 1 字目を、漢字と一緒に使った所
    for m in _UNIT_RE.finditer(text):
        said, kind, end = m[0], m.lastgroup, m.end()
        if said in search.STOPWORDS or kind == "name" and len(said) == 1:
            continue
        if kind == "kanji" and len(said) == 1 and re.match(f"[{_HIRA}]", text[end:end + 1]):  # 落ちる → 落ち
            out.append(Unit(said + text[end], said + text[end], "verb"))
            ate = end
        elif kind == "hira":
            rest = re.sub("^[るうくぐすつぬぶむ]", "", said[1:]) if ate == m.start() else said  # 落ちるのを → のを
            if re.match(f"[{_KANJI}{_KATA}a-z0-9]", text[m.start() - 1:m.start()]) and (particle := _AFTER_RE.match(rest)):
                rest = rest[particle.end():]
            if len(rest) >= 3:
                stem = _ENDING_RE.sub("", rest)
                out.append(Unit(rest, stem if len(stem) >= 3 else rest[:-1], kind))
        else:
            out.append(Unit(said, said[:-1] if kind == "kata" and said.endswith("ー") and len(said) > 3 else said, kind))
    out = list({u.need: u for u in out}.values()) or [Unit(t, t, "other") for t in dict.fromkeys(m[0] for m in _UNIT_RE.finditer(text))]
    if len(out) > MAX_UNITS:
        kept = set(sorted(out, key=lambda u: (u.kind != "name", not re.search(r"\d|_|\.", u.need), -len(u.need)))[:MAX_UNITS])
        out = [u for u in out if u in kept]
    return out


def _strict(unit: Unit) -> bool:
    """切れ端で当ててはいけない語か(LNK2019 で LNK20190、ld で build)。"""
    return unit.kind == "name" and (len(unit.need) <= 3 or any(c.isdigit() for c in unit.need))


def there(unit: Unit, text: str) -> float:
    """text(見比べる形)に、どれくらい当たるか(0〜1)。"""
    if unit.need in text:
        return 1.0 if not _strict(unit) or re.search(rf"(?<![a-z0-9]){re.escape(unit.need)}(?![a-z0-9])", text) else 0.0
    if unit.kind == "verb":
        return 0.5 if unit.need[0] in text else 0.0
    if unit.kind in ("kanji", "kata") and len(unit.need) >= 4:  # 「大文字小文字」で「大文字と小文字」
        pairs = [unit.need[i:i + 2] for i in range(len(unit.need) - 1)]
        part = sum(p in text for p in pairs) / len(pairs)
        return 0.8 * part if part >= 0.6 else 0.0
    return 0.0


class Near(NamedTuple):
    score: float
    share: float         # 語の重さで数えた、当たった割合
    number: int
    got: dict[Unit, float]


def nearest(library: Library, proofs: Proofs, wanted: list[Unit], pool: list[int]) -> list[Near]:
    """wanted の語に、よく当たった順。"""
    facts, rows = library.facts, []
    seen = dict.fromkeys(wanted, 0.0)
    for i in pool:
        row = facts[i]
        body, inside, got = folded(row["all"]), None, {}
        for unit in wanted:
            top = there(unit, row["top"])
            own = max(top, there(unit, body)) if top < 1 else 1.0
            deep = 0.0
            if own < 1:
                inside = proofs.of(row) if inside is None else inside
                deep = max((there(unit, p.folded) for p in inside), default=0.0)
            if own or deep:
                got[unit] = max(top * TOP, own * BODY, deep * INSIDE), max(own, deep)
                seen[unit] += max(own, deep)
        if got:
            rows.append((i, got))
    count = len(pool)
    weight = {u: math.log(1 + (count - n + 0.5) / (n + 0.5)) * (0.8 if u.kind == "hira" else 1) for u, n in seen.items()}
    whole = sum(weight.values()) or 1.0
    out = [Near(sum(weight[u] * score for u, (score, _) in got.items()), sum(weight[u] * part for u, (_, part) in got.items()) / whole, i, {u: weight[u] * part for u, (_, part) in got.items()}) for i, got in rows]
    out.sort(key=lambda n: (-n.score, facts[n.number]["path"]))
    return sorted((_often(library, n, weight) for n in out[:50]), key=lambda n: (-n.score, _standing(facts[n.number]), facts[n.number]["path"])) + out[50:]


def _often(library: Library, near: Near, weight: dict[Unit, float]) -> Near:
    """同じくらい当たったものは、語が何度も出てくる方を上に。"""
    text = folded(library.facts[near.number]["all"])
    score = near.score + sum(0.3 * weight[u] * math.log1p(min(text.count(u.need), 15)) / math.log(16) for u in near.got)
    return near._replace(score=score * search.favor(library.facts[near.number]["state"]))


_STATES = ("stable", "draft", "stale", "unchecked", "away", "deprecated")


def _standing(row: dict) -> tuple:
    return _STATES.index(row["state"]), -row["backlinks"]


# ---------------------------------------------------------------------------
# 答える
# ---------------------------------------------------------------------------

# 並べ替え。`-` を付けると、大きい・新しい方が上。何も選ばなければ、よく当たった順(語が無ければ、新しい順)
SORTS: dict[str, Callable[[dict], object]] = {"title": lambda r: fold(r["title"]), "path": lambda r: r["path"], "updated": lambda r: r["updated"], "created": lambda r: r["created"], "backlinks": lambda r: r["backlinks"], "until": lambda r: r["until"]}


def _order(library: Library, found: Found, sort: str) -> list[int]:
    rows, facts = library.rows, library.facts
    if (key := sort.removeprefix("-")) in SORTS:
        return sorted(sorted(found.hits, key=lambda i: rows[i]["path"]), key=lambda i: SORTS[key](rows[i]), reverse=sort.startswith("-"))
    words = [query.forms(w) for w in query.words_of(found.node)]
    if not words:
        return sorted(found.hits, key=lambda i: rows[i]["updated"], reverse=True)

    def rank(i: int) -> tuple:
        top, body = facts[i]["top"], folded(facts[i]["all"])
        title, most = fold(rows[i]["title"]), 0.0
        for forms in words:
            most += max(3.0 * (f in title) or TOP * (f in top) or BODY * (f in body) or INSIDE for f in forms) + 0.3 * math.log1p(min(max(map(body.count, forms)), 15)) / math.log(16)
        return rows[i]["state"] == "deprecated", -round(most * search.favor(rows[i]["state"]), 3), _standing(rows[i]), rows[i]["path"]
    return sorted(found.hits, key=rank)


def match(library: Library, proofs: Proofs, text: str, plain: bool = False) -> dict:
    """書いたとおりに当たったページの、全部の場所。一覧とグラフの絞り込みに使う。番号でなく場所で返す(返す間に Library が作り直されても、食い違わない)。"""
    found = ask(library, proofs, text, plain)
    return {**_read(library, proofs, text, found), "paths": [library.rows[i]["path"] for i in alive(library, found, _order(library, found, ""))]}


def _read(library: Library, proofs: Proofs, text: str, found: Found) -> dict:
    """どう読んで探したか。parts は、画面で 1 つずつ外せる条件(ただの語は入れない)。"""
    parts = [n for n in query.top(found.node) if n.end > n.start and (n.kind != "word" or not found.plain and text[n.start] == '"')]
    return {"version": library.version, "plain": found.plain, "explain": query.explain(found.node), "parts": [{"start": n.start, "end": n.end, "text": text[n.start:n.end]} for n in parts],
            "left": proofs.left, "missing": proofs.missing, "away": sum(state == "away" for state in library.states.values())}


def find(library: Library, proofs: Proofs, text: str, sort: str = "", plain: bool = False, start: int = 0, most: int = HITS) -> dict:
    """書いたとおりに当たったページと、足りなければ、その後に一部の語が当たったページ。"""
    found = ask(library, proofs, text, plain)
    exact = alive(library, found, _order(library, found, sort))
    words = [form for word in query.words_of(found.node) for form in query.forms(word)]
    out = {**_read(library, proofs, text, found), "total": len(exact), "from": start}
    if not start:
        out["paths"] = [library.rows[i]["path"] for i in exact]
        if not plain and not found.plain and found.hits and query.tricky(found.node):  # `cannot find -lz` を写したつもりなら、答えのページは除かれている
            other = query.plain(text)
            hits = query.select(other, library.facts, library.now, proofs.of)
            out["others"] = len(alive(library, Found(other, True, hits), list(hits)))  # 押したときに出る件数と、同じ数え方
    wanted = _wanted(text, found) if len(exact) < ENOUGH else []
    close = _loose(library, proofs, wanted, found, exact)
    ends = min(start + min(most or HITS, MOST_HITS), len(exact) + len(close))
    hits = []
    for i, was in list(exact.items())[start:ends]:
        hits.append({**_shown(library, proofs, was if was is not None else i, dict.fromkeys(words, 1.0), found.hits.get(i if was is None else was, False)), **_moved(library, i, was)})
    for near, (i, was) in close[max(0, start - len(exact)):max(0, ends - len(exact))]:
        hits.append({**_shown(library, proofs, near.number, {u.need: w for u, w in near.got.items()}, True), **_moved(library, i, was), "got": [u.said for u in near.got], "lack": [u.said for u in wanted if u not in near.got]})
    needs = [u.need for u in wanted] if close else []
    return {**out, "loose": len(close), "words": list(dict.fromkeys([*words, *needs])), "hits": hits}


def _wanted(text: str, found: Found) -> list[Unit]:
    """一部の語で探すときの語。条件の値は、本文に出てくる語ではないので入れない。"""
    words = query.words_of(found.node) if found.hits else [text[n.start:n.end] for n in query.top(query.plain(text, _fields(found.node))) if n.kind == "word"]
    return units(" ".join(words))


def _loose(library: Library, proofs: Proofs, wanted: list[Unit], found: Found, exact: dict[int, int | None]) -> list[tuple[Near, tuple[int, int | None]]]:
    """項目つきの条件に当たるページの中から(1 つも無ければ、全部のページから)、一部の語が当たるもの。"""
    if not wanted:
        return []
    everyone = list(range(len(library.rows)))
    fields = _fields(found.node)
    if found.hits:  # 除く語や OR も、書いたとおりに効いている。1 つも当たらないときは、`-lz` のような、ただの文字かもしれない
        fields = [n for n in query.top(found.node) if n.kind != "word"]
    pool = list(query.select(Node("all", tuple(fields)), library.facts, library.now, proofs.of)) or everyone if fields else everyone
    near = [n for n in nearest(library, proofs, wanted, pool) if n.share >= LEAST and n.number not in found.hits][:LOOSE * 2]
    placed = alive(library, found, [n.number for n in near])
    by = {n.number: n for n in near}
    return [(by[i if was is None else was], (i, was)) for i, was in placed.items() if i not in exact][:LOOSE]


def _moved(library: Library, i: int, was: int | None) -> dict:
    rows = library.rows
    return {"path": rows[i]["path"], "was": None if was is None else {"path": rows[was]["path"], "title": rows[was]["title"]}}


def _shown(library: Library, proofs: Proofs, i: int, needs: dict[str, float], deep: bool) -> dict:
    """1 件に見せる、当たった行。needs は {見比べる形の語: 重さ}。"""
    page = library.pages[library.paths[i]]
    lines = _lines(_visible(page), needs)
    best = sorted(sorted(lines, key=lambda n: (-lines[n], n))[:HIT_LINES])
    out = {"lines": views.lines_at(library, page, best), "more": len(lines) - len(best), "proof": None}
    if needs and (deep or len(needs) > 1):
        out["proof"] = _inside(proofs, page, needs, max(lines.values(), default=0.0), deep)
    return out


def _visible(page: Page) -> str:
    """本文の、画面に出る文字だけ(見比べる形)。リンクの行き先・脚注の名前・コードの囲みの行だけで当たった行を見せても、どこに当たったのか分からない。"""
    return fold("\n".join(("" if FENCE_START_RE.match(line) else line) if inside else _without(FOOTNOTE_REF_RE, 0, _without(LINK_RE, 3, line)) for inside, line in mark_code(page.body)))


def _without(pattern: re.Pattern, part: int, line: str) -> str:
    """当たった所の part 番目を、空白にする。行の中のコードは、画面にそのまま出るので、触らない。"""
    if "[" not in line or len(line) > MAX_LINE:
        return line
    for m in reversed(list(pattern.finditer(mask_code(line)))):
        if "\0" not in m[part]:
            line = f"{line[:m.start(part)]} {line[m.end(part):]}"
    return line


def _lines(text: str, needs: dict[str, float]) -> dict[int, float]:
    """当たった行の番号と、当たった語の重さ。"""
    out = {}
    for number, line in enumerate(text.split("\n")):
        if score := sum(w for need, w in needs.items() if need in line):
            out[number] = score
    return out


def _inside(proofs: Proofs, page: Page, needs: dict[str, float], own: float, deep: bool) -> dict | None:
    """いちばんよく当たった根拠と、その行。ページの行の方がよく当たっていれば、出さない。"""
    best = None
    for name, (resource, title) in page.sources.items():
        if proof := proofs.get(path_of_resource(resource)):
            lines = _lines(proof.folded, needs)
            score = max(lines.values(), default=0.0)
            if score > (best[0] if best else own if not deep else 0.0):
                best = score, name, resource, proof, title, lines
    if not best or best[0] <= own and not deep:
        return None
    _, name, resource, proof, title, lines = best
    chosen = sorted(sorted(lines, key=lambda n: (-lines[n], n))[:PROOF_LINES])
    text = proof.text.split("\n")
    return {"id": name, "path": short(path_of_resource(resource)), "title": proof.title or title, "lines": [{"n": n + 1, "x": text[n][:600]} for n in chosen]}


def lines(library: Library, name: str, words: list[str]) -> list[dict]:
    """1 ページの、当たった行の全部。"""
    page = library.pages[views.path_in(library, name)]
    return views.lines_at(library, page, sorted(_lines(_visible(page), dict.fromkeys((w for w in words if w), 1.0)))[:ALL_LINES])
