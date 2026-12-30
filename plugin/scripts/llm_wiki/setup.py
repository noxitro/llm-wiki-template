"""セットアップ: 人ごとの設定(~/.llm-wiki.json)と、プロジェクトごとの設定(.llm-wiki.json と短い案内)。"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from contextlib import nullcontext, suppress
from pathlib import Path
from typing import ContextManager

from .common import COMMON, NO_WINDOW, PLUGIN_ROOT, RAW, SLUG_RE, USER_RE, WikiError, home, name_problem, patiently, read_json, remove_file, reveal, write_json, write_text
from .repo import Repo, check_url, file_lock, wiki_key

PERSON_FILE = ".llm-wiki.json"
PROJECT_FILE = ".llm-wiki.json"
CLAUDE_GUIDE = ".claude/rules/llm-wiki.md"
COPILOT_GUIDE = ".github/instructions/llm-wiki.instructions.md"
SUBMITS = ("auto", "manual")
# 新しいページを、いつ書くか。auto は書いてよいかを聞かずに書く、propose は選んでもらってから書く、ask は頼まれたときだけ書く
WRITES = ("auto", "propose", "ask")
WRITE_NAMES = {"": "決めない(プロジェクトに任せる)", "auto": "自動(中身に迷った所だけ聞く)", "propose": "提案(新しいページは、選んでもらってから書く)", "ask": "頼んだときだけ"}
FOLDERS_MAX = 200
URL_MAX = 300

GUIDE = """\
# LLM Wiki

{where}wiki のファイルは直接読み書きせず、いつもスキルを通す。

- **作業の前**: 調査・設計・不具合の対応・ビルドや環境の問題に取りかかるときは、先に `{prefix}wiki-query` スキルで、同じ話題のページが無いかを探す。無ければ何も言わずに続ける。
- **作業の区切り**: コマンドの出力・変えていないファイル・一次文書で確かめた、次の作業でも使える知見(使えるか迷うものも)があれば、`{prefix}wiki-ingest` スキルで書く。読んだページの主張をその場で確かめられたときも、同じスキルで記録を足す。明らかに役に立たないものしか無ければ、何もしない。{write}
- 人が読む報告には、使ったページの題名を挙げる。
"""


IN_PROJECT = "このプロジェクトは、裏取りできた知見を溜める LLM Wiki を使う{scope}。"
ON_PC = "この PC では、どのフォルダの作業でも、裏取りできた知見を溜める LLM Wiki を使う。プロジェクトに LLM Wiki の案内が別にあれば、そちらに従う。`state: off` が返ったフォルダでは、何も言わずに、この wiki を使わないで続ける。"
HOW_TO_WRITE = "書いてよいかを人に聞くかは、人の設定で決まっていて、スキルの返事に出る。中身で迷ったら、黙ってやめず、スキルの決まりのとおりに人に聞く。"


def _guides(where: str) -> dict[str, str]:
    """AI への短い案内。Claude Code では、名前に `llm-wiki:` を付けずに書くと、同じ名前の自分用のスキルを指す。"""
    copilot = GUIDE.format(where=where, write=HOW_TO_WRITE, prefix="")
    return {CLAUDE_GUIDE: GUIDE.format(where=where, write=HOW_TO_WRITE, prefix="llm-wiki:"), COPILOT_GUIDE: f'---\napplyTo: "**"\n---\n{copilot}'}


def _folder_fits(rule: object) -> bool:
    return isinstance(rule, dict) and isinstance(rule.get("path"), str) and bool(rule["path"]) and isinstance(rule.get("wiki") or "", str) and rule.get("write") in (None, "", *WRITES) \
        and isinstance(rule.get("off") or False, bool)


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
    fits = isinstance(data, dict) and all(isinstance(data.get(k) or "", str) for k in ("user", "email", "submit", "wiki", "write")) and isinstance(data.get("wikis") or [], list) \
        and data.get("write") in (None, "", *WRITES) and isinstance(data.get("everywhere") or False, bool) \
        and isinstance(data.get("folders") or [], list) and all(map(_folder_fits, data.get("folders") or []))
    return "" if fits and all(isinstance(u, str) for u in data.get("wikis") or []) else f"{path} の形が違う"


# ---------------------------------------------------------------------------
# 人ごとの設定
# ---------------------------------------------------------------------------

def person_file() -> Path:
    return home() / PERSON_FILE


def person_backup() -> Path:
    return home() / f"{PERSON_FILE}.bak"


def _alone(dry_run: bool = False) -> ContextManager[None]:
    """人ごとの設定を、読んで直して書く間、ほかの画面やコマンドを待たせる。重ねては取れない。"""
    return nullcontext() if dry_run else file_lock(home() / ".llm-wiki" / "settings.lock", 20)


def load_person(repair: bool = False) -> dict:
    """セットアップが済んでいなければ空。repair なら、壊れているときも空(作り直すとき)。"""
    problem = broken(person_file())
    if problem and not repair:
        raise WikiError(f"{problem}。このファイルを直すか、人に頼んで、人ごとのセットアップ(設定の画面か `setup-user`)をやり直す")
    return {} if problem else read_json(person_file()) or {}


def registered(person: dict, url: str) -> str | None:
    """その人が使うと決めた wiki なら、その人が登録した URL。"""
    return next((known for known in person.get("wikis") or [] if wiki_key(known) == wiki_key(url)), None)


def set_up_person(user: str, url: str, submit: str, email: str = "", default: bool = False, dry_run: bool = False) -> dict:
    """url と submit が空なら、今のまま。wikis の先頭が、プロジェクトの設定が無い所で使う wiki(既定)。"""
    url = check_url(url, trusted=True) if url else ""
    if not USER_RE.match(user):
        raise WikiError(f"GitHub のユーザー名として使えない: {user}")
    if submit and submit not in SUBMITS:
        raise WikiError(f"出すときは {' か '.join(SUBMITS)}")
    if email and not re.match(r"^[^\s@<>]+@users\.noreply\.github\.com$", email):
        raise WikiError("メールアドレスは、GitHub の noreply の形(<番号>+<ユーザー名>@users.noreply.github.com)だけを使える")
    with _alone(dry_run):
        person = load_person(repair=True)
        wikis = person.get("wikis") or []
        if url:
            # 書き先が黙って替わらないように、既定を替えるのは、頼まれたときだけ
            place = 0 if default else next((i for i, u in enumerate(wikis) if wiki_key(u) == wiki_key(url)), len(wikis))
            wikis = [u for u in wikis if wiki_key(u) != wiki_key(url)]
            wikis.insert(place, url)
        # 別の名前に変えるときに、前の人のアドレスを引き継がない
        kept = person.get("email") if (person.get("user") or "").lower() == user.lower() else ""
        person.update({"user": user, "email": email or kept or f"{user}@users.noreply.github.com", "submit": submit or person.get("submit") or "auto", "wikis": wikis})
        lost = broken(person_file())
        there = {str(path): _hash(text) for path, text in person_guides().items() if _text(path) == text} if lost else {}
        if there:  # 設定を作り直しても、PC 全体の案内が残っていれば、AI は使い続ける。設定もそれに合わせる
            person.update({"everywhere": True, "guides": there})
        if not dry_run:
            if lost:
                patiently(lambda: os.replace(person_file(), person_backup()))
            write_json(person_file(), person)
            if url and (repo := Repo(url)).state().get("left"):
                repo.update_state(left=False)  # 外した印(manage.remove が付ける)
        return person


def named_wiki(person: dict, name: str) -> str:
    """登録した wiki を、URL か、リポジトリの名前で選ぶ。"""
    wikis = person.get("wikis") or []
    found = [u for u in wikis if name and (wiki_key(u) == wiki_key(name) or wiki_key(u).rsplit("/", 1)[-1].lower() == name.lower())]
    if len(found) != 1:
        raise WikiError(f"--wiki には、登録した wiki の URL か名前を 1 つ書く。登録してあるのは {'、'.join(wikis) or 'まだ無い'}", state="errors")
    return found[0]


# ---------------------------------------------------------------------------
# 書き方・PC 全体・フォルダごとの設定
# ---------------------------------------------------------------------------

def _same(path: str | Path) -> str:
    """比べるための、フォルダの場所。"""
    return os.path.normcase(os.path.realpath(os.path.expanduser(str(path))))


def same_folder(one: str, other: str) -> bool:
    return _same(one) == _same(other)


def _main_folder(start: Path) -> tuple[str, str] | None:
    """git の別の作業ツリーの中なら、その作業ツリーのルートと、本体のリポジトリで start に当たる場所。"""
    here = Path(os.path.realpath(start))
    root = next((f for f in (here, *here.parents) if (f / ".git").exists()), None)
    if root is None or not (root / ".git").is_file():
        return None
    try:
        own = Path(os.path.normpath(root / (root / ".git").read_text(encoding="utf-8").partition("gitdir:")[2].strip()))
        common = Path(os.path.normpath(own / (own / "commondir").read_text(encoding="utf-8").strip()))
    except (OSError, ValueError):  # サブモジュールなど
        return None
    return str(root), str((common.parent if common.name == ".git" else common) / here.relative_to(root))


def folder_rule(person: dict, start: Path) -> dict:
    """このフォルダに当てはまる、人ごとの設定。どれも、それを決めてある、いちばん深いフォルダのもの。無ければ空。

    off(使わない)は、その下のフォルダで wiki か書き方を決めるか、使うと決める(false)と、そこから下では効かない。
    """
    def inside(place: str, folder: str) -> bool:
        return place == folder or place.startswith(folder.rstrip(os.sep) + os.sep)
    rules = sorted(((_same(r["path"]), r) for r in person.get("folders") or []), key=lambda it: -len(it[0]))
    here, main = _same(start), _main_folder(start) if rules else None
    fits = [it for it in rules if inside(here, it[0])]
    if main:  # 作業ツリーそのものに決めた設定、本体のフォルダの設定、作業ツリーを置いた所の設定の順
        tree, there = _same(main[0]), _same(main[1])
        own = [it for it in fits if inside(it[0], tree)]
        fits = [*own, *(it for it in rules if inside(there, it[0]) and it not in own), *(it for it in fits if it not in own)]
    if not fits:
        return {}
    off = next((bool(r.get("off")) for _, r in fits if isinstance(r.get("off"), bool) or r.get("wiki") or r.get("write")), False)
    return {**{k: v for k in ("wiki", "write") if (v := next((r[k] for _, r in fits if r.get(k)), ""))}, "off": off, "path": fits[0][1]["path"]}


def folders_shown(person: dict) -> list[dict]:
    """見せるための、フォルダごとの設定。above は、書いていない項目に、上のフォルダから効くもの。used は、上のフォルダの設定も合わせて、wiki を使うか。"""
    return [{**r, "used": not folder_rule(person, Path(r["path"])).get("off"), "above": {k: v for k, v in folder_rule({"folders": [f for f in person["folders"] if not same_folder(f["path"], r["path"])]}, Path(r["path"])).items() if k in ("wiki", "write")}}
            for r in person["folders"]]


def person_guides() -> dict[Path, str]:
    """PC 全体で使うときに置く、AI への短い案内。"""
    def place(variable: str, name: str) -> Path:
        given = None if os.environ.get("LLM_WIKI_HOME") else os.environ.get(variable)  # 置き場所を替えて動かすときは、ふだんの設定に触らない
        return Path(given) if given else home() / name
    claude, copilot = _guides(ON_PC).values()
    return {place("CLAUDE_CONFIG_DIR", ".claude") / "rules" / "llm-wiki.md": claude, place("COPILOT_HOME", ".copilot") / "instructions" / "llm-wiki.instructions.md": copilot}


def old_guides(person: dict) -> list[str]:
    """置いたときのままで、今の版の文と違う案内。人が直したものは入れない。"""
    placed = person.get("guides")
    if not person.get("everywhere") or not isinstance(placed, dict):
        return []
    return [str(path) for path, text in person_guides().items() if (there := _text(path)) is not None and there != text and placed.get(str(path)) == _hash(there)]


def settings_of(person: dict) -> dict:
    """人が選ぶ設定(設定画面とコマンドの両方で使う形)。"""
    return {"write": person.get("write") or "", "submit": person.get("submit") or "auto", "everywhere": bool(person.get("everywhere")), "wikis": list(person.get("wikis") or []),
            "folders": [{"path": r["path"], "wiki": r.get("wiki") or "", "write": r.get("write") or "", "off": r.get("off")} for r in person.get("folders") or []]}


def settings_mark(person: dict) -> str:
    """見せたときから、ほかの所で変わっていないかを見る印。"""
    return hashlib.sha256(json.dumps(settings_of(person), sort_keys=True).encode("utf-8", "replace")).hexdigest()[:16]


def checked_settings(person: dict, wanted: dict) -> dict:
    """変えたい所だけを受け取り、確かめて、全部がそろった形で返す。wikis は、並べ替え(先頭が既定)だけができる。"""
    now = settings_of(person)
    if not isinstance(wanted, dict) or wanted.keys() - now.keys():
        raise WikiError(f"変えられる設定は {'・'.join(now)}", state="errors")
    new = {**now, **wanted}
    if new["write"] not in ("", *WRITES) or new["submit"] not in SUBMITS or not isinstance(new["everywhere"], bool):
        raise WikiError(f"write は {'・'.join(WRITES)}(決めないなら空)、submit は {'・'.join(SUBMITS)}、everywhere は true か false", state="errors")
    if not isinstance(new["wikis"], list) or sorted(map(str, new["wikis"])) != sorted(now["wikis"]):
        raise WikiError("wiki を足すのは setup-user で行う(ここでは、並べ替えだけができる)", state="errors")
    if not isinstance(new["folders"], list) or len(new["folders"]) > FOLDERS_MAX:
        raise WikiError(f"folders は {FOLDERS_MAX} 個までの一覧", state="errors")
    folders, seen = [], set()
    for rule in new["folders"]:
        if not _folder_fits(rule) or not rule["path"].isprintable():
            raise WikiError("フォルダの設定は、path(場所)と、wiki・write・off の組で書く", state="errors")
        path = os.path.expanduser(rule["path"].strip())
        if not os.path.isabs(path):
            raise WikiError(f"フォルダの場所は、絶対パスで書く: {rule['path'][:200]}", state="errors")
        path = os.path.normpath(path)
        if _same(path) in seen:
            raise WikiError(f"同じフォルダが 2 つある: {path}", state="errors")
        seen.add(_same(path))
        url = registered(person, rule["wiki"]) if rule.get("wiki") else ""
        if url is None:
            raise WikiError(f"登録していない wiki は選べない(先に setup-user で登録する): {rule['wiki'][:200]}", state="errors")
        folders.append({"path": path, "wiki": url, "write": rule.get("write") or "", "off": rule.get("off")})
    return {**new, "folders": folders}


def _hash(text: str | None) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def _aside(path: Path) -> Path:
    """人が書いたファイルを、消さずによけておく場所。"""
    return next(p for n in range(1, 1000) if not (p := path.with_name(f"{path.name}.bak{n if n > 1 else ''}")).exists())


def _without(person: dict, url: str) -> dict:
    """wiki を外した後の設定。その wiki を使うことになっていたフォルダは、いつもの wiki に書き始めないように、「使わない」にする。"""
    def uses(rule: dict) -> bool:
        return wiki_key(folder_rule(person, Path(rule["path"])).get("wiki") or "") == wiki_key(url)
    folders = [{k: v for k, v in {**r, "off": True}.items() if k != "wiki" or wiki_key(v) != wiki_key(url)} if uses(r) else r for r in person.get("folders") or []]
    return {**person, "wikis": [u for u in person.get("wikis") or [] if wiki_key(u) != wiki_key(url)], "folders": folders}


def save_settings(wanted: dict, mark: str = "", dry_run: bool = False, without: str = "") -> tuple[dict, list[str], list[str]]:
    """設定を書き、PC 全体の案内を置くか片付ける。返すのは、新しい設定と、何がどう変わるかと、人が書いた案内をどう扱うか。

    without は、外す wiki。使う wiki が無くなるなら、案内だけを毎回読ませないように、PC 全体で使うのもやめる。
    """
    with _alone(dry_run):
        person = load_person()
        if not person.get("user"):
            raise WikiError("この PC では、まだ wiki を使う設定をしていない。先に setup-user を行う", state="not_set_up")
        if mark and mark != settings_mark(person):
            raise WikiError("見せたときから、設定がほかの所で変わっている。今の設定を読み直す", state="conflict")
        old = settings_of(person)
        if without:
            person = _without(person, without)
            wanted = wanted if person["wikis"] else {**wanted, "everywhere": False}
        new = checked_settings(person, wanted)
        changed = [f"{k}: {json.dumps(old[k], ensure_ascii=False)} → {json.dumps(new[k], ensure_ascii=False)}" for k in new if old[k] != new[k]]
        placed = dict(person.get("guides") or {}) if isinstance(person.get("guides"), dict) else {}  # 置いた案内と、その中身。これと違えば、人が書いたもの
        put, away, kept = (_place if new["everywhere"] else _clear)(placed, old["everywhere"], changed)
        if dry_run:
            return new, changed, kept
        for path in away:  # 消せなければ、設定も変えない(もう一度選べば、やり直せる)
            remove_file(path)
        folders = [{k: v for k, v in rule.items() if v or v is False} for rule in new["folders"]]
        ready = {**{k: v for k, v in person.items() if k != "guides"}, **new, "folders": folders}
        if not ready["write"]:  # 決めていないなら、項目ごと書かない
            del ready["write"]
        if put:  # 置けたものだけを、置いたことにする(途中で止まっても、次に変えたときに置き直せる)
            write_json(person_file(), {**ready, "guides": person.get("guides") or {}})
        for path, text, aside in put:
            if aside:
                patiently(lambda path=path, aside=aside: os.replace(path, aside))
            write_text(path, text)
        write_json(person_file(), {**ready, **({"guides": placed} if placed else {})})
        return new, changed, kept


Todo = tuple[list[tuple[Path, str, "Path | None"]], list[Path], list[str]]  # 置く案内(と、よける先)、消す案内、人が書いた案内の扱い


def _place(placed: dict, already: bool, changed: list[str]) -> Todo:
    put, kept = [], []
    for path, text in person_guides().items():
        there, name = _text(path), str(path)
        ours = not path.exists() or there is not None and (there == text or placed.get(name) == _hash(there))
        if already and not ours and name in placed:  # 置いた後に、人が直した
            continue
        aside = None if ours else _aside(path)
        put.append((path, text, aside))
        placed[name] = _hash(text)
        if there != text:
            changed.append(f"{path}: {'書き直す' if path.exists() else '新しく置く'}(どのフォルダでも、AI が自分から wiki を使うようになる)")
        if aside:
            kept.append(f"{path} には、ほかの中身があったので、{aside.name} に名前を変えて残す")
    return put, [], kept


def _clear(placed: dict, before: bool, changed: list[str]) -> Todo:
    """置いた案内を、全部片付ける。置き場所は環境変数で変わるので、今の置き場所だけでなく、覚えてある所も見る。"""
    away, kept = [], []
    now = {str(path): text for path, text in person_guides().items()}
    for name in dict.fromkeys([*now, *placed]):
        path = Path(name)
        there = _text(path)
        if path.exists() and there is not None and (there == now.get(name) or placed.get(name) == _hash(there)):
            away.append(path)
            changed.append(f"{path}: 消す")
        elif path.exists() and (before or name in placed):
            kept.append(f"{path} は、手で直してあるので残す。AI が wiki を使い続けるので、要らなければ人が消す")
        placed.pop(name, None)
    return [], away, kept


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


def project_root(start: Path) -> str:
    """設定の画面に初めから入れておく、プロジェクトのフォルダ。git のルートか、もう設定のあるフォルダ。それらしい所でなければ空。"""
    with suppress(OSError):
        here = start.resolve()
        found = _project_folder(here) or next((f for f in (here, *here.parents) if (f / ".git").exists()), None)
        if found and found != home().resolve() and not PLUGIN_ROOT.is_relative_to(found):
            return str(found)
    return ""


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


def project_in(folder: Path) -> tuple[dict, str]:
    """このフォルダに置いてあるプロジェクトの設定と、使えない理由。"""
    if folder.resolve() == home().resolve():  # 同じ名前の、人ごとの設定と案内を上書きしてしまう
        raise WikiError("ホームのフォルダは、プロジェクトにできない。どのフォルダでも使うなら、「AI が自分から使う所」を PC 全体にする", state="errors")
    problem = _unusable(folder / PROJECT_FILE)
    return ({} if problem else read_json(folder / PROJECT_FILE) or {}), problem


def set_up_project(folder: Path, url: str, scope: str, scopes: list[str], write: str | None = None, dry_run: bool = False) -> list[str]:
    """プロジェクトに置く 3 つのファイルを書く。返すのは、書いた(書く)ファイルと、どう変わるか。scope が空なら、common だけを使う。write は、None なら今のまま、空なら人ごとの設定に従う。"""
    before, problem = project_in(folder)
    url = check_url(url, trusted=True)
    if scope and scope not in scopes:
        raise WikiError(f"scope「{scope}」は wiki に無い(今あるのは {', '.join(scopes)})。新しく要るなら、先に add-scope で足す")
    project = {**{k: v for k, v in before.items() if k != "scope" and (k != "write" or write is None)}, "wiki": url, **({"scope": scope} if scope else {}), **({"write": write} if write else {})}
    files = {
        PROJECT_FILE: json.dumps(project, ensure_ascii=False, indent=2) + "\n",
        **_guides(IN_PROJECT.format(scope=f"(scope: `{scope}`)" if scope else "")),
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
            how = f"今の中身は使えないので、作り直す({problem})" if problem else "wiki・scope・書き方だけを書き換える(ほかの項目は残す)"
            if isinstance(old := before.get("wiki"), str) and old and wiki_key(old) != wiki_key(url):
                how += f"。使う wiki が {reveal(old)} から {url} に替わる"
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
