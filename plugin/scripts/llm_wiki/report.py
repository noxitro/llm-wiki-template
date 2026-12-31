"""読む: ページの表示・一覧・履歴・点検・見直しの候補・決まりの案内。"""
from __future__ import annotations

from contextlib import suppress
from functools import cache, reduce
from typing import Callable, Iterable

from . import custom, pages, setup
from .check import (BAD_LIMIT, BAD_STATUS, DEPTH_MAX, DESCRIPTION_MAX, ERROR, KEYWORD_MAX, QUESTION_MAX, RECHECK_MAX, TITLE_MAX, WARN, WHY_MAX, Finding, broad_tags, can_merge, check_page_path, check_text, check_tree, render as render_findings,
                    which_stays)
from .common import (BUNDLE, CLOCK_SKEW, COMMON, NOT_READ, RULES_DIR, SLUG_RE, USER_RE, X_CONFIDENCE, X_KEYWORDS, X_QUESTION, X_RECHECK_WHEN, X_SEEN_BY_PERSON, X_UNUSED, X_VALID_DAYS, days, format_time, is_evidence, one_line, page_path, parse_time,
                     WikiError, path_of_resource, read_json, resource_of, scope_of, short, some_of, unattended, unmangle, write_json)
from .draft import ENCODING_CHECK, SAMPLE_MARK, new_mark, place_for
from .frontmatter import Doc, YamlError, dicts_of, strings_of, text_of
from .output import FENCE_NOTE, LIST_NOTE, fence
from .publish import UNREVIEWED, Outbox, base_of, catch_up, names_of, offline, places
from .repo import HALTED, RULES_BRANCH, Busy, Tree, Unreadable, is_page, wiki_key
from .save import HOW_TO_ASK, ONLY_ASKED, left_behind
from .search import alike, disagreeing, pointed_out, used_tags
from .session import Session

UNREADABLE = f"{NOT_READ}。つながるときに、もう一度読む"


def with_heading(session: Session, text: str, listed: bool = False) -> str:
    """listed は、ページの題名や説明を、囲みを付けずに並べているとき。"""
    # 続きを読むまでの間に変わりうるので、本文には混ぜない(output.emit)。ほかの知らせが多くても、省かれないように、先に置く
    session.notes[:0] = [*([f"注意: {HALTED}"] if session.repo.rewritten() else []), *session.unread()]
    head = "\n".join(p for p in (session.heading(), LIST_NOTE if listed else "") if p)
    return f"{head}\n\n{text}" if head else text


def forgotten(session: Session) -> str:
    return "".join(f"\n{line}" for line in ["", *left_behind(session)]) if left_behind(session) else ""


# ---------------------------------------------------------------------------
# 1 ページを見せる
# ---------------------------------------------------------------------------

def show(session: Session, names: list[str], quiet: bool = False) -> str:
    """quiet なら、人に聞くことが残っていても、知らせない(審査役は人に聞けない。知らせたと覚えると、書いた AI には、しばらく出なくなる)。"""
    tree = session.open()
    out = [FENCE_NOTE, ""]

    @cache  # 索引を開くと、手元に無いほかのページを取り寄せるので、何ページ読んでも 1 度だけにする
    def rivals() -> dict[str, list[str]]:
        with session.index(quiet=True) as index:
            return disagreeing(index.all())

    for name in names:
        path = page_path(name)
        if is_evidence(path):
            text = tree.read(path)
            out += [f"# 根拠 {short(path)}", "", fence(short(path), text) if text is not None else UNREADABLE if path in tree or path in session.hidden else "無い", ""]
            continue
        out += [*_show_page(session, tree, path, rivals, quiet), ""]
    return with_heading(session, "\n".join(out))


# 人への質問を、同じ PC で同じページについてもう一度聞くまでの間
ASK_AGAIN = days(7)


def _remind(session: Session, path: str) -> None:
    """人に聞くことが残っているページを読んだ。答えられる人がいる作業なら、知らせに 1 つだけ付ける(聞くのは AI)。"""
    if session.local or unattended() or not (session.registered and session.user) or any(ASK in n for n in session.notes):
        return
    file = session.repo.dir / "asked.json"
    try:
        told = read_json(file)
    except WikiError:  # 壊れていれば、作り直す。覚え書きのせいで、ページを読めなくしない
        told = None
    told = {p: at for p, at in told.items() if (when := parse_time(at)) and session.now - when < ASK_AGAIN} if isinstance(told, dict) else {}
    if path in told:
        return
    with suppress(OSError):  # 覚えられなければ、次にもう一度知らせるだけ
        write_json(file, {**told, path: format_time(session.now)})
    session.notes.append(f"{short(path)} には、{ASK}(下の question)。今の作業は止めずに、作業の区切りで 1 回だけ、{HOW_TO_ASK}。答えがあれば、wiki-ingest スキルで、{WRITE_ANSWER}。{ANSWER_IS_ASKED if session.write == 'ask' else ''}聞けないか、「分からない」なら、何もしない")


ASK = "人に聞くことが残っている"
ANSWER_IS_ASKED = "この人は、頼んだときだけ書く設定なので、答えがあれば、人に頼まれたものとして `--asked` を付ける。"
WRITE_ANSWER = "そのとおりに直し、同じ下書きに、このページの `seen` も入れる(質問が外れるのは、`seen` を渡したときだけ。変えないなら `seen` だけ、`close` するなら `close` だけ。移すページなら、移した先のパスで渡す。まとめるページなら、廃止する方でも、質問の付いている方のパスで渡す)"


def _person(user: str) -> str:
    """囲みの外に出す名前。設定で受け取る形でない文字(文章など)は、スクリプトの言葉に見えないように、出さない。"""
    return user if USER_RE.match(user) else "(名前として読めない)"


def _show_page(session: Session, tree: Tree, path: str, rivals: Callable[[], dict[str, list[str]]], quiet: bool) -> list[str]:
    def read(p: str) -> Doc | None:
        text = tree.read(p)
        try:
            return Doc.parse(text) if text is not None else None
        except YamlError:
            return None

    if path not in tree and path in session.hidden:
        return [f"# {short(path)}", "", UNREADABLE]
    if path not in tree or not is_page(path):
        return [f"# {short(path)}", "", "このページは無い。search で探す"]
    target = pages.successor(path, read)
    target = target if target in tree else path  # 代わりのページが消されていれば、案内だけのページを見せる
    moved = [f"({short(path)} は {short(target)} に移った)"] if target != path else []
    path = target
    head = [f"# {short(path)}", *moved, f"base: {base_of(tree, path)}"]
    doc = read(path)
    if tree.read(path) is None:
        return [f"# {short(path)}", "", UNREADABLE]
    if doc is None:
        return [*head, "frontmatter が壊れている。直すときは、全部の項目と本文を書く", "", fence(short(path), tree.read(path) or "")]
    status, stale_after = pages.state_of(doc, session.config)
    closed, shut = pages.closed(doc), session.shut.get(scope_of(path))
    if shut and status != "deprecated":  # 一覧や画面と、同じ呼び名にする
        closed, stale_after = True, ""
    label = pages.label(status, pages.is_stale(stale_after, session.now), closed)
    written, user = pages.generated_of(doc)
    own = pages.closed(doc)  # このページだけを「使わない」にした記録が、scope の分より先
    gone = pages.closed_of(doc) if own else {**shut} if shut else {}
    head.append(f"状態: {label}" + (f"({gone['closed_at'][:10] or '日付なし'}、{_person(gone['closed_user'])} が決めた)" if closed else "") + (f"(期限 {stale_after[:10]})" if stale_after else "") + (f" / 書いた人: {_person(user)}({written:%Y-%m-%d})" if written and user else ""))
    if shut and not own:
        head.append(f"scope {scope_of(path)} ごと、使わないことにしてある({gone['closed_at'][:10]}、{_person(gone['closed_user'])} が決めた)。検索にも見直しにも出ない。理由は下の closed_why。また使えるようにするのは、人(`wiki_admin.py open-scope`)")
    elif own:
        head.append("使わないことにしたページで、検索にも見直しにも出ない。理由は下の closed_why。また使うなら、人に聞いてから、`reopen` の区切りを渡す")
        if shut:
            head.append(f"scope {scope_of(path)} も、使わないことにしてある({shut['closed_at'][:10]}、{_person(shut['closed_user'])} が決めた)。`reopen` だけでは、検索に出ない。scope を開けるのは、人(`wiki_admin.py open-scope`)")
    if label in ("下書き", "要再確認") and session.registered and session.user and (session.config["confirm_by"] == "self" or session.user.lower() not in pages.authors_of(doc)):
        head.append("この主張を自分の作業で確かめられたら、wiki-ingest スキルの verify で記録を足せる")
    if when := one_line(text_of(doc.get(X_RECHECK_WHEN))):
        head.append(f"下の recheck_when に当てはまることが、もう起きていれば、要再確認と同じに扱う({len(when)} 文字)")
    if against := rivals().get(path):
        head.append(f"⚠️ 決着していない矛盾: {pointed_out(against)}")
    question = "" if closed or shut else one_line(text_of(pages.question_of(doc).get("text")))
    if question and not quiet:
        _remind(session, path)
    if odd := pages.odd_status(doc):
        head.append(f"status に、この wiki が知らない値「{odd[:40]}」が書いてある。確定とみなさない")
    elif label == "未点検":
        head.append("だれが何を根拠に書いたかの記録が無い。正しいとみなさない")
    fields = {"type": text_of(doc.get("type")), "title": text_of(doc.get("title")), "description": text_of(doc.get("description")), "tags": ", ".join(strings_of(doc.get("tags"))),
              "keywords": ", ".join(strings_of(doc.get(X_KEYWORDS))), "confidence": text_of(doc.get(X_CONFIDENCE)), "valid_days": str(doc.get(X_VALID_DAYS) or ""),
              "recheck_when": one_line(text_of(doc.get(X_RECHECK_WHEN))), "closed_why": gone.get("closed_why", ""), "question": question}
    body = [*(f"{k}: {v}" for k, v in fields.items() if v), "---", pages.clean_text(doc.body, fields["title"])]
    sources = [f"[^{text_of(s.get('id'))}]: {text_of(s.get('title'))} — {pages.source_at(path, text_of(s.get('resource'))).lstrip('/')}" for s in dicts_of(doc.get("sources"))]
    out = [*head, "", fence(short(path), "\n".join(body))]
    if sources:  # 本文と同じ囲みに入れると、直すときに、本文の続きとして写される
        out += ["", "このページの根拠(本文では [^名前] で引用する。この一覧はスクリプトが付けるので、本文に写さない):", fence(f"{short(path)} の根拠", "\n".join(sources))]
    unused = [u for u in strings_of(doc.get(X_UNUSED)) if pages.EVIDENCE_RESOURCE_RE.match(u)]
    if unused:
        out += ["", "まだ文章に使われていない根拠(引用するときは、ファイルの名前を [^名前] に書く):", *(f"- {u.lstrip('/')}" for u in unused)]
    return out


# ---------------------------------------------------------------------------
# 一覧と履歴(頼まれたときだけ)
# ---------------------------------------------------------------------------

# 一覧で選べる状態。closed は、まとめ先の無い廃止(「使わない」)を指す、ここだけの名前
STATE_NAMES = {"draft": "下書き", "stable": "確定", "stale": "要再確認", "unchecked": "未点検", "deprecated": "廃止", "closed": "使わない"}


def listing(session: Session, scope: str = "", state: str = "", kind: str = "", user: str = "") -> str:
    with session.index() as index:
        nothing = {"status": "unchecked", "stale_after": "", "superseded_by": "", "title": "(題名を読めない)", "type": "?", "user": "", "updated": "", "closed_why": "", "odd": ""}
        metas = {**index.all(), **{p: pages.as_closed(nothing, session.shut.get(scope_of(p))) for p in index.unreadable()}}
    rows: dict[str, list[str]] = {}
    count = 0
    for path, meta in sorted(metas.items()):
        label = pages.label(meta["status"], pages.is_stale(meta["stale_after"], session.now), pages.is_closed(meta["status"], meta["superseded_by"]))
        if (scope and scope_of(path) != scope) or (kind and meta["type"].lower() != kind.lower()) or (user and meta["user"].lower() != user.lower()):
            continue
        if label != STATE_NAMES[state] if state else meta["status"] == "deprecated":
            continue
        count += 1
        why = f" — 理由: {meta['closed_why']}" if label == STATE_NAMES["closed"] and meta["closed_why"] else ""
        odd = f" / status: {meta['odd']}" if meta["odd"] else ""
        rows.setdefault(scope_of(path), []).append(f"- {meta['title']} — {short(path)}({label}{odd} / {meta['type']} / {meta['user'] or '?'} / {meta['updated'][:10] or '?'}){why}")
    lines = [f"{count} ページ"]
    for name in sorted(rows, key=lambda n: (n != COMMON, n)):
        lines += ["", f"## {name}", *rows[name]]
    return with_heading(session, "\n".join(lines), listed=True)


def history(session: Session, name: str = "", count: int = 20) -> str:
    session.open()
    commit = session.repo.view()
    if not commit:
        return with_heading(session, "履歴が無い")
    path = [page_path(name)] if name else []
    text = session.repo.log(f"-n{min(max(count, 1), 200)}", "--date=short", "--format=%x01%ad%x02%an%x02%s%x02%b", commit, "--", *(path or ["."]))
    rows = []
    for chunk in text.split("\x01")[1:]:
        when, who, what, body = (chunk.split("\x02", 3) + [""] * 3)[:4]
        where = some_of(p for p in places(what, body) if [page_path(p)] != path)  # 1 行目は題名なので、`show` に渡す場所を添える
        rows.append(f"- {when} {one_line(who)}: {one_line(what)}" + (f" — {where}" if where else ""))
    return with_heading(session, "\n".join(rows) or "履歴が無い", listed=True)


# ---------------------------------------------------------------------------
# 点検と、見直しの候補
# ---------------------------------------------------------------------------

# 下の関数の tip と main は、公開済みの先端と、その木。もう読んであれば渡す(その先端を読めなければ、失敗にする)。渡さなければ、ここで読む

def _commits(session: Session, tip: str | None, *args: str) -> list[tuple[dict[str, str], list[str]]]:
    """コミットごとの (末尾の行, 変わったファイル)。"""
    known, tip = bool(tip), tip or session.repo.tip()
    form = f"%x01%(trailers:key=Wiki-Review,valueonly,separator=%x2C)%x02%(trailers:key=Wiki-Change,valueonly,separator=%x2C)%x02%cI%x02%(trailers:key={UNREVIEWED},valueonly,separator=%x03)%x02"
    text = session.repo.log(f"--format={form}", "--name-only", "--no-renames", "-z", *args, tip, "--", BUNDLE, check=known) if tip else ""
    out = []
    for chunk in text.split("\x01")[1:]:
        review, change, at, unread, files = (chunk.split("\x02", 4) + [""] * 4)[:5]
        out.append(({"review": review.strip(), "change": change.strip(), "at": at.strip(), "unread": unread.strip()}, [f.strip("\n") for f in files.split("\0") if f.strip("\n")]))
    return out


def lint_findings(session: Session, with_evidence: bool = True, page: Callable[[str, str], list[Finding]] | None = None, main: Tree | None = None) -> list[Finding]:
    """page は check_tree に渡すもの。"""
    if main is None:
        session.open()
        main = Tree(session.repo, session.repo.tip())
    found = check_tree(main, session.config, session.now, with_evidence, page)
    try:
        found += custom.problems(custom.read(session.repo), main.scopes())
    except Unreadable as e:
        found.append(Finding(WARN, f"{RULES_BRANCH} ブランチ", str(e)))
    for info, files in _commits(session, main.commit, "--diff-filter=MD", "-n", "2000"):
        for path in files:
            if is_evidence(path) and not info["change"]:
                found.append(Finding(WARN, short(path), "根拠が、後から直接書き換えられたか消された"))
    return found


def lint(session: Session) -> str:
    return with_heading(session, render_findings(lint_findings(session)), listed=True)


# 審査と同じ目で見る
JUDGE = "根拠と読み比べ、合わない文を直す。合っていれば seen。置き場所が逆なら move も"
# 書いた本人の verify を数えない wiki では、頼まない
OWN = "書いた本人なので verify はできない。根拠と読み比べ、合っていれば seen、違えば page で直す"
# 1 ページに並べる、似たページの数(書くときに知らせるのと同じ)
MAX_TWINS = 5


def candidates(session: Session, top: int | None = None, findings: list[Finding] | None = None, tip: str | None = None, auto: bool = False) -> list[tuple[str, list[tuple[str, str]]]]:
    """見直した方がよいページを、(パス, [(理由, すること), …]) で、急ぐ順に。findings は、もう点検してあれば、その結果(lint_findings)。auto は、人が見ていない見直しか。

    理由ごとに集める。理由の中では、長く見ていないものを先にし、同じページばかりが挙がらないようにする。
    理由をまたいでも、前の見直しで見たページは、まだ見ていないページより後にする(期限切れなどは、見ただけでは無くならず、くり返し候補に戻る)。
    1 つのページには、当てはまる理由を全部付ける。「見た」印は理由ごとではないので、1 つしか知らせないと、残りは見ないまま候補から外れる。
    """
    config, now = session.config, session.now
    recheck = days(config["maintain_recheck_days"])
    with session.index() as index:
        metas, unreadable = index.all(), [p for p in sorted([*index.unreadable(), *index.others()]) if scope_of(p) not in session.shut]
    latest = format_time(now + CLOCK_SKEW)
    for meta in metas.values():  # 時計の進んだ PC が付けた「見た」印で、何年も隠れないように
        meta["seen"] = "" if meta["seen"] > latest else meta["seen"]
    live = {p: m for p, m in metas.items() if m["status"] in ("draft", "stable")}
    seen_before: dict[str, str] = {}  # 候補にしたページと、前の見直しで見た日時(まだなら空)
    reasons: dict[str, list[tuple[str, str]]] = {}
    groups: list[list[str]] = []

    def looked(meta: dict) -> str:
        since = meta["stale_after"] if pages.is_stale(meta["stale_after"], now) else meta["updated"]
        return meta["seen"] if meta["seen"] > since else ""

    def collect(rows: Iterable[tuple[str, str, str]], skip_seen: bool = True) -> None:
        group: list[str] = []
        told: set[str] = set()
        for path, why, what in rows:
            meta = metas.get(path)
            seen = parse_time(meta["seen"]) if meta else None
            if path in told or scope_of(path) in session.shut or (meta and meta["status"] == "deprecated") or (skip_seen and seen and now - seen < recheck):
                continue
            told.add(path)
            if path not in reasons:
                seen_before[path] = looked(meta) if meta and skip_seen else ""
                group.append(path)
            reasons.setdefault(path, []).append((why, what))
        groups.append(group)

    def oldest(found: Iterable[str]) -> list[str]:
        return sorted(found, key=lambda p: (live[p]["seen"] or live[p]["updated"], p))

    def check(path: str, otherwise: str) -> str:
        return OWN if config["confirm_by"] == "other" and session.user.lower() in metas[path]["authors"] else otherwise

    def fix(path: str, message: str) -> str:
        if "wiki_admin.py purge" in message:
            return "人に伝える(消せるのは、wiki-manage スキルの purge)"
        misplaced = check_page_path(path, config)
        if misplaced and path in unreadable:  # 名前のために page も、中身のために move も retire もできない
            return "根拠を取れることだけを、決まりに合う新しい場所に page で書く。元のファイルは人に伝える(消せるのは、wiki-manage スキルの purge)"
        if message == BAD_LIMIT and path in metas and metas[path]["status"] == "stable":  # 下書きには書けない項目。確かめた記録から決め直す。seen では消えない
            return check(path, "確かめ直して verify").replace(OWN, "書いた本人なので verify はできない。ほかの人が確かめるまで残る(文章が違っていれば page で直す)")
        return "move で、決まりに合う場所へ移す" if message in misplaced else "page で直す"

    def alike_to(path: str) -> str:
        shown, rest = earlier[path][:MAX_TWINS], len(earlier[path][MAX_TWINS:])
        return f"{'、'.join(map(short, shown))}{f' ほか {rest} ページ' if rest else ''} と同じ話題かもしれない"

    def linked(path: str) -> list[str]:
        """似ているページを辿って着くページの全部(どのページから辿っても同じ)。1 回の下書きに収まらない数なら、空。"""
        found = [path]
        for one in found:
            found += [p for p in near[one] if p not in found]
            if len(found) > config["max_pages_per_save"]:
                return []
        return found

    def merge(path: str) -> str:
        together, more = linked(path), ""
        if len(together) > 2:
            last = reduce(lambda a, b: which_stays(a, b, live, config, now)[0], together)
            if all(can_merge(p, last, config) for p in together if p != last):
                more = f"({len(together)} ページが続けて似ている。ほかの組も同じ話題なら、1 つの下書きで、最後に残す {short(last)} へまとめる)"
        stays = [(other, *which_stays(path, other, live, config, now)) for other in earlier[path][:MAX_TWINS]]
        if len(stays) > 1:
            kept = "、".join(f"{short(other)} となら {short(stay)}({why})" for other, stay, why in stays)
            return f"それぞれと読み比べ、同じものがあれば、残す方に足りない事実を足し、もう一方を retire{more}。残すのは、{kept}。どれとも別なら seen"
        other, stay, why = stays[0]
        return f"読み比べ、同じなら、残す {short(stay)}({why})に足りない事実を足し、{short(other if stay == path else path)} を retire{more}。別なら seen"

    unjudged = unreviewed(session, metas, tip)
    broken = [(page_path(f.where), f) for f in (lint_findings(session, with_evidence=False) if findings is None else findings) if f.level == ERROR]
    collect(((p, f"点検のエラー: {one_line(f.message)}", fix(p, f.message)) for p, f in broken
             # 質問の形の誤りは、人が答えて質問が外れると無くなる。知らない status は、人がいる作業でだけ直せる
             if is_page(p) and not (auto and (f.message.startswith(X_QUESTION) or f.message == BAD_STATUS))), skip_seen=False)
    if findings is None and not auto:  # 根拠を全部読むので、人が頼んだ見直しでだけ見る。自動の見直しでは、点検のエラーとして人に伝わる
        collect(((p, f"根拠 {short(raw)} に、鍵か個人の情報らしいもの({kinds})がある", "根拠を show で読み、本物かを見る(値は、どこにも書かない)。本物なら、場所だけを人に伝える(消せるのは、wiki-manage スキルの purge。鍵なら、先に使えなくする)。"
                  + ("違えば、何もしない(引用しているページが無いので、seen は付けられない)" if p == raw else "違えば seen"))
                 for p, raw, kinds in _leaks(session, live)), skip_seen=False)
    # 人の答えで決まることは、人が見ていない見直しでは、何度見ても決まらない
    decided = {p: m for p, m in live.items() if not (auto and m["question"])}
    if not auto:
        collect(((p, ASK, f"show で question を読み、{HOW_TO_ASK}。多くて 3 問を、1 回にまとめる。答えがあれば、{WRITE_ANSWER}。「分からない」なら、seen を付けずに残す") for p in oldest(live) if live[p]["question"]), skip_seen=False)
    collect((p, "審査を通らずに入った", JUDGE)
            for p in oldest(p for p, at in unjudged.items() if p in live and live[p]["seen"] <= at))
    collect(((p, "まだ文章に使われていない根拠がある", "根拠を読み、文章に足すか、要らなければ seen") for p in oldest(decided) if live[p]["unused"]), skip_seen=False)
    collect((p, "⚠️ 矛盾 が残っている", "印に別のページへのリンクがあれば、そのページも読む。版や環境の違いなら、条件を付けて両方を残す。違うなら、確かめて決着させる。決められなければ question") for p in oldest(decided) if live[p]["contradictions"])
    # 期限の後に見たものは後ろへ。まだ見ていないものは、期限の古い順
    stale = [p for p, m in live.items() if m["status"] == "stable" and pages.is_stale(m["stale_after"], now)]
    held = {p for p in stale if auto and pages.within(live[p]["auto_until"], now)}  # 自動の分を重ねても、期限は延びない。人の見直しに残す
    stale = [p for p in stale if p not in held]
    stale.sort(key=lambda p: (live[p]["seen"] if live[p]["seen"] > live[p]["stale_after"] else "", live[p]["stale_after"], p))
    collect((p, "期限が切れた(要再確認)", check(p, "確かめ直して verify。合わなければ page で直す")) for p in stale)
    # 書くときに知らせるのと同じ近さで拾う。つながらない間に書いた分のように、書くときに比べられなかった組もある
    near = alike(live, config["similar_threshold"], lambda one, two: can_merge(one, two, config))
    # 後から書かれた方に、先にあった似たページを並べる。どの組も 1 回だけ挙がり、「見た」印が付けば、その時にあった相手とは比べ終わっている
    turn = {p: i for i, p in enumerate(sorted(sorted(near, reverse=True), key=lambda p: live[p]["updated"]))}
    earlier = {p: found for p, others in near.items() if (found := [other for other in others if turn[other] < turn[p]])}
    collect((p, alike_to(p), merge(p)) for p in oldest(p for p in earlier if p in decided))
    waiting = [p for p in oldest(live) if live[p]["status"] == "draft" and (written := parse_time(live[p]["updated"])) and now - written > recheck]
    if not auto:  # 自動の見直しでは、下書きを確かめても確定にできない。AI の費用だけがかかる(下の「きっかけ」も同じ)
        collect((p, "下書きのまま、だれも確かめていない", check(p, "確かめて verify。確かめられなければ seen")) for p in waiting)
    leave = {p for p in stale if auto and config["min_verifications"] > 1}  # 自動の分だけでは期限が延びないことがある。見た印を付けると、人の見直しから隠れる
    collect((p, "確かめ直すきっかけが書いてある", "show で recheck_when を読み、もう起きたかを確かめる(版の一覧などを見る)。起きていれば、確かめ直して、合っていれば verify"
             + ("、違っていれば page。seen は付けない(人の見直しに残す)" if p in leave else " と seen、違っていれば page。まだなら seen"))
            for p in oldest(live) if live[p]["recheck_when"] and p not in held and not (auto and live[p]["status"] == "draft") and (written := parse_time(live[p]["updated"])) and now - written > recheck)
    # 急がない。一度でも見直したページは、残すと決めたものなので、挙げない
    used = used_tags(live)
    broad = broad_tags(used, live)
    collect((p, f"広すぎるタグ {'、'.join(f'`{t}`({used[t]}/{len(live)} ページ)' for t in found)}", "中身に合う、細かい名前のタグに替える(tags の行だけの page)。ほかにタグがあれば、外すだけでもよい。このままでよければ seen")
            for p in oldest(decided) if not live[p]["seen"] and (found := [t for t in broad if t in live[p]["tags"]]))
    # 「見た」印を付けられず、片付くまで挙がり続けるので、最後にする
    collect(((p, "ページの形になっていない(探しても出ない)", fix(p, "") if check_page_path(p, config) else "根拠を取れることだけを、page で全部の項目から書き直す。要らないものなら、人に伝える") for p in unreadable if p not in reasons), skip_seen=False)
    # 最近入ったページから少しだけ抜き取り、審査が効いているかを見る。ほかの候補が多くても、枠を残す
    recent = sorted((p for p, m in live.items() if p not in seen_before and p not in held and (not m["seen"] or m["seen"] < m["updated"] <= latest)), key=lambda p: live[p]["updated"], reverse=True)
    limit = top or config["maintain_items"]
    samples = recent[:min(config["maintain_samples"], limit)]
    room = max(limit - min(len(samples), limit // 4), 1)
    # どの理由からも最低 1 件は出し、残りを急ぐ順に埋める。前に見たものは、その後に、見たのが古い順
    first = {g[0] for g in [g for g in groups if g][:room]}
    rest = sorted((path for g in groups for path in g if path not in first), key=lambda path: seen_before[path])[:max(room - len(first), 0)]
    chosen = first.union(rest)
    kept = [(path, reasons[path]) for g in groups for path in g if path in chosen]
    return [*kept, *((path, [("最近入ったページの抜き取り", JUDGE)]) for path in samples)][:limit]


def _leaks(session: Session, live: dict[str, dict]) -> list[tuple[str, str, str]]:
    """鍵か個人の情報らしいものがある根拠と、それを引用しているページの 1 つ(無ければ、根拠そのもの)と、見つけたものの種類。根拠が付いた後に、人が頼んだ見直しで見終えたページは、もう確かめたとみなす。取り寄せられない根拠は、点検が知らせる。"""
    tree = session.open()
    found = {}
    for path, text in tree.read_many([p for p in tree.paths() if is_evidence(p) and p.endswith(".md")]).items():
        if kinds := dict.fromkeys(f.message.split("らしいものがある", 1)[0] for f in check_text(short(path), text)):
            found[path] = "、".join(kinds), text
    if not found:
        return []
    cites: dict[str, list[str]] = {}
    seen: dict[str, str] = {}
    for path, text in tree.read_many(live).items():
        doc = Doc.parse(text)
        seen[path] = text_of(doc.get(X_SEEN_BY_PERSON))
        for entry in dicts_of(doc.get("sources")):
            cites.setdefault(pages.source_at(path, text_of(entry.get("resource"))), []).append(path)
    out = []
    for raw, (kinds, text) in sorted(found.items()):
        try:
            at, _ = pages.generated_of(Doc.parse(text))
        except YamlError:
            at = None
        page = min(cites.get(resource_of(raw), []), default="")
        if not (page and at and seen[page] > format_time(at)):
            out.append((page or raw, raw, kinds))
    return out


def unreviewed(session: Session, metas: dict[str, dict], tip: str | None = None) -> dict[str, str]:
    """今の文章が審査を通らずに入ったページと、入った時刻。"""
    out: dict[str, str] = {}
    judged: set[str] = set()
    for info, files in _commits(session, tip):
        if info["review"] == "not-needed" or info["review"].startswith("verify-pass"):  # 文章を変えていない書き込み(審査したのは、確かめた記録だけ)は、文章の審査の有無を決めない
            continue
        only = info["unread"].split("\x03")
        for path in [f for f in files if f not in only]:  # ほかのページの直しと一緒に触れただけのページも、前の書き込みで決める
            # 新しい順に見て、今の文章を入れた書き込みだけで決める
            if path not in judged and is_page(path) and not info["review"].startswith("pass"):
                at = parse_time(info["at"])
                out[path] = format_time(at) if at else ""
            judged.add(path)
    # 場所を移すだけなら審査は要らないので、移した先には、文章を入れた書き込みが無い。元の場所の案内を辿って、移した先のこととして数える
    for path, at in list(out.items()):
        target, passed = path, {path}
        while target in metas and metas[target]["status"] == "deprecated" and metas[target]["superseded_by"]:
            target = path_of_resource(metas[target]["superseded_by"])
            if target in judged or target in passed:
                break
            passed.add(target)
        else:
            out.setdefault(target, at)
    return out


def maintain(session: Session, top: int | None = None) -> str:
    auto = unattended()
    rows = candidates(session, top, auto=auto)
    lines = [f"見直すページ {len(rows)} 件(急ぐ順)"] + [f"{i}. {short(path)}" + "".join(f"\n   理由: {why}\n   すること: {what}" for why, what in found) for i, (path, found) in enumerate(rows, 1)]
    text = "\n".join(lines) if rows else "見直すページは無い"
    if auto:  # ここでは聞けない。人が頼んだ見直しで聞く
        with session.index() as index:
            waiting = sum(1 for m in index.all().values() if m["question"] and m["status"] in ("draft", "stable"))
        text += f"\n\n人の答えを待っているページ {waiting} 件(ここでは聞かない)" if waiting else ""
    return with_heading(session, text, listed=bool(rows))


# ---------------------------------------------------------------------------
# 状態と決まり
# ---------------------------------------------------------------------------

def _behind(session: Session) -> str:
    """前に取り込めなかったなら、もう一度だけ試す。それでも取り込めていなければ、その理由。つながらなかった直後は、待たせないように休む。"""
    repo = session.repo
    if not repo.state().get("unsynced"):
        return ""
    if not offline(repo):
        with suppress(Busy), repo.lock(timeout=3):
            problem = catch_up(repo, session.config, session.now)
            return f"最新を取り込めない: {one_line(problem.splitlines()[-1])}" if problem else ""
    return "前に取り込んだとき、できなかった。少したってから、もう一度見る"


def _can_write(session: Session) -> str:
    repo = session.repo
    if not (session.registered and session.user):
        return "いいえ(この人は登録していない)"
    if not repo.rewritten() and not repo.exists():
        return "確かめられていない(まだ取り込んでいない)"
    behind = "" if repo.rewritten() else _behind(session)
    if repo.rewritten():
        return f"いいえ({HALTED})"
    if behind:
        return f"確かめられていない({behind})"
    if said := repo.unwritable():
        return f"いいえ(書く権限が無いか、GitHub にログインしていない。git の返事: {one_line(said)})"
    return "はい" if repo.writable() or not repo.tip() else "確かめられていない(送る方から、はっきりした返事が無い)"


def status(session: Session) -> str:
    waiting = Outbox(session.repo).load()
    lines = [
        f"wiki: {wiki_key(session.url)}", f"scope: {session.scope or '(決めていない。common だけを使う)'}", f"使う人: {session.user or '(未設定)'}",
        f"書けるか: {_can_write(session)}",
        f"新しいページの書き方: {setup.WRITE_NAMES[session.write]}({session.write_from})",
        f"出すとき: {'頼んだとき(submit)' if session.manual else '書き終わるたび'}",
        f"自分から使う所: {'PC 全体' if session.person.get('everywhere') else '設定を置いたプロジェクトだけ'}" + (f"(このフォルダの設定: {session.rule['path']}{' では使わない' if session.rule.get('off') else ''})" if session.rule else ""),
        f"まだ出していない書き込み: {len(waiting)} 件" + ("(登録していないので、出さずに残してある。要らなければ `discard <番号>` で消す)" if waiting and not session.registered else ""),
        *(f"- {(c.get('draft') or {}).get('id') or c['id']}: {names_of(c)}" for c in waiting),
    ]
    return "\n".join([*lines, "", *left_behind(session, 0)]).rstrip()


CONFIRMED = {"other": "書いた人とは別の人の AI が、確かめた記録を付けたとき", "self": "書いたときとは別の作業で、確かめた記録を付けたとき(書いた本人でもよい)"}
GUIDES = {"query": ("query",), "delegate": ("delegate", "conditions"), "ingest": ("conditions", "ingest", "schema"), "review": ("review",), "maintain": ("maintain", "conditions", "ingest", "schema")}


WRITES = {"auto": "自動。書いてよいかは聞かない。中身に迷った所だけを、下書きの前に聞く", "ask": "頼まれたときだけ書く",
          "propose": "提案。新しいページは、先に聞かずに下書きを `save` に渡す。人に選んでもらうよう `state: ask` が返るので、中身に迷った所も、そこで一緒に聞く。今あるページの直しで迷ったら、先に聞く"}
ASKED = "人に頼まれた。「頼まれて書くとき」から始める"
MYSELF = "裏には任せずに、下のとおりに自分で書く(人が見ていない実行か、人に頼まれた作業なので、任せても早くならない)。"


def guide(session: Session, name: str, asked: bool = False) -> str:
    """決まりの本文と、その時点の種類・タグ・scope・上限。"""
    myself = name == "delegate" and (asked or unattended())
    name = "ingest" if myself else name
    names = [*(["asked"] if name == "ingest" and asked else []), *GUIDES[name]]
    text = "\n\n".join([*([MYSELF] if myself else []), *((RULES_DIR / f"{n}.md").read_text(encoding="utf-8").strip() for n in names)])
    if name == "query":  # 方針は、書くときのもの
        return with_heading(session, text)
    if name != "review":
        session.require_writable()
        if name != "maintain" and session.write == "ask" and not asked:
            raise WikiError(ONLY_ASKED, state="off")
        session.require_permission()
    if name in ("review", "delegate"):  # 判定するか、選ぶだけなので、ページの形も、今の wiki の様子も要らない
        return with_heading(session, "\n\n".join(filter(None, [text, "\n".join(session.policies(session.writable_scopes())).strip()])))
    config = session.config
    with session.index() as index:
        metas = index.all()
    allowed, note = session.writable_scopes(), "(このプロジェクトには scope の設定が無い)" if not session.scope else f"(このプロジェクトの scope {session.scope} は、使わないことにしてある)" if session.scope in session.shut else ""
    if name == "maintain":  # 置き場所の間違いを直すために、どの scope へも移せる
        allowed, note = [s for s in dict.fromkeys([COMMON, *session.open().scopes()]) if s not in session.shut], "(見直しの下書きでは、どの scope にも置ける)"
    tags, count, policies = used_tags(metas), sum(1 for m in metas.values() if m["status"] != "deprecated"), "\n".join(session.policies(allowed)).strip()
    counted = {p: m for p, m in metas.items() if m["status"] in ("draft", "stable")}  # 点検・見直しと同じ数え方
    broad = broad_tags(used_tags(counted), counted)
    folders: dict[str, int] = {}
    for path in (p for p in metas if scope_of(p) not in session.shut):
        folder = short(path).rpartition("/")[0]
        if scope_of(path) in allowed and all(map(SLUG_RE.match, folder.split("/"))):
            folders[folder] = folders.get(folder, 0) + 1
    scopes, mark = "、".join(f"`{s}/`" for s in allowed), new_mark()
    place = place_for(mark)
    many = f"。{config['min_verifications']} 人分の記録が要る(同じ人は 1 人と数える)" if config["min_verifications"] > 1 else ""
    live = [
        "# 今の wiki", "",
        *([f"- 書き方: {ASKED if asked else WRITES[session.write]}"] if name == "ingest" else []),
        *(["- 動かし方: 自動(人が見ていない)。`verify` は、一度確定したページの期限を延ばすだけで、下書きは確定にしない"] if name == "maintain" and unattended() else []),
        f"- 新しいページを置ける所: {scopes}{note}",
        f"- 今あるフォルダ: {', '.join(f'{f}({n})' for f, n in sorted(folders.items(), key=lambda i: -i[1])[:30]) or 'まだ無い'}",
        *session.kinds(),
        f"- 確定になるのは: {CONFIRMED[config['confirm_by']]}{many}",
        f"- 使われているタグ(表記をそろえるための一覧): {', '.join(f'{t}({n})' for t, n in sorted(tags.items(), key=lambda i: (-i[1], i[0]))) or 'まだ無い'}",
        *([f"- 広すぎるので、新しく付けないタグ: {'、'.join(f'`{t}`' for t in broad)}"] if broad else []),
        f"- 上限: 1 回 {config['max_pages_per_save']} ページ、1 ページ {config['max_page_lines']} 行、title {TITLE_MAX} 文字、description {DESCRIPTION_MAX} 文字、タグ 1〜{config['max_tags']} 個、"
        f"keywords {config['max_keywords']} 個(1 つ {KEYWORD_MAX} 文字)、recheck_when {RECHECK_MAX} 文字、why {WHY_MAX} 文字、question の text {QUESTION_MAX} 文字、決着していない矛盾 {config['max_contradictions']} 件、根拠 1 件 {config['max_evidence_chars']} 文字、パスは {DEPTH_MAX} 段まで、ページと根拠の名前は 1 つ {config['max_name_length']} 文字",
        f"- 下書きの合い言葉: `{mark}`(1 行目は `===== <合い言葉> draft {ENCODING_CHECK}`)",
        *([f"- 下書きを置くファイル: `{place}`"] if place else []),
    ]
    # 見本を写しても、だれも知らない合い言葉になるように、見本の中も替えて出す
    return with_heading(session, text.replace(SAMPLE_MARK, mark) + "\n\n" + (f"{policies}\n\n" if policies else "") + "\n".join(live))


def clean_words(words: list[str]) -> list[str]:
    return [w for w in (unmangle(w).strip() for w in words) if w]
