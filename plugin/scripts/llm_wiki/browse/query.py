"""検索欄の書き方を読み、ページに当てる。一覧とグラフの絞り込みも、同じ書き方を使う。

    静的リンク LNK2019            どちらも含む
    "影が 欠ける"                 この並びのとおりに含む
    (vulkan OR d3d12) -moltenvk   どちらかを含み、最後の語は含まない(括弧が無ければ、OR の右側だけで組になる)
    title:影 tag:shader           題名とタグ
    state:下書き updated:<30d     状態と、この 30 日の更新
    line:(cmake OBJECT)           同じ行に両方ある
    to:common/build/foo           そのページへリンクしている
    /LNK\\d{4}/                    正規表現
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import unicodedata
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Callable, Iterable, Iterator, NamedTuple, Sequence

from .. import pages
from ..common import NO_WINDOW, WikiError, format_time, parse_time

# 状態の名前と、画面での呼び名。away だけは、ページの状態ではなく、この PC がまだ中身を取り寄せられていないこと
STATES = {"draft": "下書き", "stable": "確定", "stale": "要再確認", "unchecked": "未点検", "away": "取り寄せ待ち", "deprecated": "廃止"}
# 廃止のうち、まとめ先の無いものの呼び名。状態の値は同じなので、`state:廃止` にも当たる
CLOSED = "使わない"
# 種類の呼び名。画面では、英語の名前と並べて出す所がある(parts.js の typeBoth)。wiki ごとに足した種類は、名前のまま出す
KINDS = {"Finding": "事実", "Trap": "はまりどころ", "Playbook": "手順", "Decision": "判断"}

MAX_QUERY = 1000
MAX_DEPTH = 20
# 正規表現は、書き方しだいで終わらなくなる。別のプロセスで動かして、この秒数で止める
REGEX_SECONDS = 5

# 項目の名前と、画面での呼び名(呼び名でも書ける)
FIELDS = {
    "title": "題名", "path": "場所", "tag": "タグ", "keyword": "探すための語", "description": "説明", "body": "本文", "code": "コード", "line": "同じ行", "block": "同じ段落", "section": "同じ節",
    "scope": "scope", "type": "種類", "state": "状態", "confidence": "確度", "user": "書いた人", "verified": "確かめた人", "evidence": "根拠",
    "to": "リンク先", "from": "リンク元", "updated": "更新", "created": "作成", "until": "期限", "backlinks": "リンク元の数", "links": "リンク先の数", "checks": "確かめた人の数", "has": "印", "prop": "項目",
    "match-case": "大文字と小文字",
}
ALIASES = {name: key for key, name in FIELDS.items() if key != "prop"} | {"file": "title", "content": "body", "語": "keyword", "行": "line", "段落": "block", "節": "section", "人": "user"}
FLAGS = {"care": "見直しが要る", "contradiction": "矛盾がある", "unreviewed": "審査を通っていない", "broken": "リンク切れがある", "unreadable": "読めない", "orphan": "どこともつながらない", "unused": "使っていない根拠がある",
         "pending": "未公開", "code": "コードがある", "table": "表がある"}
# 印の短い呼び名。画面の札と、検索の書き方に使う
SIGNS = {"care": "見直し", "contradiction": "矛盾", "unreviewed": "審査なし", "broken": "リンク切れ", "unreadable": "読めない", "orphan": "孤立", "unused": "未使用の根拠", "pending": "未公開", "code": "コード", "table": "表"}
_FLAG_OF = {name: key for key in FLAGS for name in (key, FLAGS[key], SIGNS[key])}
NUMBERS = ("backlinks", "links", "checks")
DATES = ("updated", "created", "until")
# 本文を区切って、同じ区切りの中に全部あるかを見るもの
_PARTS = {"line": r"\n", "block": r"\n[ \t]*\n", "section": r"\n(?=#{1,6} )"}
# 決まった値の中から選ぶもの。含むかではなく、同じかどうかで見る
EXACT = ("scope", "type", "state", "confidence", "tag", "user", "verified", "has", "to", "from")
# 日数の書き方(<30d、>2w、<6月)と、その日数・呼び名
_SPAN_RE = re.compile(r"([<>])(\d{1,5})([dwmy日週月年])")
_SPANS = {"d": (1, "日"), "日": (1, "日"), "w": (7, "週間"), "週": (7, "週間"), "m": (30, "か月"), "月": (30, "か月"), "y": (365, "年"), "年": (365, "年")}
# 本文を読むときに光らせる語が入る項目
SPOKEN = ("title", "keyword", "description", "body", "code", "line", "block", "section", "match-case")


def fold(text: str) -> str:
    """見比べるための形。全角と半角、大文字と小文字を区別しない。"""
    return unicodedata.normalize("NFKC", text).casefold()


@lru_cache(maxsize=30_000)
def _folded_long(text: str) -> str:
    return fold(text)


def folded(text: str) -> str:
    """長い本文は、見比べる形を覚えておく(検索のたびに作り直すと、ページが多いときに遅い)。"""
    return _folded_long(text) if len(text) > 200 else fold(text)


_HIRAGANA_RE = re.compile("[\u3041-\u3096ー]{3,}")
_KATAKANA_RE = re.compile("[\u30a1-\u30ffー]{4,}")


def forms(word: str) -> list[str]:
    """探す語の、見比べる形。変換する前の「ふぁいる」でも「ファイル」に、「サーバー」でも「サーバ」に当たるようにする。"""
    base = fold(word)
    kata = "".join(chr(ord(c) + 0x60) if c != "ー" else c for c in base) if _HIRAGANA_RE.fullmatch(base) else base
    short = kata[:-1] if kata.endswith("ー") and _KATAKANA_RE.fullmatch(kata) else kata
    return [short] if kata == base else [base, short]


# ---------------------------------------------------------------------------
# 読み取り
# ---------------------------------------------------------------------------

class Node(NamedTuple):
    """kind は all / any / not / word / regex / field(text が項目の名前)。start と end は、元の文の中の場所。"""
    kind: str
    parts: tuple["Node", ...] = ()
    text: str = ""
    start: int = 0
    end: int = 0


NOTHING = Node("all")
_TOKEN_RE = re.compile(r'\s*(?:(?P<or>OR(?=[\s(]|$))|(?P<open>\()|(?P<close>\))|"(?P<phrase>[^"]*)"?|/(?P<regex>(?:[^/\\\n]|\\.)+)/(?=[\s)]|$)'
                       r'|\[(?P<prop>[^\[\]:]+)(?::(?P<value>[^\[\]]*))?\]|(?P<word>[^\s()"]+))')
_FIELD_RE = re.compile(r"^([^\s:：\"()/\[\]]+)[:：]")


class _Reader:
    """閉じ忘れなどは、間違いとして止めずに、読める所まで読む。"""

    def __init__(self, text: str) -> None:
        self.text = text
        self.pos = 0

    def _next(self) -> re.Match | None:
        return _TOKEN_RE.match(self.text, self.pos)

    def group(self, depth: int = 0) -> Node:
        start, groups = self.pos, [[]]
        while (m := self._next()) and not (m["close"] and depth):
            if m["or"] or m["close"]:  # 開いていない括弧は読み飛ばす
                self.pos = m.end()
                groups += [[]] if m["or"] else []
            else:
                groups[-1].append(self.one(m, depth))
        made = [g[0] if len(g) == 1 else Node("all", tuple(g), "", g[0].start, g[-1].end) for g in groups if g]
        return made[0] if len(made) == 1 else Node("any", tuple(made), "", start, self.pos) if made else NOTHING

    def one(self, m: re.Match, depth: int) -> Node:
        start = len(self.text[:m.end()]) - len(m.group().lstrip())
        self.pos = m.end()
        if m["open"]:
            inner = self.group(depth + 1) if depth < MAX_DEPTH else NOTHING
            closing = self._next()
            self.pos = closing.end() if closing and closing["close"] else self.pos
            return inner._replace(start=start, end=self.pos)
        if m["phrase"] is not None:
            return Node("word", (), m["phrase"], start, m.end())
        if m["regex"]:
            return Node("regex", (), m["regex"], start, m.end())
        if m["prop"]:
            return Node("field", (Node("word", (), m["prop"].strip()), _Reader(m["value"] or "").group()), "prop", start, m.end())
        word, after = m["word"], self.text[m.end():m.end() + 1]
        if word[0] == "-" and word[:2] != "--" and (len(word) > 1 or after in ('"', "(")):  # `--build` は、コマンドの引数
            return self._rest("not", "", start, start + 1, depth)
        name = _FIELD_RE.match(word)
        key = name and ALIASES.get(name[1].lower(), name[1].lower())
        if name and key in FIELDS and key != "prop":
            return self._rest("field", key, start, start + name.end(), depth)
        return Node("word", (), word, start, m.end())

    def _rest(self, kind: str, text: str, start: int, pos: int, depth: int) -> Node:
        """`-` や `tag:` に、間を空けずに続くもの。まだ何も続いていなければ、無いのと同じ。"""
        self.pos = pos
        m = self._next() if depth < MAX_DEPTH and self.text[pos:pos + 1].strip() else None
        if not m or m["close"] or m["or"]:
            return NOTHING._replace(start=start, end=pos)
        inner = self.one(m, depth + 1)
        return Node(kind, (inner,), text, start, inner.end)


def read(text: str) -> Node:
    return _Reader(text[:MAX_QUERY]).group()


def plain(text: str, keep: Iterable[Node] = ()) -> Node:
    """記号も、ただの文字として読む(端末から写した `-lz:` や `[memory]` は、書き方のつもりで打ったものではない)。keep の条件だけは、そのまま残す。"""
    parts: list[Node] = []
    at, text = 0, text[:MAX_QUERY]
    for kept in [*keep, NOTHING._replace(start=len(text))]:
        parts += [Node("word", (), m[0], m.start(), m.end()) for m in re.compile(r"\S+").finditer(text, at, kept.start)]
        parts += [kept] if kept.end else []
        at = kept.end
    return parts[0] if len(parts) == 1 else Node("all", tuple(parts), "", 0, len(text)) if parts else NOTHING


def top(node: Node) -> tuple[Node, ...]:
    """全部を満たす条件の並び。画面では、1 つずつ外せる札にする。"""
    return node.parts if node.kind == "all" else (node,)


def _walk(node: Node) -> Iterator[Node]:
    yield node
    for part in node.parts:
        yield from _walk(part)


def words_of(node: Node) -> list[str]:
    """光らせる語。よく当たった順に並べるのにも使う。除く語と、本文に出てこない項目の値は入れない。"""
    if node.kind == "word":
        return [node.text] if node.text.strip() else []
    if node.kind in ("not", "regex") or node.kind == "field" and node.text not in SPOKEN:
        return []
    return list(dict.fromkeys(word for part in node.parts for word in words_of(part)))


def uses(node: Node, *fields: str) -> bool:
    return any(n.kind == "field" and n.text in fields for n in _walk(node))


def named(node: Node) -> bool:
    """語か名前で、ページそのものを探しているか。`scope:common` や `path:common/` のように、まとまりを指す条件だけなら、そうではない。"""
    return bool(words_of(node)) or any(n.kind == "regex" or n.kind == "field" and n.text == "path" and not all(p.text.endswith("/") for p in n.parts) for n in _walk(node))


def tricky(node: Node) -> bool:
    """そのつもりが無くても、記号のために入ってしまう条件(除く語、`[…]`、正規表現)があるか。"""
    return any(n.kind in ("not", "regex") or n.kind == "field" and n.text == "prop" for n in _walk(node))


# ---------------------------------------------------------------------------
# どう読んだかの説明
# ---------------------------------------------------------------------------

def explain(node: Node) -> str:
    """検索の書き方をどう読んだかを、日本語で。"""
    words = tuple(n for n in top(node) if n.kind == "word")
    return "、".join(map(_say, [*([Node("all", words)] if words else []), *(n for n in top(node) if n.kind != "word" and (n.parts or n.text))]))


def _say(node: Node) -> str:
    """1 つの条件を、文にする。"""
    fields = any(n.kind == "field" for n in _walk(node))
    if node.kind == "not":
        said = _say(node.parts[0])
        return f"{said[:-1]}まない" if node.parts[0].kind in ("word", "regex") else f"{said}{'もの' if said[-1] in 'るむい' else 'のもの'}を除く"
    if node.kind == "field":
        return _say_field(node.text, *node.parts)
    if fields and node.kind in ("any", "all"):
        return " または ".join(map(_say, node.parts)) if node.kind == "any" else f"({'、'.join(map(_say, node.parts))})"
    return f"{_name(node)}を含む"


def _name(node: Node, inside: bool = False) -> str:
    """条件を、文の中の語にする。"""
    if node.kind in ("word", "regex"):
        return f"「{node.text}」" if node.kind == "word" else f"正規表現 /{node.text}/ "
    if node.kind == "field":
        return f"({_say(node)})"
    if node.kind == "not":
        return f"{_name(node.parts[0], True)}以外"
    gone = [_name(p.parts[0], True) for p in node.parts if p.kind == "not"] if node.kind == "all" else []
    kept = [_name(p, True) for p in node.parts if not gone or p.kind != "not"]
    said = ("か" if node.kind == "any" else "と").join(kept) + (f"({'と'.join(gone)}を除く)" if gone else "")
    return f"({said})" if inside and len(node.parts) > 1 else said


_SIGNS = {"": ("", ""), ">": (" より多い", " より後"), ">=": (" 以上", " 以降"), "<": (" より少ない", " より前"), "<=": (" 以下", " 以前")}


def _say_field(name: str, inner: Node, value: Node = NOTHING) -> str:
    word = unicodedata.normalize("NFKC", inner.text) if inner.kind == "word" else ""
    if name == "prop":
        return f"項目「{inner.text}」が{_name(value)}" if value.parts or value.text else f"項目「{inner.text}」がある"
    if name in DATES and (m := _SPAN_RE.fullmatch(word)):
        far = "先" if name == "until" else "前"
        return f"{FIELDS[name]}が {m[2]} {_SPANS[m[3]][1]}{'以内' if m[1] == '<' else 'より' + far}"
    if name in (*NUMBERS, *DATES) and (m := re.fullmatch(r"([<>]=?)?([\d-]+)", word)):
        return f"{FIELDS[name]}が {m[2]}{_SIGNS[m[1] or ''][name in DATES]}"
    if name == "has" and word:
        return FLAGS[_FLAG_OF[fold(word)]] if fold(word) in _FLAG_OF else word
    if name in ("state", "type") and (called := {fold(k): v if name == "state" else f"{k}({v})" for k, v in (STATES if name == "state" else KINDS).items()}.get(fold(word))):
        return f"{FIELDS[name]}が「{called}」"
    if name in ("to", "from"):
        return f"{_name(inner)}{'へリンクしている' if name == 'to' else 'からリンクされている'}"
    if name in _PARTS:
        return f"{FIELDS[name]}に{_name(inner)}がある"
    return f"{FIELDS[name]}が{_name(inner)}" if name in (*EXACT, *NUMBERS, *DATES) else f"大文字と小文字も区別して{_name(inner)}を含む" if name == "match-case" else f"{FIELDS[name]}に{_name(inner)}を含む"


# ---------------------------------------------------------------------------
# 当てる
# ---------------------------------------------------------------------------

def _wrong(message: str) -> WikiError:
    """画面にそのまま出る文なので、ここだけ「です・ます」で書く。"""
    return WikiError(message, state="errors")


def _compiled(pattern: str, case: bool) -> re.Pattern:
    try:
        return re.compile(pattern, 0 if case else re.IGNORECASE)
    except (re.error, OverflowError, RecursionError) as e:
        raise _wrong(f"正規表現として読めません: /{pattern}/({e})") from e


def _compare(sign: str, left: object, right: object) -> bool:
    return {"<": left < right, "<=": left <= right, ">": left > right, ">=": left >= right}.get(sign, left == right)


def _number(text: str, value: int) -> bool:
    m = re.fullmatch(r"([<>]=?)?(\d{1,9})", text)
    if not m:
        raise _wrong(f"数で書いてください(例: 0、>3): {text}")
    return _compare(m[1] or "", value, int(m[2]))


def _day(value: str) -> str:
    """画面に出る日付。書いた時刻は UTC なので、この PC の日付にする(朝に書いたページが、前の日になる)。"""
    at = parse_time(value) if len(value) > 10 else None
    try:
        return f"{at.astimezone():%Y-%m-%d}" if at else value
    except (OSError, OverflowError, ValueError):  # Windows では、1970 年より前や、ずっと先の時刻を、この PC の時刻に直せない
        return value[:10]


def _date(text: str, value: str, now: datetime, ahead: bool) -> bool:
    """`2026-10`(その月)、`>2026-10-01`(より後)、`<30d`(30 日以内)。ahead は、これから来る日付(期限)。"""
    if m := _SPAN_RE.fullmatch(text):
        at = parse_time(value)
        far = at and (at - now if ahead else now - at)
        return bool(at) and _compare(m[1], far, timedelta(days=int(m[2]) * _SPANS[m[3]][0])) and (not ahead or far >= timedelta(0))
    if m := re.fullmatch(r"([<>]=?)?(\d{4}(?:-\d{2}(?:-\d{2})?)?)", text):
        return bool(value) and _compare(m[1] or "", _day(value)[:len(m[2])], m[2])
    raise _wrong(f"日付は、2026-10、>2026-10-01、<30d(30 日以内)の形で書いてください: {text}")


@lru_cache(maxsize=16)
def _code(body: str) -> tuple[str, frozenset[str]]:
    """本文の、コードブロックの中だけと、その行の集まり。行ごとに当てる条件の中では、同じページで何度も使う。"""
    lines = [line for inside, line in pages.mark_code(body) if inside]
    return "\n".join(lines), frozenset(lines)


class Proof(NamedTuple):
    """根拠 1 件の、書かれたままの文と、見比べる形。"""
    title: str
    text: str
    folded: str


class _Place(NamedTuple):
    """探す所。exact なら同じかどうか、case なら大文字と小文字も見る。part は、もう所を選んであるか(重ねた条件は、その中だけを見る)。proofs は、texts に無い語を、続けて探す根拠。"""
    texts: list[str]
    exact: bool = False
    case: bool = False
    part: bool = False
    proofs: Sequence[Proof] = ()


class Matcher:
    """1 つの検索を、ページごとに当てる。ページは、項目の名前から値を引ける辞書(Library.facts)。proofs は、そのページの根拠を返す。"""

    def __init__(self, node: Node, now: datetime, proofs: Callable[[dict], Sequence[Proof]] = lambda _: ()) -> None:
        self.node = node
        self.now = now
        self.proofs = proofs
        # 間違った書き方は、当たるページが無いときでも伝える
        for word in (w.text for n in _walk(node) if n.kind == "field" and n.text == "has" for w in _walk(n) if w.kind == "word" and fold(w.text) not in _FLAG_OF):
            raise _wrong(f"has: に使えるのは、{'・'.join(SIGNS.values())} です: {word}")
        self.patterns = {(n.text, case): _compiled(n.text, case) for n in _walk(node) if n.kind == "regex" for case in (False, True)}

    def __call__(self, page: dict, deep: bool = False) -> bool:
        """deep なら、ページに無い語を、そのページの根拠の中にも探す。"""
        proofs = self.proofs(page) if deep else ()
        return bool(proofs or not deep) and self._match(self.node, page, _Place([page.get("all", "")], proofs=proofs))

    def _match(self, node: Node, page: dict, place: _Place) -> bool:
        if node.kind == "all":
            return all(self._match(p, page, place) for p in node.parts)
        if node.kind == "any":
            return any(self._match(p, page, place) for p in node.parts)
        if node.kind == "not":  # 除く語が根拠にあるだけのページは、除かない
            return not self._match(node.parts[0], page, place._replace(proofs=()))
        if node.kind == "field":
            return self._field(node, page, place)
        if node.kind == "regex":
            return any(map(self.patterns[node.text, place.case].search, place.texts))
        if place.exact:
            return any(node.text == t if place.case else fold(node.text) == folded(t) for t in place.texts)
        if place.case:
            return any(node.text in t for t in place.texts) or any(node.text in p.text for p in place.proofs)
        words = forms(node.text)
        return any(word in folded(t) for word in words for t in place.texts) or any(word in p.folded for word in words for p in place.proofs)

    def _field(self, node: Node, page: dict, place: _Place) -> bool:
        name, inner, case = node.text, node.parts[0], place.case
        if name == "match-case":
            return self._match(inner, page, place._replace(case=True) if place.part else _Place([page.get("all", "")], case=True, proofs=place.proofs))
        if name == "evidence":
            proofs = self.proofs(page)
            return self._match(inner, page, _Place([*page["evidence"], *(p.text for p in proofs)] if _hard(inner) else page["evidence"], case=case, part=True, proofs=proofs))
        if name == "prop":
            values = page["prop"].get(fold(inner.text))
            return values is not None and self._match(node.parts[1], page, _Place(values, case=case, part=True))
        if name in _PARTS:  # 重ねたら、区切った中を、さらに区切る
            texts = [*place.texts, *(p.text for p in place.proofs)] if place.part else [page["body"]]
            # 本文の全部に無ければ、区切った中にも無い(区切って見比べるのは遅い)。重ねた中でもすると、1 段ごとに 2 倍かかる
            whole = place.part or any(n.kind == "not" for n in _walk(inner)) or self._match(inner, page, _Place(texts, case=case, part=True))
            return whole and any(self._match(inner, page, _Place([t], case=case, part=True)) for text in texts for t in re.split(_PARTS[name], text))
        if name == "code":
            code, own = _code(page["body"])
            return self._match(inner, page, _Place(["\n".join(line for line in t.split("\n") if line in own) for t in place.texts] if place.part else [code], case=case, part=True))
        if name in NUMBERS:
            return self._test(inner, lambda text: _number(text, page[name]))
        if name in DATES:
            return self._test(inner, lambda text: _date(text, page[name], self.now, name == "until"))
        value = page[name] if isinstance(page[name], list) else [page[name]]
        if called := {"state": STATES, "has": FLAGS, "type": KINDS}.get(name):  # 英語の名前でも、画面の呼び名でも書ける
            value = [v for key in value for v in (key, called.get(key, key), *([SIGNS[key]] if name == "has" else []))]
            value += [CLOSED] if name == "state" and page["state"] == "deprecated" and not page["next"] else []
        return self._match(inner, page, _Place(value, name in EXACT, case, part=True))

    def _test(self, node: Node, test: Callable[[str], bool]) -> bool:
        if node.kind == "word":
            return test(unicodedata.normalize("NFKC", node.text))
        if node.kind in ("all", "any"):
            return (all if node.kind == "all" else any)(self._test(p, test) for p in node.parts)
        if node.kind == "not":
            return not self._test(node.parts[0], test)
        raise _wrong("数や日付には、比べる値を書いてください(例: >3、2026-10)")


def _hard(node: Node) -> bool:
    return any(n.kind == "regex" for n in _walk(node))


def _needed(nodes: list[Node]) -> set[str]:
    """当てるのに要る項目。別のプロセスには、これだけを渡す。"""
    fields = {n.text for node in nodes for n in _walk(node) if n.kind == "field"}
    return {"all"} | ({"next"} if "state" in fields else set()) | {name for name in fields if name not in (*_PARTS, "code", "match-case")} | ({"body"} if fields & {*_PARTS, "code"} else set())


def select(node: Node, rows: list[dict], now: datetime, proofs: Callable[[dict], Sequence[Proof]] = lambda _: ()) -> dict[int, bool]:
    """当たったページの番号と、根拠の中まで見て当たったか。"""
    hard = [n for n in top(node) if _hard(n)]
    light = Node("all", tuple(n for n in top(node) if not _hard(n)))
    Matcher(node, now)  # 間違った正規表現は、当てる前に伝える
    match = Matcher(light, now, proofs)
    spoken = bool(words_of(light))  # 語が無ければ、根拠の中を見ても変わらない
    found: dict[int, bool] = {}
    for i, row in enumerate(rows):
        if match(row):
            found[i] = False
        elif spoken and match(row, deep=True):
            found[i] = True
    return _apart(hard, rows, found, now, proofs) if hard and found else found


def _apart(hard: list[Node], rows: list[dict], left: dict[int, bool], now: datetime, proofs: Callable[[dict], Sequence[Proof]]) -> dict[int, bool]:
    """正規表現の入った条件を、別のプロセスで当てる。"""
    needed = _needed(hard)
    asked = json.dumps({"nodes": hard, "now": format_time(now), "rows": [{**{key: rows[i][key] for key in needed}, "proofs": [p.text for p in proofs(rows[i])] if "evidence" in needed else []} for i in left]}).encode()
    root = Path(__file__).resolve().parents[2]
    if not root.is_dir():
        raise _wrong("プラグインが新しくなったので、正規表現では探せません。一度開き直してください")
    try:
        done = subprocess.run([sys.executable, "-I", "-c", "import sys; sys.path.insert(0, sys.argv[1]); from llm_wiki.browse.query import answer; answer()", str(root)],
                              input=asked, capture_output=True, timeout=REGEX_SECONDS, creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired as e:
        raise _wrong("この正規表現は、時間がかかりすぎるので止めました。短くするか、語も足して絞り込んでください") from e
    if done.returncode:
        raise _wrong("正規表現で探せませんでした")
    kept = json.loads(done.stdout)
    return {i: deep for n, (i, deep) in enumerate(left.items()) if kept[n]}


def _node(found: list) -> Node:
    kind, parts, text, start, end = found
    return Node(kind, tuple(map(_node, parts)), text, start, end)


def answer() -> None:
    """正規表現を当てる、別のプロセスの入口。ほかの条件は、呼ぶ側で当ててある。"""
    asked = json.loads(sys.stdin.buffer.read())
    match = Matcher(Node("all", tuple(map(_node, asked["nodes"]))), parse_time(asked["now"]), lambda row: [Proof("", t, fold(t)) for t in row["proofs"]])
    print(json.dumps([match(row) for row in asked["rows"]]))
