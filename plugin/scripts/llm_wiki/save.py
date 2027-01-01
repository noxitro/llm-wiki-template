"""書く: 下書きを受け取り、点検し、審査に回し、公開する。"""
from __future__ import annotations

import copy
import difflib
import hashlib
import json
import os
import re
import secrets
import shutil
import time
from datetime import timedelta
from pathlib import Path

from . import news, pages
from .apply import TEXT_FIELDS, Outcome, canonical, load, merge_rule, question_text, same_question, snapshot, text_mark
from .check import ERROR, QUESTION_MAX, WHY_MAX, Finding, Refusal, check_local, check_text, repeats_folder, scope_problem, tag_key
from .common import (ACTOR_RE, BUNDLE, CONFIDENCES, INDEX, RAW, RULES_DIR, X_CONFIDENCE, X_KEYWORDS, X_RECHECK_WHEN, X_UNUSED, X_VALID_DAYS, WikiError, agent_mark, format_time, one_line, page_path,
                     plugin_version, read_json, resource_of, scope_of, short, some_of, unattended, work_mark, write_json)
from .draft import NEW_PAGE_REQUIRED, Parsed, Section, merge, missing, new_mark, not_passed, parse, place_for
from .frontmatter import Doc, YamlError, dicts_of, strings_of, text_of
from .output import FENCE_NOTE, LIST_NOTE, fence
from .publish import (CANCELED, CHANGED, NOTHING, STOPPED, UNJUDGED, Outbox, Result, back_notes, base_of, build, canceled, draft_file, drafts_lock, explained, forget_draft, judged, layers_of, left_on_pc, marks, names_of, publish, published_as,
                      read_base, refers, refresh_view, refused_hint, settle, told_of, why_returned, withdraw)
from .repo import Busy, GitError, Repo, Tree, Unreadable, is_page
from .search import similar, used_tags
from .session import Session

# 点検や似たページで返し続けたときに、あきらめるまでの回数
MAX_TRIES = 12
# 審査や書き直しの途中の下書きを、「忘れられている」とみなすまでの秒数
FORGOTTEN_SECONDS = 1800
ONLY_ASKED = "この人は、頼んだときだけ書く設定にしている。頼まれていなければ、何も言わずに元の作業を続ける。頼まれたのなら、同じコマンドに `--asked` を付ける"
# ふだんの入口
ENTRY = (Path(__file__).resolve().parent.parent / "wiki.py").as_posix()
DRAFT_ID_RE = re.compile(r"^[0-9a-f]{8}$")


class Reply:
    """`save` の返事。1 行目の state で、次にすることが決まる。"""

    def __init__(self, state: str, lines: list[str], draft: "Draft | None" = None, unread: bool = False) -> None:
        self.state = state
        self.lines = lines
        self.draft = draft
        # 渡された下書きを読めず、受け取らなかった
        self.unread = unread

    def render(self) -> str:
        return "\n".join([f"state: {self.state}", *([f"id: {self.draft.id}"] if self.draft else []), "", *self.lines])


class Draft:
    """書きかけ。公開できるまで `drafts/<id>.json` に残す。"""

    def __init__(self, session: Session, data: dict) -> None:
        self.session = session
        self.data = data
        # 最後に読み書きした時の中身。まだ一度も書いていなければ None
        self.known: dict | None = None
        # 中身を読むだけで、何も渡していない(やり直しの数に入れない)
        self.reading = False
        # いま動かしているのが、人のいない実行か(receive が決める)
        self.alone = False
        # 人がいないと分かるのが、前の申告だけのときの、進み方
        self.way_back = ""

    @classmethod
    def new(cls, session: Session, by: str, maintain: bool) -> "Draft":
        return cls(session, {"id": secrets.token_hex(4), "by": by, "maintain": maintain, "scope": session.scope, "created": format_time(session.now), "sections": [], "tries": 0,
                             "packets": 0, "review": {}, "state": "new"})

    @classmethod
    def load(cls, session: Session, draft_id: str, take_back: bool = False) -> "Draft":
        """take_back なら、まだ公開していない書き込みも、下書きに戻して読む。"""
        if not DRAFT_ID_RE.match(draft_id):
            raise WikiError(f"下書きの番号の形が違う: {one_line(draft_id)[:40]}", state="errors")
        waiting = Outbox(session.repo).of_draft(draft_id)
        if waiting and not take_back:
            said = f"直しか取り消しを頼まれている。{STOPPED}" if waiting.get("stop") else f"もう受け取ってあり、公開を待っている。直すときは、直した区切りを渡す。{_next_mark(draft_id)}"
            raise WikiError(f"{draft_id} は、{said}", state="queued" if waiting.get("held") else "pending")
        if waiting:
            back = withdraw(session.repo, session.config, session.now, waiting, True, CHANGED)
            session.notes += [*back_notes(back or []), *(n for n in news.waiting(session.repo) if n not in session.notes)]
            if canceled(waiting) and back is not None:
                raise WikiError(f"{draft_id} は、取り消しを頼まれていたので、公開せずに消した。いま渡したものは受け取っていない。書くなら、`--id` を付けずに、全部を新しく渡す", state="errors")
            session.reload()
        data = read_json(draft_file(session.repo, draft_id))
        if isinstance(data, dict):
            draft = cls(session, data)
            draft.known = copy.deepcopy(data)
            if waiting:  # いま戻したところで、断られたのではない
                draft.settle_debt()
            return draft
        if told := published_as(session.repo, draft_id):
            raise WikiError(f"{draft_id} は、もう公開されている。これで終わり(直すなら、ページを show で読み、base を付けて新しく渡す)。変わったこと:\n\n{FENCE_NOTE}\n\n{fence('コミットの文', told)}", state="published")
        raise WikiError(f"下書き {draft_id} が無い(消したか、番号が違う)。--id を付けずに、全部を渡し直す", state="errors")

    @property
    def id(self) -> str:
        return self.data["id"]

    @property
    def sections(self) -> list[Section]:
        return [Section.from_dict(s) for s in self.data["sections"]]

    @property
    def unattended(self) -> bool:
        return bool(self.data.get("unattended"))

    @property
    def deaf(self) -> bool:
        """いま区切りを渡しても、人の答えとみなさない下書きか(人のいない実行か、そう申告した AI が続けている。sign)。"""
        return unattended() or self.data.get("declared") == (agent_mark() or "?")

    def sign(self, given: bool, answered: bool, declared: bool) -> None:
        """どの作業が、人のいる所で書いたかを、区切りを受け取った時(given)に残す。後で決めると、審査した AI や、後から出した人のことになる。

        人が答えた(answered)なら、人がいたことになるので、決め直す。環境から分かる分も、区切りを受け取るたびに決め直す(`-p` の続きを、人が開いたとき)。
        同じ AI が続けている間、付け忘れても消さないのは、環境からは分からない、AI の申告(declared)だけ。
        """
        mark = agent_mark() or "?"  # 番号の無い道具どうしは、見分けられないので、同じ AI とみなす
        still = self.unattended and not answered and (not given or self.data.get("declared") == mark)
        self.data["unattended"] = declared or still or (given or answered) and unattended()
        # 申告した AI の印。ほかの作業が開いただけで、書いた作業にいる人が答えられなくならないように、分けて残す
        self.data["declared"] = mark if declared and not unattended() else self.data.get("declared", "") if still else ""
        if given:
            self.data["session"] = work_mark()

    def note_hands(self, given: list[Section]) -> None:
        """いま受け取った区切りを、人がいる作業が渡したかを残す(sign の後に呼ぶ)。自動の実行が書いた分は、人がいる作業が続きをしても、渡し直すまで、質問の答えとみなさない。"""
        keys = {" ".join(s.key) for s in given}
        self.data["attended"] = sorted({k for k in self.data.get("attended") or [] if k not in keys} | (set() if self.unattended else keys))

    def settle_debt(self) -> None:
        """公開せずに戻った分の、続き(直しか、答えを待つこと)を受け取った。"""
        for key in ("owed", "reason"):
            self.data.pop(key, None)

    def store(self, state: str) -> None:
        """自分が変えた項目だけを書く。読んだ後に、別のコマンドが区切りを直したか消していれば、上書きせずに止まる。"""
        if not self.reading:  # 読んだだけなら、まだ直していないので、戻った理由を残す
            self.data.pop("reason", None)
        self.data.update(state=state, updated=time.time())
        path = draft_file(self.session.repo, self.id)
        with drafts_lock(self.session.repo):
            now = read_json(path) if self.known is not None else {}
            if isinstance(now, dict) and (self.known is None or now["sections"] == self.known["sections"]):
                known = self.known or {}
                merged = {**{k: v for k, v in now.items() if k in self.data or k not in known}, **{k: v for k, v in self.data.items() if k not in known or v != known[k]}}
                write_json(path, merged)
                self.data.clear()
                self.data.update(merged)
                self.known = copy.deepcopy(merged)
                return
        Draft.load(self.session, self.id)  # 消えていれば、公開したのか取り消したのかを伝えて止まる
        raise WikiError(f"下書き {self.id} は、この間に別のコマンドが直した。もう一度、同じコマンドを動かす", state="errors")


def discard(session: Session, draft_id: str) -> str:
    """書きかけか、まだ公開していない書き込みを、1 件だけ消す。"""
    outbox = Outbox(session.repo)
    with session.repo.lock():  # 公開しようとしているコマンドがあれば、終わるのを待ってから決める
        # status は、scope を足すなどの管理の操作も、変更の番号で挙げる
        waiting = outbox.of_draft(draft_id) or next((c for c in outbox.load() if c["id"] == draft_id), None)
        back = withdraw(session.repo, session.config, session.now, waiting, False, CANCELED) if waiting else None
        if back is not None:
            return "\n".join([f"まだ公開していない書き込み {draft_id} を取り消した。{left_on_pc(session.repo)}", *back_notes(back)])
        if not DRAFT_ID_RE.match(draft_id) and published_as(session.repo, draft_id):
            raise WikiError(f"{draft_id} は、もう公開されている。これで終わり", state="published")
        forget_draft(session.repo, {"draft": Draft.load(session, draft_id).data})
    return f"下書き {draft_id} を消した"


def waiting_drafts(repo: Repo, older_than: float = 0) -> list[dict]:
    """審査や書き直しの途中のまま残っている下書き。"""
    out = []
    for path in sorted((repo.dir / "drafts").glob("*.json")):
        try:
            data = read_json(path)
        except WikiError:
            continue
        if isinstance(data, dict) and (not older_than or time.time() - float(data.get("updated") or 0) >= older_than):  # 時計が戻ると、書いたばかりのものが「先の日時」になる
            out.append(data)
    return out


# 新しいページを選んでもらうのを待っている下書き(日がたつと消す)
CANDIDATE = ("ask", "later")
# 書くことは決まっていて、迷った所の答えだけを待っている下書き(日がたっても消さない)
DOUBT = "doubt"


def _split(sections: list[Section], away: set[str]) -> tuple[list[Section], list[Section]]:
    """区切りを、残す分と、away のページの分に分ける。根拠は、引用している側に付ける(両方なら両方。どこも引用していなければ、残す側)。"""
    def cited(some: list[Section]) -> set[str]:
        return {i for s in some if s.kind != "evidence" for i in [*pages.cited_ids(s.body or ""), *s.list("evidence")]}
    gone = [s for s in sections if s.kind == "page" and s.name in away or s.kind == "retire" and s.head.get("to") and page_path(s.head["to"]) in away]
    keys = {s.key for s in gone}
    rest = [s for s in sections if s.kind != "evidence" and s.key not in keys]
    mine, theirs = cited(rest), cited(gone)
    return [s for s in sections if s.key not in keys and (s.kind != "evidence" or s.name in mine or s.name not in theirs)], [s for s in sections if s.key in keys or s.kind == "evidence" and s.name in theirs]


def _expired(session: Session, data: dict) -> bool:
    """選ばれないまま日がたった候補なら、消す。一緒に渡された、今あるページの直しは、書きかけとして残す。書くことが決まっていて、迷った所の答えを待っている分は、消さない。"""
    updated = float(data.get("updated") or 0)  # 聞いている間に消さないように、触ってから 1 日は待つ
    if data.get("state") not in CANDIDATE or not data.get("waiting") or time.time() - updated < 86400 or time.time() - float(data.get("since") or updated) < session.config["candidate_days"] * 86400:
        return False
    rest, _ = _split([Section.from_dict(s) for s in data["sections"]], set(data["waiting"]))
    if "unsure" in data and any(s.kind != "evidence" for s in rest):  # どのページのことで迷ったのかが、分からなくなる
        return False
    with drafts_lock(session.repo):
        if not any(s.kind != "evidence" for s in rest):
            draft_file(session.repo, data["id"]).unlink(missing_ok=True)
            return True
        data.pop("waiting", None)
        data.update(sections=[s.as_dict() for s in rest], state="ready")
        write_json(draft_file(session.repo, data["id"]), data)
    return False


def _pages_in(data: dict) -> str:
    return ", ".join(dict.fromkeys(short(s["name"]) for s in data["sections"] if s["kind"] != "evidence")) or "(書くページが無い)"


def left_behind(session: Session, older_than: float = FORGOTTEN_SECONDS) -> list[str]:
    """途中のまま置かれている下書きを、続け方と一緒に。0 なら、渡している途中のものと、あきらめたものも挙げる。"""
    waiting = [d for d in waiting_drafts(session.repo, older_than) if not _expired(session, d)]
    asking = [d for d in waiting if d.get("state") in (*CANDIDATE, DOUBT) or "unsure" in d]
    left = [d for d in waiting if d not in asking and (not older_than or d.get("state") in ("review", "conflict", "errors", "similar", "ready"))]
    out = ["前に見つけて、まだ人に選んでもらっていないか、迷った所を聞いていない分がある。人が答えられるときだけ、元の作業の区切りで、`save --id <番号>` を動かして、出てきたとおりに聞く(自動の実行なら、触れずに続ける):",
           *(f"- {d['id']}: {_pages_in(d)}" + (f" — 迷った所: {d['unsure']}" if d.get("unsure") else "") + (" — 「使わない」にしてよいか" if d.get("closing") else "") for d in asking[:5]), *([f"- ほか {len(asking) - 5} 件"] if len(asking) > 5 else [])] if asking else []
    if not left:
        return out
    names = {d["id"]: _pages_in(d) + (f"(scope が {d['scope']} のプロジェクトで書いたもの)" if d.get("scope") and d["scope"] != session.scope else "") for d in left}
    return [*out, *([""] if out else []), "書きかけのまま残っている下書きがある(続きは wiki-ingest スキルで、`save --id <番号>` から行う。要らなければ `discard <番号>`):",
            *(f"- {d['id']}({d['state']}): {names[d['id']]}" + (f" — {d['reason']}" if d.get("reason") else "") for d in left[:5]), *([f"- ほか {len(left) - 5} 件"] if len(left) > 5 else [])]


# ---------------------------------------------------------------------------
# 下書き → 変更
# ---------------------------------------------------------------------------

def evidence_path(data: dict, s: Section) -> str:
    """根拠を置く場所。日付は下書きを作った日(日をまたいで渡し直しても、変わらない)。"""
    mark = hashlib.sha256(json.dumps([data["id"], s.name, s.head, s.body or ""]).encode("utf-8", "replace")).hexdigest()[:8]
    return f"{BUNDLE}/{RAW}/{data['created'][:10].replace('-', '/')}/{s.name}-{mark}.md"


HIDDEN = "まだ公開していない前の書き込みを、重ねて読めない。"
# 1 つの下書きの中で、操作を当てる順
ORDER = ("reopen", "move", "page", "verify", "retire", "close", "seen", "question")



class Builder:
    """下書きの区切りを、当てられる操作に直す。だめな所は problems に集める。"""

    def __init__(self, session: Session, draft: Draft, view: Tree) -> None:
        self.session = session
        self.draft = draft
        self.view = view
        self.problems: list[str] = []
        self.sections = draft.sections
        self.stems: dict[str, str] = {}
        # base だけが替わったので止めたページ
        self.stale: set[str] = set()
        self.layers = layers_of(view)

    def change(self) -> dict:
        now, person = self.session.now, self.session.person
        named = {p for s in self.sections if s.kind != "evidence" for p in (s.name, page_path(s.head.get("to", "")))}
        kept = {self._live(page_path(s.head["to"])) for s in self.sections if s.kind == "retire" and s.head.get("to")}  # 前の名前で書いてあれば、今の場所
        if hidden := [p for p in self.session.hidden if p in named | kept]:  # 前の書き込みが見えないまま当てると、ほかの人とぶつかったことになる
            raise Unreadable(hidden, HIDDEN)
        for path in kept:  # さらに先への案内かもしれない。読めないまま、そこを今の場所だと思って進まない
            load(self.view, path)
        for section in self.sections:
            self.problems += missing(section)
            for path in [] if section.kind == "evidence" else [section.name, *([page_path(section.head["to"])] if section.head.get("to") else [])]:
                if not is_page(path):
                    self.problems.append(f"{section.kind} {short(section.name)}: {short(path)} は、ページの場所ではない(index と log という名前、`.` で始まる名前、raw/ の下は使えない)")
        self.problems += self._overlaps()
        evidence = [self._evidence(s) for s in self.sections if s.kind == "evidence" and s.body is not None]
        ops = [op for op in (getattr(self, "_" + s.kind)(s) for s in self.sections if s.kind != "evidence") if op]
        self.problems += self._answers(ops)
        # 廃止は、残す方のページを書いた後に当てる。新しいページは、そこへリンクするページより先に当てる
        ops.sort(key=lambda op: (ORDER.index(op["op"]), op.get("base") is not None))
        # 直す・まとめるページの質問に、人の答えが出たと伝える `seen` は、数えない(後から足すと、上限に当たって出せなくなる)
        busy, limit = {p for op in ops if op["op"] != "seen" for p in (op["path"], op.get("to"))}, self.session.config["max_pages_per_save"]
        if (count := sum(op["op"] != "seen" or op["path"] not in busy for op in ops)) > limit:
            self.problems.append(f"1 回に扱えるのは {limit} ページまで(今は {count})。下書きを分ける")
        if not ops and not self.problems:
            self.problems.append(f"書くページの区切りが無い(根拠だけでは出せない)。もう書くものが無ければ、`discard {self.draft.id}` で終える")
        used = {i for op in ops for i in [*(op.get("evidence") or []), *pages.cited_ids(op.get("text") or "")]}
        for name, stem in ({} if self.problems else self.stems).items():
            if stem not in used:
                self.problems.append(f"evidence {name}: どのページからも引用されていない(本文に [^{name}] を付ける。要らなくなったなら `remove evidence {name}` で取り消す)")
        if not self.problems and (hidden := refers({"ops": ops}, self.session.hidden, self.view)):  # リンクや引用の先を「無い」と言って、直させない
            raise Unreadable(hidden, HIDDEN)
        moment, lost = now, self.session.repo.state().get("lost") or {}
        while (number := f"{moment:%Y%m%d%H%M%S}-{self.draft.id}") in lost:  # 取り消した前の分と、同じ番号にしない
            moment += timedelta(seconds=1)
        return {"id": number, "by": self.draft.data["by"], "user": person["user"], "email": person["email"], "at": format_time(now), "session": self.draft.data.get("session", ""),
                "plugin": plugin_version(), "unattended": self.draft.unattended, "auto": self.draft.unattended and self.draft.data["maintain"], "evidence": evidence, "ops": ops, "draft": self.draft.data}

    def _overlaps(self) -> list[str]:
        """この下書きで廃止するページに、ほかの区切りが重なっている所。当ててしまうと、自分の操作どうしが「ほかの人が変えた」とぶつかる。"""
        gone = {s.name: self._kept(s) for s in self.sections if s.kind == "retire" and s.head.get("to")}
        closing = {s.name for s in self.sections if s.kind == "close"}
        ends = {s.key: page_path(s.head["to"]) if s.kind == "move" else gone[s.name] for s in self.sections if s.kind in ("move", "retire") and s.head.get("to")}
        if closed := [s for s in self.sections if s.kind not in ("evidence", "close") and (s.name in closing or ends.get(s.key) in closing)]:
            return [f"{s.kind} {short(s.name)}: この下書きで「使わない」にするページ({short(s.name if s.name in closing else ends[s.key])})なので、一緒には渡せない。`remove {s.kind} {short(s.name)}` か `remove close …` で、どちらかを取り消す" for s in closed]
        bare = {s.name for s in self.sections if s.kind == "page" and not s.head.get("base")}
        fresh = {name for name in bare if name not in self.view and not self._came_from(name)}
        selves = [name for name, kept in gone.items() if kept == name]
        if selves:  # 残すページなので、重なっている page を取り消させない
            return [f"retire {short(name)}: まとめ先が、このページ自身。`remove retire {short(name)}` で取り消す" for name in selves]
        return [*(f"{s.kind} {short(s.name)}: この下書きで廃止するページなので、要らない。`remove {s.kind} {short(s.name)}` で取り消す(残す事実は {short(gone[s.name])} に書く)"
                  for s in self.sections if s.kind in ("page", "move", "verify", "question") and s.name in gone),
                *(f"page {short(name)}: この下書きで {short(self._came_from(name))} から移すページなので、`base`(`show {short(self._came_from(name))}` の番号)が要る" for name in sorted(bare) if self._came_from(name)),
                *(f"{s.kind} {short(s.name)}: この下書きで新しく書くページなので、まだ渡せない(`base` が無い)。`remove {s.kind} {short(s.name)}` で取り消し、公開された後に、show で読み直して渡す"
                  + ("(まとめるページの質問に答えが出たのなら、そのページの `seen` を渡す)" if s.kind == "seen" and s.name in gone.values() else "")
                  for s in self.sections if s.kind in ("verify", "seen", "question") and s.name in fresh),
                *(f"retire {short(name)}: まとめ先の {short(kept)} も、この下書きで廃止する。`to` には、最後に残すページを書く" for name, kept in gone.items() if kept in gone)]

    def _answers(self, ops: list[dict]) -> list[str]:
        """質問の答えを伝える `seen` が、ほかの区切りと合わない所。同じ質問を `question` で残すことにもしていれば、答えが出たのかは、渡した AI にしか分からない。"""
        kept = {op["path"]: op["to"] for op in ops if op["op"] == "retire"}
        again = {op["path"]: op["text"] for op in ops if op["op"] == "question"}
        out = []
        for op in [op for op in ops if op["op"] == "seen"]:
            page, home = short(op["path"]), kept.get(op["path"], op["path"])
            answered = question_text(op["question"]) if op["attended"] and not self.draft.unattended else ""
            if op["path"] in kept and not answered:
                unheard, way_back = (f"。{NOT_HEARD}", self.draft.way_back) if op["question"] and self.draft.deaf else ("", "")
                out.append(f"seen {page}: この下書きで廃止するページなので、見直した印は要らない{unheard}。`remove seen {page}` で取り消す(人への質問が残っていれば、残す方へ移る){way_back}")
            if same_question(again.get(home, ""), answered):
                out.append(f"question {short(home)}: {page} に残っている質問と同じ文。`seen {page}` は、その質問に人の答えが出たという意味なので、一緒には渡せない。答えが出たなら `remove question {short(home)}`、まだなら `remove seen {page}` で取り消す(質問は、何も渡さなくても残る)")
        return out

    def _evidence(self, s: Section) -> dict:
        body, path = s.body or "", evidence_path(self.draft.data, s)
        self.stems[s.name] = pages.stem_of(path)
        self.problems += [f"evidence {s.name}: {f.message}" for f in check_local(s.name, s.head.values(), body, self.session.user)]
        return {"path": path, "title": s.head.get("title", ""), "kind": s.head.get("kind", ""), "from": s.head.get("from", ""), "url": s.head.get("url", ""), "body": body}

    def _base(self, s: Section, key: str = "base", path: str | None = None) -> Doc | None:
        """show が出した番号の、その時点のページ。"""
        found, where = read_base(s.head.get(key, "")), f"{s.kind} {short(s.name)}"
        if found is None:
            self.problems.append(f"{where}: {key} は、show が出した番号を、そのまま全部書く(`u` で始まるなら、`+` の後ろも)")
            return None
        oid = found[0]
        path = path or s.name
        came = self._came_from(path) if s.kind != "move" else None
        data = self.session.repo.read_blobs([oid]).get(oid)
        if data is None:
            if self.session.repo.had(self.view.commit, came or path, oid):  # 番号は合っている
                raise Unreadable([came or path], f"{key} の番号の文章を読めない。")
            self.problems.append(f"{where}: {key} の番号のページが無い。show {short(came or path)} をやり直して、番号を写す")
            return None
        text = data.decode("utf-8", "replace").replace("\r\n", "\n")
        try:
            doc = Doc.parse(text)
            if came:  # 同じ下書きで移してくるページは、当てるときには、リンクが移した先からの形になっている
                doc.body = pages.rewrite_links(doc.body, path, self.view.__contains__, old_source=came)
            return doc
        except YamlError:
            if s.kind != "page":  # このまま印だけを足すと、壊れた frontmatter が本文に落ち、ページとして読まれなくなる
                self.problems.append(f"{where}: {short(came or path)} の frontmatter が壊れている。先に page で、全部の項目と本文を書き直す(名前も決まりに合わなければ、新しい場所に page だけで書き、元のファイルは人に伝える)")
                return None
            return Doc({}, text)

    def _came_from(self, path: str) -> str | None:
        """同じ下書きの move で移してくるページなら、移す前の場所。"""
        return next((o.name for o in self.sections if o.kind == "move" and page_path(o.head.get("to", "")) == path), None)

    def _live(self, path: str) -> str:
        return pages.successor(path, lambda p: load(self.view, p, soft=True))

    def _kept(self, s: Section) -> str:
        """retire で残す方のページ。同じ下書きで移すなら、移した先。"""
        target = self._live(page_path(s.head.get("to", "")))
        return next((page_path(o.head["to"]) for o in self.sections if o.kind == "move" and o.name == target and o.head.get("to")), target)

    def _op(self, s: Section, **values: object) -> dict:
        # 読んだ文章に重なっていた書き込みと、今重なっている書き込み。どれかが下書きに戻るか取り消されたら、土台が無くなったと分かる
        _, read = read_base(s.head.get("base", "")) or ("", [])
        return {"op": s.kind, "path": s.name, "needs": list(dict.fromkeys([*read, *self.layers.get(s.name, [])])), **values}

    def _ids(self, text: str) -> str:
        """下書きの中の短い名前を、根拠のファイルの名前に置き換える。"""
        return pages.map_prose(text, lambda t: pages.FOOTNOTE_REF_RE.sub(lambda m: f"[^{self.stems.get(m.group(1), m.group(1))}]", t))

    def _page(self, s: Section) -> dict | None:
        where = f"page {short(s.name)}"
        fields: dict = {k: s.head[k] for k in ("type", "title", "description", "confidence") if s.head.get(k)}
        for key in ("tags", "keywords"):
            if key in s.head:
                fields[key] = [t for t in map(str.lower, s.list(key)) if not repeats_folder(t, s.name)] if key == "tags" else s.list(key)  # 外したことは、受け取った時に知らせる(_tell_dropped)
        if "recheck_when" in s.head:
            fields["recheck_when"] = s.head["recheck_when"]
        if "valid_days" in s.head:
            if s.head["valid_days"] and not re.match(r"^\d{1,5}$", s.head["valid_days"]):
                self.problems.append(f"{where}: valid_days は数字で書く(既定に戻すなら空にする)")
            fields["valid_days"] = int(s.head["valid_days"]) if re.match(r"^\d{1,5}$", s.head["valid_days"]) else None
        if fields.get("confidence") and fields["confidence"] not in CONFIDENCES:
            self.problems.append(f"{where}: confidence は {' か '.join(CONFIDENCES)}")
        base, why = None, self._said(s, "why", WHY_MAX)
        doc = self._base(s) if s.head.get("base") else None
        home = self._came_from(s.name) or s.name  # 同じ下書きで移してくるページなら、読んだのは移す前の場所
        if doc is None and home in self.view and (s.head.get("base") or any(not fields.get(k) for k in NEW_PAGE_REQUIRED)):
            # どの文章を読んで書いたか分からないので、今の番号を覚えておく。移してくるページなら、一緒に渡した move の番号が、読んだ文章の番号
            read = next((o.head.get("base", "") for o in self.sections if o.kind == "move" and o.name == home != s.name), "")
            self.draft.data.setdefault("clashed", {}).setdefault(s.name, read if _known(self.session, home, read) else base_of(self.view, home))
        if s.head.get("base"):
            if doc is None:
                return None
            base = snapshot(doc, s.name, self.view)
        else:
            self.problems += [f"{where}: {k} が無い(今あるページを直すときは base を書く)" for k in NEW_PAGE_REQUIRED if not fields.get(k)]
            if s.body is None:
                self.problems.append(f"{where}: 本文が無い(項目の後に `---` だけの行を置き、その次から書く)")
            if s.name not in self.view:
                self.problems += [f"{where}: {p}" for p in [self._scope_problem(s.name)] if p]
        # ぶつかった後に番号だけを替えると、相手の文章や項目を、自分の古い分で消すことになる
        clashed = self.draft.data.get("clashed", {}).get(s.name)
        if clashed is not None and s.head.get("base") and (read_base(s.head["base"]) or [""])[0] != (read_base(clashed) or [""])[0]:
            self.stale.add(s.name)
            self.problems.append(f"{where}: base だけを替えると、相手の直しが消える。前に渡した項目と本文を、今のページを生かして、1 回で全部書き直す(やめる項目があれば、`remove page {short(s.name)}` も一緒に渡す)")
        if self.problems:
            return None
        text = None
        if s.body is not None:
            title = fields.get("title") or (base or {}).get("title", "")
            came = self._came_from(s.name)  # show で読んだのは移す前の場所なので、写したリンクも、そこからの形になっている
            body = pages.rewrite_links(s.body, s.name, self.view.__contains__, old_source=came) if came else s.body
            text = canonical(self._ids(body), title, s.name, self.view)
            self.problems += [f"{where}: {f.message}" for f in check_local(s.name, s.head.values(), s.body, self.session.user)]
        op = self._op(s, base=base, fields=fields, text=text, why=why)
        if base and any(o.kind == "retire" and self._kept(o) == s.name for o in self.sections):
            # まとめてよいのは、読んだこの文章に、廃止する方の事実があるから。ほかの人がその文を消していても、別の所を直しただけなら、合わせられてしまう
            op["read"] = text_mark(doc)
        needs, op["leans"] = self._leans_on(s.name, text or "")
        op["needs"] = list(dict.fromkeys([*op["needs"], *needs]))
        return op

    def _leans_on(self, path: str, text: str) -> tuple[list[str], list[str]]:
        """リンクの先のページや引用した根拠が、まだ公開していない書き込みの中にしか無ければ、その書き込み。

        後ろは、リンクの先を案内だけのページにした(移した・まとめた)、まだ公開していない書き込み。リンクはその先へ張り替えて出すので、
        一緒に待つ。無くなっても、リンクの先は元のまま残るので、ぶつかったことにはしない。
        """
        linked = [p for p in (pages.resolve(path, link) for link in pages.links_in(text)) if p and p in self.view]
        cited = set(pages.cited_ids(text)) - set(self.stems.values())
        if not self.layers or not (linked or cited):
            return [], []
        main = Tree(self.session.repo, self.session.repo.tip())
        guides: list[str] = []
        for p in linked:
            passed: list[str] = []
            if pages.successor(p, lambda q: passed.append(q) or load(self.view, q, soft=True)) != pages.successor(p, lambda q: load(main, q, soft=True)):
                guides += passed[:-1]
        return [*(i for p in linked if p not in main for i in self.layers.get(p, [])),
                *(c["id"] for c in Outbox(self.session.repo).load() for e in c.get("evidence", []) if pages.stem_of(e["path"]) in cited and e["path"] in self.view and e["path"] not in main)], list(dict.fromkeys(i for p in guides for i in self.layers.get(p, [])))

    def _scope_problem(self, path: str) -> str | None:
        problem = scope_problem(path, self.view.scopes())
        if problem and f"{BUNDLE}/{scope_of(path)}/.gitkeep" in self.session.hidden:
            raise Unreadable([f"{BUNDLE}/{INDEX}"], f"scope「{scope_of(path)}」を足す書き込みは、まだ公開していなくて、重ねて読めない。")
        # 別のプロジェクトで書きかけた下書きの続きは、書いた時の scope にも置ける
        allowed = list(dict.fromkeys([*self.session.writable_scopes(), *filter(None, [self.draft.data.get("scope")])]))
        if problem or self.draft.data["maintain"] or path.split("/")[1] in allowed:
            return problem
        return f"新しいページを置けるのは {' と '.join(allowed)} だけ(ほかの scope のページは、直す・確かめるだけにする)"

    def _verify(self, s: Section) -> dict | None:
        doc = self._base(s)
        unknown = [i for i in s.list("evidence") if i not in self.stems]
        if unknown:
            self.problems.append(f"verify {short(s.name)}: 根拠「{unknown[0]}」が、この下書きに無い。確かめ直した今回の記録を evidence で足す")
        return self._op(s, read=text_mark(doc), evidence=[self.stems[i] for i in s.list("evidence") if i in self.stems]) if doc else None

    def _move(self, s: Section) -> dict | None:
        doc, target = self._base(s), page_path(s.head.get("to", ""))
        self.problems += [f"move {short(s.name)}: {p}" for p in [self._scope_problem(target)] if p]
        return self._op(s, read=text_mark(doc), to=target) if doc else None

    def _retire(self, s: Section) -> dict | None:
        if not self.draft.data["maintain"]:
            answers = "".join(f" と `remove seen {short(o.name)}`" for o in self.sections if o.kind == "seen" and o.name in (s.name, self._kept(s)))  # そのとおりに直さないのに、質問だけが消える
            self.problems.append(f"retire {short(s.name)}: ページをまとめるのは、見直しのときだけ。`remove retire {short(s.name)}`{answers} で取り消し、片方を直すか、確かめた記録を足すだけにする(人にまとめるよう頼まれたのなら、`discard {self.draft.id}` でこの下書きを消し、`guide maintain` を読んで、新しい下書きを `save --maintain` で渡す)")
            return None
        doc, target = self._base(s), self._kept(s)
        self._merges(s.name, target)
        to_read, to_needs = None, []
        if not any(o.kind == "page" and self._live(o.name) == target for o in self.sections):
            other = self._base(s, "to_base", target)
            to_read = text_mark(other) if other else None
            _, read = read_base(s.head.get("to_base", "")) or ("", [])
            to_needs = list(dict.fromkeys([*read, *self.layers.get(target, [])]))
        return self._op(s, read=text_mark(doc), to=target, to_read=to_read, to_needs=to_needs) if doc else None

    def _merges(self, path: str, target: str) -> None:
        """まとめてよい組で、残す方が合っているか。"""
        came = {page_path(s.head["to"]): s.name for s in self.sections if s.kind == "move" and s.head.get("to")}
        new = {s.name for s in self.sections if s.kind == "page" and not s.head.get("base")}
        back = {s.name for s in self.sections if s.kind == "reopen"}
        try:
            refused = merge_rule(self.view, path, target, came, new, back, self.session.config, self.session.now)
        except Unreadable:  # この後で当てるときに、同じ所で止まる
            return
        if refused:
            self.problems.append(f"retire {short(path)}: {refused.why}。{_undo(self.sections, refused)}")

    def _seen(self, s: Section) -> dict | None:
        doc, attended = self._base(s), " ".join(s.key) in self.draft.data["attended"]  # 人がいる作業が渡したか(apply._answered が見る)
        return self._op(s, read=text_mark(doc), unused=strings_of(doc.get(X_UNUSED)), question=pages.question_of(doc), attended=attended) if doc else None

    def _said(self, s: Section, key: str, limit: int) -> str:
        """ページか履歴に残る 1 行の文。"""
        text, where = one_line(s.head.get(key, "")), f"{s.kind} {short(s.name)}"
        if len(text) > limit:
            self.problems.append(f"{where}: {key} は {limit} 文字までにする(今は {len(text)})")
        self.problems += [f"{where}: {f.message}" for f in [*check_local(s.name, [text], "", self.session.user), *check_text(s.name, text, hint=True)]]
        return text

    def _close(self, s: Section) -> dict | None:
        doc, why = self._base(s), self._said(s, "why", WHY_MAX)
        if self.draft.unattended:
            self.problems.append(f"close {short(s.name)}: 「使わない」にするかは、人が選ぶ。人が見ていない実行では付けられないので、`remove close {short(s.name)}` で取り消し、`question {short(s.name)}` に、人に聞くことを書いて残す")
        return self._op(s, read=text_mark(doc), why=why) if doc else None

    def _reopen(self, s: Section) -> dict | None:
        doc = self._base(s)
        if self.draft.unattended:
            self.problems.append(f"reopen {short(s.name)}: 人が「使わない」と決めたページなので、人が見ていない実行では戻せない。`remove reopen {short(s.name)}` で取り消す")
        return self._op(s, read=text_mark(doc)) if doc else None

    def _question(self, s: Section) -> dict | None:
        doc, text = self._base(s), self._said(s, "text", QUESTION_MAX)
        return self._op(s, read=text_mark(doc), text=text) if doc else None


# ---------------------------------------------------------------------------
# 受け取る
# ---------------------------------------------------------------------------

# 候補に添える、迷った所の長さ
UNSURE_MAX = 500
CHOOSE = "選択肢を出すツール(Claude Code は AskUserQuestion、Copilot は ask_user、OpenCode は question)で、1 回にまとめて聞く(1 問ずつしか出せないツールなら、続けて出す)。文章で聞かない。質問は、その画面だけを読めば答えられるように書く。"
# ページに残った質問の聞き方
HOW_TO_ASK = "選択肢を出して人に聞く(ページは、パスでなく題名で質問の文に書き、「分からない」も選べるようにする)"
NOT_HEARD = "人が見ていない実行の下書きなので、`seen` を渡しても、質問に人の答えが出たとはみなさない"
LAST_ONLY = "`--pick` と `--answered` は、`end` で終える最後の分と一緒に渡す。いま渡した分は受け取っていない"
HAND_BACK = "裏で書いている `wiki-write` なら、聞かずに、この返事の全部を、頼んだ側に返して終わる。この質問への人の答えが届いたら(もう渡されていれば、返さずに)、下のとおりに続ける。"
NOT_IN_REVIEW = "--later は、見直しの下書きでは使えない。決められなければ、`guide maintain` のとおりに `question` で、人に聞くことをページに残す"
UNEXPLAINED = "今あるページの文章を直すなら、`page` の項目に `why: <分かったことと、どう直したかを 1 行で>` を足す(履歴に残る。本文は送り直さなくてよい)"
GIVE_UP = "それでも同じなら、今はやめてよい(後で wiki を使う AI に、書きかけがあると知らせる)。"
IN_PLACE = "渡し方: 置いたファイルの中で、直す所だけを直し、同じコマンドをもう一度動かす(合い言葉は、前に出たものをそのまま使う)"


def receive(session: Session, text: str | None, draft_id: str | None, by: str, maintain: bool = False, review: str = "", reviewer: str = "",
            asked: bool = False, pick: list[str] | None = None, later: str | None = None, answered: bool = False, declared: bool = False, placed: list[int] | None = None, part: int = 1) -> Reply:
    """asked: 人に頼まれた。pick: 人が選んだ新しいページ(空なら、どれも選ばなかった)。初めて渡すときに付けたら、下書きの前に選んでもらった分。later: 人が答えられないので、答えをもらうまで残す(中身は、次に聞く、迷った所。無ければ空)。answered: 迷った所の答えをもらった。declared: 人が見ていない実行だという、AI の申告。placed: 下書きをファイルで渡したなら、そのファイルの印。part: 返事の何番目の部を読むか。"""
    given = bool(text and text.strip())
    # 公開を待っている分を直すか、答えを待つことにするなら、前の文章のまま、先に出さない。待っているほかの分は、次に出すときに、一緒に出る
    take = given or later is not None
    session.sending = not (take and draft_id and Outbox(session.repo).of_draft(draft_id))
    session.require_writable()
    if session.write == "ask" and not (asked or maintain or draft_id):
        raise WikiError(ONLY_ASKED, state="off")
    session.require_permission()
    if (answered or pick == []) and not draft_id:
        raise WikiError("--answered と、パスを書かない --pick は、`save --id <番号>` と一緒に使う", state="errors")

    def only_people(data: dict) -> None:
        """人の答えを、AI が代わりに決めない。公開待ちから戻したり、区切りを入れたりする前に断る。"""
        if (pick is not None or answered) and _nobody(data, declared):
            raise WikiError(f"人が見ていない実行では、--pick と --answered は使えない(答える人がいない)。{_leave_it(draft_id, bool(maintain or data.get('maintain')))}{_way_back(draft_id, declared)}"
                            + ("。いま渡した区切りは受け取っていないので、もう一度、一緒に渡す" if given else ""), state="errors")

    def only_passed(data: dict) -> None:
        if not given:
            _refuse_left(data, "`--review` の代わりに `--file` を付けて動かし、もう一度審査を受ける" if review else "同じコマンドに `--file` を足して動かす")
    if answered and later is not None:
        raise WikiError("--answered と --later は、一緒に使えない", state="errors")
    if later is not None and maintain:
        raise WikiError(NOT_IN_REVIEW, state="errors")
    if not draft_id and (not ACTOR_RE.match(by or "")):
        raise WikiError("--by に、書いている AI を <ハーネス>/<モデル> の形で書く(例: claude-code/claude-opus-5-6)", state="errors")
    parsed = parse(text or "") if given or not draft_id else None
    unread = ["", *(f"- {p}" for p in parsed.problems)] if parsed else []
    waiting = Outbox(session.repo).of_draft(draft_id) if draft_id else None
    if parsed and parsed.problems and waiting:  # 読めないものと引き換えに、下書きへ戻さない
        left = f"直しか取り消しを頼まれている({STOPPED})" if waiting.get("stop") else "そのまま公開を待っている"
        return Reply("errors", [f"下書きを読めなかった。前に受け取った分は、{left}。直すなら、もう一度渡す。", *unread, "", IN_PLACE if placed else f"渡し方: `save --id {draft_id}`。{_next_mark(draft_id)}"], unread=True)
    if parsed and parsed.more and (pick is not None or answered):  # まだ渡していないページを、選ばれなかったことにしない
        raise WikiError(LAST_ONLY, state="errors")
    if later is not None and waiting and waiting["draft"].get("maintain"):  # 断るだけなのに、公開待ちから外さない
        raise WikiError(NOT_IN_REVIEW, state="errors")
    if waiting:
        only_people(waiting["draft"])
        only_passed(waiting["draft"])
    draft = Draft.load(session, draft_id, take_back=take) if draft_id else Draft.new(session, by, maintain)
    only_people(draft.data)
    only_passed(draft.data)
    if draft.data.get("owed"):
        if not take:  # 取り下げた文章を、直しを受け取らないまま、前の審査や答えで公開しない。中身を読むだけの分と同じに返す
            review, pick, answered = "", None, False
        elif not (parsed and parsed.problems):  # 読めない直しは、受け取っていない
            draft.settle_debt()
    draft.alone, draft.way_back = _nobody(draft.data, declared), _way_back(draft.id, declared)
    if by and ACTOR_RE.match(by):
        draft.data["by"] = by
    if later is not None and draft.data["maintain"]:
        raise WikiError(NOT_IN_REVIEW, state="errors")
    draft.reading = bool(draft_id) and not given and not review
    more = False
    chosen = [page_path(p) for p in pick or []]
    if parsed:
        if parsed.problems:
            # 読めなかった下書きは入れない。前に受け取った分は残っている
            flags = [*([" ".join(["--pick", *map(short, chosen)])] if pick is not None else []), *(["--answered"] if answered else []), *([f'--later "{one_line(later)}"'.replace(' ""', "")] if later is not None else [])]
            how = IN_PLACE if placed else f"渡し方: `{' '.join([f'save --id {draft.id}', *flags])}`。{_next_mark(draft.id)}" if draft_id else (f"`{' '.join(flags)}` も、もう一度付ける。" if flags else "") + _next_mark("")
            draft.data["tries"] += part == 1  # 理由の続きを読むだけの分は、数えない
            draft.reading = True  # 受け取っていないので、下書きは前のまま(戻った理由も残る)
            return _again(draft, "errors", ["下書きを読めなかった。直して、もう一度渡す。", *unread], how, keep=bool(draft_id), unread=True)
        decided = answered and "unsure" in draft.data and not _undecided(session, draft)  # 答えに合わせてページを分けたり移したりした分は、書くかを聞き直さない
        clashed = draft.data.setdefault("clashed", {})
        for s in draft.sections:  # ぶつかったと言われていなくても、番号だけを替えると、その間に入った相手の直しを消す
            if s.kind == "page" and read_base(s.head.get("base", "")):
                clashed.setdefault(s.name, s.head["base"])
        bases = {s.name: s.head.get("base", "") for s in parsed.sections if s.kind == "page"}
        came = {page_path(s.head["to"]): s.name for s in [*draft.sections, *parsed.sections] if s.kind == "move" and s.head.get("to")}
        for name in _rewritten(draft.sections, parsed):
            # 番号が無いか、写し間違えていれば、どの文章を読んで書き直したのかが分からない。前に読んだ番号を、覚えたままにする
            if name not in bases or _known(session, came.get(name, name), bases[name]):
                clashed.pop(name, None)
        draft.data["sections"] = [s.as_dict() for s in merge(draft.sections, parsed)]
        for key in ("chosen", "shown"):  # 外したページの答えは、後で同じパスに書いた、別の中身には使わない
            draft.data[key] = [p for p in draft.data.get(key) or [] if ("page", p) not in parsed.removed]
        more = draft.data["more"] = parsed.more
        if placed:  # ファイルが残っても(この後の失敗、ほかのプログラムが使用中)、渡した後だと分かる
            draft.data.setdefault("passed", []).append(placed)
        draft.sign(True, pick is not None or answered, declared)
        draft.note_hands(parsed.sections)
        _tell_dropped(session, parsed.sections)
        if decided:
            draft.data["chosen"] = [*(draft.data.get("chosen") or []), *_undecided(session, draft)]
    elif draft.data.get("more"):  # 半分だけを出すと、続きで別のページに移すはずだった事実が消える
        if pick is not None or answered:
            raise WikiError(LAST_ONLY, state="errors")
        if later is not None:
            draft.data["unsure"] = one_line(later)[:UNSURE_MAX] or draft.data.get("unsure", "")
            draft.store("more")
        return Reply("more", ["まだ途中までしか受け取っていない。続きの区切りを渡し、最後の分を `end` で終える(もう残りが無ければ、区切りを 1 つ、そのまま渡して `end` で終える)。",
                              _next_mark(draft.id), *_written(draft)], draft)
    else:
        draft.sign(False, pick is not None or answered, declared)
    agreed = draft.data.get("agreed") or []
    if answered:
        # 聞いた分だけ。答えと一緒に新しく足した分や、聞いた後に中身が変わった分は、もう一度聞く。人が見ていない実行の答えは、覚えない
        asked_of = draft.data.pop("closing", None) or []
        agreed = agreed if draft.unattended else [*agreed, *asked_of]
    # 取り消した分の答えは、前に覚えたものも消す(後で同じものを渡したときに、聞かずに進んでしまう)
    left = {s.name for s in draft.sections if s.kind == "close"}
    draft.data["agreed"] = [a for a in agreed if a[0] in left]
    if pick is not None and not draft_id:  # 下書きを作る前に選んでもらった分。選ばれていないページが混ざっていれば、消さずに、この後で聞く
        if unknown := [p for p in chosen if p not in _new_pages(session, draft)]:
            raise WikiError(f"{short(unknown[0])} は、この下書きの新しいページではない。`--pick` には、人が選んだ新しいページのパスだけを書いて、もう一度渡す", state="errors")
        draft.data["chosen"] = chosen
    elif pick is not None:
        given_now = {s.name for s in parsed.sections if s.kind == "page"} if parsed else set()
        if left := [p for p in _undecided(session, draft) if p in given_now and p not in chosen]:  # 渡したばかりのページを、黙って捨てない
            raise WikiError(f"いま渡した新しいページ {'、'.join(map(short, left))} が、`--pick` に無い。書くなら `--pick` に足し、書かないなら区切りから外して、もう一度渡す(いま渡した区切りは受け取っていない{'。公開を待っていた分は、下書きに戻した' if waiting else ''})", state="errors")
        done = _pick(session, draft, chosen, "。公開を待っていた分は、下書きに戻した" if waiting else "")
        if done:
            return done
    # 新しいページを選んでもらうかは、書き始めた所の書き方で決める。続きをする所の書き方や、頼まれた印では変えない
    draft.data.setdefault("propose", session.write == "propose" and not (asked or draft.data["maintain"]))
    if answered:
        _heard(draft)
    # 選んでもらうのを待つだけで、迷った所が無ければ、今あるページの直しは待たせない(_wait)
    if later is not None and (later.strip() or "unsure" in draft.data or not (draft.data["propose"] and _undecided(session, draft))):
        draft.data["unsure"] = one_line(later)[:UNSURE_MAX] or draft.data.get("unsure", "")
    if pick is not None or answered:
        draft.reading = False
        for key in ("since", "asking", "closed"):
            draft.data.pop(key, None)
    if more:
        draft.store("more")
        return Reply("more", [f"受け取った({len(draft.sections)} 区切り)。続きを `save --id {draft.id}` で渡す。最後の分は `end` で終える。", _next_mark(draft.id)], draft)

    reason = draft.data.get("reason", "") if draft.reading else ""
    draft.store("ready")  # ここから先で落ちても、渡された下書きは残る
    try:
        return _go_on(session, draft, given, reason, review, reviewer, later is not None)
    except (Unreadable, GitError, Busy) as e:  # 渡された分のせいではないので、直した回数に数えない。同じ下書きをもう一度渡すと、2 つになる
        again = f"下書きは受け取ってあるので、少し待ってから、{'同じコマンドをもう一度' if review else f'`save --id {draft.id}` だけを'}動かす。"
        if isinstance(e, Busy):
            return Reply("busy", [f"この PC で、ほかの AI が同じ wiki を書いていて、順番が来なかった。{again}"], draft)
        return Reply("errors", [f"{e}。", "", f"{again}{GIVE_UP}"], draft)


def _refuse_left(data: dict, way: str) -> None:
    """この下書き(data)の直しを置いただけで、渡し忘れていれば断る。進めると、直す前の文章や、人の答えと違うものが公開される。way: 渡し方。"""
    if left := not_passed(data):
        raise WikiError(f"下書き {data['id']} の直しが、置いたままで、まだ渡されていない: `{left}`。渡すなら、{way}(前に渡した同じ区切りは、この中身に替わる)。要らなくなったなら、ファイルの中身を空にして、同じコマンドを動かす", state="errors")


def _nobody(data: dict, declared: bool) -> bool:
    """いま動かしているのが、人のいない実行か。申告(declared)は、同じ AI が続けている間は、付け忘れても続く。"""
    return declared or unattended() or bool(agent_mark()) and data.get("declared") == agent_mark()


def _leave_it(draft_id: str | None, maintain: bool) -> str:
    """答える人がいないときに、どうするか。"""
    if maintain:
        return "決められないことは、`question` で、人に聞くこととしてページに残す"
    how = f"`save --id {draft_id} --later` で" if draft_id else "`--pick` を外して、下書きを渡す。人に聞くことがあれば(「提案」の新しいページも)、`--later` も付けて"  # まだ受け取っていない下書きには、番号が無い
    return f"{how}、この PC に残す(次に人がいる作業で聞く)"


def _way_back(draft_id: str, declared: bool) -> str:
    """人がいないと分かるのが、この作業の前の申告だけなら、人が戻ってきたときの進み方。"""
    return "" if declared or unattended() else f"。人が、いまここで答えられるなら、`discard {draft_id}` で消し、`--unattended` を付けずに、もう一度全部を渡す"


def _rewritten(old: list[Section], new: Parsed) -> list[str]:
    """前に渡した分が残らないページ。取り消したか、本文ごと書き直したか、本文の無い page の項目を全部書き直した。"""
    before = {s.key: s for s in old}
    return [name for kind, name in new.removed if kind == "page"] + [s.name for s in new.sections if s.kind == "page" and s.key in before and (
        s.body is not None if before[s.key].body is not None else before[s.key].head.keys() - {"base"} <= s.head.keys())]


def _known(session: Session, path: str, base: str) -> bool:
    """このページの番号として、合っているか。まだ下書きをしまっていないので、中身を取り寄せられなくても止まらない。"""
    found = read_base(base)
    try:
        return bool(found and (session.repo.had(session.open().commit, path, found[0]) or session.repo.read_blobs([found[0]])))
    except WikiError:
        return False


def _new_pages(session: Session, draft: Draft) -> list[str]:
    moved = {page_path(s.head["to"]) for s in draft.sections if s.kind == "move" and s.head.get("to")}
    return [s.name for s in draft.sections if s.kind == "page" and not s.head.get("base") and s.name not in session.open() and s.name not in moved]


def _undecided(session: Session, draft: Draft) -> list[str]:
    """新しいページのうち、書くかどうかを、まだ選んでもらっていないもの。"""
    return [p for p in _new_pages(session, draft) if p not in (draft.data.get("chosen") or [])]


def _show(draft: Draft, paths: list[str]) -> None:
    """書くかどうかを人に聞くように、返事に出した新しいページを覚える。人がいなければ、だれも見ていない。"""
    if not draft.alone:
        draft.data["shown"] = list(dict.fromkeys([*(draft.data.get("shown") or []), *paths]))


def _heard(draft: Draft) -> None:
    """迷った所の答えをもらった。聞いた文も忘れる(後で同じ文の迷った所が付いても、聞いたことにしない)。"""
    draft.data.pop("unsure", None)
    draft.data.pop("heard", None)


def _pick(session: Session, draft: Draft, chosen: list[str], back: str) -> Reply | None:
    """人が選ばなかった新しいページと、そこでだけ使う根拠を外す。何も残らなければ、下書きを消す。人に見せるように返事に出していないページ(shown に無い)は、外さない。"""
    settled = draft.data.get("chosen") or []
    new = _undecided(session, draft)
    again = [p for p in chosen if p in settled and p in _new_pages(session, draft)]
    chosen = [p for p in chosen if p not in again]
    if again and not chosen:  # もう選んでもらった分を、書き直しと一緒にもう一度挙げただけ。まだ聞いていないページがあれば、消さずに、この後で聞く
        return None
    unknown = [p for p in chosen if p not in new]
    if unknown:
        raise WikiError(f"{short(unknown[0])} は、この下書きの新しいページではない。選べるのは {'、'.join(map(short, new)) or 'もう無い'}", state="errors")
    shown = draft.data.get("shown") or []
    if not chosen and (unseen := [p for p in new if p not in shown]):  # 何が消えるのかを、人も AI も知らないまま、消さない
        refused = "、".join(short(p) for p in new if p in shown)
        raise WikiError(f"人にまだ見せていない新しいページがあるので、`--pick` では、どれも取り消さない: {'、'.join(map(short, unseen))}。これから聞くなら、{f'書かないことになった {refused} を `remove page` で外し、' if refused else ''}`save --id {draft.id}` の返事のとおりに聞く。これも書かないなら、`remove page <パス>` で外す(ほかに書くものが無ければ、`discard {draft.id}`)。いま一緒に渡した区切りがあれば、受け取っていない{back}", state="errors")
    draft.data["chosen"] = [*settled, *chosen]
    if draft.data.get("heard") == draft.data.get("unsure"):  # 迷った所は、新しいページと一緒に聞いたものだけ、答えをもらったことにする。聞いた後で書き足した分は残す
        _heard(draft)
    gone = [p for p in new if p not in chosen and p in shown]
    kept, _ = _split(draft.sections, set(gone))
    if any(s.kind != "evidence" for s in kept):
        draft.data["sections"] = [s.as_dict() for s in kept]
        if gone:
            session.notes.append(f"選ばれなかったので取り消した: {'、'.join(map(short, gone))}")
        return None
    with session.repo.lock():
        forget_draft(session.repo, {"draft": draft.data})
    return Reply("published", ["書かないことになったので、下書きを消した。これで終わり。"])


def _doubt(draft: Draft) -> list[str]:
    return [f"まだ人に聞いていない、迷った所: {draft.data['unsure'] or '(書いていない。下書きを読んで決める)'}"] if "unsure" in draft.data else []


def _each(about: str) -> str:
    """2 ページ以上を、ページごとに選んでもらう聞き方。about は、題名に添えるもの。"""
    return f"いくつでも選べる形にし、題名を選択肢に、{about}をその説明にする(選択肢に説明を付けられないツールなら、質問の文の下に、題名と{about}を並べる。選択肢の数に上限があれば、質問を分ける)"


def _titles(session: Session, draft: Draft) -> list[str]:
    """この下書きで書く・変えるページと、その題名。題名も変えるなら、新しい方。"""
    came = {page_path(s.head["to"]): s.name for s in draft.sections if s.kind == "move" and s.head.get("to")}
    found: dict[str, str] = {}
    for s in draft.sections:
        if s.kind != "evidence":
            found[s.name] = s.head.get("title") or found.get(s.name) or text_of((load(session.open(), came.get(s.name, s.name)) or Doc({})).get("title"))  # 移した先は、まだ無い
    twice = {came[path] for path in found if path in came}  # 移して直すページは、移した先だけを出す。題名が 2 つ並ぶと、別のページに見える
    return [f"- {short(path)}" + (f": {one_line(title)}" if title else "") for path, title in found.items() if path not in twice]


def _asked(op: dict) -> list[str]:
    """「使わない」にしてよいかを聞いた、ページと、そのときの文章と、理由。"""
    return [op["path"], op["read"], op["why"]]


def _wait(session: Session, draft: Draft, new: list[dict], alike: list[str], later: bool, closing: list[dict]) -> Reply:
    """人の答えを待つ。new は、書くかどうかを選んでもらう新しいページ。迷った所(unsure)があれば、一緒に聞く。closing(「使わない」にするページ)は、新しいページが決まった後で聞く。"""
    draft.data["waiting"] = [op["path"] for op in new]
    if later:
        draft.data.setdefault("since", time.time())
        draft.data["closed"] = draft.data.get("closed", 0) + bool(draft.data.pop("asking", False))
    unsure, days = "unsure" in draft.data, f"{session.config['candidate_days']} 日のうちに"
    rest, away = _split(draft.sections, set(draft.data["waiting"]))
    if later and new and not unsure and any(s.kind != "evidence" for s in rest):  # 今あるページの直しと、確かめた記録は、待たせずに進める
        apart = Draft(session, {**copy.deepcopy(draft.data), "id": secrets.token_hex(4), "sections": [s.as_dict() for s in away], "tries": 0, "packets": 0, "review": {}, "clashed": {}})
        apart.store("later")
        draft.data["sections"] = [s.as_dict() for s in rest]
        draft.data.pop("waiting")
        draft.store("ready")
        session.notes.append(f"新しいページ({'、'.join(short(op['path']) for op in new)})は、候補 {apart.id} に分けて、この PC に残した。下は、残りの直しの分")
        return _go_on(session, draft, True, "", "", "")
    if later:
        draft.store("later" if new else DOUBT)
        return Reply("later", [f"人の答えを待つ分として、この PC に残した: {_pages_in(draft.data)}。{days if new else ''}人が答えられる作業があれば、そこで聞く。今はこれで終わり(迷っていないページも入っていたら、`remove` で外し、別の下書きで渡して進める)。"], draft)
    draft.data["asking"] = not draft.alone
    _show(draft, draft.data["waiting"])
    draft.data["heard"] = draft.data.get("unsure") if new and not draft.alone else None
    draft.store("ask" if new else DOUBT)
    cannot = f"- 質問を閉じられたら: 前にも {draft.data['closed']} 回、答えをもらえなかったので、要らないものとして `discard {draft.id}` で消し、消したことを 1 行で伝える" if draft.data.get("closed", 0) >= 2 else \
        f"- 人が答えられないなら(自動の実行、選択肢を出すツールが無い、質問を閉じられた): `save --id {draft.id} --later \"<迷った所>\"`(中身に迷った所が無ければ、`--later` だけにする)"
    if draft.alone:  # 使えないコマンドを案内しない
        left = f"。`remove close <パス>` を渡して外し、人に聞くことを 1 行で書いた `question <パス>` に替える(`save --id {draft.id}`)" if closing and not new else f"。{_leave_it(draft.id, draft.data['maintain'])}"
        return Reply("ask", [f"人に選んでもらってから進めるもの({_pages_in(draft.data)})だが、人が見ていない実行なので、ここでは決められない{left}{draft.way_back}。{_next_mark(draft.id)}"], draft)
    doubt = ["迷った所に関わるページは、パスでなく題名で、質問の文に書く:", *_titles(session, draft), "", *_doubt(draft), "", *alike] if unsure else []
    how = f"- 場所を変えるなら、`remove page <前のパス>` と、新しいパスの `page`(項目と本文の全部)を渡す。{_next_mark(draft.id)}"
    if closing and not new:
        draft.data["closing"] = [_asked(op) for op in closing]
        draft.store(DOUBT)
        titles = {op["path"]: text_of((load(session.open(), op["path"]) or Doc({})).get("title")) for op in closing}
        only = "" if unsure or any(s.kind not in ("close", "evidence") for s in draft.sections) else f"ほかに無ければ、`discard {draft.id}`"
        if len(closing) == 1:
            question = "「下記のページを「使わない」にしてよいですか?」その下に、行を分けて、題名と理由を書く。選択肢は「使わない」と「そのまま残す」(検索・似たページ・見直しに出なくなる。本文と記録は残り、また使える)"
            yes, no, only = "「使わない」が選ばれたら", "「そのまま残す」なら", only and f"({only})"
        else:
            question = f"「下記のページのうち、どれを「使わない」にしますか?」{_each('理由')}。選んだページは検索・似たページ・見直しに出なくなること(本文と記録は残り、また使える)と、選ばないページはそのまま残ることも、質問の文に入れる"
            yes, no, only = "全部が選ばれたら", "選ばれなかったページがあれば、その全部について", only and f"(どれも選ばれず、{only})"
        return Reply("ask", [
            HAND_BACK, "",
            f"「使わない」にするページは、人に選んでもらう。{CHOOSE}",
            f"質問の文: {question}:",
            *(f"- {short(op['path'])}: {one_line(titles[op['path']])} — {op['why']}" for op in closing), "", *doubt,
            f"- {yes}: `save --id {draft.id} --answered`(迷った所の答えで直す区切りがあれば、一緒に渡す)",
            f"- {no}: `remove close <パス>` を、`save --id {draft.id} --answered` で渡す{only}",
            f"- 人が答えられないなら(選択肢を出すツールが無い、質問を閉じられた): `remove close <パス>` と、人に聞くことを 1 行で書いた `question <パス>` を、`save --id {draft.id}` で渡す(ページに残り、次に読んだ人に聞く){'。ほかの迷った所は、`--later` で残す' if unsure and not draft.data['maintain'] else ''}", how, *_written(draft)], draft)
    if not new:
        return Reply("ask", [
            HAND_BACK, "",
            f"書くことは決まっているので、「書きますか?」とは聞かない。迷った所だけを、{CHOOSE}", "", *doubt,
            f"- 答えをもらったら: 答えに合わせて直した区切りを、`save --id {draft.id} --answered` で渡す(直す所が無ければ、何も渡さずに動かす)",
            f"- 要らないと言われたら: `discard {draft.id}`", cannot, how, *_written(draft)], draft)
    return Reply("ask", [
        HAND_BACK, "",
        f"この新しいページは、人に選んでもらってから書く。{CHOOSE}",
        "質問の文: 「下記の知見を wiki に新しく書きますか?」" + ("その下に、行を分けて、題名と説明を書く。選択肢は「書く」と「書かない」。" if len(new) == 1 else f"{_each('説明')}。"),
        "題名と説明は、次の文のまま出す。言い換えたり縮めたりせず、「〜を書く」のような中身の予告にも替えない:",
        *(f"- {short(op['path'])}: {op['fields']['title']} — {op['fields']['description']}" for op in new), "", *doubt,
        "- 中身に迷う所があれば(決まりの「迷ったとき」)、別の質問として一緒に聞く。答えで変わる所は、下の `--pick` のコマンドに、直した区切りを付けて渡す(パスが変わるなら、新しいパスを選ぶ)",
        f"- 選ばれたら: `save --id {draft.id} --pick <選ばれたパス> ...`(選ばれなかった分は取り消される)",
        f"- どれも選ばれなかったら: `save --id {draft.id} --pick`(パスは書かない。今あるページの直しがあれば、それだけを進める)", cannot, how, *(_written(draft) if unsure or draft.reading else [])], draft)


def _go_on(session: Session, draft: Draft, given: bool, reason: str, review: str, reviewer: str, later: bool = False) -> Reply:
    """受け取った下書きを点検し、審査に回すか、公開する。"""
    # 何も渡さずに呼んだのは、別のセッションが続きをするとき。前に渡した中身を見せる
    kept = [] if given or review else _written(draft)
    view = session.open()
    builder = Builder(session, draft, view)
    change = builder.change()
    if builder.problems:
        return _again(draft, "errors", ["直す所がある。直した区切りだけを渡し直す。", "", *(f"- {p}" for p in dict.fromkeys(builder.problems)), *(kept or _written(draft, builder.stale))])
    trial, outcome, problems = _try(session, view, change)
    if outcome.conflicts:
        return _conflict(draft, change, outcome)
    if problems:
        return _again(draft, "errors", ["点検で直す所が見つかった。直した区切りだけを渡し直す。", "", *_found(problems), *kept])
    if not trial.changes:  # 書いた本人の verify だけ、など。ためも出しもせずに終える
        with session.repo.lock():  # 点検の間に、別のコマンドが同じ下書きを直していれば、消さずに止まる
            draft.store("ready")
            forget_draft(session.repo, change)
        return Reply("published", _nothing(outcome))
    alike, resembling = _similar(session, draft, change, outcome)
    if alike and later and not draft.data.get("unsure"):
        draft.data["unsure"] = "似たページに足すか、別のページにするか"
    unsure = "unsure" in draft.data
    spelled = [] if unsure or review else _spelled(session, draft, change)
    if alike and not unsure:  # 迷った所の答えを待っているなら、似たページのことも一緒に聞く
        _show(draft, resembling)  # 読み比べても決められなければ、書くかどうかも、ここで人に聞く
        return _again(draft, "similar", [*spelled, *alike, f"読み比べても決められず、人にも聞けないなら: `save --id {draft.id} --later \"<迷った所>\"`", *kept])
    if spelled:
        return _again(draft, "errors", [*spelled, *kept])
    if reason:  # 点検には通るので、このまま進めると、同じ中身を審査して、また断られる
        return _again(draft, "errors", [f"前に出せなかった理由: {reason}", "", "直した区切りだけを渡し直す(理由がもう当てはまらなければ、区切りを 1 つ、そのまま渡す)。", *kept])
    new = [op for op in change["ops"] if op["op"] == "page" and op["base"] is None and op["path"] in outcome.created]
    new = [op for op in new if draft.data["propose"] and op["path"] not in (draft.data.get("chosen") or [])]
    draft.data.pop("closing", None)
    closing = [op for op in change["ops"] if op["op"] == "close" and op not in outcome.vain and _asked(op) not in (draft.data.get("agreed") or [])]
    if new or unsure or closing:  # 答えをもらうまで、審査にも公開にも進めない
        return _wait(session, draft, new, alike, later, closing)
    if outcome.needs_review:
        record = draft.data["review"]
        same = _same(record, change, trial, outcome)
        if not review or not same or record.get("token") != review:
            why = "" if given else "新しく渡された区切りは無い(前に渡した分は、受け取ってある)。まだ渡していない直しがあれば、審査を頼む前に渡す。"
            if review:
                why = "合い言葉が合わない。" if same else "まだ審査していない中身があるので、もう一度審査が要る。"
            return _ask_review(session, draft, outcome, same, why)
        if not ACTOR_RE.match(reviewer):
            raise WikiError("--reviewer に、審査した AI を <ハーネス>/<モデル> の形で書く", state="errors")
        change.update(reviewer=reviewer, judged=record["judged"])  # 公開の直前に当て直した結果と比べる(publish.judged)
    # 何も変えなかった「使わない」と、その取りやめは、出さない。待つ間にほかの人が戻す・閉じると、人に聞いていないのに、それを打ち消してしまう
    change["ops"] = [op for op in change["ops"] if op not in outcome.vain]
    with session.repo.lock():
        # 順番を待つ間に、別のコマンドが同じ下書きを出した・消した・直したなら、ここで止まる
        if Draft.load(session, draft.id).data.get("owed") and not (draft.known or {}).get("owed"):
            raise WikiError(f"下書き {draft.id} は、この間に別のコマンドが、公開せずに戻した。`save --id {draft.id}` を動かして、中身と理由を読む", state="errors")
        draft.store("ready")
        if "unsure" in draft.data:
            raise WikiError(f"下書き {draft.id} は、この間に別のコマンドが、人の答えを待つ分にした", state="errors")
        # 見直しは頼まれた作業なので、ためずに出す。ただし、ためてある分があれば、それを重ねたページを読んで書いているので、一緒にためる
        if session.manual and (not draft.data["maintain"] or any(c.get("held") for c in Outbox(session.repo).load())):
            return _hold(session, draft, change, outcome)
        vain = {short(op["path"]) for op in outcome.vain}
        session.notes += [n for n in outcome.notes if n.split(":", 1)[0] in vain]
        return _answer(session, draft, change, publish(session.repo, session.config, session.now, own=change))


def _try(session: Session, view: Tree, change: dict) -> tuple[Tree, Outcome, dict[str, list]]:
    """手元のページに当ててみる。つながらない間も書けるように、引用した根拠の題名などを読めないだけなら、続ける(公開の直前に読む)。"""
    args, lost = (view, change, session.config, session.now), session.repo.state().get("lost")
    try:
        trial, outcome, problems = build(*args, lost=lost)
    except Unreadable:
        if session.repo.reachable():
            raise
        trial, outcome, problems = build(*args, lost=lost, loose=True)
    for op in change["ops"]:  # 文章が変わるかは、当ててみて分かる(タグや日数だけ・切れたリンクだけの直しには、要らない)
        if explained(op, outcome) and not op["why"]:
            problems.setdefault(op["path"], []).append(Finding(ERROR, short(op["path"]), UNEXPLAINED))
    return trial, outcome, problems


def _next_mark(draft_id: str) -> str:
    """draft_id は、続きか直しを渡してもらう下書き。まだ無ければ空。"""
    mark = new_mark()
    place = place_for(draft_id or mark)
    return f"次に渡す下書きの合い言葉: {mark}" + (f"、置くファイル: `{place}`(`--file` を足して渡す)" if place else "")


def _again(draft: Draft, state: str, lines: list[str], how: str = "", keep: bool = True, unread: bool = False) -> Reply:
    """直して渡し直してもらう。同じ所で回り続けないように、数を数える。how は、渡し方が、いつもと違うとき。keep でなければ、まだ下書きを 1 つも受け取っていないので、残さない。"""
    lines = [*lines, *(["", *_doubt(draft)] if "unsure" in draft.data else [])]
    draft.data["tries"] += 0 if draft.reading else 1
    if draft.data["tries"] > MAX_TRIES:
        draft.store("stopped")
        return Reply("stopped", [f"{MAX_TRIES} 回直しても通らないので、ここでやめる。書けなかったことと次の理由を、1 行で人に伝える。", "", *lines], draft, unread)
    if keep:
        draft.store(state)
    return Reply(state, [*lines, "", how or f"渡し方: `save --id {draft.id}`。{_next_mark(draft.id)}"], draft if keep else None, unread)


def _tell_dropped(session: Session, given: list[Section]) -> None:
    """いま渡されたタグのうち、置くフォルダと同じ名前なので付けないもの。黙って外すと、付けたと人に報告してしまう。"""
    for s in given:
        if s.kind == "page" and (dropped := [t for t in map(str.lower, s.list("tags")) if repeats_folder(t, s.name)]):
            session.notes.append(f"{short(s.name)}: タグ {'、'.join(f'`{one_line(t)}`' for t in dropped)} は、置くフォルダと同じ名前なので付けていない(フォルダで絞れる)。人への報告にも、付けたと書かない")


def _found(problems: dict[str, list]) -> list[str]:
    """点検で見つかった所。ページから来た文字が混ざるので、1 行ずつにそろえる。"""
    return [f"- {one_line(f.where)}: {one_line(f.message)}" for found in problems.values() for f in found]


def _written(draft: Draft, only: set[str] | None = None) -> list[str]:
    """受け取ってある区切り(only なら、そのパスの分と、引用している根拠)。"""
    chosen = [s for s in draft.sections if only is None or (s.kind != "evidence" and s.name in only)]
    if only is not None:
        cited = {i for s in chosen for i in [*pages.cited_ids(s.body or ""), *s.list("evidence")]}
        chosen += [s for s in draft.sections if s.kind == "evidence" and s.name in cited]
    out = ["", "受け取ってある区切り(根拠は、変えないなら渡し直さなくてよい):"] if chosen else []
    for s in chosen:
        text = "\n".join([*(f"{k}: {v}" for k, v in s.head.items()), *(["---", s.body] if s.body is not None else [])])
        out += ["", fence(f"{s.kind} {short(s.name)}", text)]
    return out


def _undo(sections: list[Section], refused: Refusal) -> str:
    """決まりに合わないまとめ方のために渡した区切りの、取り消し方。"""
    return f"この下書きの分は、{' と '.join(f'`remove {s.kind} {short(s.name)}`' for s in sections if (s.kind, s.name) in refused.undo)} で取り消す"


def _unmerge(draft: Draft, change: dict, source: str) -> str:
    """まとめるのをやめるときに、取り消すもの。残す方に足した中身も外す(残すと、2 つのページの中身が重なる)。質問の答えも外す(そのとおりに直さないのに、質問だけが消える)。"""
    into = {op["path"]: op["to"] for op in change["ops"] if op["op"] == "retire"}  # 残す方の、今の場所(同じ下書きで移すなら、移した先)
    home, given = into[source], {s.key for s in draft.sections}
    undo = [("retire", source), *(key for key in (("seen", source), ("page", home), ("seen", home)) if key in given)]
    others = "・".join(short(path) for path, target in into.items() if target == home and path != source)
    stay = " と ".join(f"`{kind}`" for kind in ("page", "seen") if (kind, home) in given)
    fix = f"消さずに、{short(source)} から足した分だけを除いて、項目と本文の全部を渡し直す" if ("page", home) in given else "消さない"
    return " と ".join(f"`remove {kind} {short(path)}`" for kind, path in undo) + (f"({others} をまとめるのは続けるなら、{stay} は{fix})" if others and stay else "")


def _conflict(draft: Draft, change: dict, outcome: Outcome) -> Reply:
    lines = ["ほかの人の書き込みとぶつかった。次のページを show で読み直し、今の文章を生かして書き直す。base は、新しく出た番号にする。前に渡した項目と本文は、1 回で全部渡し直す。", ""]
    if draft.data.get("owed"):
        lines = [f"公開せずに下書きに戻した理由: {draft.data['reason']}", "", *lines]
    for c in outcome.conflicts:
        lines.append(f"- {c.describe()}")
        if c.reason == "stay":
            lines.append(f"  {_undo(draft.sections, c.refused)}")
        elif c.reason == "asked":
            came = {page_path(s.head["to"]): s.name for s in draft.sections if s.kind == "move" and s.head.get("to")}
            read, give = " ".join(short(came.get(p, p)) for p in (c.source, c.other)), "・".join(f"`seen {short(p)}`" for p in (c.source, c.other))
            stop = f"{_unmerge(draft, change, c.source)} で、まとめるのをやめる"
            lines.append(f"  {NOT_HEARD}。{stop}{draft.way_back}" if draft.deaf else
                         f"  2 つの質問を `show {read}` で読み、{HOW_TO_ASK}。答えが出た方の {give} を、そこで出た base で、この下書きに足す(片方だけでも、まとめられる。もう一方の質問は、残す方へ移る)。聞けないか、どちらの答えも無いか「分からない」なら、{stop}")
        elif c.reason == "closed" and c.kind == "retire" and c.source != c.path:
            lines.append(f"  まとめる先(残す方)を、人が、使わないと決めた。まとめるのをやめるなら {_unmerge(draft, change, c.source)} で取り消す。残す方をまた使うなら、人に聞いてから、`reopen {short(c.path)}` の区切りを足す")
        elif c.reason == "closed":
            lines.append(f"  人が、使わないと決めたページ。要らなければ `remove {c.kind} {short(c.path)}` で取り消す。また使うなら、人に聞いてから、`reopen {short(c.path)}` の区切りを足す")
        elif c.done:
            lines.append(f"  同じことを、ほかの人がもう済ませている。`remove {c.kind} {short(c.path)}` で取り消す")
        elif c.target != c.path:
            lines.append(f"  `{c.kind} {short(c.target)}` として書き直し、`remove {c.kind} {short(c.path)}` も渡す")
        if c.kind == "retire" and c.reason not in ("stay", "asked", "closed") and not c.done:
            lines.append(f"  まとめるのをやめるなら {_unmerge(draft, change, c.source)} で取り消す")
    lines += ["", f"相手の文章で足りているなら、その区切りを `remove <種類> <場所>` で取り消す。ほかに書くものが無ければ、`discard {draft.id}` で終える。"]
    paths = {c.path for c in outcome.conflicts}
    for section in draft.sections:
        if section.kind == "page" and section.name in paths:
            draft.data.setdefault("clashed", {})[section.name] = section.head.get("base", "")
    return _again(draft, "conflict", [*lines, *_written(draft, None if draft.data.get("owed") else paths)])


def _similar(session: Session, draft: Draft, change: dict, outcome: Outcome) -> tuple[list[str], list[str]]:
    """似たページがあることの知らせと、似たページのあった新しいページのパス。"""
    resembling: list[str] = []
    different = {s.name: {page_path(p) for p in s.list("different_from")} for s in draft.sections if s.kind == "page"}
    lines: list[str] = []
    absent: set[str] = set()
    with session.index() as index:
        for op in change["ops"]:
            if op["op"] != "page" or op["base"] is not None or op["path"] not in outcome.created:  # base があれば、移した先の直し
                continue
            # この下書きで直しているだけのページは、比べる相手から外さない(今ある方を直し始めた時点で知らせが消えると、新しい方の取り消しを忘れても気づけない)
            skip = {op["path"], *different.get(op["path"], ()), *(o["path"] for o in change["ops"] if o["op"] in ("move", "retire"))}
            absent |= {*index.absent, *session.hidden_pages} - skip
            found = similar(index, op["fields"]["title"], op["fields"].get("keywords") or [], session.config, skip)
            if found:
                name = short(op["path"])
                resembling.append(op["path"])
                lines += [*([] if lines else [LIST_NOTE, ""]), f"新しいページ {name} と似たページがある。", *(f"- {short(path)}: {meta['title']} — {meta['description']}" for _, path, meta in found), "",
                          f"- 同じ話題なら: show で読み、`page <今あるページ>` として書き直し、`remove page {name}` で新しい方を取り消す",
                          f"- 別の話題なら: `page {name}` の項目に `different_from: {', '.join(short(path) for _, path, _ in found)}` を足す(本文は送り直さなくてよい)",
                          f"- 別の話題でも、書いてあることが食い違うなら: `different_from` に加えて、`page {name}` の本文に `> ⚠️ 矛盾: ` の行を足し、何が食い違うかと、相手のページへのリンクを書く(相手のページは直さない)。前に渡した項目(tags と keywords も)と本文は、全部渡し直す", ""]
    if absent and not lines:
        if session.repo.reachable():
            raise Unreadable(sorted(absent), "似たページが無いかを、確かめられない。")
        # つながらない間も書ける。まだ取り込んでいないページと同じで、重なっていれば、見直しでまとめる
        session.notes.append(f"つながらないので、次のページとは、似ているかを比べていない: {some_of(sorted(absent))}")
    return lines, resembling


def _spelled(session: Session, draft: Draft, change: dict) -> list[str]:
    """使われているタグと、表記だけが違うタグ。別のものかもしれないので、1 度だけ知らせて、そのまま渡し直せば通す。"""
    told, lines = draft.data.setdefault("spelled", []), []
    with session.index() as index:
        metas = index.all()
    for op in change["ops"]:
        used = used_tags(metas, (op["path"],)) if op["op"] == "page" and op["fields"].get("tags") else {}
        for tag in op["fields"]["tags"] if used else []:
            same = [t for t in used if tag_key(t) == tag_key(tag)]
            if same and tag not in used and tag not in told:
                told.append(tag)
                lines.append(f"- page {short(op['path'])}: タグ `{tag}` は、使われている {'、'.join(f'`{t}`({used[t]})' for t in same)} と、表記だけが違う")
    return ["使われているタグと、表記だけが違うタグがある。同じものなら、使われている表記にして、tags の行だけを渡し直す。別のものなら、その区切りを、そのまま渡し直す(次は知らせない)。", "", *lines, ""] if lines else []


def _digest(change: dict, outcome: Outcome) -> str:
    """下書きの中身と、審査役に見せる「人が答えた質問」の指紋。当てた後の文章は、ほかの人の直しでも変わるので、別に比べる(publish.marks)。"""
    parts: list = [[op["path"], op["fields"], op["text"], (op["base"] or {}).get("text"), op["why"]] for op in change["ops"] if op["op"] == "page"]
    parts += [[op["path"], op["to"], op["read"], op["to_read"]] for op in change["ops"] if op["op"] == "retire"]
    parts += [[op["path"], op["read"], [_name_of(i) for i in op["evidence"]]] for op in change["ops"] if op["op"] == "verify"]
    evidence = [[_name_of(pages.stem_of(e["path"])), e["title"], e["kind"], e["from"], e["url"], e["body"]] for e in change["evidence"]]
    return hashlib.sha256(json.dumps([parts, evidence, outcome.answered], ensure_ascii=False, sort_keys=True).encode("utf-8", "replace")).hexdigest()


def _name_of(stem: str) -> str:
    """下書きで付けた、根拠の名前(後ろの印を除いたもの)。"""
    return stem.rsplit("-", 1)[0]


def _same(record: dict, change: dict, trial: Tree, outcome: Outcome) -> bool:
    """同じ下書きで、いま審査役に見せるものを、前に渡した束で全部見せたか。"""
    return record.get("digest") == _digest(change, outcome) and judged(record.get("judged"), marks(trial, outcome))


def _entry() -> str:
    """審査役が動かすコマンド。サブエージェントに、プラグインの場所が渡らないハーネスがある。`python` の無い PC では `python3` にする。

    専用のコマンドだけを許して動かすとき(examples/ の Copilot 版)は、その名前を環境変数で渡す。
    """
    name = "python3" if not shutil.which("python") and shutil.which("python3") else "python"
    return os.environ.get("LLM_WIKI_COMMAND") or f'{name} "{ENTRY}"'


def _ask_review(session: Session, draft: Draft, outcome: Outcome, same: bool, why: str = "") -> Reply:
    """same は、前の審査役に見せたのと同じ中身か。why は、頼む前に伝えること(頼み直す理由など)。"""
    if not same and draft.data["packets"] >= session.config["max_reviews"]:  # 頼んでも、審査役が止められるだけ
        draft.store("stopped")
        return Reply("stopped", [_no_more(session, draft), "", "受け取ってある区切り(新しい下書きには、根拠も全部渡す):", *_written(draft)[2:]], draft)
    lines = [
        *([why, ""] if why else []),
        f"点検は通った。{'文章を書いた・変えた・まとめた' if outcome.rewritten or outcome.retired else '確かめた記録で、ページが確定になる'}ので、別の AI の審査が要る。",
        *(["ページに残っていた、人への質問は、このまま公開すると、次のとおりになる。違っていれば、審査を頼む前に直す:", *(f"- {a}" for a in outcome.asks)] if outcome.asks else []),
        f"1. `wiki-review` のサブエージェントに、次の文だけを渡して頼む: 「`{_entry()} packet {draft.id}{session.picked}` を読んで審査する」",
        f"2. 合格なら、返ってきた合い言葉と審査役の名前で `save --id {draft.id} --review <合い言葉> --reviewer <ハーネス>/<モデル>` を動かす(下書きは渡さない)。",
        f"3. 不合格なら、指摘された区切りだけを直して `save --id {draft.id}` で渡し直す。{_next_mark(draft.id)}",
    ]
    draft.store("review")
    return Reply("review", lines, draft)


def _no_more(session: Session, draft: Draft) -> str:
    return (f"{session.config['max_reviews']} 回審査しても公開まで進まないので、ここでやめる。書けなかったことと理由を、1 行で人に伝える。"
            f"この下書きは、もう審査に進めない。今も要るなら、`show` で今のページを読み直し、`discard {draft.id}` の後に、新しい下書きとして全部を渡す")


def _hold(session: Session, draft: Draft, change: dict, outcome: Outcome) -> Reply:
    Outbox(session.repo).save({**change, "held": True})
    refresh_view(session.repo, session.config, session.now)
    forget_draft(session.repo, change)
    return Reply("queued", ["この PC にためた。この人は、頼んだときだけ出す設定にしている。人が「出して」と言ったら wiki-submit スキルを使う。", *_summary(outcome)], draft)


def _nothing(outcome: Outcome) -> list[str]:
    return [f"{NOTHING}。これで終わり。", *(f"- {n}" for n in outcome.notes)]


# 返事で言う、したこと(outcome.did の `did`)。ここに無いものと、頼まれても変わらなかったことは、知らせ(outcome.notes)が言う
DONE = {
    "new": "書いた", "page": "書いた", "links": "リンクを直した", "tags": "タグや日数を直した", "status": "状態を決め直した", "restore": "状態を決め直して、確定にした", "term": "期限を決め直した", "tidy": "書き方をそろえた",
    "verify": "確かめた記録を足した", "settle": "確かめた記録を足して、確定にした", "move": "移した", "retire": "まとめた", "close": "「使わない」にした", "reopen": "また使えるようにした", "seen": "見直した", "spared": "使わない根拠の印を外した",
}


def _summary(outcome: Outcome) -> list[str]:
    return [*(f"- {short(it['path'])}: {DONE[it['did']]}" for it in outcome.did if it["did"] in DONE), *(f"- {n}" for n in outcome.notes)]


def _answer(session: Session, draft: Draft, change: dict, result: Result) -> Reply:
    settle(session.notes, result)
    session.notes += [*result.troubles(skip=change["id"]), *news.waiting(session.repo)]
    for returned, outcome, problems in result.returned:
        if returned["id"] == change["id"]:
            if outcome.conflicts:
                return _conflict(draft, change, outcome)
            return _again(draft, "errors", ["最新に合わせると、点検に落ちた。", "", *_found(problems)])
    for unjudged, outcome in result.unjudged:
        if unjudged["id"] == change["id"]:
            return _ask_review(session, draft, outcome, False, f"{UNJUDGED}。")
    for refused, reason in result.refused:
        if refused["id"] == change["id"]:
            return _again(draft, "errors", ["サーバーがこの書き込みを受け取らなかった。理由を読み、根拠や本文に鍵などが無いかを確かめて直す。直せなければ `discard` で消し、人に伝える。", "", reason])
    forget_draft(session.repo, change)
    for published, outcome in result.published:
        if published["id"] == change["id"] and outcome.idle:
            return Reply("published", _nothing(outcome))
        if published["id"] == change["id"]:
            return Reply("published", ["公開した。" if not change.get("reviewer") else "審査に通った文章を公開した。" if outcome.rewritten or outcome.retired else "審査に通ったので、公開した。", *_summary(outcome)])
    for stuck, reason in result.stuck:
        if stuck["id"] == change["id"]:
            return Reply("pending", [f"push が通らなかったので、この PC に残した。{refused_hint(change)}。", "", f"通らなかった理由: {reason}"], draft)
    return Reply("pending", ["この PC に残した。次に wiki を探すか書くときに、自動でもう一度出す。いま待つ必要は無い。", "", f"出せなかった理由: {result.pending}"], draft)


def _spaced(lines: list[str]) -> list[str]:
    return ["", *lines] if lines else []


# ---------------------------------------------------------------------------
# 頼まれたときに出す
# ---------------------------------------------------------------------------

def submit(session: Session) -> Reply:
    """ためた分を、全部出す。ぶつかった分は下書きに戻して、AI に直してもらう。"""
    session.require_writable()
    waiting = Outbox(session.repo).load()
    if not waiting:
        return Reply("published", ["出していない書き込みは無い。", *_spaced(left_behind(session, 0))])
    for change in waiting:
        if change.get("draft") and not change.get("stop"):  # もう出さない分なら、直す前の文章は出ない。直しを受け取れるのも、つながった後
            _refuse_left(change["draft"], f"`save --id {change['draft']['id']}` に `--file` を付けて動かし、もう一度審査を受ける")
    result = publish(session.repo, session.config, session.now, held=True)
    lines: list[str] = []
    said: list[str] = []  # 残してある知らせのうち、下の本文で伝えるもの
    for change, outcome in result.published:
        said += (rows := told_of(change, outcome))
        if outcome.idle:
            lines += [f"- {names_of(change)}: {NOTHING}", *(f"- {n}" for n in outcome.notes)]
        else:  # 管理の操作(scope を足すなど)は、_summary では、何をしたかが出ない
            lines += _summary(outcome) if change.get("draft") else [f"- {row}" for row in rows]
    back = [f"- {change['draft']['id']}: {names_of(change)} — {one_line(why_returned(outcome, problems))}" for change, outcome, problems in result.returned]
    settle(session.notes, result)
    kept = news.waiting(session.repo)
    session.told = [n for n in kept if n in said]
    session.notes += [*result.troubles(), *(n for n in kept if n not in said)]
    left: list[str] = []
    if result.pending:
        later = "つながるようになったら、もう一度「wiki を出して」と頼んでもらう" if session.manual else "次に wiki を使うときに、自動でもう一度出る"
        there = Outbox(session.repo).load()
        names, stopped = (" / ".join(names_of(c) for c in there if bool(c.get("stop")) == stop) for stop in (False, True))
        left = [*([f"出せなかった分は、まだこの PC にある{f': {names}' if names else ''}。{later}。"] if names or not stopped else []),
                *([f"直しか取り消しを頼まれている分({stopped})は、{STOPPED}(頼み直さなくてよい)。"] if stopped else []), "", f"出せなかった理由: {result.pending}"]
    again = [f"- {change['draft']['id']}: {names_of(change)}" for change, _ in result.unjudged]
    if back or again:
        return Reply("conflict", [*(["次の分は、今のページに合わなかったので、公開せずに下書きに戻した。1 件ずつ、`save --id <番号>` で中身を読み、直して渡し直す。", "", *back] if back else []), *([""] if back and again else []),
                                  *([f"次の分は、{UNJUDGED}。1 件ずつ、`save --id <番号>` を動かし、審査を頼む(直しは渡さない)。", "", *again] if again else []), *(["", "出せた分:", *lines] if lines else []), *_spaced(left)])
    if left:
        return Reply("pending", [*lines, *left])
    return Reply("published", ["公開した。" if any(not outcome.idle for _, outcome in result.published) else "公開したものは無い。", *lines, *_spaced(left_behind(session, 0))])


# ---------------------------------------------------------------------------
# 審査に渡す束
# ---------------------------------------------------------------------------

def _changed_fields(old: Doc, new: Doc) -> list[str]:
    """本文のほかに変わった項目を「項目: 前 → 後」で。"""
    def value(doc: Doc, key: str) -> str:
        found = doc.get(key)
        return ", ".join(strings_of(found)) if isinstance(found, list) else str(found) if isinstance(found, int) else text_of(found)
    keys = {"type": "type", "title": "title", "description": "description", "confidence": X_CONFIDENCE, "valid_days": X_VALID_DAYS, "recheck_when": X_RECHECK_WHEN, "tags": "tags", "keywords": X_KEYWORDS}
    return [f"{name}: {value(old, key) or '(無し)'} → {value(new, key) or '(無し)'}" for name, key in keys.items() if value(old, key) != value(new, key)]


# 束を作り直すたびに変わる所: 書き込む日時と、それで決まる囲みの印
_MOVING_RE = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ|(?<=資料 )[0-9a-f]{8}")


def packet(session: Session, draft_id: str, part: int = 1, reading: str = "") -> tuple[str, str]:
    """審査する AI が読む束と、その続きを読むコマンド。合い言葉は最後の部にだけ出す(読み終える前に、合格と返すのを防ぐ)。

    part は、読もうとしている部。reading は、前の部と一緒に出した、束の指紋。束は、部ごとに作り直す(この PC に残すと、後で消したページの中身が、そこに残る)。
    前の部と違う束の続きは出さない。切れ目がずれて、どの部にも出ない行ができるため。
    """
    session.require_writable()
    draft = Draft.load(session, draft_id)
    if draft.data.get("owed"):  # 合い言葉を出しても、直しを受け取るまで使えない(receive)
        raise WikiError(f"下書き {draft_id} は、公開せずに戻した分で、直しをまだ受け取っていない({draft.data['reason']})。審査はせずに、書いた AI に「`save --id {draft_id}` を動かして、出てきたとおりに渡し直す」と返す", state="errors")
    view = session.open()
    builder = Builder(session, draft, view)
    change = builder.change()
    trial, outcome, problems = _try(session, view, change) if not builder.problems else (view, Outcome(), {})
    if builder.problems or problems or outcome.conflicts:
        why = "ほかの人の書き込みとぶつかっている" if outcome.conflicts else "点検を通っていない"
        raise WikiError(f"下書き {draft_id} は、{why}。審査はせずに、書いた AI に「`save --id {draft_id}` を動かして、出てきた所を直す」と返す", state="conflict" if outcome.conflicts else "errors")
    record = draft.data["review"]
    same = _same(record, change, trial, outcome)
    if part <= 1 and not same:
        if draft.data["packets"] >= session.config["max_reviews"]:
            draft.store("stopped")
            raise WikiError(_no_more(session, draft), state="stopped")
        draft.data["packets"] += 1
        record = {"digest": _digest(change, outcome), "token": secrets.token_hex(4)}
    text = _packed(session, draft, view, change, trial, outcome, record.get("token", ""))
    stamp = hashlib.sha256(_MOVING_RE.sub("", text).encode("utf-8", "replace")).hexdigest()[:8]
    if part <= 1:
        # 同じ合い言葉のまま読み直したときは、見せるものが減っていることがある。印も減らさないと、また増えたときに、この束に無いものまで、審査に通ったことになる
        draft.data["review"] = {**record, "judged": marks(trial, outcome)}
        draft.store("review")
    elif reading != stamp:
        raise WikiError("続きを読めない。1 部目をまだ読んでいないか、前の部の終わりに出たコマンドと違うか、読んでいる間に、審査する中身が変わった。"
                        "読んだ分は使わず、`--part` と `--read` を付けずに、1 部目から読み直す", state="errors")
    return text, f"{_entry()} packet {draft.id}{session.picked} --read {stamp}"


def _packed(session: Session, draft: Draft, view: Tree, change: dict, trial: Tree, outcome: Outcome, token: str) -> str:
    """審査に渡す束の文。view は、変更を当てる前の木で、trial は、当てた後の木。"""
    scopes = [*session.writable_scopes(), *(scope_of(p) for op in change["ops"] for p in (op["path"], op.get("to") or ""))]  # 見直しでは、このプロジェクトのほかの scope のページもある
    out = [f"# 審査する束 {draft.id}", "", (RULES_DIR / "review.md").read_text(encoding="utf-8").strip(), "", *session.policies(filter(None, scopes)), "# ページの種類", "", *session.kinds(), "", "# 審査する中身", "", FENCE_NOTE, ""]
    cited: list[str] = []
    against: dict[str, str] = {}  # 食い違う相手の、今の場所 → この下書きを当てた後の場所
    restored, checked = outcome.restored, outcome.checked
    # リンクを直しただけのページも見せる(審査の結果は 1 回の書き込みに 1 つなので、見せないページまで、審査に通ったことになる)
    shown = [*outcome.rewritten, *outcome.relinked, *restored]
    origins = {op["to"]: op["path"] for op in change["ops"] if op["op"] == "move"}

    def shut(old: Doc) -> list[str]:
        return ["いまは「使わない」にしてある。この下書きで、また使えるようにする。", ""] if pages.closed(old) else []

    def beside(at: str, doc: Doc, rivals: list[str]) -> None:
        """一緒に読む、食い違う相手と根拠。"""
        for rival in rivals:
            path = next((to for to, origin in origins.items() if origin == rival), rival)
            against[origins.get(path, path)] = path
        cited.extend(r for r in dict.fromkeys(pages.source_at(at, text_of(s.get("resource"))) for s in dicts_of(doc.get("sources"))) if r not in cited)

    for op in change["ops"]:
        if op["op"] != "page" or op["path"] not in shown:
            continue
        after = trial.read(op["path"]) or ""
        doc = Doc.parse(after)
        came = origins.get(op["path"])
        kind = "新しい" if op["base"] is None else "行き先の無くなったリンクだけを直し" if op["path"] in outcome.relinked else "直し"
        if op["path"] in restored:
            kind += "。状態を決め直して、確定にする"
        out += [f"## ページ {short(op['path'])}({f'{short(came)} から移して' if came else ''}{kind})", "", fence(short(op["path"]), after), ""]
        rivals = pages.rivals(doc.body, op["path"])
        if op["base"] is not None:
            old = load(view, came or op["path"]) or Doc({})
            if came:
                old.body = pages.rewrite_links(old.body, op["path"], view.__contains__, old_source=came)
            now = snapshot(old, op["path"], view)
            out += shut(old)
            if any(now[k] != op["base"][k] for k in (*TEXT_FIELDS, "text")):
                out += ["書いた AI が読んだ後に、ほかの人が直している。上は、2 つの直しを、機械が合わせた文章。", ""]
            rivals += pages.rivals(old.body, op["path"])  # 消した印の相手も(もう食い違わないかを見る)
            fields = _changed_fields(old, doc)
            if op["path"] in restored:
                fields.append("status: " + " → ".join([*(["deprecated"] if pages.closed(old) else []), restored[op["path"]], text_of(doc.get("status"))]))
            diff = list(difflib.unified_diff(old.body.split("\n"), doc.body.split("\n"), "前", "後", lineterm="", n=1))
            out += ["前の文章からの違い:", "", fence("違い", "\n".join([*fields, *diff]) or "(文章は変わらない)"), ""]
            if op["path"] in restored:
                how = "それを直し、下の確かめた記録を足すと" if checked.get(op["path"]) == "settle" else "それを直すと、前からある確かめた記録で"
                out += [f"{'その' if pages.closed(old) else ''}前の `status` は、この wiki が知らない値だった。{how}、確定になる。", ""]
            elif fields:
                out += ["項目が変わっている。本文が同じでも、前からある根拠を読んで、新しい項目(とくに説明と確度)が言えるかを見る。", ""]
        if explained(op, outcome):
            out += ["直した理由(履歴に残り、公開した後は直せない):", "", fence("直した理由", op["why"]), ""]
        beside(op["path"], doc, rivals)
    for op in change["ops"]:
        done, above = checked.get(op["path"]) if op["op"] == "verify" else None, op["path"] in shown
        if not done or done != "settle" and not above:  # 確定にしない記録は、上に出したページの分だけ見せる(今回の根拠が、何のためのものかが分かるように)
            continue
        after, came = trial.read(op["path"]) or "", None if above else origins.get(op["path"])
        doc, old = Doc.parse(after), load(view, came or op["path"]) or Doc({})
        out += [f"## 確かめたページ {short(op['path'])}({f'{short(came)} から移して、' if came else ''}{'この記録で確定になる' if done == 'settle' else 'この記録も足す'})", "",
                *([] if above else shut(old)), f"文章は{'上に出した' if above else '変わらない'}。今回の根拠は {'、'.join(op['evidence'])}。", ""]
        if not above:
            fields = _changed_fields(old, doc)
            out += [fence(short(op["path"]), after), "", *(["変わる項目:", "", fence("違い", "\n".join(fields)), ""] if fields else [])]
        beside(op["path"], doc, pages.rivals(doc.body, op["path"]))
    for op in change["ops"]:
        if op["op"] != "retire" or op["path"] not in outcome.retired:
            continue
        out += [f"## 廃止するページ {short(op['path'])}(残すのは {short(op['to'])})", "", "この文章は消える。残す方のページに、同じ事実があるかを見る。", "",
                fence(short(op["path"]), view.read(origins.get(op["path"], op["path"])) or ""), ""]
        if op["to"] not in shown:  # 上に出していない(項目だけを変えたページも)
            out += ["残す方のページ:", "", fence(short(op["to"]), trial.read(op["to"]) or ""), ""]
    if outcome.answered:  # 見せないと、人が消すと決めた文を戻すように求めて、いつまでも通らない
        out += ["## 人が答えた質問", "", "ページに残っていた次の質問に、人の答えが出たと、書いた AI が伝えている。", "",
                *(line for path, words in outcome.answered for line in (fence(f"{short(path)} に残っていた質問", words), ""))]
    fresh = {resource_of(e["path"]) for e in change["evidence"]}
    out += ["## 根拠", ""]
    for resource in cited:
        if resource in fresh:
            out += [fence(resource[1:], trial.read(BUNDLE + resource) or ""), ""]
    older = [r[1:] for r in cited if r not in fresh]
    if older:
        out += [f"前からある根拠は、ここには出していない。変えた文が引用しているものと、項目が変わったページ・確定になるページの分は、次の 1 つのコマンドで読む(要らないパスは削ってよい): `{_entry()} show --quiet {' '.join(older)}{session.picked}`", ""]
    # show で読めるのは、公開してある文章だけ。この下書きで書くページは、束の中の文章で見る
    here = [short(p) for p in against.values() if p in shown]
    there = {short(old): short(p) for old, p in against.items() if p not in shown and old in view}
    if here or there:
        moved = "、".join(f"{p} は、この下書きで {old} から移すページ" for old, p in there.items() if old != p)
        out += ["`⚠️ 矛盾` の行(消したものも)が指しているページ:",
                *([f"- 上に出した文章で見る: {', '.join(here)}"] if here else []),
                *([f"- 次のコマンドで読む: `{_entry()} show --quiet {' '.join(there)}{session.picked}`" + (f"({moved})" if moved else "")] if there else []), ""]
    harness = draft.data["by"].split("/")[0]  # サブエージェントは、自分がどのハーネスで動いているかを知らないことがある
    out += ["# 返し方", "", f"合格なら `合格 {token}` と、`{harness}/<自分のモデルの名前>`(分からなければ `{harness}/unknown`)を返す。不合格なら `不合格` と、直す所(どの文が、なぜだめか)を返す。"]
    return "\n".join(out)
