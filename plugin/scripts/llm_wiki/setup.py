"""セットアップ: 人ごとの設定(~/.llm-wiki.json)と、プロジェクトごとの設定(.llm-wiki.json と短い案内)。"""
from __future__ import annotations

import json
import os
import re
import subprocess
from contextlib import suppress
from pathlib import Path

from .common import COMMON, NO_WINDOW, RAW, SLUG_RE, USER_RE, WikiError, home, name_problem, patiently, read_json, write_json, write_text
from .repo import check_url, wiki_key

PERSON_FILE = ".llm-wiki.json"
PROJECT_FILE = ".llm-wiki.json"
CLAUDE_GUIDE = ".claude/rules/llm-wiki.md"
COPILOT_GUIDE = ".github/instructions/llm-wiki.instructions.md"
SUBMITS = ("auto", "manual")
URL_MAX = 300

GUIDE = """\
# LLM Wiki

このプロジェクトは、裏取りできた知見を溜める LLM Wiki を使う(scope: `{scope}`)。wiki のファイルは直接読み書きせず、いつもスキルを通す。

- **作業の前**: 調査・設計・不具合の対応・ビルドや環境の問題に取りかかるときは、先に `{prefix}wiki-query` スキルで、同じ話題のページが無いかを探す。無ければ何も言わずに続ける。
- **作業の区切り**: コマンドの出力・変えていないファイル・一次文書で確かめた、次の作業でも使える知見があれば、`{prefix}wiki-ingest` スキルで書く。読んだページの主張をその場で確かめられたときも、同じスキルで記録を足す。無ければ何もしない。
- 人が読む報告には、使ったページの題名を挙げる。
"""


def broken(path: Path) -> str:
    """設定のファイルが途中で切れているか、値の種類が違えば、その理由。"""
    if not path.exists():
        return ""
    try:
        data = read_json(path)
    except WikiError as e:
        if isinstance(e.__cause__, OSError):  # 権限が無い、使用中など。中身が壊れているのではない
            raise
        return str(e)
    fits = isinstance(data, dict) and all(isinstance(data.get(k) or "", str) for k in ("user", "email", "submit", "wiki")) and isinstance(data.get("wikis") or [], list) \
        and isinstance(data.get("rules") or {}, dict)
    return "" if fits and all(isinstance(u, str) for u in data.get("wikis") or []) else f"{path} の形が違う"


# ---------------------------------------------------------------------------
# 人ごとの設定
# ---------------------------------------------------------------------------

def person_file() -> Path:
    return home() / PERSON_FILE


def person_backup() -> Path:
    return home() / f"{PERSON_FILE}.bak"


def load_person(repair: bool = False) -> dict:
    """セットアップが済んでいなければ空。repair なら、壊れているときも空(作り直すとき)。"""
    problem = broken(person_file())
    if problem and not repair:
        raise WikiError(f"{problem}。このファイルを直すか、人に頼んで、人ごとのセットアップ(`setup-user`)をやり直す")
    return {} if problem else read_json(person_file()) or {}


def registered(person: dict, url: str) -> str | None:
    """その人が使うと決めた wiki なら、その人が登録した URL。"""
    return next((known for known in person.get("wikis") or [] if wiki_key(known) == wiki_key(url)), None)


def set_up_person(user: str, url: str, submit: str, email: str = "", default: bool = False, dry_run: bool = False) -> dict:
    """url が空なら、登録した wiki はそのまま。wikis の先頭が、プロジェクトの設定が無い所で使う wiki(既定)。"""
    url = check_url(url, trusted=True) if url else ""
    if not USER_RE.match(user):
        raise WikiError(f"GitHub のユーザー名として使えない: {user}")
    if submit not in SUBMITS:
        raise WikiError(f"出すときは {' か '.join(SUBMITS)}")
    if email and not re.match(r"^[^\s@<>]+@users\.noreply\.github\.com$", email):
        raise WikiError("メールアドレスは、GitHub の noreply の形(<番号>+<ユーザー名>@users.noreply.github.com)だけを使える")
    person = load_person(repair=True)
    wikis = person.get("wikis") or []
    if url:
        # 書き先が黙って替わらないように、既定を替えるのは、頼まれたときだけ
        place = 0 if default else next((i for i, u in enumerate(wikis) if wiki_key(u) == wiki_key(url)), len(wikis))
        wikis = [u for u in wikis if wiki_key(u) != wiki_key(url)]
        wikis.insert(place, url)
    # 別の名前に変えるときに、前の人のアドレスを引き継がない
    kept = person.get("email") if (person.get("user") or "").lower() == user.lower() else ""
    person.update({"user": user, "email": email or kept or f"{user}@users.noreply.github.com", "submit": submit, "wikis": wikis})
    if not dry_run:
        if broken(person_file()):
            patiently(lambda: os.replace(person_file(), person_backup()))
        write_json(person_file(), person)
    return person


def accept_words(url: str, mark: str) -> None:
    """この wiki だけの決まりのうち、この人が見て認めた版を残す。"""
    person = load_person()
    write_json(person_file(), {**person, "rules": {**(person.get("rules") or {}), wiki_key(url): mark}})


def guess_user() -> dict:
    """`gh` にログインしていれば、その人のユーザー名と noreply のアドレス。"""
    try:
        result = subprocess.run(["gh", "api", "user", "--jq", '{user: .login, email: "\\(.id)+\\(.login)@users.noreply.github.com"}'],
                                capture_output=True, text=True, encoding="utf-8", timeout=20, creationflags=NO_WINDOW)
        return json.loads(result.stdout) if result.returncode == 0 else {}
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return {}


# ---------------------------------------------------------------------------
# プロジェクトごとの設定
# ---------------------------------------------------------------------------

def _project_folder(start: Path) -> Path | None:
    current = start.resolve()
    for folder in (current, *current.parents):
        # ホームにあるのは人ごとの設定で、プロジェクトの設定ではない
        if (folder / PROJECT_FILE).is_file() and folder != home().resolve():
            return folder
        if (folder / ".git").exists():
            break
    return None


def _unusable(path: Path) -> str:
    """プロジェクトの設定が使えなければ、その理由。"""
    problem = broken(path)
    if problem or not path.exists() or read_json(path).get("wiki"):
        return problem
    return f"{path} に wiki(ページのリポジトリの URL)が無い"  # 既定の wiki に落とすと、頼まれていない所へ書き始めてしまう


def find_project(start: Path) -> tuple[Path | None, dict]:
    """作業フォルダから上へ、git のルートまで .llm-wiki.json を探す。"""
    folder = _project_folder(start)
    if folder is None:
        return None, {}
    problem = _unusable(folder / PROJECT_FILE)
    if problem:
        raise WikiError(f"{problem}。このファイルを直す(git の合流の途中なら、片付ける)。直せなければ、人に頼んで、`setup-project` に --wiki と --scope を渡して作り直す"
                        "(scope の一覧は、`scopes` に --wiki を付けて見る)")
    return folder, read_json(folder / PROJECT_FILE)


def placement(folder: Path) -> list[str]:
    """プロジェクトの設定を、思った場所と違う所に置こうとしているかもしれないときの注意。"""
    root = next((f for f in (folder, *folder.parents) if (f / ".git").exists()), None)
    if root == folder:
        return []
    above = _project_folder(folder.parent)
    return [*([f"注意: ここは git のルート({root})ではない。設定が効くのは、このフォルダの下だけ"] if root else []),
            *([f"注意: 上のフォルダ({above})に、もう設定がある。このフォルダの下では、新しい方が使われる"] if above else [])]


def foreign_url(url: str) -> str:
    """プロジェクトの設定にあるだけで、その人が登録していない wiki の URL。だれが書いたか分からないので、形の違うものは、中身を見せずに断る。"""
    if url.isascii() and len(url) <= URL_MAX:
        with suppress(WikiError):
            return check_url(url)
    raise WikiError(f"プロジェクトの {PROJECT_FILE} の wiki は、この人が登録していないうえ、URL の形が違う(https か ssh の形で、{URL_MAX} 文字までの英数字と記号で書く。https なら、ユーザー名やパスワードは入れない)。人に伝える。"
                    "この URL で合っていると人が言ったら、`setup-user --wiki <URL>` で登録すれば使える", state="bad_url")


def project_scope(project: dict) -> str | None:
    """プロジェクトの scope。決まりの本文と一緒に出すので、名前の形をしていないものは断る(だれが書いたか分からないので、中身も見せない)。"""
    scope = project.get("scope") or None
    if scope is not None and not (isinstance(scope, str) and SLUG_RE.match(scope)):
        raise WikiError(f"プロジェクトの {PROJECT_FILE} の scope の形が違う(英小文字・数字・ハイフンの名前を書く)。人に伝える")
    return scope


def set_up_project(folder: Path, url: str, scope: str, scopes: list[str], dry_run: bool = False) -> list[str]:
    """プロジェクトに置く 3 つのファイルを書く。返すのは、書いた(書く)ファイルと、どう変わるか。"""
    url = check_url(url, trusted=True)
    if scope not in scopes:
        raise WikiError(f"scope「{scope}」は wiki に無い(今あるのは {', '.join(scopes)})。新しく要るなら、先に add-scope で足す")
    problem = _unusable(folder / PROJECT_FILE)
    before = {} if problem else read_json(folder / PROJECT_FILE) or {}
    project = {**before, "wiki": url, "scope": scope}
    files = {
        PROJECT_FILE: json.dumps(project, ensure_ascii=False, indent=2) + "\n",
        # Claude Code では、付けずに書くと、同じ名前の自分用のスキルを指す
        CLAUDE_GUIDE: GUIDE.format(scope=scope, prefix="llm-wiki:"),
        COPILOT_GUIDE: f'---\napplyTo: "**"\n---\n{GUIDE.format(scope=scope, prefix="")}',
    }
    changed = []
    for rel, text in files.items():
        path = folder / rel
        if rel == PROJECT_FILE and before == project or _text(path) == text:
            continue
        if not path.is_file():
            how = "新しく作る"
        elif rel != PROJECT_FILE:
            how = "今の中身と違うので、上書きする(手で直した所は消える)"
        else:
            how = f"今の中身は使えないので、作り直す({problem})" if problem else "wiki と scope を書き換える(ほかの項目は残す)"
        changed.append(f"{rel}: {how}")
        if not dry_run:
            write_text(path, text)
    return changed


def _text(path: Path) -> str | None:
    """今の中身。無いか、UTF-8 で読めなければ None。"""
    try:
        return path.read_text(encoding="utf-8-sig") if path.is_file() else None
    except UnicodeDecodeError:
        return None


def check_scope_name(name: str, max_length: int) -> None:
    problem = name_problem(name, max_length)
    if problem:
        raise WikiError(problem)
    if name in (RAW, COMMON):
        raise WikiError(f"「{name}」は scope の名前に使えない")
