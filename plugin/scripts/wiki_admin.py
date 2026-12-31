#!/usr/bin/env python3
"""LLM Wiki の、設定と管理の入口。人が端末で打つか、設定の画面から動かす。AI は、スキルからは動かさない。

どのコマンドも、`--yes` を付けるまでは「何をするか」を見せるだけ(先に最新を取り込むので、出せずに残っていた書き込みは、このときに送り直される)。
ふだん使う `wiki.py` と分けてあるのは、許可を別にするため(スキルの許可には、こちらを入れない)。
"""
from __future__ import annotations

import argparse
import difflib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from llm_wiki import custom, launcher, manage, settings, setup  # noqa: E402
from llm_wiki.common import COMMON, CONFIRM_BY, WIKI_CONFIG, WikiError, load_config, one_line, plain_failures  # noqa: E402
from llm_wiki.output import emit, fence, setup_streams  # noqa: E402
from llm_wiki.publish import switched  # noqa: E402
from llm_wiki.repo import RULES_BRANCH, Repo, Tree, check_url, open_to_all, wiki_key  # noqa: E402

DRY = "まだ何も変えていない。よければ、同じコマンドに `--yes` を付けて動かす。"


def _url(args: argparse.Namespace, person: dict) -> str:
    """操作する wiki。--wiki、今いるフォルダに決めた wiki、プロジェクトの wiki、既定の順に決める。"""
    if args.wiki:
        return check_url(args.wiki, trusted=True)
    folder = Path(getattr(args, "dir", ".")).resolve()
    wanted = setup.folder_rule(person, folder).get("wiki") or setup.find_project(folder)[1].get("wiki") or ""
    url = setup.registered(person, wanted) if wanted else next(iter(person.get("wikis") or []), "")
    if url is None:  # 既定に落とすと、読んでいるのとは別の wiki を変えてしまう
        raise WikiError(f"このプロジェクトの wiki({wiki_key(setup.foreign_url(wanted))})は、この人が登録していない。使ってよければ、先に `setup-user --wiki <URL>` で登録する。別の wiki のことなら、--wiki で渡す")
    if not url:
        raise WikiError("--wiki に、ページのリポジトリの URL を書く")
    return check_url(url, trusted=True)


def _settings(args: argparse.Namespace) -> str:
    """人ごとの設定を、見せる・変える。"""
    if args.file:
        try:
            wanted = json.loads(sys.stdin.buffer.read().decode("utf-8-sig") if args.file == "-" else Path(args.file).read_text(encoding="utf-8-sig"))
        except (OSError, ValueError, RecursionError) as e:
            raise WikiError(f"設定を読めない: {e}", state="errors") from e
    elif args.folder:
        path = str(Path(args.folder).expanduser().resolve())
        if not (args.wiki or args.write or args.off or args.on or args.forget):
            raise WikiError("--folder には、--wiki・--write・--off・--on・--forget のどれかを付ける", state="errors")
        wanted = {"forget": path} if args.forget else {"folder": {"path": path, **({"wiki": args.wiki} if args.wiki else {}), **({"write": "" if args.write == "none" else args.write} if args.write else {}), **({"off": args.off} if args.off or args.on else {})}}
    else:
        wanted = {**({"write": "" if args.write == "none" else args.write} if args.write else {}), **({"submit": args.submit} if args.submit else {}), **({"everywhere": args.everywhere == "on"} if args.everywhere else {})}
    if args.json:  # Claude Code の pane が使う。頼み方は、ブラウザの画面と同じ
        asked = wanted if isinstance(wanted, dict) and wanted.get("do") else {"set": wanted, "mark": args.mark} if wanted else {}
        return json.dumps(settings.handle({**asked, "yes": args.yes}), ensure_ascii=False)
    new = settings.change(wanted, args.mark, yes=args.yes) if wanted else settings.show()
    lines = [f"新しいページの書き方: {setup.WRITE_NAMES[new['write']]}", f"出すとき: {'頼んだとき' if new['submit'] == 'manual' else '書き終わるたび'}",
             f"自分から使う所: {'PC 全体' if new['everywhere'] else '設定を置いたプロジェクトだけ'}", f"既定の wiki: {next(iter(new['wikis']), 'まだ無い')}", *(f"ほかの wiki: {u}" for u in new["wikis"][1:]),
             *(f"フォルダ {r['path']}: " + ("使わない" if not r["used"] else "、".join(filter(None, [r["wiki"] or (f"{r['above']['wiki']}(上のフォルダの設定)" if r["above"].get("wiki") else "wiki はいつもの決まり"), setup.WRITE_NAMES[r["write"]] if r["write"] else ""]))) for r in new["folders"])]
    if not wanted:
        return "\n".join(lines)
    return "\n".join([*lines, "", "変わる所:", *(f"- {c}" for c in [*new["changed"], *new["told"]] or ["(変わらない)"]), "", ("変えた。" + ("AI への案内は、次に始めるセッションから効く。" if "everywhere" in wanted else "")) if args.yes else DRY])


def _remove(args: argparse.Namespace, person: dict) -> str:
    """登録した wiki を、この PC から外す。"""
    if not args.wiki:
        raise WikiError("--wiki に、外す wiki の URL を書く", state="errors")
    done = manage.remove(person, args.wiki, args.erase, yes=args.yes)
    more = ["残っている分も消すなら、`--erase` も付ける"] if done["left"] and not args.erase and not args.yes else []
    return "\n".join([f"wiki を外す: {done['wiki']}", *(f"- {t}" for t in done["told"]), *more, "", "外した。" if args.yes else DRY])


def _own(args: argparse.Namespace, repo: Repo, tree: Tree, person: dict) -> str:
    """この wiki だけの決まり(`rules` ブランチ)のうち、確定の条件(wiki-config)か方針(wiki-rules)を、見せる・変える。"""
    there, rules = manage.scopes(repo, manage.started(tree)), custom.read(repo)
    path = WIKI_CONFIG if args.command == "wiki-config" else custom.policy_path(args.scope)
    if path != WIKI_CONFIG and args.scope not in (COMMON, *there) and path not in rules.oids:
        raise WikiError(f"scope「{one_line(args.scope)}」は無い。今あるのは: {', '.join(there)}", state="errors")
    now_text = rules.texts.get(path)
    if path == WIKI_CONFIG:
        config = custom.config_in(rules, load_config())
        head = [f"wiki: {repo.url}", f"確定の条件: {'、'.join(f'{k}: {config[k]}' for k in custom.KEYS)}{'' if now_text else '(プラグインの既定のまま)'}"]
    else:
        written = [s for s in map(custom.scope_of_policy, rules.texts) if s]
        head = [f"wiki: {repo.url}", *([f"方針のある scope: {', '.join(written)}"] if written else [])]
    if not args.file:
        how = f"変えられるのは {'、'.join(custom.KEYS)}。変えるときは、その値を書いた JSON を" if path == WIKI_CONFIG else "変えるときは、書くことと書かないことを書いた Markdown を"
        return "\n".join([*head, *(f"使えない所: {p}" for p in (custom.problems_of(path, now_text) if now_text else [])), *([fence(path, now_text)] if now_text else []),
                          "", f"{how} `--file` で渡す(今の中身と丸ごと入れ替わる。中身が空なら消す)"])
    try:
        text = Path(args.file).read_text(encoding="utf-8-sig").replace("\r\n", "\n").strip()
    except (OSError, UnicodeDecodeError) as e:
        raise WikiError(f"{args.file} を読めない: {e}") from e
    if args.yes:
        return manage.change_rules(repo, person, path, text, {"": rules.oids.get(path, ""), "none": ""}.get(args.mark, args.mark))
    wrong = custom.problems_of(path, text) if text else []
    if wrong:
        raise WikiError(f"{path} に入れられない:\n" + "\n".join(f"- {w}" for w in wrong), state="errors")
    changes = [*difflib.unified_diff((now_text or "").splitlines(), text.splitlines(), "今", "変えた後", lineterm="")]
    return "\n".join([*head, *([f"`{RULES_BRANCH}` ブランチの {path} を{'書き換える' if text else '消す'}。この wiki を使う全員に効く。", "", *changes, "", DRY.replace("`--yes`", f"`--yes --mark {rules.oids.get(path) or 'none'}`")] if changes else ["今の中身と同じ"])])


def _launcher(args: argparse.Namespace) -> str:
    """AI を使わずに wiki を開くアイコンを、置く・消す。"""
    from llm_wiki.browse import process
    if reason := process.elsewhere():
        raise WikiError(reason)
    if args.remove:
        found = launcher.placed()
        if not found:
            return "アイコンは、置いていない"
        if args.yes:
            launcher.remove()
        return "\n".join(["消すアイコン:", *(f"- {p}" for p in found), "", "消した。wiki と設定は、そのまま残る。" if args.yes else DRY])
    if args.yes:
        launcher.put()
    return "\n".join([f"「{launcher.NAME}」のアイコンを置く場所(ダブルクリックで、wiki がブラウザで開く。AI は使わない):", *(f"- {called}: {path}" for path, called in launcher.places()), "",
                      f"置いた。端末からは `{launcher.command()}` でも開ける。" if args.yes else DRY])


def run(args: argparse.Namespace, notes: list[str]) -> str:
    if args.command == "launcher":
        return _launcher(args)
    person = setup.load_person(repair=args.command == "setup-user")
    if args.command == "setup-user":
        problem = setup.broken(setup.person_file())
        user, email = manage.identity(person, args.user, args.email)
        if not user:
            raise WikiError("GitHub のユーザー名が分からない。--user で渡す")
        before = person.get("wikis") or []
        if not args.wiki and (args.default or not before):
            raise WikiError((f"{problem}。作り直すので、" if problem else "") + "--wiki に、ページのリポジトリの URL を書く")
        url = check_url(args.wiki, trusted=True) if args.wiki else ""
        empty, tip = manage.reach(url) if url else (False, "")
        if url:
            manage.refuse_another_name(person, url, empty, tip)
        def write(dry_run: bool = False) -> dict:
            return setup.set_up_person(user, url, args.submit, email, args.default, dry_run)
        after = write(dry_run=True)
        first, *others = after["wikis"]
        lines = [f"書く場所: {setup.person_file()}", *([f"今の設定は読めない({problem})。元の中身を {setup.person_backup().name} に残して、作り直す。ほかの wiki も登録していたなら、後でもう一度登録する"] if problem else []),
                 f"wiki: {first}" + ("(既定。プロジェクトの設定が無い所では、これを使う)" if others else ""), *(f"wiki: {u}" for u in others),
                 f"残す名前: {after['user']} <{after['email']}>", f"出すとき: {'頼んだとき' if after['submit'] == 'manual' else '書き終わるたび'}"]
        lines.append(f"新しいページの書き方: {setup.WRITE_NAMES[after.get('write') or '']}")
        if problem:
            lines.append("自分から使う所: 設定を置いたプロジェクトだけ(PC 全体にしていたなら、後でもう一度選ぶ)")
        if before and wiki_key(before[0]) != wiki_key(first):
            lines.append(f"注意: プロジェクトの設定が無い所で使う wiki が、{before[0]} から {first} に替わる")
        if before and url and wiki_key(url) not in map(wiki_key, before):
            lines.append(f"注意: {url} は、これまで登録していた wiki とは別の場所。これからは、この URL へも、作業で得た記録(コマンドの出力など)を送るようになる"
                         + ("" if args.default else "。プロジェクトの設定が無い所でもこちらを使うなら、`--default` を付ける"))
        elif url:
            lines.append("これから、この URL へ、作業で得た記録(コマンドの出力など)を送るようになる")
        lines += switched(after["wikis"], manage.added(before, after["wikis"]), after["submit"] == "manual", write if args.yes else None)
        if url and not empty and open_to_all(url):
            lines.append(f"注意: {manage.OPEN}")
        if empty:
            lines.append(f"このリポジトリはまだ空。設定した後に `init-wiki --wiki {url}` で最初の中身を入れる")
        return "\n".join([*lines, "", "設定した。" if args.yes else DRY])
    if args.command == "settings":
        return _settings(args)
    if args.command == "remove-wiki":
        return _remove(args, person)
    url = _url(args, person)
    repo = Repo(url)  # 1 つを使い回す(時間切れになったことを覚えている)
    if args.command == "setup-project":
        tree = manage.open_latest(repo, person, notes)
        folder, scopes = Path(args.dir).resolve(), manage.scopes(repo, manage.started(tree))
        if args.scope and args.scope not in scopes:
            raise WikiError(f"scope「{args.scope}」は無い。今あるのは: {', '.join(scopes) or 'なし'}")
        changed = setup.set_up_project(folder, url, args.scope, scopes, "" if args.write == "none" else args.write or None, dry_run=not args.yes)
        return "\n".join([f"wiki: {url}", f"scope: {args.scope or '決めない(common だけを使う)'}", f"書く場所: {folder}", *setup.placement(folder), *([f"注意: {told}"] if not args.yes and (told := manage.exposed(folder, url)) else []), "書くファイル:", *(f"- {c}" for c in changed or ["(変わらない)"]), "",
                          "書いた。変わったファイルをコミットして、プロジェクトの全員で共有する。" if args.yes else DRY])
    if args.command == "scopes":
        tree = manage.open_latest(repo, person, notes)
        return "\n".join([f"wiki: {url}", "", *(manage.scopes(repo, manage.started(tree)) or ["まだ無い"])])
    tree = manage.open_latest(repo, person, notes)
    if args.command == "init-wiki":
        if args.yes and args.confirm_by:
            return f"wiki: {url}\n{manage.init(repo, tree, person, notes, args.confirm_by)}"
        choices = ["確定の条件を選び、`--confirm-by` で渡す(後からでも変えられる):", *(f"- {value}: {name}({about})" for value, name, about in settings.CHOICES["confirm_by"])]
        if args.yes:
            raise WikiError("\n".join(choices), state="errors")
        if manage.HOME_PAGE in tree:
            return f"wiki: {url}\n最初の中身は、もうある{manage.unsent(repo, manage.HOME_PAGE)}"
        return "\n".join([f"{url} の {repo.branch} に、次のファイルを push する:", *(f"- {f}" for f in manage.first_files() if f not in tree),
                          *([f"その後、確定の条件({args.confirm_by})を、`{RULES_BRANCH}` ブランチに書く"] if args.confirm_by else choices), "", DRY])
    if args.command in ("wiki-config", "wiki-rules"):
        return _own(args, repo, tree, person)
    if args.command == "add-scope":
        if not args.yes and not manage.scope_there(repo, tree, args.name):
            return "\n".join([f"{url} に scope `{args.name}`({manage.scope_about(person, args.description)})を足す。この名前は、wiki を読める人全員に見える。", "", DRY])
        return f"wiki: {url}\n{manage.add_scope(repo, tree, person, notes, args.name, args.description)}"


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(description="LLM Wiki の設定と管理")
    subs = top.add_subparsers(dest="command", required=True, metavar="コマンド")

    def add(name: str, text: str) -> argparse.ArgumentParser:
        sub = subs.add_parser(name, help=text, description=text)
        sub.add_argument("--wiki", default="", help="ページのリポジトリの URL(省くと、今いるプロジェクトの wiki。プロジェクトの設定が無ければ、既定の wiki)")
        sub.add_argument("--yes", action="store_true", help="実際に行う(付けなければ、見せるだけ)")
        return sub

    p = add("setup-user", "人ごとの設定(~/.llm-wiki.json)")
    p.add_argument("--user", default="", help="GitHub のユーザー名(省くと gh から読む)")
    p.add_argument("--email", default="", help="GitHub の noreply のアドレス")
    p.add_argument("--submit", default="", choices=["", *setup.SUBMITS], help="auto: 書き終わるたびに出す / manual: 頼んだときに出す")
    p.add_argument("--default", action="store_true", help="--wiki の wiki を、プロジェクトの設定が無い所で使う(既定にする)")
    p = add("settings", "人ごとの設定を見る・変える(書き方、PC 全体で使うか、フォルダごとの wiki)")
    p.add_argument("--write", default="", choices=["", "none", *setup.WRITES], help="新しいページの書き方。none: 決めない(プロジェクトに任せる) / auto: 中身に迷った所だけ聞いて書く / propose: 選んでもらってから書く / ask: 頼んだときだけ書く")
    p.add_argument("--submit", default="", choices=["", *setup.SUBMITS], help="auto: 書き終わるたびに出す / manual: 頼んだときに出す")
    p.add_argument("--everywhere", default="", choices=["", "on", "off"], help="設定の無いフォルダでも、AI が自分から使うか")
    p.add_argument("--folder", default="", help="このフォルダ(下も含む)だけの設定にする。--wiki・--write・--off と一緒に使う")
    p.add_argument("--off", action="store_true", help="--folder のフォルダでは、AI が自分から使わない")
    p.add_argument("--on", action="store_true", help="--off をやめる")
    p.add_argument("--forget", action="store_true", help="--folder のフォルダの設定を消す")
    p.add_argument("--file", default="", help="変えたい設定を書いた JSON(設定画面が使う。- なら標準入力)")
    p.add_argument("--json", action="store_true", help="今の設定を JSON で出す")
    p.add_argument("--mark", default="", help="見せたときの印。その後に変わっていれば、書かずに止まる")
    p = add("remove-wiki", "登録した wiki を、この PC から外す(リポジトリは消さない)")
    p.add_argument("--erase", action="store_true", help="まだ公開していない書き込みと書きかけも消す(付けなければ、手元に残す)")
    p = add("setup-project", "プロジェクトごとの設定(.llm-wiki.json)")
    p.add_argument("--scope", default="", help="省くと、だれにでも当てはまる知見(common)だけを使う")
    p.add_argument("--write", default="", choices=["", "none", *setup.WRITES], help="このプロジェクトでの、新しいページの書き方(省くと、今のまま)。none: 決めない。書き方を自分で決めている人には、その人の設定が使われる")
    p.add_argument("--dir", default=".", help="設定するプロジェクトのフォルダ(省くと、今いるフォルダ)")
    add("scopes", "今ある scope の一覧")
    p = add("init-wiki", "空のリポジトリに、最初の中身と、選んだ確定の条件を入れる")
    p.add_argument("--confirm-by", default="", choices=["", *CONFIRM_BY], help="ページが確定になる条件(--yes のときは要る)。other: 別の人が確かめたとき / self: 書いたときとは別の作業で確かめたとき(書いた本人でもよい)")
    p = add("add-scope", "scope を足す")
    p.add_argument("name")
    p.add_argument("--description", required=True)
    p = add("wiki-config", "この wiki の確定の条件を、見せるか変える(管理者が、rules ブランチに書く)")
    p.add_argument("--file", default="", help=f"{'・'.join(custom.KEYS)} を書いた JSON のファイル(今の中身と入れ替える。空なら消す)")
    p.add_argument("--mark", default="", help="見せたときに出た、今の中身の印。その後に変わっていれば、上書きせずに止まる(省くと、確かめない)")
    p = add("wiki-rules", "この wiki に書くこと・書かないことの方針を、見せるか変える(管理者が、rules ブランチに書く。無くてよい)")
    p.add_argument("--scope", default=COMMON, help="どの scope の方針か(省くと、すべてのページに効く common)")
    p.add_argument("--file", default="", help="方針を書いた Markdown のファイル(今の中身と入れ替える。空なら消す)")
    p.add_argument("--mark", default="", help="見せたときに出た、今の中身の印。その後に変わっていれば、上書きせずに止まる(省くと、確かめない)")
    p = add("launcher", "AI を使わずに wiki をブラウザで開くアイコンを、この PC に置く")
    p.add_argument("--remove", action="store_true", help="置いたアイコンを消す")
    return top


def main(argv: list[str] | None = None) -> int:
    setup_streams()
    args = parser().parse_args(argv)
    notes: list[str] = []
    launcher.remember()
    try:
        with plain_failures():
            text, code = run(args, notes), 0
    except WikiError as e:
        text, code = f"state: {e.state}\n\n{e}", 1
    if getattr(args, "json", False) and not code:  # 画面の道具が読むので、分けずに出す
        print(text)
    else:
        emit(text, notes=notes)
    return code


if __name__ == "__main__":
    sys.exit(main())
