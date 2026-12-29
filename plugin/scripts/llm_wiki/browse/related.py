"""リンクのほかの、ページどうしの関係: リンクになっていない言及、似た話題、同じ根拠、一緒に変わったページ。

1 ページを読むだけで分かること(Words)と、全部のページを並べて初めて分かること(Related)を分ける。Words は、変わったページの分だけ作り直す。
Library・Page は browse/library.py のもの。
"""
from __future__ import annotations

import heapq
import math
import re
import unicodedata
from collections import Counter, defaultdict
from functools import cached_property, lru_cache
from typing import Iterable, NamedTuple

from .. import pages, search
from ..common import MAX_LINE, scope_of, short
from ..repo import Repo, is_page
from .library import Library, Page

_KANJI = "\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u3005"
_KATA = "\u30a1-\u30ff"
# 字の種類が同じ続き。漢字とカタカナは、くっついて 1 つの語になるので(静的リンク)、1 続きとみなす。ひらがなは、語の切れ目とみなす
_RUN_RE = re.compile(f"[{_KANJI}{_KATA}]+|[a-z0-9_]+|(?:(?![{_KANJI}\u3041-\u30ff])[^\\W_])+")
# サーバー と サーバ、フォルダー と フォルダ を同じにする
_LONG_RE = re.compile(f"(?<=[{_KATA}]{{3}})\u30fc(?![{_KATA}])")
_KANJI_RE = re.compile(f"[{_KANJI}]")
_KATA_RE = re.compile(f"[{_KATA}]+")
_HIRAGANA_RE = re.compile("[\u3041-\u309f\u30fc]+")
# 語の後ろに 1 字だけ付いて、意味を変えないもの(証明書側、描画時、接続後、英語の複数形)
_TAILS = {"K": set("時後前中用側等類内外上下毎別先元間"), "A": {"s"}, "O": set()}
_TAIL_CHARS = _TAILS["K"] | _TAILS["A"]
# ありふれた語の形。番号や記号の入った名前と違って、そのページと関係の無い所にも、よく出てくる
_PLAIN_RE = re.compile("[A-Za-z]?[a-z]+|[A-Z]+")
_KANJI_WORD_RE = re.compile(f"[{_KANJI}]{{1,4}}")
_KATA_WORD_RE = re.compile(f"[{_KATA}]{{1,6}}")
_AMOUNT_RE = re.compile(f"[約±+-]?\\d[\\d.,:/~-]*\\s*(?:[{_KANJI}{_KATA}%°]{{1,4}}|[nuμm]?s|[kmgt]?i?b|px|[kmg]?hz|fps|dpi|[kmc]?m|x)?", re.IGNORECASE)
_ACTION_RE = re.compile(f"[{_KANJI}]{{1,4}}(?:[\u3041-\u309f]{{1,5}}|(?:(?![がをにでのはと])[\u3041-\u309f]){{1,2}}[{_KANJI}][\u3041-\u309f]{{0,4}})")

# これより多くのページが持つ語は、どのページのことか分からないので、言及とみなさない(似た話題の語としては使う)
MAX_OWNERS = 3
# 同じ根拠・同じタグが、これより多くのページにあれば、つながりとみなさない
MAX_SHARED = {"evidence": 10, "tag": 30}
# つながりの強さ(0〜1)。いくつもあれば、1 - (1 - a)(1 - b)… で合わせる
STRENGTH = {"moved": 1.0, "link": 0.9, "evidence": 0.7, "topic": 0.7, "mention": 0.5, "together": 0.35, "tag": 0.15}


# ---------------------------------------------------------------------------
# 1 ページから分かること
# ---------------------------------------------------------------------------

class Words(NamedTuple):
    said: str               # 言及を探す文章(norm の後)。行の数は、本文と同じ
    names: dict[str, str]   # このページを指す語(題名と keywords。ありふれた語は除く)。norm の後 → 元の書き方
    topic: frozenset[str]   # 話題の語


def norm(text: str) -> str:
    return _LONG_RE.sub("", unicodedata.normalize("NFKC", text).lower())


def words_of(page: Page) -> Words:
    """文章は、コードブロックとリンクを抜いたもの。行内コードは残す(エラーコードや名前は、ほとんどがそこに書いてある)。"""
    lines = []
    for inside, line in pages.mark_code(page.body):
        if inside or len(line) > MAX_LINE:
            line = ""
        elif "](" in line:
            line = pages.LINK_RE.sub(" \0 ", line)
        lines.append(line)
    names: dict[str, str] = {}
    if page.deprecated or not page.readable:  # 案内だけのページは、言及の相手にも、似た話題の相手にもしない
        return Words(norm("\n".join(lines)), {}, frozenset())
    for word in (page.meta["title"], *page.meta["keywords"]):
        if usable(name := norm(word)) and not plain(word):
            names.setdefault(name, word)
    return Words(norm("\n".join(lines)), names, frozenset(search.topic_tokens(page.meta["title"], page.meta["keywords"])))


# ---------------------------------------------------------------------------
# 言及: ほかのページの題名か keywords が、リンクになっていない形で出てくる所
# ---------------------------------------------------------------------------

@lru_cache(maxsize=8192)
def _kind(ch: str) -> str:
    """字の種類(漢字とカタカナ K・ひらがな H・英数字 A・ほかの文字 O・記号と端は空)。"""
    if not ch:
        return ""
    if ch.isascii():
        return "A" if ch.isalnum() or ch == "_" else ""
    if _KANJI_RE.match(ch) or _KATA_RE.match(ch):
        return "K"
    return "H" if "\u3041" <= ch <= "\u309f" else "O" if ch.isalpha() else ""


def usable(name: str) -> bool:
    """言及を探すのに使える語か(norm の後の形)。短い語は、別の意味で出てくることが多い。"""
    if name.isascii():
        return len(name) >= 3 and not name.isdigit() and name not in search.STOPWORDS
    return len(name) >= (4 if _HIRAGANA_RE.fullmatch(name) else 2 if _KANJI_RE.search(name) else 3)


def plain(word: str) -> bool:
    """そのページのことを指しているとは限らない、ありふれた語か。word は元の書き方。

    ただの英単語と略語(cache、TLS)、短い熟語(設定、強制終了)、短いカタカナ語(レビュー)、数と単位(30 秒)、動きや様子だけの語(上書き、見つからない)。
    似た話題を見つけるときには、これも使う。
    """
    name = unicodedata.normalize("NFKC", word).strip()
    return bool(_PLAIN_RE.fullmatch(name) or _KANJI_WORD_RE.fullmatch(name) or _KATA_WORD_RE.fullmatch(name) or _AMOUNT_RE.fullmatch(name) or _ACTION_RE.fullmatch(name))


def _starts(text: str, at: int) -> bool:
    """語の始まりとして自然な所か。同じ続きの途中からは始まらない(静的リンク の リンク は、別の語)。"""
    if at > 1 and text[at].isdigit() and text[at - 1] in ".," and text[at - 2].isdigit():  # 「0.21 秒」の中の「21 秒」
        return False
    return not at or not (kind := _kind(text[at])) or _kind(text[at - 1]) != kind


def _ends(text: str, end: int) -> bool:
    """語の終わりとして自然な所か。ひらがなの後ろには、助詞や活用が続いてよい。"""
    kind = _kind(text[end - 1])
    if kind in ("", "H") or _kind(text[end:end + 1]) != kind:
        return True
    return text[end] in _TAILS[kind] and _kind(text[end + 1:end + 2]) != kind


class Names:
    """言及を探すための辞書。語の最初の続きから引く。

    本文の続きごとに、そこから始まりうる語の「長さ」だけを試す。時間は 本文の長さ × 1 つの頭から始まる長さの種類(多くて数十)で決まり、語の数にはよらない。
    """

    def __init__(self, names: Iterable[str]) -> None:
        self.names = set(names)
        heads: dict[str, set[tuple[int, int]]] = {}
        for name in self.names:
            if m := _RUN_RE.search(name):  # ひらがなだけの語は、始まりが決められないので使わない
                heads.setdefault(m[0], set()).add((m.start(), len(name)))
        self.heads = {head: tuple(sorted(shapes, key=lambda s: -s[1])) for head, shapes in heads.items()}

    def find(self, text: str) -> dict[str, int]:
        """{出てくる語: 最初に出てくる行(0 から)}。同じ所で始まる語は、長い方だけ。text は norm の後の形。"""
        out: dict[str, int] = {}
        heads, names = self.heads, self.names
        for m in _RUN_RE.finditer(text):
            run = m[0]
            shapes = heads.get(run)
            if run[-1] in _TAIL_CHARS:
                shapes = (shapes or ()) + heads.get(run[:-1], ())
            for offset, size in shapes or ():
                at = m.start() - offset
                if at >= 0 and (name := text[at:at + size]) in names and _starts(text, at) and _ends(text, at + size):
                    if name not in out:
                        out[name] = text.count("\n", 0, at)
                    break
        return out


# ---------------------------------------------------------------------------
# 一緒に変わったページ
# ---------------------------------------------------------------------------

def together(repo: Repo, commit: str | None, library: Library) -> dict[str, dict[str, float]]:
    """同じ書き込みで一緒に変わったページと、その重み(2 ページだけなら 1、3 ページなら 1/2 ずつ)。

    1 回の書き込みは max_pages_per_save ページまでなので、それより多いコミット(まとめて入れ直したもの)は使わない。
    廃止のページ(場所を移したときの案内など)は、代わりのページに読み替える。
    """
    text = repo.log("--format=%x01", "--name-only", "--no-renames", "--no-merges", "-z", commit, "--", "wiki", ":(exclude)wiki/raw", check=True) if commit else ""
    out: dict[str, Counter] = defaultdict(Counter)
    for chunk in text.split("\x01"):
        files = [f for f in chunk.replace("\n", "\0").split("\0") if is_page(f)]
        if 2 <= len(files) <= library.config["max_pages_per_save"]:
            now = {library.successor(f) for f in files if f in library.pages}
            for a in now:
                for b in now - {a}:
                    out[a][b] += 1 / (len(files) - 1)
    return out


# ---------------------------------------------------------------------------
# 全部のページを並べて分かること
# ---------------------------------------------------------------------------

class Related:
    def __init__(self, library: Library, before: "Related | None" = None) -> None:
        self.library = library
        self.before = before and (before if "_mentions" in before.__dict__ else before.before)  # 言及を数えてある、いちばん近い前の時点
        kept = {p: w for p, w in before.words.items() if library.pages.get(p) is before.library.pages.get(p)} if before else {}
        self.words: dict[str, Words] = {path: kept.get(path) or words_of(page) for path, page in library.pages.items()}
        self.count = len(self.words)
        self.owners: dict[str, list[str]] = {}   # 言及を探す語 → 題名か keywords に持つページ
        self.holders: dict[str, list[str]] = {}  # 話題の語 → ページ
        self.tagged: dict[str, list[str]] = {}
        for path, words in self.words.items():
            for name in words.names:
                self.owners.setdefault(name, []).append(path)
            for token in words.topic:
                self.holders.setdefault(token, []).append(path)
            for tag in library.pages[path].meta["tags"]:
                self.tagged.setdefault(tag, []).append(path)
        self.weight = {t: math.log(1 + self.count / len(who)) ** 2 for t, who in self.holders.items()}
        self.norms = {p: math.sqrt(sum(map(self.weight.__getitem__, w.topic))) for p, w in self.words.items() if w.topic}

    # -- 言及

    @cached_property
    def _mentions(self) -> tuple[Names, dict[str, dict[str, int]], dict[str, list[str]]]:
        """(辞書, ページ → {語: 行}, 語 → それが出てくるページ)。前の時点の分があれば、変わりうるページだけを探し直す。"""
        book = Names(n for n, who in self.owners.items() if len(who) <= MAX_OWNERS)
        found: dict[str, dict[str, int]] = {}
        old, self.before = self.before, None
        if old:
            old_book, old_found, old_sayers = old._mentions
            again = {p for p, w in self.words.items() if old.words.get(p) is not w}
            again |= {p for name in old_book.names - book.names for p in old_sayers.get(name, ()) if p in self.words}
            new = book.names - old_book.names
            again |= set(self.words) if len(new) > 300 else {p for p, w in self.words.items() if any(name in w.said for name in new)}
            found = {p: old_found[p] for p in self.words if p not in again}
        found |= {p: book.find(w.said) for p, w in self.words.items() if p not in found}
        sayers: dict[str, list[str]] = {}
        for path in self.words:
            for name in found[path]:
                sayers.setdefault(name, []).append(path)
        return book, found, sayers

    def _too_common(self, name: str) -> bool:
        """どこにでも出てくる語か。10% か 3 ページの多い方(多くて 8 ページ)を超え、全ページの 1% も超えて出る。"""
        return len(self._mentions[2].get(name, ())) > max(3, min(8, self.count // 10), self.count // 100)

    def _tie(self, name: str) -> float:
        """言及の強さ。何ページもが持つ語は、弱くする。"""
        return STRENGTH["mention"] / len(self.owners[name])

    def said_by(self, path: str) -> list[tuple[str, str, int]]:
        """path の語を、path へのリンクを張らずに使っているページ [(ページ, 語, 行)]。強い順。"""
        _, found, sayers = self._mentions
        out: dict[str, tuple[float, str]] = {}
        for name in self.words[path].names:
            if len(self.owners[name]) <= MAX_OWNERS and not self._too_common(name):
                for other in sayers.get(name, ()):
                    if other != path and not self.library.links[other][path] and not self.library.pages[other].deprecated:
                        out[other] = max(out.get(other, (0.0, "")), (self._tie(name), name))
        return [(other, name, found[other][name]) for other, (_, name) in sorted(out.items(), key=lambda r: (-r[1][0], r[0]))]

    def says(self, path: str) -> list[tuple[str, str, int]]:
        """path の本文に、リンクを張らずに出てくる、ほかのページの語 [(ページ, 語, 行)]。"""
        return [(other, name, line) for name, line in self._mentions[1][path].items() if not self._too_common(name) for other in self.owners[name] if other != path and not self.library.links[path][other]]

    # -- 似た話題

    def near(self, path: str, top: int = 8, budget: int | None = None) -> list[tuple[float, str]]:
        """話題の語の重なりが大きいページ(0〜1、大きい順)。めずらしい語ほど重い。budget は、見る「語とページの組」の数の上限(全ページ分を計算するとき)。"""
        topic, weight, norms = self.words[path].topic, self.weight, self.norms
        score: dict[str, float] = {}
        left = math.inf if budget is None else budget
        for token in sorted(topic, key=lambda t: (len(self.holders[t]), t)):
            who = self.holders[token]
            left -= len(who)
            if left < 0:
                break
            for other in who if len(who) > 1 else ():
                score[other] = score.get(other, 0.0) + weight[token]
        score.pop(path, None)
        best = heapq.nlargest(top if budget is None else top * 2, ((s / (norms[path] * norms[p]), p) for p, s in score.items()))
        if budget is not None:  # 途中で打ち切ったので、上の方だけは、全部の語で計算し直す
            best = sorted(((sum(weight[t] for t in topic & self.words[p].topic) / (norms[path] * norms[p]), p) for _, p in best), reverse=True)[:top]
        return best

    def shared(self, a: str, b: str, top: int = 3) -> list[str]:
        """2 つのページに共通の語を、めずらしい順に。2 文字の組は、続いているものをつないで、元の語に戻す。"""
        common = self.words[a].topic & self.words[b].topic
        meta, found = self.library.pages[a].meta, {}
        for word in (*meta["keywords"], meta["title"]):
            for run in search._RUN_RE.findall(unicodedata.normalize("NFKC", word)):
                for piece in _pieces(run, common):
                    found[piece] = sum(self.weight.get(t, 0.0) for t in search.tokenize(piece))
        out: list[str] = []
        for piece in sorted(found, key=lambda p: (-found[p], p)):
            if not any(piece.lower() in o.lower() for o in out):
                out.append(piece)
        return out[:top]

    # -- 1 ページのまわり

    def _rare(self, size: int) -> float:
        """size ページにある物の、めずらしさ(1 ページだけなら 1、全ページなら 0)。"""
        return math.log(self.count / size) / math.log(self.count) if self.count > 1 else 0.0

    def around(self, path: str, changed: dict[str, dict[str, float]] | None = None, top: int = 20) -> list[dict]:
        """path とつながるページを、強い順に。why は、つながりごとの (種類, 強さ, 見せる語) で、これも強い順。"""
        library, page = self.library, self.library.pages[path]

        def closed(other: str) -> bool:
            """使わないページは、書いてあるリンクでだけつなぐ。たまたま同じ物を使っているだけでは、勧めない。"""
            return other in library.pages and bool(library.pages[other].closed)

        ties: dict[str, list[tuple[str, float, str]]] = defaultdict(list)
        for other in +library.links[path]:
            ties[other].append(("link", STRENGTH["link"], ""))
        for other in library.back[path]:
            ties[other].append(("back", STRENGTH["link"], ""))
        for other in library.moved.get(path, ()):
            ties[other].append(("from", STRENGTH["moved"], ""))
        if page.deprecated and (to := library.successor(path)) != path:
            ties[to].append(("to", STRENGTH["moved"], ""))
        for other, name, _ in self.says(path):
            ties[other].append(("says", self._tie(name), self.words[other].names[name]))
        for other, name, _ in self.said_by(path):
            ties[other].append(("said", self._tie(name), self.words[path].names[name]))
        for resource, title in page.sources.values():
            who = library.used_by("wiki" + resource)
            for other in (p for p in who if not closed(p)) if 2 <= len(who) <= MAX_SHARED["evidence"] else ():
                ties[other].append(("evidence", STRENGTH["evidence"] / (len(who) - 1), title))
        for other, times in (changed or {}).get(path, {}).items():
            if closed(other):
                continue
            ties[other].append(("together", min(0.6, STRENGTH["together"] * times), ""))
        for score, other in self.near(path, top) if self.words[path].topic else ():
            if score >= 0.1 and (words := self.shared(path, other)):
                ties[other].append(("topic", STRENGTH["topic"] * score, "、".join(words)))
        for tag in page.meta["tags"]:
            who = self.tagged[tag]
            for other in (p for p in who if not closed(p)) if 2 <= len(who) <= MAX_SHARED["tag"] else ():
                ties[other].append(("tag", STRENGTH["tag"] * self._rare(len(who)), tag))
        ties.pop(path, None)
        out = [{"path": short(other), "weight": round(1 - math.prod(1 - w for _, w, _ in found), 3), "why": [[kind, round(w, 3), text] for kind, w, text in sorted(found, key=lambda r: -r[1])]} for other, found in ties.items() if other in library.pages]
        return sorted(out, key=lambda r: (-r["weight"], r["path"]))[:top]

    # -- 図

    def edges(self, kind: str, each: int = 5) -> list[list]:
        """全体の図に足す、リンク以外の辺 [番号, 番号, 強さ]。1 ページから each 本まで(多すぎると、図が塗りつぶされる)。"""
        number, best = self.library.numbers, {}
        for path in self.words:
            for score, other in self._edges_of(kind, path, each):
                a, b = sorted((number[path], number[other]))
                best[a, b] = max(best.get((a, b), 0.0), score)
        return [[a, b, round(score, 2)] for (a, b), score in best.items()]

    def _edges_of(self, kind: str, path: str, each: int) -> list[tuple[float, str]]:
        if kind == "topic":
            return [(s, p) for s, p in self.near(path, each, 500) if s >= 0.2] if self.words[path].topic else []
        if kind == "mention":
            return heapq.nlargest(each, {(self._tie(name), other) for other, name, _ in self.says(path)})
        groups = [("evidence", self.library.used_by("wiki" + r)) for r, _ in self.library.pages[path].sources.values()] if kind == "evidence" else [("tag", self.tagged[t]) for t in self.library.pages[path].meta["tags"]]
        found = {(STRENGTH[k] / (len(who) - 1), other) for k, who in groups if 2 <= len(who) <= MAX_SHARED[k] for other in who if other != path}
        return heapq.nlargest(each, found)


def _pieces(run: str, common: frozenset[str]) -> list[str]:
    """run(字の続き)のうち、common の語でできている所。"""
    if not search._CJK_RE.match(run):
        return [run] if run.lower() in common else [t for t in search._ascii_tokens(run) if t in common and len(t) > 3]  # LNK2019 と LNK2038 の「lnk」は、見せても意味が無い
    out, i = [], 0
    while i < len(run) - 1:
        j = i
        while j < len(run) - 1 and run[j:j + 2] in common:
            j += 1
        if j > i:
            start, end = i, j + 1
            for m in _KATA_RE.finditer(run):  # カタカナ語の切れ端を落とす(静的リンク と 静的リンカ の「静的リン」)
                a, b = m.span()
                start, end = (b if a < start < b else start), (a if a < end < b else end)
            if end - start > 1:
                out.append(run[start:end])
        i = j + 1
    return out
