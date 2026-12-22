"""セットアップ: 人ごとの設定(~/.llm-wiki.json)と、プロジェクトごとの設定(.llm-wiki.json と短い案内)。"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from .common import COMMON, RAW, USER_RE, WikiError, home, name_problem, read_json, write_json, write_text
from .repo import check_url, wiki_key

PERSON_FILE = ".llm-wiki.json"
PROJECT_FILE = ".llm-wiki.json"
CLAUDE_GUIDE = ".claude/rules/llm-wiki.md"
COPILOT_GUIDE = ".github/instructions/llm-wiki.instructions.md"
SUBMITS = ("auto", "manual")

GUIDE = """\
# LLM Wiki

このプロジェクトは、裏取りできた知見を溜める LLM Wiki を使う(scope: `{scope}`)。wiki のファイルは直接読み書きせず、いつもスキルを通す。

- **作業の前**: 調査・設計・不具合の対応・ビルドや環境の問題に取りかかるときは、先に `wiki-query` スキルで、同じ話題のページが無いかを探す。無ければ何も言わずに続ける。
- **作業の区切り**: コマンドの出力・変えていないファイル・一次文書で確かめた、次の作業でも使える知見があれば、`wiki-ingest` スキルで書く。読んだページの主張をその場で確かめられたときも、同じスキルで記録を足す。無ければ何もしない。
- 人が読む報告には、使ったページの題名を挙げる。
"""


# ---------------------------------------------------------------------------
# 人ごとの設定
# ---------------------------------------------------------------------------

def person_file() -> Path:
    return home() / PERSON_FILE


def load_person() -> dict:
    """セットアップが済んでいなければ空。"""
    data = read_json(person_file())
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise WikiError(f"{person_file()} の形が違う。セットアップをやり直す")
    return data


def registered(person: dict, url: str) -> str | None:
    """その人が使うと決めた wiki なら、その人が登録した URL。"""
    for known in person.get("wikis") or []:
        if isinstance(known, str) and wiki_key(known) == wiki_key(url):
            return known
    return None


def set_up_person(user: str, url: str, submit: str, email: str = "", dry_run: bool = False) -> dict:
    url = check_url(url, trusted=True)
    if not USER_RE.match(user):
        raise WikiError(f"GitHub のユーザー名として使えない: {user}")
    if submit not in SUBMITS:
        raise WikiError(f"出すときは {' か '.join(SUBMITS)}")
    if email and not re.match(r"^[^\s@<>]+@users\.noreply\.github\.com$", email):
        raise WikiError("メールアドレスは、GitHub の noreply の形(<番号>+<ユーザー名>@users.noreply.github.com)だけを使える")
    person = load_person()
    others = [u for u in person.get("wikis") or [] if isinstance(u, str) and wiki_key(u) != wiki_key(url)]
    # 別の名前に変えるときに、前の人のアドレスを引き継がない
    kept = person.get("email") if str(person.get("user") or "").lower() == user.lower() else ""
    person.update({"user": user, "email": email or kept or f"{user}@users.noreply.github.com", "submit": submit, "wikis": [url, *others]})
    if not dry_run:
        write_json(person_file(), person)
    return person


def guess_user() -> dict:
    """`gh` にログインしていれば、その人のユーザー名と noreply のアドレス。"""
    try:
        result = subprocess.run(["gh", "api", "user", "--jq", '{user: .login, email: "\\(.id)+\\(.login)@users.noreply.github.com"}'],
                                capture_output=True, text=True, encoding="utf-8", timeout=20)
        return json.loads(result.stdout) if result.returncode == 0 else {}
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return {}


# ---------------------------------------------------------------------------
# プロジェクトごとの設定
# ---------------------------------------------------------------------------

def find_project(start: Path) -> tuple[Path | None, dict]:
    """作業フォルダから上へ、git のルートまで .llm-wiki.json を探す。"""
    current = start.resolve()
    for folder in (current, *current.parents):
        path = folder / PROJECT_FILE
        # ホームにあるのは人ごとの設定で、プロジェクトの設定ではない
        if path.is_file() and folder != home().resolve():
            data = read_json(path)
            if not isinstance(data, dict):
                raise WikiError(f"{path} の形が違う")
            return folder, data
        if (folder / ".git").exists():
            break
    return None, {}


def project_scope(project: dict) -> str | None:
    scope = project.get("scope")
    return scope if isinstance(scope, str) and scope else None


def set_up_project(folder: Path, url: str, scope: str, scopes: list[str], dry_run: bool = False) -> list[str]:
    """プロジェクトに置く 3 つのファイルを書く。返すのは、書いた(書く)ファイル。"""
    url = check_url(url, trusted=True)
    if scope not in scopes:
        raise WikiError(f"scope「{scope}」は wiki に無い(今あるのは {', '.join(scopes)})。新しく要るなら、先に add-scope で足す")
    project = {"wiki": url, "scope": scope}
    guide = GUIDE.format(scope=scope)
    files = {
        PROJECT_FILE: json.dumps(project, ensure_ascii=False, indent=2) + "\n",
        CLAUDE_GUIDE: guide,
        COPILOT_GUIDE: f'---\napplyTo: "**"\n---\n{guide}',
    }
    changed = []
    for rel, text in files.items():
        path = folder / rel
        if path.is_file() and path.read_text(encoding="utf-8-sig").replace("\r\n", "\n") == text:
            continue
        changed.append(rel)
        if not dry_run:
            write_text(path, text)
    return changed


def check_scope_name(name: str, max_length: int) -> None:
    problem = name_problem(name, max_length)
    if problem:
        raise WikiError(problem)
    if name in (RAW, COMMON):
        raise WikiError(f"「{name}」は scope の名前に使えない")
