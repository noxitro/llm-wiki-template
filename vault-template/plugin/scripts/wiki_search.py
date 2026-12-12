#!/usr/bin/env python3
"""LLM Wiki のページを探す(index.md をまるごと読まずに、当たるページだけを返す)。

    python plugin/scripts/wiki_search.py 語 [語 ...]                       # この vault を探す
    python plugin/scripts/wiki_search.py --work <作業フォルダ> 語 [語 ...]   # 作業フォルダに紐づく vault すべてを、その scope で探す

- 語はいくつでも渡せる。言い換え(英語と日本語、エラーコード、略称)を並べるほど取りこぼしが減る。
  どれかの語が当たればよく(OR)、多くの語が、重い場所で当たるページほど上に来る。
- 重さ: 題名 > keywords とタグ > description > 本文。deprecated のページは既定では出さない(--include-deprecated)。
- --work を渡すと、`setup.py --show` と同じ設定から、vault(global と personal)と scope を決める。
  scope のタグが付いたページは、その scope に入るときだけ出す(scope のタグが無いページは共通として出す)。
  scope の外で当たった件数は、最後に知らせる(--all-scopes で、scope の外も含めて出す)。

語の分け方: 英数字の語は小文字にし、識別子は camelCase・snake_case でも分ける(`LoadAsset` → loadasset, load, asset)。
日本語など区切りの無い文字は 2 文字ずつの組にする(「描画処理」→ 描画, 画処, 処理)。

索引は vault のリポジトリのルートの .cache/ に置く(git で管理しない)。ページの更新時刻と大きさを見て、変わった分だけ入れ直すので、
git のフックが動いていない PC でも、古いまま探すことはない。SQLite に全文検索(FTS5)が無い Python では、
索引を使わずにすべてのページを読んで探す(遅いが、結果の並びは同じ考え方)。

標準ライブラリだけで動く(Python 3.10 以上)。終了コード: 0 = 成功(当たりが 0 件でも)/ 2 = 使い方の誤り
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sqlite3
import sys
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from wiki_lint import BUNDLE_DIR, RESERVED, SCHEMA_FILE, SCRIPT_VAULT, bundle_files, is_vault, load_doc, load_settings, vault_root

CACHE_DIR = ".cache"
CACHE_NAME = "wiki-search.sqlite"
# 語の分け方や表を変えたら上げる(古い索引は作り直す)
CACHE_VERSION = "1"
# 列の重さ(題名 / keywords とタグ / description / 本文)
WEIGHTS = {"title": 10.0, "terms": 8.0, "description": 4.0, "body": 1.0}
COLUMNS = tuple(WEIGHTS)
MAX_QUERY_TOKENS = 64

_CJK_RANGES = "぀-ヿ㐀-䶿一-鿿豈-﫿ｦ-ﾟ々"
_RUN_RE = re.compile(r"[A-Za-z0-9_]+|[" + _CJK_RANGES + r"]+|[^\W_]+")
_CJK_RE = re.compile("[" + _CJK_RANGES + "]")
_HIRAGANA_RE = re.compile("[぀-ゟ]")
_IDENT_PART_RE = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|[0-9]+")
STOPWORDS = {"a", "an", "and", "are", "for", "how", "in", "is", "of", "on", "or", "the", "to", "what", "when", "where", "why", "with"}


# ---------------------------------------------------------------------------
# 語の分け方(索引と質問で同じものを使う)
# ---------------------------------------------------------------------------

def _ascii_tokens(run: str) -> list[str]:
    whole = run.lower()
    out = [whole]
    parts = [p.lower() for chunk in run.split("_") for p in _IDENT_PART_RE.findall(chunk)]
    if len(parts) > 1:
        out += parts
    return out


def _cjk_tokens(run: str) -> list[str]:
    if len(run) == 1:
        return [run]
    return [run[i:i + 2] for i in range(len(run) - 1)]


def tokenize(text: str) -> list[str]:
    """索引に入れる語の並び(重なりあり)。全角の英数字は半角にそろえる。"""
    out: list[str] = []
    for run in _RUN_RE.findall(unicodedata.normalize("NFKC", text)):
        if _CJK_RE.match(run):
            out += _cjk_tokens(run)
        elif run.isascii():
            out += _ascii_tokens(run)
        else:
            out.append(run.lower())
    return out


def query_tokens(words: list[str]) -> list[str]:
    """質問の語から、検索に使う語を取り出す(重なりを除く)。

    ひらがなを含む 2 文字の組(助詞や語尾が多く、どこにでも当たる)と、英語のよくある語は落とす。
    落とすと何も残らない語(「ふるまい」など)は、落とさずに使う。
    """
    seen: dict[str, None] = {}
    for word in words:
        tokens = tokenize(word)
        kept = [t for t in tokens if t not in STOPWORDS and not (len(t) == 2 and _HIRAGANA_RE.search(t))]
        for token in kept or tokens:
            seen.setdefault(token, None)
    return list(seen)[:MAX_QUERY_TOKENS]


# ---------------------------------------------------------------------------
# ページ
# ---------------------------------------------------------------------------

@dataclass
class Page:
    rel: str
    title: str
    description: str
    tags: list[str]
    keywords: list[str]
    status: str
    confidence: str
    body: str = ""

    def texts(self) -> dict[str, str]:
        return {
            "title": self.title,
            "terms": " ".join(self.keywords + self.tags),
            "description": self.description,
            "body": self.body,
        }


def _strings(value) -> list[str]:
    return [v.strip() for v in value if isinstance(v, str) and v.strip()] if isinstance(value, list) else []


def _text(fm: dict, key: str) -> str:
    value = fm.get(key)
    return value.strip() if isinstance(value, str) else ""


def read_page(root: Path, path: Path) -> Page:
    doc = load_doc(root, path)
    fm = doc.fm or {}
    return Page(
        rel=doc.rel,
        title=_text(fm, "title") or path.stem,
        description=_text(fm, "description"),
        tags=_strings(fm.get("tags")),
        keywords=_strings(fm.get("keywords")),
        status=_text(fm, "status") or "stable",
        confidence=_text(fm, "confidence"),
        body=doc.body,
    )


def page_files(root: Path) -> list[Path]:
    return [p for p in bundle_files(root) if p.name not in RESERVED and p.relative_to(root).parts[0] == "wiki"]


# ---------------------------------------------------------------------------
# 索引(SQLite の FTS5)
# ---------------------------------------------------------------------------

def fts5_available() -> bool:
    try:
        db = sqlite3.connect(":memory:")
        db.execute("CREATE VIRTUAL TABLE t USING fts5(a)")
        db.close()
        return True
    except sqlite3.Error:
        return False


def _open_cache(root: Path) -> sqlite3.Connection:
    """vault の .cache/ に索引を開く。書けない場所なら、メモリの上に作る(毎回すべて読む)。"""
    path = root / CACHE_DIR / CACHE_NAME
    try:
        path.parent.mkdir(exist_ok=True)
        ignore = path.parent / ".gitignore"
        if not ignore.is_file():
            ignore.write_text("*\n", encoding="utf-8")
        db = sqlite3.connect(str(path))
        db.execute("PRAGMA journal_mode=WAL")
    except (OSError, sqlite3.Error):
        db = sqlite3.connect(":memory:")
    try:
        version = db.execute("SELECT value FROM info WHERE key = 'version'").fetchone()
    except sqlite3.Error:
        version = None
    if not version or version[0] != CACHE_VERSION:
        db.executescript(
            "DROP TABLE IF EXISTS info; DROP TABLE IF EXISTS pages; DROP TABLE IF EXISTS fts;"
            "CREATE TABLE info (key TEXT PRIMARY KEY, value TEXT);"
            "CREATE TABLE pages (id INTEGER PRIMARY KEY, rel TEXT UNIQUE, mtime INTEGER, size INTEGER, meta TEXT);"
            "CREATE VIRTUAL TABLE fts USING fts5(" + ", ".join(COLUMNS) + ", tokenize = \"unicode61 tokenchars '_'\");"
        )
        db.execute("INSERT INTO info VALUES ('version', ?)", (CACHE_VERSION,))
        db.commit()
    return db


def refresh(db: sqlite3.Connection, root: Path) -> None:
    """ページの更新時刻と大きさを見て、変わった・増えた・消えたページだけを入れ直す。"""
    current = {}
    for path in page_files(root):
        stat = path.stat()
        current[path.relative_to(root).as_posix()] = (path, stat.st_mtime_ns, stat.st_size)
    known = {rel: (pid, mtime, size) for pid, rel, mtime, size in db.execute("SELECT id, rel, mtime, size FROM pages")}
    with db:
        for rel, (pid, _, _) in known.items():
            if rel not in current:
                db.execute("DELETE FROM pages WHERE id = ?", (pid,))
                db.execute("DELETE FROM fts WHERE rowid = ?", (pid,))
        for rel, (path, mtime, size) in current.items():
            old = known.get(rel)
            if old and old[1] == mtime and old[2] == size:
                continue
            page = read_page(root, path)
            meta = json.dumps({k: getattr(page, k) for k in ("title", "description", "tags", "keywords", "status", "confidence")}, ensure_ascii=False)
            if old:
                db.execute("UPDATE pages SET mtime = ?, size = ?, meta = ? WHERE id = ?", (mtime, size, meta, old[0]))
                db.execute("DELETE FROM fts WHERE rowid = ?", (old[0],))
                pid = old[0]
            else:
                pid = db.execute("INSERT INTO pages (rel, mtime, size, meta) VALUES (?, ?, ?, ?)", (rel, mtime, size, meta)).lastrowid
            texts = page.texts()
            db.execute("INSERT INTO fts (rowid, " + ", ".join(COLUMNS) + ") VALUES (?, ?, ?, ?, ?)",
                       (pid, *(" ".join(tokenize(texts[c])) for c in COLUMNS)))


def search_fts(db: sqlite3.Connection, tokens: list[str]) -> list[tuple[float, str, dict]]:
    match = " OR ".join('"' + t.replace('"', '""') + '"' for t in tokens)
    weights = ", ".join(str(WEIGHTS[c]) for c in COLUMNS)
    rows = db.execute(
        f"SELECT bm25(fts, {weights}) AS score, pages.rel, pages.meta FROM fts JOIN pages ON pages.id = fts.rowid "
        "WHERE fts MATCH ? ORDER BY score", (match,))
    # bm25() は小さいほど良い。上を大きい方にそろえる
    return [(-score, rel, json.loads(meta)) for score, rel, meta in rows]


# ---------------------------------------------------------------------------
# 索引を使わない探し方(FTS5 の無い Python)
# ---------------------------------------------------------------------------

def search_scan(root: Path, tokens: list[str]) -> list[tuple[float, str, dict]]:
    """すべてのページを読み、列の重さをかけた BM25 に近い点数で並べる。"""
    docs = []
    for path in page_files(root):
        page = read_page(root, path)
        texts = page.texts()
        docs.append((page, {c: tokenize(texts[c]) for c in COLUMNS}))
    if not docs:
        return []
    n = len(docs)
    df = {t: sum(1 for _, cols in docs if any(t in cols[c] for c in COLUMNS)) for t in tokens}
    avg = {c: (sum(len(cols[c]) for _, cols in docs) / n) or 1.0 for c in COLUMNS}
    results = []
    for page, cols in docs:
        score = 0.0
        for t in tokens:
            if not df[t]:
                continue
            idf = math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5))
            for c in COLUMNS:
                tf = cols[c].count(t)
                if tf:
                    score += WEIGHTS[c] * idf * tf * 2.2 / (tf + 1.2 * (0.25 + 0.75 * len(cols[c]) / avg[c]))
        if score > 0:
            meta = {k: getattr(page, k) for k in ("title", "description", "tags", "keywords", "status", "confidence")}
            results.append((score, page.rel, meta))
    return sorted(results, key=lambda r: -r[0])


# ---------------------------------------------------------------------------

@dataclass
class Vault:
    name: str
    root: Path
    role: str
    scope_names: set[str] = field(default_factory=set)

    @property
    def bundle(self) -> Path:
        """ページのあるバンドル(vault/)。root は vault のリポジトリのルート。"""
        return self.root / BUNDLE_DIR


@dataclass
class Hit:
    score: float
    vault: Vault
    rel: str
    meta: dict

    @property
    def scope_tags(self) -> list[str]:
        return [t for t in self.meta.get("tags", []) if t in self.vault.scope_names]


def make_vault(name: str, root: Path) -> Vault:
    settings, _ = load_settings(root)
    names = {n for kind in ("project", "role") for n in settings["scopes"].get(kind, {})}
    return Vault(name, root, settings["role"], names)


def vaults_from_work(work: Path) -> tuple[list[Vault], list[str], list[str]]:
    """setup.py --show と同じ設定から、探す vault と scope を決める。戻り値: (vault, scope, 注意)。"""
    import setup  # 同じ plugin/scripts/ にある

    shown = setup.show(work)
    vaults, notes = [], []
    order = [shown.get("default")] + sorted(shown["vaults"])
    for name in dict.fromkeys(n for n in order if n):
        info = shown["vaults"].get(name)
        if not info:
            continue
        if not info.get("found"):
            notes.append(f"vault「{name}」が見つからない({info.get('path')})。/wiki-setup をやり直す")
            continue
        vaults.append(make_vault(name, Path(info["path"])))
    return vaults, shown["scope"]["effective"], notes


def run_search(vaults: list[Vault], tokens: list[str], use_fts: bool) -> list[Hit]:
    hits = []
    for vault in vaults:
        if use_fts:
            db = _open_cache(vault.root)
            try:
                refresh(db, vault.bundle)
                found = search_fts(db, tokens)
            finally:
                db.close()
        else:
            found = search_scan(vault.bundle, tokens)
        hits += [Hit(score, vault, rel, meta) for score, rel, meta in found]
    return sorted(hits, key=lambda h: -h.score)


def in_scope(hit: Hit, scope: list[str]) -> bool:
    tags = hit.scope_tags
    return not tags or any(t in scope for t in tags)


def render(hits: list[Hit], shown: list[Hit], tokens: list[str], scope: list[str] | None, outside: int, deprecated: int, notes: list[str]) -> str:
    multi = len({h.vault.name for h in hits}) > 1 or any(h.vault.role == "personal" for h in hits)
    lines = [f"語: {' '.join(tokens)}" + (f" / scope: {', '.join(scope) or '(なし)'}" if scope is not None else "")]
    lines.append(f"当たり {len(hits)} 件" + (f"(上位 {len(shown)} 件を出す)" if len(shown) < len(hits) else ""))
    for i, hit in enumerate(shown, 1):
        meta = hit.meta
        where = (f"[{hit.vault.name}] " if multi else "") + hit.rel
        status = " / ".join(x for x in (meta.get("status"), meta.get("confidence")) if x)
        tags = " ".join(f"#{t}" for t in meta.get("tags", []))
        lines.append(f"{i}. {meta.get('title')} — {where} ({status}){' ' + tags if tags else ''}")
        if meta.get("description"):
            lines.append(f"   {meta['description']}")
    if outside:
        lines.append(f"scope の外で、ほかに {outside} 件当たった(--all-scopes で出す)")
    if deprecated:
        lines.append(f"deprecated のページが {deprecated} 件当たった(--include-deprecated で出す)")
    if not hits:
        lines.append("当たりなし。言い換え(英語と日本語、エラーコード、略称)を足して探し直す")
    lines += [f"注意: {note}" for note in notes]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="LLM Wiki のページを探す(当たるページだけを返す)")
    parser.add_argument("words", nargs="+", help="探す語。言い換えを並べてよい(どれかが当たればよい)")
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--root", type=Path, action="append",
                        help="探す vault のリポジトリのルート(何度でも。既定: このスクリプトの plugin/scripts/ の 2 つ上)")
    target.add_argument("--work", type=Path, help="作業フォルダ。紐づく vault すべてを、その scope で探す")
    parser.add_argument("--scope", help="scope をカンマ区切りで渡す(--work のときは、設定の scope の代わりに使う)")
    parser.add_argument("--all-scopes", action="store_true", help="scope で絞らない")
    parser.add_argument("--include-deprecated", action="store_true", help="deprecated のページも出す")
    parser.add_argument("--top", type=int, default=20, help="出す件数(既定 20)")
    parser.add_argument("--json", action="store_true", help="JSON で出す")
    parser.add_argument("--no-index", action="store_true", help=argparse.SUPPRESS)  # テスト用: FTS5 を使わない探し方
    args = parser.parse_args(argv)

    if not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8")
    if args.top < 1:
        print("--top は 1 以上", file=sys.stderr)
        return 2
    notes: list[str] = []
    scope: list[str] | None = None
    if args.work:
        vaults, scope, notes = vaults_from_work(args.work.resolve())
        if not vaults:
            print("作業フォルダに紐づく vault が無い(/wiki-setup で紐づける)", file=sys.stderr)
            return 2
    else:
        roots = args.root or [SCRIPT_VAULT]
        vaults = []
        for root in roots:
            root = vault_root(root)
            if not is_vault(root):
                print(f"vault のリポジトリのルートでない({root} に {SCHEMA_FILE} などが揃っていない)", file=sys.stderr)
                return 2
            vaults.append(make_vault(root.name, root))
    if args.scope is not None:
        scope = [s.strip() for s in args.scope.split(",") if s.strip()]
    if args.all_scopes:
        scope = None

    tokens = query_tokens(args.words)
    if not tokens:
        print("探す語が無い", file=sys.stderr)
        return 2
    use_fts = not args.no_index and fts5_available()
    if not use_fts and not args.no_index:
        notes.append("この Python の SQLite には全文検索(FTS5)が無いので、索引を使わずにすべてのページを読んだ")
    hits = run_search(vaults, tokens, use_fts)
    deprecated = 0
    if not args.include_deprecated:
        deprecated = sum(1 for h in hits if h.meta.get("status") == "deprecated")
        hits = [h for h in hits if h.meta.get("status") != "deprecated"]
    outside = 0
    if scope is not None:
        kept = [h for h in hits if in_scope(h, scope)]
        outside = len(hits) - len(kept)
        hits = kept
    shown = hits[:args.top]

    if args.json:
        print(json.dumps({
            "tokens": tokens,
            "scope": scope,
            "total": len(hits),
            "outside_scope": outside,
            "deprecated": deprecated,
            "notes": notes,
            "hits": [{"vault": h.vault.name, "role": h.vault.role, "path": (h.vault.bundle / h.rel).as_posix(), "rel": h.rel,
                      "score": round(h.score, 3), **h.meta} for h in shown],
        }, ensure_ascii=False, indent=2))
    else:
        print(render(hits, shown, tokens, scope, outside, deprecated, notes))
    return 0


if __name__ == "__main__":
    sys.exit(main())
