"""wiki を使い始める・足す・プロジェクトで使う・管理する操作。コマンド(wiki_admin.py)と、設定の画面(settings.py の handle)が、同じものを使う。"""
from __future__ import annotations

import os
import secrets
import time
from pathlib import Path

from . import custom, setup
from .common import BUNDLE, COMMON, INDEX, PAGE_REPO_DIR, WikiError, format_time, load_config, now, one_line, one_plain_line, reveal
from .publish import NOT_FETCHED, RETRY_SECONDS, Outbox, layers_of, publish, read_view, refresh, refresh_view, settle, switched, why_returned
from .repo import Busy, Repo, Tree, check_url, run_git, ssh_env, wiki_key

HOME_PAGE = f"{BUNDLE}/{INDEX}"
MAX_DESCRIPTION = 200


# ---------------------------------------------------------------------------
# つなぐ・読む
# ---------------------------------------------------------------------------

class Unreachable(WikiError):
    """wiki のリポジトリにつながらない。"""


def reach(url: str) -> bool:
    """つながるかを確かめ、空のリポジトリなら True。"""
    done = run_git(["ls-remote", "--", url, "HEAD", "refs/heads/*"], env=ssh_env(url), timeout=30, check=False)
    if done.code:
        ssh_env.cache_clear()  # 動き続けるサーバーでも、その人が git の設定を直せば、次は通るように
        raise Unreachable(f"{url} につながらない。URL が合っているかと、読む権限があるかを確かめる。GitHub なら、端末で `gh auth login` と `gh auth setup-git` を動かす。設定はまだ書いていない\n\ngit の返事: {' '.join(done.error().split())[-300:]}")
    return not done.text()


def open_latest(repo: Repo, person: dict, notes: list[str], send: bool = True) -> Tree:
    """最新を取り込む。notes には、ついでに送り直した書き込みがどうなったかを足す。send でなければ、送り直さず、少しの間は wiki.py からも出させない。"""
    repo.ensure_clone()
    with repo.lock():  # ほかの AI が書いていれば、終わるのを待つ。手元の古い分だけを見て「無い」と答えない
        repo.update_state(retry_after=0)  # つながらなかった直後でも、もう一度つなぐ
        notes += refresh(repo, load_config(), now(), send=send and setup.registered(person, repo.url) is not None, latest=True)
        waiting = not send and any(not c.get("held") for c in Outbox(repo).load())
        if waiting:  # 人に見せている間に、wiki.py のついでに、取り消すはずの書き込みを出してしまわない
            repo.update_state(retry_after=time.time() + RETRY_SECONDS)
        if repo.unsure() and not repo.tip():  # 公開済みかどうかが分からないまま、「無い」「公開していない」と答えない
            raise WikiError(NOT_FETCHED + ("\n\nまだ公開していない書き込みがある。それを消したいなら、先に `wiki.py` の `status` で番号を見て、`discard <番号>` で取り消す(`search` や `show` を使うと、公開されることがある)" if waiting else ""), state="git_error")
        return Tree(repo, repo.view())


def peek(repo: Repo) -> tuple[Tree, str]:
    """画面に見せるために、最新を取り込むだけ。書き込みは送り出さない。返すのは、木と、最新を取り込めなかった理由(手元の分で答える)。"""
    repo.ensure_clone()
    try:
        with repo.lock(timeout=20):
            problem = repo.sync(shared=False)
            refresh_view(repo, load_config(), now())
    except Busy:
        problem = "ほかの AI が、この wiki に書いている"
    if problem:
        ssh_env.cache_clear()
    if repo.unsure() and not repo.tip():
        raise Unreachable(NOT_FETCHED, state="git_error")
    return read_view(repo)[0], one_line(problem.splitlines()[-1]) if problem else ""


def started(tree: Tree) -> Tree:
    """scope を選ぶのも足すのも、最初の中身(init-wiki)の後にする。"""
    if HOME_PAGE not in tree:
        raise WikiError("wiki のリポジトリに、最初の中身がまだ無い。先に init-wiki で入れる", state="not_set_up")
    return tree


def scopes(repo: Repo, tree: Tree) -> list[str]:
    """今ある scope。足したのをまだ公開していなくて、今の wiki に重ねて読めないものも。"""
    return sorted({*tree.scopes(), *(p.split("/")[1] for p in read_view(repo)[1] if p.endswith("/.gitkeep"))})


def unsent(repo: Repo, path: str) -> str:
    tip = repo.tip()
    return "" if tip and path in Tree(repo, tip) else "。ただし、まだ公開できていない。この PC に残してあり、次に wiki を使うときに、自動でもう一度出す"


# ---------------------------------------------------------------------------
# wiki を変える
# ---------------------------------------------------------------------------

def publish_own(repo: Repo, person: dict, notes: list[str], *ops: dict, done: str = "公開した") -> str:
    if not person.get("user") or setup.registered(person, repo.url) is None:
        raise WikiError("先に setup-user で、この wiki を登録する")
    moment = now()
    change = {"id": f"{moment:%Y%m%d%H%M%S}-admin{secrets.token_hex(3)}", "by": "llm-wiki/wiki_admin", "user": person["user"], "email": person["email"], "at": format_time(moment), "evidence": [], "ops": list(ops)}
    result = publish(repo, load_config(), moment, own=change)
    settle(notes, result)
    others = "".join(f"\n- {n}" for n in result.notes(skip=change["id"]))  # できなかったときも、ほかの書き込みがどうなったかは伝える
    for _, outcome, problems in result.returned:
        raise WikiError(f"できなかった: {why_returned(outcome, problems)}{others}")
    for refused, reason in result.refused:
        if refused is change:
            raise WikiError(f"サーバーが受け取らなかった: {reason}{others}")
    if not result.has(change):
        later = "まだ消せていない(公開されたまま)。後で自動では消えないので、出せるようになったら、もう一度 `purge` を行う(もう消えていることもある。ページなら「無い」と出る)" if ops[0]["op"] == "purge" else \
            "まだ公開できていない。この PC に残してあり、次に wiki を使うときに、自動でもう一度出す"
        raise WikiError(f"{later}。理由: {result.pending}{others}")
    return "\n".join([f"{done}({repo.url})", *(n for c, o in result.published if c["id"] == change["id"] for n in o.notes)]) + others


def first_files() -> dict[str, str]:
    """ページのリポジトリの、最初の中身。"""
    return {p.relative_to(PAGE_REPO_DIR).as_posix(): p.read_text(encoding="utf-8") for p in sorted(PAGE_REPO_DIR.rglob("*")) if p.is_file()}


def init(repo: Repo, tree: Tree, person: dict, notes: list[str]) -> str:
    if HOME_PAGE in tree:
        return "最初の中身は、もうある" + unsent(repo, HOME_PAGE)
    return publish_own(repo, person, notes, {"op": "init", "path": BUNDLE, "files": first_files()})


def scope_there(repo: Repo, tree: Tree, name: str) -> str:
    """名前を確かめ、もうある scope なら、その知らせ。"""
    setup.check_scope_name(name, load_config()["max_name_length"])
    path = f"{BUNDLE}/{name}/.gitkeep"
    return f"scope {name} は、もうある" + unsent(repo, path) if path in (*started(tree).paths(), *read_view(repo)[1]) else ""


def add_scope(repo: Repo, tree: Tree, person: dict, notes: list[str], name: str, description: str) -> str:
    there = scope_there(repo, tree, name)
    if there:
        return there
    return publish_own(repo, person, notes, {"op": "scope", "path": f"{BUNDLE}/{name}/.gitkeep", "name": name, "description": " ".join(description.split()), "needs": layers_of(tree).get(HOME_PAGE, [])})


# ---------------------------------------------------------------------------
# この PC の設定
# ---------------------------------------------------------------------------

def identity(person: dict, user: str = "", email: str = "") -> tuple[str, str]:
    """履歴に残す名前と noreply のアドレス。渡されなければ `gh` から読み、それも無ければ、今の設定のまま。"""
    guess = {} if user and email else setup.guess_user()
    user = user or guess.get("user") or person.get("user") or ""
    return user, email or (guess.get("email") if guess.get("user") == user else "") or ""


def added(before: list[str], after: list[str]) -> list[str]:
    return [u for u in after if wiki_key(u) not in map(wiki_key, before)]


def register(url: str, user: str = "") -> dict:
    """wiki を使えるようにする。つながらなければ、何も書かない。返すのは、登録した URL と、空かどうかと、ためてあった書き込みがどうなるか。"""
    url, person = check_url(url, trusted=True), setup.load_person(repair=True)
    user, email = user.strip(), ""
    if not user and person.get("user"):  # 足すだけのときに、履歴に残る名前を黙って替えない
        user = person["user"]
    else:
        user, email = identity(person, user)
    if not user:
        raise WikiError("GitHub のユーザー名が分かりません。名前の欄に書いてください", state="no_user")
    empty, before = reach(url), person.get("wikis") or []

    def write(dry_run: bool = False) -> dict:
        return setup.set_up_person(user, url, "", email, dry_run=dry_run)
    after = write(dry_run=True)
    told = switched(after["wikis"], added(before, after["wikis"]), after["submit"] == "manual", write)
    return {"wiki": url, "empty": empty, "told": told}


def known(person: dict, url: object) -> Repo:
    """画面から指された wiki。登録してあるものだけを扱う。"""
    mine = setup.registered(person, url) if isinstance(url, str) and url else None
    if mine is None:
        raise WikiError("登録していない wiki です。先に、この画面で足してください", state="errors")
    return Repo(mine)


def state_of(repo: Repo) -> dict:
    """画面に見せる、1 つの wiki の様子。words は、AI が指示として読む、この wiki だけの文章の全部。waiting は、最初の中身か scope を、まだ公開できていないか。"""
    tree, problem = peek(repo)
    if HOME_PAGE not in tree:
        return {"wiki": repo.url, "started": False, "scopes": [], "words": "", "mark": "", "accepted": True, "waiting": False, "problem": problem}
    words = custom.words_in(tree, load_config())
    there, main = scopes(repo, tree), Tree(repo, repo.tip())
    return {"wiki": repo.url, "started": True, "scopes": there, "waiting": HOME_PAGE not in main or not set(there) <= set(main.scopes()), "words": reveal(words), "mark": custom.mark(words), "accepted": custom.accepted(setup.load_person(), repo.url, words), "problem": problem}


def accept(repo: Repo, mark: str) -> None:
    """人が画面で全文を見て認めた版を残す。見せたときから変わっていれば、認めない。"""
    words = custom.words_in(peek(repo)[0], load_config())
    if not words or custom.mark(words) != mark:
        raise WikiError("見せたときから、決まりが変わっています。もう一度、中身を見てください", state="conflict")
    setup.accept_words(repo.url, mark)


def project(folder: object, person: dict, wanted: dict | None = None, yes: bool = False) -> dict:
    """プロジェクトの設定の、今の様子。wanted(wiki・scope・write)を渡すと、何が変わるかを答え、yes なら書く。"""
    path = Path(os.path.expanduser(folder.strip().strip('"'))) if isinstance(folder, str) and folder.strip() else None
    if path is None or not path.is_absolute() or not one_plain_line(folder):
        raise WikiError("プロジェクトのフォルダを、絶対パスで書いてください", state="errors")
    if not path.is_dir():
        raise WikiError(f"フォルダがありません: {path}", state="errors")
    path = path.resolve()
    now_there, problem = setup.project_in(path)
    out = {"folder": str(path), "exists": bool(now_there), "problem": problem, "notes": setup.placement(path), "changed": [],
           **{k: v if isinstance(v := now_there.get(k), str) else "" for k in ("wiki", "scope", "write")}}
    mine = setup.registered(person, out["wiki"]) if out["wiki"] else None
    out.update(wiki=mine or out["wiki"], foreign=bool(out["wiki"] and not mine))  # foreign なら、画面は、選び直すまで書かせない
    if wanted is None:
        return out
    repo, scope, write = known(person, wanted.get("wiki")), wanted.get("scope") or "", wanted.get("write") or ""
    if not isinstance(scope, str) or write not in ("", *setup.WRITES):
        raise WikiError("プロジェクトの設定は、wiki・scope・write の組で書く", state="errors")
    tree = read_view(repo)[0] if repo.exists() else None
    if tree is None or HOME_PAGE not in tree or scope and scope not in scopes(repo, tree):  # 画面に出した後で、足されていることがある
        tree = started(peek(repo)[0])
    there = scopes(repo, tree)
    out["changed"] = setup.set_up_project(path, repo.url, "" if scope == COMMON else scope, there, write, dry_run=not yes)
    return {**out, "exists": out["exists"] or yes, "foreign": out["foreign"] and not yes, "wiki": repo.url, "scope": scope, "write": write}
