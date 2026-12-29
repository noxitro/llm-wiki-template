"""だれが、いつ、何を変えたか。git の記録から読む。"""
from __future__ import annotations

import difflib
from typing import NamedTuple

from ..common import BUNDLE, X_CLOSED, X_CONFIDENCE, X_KEYWORDS, X_QUESTION, X_USER, X_VALID_DAYS, WikiError, one_line
from ..frontmatter import Doc, text_of
from ..pages import clean_text
from ..publish import LAYERS, UNREVIEWED
from ..repo import GitError, Repo, decode
from .library import UNREADABLE, parse

# 変わっていない行を、変わった所の前後に何行まで見せるか
CONTEXT = 3


class File(NamedTuple):
    path: str
    how: str  # A 書いた / M 直した / D 消した
    old: str  # 前の中身の番号(無ければ空)
    new: str


class Change(NamedTuple):
    """1 回の書き込み。"""
    commit: str
    user: str
    at: str
    title: str
    by: str  # 書いた AI
    review: str
    pending: bool  # この PC にだけある、まだ公開していない分
    files: list[File]
    unread: list[str]  # 触れただけで、文章は審査していないページ


def _trailer(name: str, between: str = "%x2C") -> str:
    return f"%(trailers:key={name},valueonly,separator={between})"


_FORM = "%x01" + "%x02".join(["%H", "%an", "%cI", "%s", _trailer("Wiki-By"), _trailer("Wiki-Review"), _trailer(LAYERS), _trailer(UNREVIEWED, "%x03")]) + "%x02"


def changes(repo: Repo, commit: str | None, paths: list[str] | None = None, limit: int = 200, only: str = "") -> list[Change]:
    """新しい順。paths を渡すと、そのファイルに触れたものだけ。only は、1 件だけを引くときの、そのコミット。"""
    if not commit:
        return []
    try:
        if only and repo.git("merge-base", "--is-ancestor", only, commit, check=False).code:
            repo.git("rev-parse", "--verify", "--quiet", commit + "^{commit}")  # 無い変更を聞かれたのか、写しを読めないのか
            return []
        commit, limit = only or commit, 1 if only else limit
        # -c で、人が手で合わせたとき(マージ)に、その中で直したファイルも出す
        text = repo.log(f"-n{limit}", f"--format={_FORM}", "-c", "--raw", "--no-abbrev", "--no-renames", "-z", commit, "--", *(paths or [BUNDLE]), check=True)
    except GitError as e:
        raise WikiError(UNREADABLE) from e
    out = []
    for chunk in text.split("\x01")[1:]:
        number, user, at, title, by, review, layers, unread, files = (chunk.split("\x02", 8) + [""] * 9)[:9]
        out.append(Change(number, one_line(user), at, one_line(title), one_line(by), one_line(review), bool(layers.strip()), _files(files), unread.strip().split("\x03")))
    return out


def _files(text: str) -> list[File]:
    out, parts = [], text.lstrip("\0\n").split("\0")
    for head, path in zip(parts[::2], parts[1::2]):
        # `:モード モード 前 後 記号`。マージでは、合わせた枝の数だけ `:` が並び、モードと「前」もその数だけある
        ways, items = len(head) - len(head.lstrip(":")), head.split(" ")
        old, new, how = items[ways + 1], items[2 * ways + 1], items[2 * ways + 2]
        out.append(File(path, how[:1], *("" if set(oid) <= {"0"} else oid for oid in (old, new))))
    return out


# ---------------------------------------------------------------------------
# 差分
# ---------------------------------------------------------------------------

_FIELDS = {"title": "題名", "description": "説明", "type": "種類", "tags": "タグ", X_KEYWORDS: "探すための語", X_CONFIDENCE: "確度", X_VALID_DAYS: "有効な日数", "superseded_by": "移った先",
           "verified": "確かめた記録", X_CLOSED: "使わない理由", X_QUESTION: "人に聞くこと"}


def diff(repo: Repo, old: str, new: str) -> dict:
    """2 つの版の、項目の違いと、本文の違い。古い版は手元に無いので、このときに取り寄せる。"""
    found = repo.read_blobs([oid for oid in (old, new) if oid])
    if any(oid and oid not in found for oid in (old, new)):
        return {"missing": True, "fields": [], "lines": []}
    docs = [parse(decode(found[oid])) or Doc({}, decode(found[oid])) if oid else Doc() for oid in (old, new)]
    fields = [{"name": label, "old": _value(docs[0].get(key)), "new": _value(docs[1].get(key))} for key, label in _FIELDS.items() if docs[0].get(key) != docs[1].get(key)]
    before, after = (clean_text(d.body, str(d.get("title") or "")).split("\n") if d.body else [] for d in docs)
    return {"missing": False, "fields": fields, "lines": lines(before, after)}


def _value(value: object) -> str:
    if isinstance(value, list):
        return "、".join(map(_value, value))
    if isinstance(value, dict):  # 確かめた記録と、使わない理由・人に聞くこと: だれが、いつ
        said = one_line(text_of(value.get("why") or value.get("text")))
        return f"{said} — " * bool(said) + f"{one_line(text_of(value.get(X_USER)))}({text_of(value.get('at'))[:10]})"
    return "" if value is None else str(value)


def lines(before: list[str], after: list[str]) -> list[dict]:
    """行ごとの違い。how は same / gone / new / skip(省いた行の数)。直した行は、変わった文字の範囲(marks)も付ける。"""
    out: list[dict] = []
    groups = difflib.SequenceMatcher(None, before, after, autojunk=False).get_opcodes()
    for at, (how, a1, a2, b1, b2) in enumerate(groups):
        if how == "equal":
            head = CONTEXT if at else 0
            tail = CONTEXT if at < len(groups) - 1 else 0
            if a2 - a1 > head + tail + 1:
                out += [{"how": "same", "text": t} for t in before[a1:a1 + head]]
                out.append({"how": "skip", "count": a2 - a1 - head - tail})
                out += [{"how": "same", "text": t} for t in before[a2 - tail:a2]]
            else:
                out += [{"how": "same", "text": t} for t in before[a1:a2]]
            continue
        gone, new = before[a1:a2], after[b1:b2]
        marks = [_marks(g, n) for g, n in zip(gone, new)]
        out += [{"how": "gone", "text": t, "marks": marks[i][0] if i < len(marks) else []} for i, t in enumerate(gone)]
        out += [{"how": "new", "text": t, "marks": marks[i][1] if i < len(marks) else []} for i, t in enumerate(new)]
    return out


def _marks(old: str, new: str) -> tuple[list[list[int]], list[list[int]]]:
    """直した 2 行の、変わった文字の範囲。似ていない行どうしでは、行ごと変わったものとして、印を付けない。"""
    match = difflib.SequenceMatcher(None, old, new, autojunk=False)
    if len(old) * len(new) > 1_000_000 or match.ratio() < 0.4:
        return [], []
    codes = [c for c in match.get_opcodes() if c[0] != "equal"]
    return [[a1, a2] for _, a1, a2, _, _ in codes if a2 > a1], [[b1, b2] for _, _, _, b1, b2 in codes if b2 > b1]
