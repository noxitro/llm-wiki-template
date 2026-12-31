"""wiki を使い始める・足す・プロジェクトで使う・管理する操作。コマンド(wiki_admin.py)と、設定の画面(settings.py の handle)が、同じものを使う。"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, suppress
from pathlib import Path

from . import custom, news, pages, setup
from .check import WHY_MAX, check_local, check_text
from .common import BUNDLE, COMMON, CONFIRM_BY, HIDDEN_RE, HOME_PAGE, PAGE_REPO_DIR, WIKI_CONFIG, WikiError, format_time, load_config, now, one_line, one_plain_line, plugin_version, short, some_of
from .publish import NOT_FETCHED, RACE_RE, RETRY_SECONDS, STOPPED, Outbox, canceled, catch_up, drafts_lock, layers_of, names_of, plugin_line, publish, read_view, refresh, refresh_view, settle, switched, why_returned
from .repo import EMPTIED, HALTED, REWRITTEN, RULES_BRANCH, Busy, GitError, Repo, Tree, Unreadable, check_url, head_of, head_tip, is_page, left_urls, open_to_all, run_git, ssh_env, wiki_key
from .save import waiting_drafts

MAX_DESCRIPTION = 200
# 画面に並べるページの数
SHOWN = 10


# ---------------------------------------------------------------------------
# つなぐ・読む
# ---------------------------------------------------------------------------

class Unreachable(WikiError):
    """wiki のリポジトリにつながらない。"""


def reach(url: str, timeout: float = 30) -> tuple[bool, str]:
    """つながるかを確かめる。返すのは、空のリポジトリかと、既定ブランチの先端。"""
    done = run_git(["ls-remote", "--", url, "HEAD", "refs/heads/*"], env=ssh_env(url), timeout=timeout, check=False)
    if done.code:
        ssh_env.cache_clear()  # 動き続けるサーバーでも、その人が git の設定を直せば、次は通るように
        raise Unreachable(f"{url} につながらない。URL が合っているかと、読む権限があるかを確かめる。GitHub なら、端末で `gh auth login` と `gh auth setup-git` を動かす。設定はまだ書いていない\n\ngit の返事: {' '.join((done.error() or done.why()).split())[-300:]}")
    return all(ln.endswith(f"\trefs/heads/{RULES_BRANCH}") for ln in done.text().splitlines()), head_tip(done.text())  # 決まりだけがあっても、ページはまだ無い


def open_latest(repo: Repo, person: dict, notes: list[str], send: bool = True) -> Tree:
    """最新を取り込む。notes には、ついでに送り直した書き込みがどうなったかを足す。send でなければ、送り直さず、少しの間は wiki.py からも出させない。"""
    repo.ensure_clone()
    with repo.lock():  # ほかの AI が書いていれば、終わるのを待つ。手元の古い分だけを見て「無い」と答えない
        repo.update_state(retry_after=0)  # つながらなかった直後でも、もう一度つなぐ
        notes += [*refresh(repo, load_config(), now(), send=send and setup.registered(person, repo.url) is not None, latest=True), *news.waiting(repo)]
        waiting = not send and any(not c.get("held") for c in Outbox(repo).load())
        if waiting:  # 人に見せている間に、wiki.py のついでに、取り消すはずの書き込みを出してしまわない
            repo.update_state(retry_after=time.time() + RETRY_SECONDS)
        if repo.rewritten():
            if not send:  # 消すのは、取り込み直せるようになってから。途中まで取り消さない
                raise WikiError(HALTED, state="rewritten")
            notes.append(f"注意: {HALTED}")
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


def closed(tree: Tree) -> dict[str, dict[str, str]]:
    """使わないことにした scope と、その日・人・理由。"""
    return pages.closed_scopes(tree.read(HOME_PAGE) or "")


def refuse_closed(tree: Tree, scope: str, there: dict, url: str) -> None:
    """使わないことにした scope を、プロジェクトに新しく選ばせない(選んでも、ページを置けない)。前からそうなっているプロジェクトの、ほかの設定を変えるのは止めない。"""
    shut = closed(tree).get(scope)
    if shut and not (there.get("scope") == scope and isinstance(there.get("wiki"), str) and wiki_key(there["wiki"]) == wiki_key(url)):
        raise WikiError(f"scope「{scope}」は、使わないことにしてある({shut['closed_at'][:10]}、{shut['closed_user']} が決めた。理由: {shut['closed_why']})ので、選べない。また使うなら、先に `wiki_admin.py open-scope {scope}` で開ける。使わないなら、ほかの scope を選ぶ", state="errors")


def _canceling(repo: Repo, path: str, mark: tuple[str, str] | None = None) -> str:
    """その操作(mark は、閉じるか開ける操作と、その scope)が、取り消しを頼まれて、つながるのを待っているなら、その知らせ。"""
    asked = any(canceled(c) and any(op["path"] == path and mark in (None, (op["op"], op.get("name"))) for op in c["ops"]) for c in Outbox(repo).load())
    return f"。ただし、取り消しを頼まれている。{STOPPED}。要るなら、つながるようになってから、もう一度行う" if asked else ""


def unsent(repo: Repo, path: str) -> str:
    tip = repo.tip()
    if tip and path in Tree(repo, tip):
        return ""
    return _canceling(repo, path) or "。ただし、まだ公開できていない。この PC に残してあり、次に wiki を使うときに、自動でもう一度出す"


# ---------------------------------------------------------------------------
# wiki を変える
# ---------------------------------------------------------------------------

def publish_own(repo: Repo, person: dict, notes: list[str], *ops: dict, done: str = "公開した") -> str:
    if not person.get("user") or setup.registered(person, repo.url) is None:
        raise WikiError("先に setup-user で、この wiki を登録する")
    if repo.rewritten():
        raise WikiError(HALTED, state="rewritten")
    moment = now()
    change = {"id": f"{moment:%Y%m%d%H%M%S}-admin{secrets.token_hex(3)}", "by": "llm-wiki/wiki_admin", "plugin": plugin_version(), "user": person["user"], "email": person["email"], "at": format_time(moment), "evidence": [], "ops": list(ops)}
    result = publish(repo, load_config(), moment, own=change)
    settle(notes, result)
    notes += [n for n in news.waiting(repo) if n not in notes]
    others = "".join(f"\n- {n}" for n in result.troubles(skip=change["id"]))  # できなかったときも、ほかの書き込みがどうなったかは伝える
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


def init(repo: Repo, tree: Tree, person: dict, notes: list[str], confirm_by: str) -> str:
    """最初の中身を公開し、その後で、人が選んだ確定の条件を書く(決まりのブランチを先に作ると、空だったリポジトリの既定ブランチになってしまう)。

    確定の条件がもうあれば、ここからは変えない。ほかの人が決めた条件を、使い始めた人が知らずに替えてしまうため。
    """
    if confirm_by not in CONFIRM_BY:
        raise WikiError(f"確定の条件を選ぶ({' か '.join(CONFIRM_BY)})", state="errors")
    if HOME_PAGE in tree:
        done, left = "最初の中身は、もうある", unsent(repo, HOME_PAGE)
        if left:
            raise WikiError(f"{done}{left}。確定の条件は、公開できた後に、もう一度選ぶ")
    else:
        try:
            done = publish_own(repo, person, notes, {"op": "init", "path": BUNDLE, "files": first_files()})
        except WikiError as e:
            raise WikiError(f"{e}\n確定の条件は、まだ書いていない。最初の中身を公開できた後に、もう一度選ぶ", state=e.state) from e
    try:
        return f"{done}\n{_first_condition(repo, person, confirm_by)}"
    except WikiError as e:
        raise WikiError(f"{done}\n{e}", state=e.state) from e


def _first_condition(repo: Repo, person: dict, confirm_by: str) -> str:
    """確定の条件を、まだ無いときだけ書く。"""
    for left in (2, 1, 0):
        rules = custom.read(repo)
        if WIKI_CONFIG in rules.oids:
            config = custom.config_in(rules, load_config())
            same = config["confirm_by"] == confirm_by
            told = f"確定の条件は、もう決めてある(今は「{next(name for value, name, _ in custom.CONDITIONS if value == config['confirm_by'])}」、{config['min_verifications']} 人)ので、変えていない"
            if same:
                return told
            raise WikiError(f"{told}。変えるなら、設定の画面の「ページが確定になる条件」か wiki-config で変える", state="conflict")
        try:
            return change_rules(repo, person, WIKI_CONFIG, config_text(confirm_by), "")
        except WikiError as e:
            if e.state != "conflict" or not left:  # 同じ時に、ほかの人が変えた。条件が入ったのかを見直す
                raise WikiError(f"確定の条件は書けなかったので、もう一度選ぶ: {e}", state=e.state) from e
    raise AssertionError


def scope_there(repo: Repo, tree: Tree, name: str) -> str:
    """名前を確かめ、もうある scope なら、その知らせ。"""
    setup.check_scope_name(name, load_config()["max_name_length"])
    path = f"{BUNDLE}/{name}/.gitkeep"
    if path not in (*started(tree).paths(), *read_view(repo)[1]):
        return ""
    return f"scope {name} は、もうある{'(使わないことにしてある。また使うなら `open-scope`)' if name in closed(tree) else ''}{unsent(repo, path)}"


def _refuse_leaks(what: str, text: str, person: dict) -> None:
    """wiki を読める人全員に見える 1 行に、鍵や個人の情報らしいものがあれば止める。"""
    if found := ["目に見えない文字"] if HIDDEN_RE.search(text) else [f.message for f in (*check_local(what, [text], "", person.get("user") or ""), *check_text(what, text, hint=True))]:
        raise WikiError(f"{what}に、書けないものがある: {'、'.join(found)}", state="errors")


def scope_about(person: dict, description: str) -> str:
    """scope の説明を、書いてよい 1 行にする。`wiki/index.md` と履歴に残る。"""
    text = " ".join(description.split())
    if not text or len(text) > MAX_DESCRIPTION:
        raise WikiError(f"説明は、1〜{MAX_DESCRIPTION} 文字の 1 行で書く(今は {len(text)} 文字)", state="errors")
    if pages.SHUT in text:  # 閉じた scope の印と区別できなくなる
        raise WikiError(f"説明に `{pages.SHUT}` は書けない", state="errors")
    _refuse_leaks("説明", text, person)
    return text


def add_scope(repo: Repo, tree: Tree, person: dict, notes: list[str], name: str, description: str) -> str:
    there = scope_there(repo, tree, name)
    if there:
        return there
    return publish_own(repo, person, notes, {"op": "scope", "path": f"{BUNDLE}/{name}/.gitkeep", "name": name, "description": scope_about(person, description), "needs": layers_of(tree).get(HOME_PAGE, [])})


def mark_there(repo: Repo, tree: Tree, person: dict, name: str, why: str | None) -> str:
    """scope を閉じる(why が None なら、開ける)前の確かめ。もうそうなっていれば、その知らせ。"""
    text = started(tree).read(HOME_PAGE)
    if text is None:
        raise Unreadable([HOME_PAGE])
    if name == COMMON:
        raise WikiError(f"{COMMON} は、どのプロジェクトも使うので、閉じられない。要らないページは、1 つずつ「使わない」にする", state="errors")
    if name not in tree.scopes():
        raise WikiError(f"scope「{one_line(name)}」は無い。今あるのは: {', '.join(tree.scopes())}", state="errors")
    shut = pages.closed_scopes(text).get(name)
    if why is None:
        return "" if shut else f"scope {name} は、閉じていない{_canceling(repo, HOME_PAGE, ('unshut', name))}"
    if not why or len(why) > WHY_MAX:
        raise WikiError(f"理由は、1〜{WHY_MAX} 文字の 1 行で書く(今は {len(why)} 文字)", state="errors")
    _refuse_leaks("理由", why, person)
    return f"scope {name} は、もう閉じてある(理由: {shut['closed_why']})。理由を変えるなら、`open-scope` の後に、もう一度閉じる{_canceling(repo, HOME_PAGE, ('shut', name))}" if shut else ""


def mark_scope(repo: Repo, tree: Tree, person: dict, notes: list[str], name: str, why: str | None) -> str:
    """scope ごと使わないことにする(why が None なら、また使えるようにする)。`wiki/index.md` の行に印を付けるだけで、ページは書き換えない。"""
    return mark_there(repo, tree, person, name, why) or publish_own(repo, person, notes, {"op": "unshut" if why is None else "shut", "path": HOME_PAGE, "name": name, "why": why or "", "needs": layers_of(tree).get(HOME_PAGE, [])})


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


def refuse_another_name(person: dict, url: str, empty: bool, tip: str) -> None:
    """履歴が書き直された wiki を、別の書き方の URL で足させない。新しい wiki として取り込むと、人が何も見ないまま、新しい履歴に替わる。

    empty と tip は、足す URL のもの(reach の返事)。比べるのは、登録してある wiki と、登録を外した後に写しが残っている wiki。つなぐのは、足す URL が空か、その先端が、最後に取り込んだ所と違うときだけ。
    """
    mine = {wiki_key(u): u for u in person.get("wikis") or []}
    if wiki_key(url) in mine:  # もう登録してある。新しくは取り込まない
        return
    own = Repo(url)
    if own.last():  # この URL の写しがもうある。履歴が書き直されていれば、足しても、その写しで止まる
        with own.lock(timeout=20):
            catch_up(own, load_config(), now(), shared=False)
        if own.rewritten():
            return
    known = [repo for repo in map(Repo, {**{wiki_key(u): u for u in left_urls()}, **mine}.values()) if repo.key != wiki_key(url) and repo.last() and (empty or tip and repo.last() != tip)]
    with ThreadPoolExecutor() as pool:  # つながらない wiki があっても、待つのは 1 つ分だけ
        same = list(pool.map(_emptied if empty else lambda repo: repo.rewritten() == tip or head_of(repo.url) == tip, known))
    for repo in (repo for repo, is_same in zip(known, same) if is_same):
        problem: str | None = None
        if empty or repo.rewritten() != tip:  # 前に取り込んだ所の続きかを確かめて、続きでなければ、止まった印を付ける
            with repo.lock(timeout=20):
                problem = catch_up(repo, load_config(), now(), shared=False)
        there = f"もう登録してある {repo.url}" if repo.key in mine else f"登録を外した後も写しが残っている {repo.url}"
        decide = ("先に、" if repo.key in mine else f"先に `setup-user --wiki {repo.url}` で足し直し、") + "人が、ブラウザで開いた設定の画面で、新しい履歴に合わせるか、外すかを決める"
        if empty:  # 先端が無いので、同じかどうかは分からない
            raise WikiError(f"{url} は空で、{there} も、空に作り直されている。同じリポジトリかもしれないので、足せない。{decide}", state="rewritten")
        if repo.rewritten():
            raise WikiError(f"{url} は、{there} と同じリポジトリ。main の履歴が書き直されて止まっているので、別の URL では足せない。{decide}", state="rewritten")
        if problem:
            raise WikiError(f"{url} は、{there} と同じリポジトリ。そちらで最新を取り込めず、main の履歴が書き直されていないかを確かめられないので、別の URL では足せない: {one_line(problem)}")


def _emptied(repo: Repo) -> bool:
    """前に取り込んだ wiki が、いまは空か。つながらなければ、前に見たとおり。"""
    try:
        return reach(repo.url, timeout=10)[0]
    except (Unreachable, GitError):
        return repo.rewritten() == EMPTIED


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
    (empty, tip), before = reach(url), person.get("wikis") or []
    refuse_another_name(person, url, empty, tip)

    def write(dry_run: bool = False) -> dict:
        return setup.set_up_person(user, url, "", email, dry_run=dry_run)
    after = write(dry_run=True)
    told = switched(after["wikis"], added(before, after["wikis"]), after["submit"] == "manual", write)
    return {"wiki": url, "empty": empty, "told": told}


def unfinished(repo: Repo) -> tuple[list[dict], list[dict]]:
    """この PC に残っている、まだ公開していない書き込みと、書きかけの下書き。"""
    changes = Outbox(repo).load()
    taken = {(c.get("draft") or {}).get("id") for c in changes}
    return changes, [d for d in waiting_drafts(repo) if d.get("id") not in taken]


def remove(person: dict, url: str, erase: bool = False, seen: str = "", yes: bool = False, by_hand: bool = False) -> dict:
    """wiki を、この PC の登録から外す。リポジトリには触らない。

    まだ公開していない分か書きかけが残っていれば、erase でない限り、手元に残す(もう一度足せば、続きから出せる)。残っていなければ、手元の写しも消す。
    写しを消して足し直すと、履歴が書き直されていても気付けない。だから、書き直されて止まっている wiki を外せるのは、人が画面で押したとき(by_hand)だけ。コマンドからは、先につないで確かめ、確かめられなければ写しを残す。
    seen は、人に見せた時の印。その後に、残っている分か設定が変わっていれば、何もせずに止まる。返すのは、残っている数(left)・印(seen)・外すとどうなるか(told)・消せなかったもの(stuck)。
    """
    mine = setup.registered(person, url)
    repo = Repo(mine or check_url(url, trusted=True))
    if mine is None and not repo.state_file.exists():  # 外した後に残した分を、後から消すときは、登録が無くてもよい
        raise WikiError("登録していない wiki なので、外すものが無い", state="errors")
    with ExitStack() as locks:
        if (yes or not by_hand) and repo.dir.exists():
            locks.enter_context(repo.lock(timeout=20))
            locks.enter_context(drafts_lock(repo))
        unsure = bool(not by_hand and repo.exists() and catch_up(repo, load_config(), now(), shared=False))
        if repo.rewritten() and not by_hand:
            again = "" if mine else f"。もう登録を外してあって、画面に出ないので、先に `setup-user --wiki {repo.url}` で足し直す(止まったままで、新しい履歴にはならない)"
            raise WikiError(f"wiki の {REWRITTEN}。{'外す' if mine else '残した分を消す'}のも、コマンドからはできない{again}。人が、ブラウザで開いた設定の画面で、新しい履歴に合わせるか、外すかを決める", state="rewritten")
        changes, drafts = unfinished(repo)
        left = len(changes) + len(drafts)
        chosen = setup.settings_mark(person)
        mark = hashlib.sha256(json.dumps([chosen, repo.rewritten(), [c["id"] for c in changes], [[d.get("id"), d.get("updated")] for d in drafts]]).encode()).hexdigest()[:16]
        if yes and seen and seen != mark:
            raise WikiError("見せた後に、この PC に残っている書き込みか、設定か、wiki の様子が変わった。何も変えていない。もう一度、中身を見て決めてもらう", state="conflict")
        goes = erase or not left
        told = [f"この PC に、{'、'.join([*([f'まだ公開していない書き込みが {len(changes)} 件({some_of(map(names_of, changes))})'] if changes else []), *([f'書きかけの下書きが {len(drafts)} 件'] if drafts else [])])}ある。"
                + ("それも消す。公開はされない" if erase else "外すと公開されないが、手元には残る。もう一度足せば、続きから出せる")] if left else []
        if repo.rewritten():
            told.append("main の履歴が書き直されて、止まっている。" + ("外すと" if goes else "残っている分も消すと") + "、この PC に残っている前の分のページも消え、もう一度足したときは、新しい履歴を使う"
                        + ("" if goes else "(残しておけば、もう一度足しても、止まったまま)"))
        if yes and goes and not unsure:
            _forget_opened(repo.key)
        if mine:
            before = setup.settings_of(person)
            after, _ = setup.save_settings({}, mark=chosen, dry_run=not yes, without=mine)
            changed = [new["path"] for old, new in zip(before["folders"], after["folders"]) if {**old, "path": ""} != {**new, "path": ""}]
            told += [*([f"いつもの wiki が、{after['wikis'][0]} に替わる"] if after["wikis"] and before["wikis"][0] == mine else []),
                     *([f"この wiki を使うことにしていたフォルダを、「使わない」にする: {'、'.join(changed)}"] if changed else []),
                     *(["使う wiki が無くなるので、「AI が自分から使う所」を、「設定を置いたプロジェクトだけ」に戻す"] if before["everywhere"] and not after["everywhere"] else [])]
        stuck = repo.erase(copy=not unsure) if yes and repo.dir.exists() and goes else []
        if yes and mine and repo.state().get("url"):
            repo.update_state(left=True)  # 足し直すまで、別の URL で足すときに比べる(left_urls)
    told += [*(["この PC にある写しも消す"] if goes and not unsure else []),
             *([f"最新を取り込めず、main の履歴が書き直されていないかを確かめられないので、この PC にある写しは残す。取り込めるときに、もう一度 `remove-wiki --wiki {repo.url}` を行うと消える"] if goes and unsure else []),
             *([f"消せなかったものがある(ほかのプログラムが使っている): {'、'.join(stuck)}。害は無い。気になれば、後で人が `~/.llm-wiki/{repo.dir.name}/` を消す"] if stuck else []),
             "リポジトリは、そのまま残る。プロジェクトの設定がこの wiki を指していれば、そこでは、読むだけになる"]
    return {"wiki": repo.url, "left": left, "seen": mark, "told": told, "stuck": stuck}


def _forget_opened(key: str) -> None:
    """閲覧の画面が、登録する前に開いた wiki として覚えていれば、忘れさせる。覚えていると、消した写しを、裏で作り直す。"""
    from .browse import wikis
    wikis.forget(key)


def rewritten_of(repo: Repo) -> dict | None:
    """main の履歴が書き直されて止まっているなら、新しい履歴に合わせると、何が無くなるか。

    mark は、見た新しい先端(合わせるときに渡してもらう)。lost は無くなるコミットの数、gone は消えるページ、changed は文章が変わるページ(名前は SHOWN 件まで)。手元の写しからは比べられなければ、lost は None。
    """
    mark = repo.rewritten()
    if not mark:
        return None
    changes, drafts = unfinished(repo)
    out: dict = {"mark": mark, "empty": mark == EMPTIED, "lost": None, "gone": [], "gone_count": 0, "changed": [], "changed_count": 0, "waiting": len(changes) + len(drafts)}
    old = repo.tip()
    if not old:
        return out
    try:
        env = {"GIT_NO_LAZY_FETCH": "1"}
        out["lost"] = int(repo.git("rev-list", "--count", old, *([] if mark == EMPTIED else [f"^{mark}"]), env=env).text())
        before, after = ({p: oid for p, oid in (repo.list_tree(c) if c else {}).items() if is_page(p)} for c in (old, "" if mark == EMPTIED else mark))
    except GitError:
        return out
    gone, changed = [p for p in before if p not in after], [p for p in before if p in after and after[p] != before[p]]
    return {**out, **{k: v for name, paths in (("gone", gone), ("changed", changed)) for k, v in ((name, [short(p) for p in sorted(paths)[:SHOWN]]), (f"{name}_count", len(paths)))}}


def follow(repo: Repo, mark: str) -> str:
    """書き直された履歴に合わせる。人が、設定の画面で、何が無くなるかを見て押したときだけ使う(コマンドからは使えない)。mark は、見せた時のもの。"""
    if not mark:
        raise WikiError("何が無くなるかを、先に見てもらう", state="errors")
    with repo.lock(timeout=60):
        halted = bool(repo.rewritten())
        problem = repo.follow(mark)
        if problem:
            raise WikiError(f"合わせられなかったので、何も変えていない: {problem}", state="git_error")
        repo.update_state(retry_after=0)
        refresh_view(repo, load_config(), now())
    return "新しい履歴に合わせた" if halted else "合わせるものは無い"


def exposed(folder: Path, url: str) -> str:
    """ログインしなくても読めるプロジェクトに、そうでない wiki の場所を書こうとしているなら、その注意。どちらかを確かめられなければ、何も言わない。"""
    origin = run_git(["-C", str(folder), "ls-remote", "--get-url", "origin"], check=False).text()
    if not origin or origin == "origin" or not (open_to_all(origin) is True and open_to_all(url) is False):
        return ""
    return "このプロジェクトは、ログインしなくても読めます。コミットすると、wiki の URL と scope の名前が、だれにでも見えます(wiki の中身は見えません)。見せたくなければ、ここには書かずに、フォルダごとの設定で、この PC だけの設定にしてください(scope は使えません)。"


OPEN = "このリポジトリは、ログインしなくても読めます。AI が書いたページと根拠(コマンドの出力など)は、だれにでも見えます。見せてよい wiki でなければ、リポジトリを非公開にするか、この wiki を外してください。"


def known(person: dict, url: object) -> Repo:
    """画面から指された wiki。登録してあるものだけを扱う。"""
    mine = setup.registered(person, url) if isinstance(url, str) and url else None
    if mine is None:
        raise WikiError("登録していない wiki です。先に、この画面で足してください", state="errors")
    return Repo(mine)


def state_of(repo: Repo) -> dict:
    """画面に見せる、1 つの wiki の様子。shut は、使わないことにした scope。waiting は、最初の中身か scope を、まだ公開できていないか。rules は、確定の条件と方針(読めなければ None)。

    rewritten は、main の履歴が書き直されて止まっているときの、合わせると無くなるもの(ふだんは None)。public は、だれにでも読めるときの注意(ふだんは空)。
    """
    blank = {"wiki": repo.url, "started": False, "scopes": [], "shut": [], "waiting": False, "rules": None, "problem": "", "rewritten": None, "public": ""}
    try:
        tree, problem = peek(repo)
    except WikiError:
        if not repo.rewritten():
            raise
        return {**blank, "rewritten": rewritten_of(repo)}  # 手元の写しも無い。合わせれば、使い始められる
    blank["rewritten"] = rewritten_of(repo)
    if problem == REWRITTEN:
        problem = ""
    elif not problem and open_to_all(repo.url):
        blank["public"] = OPEN
    if HOME_PAGE not in tree:
        return {**blank, "problem": problem}
    there, main = scopes(repo, tree), Tree(repo, repo.tip())
    try:
        rules = rules_state(repo, there)
    except Unreadable as e:
        rules, problem = None, problem or one_line(str(e))
    return {**blank, "started": True, "scopes": there, "shut": [s for s in there if s in closed(tree)], "waiting": HOME_PAGE not in main or not set(there) <= set(main.scopes()), "rules": rules, "problem": problem}


def rules_state(repo: Repo, scopes: list[str]) -> dict:
    """確定の条件と、ある分の方針。marks は、書き換えるときに渡してもらう、見せた中身の印(無いファイルは空)。"""
    rules = custom.read(repo)
    config = custom.config_in(rules, load_config())
    return {"confirm_by": config["confirm_by"], "min_verifications": config["min_verifications"], "policies": {s: text for s in scopes if (text := rules.texts.get(custom.policy_path(s), "").strip())},
            "marks": {path: rules.oids[path] for path in rules.texts}, "problems": [f"{f.where}: {f.message}" for f in custom.problems(rules, scopes)]}


# ---------------------------------------------------------------------------
# この wiki だけの決まり(rules ブランチ)
# ---------------------------------------------------------------------------

def config_text(confirm_by: str, min_verifications: int | None = None) -> str:
    return json.dumps({"confirm_by": confirm_by, **({} if min_verifications is None else {"min_verifications": min_verifications})}, indent=2)


def change_rules(repo: Repo, person: dict, path: str, text: str, mark: str | None = None) -> str:
    """`rules` ブランチの 1 つのファイルを、まるごと書き換える(text が空なら消す)。ブランチが無ければ作る。

    mark は、人に見せた中身の印。その後に変わっていれば、上書きせずに止まる。手元にためて後で送ることは、しない(後から届くと、その間の、ほかの人の変更に勝ってしまう)。
    """
    if not person.get("user") or setup.registered(person, repo.url) is None:
        raise WikiError("先に setup-user で、この wiki を登録する")
    text = text.replace("\r\n", "\n").strip()
    wrong = custom.problems_of(path, text) if text else []
    if wrong:
        raise WikiError(f"{path} に入れられない:\n" + "\n".join(f"- {w}" for w in wrong), state="errors")
    with repo.lock():
        problem = repo.sync()
        if problem:
            raise WikiError(f"最新を取り込めないので、何も変えていない: {problem}", state="rewritten" if repo.rewritten() else "git_error")
        main = Tree(repo, repo.tip())
        if HOME_PAGE not in main and HOME_PAGE in Tree(repo, repo.view()):
            raise WikiError("最初の中身を、まだ公開できていない(この PC に残してある)。確定の条件と方針は、公開できた後に決める", state="git_error")
        there = started(main).scopes()  # 決まりのブランチを、ページのブランチより先に作らない
        scope = custom.scope_of_policy(path)
        if text and scope and scope not in (COMMON, *there):  # 消すのは、scope が無くなった後でもできる
            raise WikiError(f"公開済みの scope に「{scope}」は無い。今あるのは: {', '.join(there)}", state="errors")
        rules, tip = custom.read(repo), repo.rules_tip()
        if mark is not None and mark != rules.oids.get(path, ""):
            raise WikiError(f"見せた後に、ほかの人が {path} を変えたので、上書きしていない。もう一度開いて、今の中身を確かめる", state="conflict")
        if rules.texts.get(path, "").strip() == text and (text or path not in rules.oids):
            return "今の中身と同じなので、変えていない"
        tree = Tree(repo, tip)
        tree.write(path, f"{text}\n") if text else tree.remove(path)
        what = "確定の条件" if path == WIKI_CONFIG else f"{scope} の方針"
        tree.save(f"wiki: {what}を{'変える' if text else '消す'}\n\nWiki-By: llm-wiki/wiki_admin\n{plugin_line(plugin_version())}", (person["user"], person["email"]))
        reason = repo.push(tree.commit, rules=True)
        if reason and not reason.startswith("!"):  # 断られたのではなく、返事が来なかった。届いているかもしれない
            if repo.sync():
                raise WikiError(f"返事が来なかったので、変わったかどうかを確かめられない。つながるときに、もう一度開いて、今の中身を見る\n\ngit の返事: {reason}", state="git_error")
            if repo.rules_tip() == tree.commit:
                reason = None
        if reason and RACE_RE.search(reason):  # どのファイルが変わったのかは、ここでは分からない
            raise WikiError(f"同じ時に、ほかの人が `{RULES_BRANCH}` ブランチを変えたので、何も変えていない。もう一度行う", state="conflict")
        if reason:
            raise WikiError((f"断られたので、何も変えていない。`{RULES_BRANCH}` ブランチが保護されていれば、このブランチに push できるのは管理者だけ。管理者に頼む" if "[remote rejected]" in reason
                             else "push が通らなかったので、何も変えていない。このリポジトリに書く権限があるかを確かめる") + f"\n\ngit の返事: {reason}", state="git_error")
    return f"{what}を{'変えた' if text else '消した'}({repo.url} の `{RULES_BRANCH}` ブランチ)。この wiki を使う全員に効く"


def project(folder: object, person: dict, wanted: dict | None = None, yes: bool = False) -> dict:
    """プロジェクトの設定の、今の様子。wanted(wiki・scope・write)を渡すと、何が変わるかを答え、yes なら書く。"""
    path = Path(os.path.expanduser(folder.strip().strip('"'))) if isinstance(folder, str) and folder.strip() else None
    if path is None or not path.is_absolute() or not one_plain_line(folder):
        raise WikiError("プロジェクトのフォルダを、絶対パスで書いてください", state="errors")
    if not path.is_dir():
        raise WikiError(f"フォルダがありません: {path}", state="errors")
    path = path.resolve()
    now_there, problem = setup.project_in(path)
    out = {"folder": str(path), "exists": bool(now_there), "problem": problem, "notes": setup.placement(path), "changed": [], "exposed": "",
           **{k: v if isinstance(v := now_there.get(k), str) else "" for k in ("wiki", "scope", "write")}}
    mine = setup.registered(person, out["wiki"]) if out["wiki"] else None
    out.update(wiki=mine or out["wiki"], foreign=bool(out["wiki"] and not mine))  # foreign なら、画面は、選び直すまで書かせない
    if wanted is None:
        return out
    # 書き方だけが違う URL(https と ssh など)は、書き換えない。人が替わるたびに、書き換え合ってしまう
    def same(url: str) -> str:
        there = now_there.get("wiki")
        with suppress(WikiError):  # 使えない形なら、書き換える
            if isinstance(there, str) and wiki_key(there) == wiki_key(url):
                return check_url(there, trusted=True)
        return url
    repo, scope, write = known(person, wanted.get("wiki")), wanted.get("scope") or "", wanted.get("write") or ""
    if not isinstance(scope, str) or write not in ("", *setup.WRITES):
        raise WikiError("プロジェクトの設定は、wiki・scope・write の組で書く", state="errors")
    tree = read_view(repo)[0] if repo.exists() else None
    if tree is None or HOME_PAGE not in tree or scope and (scope not in scopes(repo, tree) or scope in closed(tree)):  # 画面に出した後で、足されているか、開けられていることがある
        tree = started(peek(repo)[0])
    refuse_closed(tree, scope, now_there, repo.url)
    there = scopes(repo, tree)
    if not yes:
        out["exposed"] = exposed(path, repo.url)
    out["changed"] = setup.set_up_project(path, same(repo.url), "" if scope == COMMON else scope, there, write, dry_run=not yes)
    return {**out, "exists": out["exists"] or yes, "foreign": out["foreign"] and not yes, "wiki": repo.url, "scope": scope, "write": write}
