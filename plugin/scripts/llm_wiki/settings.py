"""人ごとの設定を、見せる・変える。コマンド(wiki_admin.py settings)と、設定の画面(ブラウザ・Copilot の canvas・Claude Code の pane)が、同じものを使う。"""
from __future__ import annotations

import os
from pathlib import Path

from . import custom, launcher, manage, setup
from .common import CONFIRM_BY, WIKI_CONFIG, WikiError, one_plain_line
from .publish import switched
from .repo import wiki_key

# 選べるもの: [値, 名前, 説明]。どの画面でも同じ言葉を使う
CHOICES = {
    "mine": [["", "決めない", "プロジェクトに任せる。プロジェクトも決めていなければ、自動"]],  # 本人の書き方では、これと write から選ぶ
    "write": [["auto", "自動", "条件を満たす知見を、AI が書く。中身に迷った所だけを聞く"], ["propose", "提案", "新しいページは、選択肢で聞いてから書く。今あるページの直しは、迷った所だけを聞く"], ["ask", "頼んだときだけ", "頼まれるまで書かない。探して読むのは、いつもどおり"]],
    "everywhere": [["off", "設定を置いたプロジェクトだけ", "ほかのフォルダでは、頼んだときだけ使う"], ["on", "PC 全体", "どのフォルダの作業でも、AI が自分から探して書く"]],
    "confirm_by": custom.CONDITIONS,
    "submit": [["auto", "書き終わるたび", "審査を通ったら、すぐに公開する"], ["manual", "頼んだとき", "「公開して」と頼むまで、この PC に置いておく"]],
}


def show(person: dict | None = None) -> dict:
    person = setup.load_person() if person is None else person
    if not person.get("user"):
        raise WikiError("この PC では、まだ wiki を使う設定をしていない。先に、設定の画面か setup-user で、使う wiki を決める", state="not_set_up")
    now = setup.settings_of(person)
    return {**now, "folders": setup.folders_shown(now), "names": {u: "/".join(wiki_key(u).split("/")[-2:]) for u in now["wikis"]}, "mark": setup.settings_mark(person), "choices": CHOICES, "home": str(Path.home()),
            "guides": [str(p) for p in setup.person_guides()], "old_guides": setup.old_guides(person)}


def change(wanted: object, mark: str = "", yes: bool = True) -> dict:
    """変えたい所だけを受け取る。folder は 1 つのフォルダの設定(書いた項目だけを変える)、forget は設定を消すフォルダ。

    mark は、見せたときの印。その後に変わっていれば、書かずに止まる(渡さなければ、読み直してやり直す)。yes でなければ、何が変わるかを答えるだけ。
    """
    for left in range(9, -1, -1):
        try:
            return _change(show(), wanted, mark, yes)
        except WikiError as e:
            if mark or e.state != "conflict" or not left:
                raise
    raise AssertionError


def _change(now: dict, wanted: object, mark: str, yes: bool) -> dict:
    mark = mark or now["mark"]
    if not isinstance(wanted, dict):
        raise WikiError("変えたい設定を、名前と値の組で書く", state="errors")
    wanted = dict(wanted)
    rule, forget = wanted.pop("folder", None), wanted.pop("forget", None)
    if rule is not None or forget is not None:
        path = forget if rule is None else rule.get("path") if isinstance(rule, dict) else None
        if not isinstance(path, str) or not path.strip() or "folders" in wanted:
            raise WikiError("フォルダの場所が無い", state="errors")
        path = os.path.expanduser(path.strip().strip('"'))
        # 並びを変えない。同じフォルダがあれば、書いてある項目だけを差し替える
        rules = [{k: v for k, v in r.items() if k in ("path", "wiki", "write", "off")} for r in now["folders"]]
        at = next((i for i, r in enumerate(rules) if setup.same_folder(r["path"], path)), len(rules))
        old = rules[at:at + 1]
        new = [] if rule is None else [{**(old[0] if old else {}), **rule, "path": old[0]["path"] if old else path}]
        wanted["folders"] = [*rules[:at], *new, *rules[at + 1:]]
        if new and old and "off" not in rule and now["folders"][at]["used"] and setup.folder_rule({"folders": wanted["folders"]}, Path(new[0]["path"])).get("off"):
            new[0]["off"] = False  # 「使わない」フォルダの下で、wiki や書き方をいつものに戻しても、使い続ける
    after, changed, kept = setup.save_settings(wanted, mark, dry_run=True)
    save = (lambda: setup.save_settings(wanted, mark)) if yes else None
    told = switched(after["wikis"], [], after["submit"] == "manual", save) if after["submit"] != now["submit"] else []
    if save and after["submit"] == now["submit"]:
        save()
    return {**show(), **after, "folders": setup.folders_shown(after), "changed": changed, "told": told, "kept": kept}


# ---------------------------------------------------------------------------
# 画面から頼まれること
# ---------------------------------------------------------------------------

# 人が押したときだけ動かすもの。コマンドから動かすときは、`--yes` が要る
ACTS = ("register", "init", "scope", "confirm", "policy", "icon", "history")
FIELDS = {"wiki": "URL", "user": "GitHub のユーザー名", "name": "scope の名前", "description": "scope の説明", "confirm_by": "確定の条件"}


def look() -> dict:
    """画面が最初に読むもの。ready でなければ、まだ使う wiki を決めていない(problem は、今の設定を読めない理由)。"""
    problem = setup.broken(setup.person_file())
    person = setup.load_person(repair=True)
    if not person.get("user") or not person.get("wikis"):
        return {"ready": False, "problem": problem, "user": person.get("user") or "", "choices": CHOICES, "home": str(Path.home())}
    return {**show(person), "ready": True, "user": person["user"], **_icon()}


def _icon() -> dict:
    """icon は、アイコンを置いてあるか。icons は、置く所の呼び名(置けない環境では空)。"""
    from .browse import process
    try:
        return {"icon": bool(launcher.placed()), "icons": [] if process.elsewhere() else [called for _, called in launcher.places()]}
    except (OSError, WikiError):
        return {"icon": False, "icons": []}


def handle(asked: dict, by_hand: bool = False) -> dict:
    """設定の画面から頼まれたこと 1 つ。do が無ければ、設定を変える(set)か、見せる。

    by_hand は、人がブラウザ(か、同じ画面を出す canvas)で押したか。AI も動かせるコマンドから来たものは、False。
    """
    do, person = asked.get("do"), None
    if do is None:
        return {**look(), **change(asked["set"], str(asked.get("mark") or ""), yes=asked.get("yes") is True)} if "set" in asked else look()
    if do in ACTS and asked.get("yes") is not True:
        raise WikiError("人が画面で押したときだけ動かす(コマンドからは `--yes` を付ける)", state="errors")

    def text(name: str) -> str:
        value = asked.get(name) or ""
        if not isinstance(value, str) or not one_plain_line(value):
            raise WikiError(f"{FIELDS.get(name, name)}は、改行や見えない文字の無い 1 行で書いてください", state="errors")
        return value.strip()
    if do == "register":
        done = manage.register(text("wiki"), text("user"))
        return {**look(), **done}
    if do == "icon":
        launcher.put() if asked.get("put") is True else launcher.remove()
        return look()
    person = setup.load_person()
    if do == "project":
        return manage.project(asked.get("folder"), person, asked if asked.get("wiki") else None, yes=asked.get("yes") is True)
    if do == "remove":  # yes でなければ、外すとどうなるかを答えるだけ
        done = manage.remove(person, text("wiki"), asked.get("erase") is True, text("seen"), asked.get("yes") is True, by_hand)
        return {**look(), **done} if asked.get("yes") is True else done
    if do not in ("wiki", "init", "scope", "confirm", "policy", "history"):
        raise WikiError("頼まれたことが分からない", state="errors")
    repo, notes, done = manage.known(person, asked.get("wiki")), [], ""
    if do == "history":
        if not by_hand:
            raise WikiError("書き直された履歴に合わせるのは、人が、ブラウザで開いた設定の画面で、何が無くなるかを見て行う。コマンドからはできない", state="errors")
        done = manage.follow(repo, text("mark"))
    elif do == "init":
        confirm_by = text("confirm_by")
        if confirm_by not in CONFIRM_BY:  # つなぎに行く前に
            raise WikiError("確定の条件を選んでください", state="errors")
        done = manage.init(repo, manage.open_latest(repo, person, notes), person, notes, confirm_by)
    elif do == "confirm":
        manage.open_latest(repo, person, notes)  # 最初の中身がまだ手元にあれば、先に出す
        done = manage.change_rules(repo, person, WIKI_CONFIG, manage.config_text(text("confirm_by"), asked.get("min_verifications")), text("mark"))
    elif do == "policy":
        path, words = custom.policy_path(text("name")), asked.get("text")
        if not custom.scope_of_policy(path) or not isinstance(words, str):
            raise WikiError("方針を、scope の名前と文章(空なら消す)で渡す", state="errors")
        manage.open_latest(repo, person, notes)
        done = manage.change_rules(repo, person, path, words, text("mark"))
    elif do == "scope":
        name, description = text("name"), text("description")
        if not description or len(description) > manage.MAX_DESCRIPTION:
            raise WikiError(f"scope の説明を、{manage.MAX_DESCRIPTION} 文字までの 1 行で書いてください", state="errors")
        tree = manage.open_latest(repo, person, notes)
        if there := manage.scope_there(repo, tree, name):  # 足したと思わせない。渡された説明は、どこにも残らない
            raise WikiError(f"{there}。説明は変えていない", state="errors")
        done = manage.add_scope(repo, tree, person, notes, name, description)
    return {**manage.state_of(repo), "done": done, "told": list(map(str, notes))}
