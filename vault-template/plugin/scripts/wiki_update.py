#!/usr/bin/env python3
"""index.md と log.md を作り直す(LLM Wiki の生成)。

どちらも git で管理しない生成物で、元になるものから毎回まるごと作る。

どちらもバンドル(vault/)の直下に作る。

- index.md: vault/wiki/ のページの frontmatter
- log.md: git の履歴のうち、`ingest: ` / `verify: ` / `lint: ` / `schema: ` で始まるコミット

コミット・merge・checkout のたびに .githooks が実行する。手で実行するなら update.bat か次のコマンド。

    python plugin/scripts/wiki_update.py

標準ライブラリだけで動く(Python 3.10 以上)。終了コード: 0 = 成功 / 2 = 使い方の誤り
"""
from __future__ import annotations

import argparse
import datetime as dt
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from wiki_lint import (BUNDLE_DIR, LOCAL_RULES, OKF_VERSION, RESERVED, SCHEMA_FILE, SCRIPT_VAULT, SCRIPTS_DIR, Doc, bundle_files, git,
                       is_vault, load_doc, parse_datetime, vault_root)

COMMIT_SUBJECT_RE = re.compile(r"^(ingest|verify|lint|schema): *(\S.*)$")
COMMIT_BODY_ITEM_RE = re.compile(r"^[*-] +(\S.*)$")
FILE_VERBS = {"A": "作成", "M": "更新", "D": "削除"}
UNGROUPED = "その他"


# ---------------------------------------------------------------------------
# index.md
# ---------------------------------------------------------------------------

def load_pages(root: Path) -> dict[str, Doc]:
    docs = (load_doc(root, path) for path in bundle_files(root)
            if path.name not in RESERVED and path.relative_to(root).parts[0] == "wiki")
    return {doc.rel: doc for doc in docs}


def text_of(fm: dict, key: str) -> str:
    value = fm.get(key)
    return value.strip() if isinstance(value, str) else ""


def title_of(doc: Doc) -> str:
    return text_of(doc.fm or {}, "title") or doc.path.stem


def tags_of(fm: dict) -> list[str]:
    tags = fm.get("tags")
    return [t for t in tags if isinstance(t, str)] if isinstance(tags, list) else []


def is_stale(fm: dict, now: dt.datetime) -> bool:
    limit = parse_datetime(fm.get("stale_after"))
    return limit is not None and now >= limit


def link_to(title: str, rel: str) -> str:
    label = title.replace("[", "\\[").replace("]", "\\]")
    return f"[{label}](<{rel}>)" if " " in rel else f"[{label}]({rel})"


def page_lines(doc: Doc, now: dt.datetime) -> list[str]:
    """ページ 1 件分の行。1 行目は OKF §8 の形、2 行目が確度・status・タグなど。"""
    fm = doc.fm or {}
    description = text_of(fm, "description")
    first = f"* {link_to(title_of(doc), doc.rel)}" + (f" - {description}" if description else "")
    meta = [text_of(fm, "confidence") or "確度なし", text_of(fm, "status") or "stable"]
    if is_stale(fm, now):
        meta.append("**要再確認**")
    generated = fm.get("generated")
    updated = parse_datetime(generated.get("at")) if isinstance(generated, dict) else None
    if updated is not None:
        meta.append(f"更新 {updated.date()}")
    tags = tags_of(fm)
    if tags:
        meta.append(" ".join(f"#{tag}" for tag in tags))
    return [first, "  * " + " / ".join(meta)]


def summary_lines(pages: dict[str, Doc], now: dt.datetime) -> list[str]:
    if not pages:
        return ["ページはまだ無い。"]
    fms = [doc.fm or {} for doc in pages.values()]
    confidence = Counter(text_of(fm, "confidence") for fm in fms)
    status = Counter(text_of(fm, "status") for fm in fms)
    parts = [f"ページ {len(pages)} 件(◎ {confidence['◎']} / ○ {confidence['○']})"]
    parts += [f"{name} {status[name]}" for name in ("draft", "deprecated") if status[name]]
    stale = sum(1 for fm in fms if is_stale(fm, now))
    if stale:
        parts.append(f"**要再確認 {stale}**")
    lines = [" ・ ".join(parts)]
    tags = Counter(tag for fm in fms for tag in tags_of(fm))
    if tags:
        ranked = sorted(tags.items(), key=lambda item: (-item[1], item[0]))
        lines += ["", "タグ: " + " ".join(f"#{tag} ({count})" for tag, count in ranked)]
    return lines


def render_index(pages: dict[str, Doc], now: dt.datetime) -> str:
    groups: dict[str, list[Doc]] = defaultdict(list)
    for rel, doc in pages.items():
        parts = rel.split("/")
        groups[parts[1] if len(parts) > 2 else UNGROUPED].append(doc)
    lines = [
        "---",
        f'okf_version: "{OKF_VERSION}"',
        "---",
        "<!-- plugin/scripts/wiki_update.py の生成物。手で直さない(wiki/ のページの frontmatter から作る)。 -->",
        "# Wiki",
        "",
        *summary_lines(pages, now),
    ]
    for name in sorted(groups, key=lambda g: (g == UNGROUPED, g)):
        lines += ["", f"## {name}", ""]
        # deprecated は同じまとまりの最後に回す
        for doc in sorted(groups[name], key=lambda d: (text_of(d.fm or {}, "status") == "deprecated", title_of(d))):
            lines += page_lines(doc, now)
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# log.md
# ---------------------------------------------------------------------------

@dataclass
class Entry:
    at: str  # コミットの author date(ISO 8601、そのコミットの時差のまま)
    kind: str
    summary: str
    commit: str
    details: list[str] = field(default_factory=list)


def is_git_repository(root: Path) -> bool:
    return git(root, "rev-parse", "--is-inside-work-tree").returncode == 0


def entry_from_commit(commit: str, at: str, message: str, names: str, prefix: str, pages: dict[str, Doc]) -> Entry | None:
    lines = message.strip().split("\n")
    subject = COMMIT_SUBJECT_RE.match(lines[0].strip())
    if not subject:
        return None
    changes = [line.split("\t", 1) for line in names.strip().split("\n") if "\t" in line]
    # vault のリポジトリがさらに大きなリポジトリのサブフォルダなら、その外だけを変えたコミットは別の話。
    # 変更の無いコミットは、すべて見送った Ingest の記録(--allow-empty)なので載せる。
    mine = [(status, path[len(prefix):]) for status, path in changes if path.startswith(prefix)]
    if changes and not mine:
        return None
    entry = Entry(at, subject.group(1).capitalize(), subject.group(2), commit)
    for status, path in sorted(mine, key=lambda c: ("AMD".find(c[0][:1]), c[1])):
        verb = FILE_VERBS.get(status[:1])
        rel = path[len(BUNDLE_DIR) + 1:] if path.startswith(f"{BUNDLE_DIR}/") else ""  # バンドル(vault/)からのパス
        if verb and rel.startswith("wiki/") and rel.endswith(".md"):
            doc = pages.get(rel)
            entry.details.append(f"{verb}: {link_to(title_of(doc), rel) if doc else rel}")
    entry.details += [m.group(1) for m in map(COMMIT_BODY_ITEM_RE.match, lines[1:]) if m]
    return entry


def read_entries(root: Path, pages: dict[str, Doc]) -> list[Entry]:
    """root は vault のリポジトリのルート(規約やスクリプトだけを変えた schema: のコミットも載せる)。"""
    prefix = git(root, "rev-parse", "--show-prefix").stdout.strip()
    log = git(root, "log", "--no-merges", "--no-renames", "--name-status", "--format=%x1e%h%x1f%aI%x1f%B%x1f")
    if log.returncode != 0:  # コミットがまだ無い
        return []
    entries = []
    for chunk in log.stdout.split("\x1e")[1:]:
        entry = entry_from_commit(*chunk.split("\x1f", 3), prefix, pages)
        if entry:
            entries.append(entry)
    # 文字列のままの「日付 + 時刻」で並べ、見出しの日付が必ず新しい順になるようにする
    return sorted(entries, key=lambda e: e.at[:16], reverse=True)


def render_log(entries: list[Entry], has_git: bool) -> str:
    lines = [
        "# Log",
        "",
        "<!-- plugin/scripts/wiki_update.py の生成物。手で直さない(ingest: / verify: / lint: / schema: のコミットから作る)。 -->",
    ]
    if not has_git:
        lines += ["", "git のリポジトリでないので、履歴は無い。"]
    elif not entries:
        lines += ["", "記録はまだ無い。"]
    current = None
    for entry in entries:
        date, time = entry.at[:10], entry.at[11:16]
        if date != current:
            lines += ["", f"## {date}"]
            current = date
        lines.append(f"* **{entry.kind}** {time} {entry.summary} (`{entry.commit}`)")
        lines += [f"  * {detail}" for detail in entry.details]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------

def write_if_changed(path: Path, text: str) -> None:
    if path.is_file() and path.read_bytes() == text.encode("utf-8"):
        return
    # Path.write_text の newline 引数は Python 3.10 以降なので、open で書く
    with path.open("w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="LLM Wiki の index.md と log.md を作り直す")
    parser.add_argument("--root", type=Path, default=SCRIPT_VAULT,
                        help="vault のリポジトリのルート(既定: このスクリプトの plugin/scripts/ の 2 つ上。vault/ を渡してもよい)")
    parser.add_argument("--now", help=argparse.SUPPRESS)  # テスト用: stale_after と比べる現在時刻
    args = parser.parse_args(argv)

    if not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8")
    root = vault_root(args.root)
    if not is_vault(root):
        print(f"vault のリポジトリのルートでない({root} に {SCHEMA_FILE}・{LOCAL_RULES}・{SCRIPTS_DIR}/wiki_update.py が揃っていない)",
              file=sys.stderr)
        return 2
    now = parse_datetime(args.now) if args.now else dt.datetime.now(dt.timezone.utc)
    if now is None:
        print(f"--now が時差つきの ISO 8601 日時でない: {args.now}", file=sys.stderr)
        return 2

    bundle = root / BUNDLE_DIR
    pages = load_pages(bundle)
    has_git = is_git_repository(root)
    entries = read_entries(root, pages) if has_git else []
    write_if_changed(bundle / "index.md", render_index(pages, now))
    write_if_changed(bundle / "log.md", render_log(entries, has_git))
    print(f"{BUNDLE_DIR}/index.md(ページ {len(pages)} 件)と {BUNDLE_DIR}/log.md({len(entries)} 件)を作り直した")
    return 0


if __name__ == "__main__":
    sys.exit(main())
