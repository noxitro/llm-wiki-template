#!/usr/bin/env python3
"""LLM Wiki の、設定と管理の入口。人に頼まれたときだけ、wiki-manage スキルか、設定の画面から動かす。

どのコマンドも、`--yes` を付けるまでは「何をするか」を見せるだけ(先に最新を取り込むので、出せずに残っていた書き込みは、このときに送り直される)。
purge だけは、消したい中身を公開してしまわないように、送り直さない。`--yes` のときも、消すのを先に出し、残っていた分は、その後のページに当て直す。消せなければ、手元に残さず、もう一度頼んでもらう。
ふだん使う `wiki.py` と分けてあるのは、許可を別にするため(スキルの許可には、こちらを入れない)。
"""
from __future__ import annotations

import argparse
import contextlib
import difflib
import json
import secrets
import sys
import time
from pathlib import Path
from typing import Iterable

sys.path.insert(0, str(Path(__file__).resolve().parent))

from llm_wiki import custom, launcher, manage, pages, settings, setup  # noqa: E402
from llm_wiki.common import BUNDLE, COMMON, CONFIRM_BY, FORMAT, INDEX, PAGE_REPO_DIR, WIKI_CONFIG, WikiError, format_time, is_evidence, load_config, now, one_line, page_path, plain_failures, resource_of, short, unmangle, visible  # noqa: E402
from llm_wiki.frontmatter import Doc, YamlError, text_of  # noqa: E402
from llm_wiki.output import emit, fence, setup_streams  # noqa: E402
from llm_wiki.publish import NOT_FETCHED, OUTDATED, RETRY_SECONDS, STOPPED, Doubtful, Outbox, Stop, back_notes, canceled, layers_of, left_on_pc, names_of, on_top_of, paths_of, publish, read_view, refresh, settle, sources_of, splits, switched, why_returned, wiki_format, withdraw  # noqa: E402
from llm_wiki.repo import RULES_BRANCH, Busy, Repo, Tree, check_url, open_to_all, run_git, ssh_env, wiki_key  # noqa: E402
from llm_wiki.save import drafts_with  # noqa: E402

UNSEEN = "ほかに残る写しと、ここへのリンクを全部は確かめられないので、何も消していない。"
DRY = "まだ何も変えていない。人に見せて、よければ同じコマンドに `--yes` を付けて動かす。"


def _url(args: argparse.Namespace, person: dict) -> str:
    """操作する wiki。--wiki、今いるフォルダに決めた wiki、プロジェクトの wiki、既定の順に決める。"""
    if args.wiki:
        return check_url(args.wiki, trusted=True)
    folder = Path(getattr(args, "dir", ".")).resolve()
    wanted = setup.folder_rule(person, folder).get("wiki") or setup.find_project(folder)[1].get("wiki") or ""
    url = setup.registered(person, wanted) if wanted else next(iter(person.get("wikis") or []), "")
    if url is None:  # 既定に落とすと、読んでいるのとは別の wiki を変えてしまう
        raise WikiError(f"このプロジェクトの wiki({wiki_key(setup.foreign_url(wanted))})は、この人が登録していない。使ってよいかを人に確かめ、よければ先に `setup-user --wiki <URL>` で登録する。別の wiki のことなら、--wiki で渡す")
    if not url:
        raise WikiError("--wiki に、ページのリポジトリの URL を書く")
    return check_url(url, trusted=True)


def _purge_unpublished(repo: Repo, person: dict, name: str, yes: bool, notes: list[str]) -> str | None:
    """まだ公開していない書き込みのファイルなら、書き込みごと取り消す。公開済みのファイルもあれば、None を返して先へ進む。"""
    if not Outbox(repo).load():  # まだ手元に写しが無いこともある
        return None
    view = manage.open_latest(repo, person, notes, send=False)  # 公開済みかは、最新で決める。送り直すと、消したい中身まで公開してしまう
    main, wanted, queue = Tree(repo, repo.tip()), [name, page_path(name)], Outbox(repo).load()
    published = any(p in main for p in wanted)
    places = [page_path(name)]
    for change in [] if published else reversed(queue):  # 移すのをまだ公開していなければ、文章は、移す前の場所にある
        source = sources_of(change).get(places[-1])
        places += [source] if source and source not in places else []
    home = places[-1]
    if home not in main:  # まるごと未公開なら、移しただけの分のほかに、書いた分も取り消す(残すと、次に公開される)
        wanted += places
    # 公開済みの根拠を消すときは、それを引用している文章も出さない(消したい中身が写してあるかもしれない)
    citing = [c for c in queue if published and is_evidence(places[0]) and any(pages.stem_of(places[0]) in pages.cited_ids(op.get("text") or "") for op in c["ops"])]
    changes = [c for c in queue if c in citing or any(p in wanted for p in [*(e["path"] for e in c.get("evidence", [])), *paths_of(c)])]
    if not changes:
        return None
    names = " / ".join(names_of(c) for c in changes)
    left = [f"取り消すのは、まだ公開していない分だけ。元の文章は {short(home)} に公開されていて、そのまま残る。それも消すなら、続けて `purge {short(home)}` を行う"] if not published and home in main else []
    together = [e["path"] for c in changes for e in c.get("evidence", [])]
    beside = "" if published or left or is_evidence(places[0]) else _left_beside(view, places[:1], together)
    if not (published or left or is_evidence(places[0]) or places[0] in view and places[0] not in read_view(repo)[1]):  # 今のページに重ねられなかった。書き込みの本文からも、残る根拠を探す
        seen = "\n".join(view.read_all(places[:1], UNSEEN).values())
        there = {*main.paths(), *view.paths(), *(e["path"] for c in queue for e in c.get("evidence", []))}
        cited = {i for c in changes for op in c["ops"] if op["path"] in places for i in pages.cited_ids(op.get("text") or (op.get("base") or {}).get("text") or "")}
        beside = _beside(sorted(p for p in there if is_evidence(p) and p not in together and (pages.stem_of(p) in cited or resource_of(p) in seen)), "このページの根拠")
    # 公開済みのページを消すときに、一緒に書いてあった別のページの文章まで消さない(もう取り消しを頼まれている分は、残さない)
    above = [c for c in on_top_of([c["id"] for c in changes], queue) if c not in changes]  # 上に重ねて書いた分には、消したい中身が写っているかもしれない
    wary, changes = [*citing, *above], [c for c in queue if c in changes or c in above]
    kept = [c for c in changes if not canceled(c) and (c in wary or published and not any(e["path"] in wanted for e in c.get("evidence", [])) and splits(c, {page_path(name), *(c.get("stop") or {}).get("without", [])}))]
    dropped = [c for c in changes if c not in kept]
    if not yes:
        beside_it, over = [c for c in kept if c not in above], [c for c in kept if c in above]
        plan = [*([f"{page_path(name)}: まだ公開していない書き込み({' / '.join(map(names_of, dropped))})を、公開せずに取り消す"] if dropped else []),
                *([f"{page_path(name)}: {'これを引用している' if citing else '別のページも書いている'}、まだ公開していない書き込み({' / '.join(map(names_of, beside_it))})は、{'' if citing else '消すページの分を外して、'}下書きに戻す"] if beside_it else []), *left,
                *([f"この上に重ねて書いた分は、公開せずに下書きに戻す: {' / '.join(map(names_of, over))}"] if over else []),
                *(["`--yes` で動かすまで、`wiki.py` は使わず、ほかの AI にもこの wiki に書かせない(この書き込みが、先に公開されることがある)"] if any(c.get("draft") and not c.get("held") for c in changes) else [])]
        if published:  # 公開済みの分をどう消すかは、この後の下見に出る
            notes += [*plan, "公開済みのファイルも消す。履歴には残る"]
            return None
        return "\n".join([*plan, *filter(None, [beside]), "", DRY])
    if published:
        _must_read(main)
    done: list[tuple[dict, list[dict]]] = []
    gone, doubted, problem = False, [], None
    for change in reversed(changes):  # 上に重ねた方から取り消す(先に土台を取り消すと、消すはずの分が下書きに戻る)
        try:
            back = withdraw(repo, load_config(), now(), change, change in kept, _stop(name, change in wary), problem)
        except Doubtful as e:  # 残りにも、もう出さない印を付けてから止まる。残すと、消したい中身が、次に使うときに公開される
            problem = e.problem
            doubted.append(names_of(change))
            continue
        done += [(change, back)] if back is not None else []
        gone = gone or back is None
    back = back_notes([c for _, found in done for c in found])
    for c, _ in done:
        if published or gone or doubted or c in kept or c in above:
            how = _stop(name, c in wary)
            notes.append(f"{'この上に重ねて書いた' if c in above else 'この根拠を引用していた' if c in citing else 'このファイルに触れていた'}、まだ公開していない書き込み {(c.get('draft') or c)['id']}({names_of(c)})は、"
                         + (f"下書きに戻した({how.reason})。wiki-ingest スキルで `save --id {c['draft']['id']}` を使い、{how.back}" if c in kept and c.get("draft") else "取り消した"))
    if published or gone or doubted:  # 取り消す前に、別のセッションが出し終えていたら、公開済みの分を消す方へ進む
        notes += back
        if doubted:
            raise WikiError(f"前に出そうとした書き込み({' / '.join(doubted)})は、もう届いているかもしれないので、まだ消し終えていない。{STOPPED}。つながるようになったら、もう一度 `purge` を行う: {problem}", state="errors")
        return None
    with contextlib.suppress(Busy), repo.lock(timeout=3):
        repo.update_state(retry_after=0)  # 取り消し終えた。残りは、次に使うときに出してよい
    return "\n".join([f"取り消した({names})。" + ("" if left else "どこにも公開していない"), *filter(None, [beside]), left_on_pc(repo), *left, *back])


def _stop(name: str, wary: bool) -> Stop:
    """消すファイル(name)に触れている書き込みを取り下げるわけと、下書きに戻した後にすること。wary は、触れてはいないが、消したい中身が写っているかもしれないもの(消す根拠を引用している・上に重ねて書いた)。"""
    path = page_path(name)
    return Stop(f"{path} を消すために、公開せずに戻した。消したい中身が写っていれば、除いてから渡す", back="中身を読み、直すか、写っていなければそのまま渡し直す" if wary else f"中身を読み、残すページの分を渡し直す({short(path)} の分は、外してある)",
                again=f"消し終えたかを、もう一度 `purge {short(path)}` を行って確かめる(「無い」と出れば、もう消えている)", without=(path,))


def _must_read(main: Tree) -> None:
    """消すのに要るものを、先に全部読む。読めないか、この版では消せないなら、まだ何も変えないうちに止まる。"""
    main.read_all([*main.pages(), f"{BUNDLE}/{INDEX}"], UNSEEN)
    if wiki_format(main) > FORMAT:
        raise WikiError(OUTDATED, state="outdated")


def _pointing(tree: Tree, target: str) -> tuple[list[str], list[str]]:
    """消すページを指しているページ。(案内だけの廃止ページ, 本文からリンクしているページ)。"""
    docs = {}
    for path, text in tree.read_all(tree.pages(), UNSEEN).items():
        try:
            docs[path] = Doc.parse(text)
        except (YamlError, RecursionError):
            continue
    guides, gone = [], {target}
    while True:
        more = [p for p, d in docs.items() if p not in gone and text_of(d.get("status")) == "deprecated" and text_of(d.get("superseded_by")) in map(resource_of, gone)]
        if not more:
            break
        guides += more
        gone |= set(more)
    return guides, [p for p, d in docs.items() if p not in gone and any(pages.resolve(p, link) in gone for link in pages.links_in(d.body))]


def _left_beside(tree: Tree, removed: list[str], together: Iterable[str] = ()) -> str:
    """消した後も残る、同じ中身を写してありそうなファイル。根拠なら引用しているページ、ページならその根拠(together は、一緒に消える根拠)。"""
    if is_evidence(removed[0]):
        found, what = [p for p, text in tree.read_all(tree.pages(), UNSEEN).items() if resource_of(removed[0]) in text], "この根拠を引用しているページ"
    else:
        text = "\n".join(tree.read_all(removed, UNSEEN).values())
        found, what = [p for p in tree.paths() if is_evidence(p) and p not in together and resource_of(p) in text], "このページの根拠"
    return _beside(found, what)


def _beside(found: list[str], what: str) -> str:
    return f"そのまま残る、{what}: {', '.join(map(short, found))}(消したい中身がそこにもあれば、続けて `purge` で消すか、ページなら wiki-ingest スキルで直す)" if found else ""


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
    more = ["残っている分も消すなら、消してよいかを人に確かめて、`--erase` も付ける"] if done["left"] and not args.erase and not args.yes else []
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
        manage.refuse_closed(tree, args.scope or "", setup.project_in(folder)[0], url)
        changed = setup.set_up_project(folder, url, args.scope, scopes, "" if args.write == "none" else args.write or None, dry_run=not args.yes)
        return "\n".join([f"wiki: {url}", f"scope: {args.scope or '決めない(common だけを使う)'}", f"書く場所: {folder}", *setup.placement(folder), *([f"注意: {told}"] if not args.yes and (told := manage.exposed(folder, url)) else []), "書くファイル:", *(f"- {c}" for c in changed or ["(変わらない)"]), "",
                          "書いた。変わったファイルをコミットして、プロジェクトの全員で共有する。" if args.yes else DRY])
    if args.command == "scopes":
        tree = manage.open_latest(repo, person, notes)
        shut = manage.closed(manage.started(tree))
        return "\n".join([f"wiki: {url}", "", *(f"{s}(使わない: {shut[s]['closed_at'][:10]}、{shut[s]['closed_user']}。理由: {one_line(shut[s]['closed_why'])})" if s in shut else s for s in manage.scopes(repo, tree)), *([] if manage.scopes(repo, tree) else ["まだ無い"])])
    name = unmangle(args.path).replace("\\", "/") if args.command == "purge" else ""
    if name:  # 先に見る(この後で下書きに戻した分は、返事に出る)
        notes += drafts_with(repo, page_path(name))
    done = _purge_unpublished(repo, person, name, args.yes, notes) if name else None
    if done:
        return f"wiki: {url}\n{done}"
    tree = manage.open_latest(repo, person, notes, send=not name)  # purge は、消すのを先に出す。ためてある分は、その後の木に当て直す
    if args.command == "init-wiki":
        if args.yes and args.confirm_by:
            return f"wiki: {url}\n{manage.init(repo, tree, person, notes, args.confirm_by)}"
        choices = ["確定の条件を、人に選んでもらい、`--confirm-by` で渡す(後からでも変えられる):", *(f"- {value}: {name}({about})" for value, name, about in settings.CHOICES["confirm_by"])]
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
    if args.command in ("close-scope", "open-scope"):
        why = one_line(args.why).strip() if args.command == "close-scope" else None
        if args.yes or (there := manage.mark_there(repo, tree, person, args.name, why)):
            return f"wiki: {url}\n{manage.mark_scope(repo, tree, person, notes, args.name, why) if args.yes else there}"
        count = sum(1 for p in tree.pages() if p.split("/")[1] == args.name)
        return "\n".join([f"{url} の scope `{args.name}` を、使わないことにする(理由: {why})。この scope の {count} ページが、検索・似たページ・見直しに出なくなり、新しいページを置けなくなる。ページは書き換えないので、`open-scope` で元に戻る。理由は、wiki を読める人全員に見える。" if why is not None
                          else f"{url} の scope `{args.name}` を、また使えるようにする。{count} ページが、閉じる前と同じように出る。", "", DRY])
    main = Tree(repo, repo.tip())  # 消すのは公開済みの分。未公開の分を重ねて見ると、案内だけのページも、残る根拠も違ってくる
    path = next((p for p in main.paths() if visible(p) in (args.path, name)), page_path(name))
    if path not in main:
        raise WikiError(f"{args.path} が無い")
    _must_read(main)
    tree = tree if is_evidence(path) else main
    guides, linking = ([], []) if is_evidence(path) else _pointing(tree, path)
    beside = _left_beside(tree, [path, *guides])
    kept = "\n".join([*([beside] if beside else []), "公開済みなので、履歴には残る。鍵が入っていたなら、その鍵を無効にする。履歴からも消すには、リポジトリの管理者が履歴を書き直す(題名・説明・理由・質問は、コミットの文にも入っている)。"])
    if not args.yes:
        what = "中身を消す(ファイルは残し、消したことだけを書く)" if is_evidence(path) else "ファイルを消す"
        return "\n".join([f"wiki: {url}", f"{visible(path)}: {what}", *([f"このページへの案内だけのページも、一緒に消す: {', '.join(map(short, guides))}"] if guides else []),
                          *([f"リンクが切れるページ: {', '.join(map(short, linking))}(消した後に、wiki-ingest スキルでリンクを直す)"] if linking else []), kept, "", DRY])
    also = f"このページへの案内だけのページも、一緒に消した: {', '.join(map(short, guides))}\n" if guides else ""  # 下見の後に増えていることがある
    return manage.publish_own(repo, person, notes, *({"op": "purge", "path": p} for p in (path, *guides)), done="消した") + "\n" + also + kept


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
    p.add_argument("--dir", default=".")
    add("scopes", "今ある scope の一覧")
    p = add("init-wiki", "空のリポジトリに、最初の中身と、選んだ確定の条件を入れる")
    p.add_argument("--confirm-by", default="", choices=["", *CONFIRM_BY], help="ページが確定になる条件(--yes のときは要る)。other: 別の人が確かめたとき / self: 書いたときとは別の作業で確かめたとき(書いた本人でもよい)")
    p = add("add-scope", "scope を足す")
    p.add_argument("name")
    p.add_argument("--description", required=True)
    p = add("close-scope", "scope ごと、使わないことにする(ページは残り、検索と見直しに出なくなる)")
    p.add_argument("name")
    p.add_argument("--why", required=True, help="使わない理由(1 行。wiki を読める人全員に見える)")
    p = add("open-scope", "使わないことにした scope を、また使えるようにする")
    p.add_argument("name")
    p = add("wiki-config", "この wiki の確定の条件を、見せるか変える(管理者が、rules ブランチに書く)")
    p.add_argument("--file", default="", help=f"{'・'.join(custom.KEYS)} を書いた JSON のファイル(今の中身と入れ替える。空なら消す)")
    p.add_argument("--mark", default="", help="見せたときに出た、今の中身の印。その後に変わっていれば、上書きせずに止まる(省くと、確かめない)")
    p = add("wiki-rules", "この wiki に書くこと・書かないことの方針を、見せるか変える(管理者が、rules ブランチに書く。無くてよい)")
    p.add_argument("--scope", default=COMMON, help="どの scope の方針か(省くと、すべてのページに効く common)")
    p.add_argument("--file", default="", help="方針を書いた Markdown のファイル(今の中身と入れ替える。空なら消す)")
    p.add_argument("--mark", default="", help="見せたときに出た、今の中身の印。その後に変わっていれば、上書きせずに止まる(省くと、確かめない)")
    p = add("purge", "根拠の中身か、余分なファイルを消す")
    p.add_argument("path")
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
