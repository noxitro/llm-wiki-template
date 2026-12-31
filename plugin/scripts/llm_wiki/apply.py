"""変更(操作の束)を、ある時点の木に当てる。

書き込みは、コミットではなく操作として持つ。公開のたびに、その時点の最新へ当て直すので、
先にほかの人が何を入れていても、git の載せ直し(rebase)は要らない。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Iterable

from . import pages
from .check import QUESTION_MAX, Refusal, merge_problem
from .common import (BUNDLE, CLOCK_SKEW, EVIDENCE_TYPE, HIDDEN_RE, HOME_PAGE, INDEX, X, X_AUTO, X_CLOSED, X_CONFIDENCE, X_CREATED, X_EVIDENCE, X_FROM, X_KEYWORDS, X_KIND, X_PURGED, X_QUESTION, X_READ,
                     X_RECHECK_WHEN, X_SEEN, X_SEEN_BY_PERSON, X_SESSION, X_UNUSED, X_USER, X_VALID_DAYS, X_WITH, format_time, is_evidence, one_line, parse_time, resource_of, scope_of, short)
from .frontmatter import Doc, YamlError, dicts_of, list_of, strings_of, text_of
from .repo import Tree, Unreadable, run_git

EVIDENCE_ORDER = ("type", "title", "generated", "sources", X_KIND, X_FROM)
# 項目ごとに 3 方向で合わせるもの。文章とみなすのは TEXT_FIELDS(変えたら、前の確認は数えない)
TEXT_FIELDS = {"type": "type", "title": "title", "description": "description", "confidence": X_CONFIDENCE, "recheck_when": X_RECHECK_WHEN}
LIST_FIELDS = {"tags": "tags", "keywords": X_KEYWORDS}
# 文章を書く・動かす・使わなくする操作。後で出すときにぶつかったら、これだけを黙って外さずに、下書きへ戻す
TEXT_OPS = ("page", "move", "retire", "close", "reopen")


REASONS = {
    "exists": "同じ名前のページが、もうある",
    "text": "読んだ後に、ほかの人が同じ所を変えた",
    "moved": "ページが移っている",
    "gone": "ページが無くなっている",
    "closed": "「使わない」にしたページ。直すか、また使うなら、人に聞いて、`reopen` の区切りを一緒に渡す",
    "shut": "「使わない」にした scope なので、新しいページを置くことも、ここへまとめることもできない。ほかの場所にするか、人に聞く(`wiki_admin.py open-scope` で、また使える)",
    "stay": "今の記録では、このまとめ方が決まりに合わない",
    "asked": "まとめる 2 つのページの両方に、答えの出ていない、人への質問が残っている。1 つのページには、1 つしか残せない",
    "needs": "読んだ時に重なっていた、まだ公開していない書き込みが、今は無い(下書きに戻したか、取り消した)",
}


class Conflict(Exception):
    """自動では合わせられない。"""

    def __init__(self, reason: str, path: str, target: str | None = None, refused: Refusal | None = None, other: str = "") -> None:
        super().__init__(reason)
        self.reason = reason  # REASONS のどれか
        self.refused = refused  # stay のときの、理由と直し方
        self.other = other  # asked のときの、もう一方の質問が付いているページ
        self.path = path
        self.target = target or path
        self.kind = ""  # ぶつかった操作の種類
        self.source = path  # その操作のページ(まとめる先でぶつかったときは、path と違う)
        self.done = False  # 移す・まとめる先が同じで、ほかの人がもう済ませていた

    def describe(self) -> str:
        return f"{short(self.path)}: {REASONS[self.reason]}" + (f"。{self.refused.why}" if self.refused else "") + (f"(今の場所: {short(self.target)})" if self.target != self.path else "")


class Outcome:
    def __init__(self) -> None:
        self.touched: list[str] = []
        self.created: list[str] = []
        self.rewritten: list[str] = []
        # 行き先の無くなったリンクだけを直したページ(文章は変わらないので、確かめた記録はそのまま数え、これだけなら審査も要らない)
        self.relinked: list[str] = []
        self.retired: list[str] = []
        # 確かめた記録で「確定」に変わったページ(下書きからと、要再確認から)→ その前に確かめてあった人と日時(pages.confirmed)。確定のままの延長は入らない
        self.settled: dict[str, dict[str, datetime]] = {}
        # 知らない status を決め直したページ → 前の値
        self.odd: dict[str, str] = {}
        self.evidence: list[str] = []
        # 実際に変わったこと。操作に、呼び名(`did`。publish.VERBS のどれか)を添えたもの。頼まれたのと違う所に入れたら、場所もその方。コミットの文と、公開した後の返事には、これだけを並べる
        self.did: list[dict] = []
        self.conflicts: list[Conflict] = []
        # 送り直しで外した操作(確かめた記録と、見直した印)
        self.dropped: list[dict] = []
        # 当てる前からそうなっていて、何も変えなかった操作(「使わない」にする・やめる)
        self.vain: list[dict] = []
        # 送り直しで、文章が入らなかった。片方のページだけを入れると、ページの間で移した事実が消えるので、変更の全部を入れない
        self.unfit = False
        self.notes: list[str] = []
        # ページに残っていた、人への質問を、外すか残すかと、違っているときの直し方。審査を頼む前に伝える
        self.asks: list[str] = []
        # 公開しようとしたときには、今のページから変わるものが無くなっていた
        self.idle = False

    @property
    def needs_review(self) -> bool:
        """文章を書いた・変えた・消したか、確かめた記録で確定に変わったか。"""
        return bool(self.rewritten or self.retired or self.settled)

    @property
    def restored(self) -> dict[str, str]:
        """文章はそのままで、知らない status を決め直すと確定になるページ → 前の値。審査では、新しいページと同じに、全文を根拠と読み比べる。"""
        return {path: self.odd[path] for path in self.settled if path in self.odd}

    @property
    def checked(self) -> dict[str, str]:
        """確かめた記録を実際に足すページ → その記録で確定になるなら "settle"、そうでなければ "verify"。"""
        return {op["path"]: op["did"] for op in self.did if op["did"] in ("verify", "settle")}

    @property
    def answered(self) -> list[tuple[str, str]]:
        """答えが出たとみなして外した、人への質問(付いていたページと、質問の文)。審査役に見せる。"""
        return [(it["path"], it["text"]) for it in self.did if it["did"] == "answered"]


def maintains(change: dict) -> bool:
    """見直しの作業で書いた変更か。ふだんの作業では、ページの全部は見ていない。"""
    return bool((change.get("draft") or {}).get("maintain"))


def replies(op: dict, change: dict) -> bool:
    """ページに残っている質問への、人の答えを伝える `seen` か。質問を読んだ後に、人がいる作業が渡したときだけ。"""
    return op["op"] == "seen" and bool(op["question"] and op["attended"]) and not change.get("unattended")


def load(tree: Tree, path: str, soft: bool = False) -> Doc | None:
    """ページを読む。無ければ None。frontmatter が壊れていても、本文は落とさない。soft なら、取り寄せられないときも None。"""
    text = tree.read(path)
    if text is None:
        if path in tree and not soft:
            raise Unreadable([path])
        return None
    try:
        return Doc.parse(text)
    except YamlError:
        return Doc({}, text)


def snapshot(doc: Doc, path: str, tree: Tree) -> dict:
    """読んだ時のページの、後で合わせるのに要る部分。"""
    return {
        **{name: text_of(doc.get(key)) for name, key in TEXT_FIELDS.items()},
        **{name: strings_of(doc.get(key)) for name, key in LIST_FIELDS.items()},
        "valid_days": doc.get(X_VALID_DAYS) if isinstance(doc.get(X_VALID_DAYS), int) else None,
        "text": canonical(doc.body, text_of(doc.get("title")), path, tree),
        "sources": [{**e, "resource": pages.source_at(path, text_of(e.get("resource")))} for e in dicts_of(doc.get("sources"))],
    }


def merge_rule(tree: Tree, path: str, target: str, came: dict[str, str], new: set[str], back: set[str], config: dict, now: datetime) -> Refusal | None:
    """path を target にまとめるのが、決まりに合わなければ、その理由と直し方。came は、同じ変更で移すページの、移した先 → 移す前の場所。new は、初めて書くページ。back は、同じ変更で「使わない」をやめるページ。

    比べるのは、変更を当てる前の記録(残す方に文章を足すと、それまでの確認は数えられなくなる)。
    無いページや、もう案内だけになったページは、ここでは何も言わない(当てるときに止まり、そこで正しい直し方が出る)。
    """
    if path in (target, came.get(target)):
        return None
    docs = {page: load(tree, came.get(page, page)) for page in (path, target)}
    docs = {page: pages.reopened(doc, config) if doc and back & {page, came.get(page, page)} and pages.closed(doc) else doc for page, doc in docs.items()}
    if any(page not in new if doc is None else text_of(doc.get("status")) == "deprecated" for page, doc in docs.items()):
        return None
    metas = {page: pages.standing(doc or Doc({}), config) for page, doc in docs.items()}
    return merge_problem(path, target, metas, config, now, came.get(target), docs[target] is None)


def canonical(body: str, title: str, path: str, tree: Tree) -> str:
    """見比べるためにそろえた本文。何度かけても同じになる。"""
    return pages.one_sentence_per_line(pages.rewrite_links(pages.clean_text(body, title), path, tree.__contains__))


class Applier:
    """deferred は、前に出せなかった分の送り直し。文章がぶつかったら全部をやめ、確かめた記録だけなら、根拠を残して続ける。

    loose は、まだ公開しないで、手元で見るための木を作るとき。引用した根拠の題名と、リンクの先を取り寄せられなくても、止まらずに続ける。
    times は、そのときの、ページごとの日時。
    """

    def __init__(self, tree: Tree, change: dict, config: dict, now: datetime, deferred: bool = False,
                 give_up: frozenset[str] = frozenset(), lost: dict[str, dict[str, str]] | None = None, loose: bool = False, times: dict[str, datetime] | None = None) -> None:
        self.tree = tree
        self.change = change
        self.config = config
        self.now = now
        # 書いた時に PC の時計が進んでいても、未来の日時は残さない
        self.saved_at = min(parse_time(change.get("at")) or now, now)
        self.deferred = deferred
        self.give_up = give_up
        self.lost = lost or {}
        self.loose = loose
        self.times = times or {}
        self.outcome = Outcome()
        self.evidence = {pages.stem_of(e["path"]): e for e in change.get("evidence", [])}
        # この変更の page が直す前の、文章の指紋
        self.before: dict[str, str] = {}
        # まとめるために廃止するページの根拠は、残す方のページから引用できる
        self.borrowed: dict[str, dict] = {}
        # まとめてはいけない組と、その理由。文章を足す前の記録で決める
        self.refused: dict[str, Refusal | None] = {}
        # この変更で廃止するページ → まとめる先
        self.going = {op["path"]: self._live(op["to"]) for op in change["ops"] if op["op"] == "retire"}
        # この変更で移してくるページの、移した先 → 移す前の場所
        self.came = {op["to"]: op["path"] for op in change["ops"] if op["op"] == "move"}
        # `question` を渡したが、前からの質問が残っていたので、上書きしなかったページ
        self.kept: list[str] = []
        # まとめて質問が移ったページ → その質問が付いていた、廃止するページ
        self.brought: dict[str, str] = {}
        new = {op["path"] for op in change["ops"] if op["op"] == "page" and op.get("base") is None}
        back = {op["path"] for op in change["ops"] if op["op"] == "reopen"}
        for op in change["ops"]:
            if op["op"] == "retire":
                self.refused[op["path"]] = merge_rule(tree, op["path"], self.going[op["path"]], self.came, new, back, config, now)
                doc = load(tree, op["path"])
                for entry in dicts_of(pages.root_sources(doc, op["path"]).get("sources")) if doc else []:
                    self.borrowed.setdefault(text_of(entry.get("id")), entry)

    def run(self) -> Outcome:
        now, same = self.now, []
        for op in self.change["ops"]:
            self.now, before, told = self.times.get(op["path"], now), dict(self.tree.changes), len(self.outcome.notes)
            try:
                if op["path"] in self.give_up:
                    raise Conflict("text", op["path"])
                if any(i in self.lost for i in op.get("needs") or []):
                    raise Conflict("needs", op["path"], self._home(op))
                done = getattr(self, "_" + op["op"])(op)
            except Conflict as c:
                c.kind, c.source = op["op"], op["path"]
                c.done = c.reason == "moved" and bool(op.get("to")) and self._live(op["to"]) == c.target
                if not self.deferred or op["op"] in TEXT_OPS:
                    self.outcome.conflicts.append(c)
                    if self.deferred:
                        self.outcome.unfit = True
                        break
                    continue
                done = self._leave(op, c)
            if self.tree.changes != before:
                first, *more = done or [{}]
                self.outcome.did += [{**op, "did": op["op"], **first}, *({"op": op["op"], "path": op["path"], **it} for it in more)]
            elif op["op"] == "page" and len(self.outcome.notes) == told:
                same.append(f"{short(op['path'])}: 変わるものが無かった")
        if self.outcome.did:  # 何も変わらなかったときは、まとめて 1 回だけ言う(publish.NOTHING)
            self.outcome.notes += same
        self._tell_asked()
        return self.outcome

    # -- 人への質問

    def _answered(self, op: dict, doc: Doc) -> bool:
        """人への質問に、答えが出たとみなすか。読んだ時に付いていたのと同じ質問で、人がいる作業が `seen` を渡したときだけ。分からなければ、答えは出ていない。

        まとめて移ってきた質問には、移る前のページの `seen` で答える(まとめるときに見る。_retire)。
        """
        there = pages.question_of(doc)
        return bool(there) and replies(op, self.change) and there == op["question"] and op["path"] not in self.brought

    def _to_be_answered(self, path: str, doc: Doc) -> bool:
        """同じ変更の `seen` が、path に残っている質問の答えになるか。まとめるときは、`seen` を当てる前に決めるので、後で当たらないものは数えない。"""
        return any((op["op"], op["path"]) == ("seen", path) and path not in self.give_up and not any(i in self.lost for i in op.get("needs") or [])
                   and self._as_read(op, doc) and self._answered(op, doc) for op in self.change["ops"])

    def _tell_asked(self) -> None:
        """外した質問・付けた質問・直した後も残っている質問を、返事に出す。"""
        for path, text in self.outcome.answered:  # 見直しの `seen` は見終えた印でもあるので、まだ聞いていない質問まで外すことがある
            home = self._live(path)
            left = pages.question_of(load(self.tree, home, soft=True) or Doc({}))
            wait = "(1 ページに 1 つしか残せないので、いま残っている質問に答えが出てから)" if left else ""
            self.outcome.asks.append(f"外す: {short(path)}「{text}」(人の答えがまだなら、`remove seen {short(path)}` で取り消す)")
            self.outcome.notes.append(f"人への質問を外した: {short(path)}「{text}」。`seen` で、答えが出たとみなした。まだなら、`show {short(home)}` で読み直して、同じ文の `question {short(home)}` を渡す{wait}")
        put = {it["path"]: question_text(it) for it in self.outcome.did if it["did"] == "question"}
        self.outcome.notes += [f"人への質問を付けた: {short(path)}「{text}」" for path, text in put.items()]
        alone = self.change.get("unattended")
        unheard, later = ("(人が見ていない実行の `seen` は、答えとみなさない)", "人がいる作業で、") if alone else ("", "")
        ignored = {self._live(op["path"]) for op in self.change["ops"] if op["op"] == "seen"} if alone else set()
        touched = [self._live(op.get("to") or op["path"]) for op in self.change["ops"] if op["op"] in (*TEXT_OPS, "verify", "seen", "question")]
        for path in dict.fromkeys(touched):
            doc = load(self.tree, path, soft=True) if path not in put else None
            if not doc or not (asked := pages.question_of(doc)):
                continue
            said, shut = f"{short(path)}「{question_text(asked)}」", pages.closed(doc)
            if not shut:
                self.outcome.asks.append(f"残す: {said}({self._to_answer(path, asked)})")
            if path not in self.kept or path in ignored:  # 上書きしなかったことだけなら、もう出ている
                self.outcome.notes.append(f"人への質問を残した: {said}。" + ("また使うようにしたときに、もう一度聞くことになる" if shut else f"この直しでは、答えが出たことにしていない{unheard}。人の答えが出ているなら、{later}`show` で読み直して、`seen` を渡す(答えで文章も変わるなら、`page` と一緒に)"))

    def _to_answer(self, path: str, asked: dict) -> str:
        """path に残る質問への、人の答えを伝える方法。まとめて移ってきた質問なら、元のページで答える。"""
        if self.change.get("unattended"):  # 人が続きをしても、この下書きでは、人がいると分からないことがある(Draft.sign)
            return "人のいない実行が書いた下書きなので、人の答えが出ているなら、公開された後に、人がいる作業で、`show` で読み直して `seen` を渡す"
        page = self.brought.get(path, path)
        # まだ聞くという `question` は、答えが出たという `seen` と一緒には渡せない(save.Builder._answers)
        again = any((op["op"], op["path"]) == ("question", path) and same_question(op["text"], question_text(asked)) for op in self.change["ops"])
        undo = f"、`remove question {short(path)}` も" if again else ""
        return f"人の答えが出ているなら、`show {short(self.came.get(page, page))}` で読み直した base で、`seen {short(page)}` を{undo}渡す"

    # -- 共通

    def _write(self, path: str, doc: Doc) -> None:
        text = doc.render(pages.PAGE_ORDER)
        if path not in self.tree:
            self.outcome.created.append(path)
        elif self.tree.read(path) == text:
            return
        self.tree.write(path, text)
        if path not in self.outcome.touched:
            self.outcome.touched.append(path)

    def _live(self, path: str) -> str:
        return pages.successor(path, lambda p: load(self.tree, p, soft=True))

    def _reached(self, path: str) -> str | None:
        """リンクの先を読むと着く所(この変更を当てた後の)。行き先が無ければ None。"""
        path = self._live(path)
        path = self._live(self.going.get(path, path))
        doc = load(self.tree, path, soft=self.loose)
        return path if path in self.tree and (not doc or text_of(doc.get("status")) != "deprecated" or pages.closed(doc)) else None  # 使わないページも、本文は読める

    def _homes(self, op: dict) -> list[str]:
        """移すのを取りやめたページなら、文章が残っている、移す前の場所。"""
        return [self.lost[i][op["path"]] for i in op.get("needs") or [] if op["path"] in self.lost.get(i, {})]

    def _home(self, op: dict) -> str | None:
        """文章が今ある場所。無くなっていれば None。"""
        for path in map(self._live, self._homes(op)):
            doc = load(self.tree, path)
            if doc is not None and text_of(doc.get("status")) != "deprecated":
                return path
        return None

    def _open(self, op: dict) -> Doc:
        """読んだ時と同じ文章の、生きているページ。"""
        path = op["path"]
        doc = load(self.tree, path)
        if doc is None:
            raise Conflict("gone", path)
        if pages.closed(doc):
            raise Conflict("closed", path)
        if text_of(doc.get("status")) == "deprecated":
            target = self._live(path)
            load(self.tree, target)  # さらに先への案内かもしれないので、読めなければ、そこを今の場所だと教えずに止まる
            raise Conflict("moved" if target != path else "gone", path, target)
        if not self._as_read(op, doc):
            raise Conflict("text", path)
        return pages.root_sources(doc, path)  # 書き戻す形は、いつも `/` から

    def _as_read(self, op: dict, doc: Doc) -> bool:
        """読んだ時と同じ文章か。"""
        path = op["path"]
        # 文章を直したページと、まとめて廃止するページの `seen` は、質問の答えを伝えるだけ(見直した印は付かない)なので、文章は比べない
        if op["op"] == "seen" and (path in self.outcome.rewritten or path in self.going):
            return True
        # 同じ変更の page が先に当たっていれば、確かめた・見直したのは、その前の文章
        now = self.before.get(path) if op["op"] in ("verify", "seen", "question") else None
        return op.get("read") in (None, now or text_mark(doc))

    def _written_after(self, doc: Doc) -> datetime:
        """新しい文章の日時。前の版と区別できるように、必ず前より後にする。"""
        before, _ = pages.generated_of(doc)
        if before is None or before > self.now + CLOCK_SKEW:  # 時計の進んだ PC が書いた日時には引きずられない
            return self.now
        return max(self.now, before + timedelta(seconds=1))

    def _signed(self, doc: Doc, at: datetime, others: set[str]) -> dict:
        old = doc.get("generated")
        info = {**(old if isinstance(old, dict) else {}), "by": self.change["by"], "at": format_time(at), X_USER: self.change["user"]}
        for key, value in ((X_WITH, None), (X_SESSION, self.change.get("session"))):
            info.pop(key, None)
            info.update({key: value} if value else {})
        others = others - {self.change["user"].lower()}
        return {**info, X_WITH: sorted(others)} if others else info

    # -- 根拠

    def _place(self, stem: str) -> str:
        """この変更で足した根拠のファイルを置く。"""
        item = self.evidence[stem]
        if item["path"] not in self.tree:
            doc = Doc({"type": EVIDENCE_TYPE, "title": item["title"], "generated": {"by": self.change["by"], "at": format_time(self.saved_at), X_USER: self.change["user"]}}, item["body"])
            if item.get("url"):
                doc.set("sources", [{"id": "url", "resource": item["url"]}])
            doc.set(X_KIND, item["kind"])
            doc.set(X_FROM, item.get("from") or None)
            self.tree.write(item["path"], doc.render(EVIDENCE_ORDER))
            self.outcome.evidence.append(item["path"])
        return item["path"]

    def _entry(self, stem: str, doc: Doc, base: dict | None) -> dict | None:
        """id に当たる sources の項目。見つからなければ None(点検が知らせる)。"""
        if stem in self.evidence:
            return pages.source_entry(self._place(stem), self.evidence[stem]["title"])
        known = next((e for e in dicts_of(doc.get("sources")) if text_of(e.get("id")) == stem), None) or self.borrowed.get(stem)
        if known and text_of(known.get("title")) != stem:
            return known
        # 前に読んだ文章にしか無い項目は、題名が古い。その後で、根拠の中身を消していることがある
        known = known or next((e for e in (base or {}).get("sources") or [] if text_of(e.get("id")) == stem), None)
        # すでに wiki にある根拠は、ファイルの名前で引用できる。loose で付けた仮の題名が残っていれば、ここで本当の題名にする
        for path in self.tree.paths():
            if is_evidence(path) and path.endswith(f"/{stem}.md") and (not known or resource_of(path) == text_of(known.get("resource"))):
                found = load(self.tree, path, soft=self.loose)
                return {**(known or {}), **pages.source_entry(path, text_of(found.get("title") if found else (known or {}).get("title")) or stem)}
        return known

    def _finish(self, path: str, doc: Doc, base: dict | None = None) -> None:
        """使っている根拠・状態・脚注を、本文と記録から作り直して書く。"""
        entries = [e for e in (self._entry(i, doc, base) for i in pages.used_ids(doc)) if e]
        # 点検を通らずに入った根拠の題名に、目に見えない文字があることがある(新しい根拠なら、根拠の点検で止まる)
        entries = [{k: HIDDEN_RE.sub(" ", v) if k == "title" and isinstance(v, str) else v for k, v in e.items()} for e in entries]
        doc.set("sources", entries or None)
        used = {text_of(e.get("resource")) for e in entries}
        doc.set(X_UNUSED, [r for r in strings_of(doc.get(X_UNUSED)) if r not in used] or None)
        pages.settle(doc, self.config)
        title = text_of(doc.get("title"))
        doc.body = pages.build_body(title, pages.clean_text(doc.body, title), entries)
        self._write(path, doc)

    def _leave(self, op: dict, conflict: Conflict) -> list[dict] | None:
        """確かめた記録は諦め、根拠だけを、今あるページに置いておく。見直しの作業が拾う。返すのは、下の操作と同じ。"""
        self.outcome.dropped.append(op)
        stems = [i for i in op.get("evidence") or [] if i in self.evidence]
        placed = None
        # 移すのを取りやめたページなら、移す前の場所に置く。移した先には、別の話のページがあるかもしれない
        for target in dict.fromkeys(map(self._live, [*self._homes(op), conflict.target])):
            doc = load(self.tree, target) if stems else None
            if doc is not None and text_of(doc.get("status")) != "deprecated":
                self._keep_unused(doc, [resource_of(self._place(i)) for i in stems])
                self._write(target, doc)
                placed = target
                break
        what = {"verify": "確かめた記録", "seen": "見直した印", "question": "人への質問"}.get(op["op"], "この分")
        self.outcome.notes.append(f"{short(op['path'])}: 今のページに合わせられなかったので、{what}は入れず{f'、根拠だけを {short(placed)} に置いた' if placed else 'に終えた'}")
        return [{"did": "leave", "path": placed}] if placed else None

    def _keep_unused(self, doc: Doc, resources: Iterable[str]) -> None:
        """まだ文章に使われていない根拠として、ページに付ける。"""
        used = {text_of(e.get("resource")) for e in dicts_of(doc.get("sources"))}
        doc.set(X_UNUSED, [r for r in dict.fromkeys([*strings_of(doc.get(X_UNUSED)), *resources]) if r not in used] or None)

    # -- 操作。操作の種類だけでは言い表せないときは、したこと(呼び名の `did` と、違っていれば場所の `path`・`to`)を、変わった項目から決めて返す

    def _page(self, op: dict) -> list[dict]:
        path, base = op["path"], op.get("base")
        if load(self.tree, path) is None and base is None:
            self._new_page(op)
            return [{"did": "new"}]
        doc = self._open(op)
        if base is None:
            raise Conflict("exists", path)
        was = Doc(doc.fields)
        self.before[path] = text_mark(doc)
        current = snapshot(doc, path, self.tree)
        text = pages.one_sentence_per_line(pages.rewrite_links(op["text"], path, self.tree.__contains__, follow=self._live)) if op.get("text") is not None else base["text"]
        mine = {**base, **op["fields"], "text": text}
        merged = {name: _merge_value(base[name], current[name], mine[name], path) for name in (*TEXT_FIELDS, "valid_days")}
        merged["text"] = merge_text(base["text"], current["text"], text, self.tree.repo.dir)
        if merged["text"] is None:
            raise Conflict("text", path)
        for name, key in LIST_FIELDS.items():
            merged_list = merge_list(base[name], current[name], mine[name])
            if merged_list != current[name]:  # 変えていなければ、読み取れない項目も、書いてあるまま残す
                doc.set(key, merged_list or None)
        changed = [name for name in (*TEXT_FIELDS, "text") if merged[name] != current[name]]
        relinked = changed == ["text"] and pages.only_links_fixed(current["text"], merged["text"], path, self._reached)
        odd = pages.odd_status(doc)
        if odd and self.change.get("unattended") and (relinked or not changed):  # 確定から外した人の代わりに、AI が戻さない
            self.outcome.notes.append(f"{short(path)}: status の「{odd[:40]}」は、この wiki が知らない値。人が見ていない実行なので、残した(人がいる作業で直す)")
        elif odd:
            doc.set("status", "draft")  # この後で、記録から決め直す
            self.outcome.odd[path] = odd
            self.outcome.notes.append(f"{short(path)}: status の「{odd[:40]}」は、この wiki が知らない値なので、記録から決め直した")
        expired, before, limit = not self._in_term(doc) and pages.expected_status(doc, self.config)[0] == "stable", doc.get(X_VALID_DAYS), doc.get("stale_after")
        own = pages.own_limit(doc, self.config)
        doc.set(X_VALID_DAYS, merged["valid_days"])
        if own and (merged["valid_days"] != before or not pages.odd_status(doc)):  # 前の日数で決めた期限を、ほかの道具が決めた早い期限と取り違えない。知らない status を残すなら、期限も残す(pages.settle)
            doc.set("stale_after", None)
        if expired and (relinked or not changed) and self._in_term(doc):  # 確かめ直しも審査も無しに、確定へ戻る道になる
            doc.set(X_VALID_DAYS, before)
            doc.set("stale_after", limit)
            self.outcome.notes.append(f"{short(path)}: 要再確認のページは、日数を延ばしただけでは確定に戻さないので、日数は元のままにした。確かめ直して verify する。日数は、その後に変える")
        if relinked:
            self.outcome.relinked.append(path)
        elif changed:
            self.outcome.rewritten.append(path)
            # 直前まで確定していた文章は、書いた人とは別の人が確かめ済み。そこから先だけを、書いた人として数える
            settled = pages.expected_status(doc, self.config)[0] == "stable"
            doc.set("generated", self._signed(doc, self._written_after(doc), set() if settled else pages.authors_of(doc)))
            # 前の文章への確認は数えられなくなる。この wiki の記録は git に残るので外し、ほかの道具の記録は残す
            doc.set("verified", [e for e in list_of(doc.get("verified")) if not (isinstance(e, dict) and text_of(e.get(X_USER)))] or None)
            # 文章を直しただけでは、人への質問に答えたことにしない(外すのは `seen`)。聞くことが書かれていないものだけを外す
            for key in (X_SEEN, X_SEEN_BY_PERSON, *([] if pages.question_of(doc) else [X_QUESTION])):
                doc.set(key, None)
            for name, key in TEXT_FIELDS.items():
                doc.set(key, merged[name] or None)
            if not parse_time(text_of(doc.get(X_CREATED))):
                doc.set(X_CREATED, format_time(self.now)[:10])
        doc.body = merged["text"]
        self._finish(path, doc, base)
        if path in self.outcome.rewritten:
            return [{"did": "page"}]
        if odd and self._in_term(doc):  # 文章はそのままで確定になるので、審査を通す
            self.outcome.settled[path] = pages.confirmed(doc, self.config)
        turned = _turned(was, doc)
        did = [*(["links"] if relinked else []), *(["tags"] if turned & {"tags", X_KEYWORDS, X_VALID_DAYS} else [])]
        if "status" in turned:
            did.append("restore" if self._in_term(doc) else "status")
        elif "stale_after" in turned and X_VALID_DAYS not in turned:
            did.append("term")
        return [{"did": name} for name in did or ["tidy"]]

    def _welcome(self, path: str) -> None:
        """使わないことにした scope には、文章を増やさない。書いた後、出すまでの間に閉じられていることもある。"""
        if scope_of(path) in pages.closed_scopes(self.tree.read(HOME_PAGE) or ""):
            raise Conflict("shut", path)

    def _in_term(self, doc: Doc) -> bool:
        """確定していて、期限内か。"""
        status, stale_after = pages.expected_status(doc, self.config)
        return status == "stable" and not pages.is_stale(stale_after, self.now)

    def _new_page(self, op: dict) -> None:
        self._welcome(op["path"])
        fields = op["fields"]
        doc = Doc({"type": fields["type"], "title": fields["title"], "description": fields["description"], "status": "draft"})
        doc.set("generated", self._signed(doc, self.now, set()))
        doc.set(X_CREATED, format_time(self.now)[:10])
        doc.set(X_CONFIDENCE, fields["confidence"])
        doc.set(X_VALID_DAYS, fields.get("valid_days"))
        doc.set(X_RECHECK_WHEN, fields.get("recheck_when") or None)
        for name, key in LIST_FIELDS.items():
            doc.set(key, fields.get(name) or None)
        doc.body = pages.one_sentence_per_line(pages.rewrite_links(op["text"], op["path"], self.tree.__contains__, follow=self._live))
        self.outcome.rewritten.append(op["path"])
        self._finish(op["path"], doc)

    def _verify(self, op: dict) -> list[dict] | None:
        path, doc = op["path"], self._open(op)
        written, _ = pages.generated_of(doc)
        at = max(self.saved_at, written) if written and written <= self.now + CLOCK_SKEW else self.saved_at
        mark = self.change.get("session") or ""
        if self.change["user"].lower() in pages.authors_of(doc) and not pages.own_check_counts(doc, at, mark, self.config):
            why = "書いたのと同じ作業の中か、別の作業だと確かめられないので、確かめた記録は足さない。後の別の作業で確かめたときに足す" if self.config["confirm_by"] == "self" else \
                "今の文章を書いた本人なので、確かめた記録は足さない(見直しの作業なら、代わりに seen を渡す)"
            self.outcome.notes.append(f"{short(path)}: {why}")
            return None
        auto, settled = bool(self.change.get("auto")), self._in_term(doc)
        if auto and pages.expected_status(doc, self.config)[0] != "stable":
            self.outcome.notes.append(f"{short(path)}: 自動の見直しなので、下書きは確定にしない。確かめた記録は足さない(人がいる作業で確かめたときに足す)")
            return None
        if auto and not settled and pages.within(pages.auto_until(doc, self.config), self.now):
            self.outcome.notes.append(f"{short(path)}: 自動の見直しの分は、もう 1 人分として数えてあるので、足さない。期限は、人がいる作業で確かめると延びる")
            return None
        last = max(pages.counted(doc, self.config, auto=True), default=None)
        happened = doc.get(X_RECHECK_WHEN) and last and at - last >= pages.ANOTHER_WORK  # きっかけの出来事が起きて、期限の前に確かめ直した分
        if settled and not happened:
            self.outcome.notes.append(f"{short(path)}: すでに確定していて期限内なので、足さない")
            return None
        event = {"by": self.change["by"], "at": format_time(at), X_USER: self.change["user"], X_READ: read_mark(doc), X_EVIDENCE: list(op["evidence"]), **({X_SESSION: mark} if mark else {}), **({X_AUTO: True} if auto else {})}
        own, limit, needed = pages.own_limit(doc, self.config), parse_time(doc.get("stale_after")), self.config["min_verifications"]
        earlier = pages.confirmed(doc, self.config)
        doc.set("verified", [*list_of(doc.get("verified")), event])
        times = pages.counted(doc, self.config, auto=True)
        # ほかの道具や人が早めた期限は、その後に、要る人数が確かめ直したら終わり
        if own or needed == 1 or limit and len(times) >= needed and times[needed - 1] >= limit:
            doc.set("stale_after", None)
        elif limit is None:  # 読めない値のままでは、残りの人が確かめたのが、この後かを比べられない
            doc.set("stale_after", format_time(at))
        self._finish(path, doc)
        if odd := pages.odd_status(doc):
            self.outcome.notes.append(f"{short(path)}: status に、この wiki が知らない値「{odd[:40]}」が書いてあるので、確かめた記録を足しても確定にはならない。人がそうした理由が無いと分かれば、page で直す")
        if not settled and self._in_term(doc):
            self.outcome.settled[path] = earlier
            return [{"did": "settle"}]
        if auto and not settled:
            self.outcome.notes.append(f"{short(path)}: 自動の見直しの分は 1 人分なので、期限は、残りの人が確かめると延びる")
        return None

    def _move(self, op: dict) -> None:
        path, target = op["path"], op["to"]
        doc = self._open(op)
        if target in self.tree:
            raise Conflict("exists", target)
        if scope_of(target) != scope_of(path):
            self._welcome(target)
        moved = Doc(doc.fields, pages.rewrite_links(doc.body, target, self.tree.__contains__, old_source=path), doc.raw)
        pages.settle(moved, self.config)  # 確定の条件が後から変わっていると、書いてある状態が、今の決まりに合わない
        self._write(target, moved)
        self._guide(path, doc, target, text_of(doc.get("title")))

    def _retire(self, op: dict) -> list[dict]:
        path = op["path"]
        doc = self._open(op)
        target = self._live(op["to"])
        if any(i in self.lost for i in op.get("to_needs") or []):
            raise Conflict("needs", target)
        new = load(self.tree, target)
        if new is not None and target != path and pages.closed(new):
            raise Conflict("closed", target)
        if new is None or target == path or text_of(new.get("status")) == "deprecated":
            raise Conflict("gone", op["to"])
        self._welcome(target)
        if op.get("to_read") is not None and op["to_read"] != text_mark(new):
            raise Conflict("text", target)
        if refused := self.refused[path]:
            raise Conflict("stay", path, refused=refused)
        pages.root_sources(new, target)
        # まとめることは、答えとみなさない。答えの出ていない質問は、残す方に移す
        unused, asked, kept, did = strings_of(doc.get(X_UNUSED)), pages.question_of(doc), pages.question_of(new), [{"to": target}]
        if asked and self._to_be_answered(path, doc):
            did.append(_let_go(path, asked))
            asked = {}
        if asked and kept:
            if not self._to_be_answered(target, new):
                raise Conflict("asked", path, other=self.brought.get(target, target))
            did.append(_let_go(target, kept))  # この後で上書きすると、`seen` を当てるときには、もう残っていない
        if asked:
            told, text = f"{short(path)} の分: {text_of(asked.get('text'))}", text_of(asked.get("text"))
            new.set(X_QUESTION, {**asked, "text": told if len(told) <= QUESTION_MAX else text})
            self.brought[target] = path
        # 残す方に書き足した文章には、廃止する方の文章が入っている。まだ確かめられていない文章なら、それを書いた人の確認も数えない
        inherits = target in self.outcome.rewritten and pages.expected_status(doc, self.config)[0] != "stable"
        if inherits:
            new.set("generated", self._signed(new, pages.generated_of(new)[0] or self.now, pages.authors_of(new) | pages.authors_of(doc)))
        if unused:
            self._keep_unused(new, unused)
        if unused or inherits or asked:
            self._write(target, new)
        self._guide(path, doc, target, text_of(new.get("title")))
        self.outcome.retired.append(path)
        return did

    def _guide(self, path: str, doc: Doc, target: str, title: str) -> None:
        """案内だけのページにする。ほかの道具が足した項目は残す。"""
        # 前の語で探した人が、まとめた先に辿り着けるように、探すための項目は残す
        kept = {k: v for k, v in doc.fields.items() if k in ("type", "title", "tags", X_KEYWORDS, X_CREATED) or not (k in pages.PAGE_ORDER or k.startswith(X))}
        guide = Doc(kept, raw={k: v for k, v in doc.raw.items() if k in kept})
        guide.set("description", f"「{title}」に移った。")
        guide.set("status", "deprecated")
        guide.set("superseded_by", resource_of(target))
        guide.set("generated", self._signed(doc, self._written_after(doc), set()))
        link = f"[{title.replace('[', '(').replace(']', ')')}]({pages.relative_link(path, target)})"
        guide.body = pages.build_body(text_of(doc.get("title")), f"このページの内容は {link} に移った。", [])
        self._write(path, guide)

    def _look(self, path: str, doc: Doc) -> None:
        if path not in self.outcome.rewritten:  # 同じ変更で文章を直したなら、新しい文章は、まだ見直していない
            doc.set(X_SEEN, format_time(self.now))

    def _seen(self, op: dict) -> list[dict] | None:
        if op["path"] in self.outcome.retired:  # 質問の答えは、まとめるときに使った(_retire)
            return None
        path, doc, alone = op["path"], self._open(op), self.change.get("unattended")
        was = Doc(doc.fields)
        # 外すのは、読んだ時に付いていた分だけ。その後に付いた根拠と質問は、まだだれも見ていない
        if maintains(self.change):
            self._look(path, doc)
            # 根拠の鍵のように、人が頼んだ見直しにだけ挙がることがある。自動の見直しが付けた印で、それも見終えたことにしない
            if not alone and path not in self.outcome.rewritten:
                doc.set(X_SEEN_BY_PERSON, format_time(self.now))
            doc.set(X_UNUSED, [r for r in strings_of(doc.get(X_UNUSED)) if r not in op["unused"]] or None)
        elif not pages.question_of(doc):  # ふだんの作業では、質問の答えを聞いただけで、ページの全部は見ていない
            self.outcome.notes.append(f"`seen {short(path)}` では、何も変えていない。質問は付いていない。ふだんの作業の seen は、答えの済んだ質問を外すだけ(見直した印は、見直しの作業で付ける)")
        gone = [_let_go(path, pages.question_of(doc))] if self._answered(op, doc) else []
        if gone:
            doc.set(X_QUESTION, None)
        if gone or maintains(self.change):
            self._write(path, doc)
        return _looked(was, doc, *gone)

    def _question(self, op: dict) -> list[dict] | None:
        """決められなかったことを、人に聞くまで、ページに残す。前の質問が残っていれば、見直した印だけを付ける。"""
        doc = self._open(op)
        was = Doc(doc.fields)
        if maintains(self.change):
            self._look(op["path"], doc)
        if asked := pages.question_of(doc):
            self.outcome.notes.append(f"`question {short(op['path'])}` は、上書きしていない。答えの出ていない質問「{question_text(asked)}」が、もう残っている")
            self.kept.append(op["path"])
            if maintains(self.change):
                self._write(op["path"], doc)
            return _looked(was, doc)
        doc.set(X_QUESTION, {"text": op["text"], "at": format_time(self.saved_at), X_USER: self.change["user"]})
        self._write(op["path"], doc)
        return None

    def _close(self, op: dict) -> None:
        """「使わない」にする。本文・根拠・確かめた記録・人への質問は、そのまま残す。"""
        path = op["path"]
        doc = load(self.tree, path)
        if doc is not None and pages.closed(doc):
            self.outcome.vain.append(op)
            self.outcome.notes.append(f"{short(path)}: もう「使わない」になっている")
            return
        doc = self._open(op)
        # 記録から決め直せない値は、また使うときに戻す(戻さないと、確かめ直さずに確定になる)
        was = {**({"status": odd} if (odd := pages.odd_status(doc)) else {}), **({} if pages.own_limit(doc, self.config) else {"stale_after": doc.get("stale_after")})}
        doc.set("status", "deprecated")
        doc.set(X_CLOSED, {"by": self.change["by"], "at": format_time(self.saved_at), X_USER: self.change["user"], "why": op["why"], **({"was": was} if was else {})})
        for key in ("stale_after", X_SEEN, X_SEEN_BY_PERSON):
            doc.set(key, None)
        self._write(path, doc)

    def _reopen(self, op: dict) -> None:
        """「使わない」をやめる。"""
        path = op["path"]
        doc = load(self.tree, path)
        shut = pages.closed_scopes(self.tree.read(HOME_PAGE) or "")
        # 同じ変更で、閉じていない scope へ移す・まとめるなら、移した先は検索に出る
        leaving = any(o["op"] in ("move", "retire") and o["path"] == path and scope_of(o["to"]) not in shut for o in self.change["ops"])
        if (shut := shut.get(scope_of(path))) and not leaving:
            self.outcome.notes.append(f"{short(path)}: scope {scope_of(path)} ごと閉じてある({shut['closed_at'][:10]}、{shut['closed_user']} が決めた)ので、このページだけを戻しても、検索には出ない。scope を開けるのは人(`wiki_admin.py open-scope`)")
        if doc is None or not pages.closed(doc):
            self._open(op)
            self.outcome.vain.append(op)
            self.outcome.notes.append(f"{short(path)}: 「使わない」にはなっていない")
            return
        if op["read"] != text_mark(doc):
            raise Conflict("text", path)
        self._write(path, pages.reopened(doc, self.config))

    # -- 使い始めと後始末(wiki_admin.py と設定の画面からだけ)

    def _scope(self, op: dict) -> None:
        name, index = op["name"], f"{BUNDLE}/{INDEX}"
        if op["path"] in self.tree:  # フォルダだけなら、作り直した wiki に、残っていたページが先に入っていることがある
            self.outcome.notes.append(f"scope {name} はすでにある")
            return
        doc = load(self.tree, index)
        if doc is None:
            raise Conflict("gone", index)
        self.tree.write(op["path"], "")
        if name not in pages.scope_rows(doc.body):
            doc.body = doc.body.rstrip("\n") + f"\n* [{name}]({name}/) - {op['description']}\n"
        self.tree.write(index, doc.render())
        self.outcome.touched += [op["path"], index]

    def _shut(self, op: dict) -> None:
        """scope を閉じる(why が空なら、開け直す)。wiki/index.md の行に印を付けるだけで、ページは書き換えない。"""
        name, doc = op["name"], load(self.tree, HOME_PAGE)
        if doc is None or name not in self.tree.scopes():
            raise Conflict("gone", HOME_PAGE if doc is None else f"{BUNDLE}/{name}")
        why = op["why"]
        if bool(why) == (name in pages.closed_scopes(doc.body)):
            self.outcome.notes.append(f"scope {name} は、もう{'閉じてある' if why else '開いている'}")
            return
        doc.body = pages.mark_scope(doc.body, name, {"closed_at": format_time(self.saved_at), "closed_user": self.change["user"], "closed_why": why} if why else None)
        self.tree.write(HOME_PAGE, doc.render())
        self.outcome.touched.append(HOME_PAGE)

    _unshut = _shut

    def _init(self, op: dict) -> None:
        for path, text in op["files"].items():
            if path not in self.tree:
                self.tree.write(path, text)
                self.outcome.touched.append(path)

    def _purge(self, op: dict) -> None:
        path = op["path"]
        if path not in self.tree:
            raise Conflict("gone", path)
        if not is_evidence(path) or not pages.EVIDENCE_RESOURCE_RE.match(resource_of(path)):
            self.tree.remove(path)
        else:
            # ページからの参照が切れないように、ファイルは残して中身だけを差し替える
            doc = Doc({"type": EVIDENCE_TYPE, "title": "(中身を消した根拠)", "generated": {"by": self.change["by"], "at": format_time(self.now), X_USER: self.change["user"]},
                       X_KIND: "file", X_PURGED: True}, "このファイルの中身は消した。")
            self.tree.write(path, doc.render(EVIDENCE_ORDER))
            for page, text in self.tree.read_all(self.tree.pages(), "引用しているページに写った題名を、全部は消せない。").items():
                if path.rsplit("/", 1)[-1] in text:
                    self._forget_title(page, resource_of(path))
        self.outcome.touched.append(path)

    def _forget_title(self, page: str, resource: str) -> None:
        """根拠の題名は、ページの sources と脚注にも写っている。"""
        doc = load(self.tree, page)
        entries = [{**e, "title": "(中身を消した根拠)"} if pages.source_at(page, text_of(e.get("resource"))) == resource else e for e in dicts_of(doc.get("sources"))]
        if entries:
            doc.set("sources", entries)
            title = text_of(doc.get("title"))
            doc.body = pages.build_body(title, pages.clean_text(doc.body, title), entries)
            self._write(page, doc)


def question_text(asked: dict) -> str:
    """返事に出す、人への質問の文。"""
    return one_line(text_of(asked.get("text")))[:QUESTION_MAX]


# まとめて、残す方へ移した質問の頭に付く、元のページの名前(_retire)
CAME_WITH_RE = re.compile(r"^(?:\S+ の分: )+")


def same_question(one: str, two: str) -> bool:
    """同じことを聞いているか。まとめる前と後で、文の頭が変わる。"""
    return bool(one and two) and CAME_WITH_RE.sub("", one) == CAME_WITH_RE.sub("", two)


def _turned(was: Doc, doc: Doc) -> set[str]:
    """変わった項目の名前。was は、操作の前のページ。"""
    return {key for key in {*was.fields, *doc.fields} if was.get(key) != doc.get(key)}


def _let_go(path: str, asked: dict) -> dict:
    """質問に答えが出たとみなして外した、という、したこと。"""
    return {"did": "answered", "path": path, "text": question_text(asked)}


def _looked(was: Doc, doc: Doc, *gone: dict) -> list[dict]:
    """文章を変えずに、見直しの印と質問だけを動かした操作の、したこと。gone は、外した質問(_let_go)。"""
    turned = _turned(was, doc)
    did = "seen" if turned & {X_SEEN, X_SEEN_BY_PERSON} else "spared" if X_UNUSED in turned else ""
    return [*([{"did": did}] if did else []), *gone] or [{"did": "tidy"}]


def read_mark(doc: Doc) -> str:
    """どの版を確かめたかの印。確かめた記録に残す。"""
    written, _ = pages.generated_of(doc)
    return format_time(written) if written else ""


def text_mark(doc: Doc) -> str:
    """読んだ文章の指紋。

    日時で比べると、自分のまだ公開していない書き込みの上に重ねた操作が、当て直すたびに「変わった」とみなされる。
    """
    title = text_of(doc.get("title"))
    parts = [*(text_of(doc.get(key)) for key in TEXT_FIELDS.values()), pages.clean_text(doc.body, title)]
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode("utf-8", "replace")).hexdigest()[:16]


# ---------------------------------------------------------------------------
# 合わせる
# ---------------------------------------------------------------------------

def _merge_value(base: object, theirs: object, mine: object, path: str) -> object:
    if mine == base or mine == theirs:
        return theirs
    if theirs == base:
        return mine
    raise Conflict("text", path)


def merge_text(base: str, theirs: str, mine: str, work: Path) -> str | None:
    """本文を 3 方向で合わせる。同じ所を両方が変えていたら None。"""
    if theirs == base or theirs == mine:
        return mine
    if mine == base:
        return theirs
    with tempfile.TemporaryDirectory(prefix="merge-", dir=work) as tmp:
        for name, text in (("theirs", theirs), ("base", base), ("mine", mine)):
            with open(os.path.join(tmp, name), "wb") as f:
                f.write((text + "\n").encode("utf-8"))
        done = run_git(["merge-file", "-p", "theirs", "base", "mine"], cwd=Path(tmp), check=False)
    return done.stdout.decode("utf-8").strip("\n") if done.code == 0 else None


def merge_list(base: list[str], theirs: list[str], mine: list[str]) -> list[str]:
    """順番を保った集合として、足した分と外した分の両方を生かす。"""
    removed = set(base) - set(mine)
    return list(dict.fromkeys([v for v in theirs if v not in removed] + [v for v in mine if v not in base]))
