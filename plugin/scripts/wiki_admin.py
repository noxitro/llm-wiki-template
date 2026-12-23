#!/usr/bin/env python3
"""LLM Wiki の、設定と管理の入口。人に頼まれたときだけ、wiki-setup スキルから動かす。

どのコマンドも、`--yes` を付けるまでは「何をするか」を見せるだけ(先に最新を取り込むので、出せずに残っていた書き込みは、このときに送り直される)。
ふだん使う `wiki.py` と分けてあるのは、許可を別にするため(スキルの許可には、こちらを入れない)。
"""
from __future__ import annotations

import argparse
import secrets
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from llm_wiki import pages, setup  # noqa: E402
from llm_wiki.common import BUNDLE, PAGE_REPO_DIR, WikiError, format_time, is_evidence, load_config, now, page_path, plain_failures, resource_of, short, unmangle, visible  # noqa: E402
from llm_wiki.frontmatter import Doc, YamlError, text_of  # noqa: E402
from llm_wiki.output import emit, setup_streams  # noqa: E402
from llm_wiki.publish import Outbox, back_notes, layers_of, left_on_pc, names_of, on_top_of, paths_of, publish, refresh, sources_of, why_returned, withdraw  # noqa: E402
from llm_wiki.repo import Repo, Tree, check_url, run_git, ssh_env, wiki_key  # noqa: E402
from llm_wiki.save import drafts_with  # noqa: E402
from llm_wiki.session import NOT_FETCHED  # noqa: E402

DRY = "まだ何も変えていない。人に見せて、よければ同じコマンドに `--yes` を付けて動かす。"


def _url(args: argparse.Namespace, person: dict) -> str:
    """操作する wiki。--wiki、今いるプロジェクトの wiki、既定の順に決める。"""
    if args.wiki:
        return check_url(args.wiki, trusted=True)
    _, project = setup.find_project(Path(getattr(args, "dir", ".")).resolve())
    wanted = project.get("wiki") or ""
    url = setup.registered(person, wanted) if wanted else next(iter(person.get("wikis") or []), "")
    if url is None:  # 既定に落とすと、読んでいるのとは別の wiki を変えてしまう
        raise WikiError(f"このプロジェクトの wiki({wiki_key(wanted)})は、この人が登録していない。使ってよいかを人に確かめ、よければ先に `setup-user --wiki <URL>` で登録する。別の wiki のことなら、--wiki で渡す")
    if not url:
        raise WikiError("--wiki に、ページのリポジトリの URL を書く")
    return check_url(url, trusted=True)


def _reach(url: str) -> bool:
    """つながるかを確かめ、空のリポジトリなら True。"""
    done = run_git(["ls-remote", "--", url, "HEAD"], env=ssh_env(url), timeout=30, check=False)
    if done.code:
        raise WikiError(f"{url} につながらない: {' '.join(done.error().split())[-300:]}\n\nURL が合っているかと、読む権限があるかを確かめる。GitHub なら、人に `gh auth login` と `gh auth setup-git` を頼む。設定はまだ書いていない")
    return not done.text()


def _open(url: str, person: dict, notes: list[str]) -> tuple[Repo, Tree]:
    """notes には、ついでに送り直した書き込みがどうなったかを足す。"""
    repo = Repo(url)
    notes += refresh(repo, load_config(), now(), send=setup.registered(person, url) is not None)
    return repo, Tree(repo, repo.view())


def _started(repo: Repo, tree: Tree) -> Tree:
    """scope を選ぶのも足すのも、最初の中身(init-wiki)の後にする。"""
    if f"{BUNDLE}/index.md" not in tree:
        if repo.unfetched():
            raise WikiError(NOT_FETCHED, state="git_error")
        raise WikiError("wiki のリポジトリに、最初の中身がまだ無い。先に init-wiki で入れる", state="not_set_up")
    return tree


def _unsent(repo: Repo, path: str) -> str:
    tip = repo.tip()
    return "" if tip and path in Tree(repo, tip) else "。ただし、まだ公開できていない。この PC に残してあり、次に wiki を使うときに、自動でもう一度出す"


def _publish(repo: Repo, person: dict, *ops: dict, done: str = "公開した") -> str:
    if not person.get("user") or setup.registered(person, repo.url) is None:
        raise WikiError("先に setup-user で、この wiki を登録する")
    moment = now()
    change = {"id": f"{moment:%Y%m%d%H%M%S}-admin{secrets.token_hex(3)}", "by": "llm-wiki/wiki_admin", "user": person["user"], "email": person["email"], "at": format_time(moment), "evidence": [], "ops": list(ops)}
    result = publish(repo, load_config(), moment, own=change)
    for _, outcome, problems in result.returned:
        raise WikiError(f"できなかった: {why_returned(outcome, problems)}")
    for refused, reason in result.refused:
        if refused is change:
            raise WikiError(f"サーバーが受け取らなかった: {reason}")
    if not result.has(change):
        raise WikiError(f"まだ公開できていない。この PC に残してあり、次に wiki を使うときに、自動でもう一度出す。理由: {result.pending}")
    notes = [n for c, o in result.published if c["id"] == change["id"] for n in o.notes]
    return "\n".join([f"{done}({repo.url})", *notes, *(f"- {n}" for n in result.notes(skip=change["id"]))])


def _switched(wikis: list[str], added: list[str], manual: bool, yes: bool) -> list[str]:
    """出すときの設定を変えるか、外していた wiki を登録し直す(added)と、まだ出していない書き込みがどうなるか。「頼んだとき」に変えたなら、頼まれるまで出さない印を付ける。"""
    out = []
    for url in wikis:
        repo, outbox = Repo(url), Outbox(Repo(url))
        found = [c for c in outbox.load() if c.get("draft") and (url in added or bool(c.get("held")) != manual)]
        if found:
            out.append(f"まだ出していない書き込み {len(found)} 件({' / '.join(map(names_of, found))})は、{'頼まれるまで出さない' if manual else '次に wiki を使うときに公開する'}")
        if found and manual and yes:
            with repo.lock():
                for change in outbox.load():
                    if change.get("draft"):
                        outbox.save({**change, "held": True})
    return out


def _purge_unpublished(url: str, name: str, yes: bool, notes: list[str]) -> str | None:
    """まだ公開していない書き込みのファイルなら、書き込みごと取り消す。公開済みのファイルもあれば、None を返して先へ進む。

    先に最新を取り込むと、そのついでに公開されてしまうので、手元だけを見て決める。
    """
    repo = Repo(url)
    wanted, queue = [name, page_path(name)], Outbox(repo).load()
    if not queue:  # まだ手元に写しが無いこともある
        return None
    tip = repo.tip()
    main = Tree(repo, tip) if tip else ()
    published = any(p in main for p in wanted)
    places = [page_path(name)]
    for change in [] if published else reversed(queue):  # 移すのをまだ公開していなければ、文章は、移す前の場所にある
        source = sources_of(change).get(places[-1])
        places += [source] if source and source not in places else []
    home = places[-1]
    if home not in main:  # まるごと未公開なら、移しただけの分のほかに、書いた分も取り消す(残すと、次に公開される)
        wanted += places
    changes = [c for c in queue if any(p in wanted for p in [*(e["path"] for e in c.get("evidence", [])), *paths_of(c)])]
    if not changes:
        return None
    names = " / ".join(names_of(c) for c in changes)
    left = [f"取り消すのは、まだ公開していない分だけ。元の文章は {short(home)} に公開されていて、そのまま残る。それも消すなら、続けて `purge {short(home)}` を行う"] if not published and home in main else []
    # 公開済みのページを消すときに、一緒に書いてあった別のページの文章まで消さない
    kept = [c for c in changes if published and not any(e["path"] in wanted for e in c.get("evidence", [])) and any(p not in wanted and s not in wanted for p, s in sources_of(c).items())]
    dropped = [c for c in changes if c not in kept]
    if not yes:
        above = [c for c in on_top_of([c["id"] for c in changes], Outbox(repo).load()) if c not in changes]
        return "\n".join([*([f"{page_path(name)}: まだ公開していない書き込み({' / '.join(map(names_of, dropped))})を、公開せずに取り消す"] if dropped else []),
                          *([f"{page_path(name)}: 別のページも書いている、まだ公開していない書き込み({' / '.join(map(names_of, kept))})は、下書きに戻す"] if kept else []), *left,
                          *([f"この上に重ねて書いた分は、公開せずに下書きに戻す: {' / '.join(map(names_of, above))}"] if above else []),
                          *(["公開済みのファイルも消す。履歴には残る"] if published else []), "", DRY])
    # 上に重ねた方から取り消す(先に土台を取り消すと、消すはずの分が下書きに戻る)
    done = [withdraw(repo, load_config(), now(), change, keep=change in kept, reason=f"{page_path(name)} を消した") for change in reversed(changes)]
    back = back_notes([c for found in done for c in found or []])
    if published or None in done:  # 取り消す前に、別のセッションが出し終えていたら、公開済みの分を消す方へ進む
        out = [c for c, found in zip(reversed(changes), done) if found is not None]
        notes += [f"このページに触れていた、まだ公開していない書き込み {(c.get('draft') or c)['id']}({names_of(c)})は、"
                  + (f"下書きに戻した。wiki-ingest スキルで `save --id {c['draft']['id']}` を動かして、残すページの分を渡し直す" if c in kept and c.get("draft") else "取り消した") for c in out]
        notes += back
        return None
    return "\n".join([f"取り消した({names})。" + ("" if left else "どこにも公開していない"), left_on_pc(repo), *left, *back])


def _pointing(tree: Tree, target: str) -> tuple[list[str], list[str]]:
    """消すページを指しているページ。(案内だけの廃止ページ, 本文からリンクしているページ)。"""
    docs = {}
    for path, text in tree.read_many(tree.pages()).items():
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


def run(args: argparse.Namespace, notes: list[str]) -> str:
    person = setup.load_person(repair=args.command == "setup-user")
    if args.command == "setup-user":
        problem = setup.broken(setup.person_file())
        guess = {} if args.user and args.email else setup.guess_user()
        user = args.user or guess.get("user") or person.get("user") or ""
        email = args.email or (guess.get("email") if guess.get("user") == user else "") or ""
        if not user:
            raise WikiError("GitHub のユーザー名が分からない。--user で渡す")
        before = person.get("wikis") or []
        if not args.wiki and (args.default or not before):
            raise WikiError((f"{problem}。作り直すので、" if problem else "") + "--wiki に、ページのリポジトリの URL を書く")
        url = check_url(args.wiki, trusted=True) if args.wiki else ""
        empty = _reach(url) if url else False
        after = setup.set_up_person(user, url, args.submit or person.get("submit") or "auto", email, args.default, dry_run=not args.yes)
        first, *others = after["wikis"]
        lines = [f"書く場所: {setup.person_file()}", *([f"今の設定は読めない({problem})。元の中身を {setup.person_backup().name} に残して、作り直す。ほかの wiki も登録していたなら、後でもう一度登録する"] if problem else []),
                 f"wiki: {first}" + ("(既定。プロジェクトの設定が無い所では、これを使う)" if others else ""), *(f"wiki: {u}" for u in others),
                 f"残す名前: {after['user']} <{after['email']}>", f"出すとき: {'頼んだとき' if after['submit'] == 'manual' else '書き終わるたび'}"]
        if before and wiki_key(before[0]) != wiki_key(first):
            lines.append(f"注意: プロジェクトの設定が無い所で使う wiki が、{before[0]} から {first} に替わる")
        if before and url and wiki_key(url) not in map(wiki_key, before):
            lines.append(f"注意: {url} は、これまで登録していた wiki とは別の場所。これからは、この URL へも、作業で得た記録(コマンドの出力など)を送るようになる"
                         + ("" if args.default else "。プロジェクトの設定が無い所でもこちらを使うなら、`--default` を付ける"))
        elif url:
            lines.append("これから、この URL へ、作業で得た記録(コマンドの出力など)を送るようになる")
        lines += _switched(after["wikis"], [u for u in after["wikis"] if wiki_key(u) not in map(wiki_key, before)], after["submit"] == "manual", args.yes)
        if empty:
            lines.append(f"このリポジトリはまだ空。設定した後に `init-wiki --wiki {url}` で最初の中身を入れる")
        return "\n".join([*lines, "", "設定した。" if args.yes else DRY])
    if args.command == "setup-project":
        url = _url(args, person)
        tree = _started(*_open(url, person, notes))
        folder = Path(args.dir).resolve()
        if args.scope not in tree.scopes():
            raise WikiError(f"scope「{args.scope}」は無い。今あるのは: {', '.join(tree.scopes()) or 'なし'}")
        changed = setup.set_up_project(folder, url, args.scope, tree.scopes(), dry_run=not args.yes)
        return "\n".join([f"wiki: {url}", f"scope: {args.scope}", f"書く場所: {folder}", *setup.placement(folder), "書くファイル:", *(f"- {c}" for c in changed or ["(変わらない)"]), "",
                          "書いた。3 つともコミットして、プロジェクトの全員で共有する。" if args.yes else DRY])
    url = _url(args, person)
    if args.command == "scopes":
        tree = _started(*_open(url, person, notes))
        return "\n".join([f"wiki: {url}", "", *(tree.scopes() or ["まだ無い"])])
    name = unmangle(args.path).replace("\\", "/") if args.command == "purge" else ""
    if name:  # 先に見る(この後で下書きに戻した分は、返事に出る)
        notes += drafts_with(Repo(url), page_path(name))
    done = _purge_unpublished(url, name, args.yes, notes) if name else None
    if done:
        return f"wiki: {url}\n{done}"
    repo, tree = _open(url, person, notes)
    if args.command == "init-wiki":
        if f"{BUNDLE}/index.md" in tree:
            return f"wiki: {url}\n最初の中身は、もうある" + _unsent(repo, f"{BUNDLE}/index.md")
        files = {p.relative_to(PAGE_REPO_DIR).as_posix(): p.read_text(encoding="utf-8") for p in sorted(PAGE_REPO_DIR.rglob("*")) if p.is_file()}
        new = [f for f in files if f not in tree]
        if not args.yes:
            return "\n".join([f"{url} の {repo.branch} に、次のファイルを push する:", *(f"- {f}" for f in new), "", DRY])
        return _publish(repo, person, {"op": "init", "path": BUNDLE, "files": files})
    if args.command == "add-scope":
        setup.check_scope_name(args.name, load_config()["max_name_length"])
        if args.name in _started(repo, tree).scopes():
            return f"wiki: {url}\nscope {args.name} は、もうある" + _unsent(repo, f"{BUNDLE}/{args.name}/.gitkeep")
        description = " ".join(args.description.split())
        if not args.yes:
            return "\n".join([f"{url} に scope `{args.name}`({description})を足す。この名前は、wiki を読める人全員に見える。", "", DRY])
        return _publish(repo, person, {"op": "scope", "path": f"{BUNDLE}/{args.name}/.gitkeep", "name": args.name, "description": description, "needs": layers_of(tree).get(f"{BUNDLE}/index.md", [])})
    path = next((p for p in tree.paths() if visible(p) in (args.path, name)), page_path(name))
    if path not in tree:
        raise WikiError(f"{args.path} が無い")
    guides, linking = ([], []) if is_evidence(path) else _pointing(tree, path)
    kept = "公開済みなので、履歴には残る。鍵が入っていたなら、その鍵を無効にする。履歴からも消すには、リポジトリの管理者が履歴を書き直す。"
    if not args.yes:
        what = "中身を消す(ファイルは残し、消したことだけを書く)" if is_evidence(path) else "ファイルを消す"
        return "\n".join([f"wiki: {url}", f"{visible(path)}: {what}", *([f"このページへの案内だけのページも、一緒に消す: {', '.join(map(short, guides))}"] if guides else []),
                          *([f"リンクが切れるページ: {', '.join(map(short, linking))}(消した後に、wiki-ingest スキルでリンクを直す)"] if linking else []), kept, "", DRY])
    return _publish(repo, person, *({"op": "purge", "path": p} for p in (path, *guides)), done="消した") + "\n" + kept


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
    p = add("setup-project", "プロジェクトごとの設定(.llm-wiki.json と案内)")
    p.add_argument("--scope", required=True)
    p.add_argument("--dir", default=".")
    add("scopes", "今ある scope の一覧")
    add("init-wiki", "空のリポジトリに、最初の中身を入れる")
    p = add("add-scope", "scope を足す")
    p.add_argument("name")
    p.add_argument("--description", required=True)
    p = add("purge", "根拠の中身か、余分なファイルを消す")
    p.add_argument("path")
    return top


def main(argv: list[str] | None = None) -> int:
    setup_streams()
    args = parser().parse_args(argv)
    notes: list[str] = []
    try:
        with plain_failures():
            text, code = run(args, notes), 0
    except WikiError as e:
        text, code = f"state: {e.state}\n\n{e}", 1
    emit(text, notes=notes)
    return code


if __name__ == "__main__":
    sys.exit(main())
