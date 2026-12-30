"""ページを探す。索引は SQLite の全文検索(FTS5)で、変わったページだけを入れ直す。"""
from __future__ import annotations

import difflib
import json
import math
import re
import sqlite3
import unicodedata
from collections import Counter
from datetime import datetime
from functools import lru_cache
from itertools import islice, zip_longest
from pathlib import Path
from typing import Callable, Iterable, TypeVar

from . import pages
from .check import tag_key
from .common import COMMON, MAX_LINE, MAX_PAGE_BYTES, SLUG_RE, X_CONFIDENCE, X_KEYWORDS, X_RECHECK_WHEN, X_SEEN, X_UNUSED, WikiError, format_time, one_line, path_of_resource, resource_of, scope_of, short
from .frontmatter import Doc, YamlError, strings_of, text_of
from .repo import Repo, Tree

T = TypeVar("T")
# 語の分け方・表の形・状態の決め方(pages.py)を変えたら上げる(古い索引は作り直す)
INDEX_VERSION = "11"
# 列の重さ(題名 / keywords とタグ / description / 本文)
WEIGHTS = {"title": 10.0, "terms": 8.0, "description": 4.0, "body": 1.0}
COLUMNS = tuple(WEIGHTS)
# 探すのに使う語の数。日本語の文は 2 文字ずつの組になるので、言い換えを 10 個並べても収まるようにしておく
MAX_QUERY_TOKENS = 200
# 確定のページの点に掛ける数。近いものどうしだけが入れ替わる大きさにする(大きいと、当てはまらない確定のページが先に来る)
SURE = 1.1
# 話題の近さを比べるのに使う語の数
MAX_TOPIC_TOKENS = 64

# 1 字でも語になる文字(漢字・々・ハングル)と、かな。見た目が同じ別の文字と取り違えないように、番号で書く
_KANJI_RANGES = r"\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u3005\uac00-\ud7a3"
_CJK_RANGES = _KANJI_RANGES + r"\u3041-\u30ff\uff66-\uff9f"
# 3 つ目は、ギリシャ文字などの並び。後ろに続く漢字やかなは含めない(「γ補正」は γ と 補正 に分ける)
_RUN_RE = re.compile(r"[A-Za-z0-9_]+|[" + _CJK_RANGES + r"]+|(?:(?![" + _CJK_RANGES + r"])[^\W_])+")
_CJK_RE = re.compile("[" + _CJK_RANGES + "]")
_HIRAGANA_RE = re.compile("[ぁ-ゟ]")
_KANA_RE = re.compile("[ぁ-ゟー]{1,2}")
_KANJI_RE = re.compile("[" + _KANJI_RANGES + "]")
_IDENT_PART_RE = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|[0-9]+")
STOPWORDS = {"a", "an", "and", "are", "for", "how", "in", "is", "of", "on", "or", "the", "to", "what", "when", "where", "why", "with"}


# ---------------------------------------------------------------------------
# 語の分け方
# ---------------------------------------------------------------------------

def _ascii_tokens(run: str) -> list[str]:
    out = [run.lower()]
    parts = [p.lower() for chunk in run.split("_") for p in _IDENT_PART_RE.findall(chunk)]
    # 「fPIC」の f のような 1 字は、どこにでも当たるので使わない
    return out + [p for p in parts if len(p) > 1] if len(parts) > 1 else out


def _cjk_tokens(run: str) -> list[str]:
    return [run] if len(run) == 1 else [run[i:i + 2] for i in range(len(run) - 1)]


def tokenize(text: str) -> list[str]:
    """語の並び(重なりあり)。日本語は 2 文字の組にする。全角の英数字は半角にそろえる。"""
    out: list[str] = []
    for run in _RUN_RE.findall(unicodedata.normalize("NFKC", text)):
        if _CJK_RE.match(run):
            out += _cjk_tokens(run)
        elif run.isascii():
            out += _ascii_tokens(run)
        else:
            out.append(run.lower())
    return out


@lru_cache(maxsize=100_000)
def _stem(word: str) -> str:
    """英語の語の、複数形や活用の語尾を落とした形。crash・crashes・crashed・crashing は、どれも crash になる。

    語尾の s・ed・ing・e を落とし、y は i に、重なった字は 1 つにするのを、変わらなくなるまでくり返す。英語の語でなくてもよい(同じ語からは、同じ形ができる)。
    """
    while not word.endswith("ss"):
        if word.endswith("s"):
            new = word[:-1]
        elif (m := re.search(r"(?:ed|ing)\Z", word[-3:])) and any(c in "aeiouy" for c in word[:-len(m[0])]):
            new = word[:-len(m[0])]
        elif word.endswith("e") or word[-1] == word[-2]:
            new = word[:-1]
        elif word.endswith("y") and word[-2] not in "aeiou":
            new = word[:-1] + "i"
        else:
            break
        if len(new) < 3 or new == word:
            break
        word = new
    return word


def _with_stems(tokens: list[str]) -> list[str]:
    """英語の語には、語尾を落とした形(`crash_`)も足す。元の語も残すので、同じ形の語があるページが上に来る。"""
    return [t for token in tokens for t in ((token, f"{_stem(token)}_") if len(token) > 2 and token.isascii() and token.isalpha() and token not in STOPWORDS else (token,))]


def index_tokens(text: str) -> list[str]:
    """索引に入れる語。「鍵」「型」のような 1 字の語でも探せるように、漢字は 1 字ずつも足す。"""
    return _with_stems(tokenize(text)) + [c for run in _RUN_RE.findall(text) if len(run) > 1 for c in _KANJI_RE.findall(run)]


def query_tokens(words: Iterable[str]) -> list[str]:
    """探す語から、検索に使う語を取り出す(重なりを除く)。

    落とすのは、英語のよくある語と、かなだけの 1〜2 字(助詞や語尾が多く、どこにでも当たる)。「影が」「動か」のような漢字の入った組は残す。
    漢字の熟語も英数字の語も無い「消す」のような質問では、活用が違っても当たるように、漢字 1 字も足す。
    かなだけの質問は、ほかに語が無いので、落とさずに探す。
    渡された語から 1 つずつ順に取って並べる。上限で切っても、最後に渡されたエラーコードなどが落ちないように。
    """
    words = list(words)
    every = [[t for t in tokenize(word) if t not in STOPWORDS] for word in words]
    kept = [[t for t in tokens if not _KANA_RE.fullmatch(t)] for tokens in every]
    if not any(len(t) > 1 and not _HIRAGANA_RE.search(t) for tokens in kept for t in tokens):
        kept += [_KANJI_RE.findall(word) for word in words]
    found = next((groups for groups in (kept, every) if any(groups)), [tokenize(word) for word in words])
    return list(dict.fromkeys(t for row in zip_longest(*map(_with_stems, found)) for t in row if t))


# ---------------------------------------------------------------------------
# 索引
# ---------------------------------------------------------------------------

def meta_of(path: str, text: str, config: dict) -> tuple[dict, Doc] | None:
    """検索と一覧に使う項目と、読んだページ。ページとして読めないものは None。"""
    try:
        if len(text.encode("utf-8")) > MAX_PAGE_BYTES or max(map(len, text.split("\n"))) > MAX_LINE:
            return None
        doc = Doc.parse(text)
        if not text_of(doc.get("type")):
            return None
        written, user = pages.generated_of(doc)
        moved = text_of(doc.get("superseded_by"))
        meta = {
            "type": text_of(doc.get("type")),
            "title": text_of(doc.get("title")) or short(path).rsplit("/", 1)[-1],
            "description": text_of(doc.get("description")),
            "tags": strings_of(doc.get("tags")),
            "keywords": strings_of(doc.get(X_KEYWORDS)),
            **pages.standing(doc, config),
            "auto_until": pages.auto_until(doc, config),
            "superseded_by": resource_of(target) if (target := pages.page_at(path, moved)) else moved,
            "odd": pages.odd_status(doc)[:40],
            "confidence": text_of(doc.get(X_CONFIDENCE)),
            "updated": format_time(written) if written else "",
            "user": user,
            "authors": sorted(pages.authors_of(doc)),
            "recheck_when": text_of(doc.get(X_RECHECK_WHEN)),
            "seen": text_of(doc.get(X_SEEN)),
            "unused": strings_of(doc.get(X_UNUSED)),
            "contradictions": len(pages.CONTRADICTION_RE.findall(pages.prose(doc.body))),
            "rivals": pages.rivals(doc.body, path),
            "question": bool(pages.question_of(doc)),
            **pages.closed_of(doc),
        }
        meta = {k: one_line(v) if isinstance(v, str) else [one_line(i) for i in v] if isinstance(v, list) else v for k, v in meta.items()}
        json.dumps(meta).encode("utf-8")
        return meta, doc
    except (YamlError, ValueError, OverflowError, RecursionError):
        return None  # 壊れたページ 1 件で、全員の検索を止めない


def fts5_available() -> bool:
    try:
        db = sqlite3.connect(":memory:")
        db.execute("CREATE VIRTUAL TABLE t USING fts5(a)")
        db.close()
        return True
    except sqlite3.Error:
        return False


class Index:
    """ある読む位置の、全ページの索引。"""

    def __init__(self, repo: Repo, tree: Tree, config: dict, use_fts: bool | None = None, shut: dict[str, dict] | None = None, wait: float | None = None) -> None:
        """shut は、閉じた scope(pages.closed_scopes)。索引のファイルには書かず、読むときに当てる(開け閉めしても、ページの番号は変わらない)。wait は、手元に無いページを待つ秒数(Tree.read_many)。"""
        self.repo = repo
        self.wait = wait
        self.tree = tree
        self.config = config
        self.shut = shut or {}
        self.use_fts = fts5_available() if use_fts is None else use_fts
        self.absent: list[str] = []  # 中身を取り寄せられなかったページ。索引に前の文章があっても、読んだ結果には入れない
        self.db = self._open()
        try:
            self._read(self._refresh)
        except BaseException:  # 取り寄せの時間切れなど。開いたままだと、Windows では、壊れた索引を消して作り直せない
            self.db.close()
            raise

    def __enter__(self) -> "Index":
        return self

    def __exit__(self, *_: object) -> None:
        self.db.close()

    def _read(self, act: Callable[[], T]) -> T:
        """壊れた所は、読むまで分からないことがある。1 回だけ作り直して、やり直す。"""
        try:
            return act()
        except (sqlite3.DatabaseError, LookupError, AttributeError, TypeError, ValueError):  # 表どうしが食い違うと、読めても中身が合わない
            self.db.close()
            self.db = self._open(remake=True)
            try:
                self._refresh()
            except sqlite3.OperationalError:  # ディスクがいっぱいで、作り直しても書けない
                self.db.close()
                self.db = self._in_memory()
                self._refresh()
            return act()

    def _file(self) -> Path:
        # 状態の決め方が変わったら、別の索引にする
        rule = f"{self.config['confirm_by']}-{self.config['min_verifications']}-{self.config['valid_days']}"
        return self.repo.dir / f"search-{INDEX_VERSION}-{rule}-{'fts' if self.use_fts else 'scan'}.sqlite"

    def _open(self, remake: bool = False) -> sqlite3.Connection:
        """索引を開く。壊れていれば消して作り直し、それもできなければ、今回だけメモリに作る。"""
        for fresh in ((True,) if remake else (False, True)):
            db = None
            try:
                self.repo.dir.mkdir(parents=True, exist_ok=True)
                if fresh:
                    self._file().unlink(missing_ok=True)
                db = sqlite3.connect(str(self._file()), timeout=30, isolation_level=None)
                self._create(db)
                return db
            except (OSError, sqlite3.Error) as e:
                if db:
                    db.close()
                if isinstance(e, (OSError, sqlite3.OperationalError)):  # 使用中など。壊れているのではない
                    break
        return self._in_memory()

    def _in_memory(self) -> sqlite3.Connection:
        db = sqlite3.connect(":memory:", isolation_level=None)
        self._create(db)
        return db

    def _create(self, db: sqlite3.Connection) -> None:
        table = f"CREATE VIRTUAL TABLE IF NOT EXISTS words USING fts5({', '.join(COLUMNS)}, tokenize = \"unicode61 tokenchars '_'\")" if self.use_fts \
            else f"CREATE TABLE IF NOT EXISTS words ({', '.join(COLUMNS)})"
        db.execute("CREATE TABLE IF NOT EXISTS pages (id INTEGER PRIMARY KEY, path TEXT UNIQUE, oid TEXT, meta TEXT)")
        db.execute(table)

    def _refresh(self) -> None:
        """読む位置と索引を比べ、変わった・増えた・消えたページだけを入れ直す。"""
        current = {p: self.tree.oids[p] for p in self.tree.pages() if p in self.tree.oids}
        self.absent, texts, asked = [], {}, set()
        while True:
            changed, gone = self._diff(current)
            if not changed and not gone:
                return
            # 通信は、索引を書く順番を取る前に済ませる
            wanted = [p for p in changed if p not in asked]
            texts |= self.tree.read_many(wanted, self.wait)
            asked.update(wanted)
            self.db.execute("BEGIN IMMEDIATE")
            try:
                known = {path: rid for rid, path in self.db.execute("SELECT id, path FROM pages")}
                changed, gone = self._diff(current)
                ready = asked.issuperset(changed)  # 読む間に、別のセッションが索引を合わせ直すと、まだ読んでいないページが増える
                if ready:
                    # 取り寄せられなかったページの前の行は、残しておく(前の文章を読む位置にしている別のセッションが、今、読んでいるかもしれない)
                    for path in [*gone, *(p for p in changed if p in known and p in texts)]:
                        self.db.execute("DELETE FROM pages WHERE id = ?", (known[path],))
                        self.db.execute("DELETE FROM words WHERE rowid = ?", (known[path],))
                    for path in changed:
                        if path in texts:
                            self._insert(path, current[path], texts[path])
                self.db.execute("COMMIT")
            except BaseException:
                if self.db.in_transaction:  # ディスクがいっぱいのときなどは、SQLite が先に取り消している
                    self.db.execute("ROLLBACK")
                raise
            if ready:
                self.absent = [p for p in changed if p not in texts]  # 次に開くときに、もう一度取り寄せる
                return

    def _diff(self, current: dict[str, str]) -> tuple[list[str], list[str]]:
        known = dict(self.db.execute("SELECT path, oid FROM pages"))
        return [p for p, oid in current.items() if known.get(p) != oid], [p for p in known if p not in current]

    def _insert(self, path: str, oid: str, text: str) -> None:
        found = meta_of(path, text, self.config)
        # ページとして読めないもの({})と、ページではない .md(null)も、番号だけは覚える(毎回読み直さない)
        meta, body = (found[0], found[1].body) if found else ({} if pages.is_page_text(text) else None, "")
        rid = self.db.execute("INSERT INTO pages (path, oid, meta) VALUES (?, ?, ?)", (path, oid, json.dumps(meta, ensure_ascii=False))).lastrowid
        if found:
            columns = {"title": meta["title"], "terms": " ".join(meta["keywords"] + meta["tags"] + short(path).split("/")), "description": meta["description"], "body": body}
            self.db.execute(f"INSERT INTO words (rowid, {', '.join(COLUMNS)}) VALUES (?, ?, ?, ?, ?)", (rid, *(" ".join(index_tokens(columns[c])) for c in COLUMNS)))

    # -- 読む

    def all(self) -> dict[str, dict]:
        return self._read(lambda: {path: self._meta(path, meta) for path, meta in self.db.execute("SELECT path, meta FROM pages ORDER BY path") if meta not in ("{}", "null") and path not in self.absent})

    def _meta(self, path: str, meta: str) -> dict:
        return pages.as_closed(json.loads(meta), self.shut.get(scope_of(path)))

    def unreadable(self) -> list[str]:
        """壊れていて、ページとして読めないもの。検索には出ない。"""
        return self._read(lambda: [path for path, meta in self.db.execute("SELECT path, meta FROM pages ORDER BY path") if meta == "{}" and path not in self.absent])

    def others(self) -> list[str]:
        """frontmatter か type が無く、ページではないもの。見直しの候補にだけ使う。"""
        return self._read(lambda: [path for path, meta in self.db.execute("SELECT path, meta FROM pages ORDER BY path") if meta == "null" and path not in self.absent])

    def query(self, tokens: list[str], limit: int = -1) -> list[tuple[float, str, dict]]:
        """当たったページを、よく当たった順に(点数, パス, 項目)で返す。limit が負なら全部。"""
        return self._read(lambda: self._query(tokens, limit)) if tokens else []

    def _query(self, tokens: list[str], limit: int) -> list[tuple[float, str, dict]]:
        if self.use_fts:
            match = " OR ".join('"' + t.replace('"', '""') + '"' for t in tokens)
            weights = ", ".join(str(WEIGHTS[c]) for c in COLUMNS)
            # 先に上位だけに絞ってから、項目を読む
            rows = self.db.execute(f"SELECT best.score, pages.path, pages.meta FROM (SELECT rowid AS id, bm25(words, {weights}) AS score FROM words WHERE words MATCH ? ORDER BY score LIMIT ?) AS best "
                                   "JOIN pages ON pages.id = best.id ORDER BY best.score, pages.path", (match, limit)).fetchall()
        else:
            rows = self._scan(tokens)[:limit if limit >= 0 else None]
        return [(-score, path, self._meta(path, meta)) for score, path, meta in rows if path not in self.absent]

    def _scan(self, tokens: list[str]) -> list[tuple[float, str, str]]:
        """FTS5 の無い Python のための、FTS5 の bm25 と同じ点数付け(小さいほど、よく当たっている)。"""
        docs = [(path, meta, [col.split() for col in cols]) for path, meta, *cols in
                self.db.execute(f"SELECT pages.path, pages.meta, {', '.join('words.' + c for c in COLUMNS)} FROM words JOIN pages ON pages.id = words.rowid")]
        count = len(docs)
        average = (sum(len(col) for _, _, cols in docs for col in cols) / count if count else 0) or 1.0
        found = {t: sum(1 for _, _, cols in docs if any(t in c for c in cols)) for t in tokens}
        out = []
        for path, meta, cols in docs:
            score, size = 0.0, sum(map(len, cols))
            for t in tokens:
                # 列の重さは回数に掛けて合計し、頭打ちの式は 1 回だけ当てる
                hits = sum(WEIGHTS[name] * col.count(t) for name, col in zip(COLUMNS, cols))
                score += math.log(1 + (count - found[t] + 0.5) / (found[t] + 0.5)) * hits * 2.2 / (hits + 1.2 * (0.25 + 0.75 * size / average))
            if score > 0:
                out.append((-score, path, meta))
        return sorted(out, key=lambda r: r[:2])


# ---------------------------------------------------------------------------
# 探す
# ---------------------------------------------------------------------------

class Hit:
    def __init__(self, path: str, meta: dict, now: datetime, via: str = "", against: Iterable[str] = ()) -> None:
        self.path = path
        self.meta = meta
        self.scope = scope_of(path)
        self.label = pages.label(meta["status"], pages.is_stale(meta["stale_after"], now))
        self.via = via
        self.against = list(against)  # このページと食い違うと書いてあるページ


def _follow(path: str, metas: dict[str, dict]) -> str | None:
    """廃止のページから、代わりのページを辿る。"""
    seen = set()
    while path in metas and metas[path]["status"] == "deprecated":
        target = metas[path]["superseded_by"]
        if path in seen or not target:
            return None
        seen.add(path)
        path = path_of_resource(target)
    return path if path in metas else None


def disagreeing(metas: dict[str, dict]) -> dict[str, list[str]]:
    """ほかのページの `⚠️ 矛盾` の行が指しているページ → その行のあるページ。

    行は片方のページにだけ書き、消せば決着したことになる。だから相手のページには何も書かず、読むたびにここで求める。
    """
    out: dict[str, list[str]] = {}
    for path, meta in metas.items():
        for rival in meta["rivals"] if meta["status"] != "deprecated" else ():
            target = _follow(rival, metas)
            if target and target != path and path not in out.setdefault(target, []):
                out[target].append(path)
    return out


def favor(state: str) -> float:
    """同じくらい当てはまるなら、確定のページを先に出すための倍率。state は、期限切れなら stale。"""
    return SURE if state == "stable" else 1.0


def has_tag(path: str, meta: dict, tag: str) -> bool:
    """タグの表記ゆれは、同じものとみなす。置くフォルダと同じ名前のタグは付けないので、フォルダの名前も見る。"""
    return tag_key(tag) in map(tag_key, [*meta["tags"], *short(path).split("/")[:-1]])


def close_tags(index: Index, tags: Iterable[str]) -> list[str]:
    """使われているタグのうち、名前が似ているもの。"""
    asked = set(map(tag_key, tags := list(tags)))
    known = sorted(t for t in used_tags(index.all()) if tag_key(t) not in asked)  # 探したタグそのもの(表記のゆれも)を、「似た名前」として返さない
    return list(dict.fromkeys(t for tag in tags for t in difflib.get_close_matches(tag, known, n=5)))[:5]


def find(index: Index, words: list[str], scope: str | None, config: dict, now: datetime, top: int | None = None, tags: Iterable[str] = ()) -> tuple[list[Hit], int]:
    """(出すページ, 当たった件数)。common と自分の scope を上に、ほかの scope を下に並べる。tags を渡すと、その全部に当てはまるページだけにする。語が無ければ、当てはまるページの全部を返す。"""
    tokens, tags = query_tokens(words)[:MAX_QUERY_TOKENS], list(tags)
    if not tokens and (words or not tags):
        raise WikiError("探す語が無い(記号だけでは探せない)", state="errors")
    metas = index.all()

    def state(meta: dict) -> str:
        return "stale" if meta["status"] == "stable" and pages.is_stale(meta["stale_after"], now) else meta["status"]

    if tokens:
        found = sorted(((score * favor(state(meta)), path, meta) for score, path, meta in index.query(tokens)), key=lambda row: (-row[0], row[1]))
    else:  # 新しい順にしてから、確定を先にする
        found = [(0.0, path, meta) for path, meta in sorted(sorted(metas.items(), key=lambda row: row[1]["updated"], reverse=True), key=lambda row: state(row[1]) != "stable") if meta["status"] != "deprecated"]
    against = disagreeing(metas)
    hits: dict[str, Hit] = {}
    for _, path, meta in found:
        via = ""
        if meta["status"] == "deprecated":
            target = _follow(path, metas)
            if not target:
                continue
            via, path, meta = short(path), target, metas[target]
        if path not in hits and all(has_tag(path, meta, tag) for tag in tags):
            hits[path] = Hit(path, meta, now, via, against.get(path, ()))
    mine = {COMMON, scope or COMMON}
    near = [h for h in hits.values() if h.scope in mine]
    far = [h for h in hits.values() if h.scope not in mine]
    if not tokens:
        return [*near, *far][:top or None], len(hits)
    limit = top or config["search_results"]
    # 上が埋まっていても、ほかの scope の当たりを少しは見せる
    kept = near[:max(limit - min(len(far), config["search_other_scopes"]), 1)]
    return kept + far[:limit - len(kept)], len(hits)


def render(hits: list[Hit], total: int, words: Iterable[str] = (), whole: bool = True, tagged: bool = False, close: Iterable[str] = ()) -> str:
    """whole は、全部のページを探せたか。tagged は、タグで絞ったか。close は、当たりが無いときに見せる、似た名前のタグ。"""
    lines = ["探す語が長いので、それぞれの先の方だけを使った。短く言い換えると、よく当たる", ""] if words and len(query_tokens(words)) > MAX_QUERY_TOKENS else []
    lines += [f"当たり {total} 件" + (f"(上から {len(hits)} 件)" if len(hits) < total else "")]
    for i, h in enumerate(hits, 1):
        parts = [h.label, h.meta["odd"] and f"status: {h.meta['odd']}", h.meta["type"], h.meta["confidence"], *(f"#{t}" for t in h.meta["tags"])]
        lines.append(f"{i}. {h.meta['title']} — {short(h.path)}({' / '.join(p for p in parts if p)})")
        if h.meta["description"]:
            lines.append(f"   {h.meta['description']}")
        if h.meta["contradictions"]:
            lines.append("   ⚠️ 決着していない矛盾がある")
        if h.against:
            lines.append(f"   ⚠️ {pointed_out(h.against)}")
        if h.via:
            lines.append(f"   ({h.via} から移った)")
    if not hits and tagged:  # タグは、付いていないページもある
        lines += [*([f"似た名前のタグ: {'、'.join(close)}"] if close else []), "--tag を外して、語で探す"]
    elif not hits:
        lines.append("言い換え(英語と日本語、エラーコード、略称)を足して、もう一度だけ探す。それでも無ければ、" + ("wiki には無い" if whole else "取り寄せられなかったページにあるかもしれないので、「無い」とは言えない"))
    return "\n".join(lines)


def pointed_out(against: list[str]) -> str:
    """ほかのページから、食い違うと指されている、という 1 文。出すのはパスだけにする(題名や行の中身は、だれが書いたか分からない文)。"""
    shown = [short(p) for p in against if all(map(SLUG_RE.match, short(p).split("/")))][:2]
    rest = f" ほか {len(against) - len(shown)} ページ" if shown and len(against) > len(shown) else ""
    return f"{'、'.join(shown) or 'ほかのページ'}{rest} に、このページと食い違うという記述がある。両方の根拠を見る"


# ---------------------------------------------------------------------------
# 似たページ
# ---------------------------------------------------------------------------

def used_tags(metas: dict[str, dict], skip: Iterable[str] = ()) -> dict[str, int]:
    """使われているタグと、そのページの数。"""
    tags: dict[str, int] = {}
    for path, meta in metas.items():
        if meta["status"] != "deprecated" and path not in skip:
            for tag in filter(SLUG_RE.match, meta["tags"]):
                tags[tag] = tags.get(tag, 0) + 1
    return tags


def topic_tokens(title: str, keywords: list[str]) -> set[str]:
    """話題を表す語。言い回しの違いで別の話題に見えないように、ひらがなを含む組は使わない。"""
    seen: dict[str, None] = {}
    for word in (title, *keywords):
        tokens = tokenize(word)
        kept = [t for t in tokens if t not in STOPWORDS and not (len(t) == 2 and _HIRAGANA_RE.search(t))]
        seen.update(dict.fromkeys(kept or _KANJI_RE.findall(word) or tokens))
    return set(list(seen)[:MAX_TOPIC_TOKENS])


def similarity(a: set[str], b: set[str]) -> float:
    """2 つの話題の語の重なり(0〜1)。Dice 係数。"""
    return 2 * len(a & b) / (len(a) + len(b)) if a and b else 0.0


def similar(index: Index, title: str, keywords: list[str], config: dict, skip: Iterable[str] = ()) -> list[tuple[float, str, dict]]:
    """同じ話題かもしれないページ(似ている順、最大 5 件)。"""
    mine = topic_tokens(title, keywords)
    skipped = set(skip)
    out = []
    # 使わないページは、数を絞る前に外す(似た題名の使わないページが並ぶと、生きているページまで届かない)
    alive = ((path, meta) for _, path, meta in index.query(sorted(mine)) if path not in skipped and meta["status"] != "deprecated")
    for path, meta in islice(alive, 30):
        score = similarity(mine, topic_tokens(meta["title"], meta["keywords"]))
        if score >= config["similar_threshold"]:
            out.append((score, path, meta))
    return sorted(out, key=lambda r: (-r[0], r[1]))[:5]


def alike(metas: dict[str, dict], score: float, together: Callable[[str, str], bool]) -> dict[str, list[str]]:
    """似ているページがあるページと、その相手の全部(似ている順)。together は、その 2 つをまとめてよいか。

    全部の組を比べると、ページの数の 2 乗の時間がかかる。score 以上に似る 2 つは、めずらしい語から順に見た
    決まった数の中に、同じ語を必ず持つので、その語でつながる相手だけを比べる。
    """
    topics = {path: topic_tokens(meta["title"], meta["keywords"]) for path, meta in metas.items() if meta["status"] in ("draft", "stable")}
    count = Counter(token for topic in topics.values() for token in topic)
    holders: dict[str, list[str]] = {}
    near: dict[str, list[tuple[float, str]]] = {}
    for path, topic in topics.items():
        rare = sorted(topic, key=lambda t: (count[t], t))
        keys = rare[:len(rare) - math.ceil(score / (2 - score) * len(rare) - 1e-9) + 1]
        for other in {p for key in keys for p in holders.get(key, ())}:
            found = similarity(topic, topics[other])
            if found >= score and together(path, other):
                for one, two in ((path, other), (other, path)):
                    near.setdefault(one, []).append((-found, two))
        for key in keys:
            holders.setdefault(key, []).append(path)
    return {path: [other for _, other in sorted(others)] for path, others in near.items()}
