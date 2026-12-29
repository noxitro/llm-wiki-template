"""人ごとの設定を、見せる・変える。コマンド(wiki_admin.py settings)と、設定の画面(ブラウザ・Copilot の canvas・Claude Code の pane)が、同じものを使う。"""
from __future__ import annotations

import os
from pathlib import Path

from . import setup
from .common import WikiError
from .publish import switched
from .repo import wiki_key

# 選べるもの: [値, 名前, 説明]。どの画面でも同じ言葉を使う
CHOICES = {
    "write": [["auto", "自動", "条件を満たす知見を、AI が書く。中身に迷った所だけを聞く"], ["propose", "提案", "新しいページは、選択肢で聞いてから書く。今あるページの直しは、迷った所だけを聞く"], ["ask", "頼んだときだけ", "頼まれるまで書かない。探して読むのは、いつもどおり"]],
    "everywhere": [["off", "設定を置いたプロジェクトだけ", "ほかのフォルダでは、頼んだときだけ使う"], ["on", "PC 全体", "どのフォルダの作業でも、AI が自分から探して書く"]],
    "submit": [["auto", "書き終わるたび", "審査を通ったら、すぐに公開する"], ["manual", "頼んだとき", "「公開して」と頼むまで、この PC に置いておく"]],
}


def show(person: dict | None = None) -> dict:
    person = setup.load_person() if person is None else person
    if not person.get("user"):
        raise WikiError("この PC では、まだ wiki を使う設定をしていない。AI に「wiki のセットアップをして」と頼む", state="not_set_up")
    now = setup.settings_of(person)
    return {**now, "folders": setup.folders_shown(now), "names": {u: "/".join(wiki_key(u).split("/")[-2:]) for u in now["wikis"]}, "mark": setup.settings_mark(person), "choices": CHOICES, "home": str(Path.home()),
            "guides": [str(p) for p in setup.person_guides()]}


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
