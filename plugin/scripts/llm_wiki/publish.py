"""公開: まだ出していない変更を、最新の main に当て直して push する。

変更は `outbox/<id>.json` に 1 件ずつ置く。通信できない・先を越され続けたときも、ここに残り、
次に探すか書くときに、自動でもう一度出す。そのときに文章が今のページに合わないか、合わせた結果をだれも審査していなければ、何も公開せずに下書きに戻す。
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import random
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Callable, ContextManager, Iterable, NamedTuple

from . import custom, news, pages
from .apply import TEXT_OPS, Applier, Outcome, load, maintains, replies, text_mark
from .check import BAD_LIMIT, BAD_REFERENCE, BAD_SOURCE, BAD_STATUS, ERROR, IN_FUTURE, NO_TAGS, Finding, check_evidence, check_page, check_text, errors
from .common import BUNDLE, CLOCK_SKEW, FORMAT, INDEX, X_FORMAT, X_QUESTION, WikiError, format_time, is_evidence, one_line, page_path, parse_time, read_json, remove_file, short, visible, write_json
from .frontmatter import Doc, YamlError, strings_of, text_of
from .repo import REWRITTEN, Busy, Repo, Tree, Unreadable, file_lock, is_page

# 出せなかった後、次に自動で試すまでの秒数
RETRY_SECONDS = 120
# 探す・読むついでに出すときに、続けて試す回数の上限。急がないので、混んでいるときに、探す人を長く待たせない
QUICK_ATTEMPTS = 2
# 先を越されたときの返事。GitHub は、少しの差で負けると [remote rejected] (cannot lock ref …) と返す(実測)
RACE_RE = re.compile(r"\[rejected\]|cannot lock ref|failed to update ref|failed to lock|incorrect old value|reference already exists")
# 手元だけのコミットに書く、ページごとの、重なっている未公開の書き込み
LAYERS = "Wiki-Layers"
# 審査に通った書き込みの中で、触れただけで、文章は審査していないページ(1 ページ 1 行)
UNREVIEWED = "Wiki-Unreviewed"
# show が出す番号。公開済みの文章なら git の番号だけ、未公開の書き込みが重なっていれば `u<番号>+<重なっている変更>…`
_CHANGE_ID = r"[0-9]{14}-[0-9a-z]{8,12}"
_BASE_RE = re.compile(r"^(u?)([0-9a-f]{40}(?:[0-9a-f]{24})?)((?:\+" + _CHANGE_ID + ")*)$")
OUTDATED = "プラグインが古いので、この wiki には書けない。人に、プラグインの更新を頼む"
EMPTY = "wiki がまだ空。先に、人が wiki-manage スキルで最初の中身を作る"
NOT_FETCHED = "この PC には、wiki の中身をまだ取り込めていない(空なのかどうかは分からない)。つながるときに、もう一度動かす"


def not_started(tree: Tree) -> bool:
    """最初の中身が、まだ入っていない。GitHub の画面で README だけを付けて作った所も。"""
    return f"{BUNDLE}/{INDEX}" not in tree and not tree.pages()


def wiki_format(tree: Tree) -> int:
    """wiki のページの形の番号。取り寄せられなければ Unreadable(今の形だとみなすと、新しい形の wiki に、古い版から書いてしまう)。"""
    index = f"{BUNDLE}/{INDEX}"
    try:
        value = Doc.parse(tree.read_all([index], "ページの形の番号を確かめられない。").get(index, "")).get(X_FORMAT)
    except YamlError:
        value = None
    return value if isinstance(value, int) else FORMAT


def _removes(change: dict) -> bool:
    """ファイルを消す操作か。ためてある分があっても、先に、これだけを出す。

    後に当てると、下見で見せていないページまで消える。一緒に出すと、消せなかったときに、ほかの分を「消すページが無い」という理由で下書きに戻してしまう。
    """
    return any(op["op"] == "purge" for op in change["ops"])


class Outbox:
    def __init__(self, repo: Repo) -> None:
        self.repo = repo
        self.dir = repo.outbox

    def load(self) -> list[dict]:
        """入れた順。読めないファイルと、取り消しの途中で止まって消せずに残ったものは飛ばす。"""
        out, lost = [], self.repo.state().get("lost") or {}
        for path in sorted(self.dir.glob("*.json")) if self.dir.is_dir() else []:
            try:
                data = read_json(path)
            except WikiError:
                continue
            if isinstance(data, dict) and str(data.get("id")) in lost:
                with contextlib.suppress(OSError):  # 下書きに戻すか捨てるかは、lost に書く前に済んでいる
                    path.unlink(missing_ok=True)
                continue
            if isinstance(data, dict) and data.get("id") and isinstance(data.get("ops"), list):
                out.append(data)
        return sorted(out, key=lambda c: (c.get("seq") or 0, c["id"]))

    def _file(self, change: dict) -> Path:
        return self.dir / f"{change['id']}.json"

    def save(self, change: dict) -> None:
        """ロックの中で呼ぶ。順番は番号で持つ(時計は、戻ることも、同じ秒に重なることもある)。

        消す操作は残さない。後で自動で出すと、その間にほかの人が同じ名前で書いたページまで消すことがある。出せなければ、もう一度頼んでもらう。
        """
        if _removes(change):
            return
        if not change.get("seq"):
            change["seq"] = max((c.get("seq") or 0 for c in self.load()), default=0) + 1
        write_json(self._file(change), change)

    def remove(self, change: dict) -> None:
        remove_file(self._file(change))

    def of_draft(self, draft_id: str) -> dict | None:
        return next((c for c in self.load() if (c.get("draft") or {}).get("id") == draft_id), None)


def draft_file(repo: Repo, draft_id: str) -> Path:
    return repo.dir / "drafts" / f"{draft_id}.json"


def drafts_lock(repo: Repo) -> ContextManager[None]:
    """下書きのファイルを、読んでから書き戻すまでの間だけ持つ(公開のロックと違い、審査役を長く待たせない)。"""
    return file_lock(repo.dir / "drafts.lock", 30)


def forget_draft(repo: Repo, change: dict) -> None:
    """もう要らなくなった下書きを消す。"""
    if change.get("draft"):
        with drafts_lock(repo):
            remove_file(draft_file(repo, change["draft"]["id"]))


def give_back(repo: Repo, change: dict, state: str, reason: str, owed: bool = False, without: Iterable[str] = ()) -> None:
    """出せなかった書き込みを、直して渡し直せるように、下書きに戻す。

    owed は、頼まれて取り下げた文章。直しを渡されるまで、どこへも進めない(save.receive)。without は、消すページ。その区切りは戻さない。
    """
    draft = change.get("draft")
    if draft:
        draft = {**draft, "sections": [s for s in draft["sections"] if s["kind"] == "evidence" or not touches(s, without)]}
        # 戻した後に、中身はそのままで番号だけを替えると、その間に入った相手の直しを消すことになる
        clashed = {s["name"]: s["head"].get("base", "") for s in draft["sections"] if s["kind"] == "page"}
        # updated が 0 なら、次に探すか書いた人に、すぐ知らせる
        with drafts_lock(repo):
            # 審査に戻すなら、前の審査は使わない(同じ中身に見えても、次の審査を 1 回と数え、max_reviews で必ず止まるように)
            write_json(draft_file(repo, draft["id"]), {**draft, **({"review": {}} if owed or state == "review" else {}), **({"owed": True} if owed else {}),
                                                       "tries": 0, "state": state, "reason": one_line(reason), "clashed": clashed, "updated": 0})


def touches(section: dict, gone: Iterable[str]) -> bool:
    """下書きの区切りが、消すページ(gone)のものか、そこへまとめるか移すものか。"""
    return section["name"] in gone or bool(section["head"].get("to")) and page_path(section["head"]["to"]) in gone


def tied_to(change: dict, path: str) -> tuple[list[str], bool]:
    """消すページ(path)と、この書き込みでその文章をまとめたか移した先(消したい中身が入っている)と、それを外しても残るページがあるか。"""
    sections, gone = [s for s in (change.get("draft") or {}).get("sections", []) if s["kind"] != "evidence"], [path]
    for at in gone:  # 先が、さらに移っていることもある
        gone += [to for s in sections if s["kind"] in ("move", "retire") and s["name"] == at and s["head"].get("to") and (to := page_path(s["head"]["to"])) not in gone]
    return gone, any(not touches(s, gone) for s in sections)


def paths_of(change: dict) -> list[str]:
    """変更が書くページ(移した先も)。"""
    return [p for op in change["ops"] for p in (op["path"], *([op["to"]] if op["op"] == "move" else []))]


def sources_of(change: dict) -> dict[str, str]:
    """変更が書くページと、その文章が、この変更の前にあった場所(移した先なら、移す前の場所)。"""
    out: dict[str, str] = {}
    for op in change["ops"]:
        for path in (op["path"], *([op["to"]] if op["op"] == "move" else [])):
            out.setdefault(path, op["path"])  # 移してから直すときは、先に当てる move の方
    return out


def homes_of(change: dict, lost: dict[str, dict[str, str]]) -> dict[str, str]:
    """変更が書くページと、この変更が入らなかったときに、その文章がある場所(移動が重なっていれば、最初の場所まで戻る)。"""
    return {path: next((lost[i][source] for i in _needs(change) if source in lost.get(i, {})), source) for path, source in sources_of(change).items()}


def remember_lost(repo: Repo, change: dict) -> None:
    """公開しないことにした変更を、この上に重ねて書いた変更のために覚えておく。"""
    lost = dict(repo.state().get("lost") or {})
    lost[change["id"]] = homes_of(change, lost)
    repo.update_state(lost=dict(list(lost.items())[-1000:]))


def _name(op: dict) -> str:
    """見せるときの、操作の相手の名前。消すファイルの名前は、UTF-8 でないことがある。"""
    return f"scope {op['name']}" if op["op"] in ("shut", "unshut", "scope") else visible(short(op["path"]))


def names_of(change: dict) -> str:
    return ", ".join(dict.fromkeys(map(_name, change["ops"])))


NOTHING = "今のページから変わるものが無いので、何も出していない"
UNJUDGED = "ほかの人の直しと合わさったので、もう一度審査が要る。下書きに戻した"


class Unsent(str):
    """出せずに残っている、という知らせ。後で全部を出し終えたら、もう古いので外す(settle)。"""


class Result:
    def __init__(self) -> None:
        self.published: list[tuple[dict, Outcome]] = []
        # 書いている最中の AI に返すもの(ぶつかった・点検に落ちた)
        self.returned: list[tuple[dict, Outcome, dict[str, list]]] = []
        # 書いている最中か、頼まれて出した分のうち、公開の直前に合わせた結果を、だれも審査していなかったもの(下書きに戻した)
        self.unjudged: list[tuple[dict, Outcome]] = []
        # 送り直しで文章が今のページに合わず、下書きに戻したもの。理由が空なら、もう一度審査が要るだけ
        self.put_back: list[tuple[dict, str]] = []
        # サーバーが受け取らなかったもの。refused は中身が理由なので下書きに戻した。stuck は中身か権限か分からないので残してある
        self.refused: list[tuple[dict, str]] = []
        self.stuck: list[tuple[dict, str]] = []
        self.pending = ""
        self.synced = False

    def has(self, change: dict) -> bool:
        """もう行き先が決まったか(まだなら、残しておく)。"""
        return any(row[0]["id"] == change["id"] for row in [*self.published, *self.returned, *self.unjudged, *self.refused])

    def troubles(self, skip: str = "") -> list[str]:
        """今の作業とは別の書き込みのうち、公開できなかったものが、どうなったか。"""
        back = [f"前に出せなかった書き込み({names_of(c)})は、{UNJUDGED}。wiki-ingest スキルで `save --id {c['draft']['id']}` を動かして、審査を頼む(直しは渡さない)" if not reason else
                f"前に出せなかった書き込みが、今のページに合わなくなっていたので、公開せずに{'下書きに戻した' if c.get('draft') else 'やめた'}({one_line(reason)})。"
                + (f"wiki-ingest スキルで `save --id {c['draft']['id']}` を動かして、続きを直す" if c.get("draft") else "")
                for c, reason in self.put_back if c["id"] != skip]
        rows = [(c, reason, str, "下書きに戻した") for c, reason in self.refused] + [(c, reason, Unsent, "この PC に残してある") for c, reason in self.stuck]
        same: dict[tuple[str, type[str], str], list[dict]] = {}
        for change, reason, kind, what in rows:
            if change["id"] != skip:
                same.setdefault((one_line(reason), kind, what), []).append(change)
        # 権限が無いときなどは、たまった分が全部同じ理由になる。1 行にまとめる
        return back + [kind(f"push が通らない書き込みがあり、{what}: {names_of(found[0])}{f' など {len(found)} 件' if len(found) > 1 else ''}(理由: {reason})。"
                            + (refused_hint(found[0]) if len(found) == 1 else "人に伝える。どれのことかは `status` に出る")) for (reason, kind, what), found in same.items()]


def told_of(change: dict, outcome: Outcome) -> list[str]:
    """前に出せなかった分を出し終えて、何が変わったか。"""
    went = [op for op in change["ops"] if op not in outcome.dropped] if outcome.idle else [it for it in outcome.did if it["did"] != "leave"]
    return [*([f"前に出せなかった分{f'は、{NOTHING}' if outcome.idle else 'を出した'}: {names_of({'ops': went})}"] if went else []), *outcome.notes]


def refused_hint(change: dict) -> str:
    draft_id = (change.get("draft") or {}).get("id")
    if not draft_id:
        return "人に伝える"
    return f"理由が中身(鍵や、使えない言葉など)なら、`save --id {draft_id}` で直した区切りを渡し直す(要らなければ `discard {draft_id}`)。権限や設定なら、人に伝える"


# ---------------------------------------------------------------------------
# 当てる
# ---------------------------------------------------------------------------

# 時計のずれた PC が書いた日時と、ほかの道具や人が書いた項目・リンク
LEFT_BY_MOVE = (IN_FUTURE, BAD_STATUS, BAD_SOURCE, BAD_REFERENCE)


def problems_of(before: Tree, after: Tree, outcome: Outcome, config: dict, now: datetime, sources: dict[str, str]) -> dict[str, list]:
    """変えたページと足した根拠の、点検のエラー。パスごと。sources は sources_of の値。"""
    out: dict[str, list] = {}
    before_lower = {p.lower(): p for p in before.paths()} if outcome.created else {}
    for path in outcome.touched:
        twin = before_lower.get(path.lower(), path) if path in outcome.created else path
        if twin != path:  # 移しても、元の場所に案内が残るので、Windows で両方を置けなくなる
            out[path] = [Finding(ERROR, short(path), f"大文字と小文字だけが違う {short(twin)} がある。大文字と小文字のほかも違う、別の名前にする")]
            continue
        text = after.read(path)
        # 使えない名前のページは、is_page に当たらない。新しく書いたものは、それでも点検に通す
        if text is None or not (is_page(path) or path in outcome.rewritten or path in outcome.created):
            continue
        # 人への質問の形は、付けるときに見ている(save._said)。ここで誤りになるのは、道具を通さずに付いていたものだけなので、直しも、まとめるのも止めない
        found = [f for f in errors(check_page(path, text, after.__contains__, config, now)) if not f.message.startswith(X_QUESTION)]
        home = path if path in before else sources.get(path, path)  # 移した先なら、移す前の場所
        if found and home in before:
            # 文章を変えていない操作は、前からあった誤りでは止めない。移すときに見逃すのは、移す操作では直せないもの(LEFT_BY_MOVE)だけ。
            # 「使わない」をやめたときは、やめた後の形で前と比べる(「使わない」ページには、点検しない所がある)
            old, new = load(before, home, soft=True), load(after, path)
            back = pages.reopened(old, config) if old and new and pages.closed(old) and not pages.closed(new) else None
            was, limit = back.render() if back else before.read(home) or "", (back or old or Doc({})).get("stale_after")
            forms = [was]
            if old and old.fields:  # 書き戻すときに、根拠の場所の書き方をそろえる。それだけの違いで、前からの誤りを、新しい誤りとみなさない
                forms.append(pages.root_sources(Doc.parse(was), home).render())
            known = {f.message for form in forms for f in errors(check_page(home, form, before.__contains__, config, now)) if home == path or any(m in f.message for m in LEFT_BY_MOVE)} if path not in outcome.rewritten else set()
            if old is not None and not strings_of(old.get("tags")):  # 前からタグの無いページは、何をするときも、それだけでは止めない
                known.add(NO_TAGS)
            # 知らない status のページでは、status を直して初めて点検に出る
            if path not in outcome.rewritten and new and limit is not None and limit == new.get("stale_after"):
                known.add(BAD_LIMIT)
            found = [f for f in found if f.message not in known]
        if found:
            out[path] = found
    for path in outcome.evidence:
        found = errors(check_evidence(path, after.read(path) or "", config, now))
        if found:
            out[path] = found
    return out


def build(tree: Tree, change: dict, config: dict, now: datetime, deferred: bool = False, lost: dict | None = None, loose: bool = False,
          times: dict[str, datetime] | None = None) -> tuple[Tree, Outcome, dict[str, list]]:
    """変更を tree に当てた、まだコミットしていない木を返す。deferred と loose と times は、Applier に渡す。"""
    give_up: frozenset[str] = frozenset()
    while True:
        trial = tree.fork()
        outcome = Applier(trial, change, config, now, deferred, give_up, lost, loose, times).run()
        if outcome.unfit:
            return tree.fork(), outcome, {}
        problems = problems_of(tree, trial, outcome, config, now, sources_of(change))
        if not problems or not deferred:
            return trial, outcome, problems
        # 確かめた記録と見直した印は、合わせた結果が点検に落ちたら、その分だけを外す
        more = give_up | {op["path"] for op in change["ops"] if op["path"] in problems and op["op"] not in TEXT_OPS}
        if more == give_up or any(op["path"] in problems for op in change["ops"] if op["op"] in TEXT_OPS):
            outcome.unfit = True
            return tree.fork(), outcome, problems
        give_up = more


def marks(trial: Tree, outcome: Outcome) -> dict[str, str]:
    """審査の要るページごとの、審査する中身の印。書いた文章と確かめた文章は、当てた後の形で見る(ほかの人の直しと合わさると、変わる)。"""
    return {**{path: "retired" for path in outcome.retired}, **{path: f"{kind}:{text_mark(load(trial, path))}" for kind, found in (("text", outcome.rewritten), ("settled", outcome.settled)) for path in found}}


def judged(seen: object, now: dict[str, str]) -> bool:
    """いま審査が要るページのそれぞれが、審査した時(seen)と同じ中身か。審査の要るページが減った分は、かまわない。"""
    return all(isinstance(seen, dict) and seen.get(path) == mark for path, mark in now.items())


# ---------------------------------------------------------------------------
# コミットの文
# ---------------------------------------------------------------------------

# したこと(outcome.did の `did`)の呼び名
VERBS = {
    "new": "新しく書く", "page": "直す", "links": "リンクを直す", "tags": "タグや日数を直す", "status": "状態を決め直す", "restore": "状態を決め直して、確定にする", "term": "期限を決め直す", "tidy": "書き方をそろえる",
    "verify": "確かめる", "settle": "確かめて、確定にする", "move": "移す", "retire": "まとめる", "close": "使わないことにする", "reopen": "また使う", "leave": "根拠だけを残す",
    "seen": "見直す", "spared": "使わない根拠の印を外す", "question": "人に聞くことを残す", "answered": "答えの済んだ質問を外す",
    "shut": "閉じる", "unshut": "開ける", "scope": "足す", "init": "始める", "purge": "消す",
}
# 題名を書かないもの。消すものの題名は、履歴に写さない
UNTITLED = ("shut", "unshut", "scope", "init", "purge")
# 呼び名に添える 1 行(何のことか・なぜか)が、操作のどの項目にあるか。ここに無いものには添えない(審査を通していない `why` が付いていることがある)
_TOLD = {"page": "why", "close": "why", "shut": "why", "scope": "description", "question": "text", "answered": "text"}
# コミットの文にあると、読んだ側が動く書き方と、動かなくするための空白の入れ方
_ACTS = (
    (re.compile(r"\[(skip[ _-][\w-]+|[\w-]+[ _-]skip|no[ _-]ci)\]", re.ASCII | re.IGNORECASE), r"[ \1 ]"),  # GitHub や GitLab が、ワークフローを動かさない
    (re.compile(r"\b(skip-)(?=checks\s*:)", re.ASCII | re.IGNORECASE), r"\1 "),
    # issue・MR・epic・コミットの URL。別のリポジトリのものにも、触れたという記録を残す(コミットに残すのは GitLab だけ)
    (re.compile(r"(/(?:issues(?:/incident)?|work_items|pull|merge_requests|epics)/)(?=0*[1-9])", re.ASCII | re.IGNORECASE), r"\1 "),
    (re.compile(r"(https?://(?!github\.com/)(?:(?!https?://)\S)+?/commit/)(?=[0-9a-f]{7,64}\b)", re.ASCII | re.IGNORECASE), r"\1 "),
    # 番号などで指す書き方。`Fixes #12` や `Closes GL-12` は、issue を閉じる。GitLab は、MR(`!12`)・epic(`&12`)・別のリポジトリのコミット(`app@1a2b3c4`)も読む。
    # ほかの URL の中・色(`#1e90ff`)・`2>&1` は、参照と読まれず、空白を入れると使えなくなるので、触らない。URL は、`[題名](URL)#12` の `)` のような、後の番号が参照になる所で切る
    (re.compile(r"https?://\w[\w.~:/?#@!$&*+=%-]*|((?:#|\bG[HL]-)(?=0*[1-9]\d*\b)|(?:!|(?<![<>])&(?:amp;)?)(?=0*[1-9])|\[(?:issue|work_item|epic):(?=\S)|@(?=[0-9a-f]{7,64}\b))", re.ASCII | re.IGNORECASE), lambda m: m[0] + " " * bool(m[1])),
)


def _still(text: object) -> str:
    """人や AI が書いた文字を、コミットの文に入れる形。1 行にして、読んだ側が動く書き方を、動かなくする。点検に通らないものは入れない(空を返す)。"""
    line = one_line(text_of(text))
    if check_text("", line):  # 道具を通さずに入ったページの題名など
        return ""
    for pattern, spaced in _ACTS:
        line = pattern.sub(spaced, line)
    return line


def explained(op: dict, outcome: Outcome) -> bool:
    """直した理由(`why`)の要る操作か。今あるページの文章を直したときだけで、ほかの操作に付いた理由は、審査役にも見せず、どこにも残さない。"""
    return op["op"] == "page" and op.get("base") is not None and op["path"] in outcome.rewritten


def _told(op: dict) -> str:
    """何のことか・なぜかの 1 行。無ければ空。"""
    return _still(op["fields"].get("description") if op["did"] == "new" else op.get(_TOLD.get(op["did"])))


def _missed(op: dict, change: dict) -> str:
    """入れなかった操作の呼び名。ふだんの作業の `seen` は、答えの済んだ質問を外すだけ。外す質問が無ければ、入っていても何も変わらなかったので、空。"""
    return VERBS[op["op"]] if op["op"] != "seen" or maintains(change) else VERBS["answered"] if replies(op, change) else ""


def message(change: dict, outcome: Outcome, tree: Tree) -> str:
    """コミットの文。tree は、変更を当てた後の木。何も変わらなければ、コミットも作られないので、空。

    1 行目は、どうしたかと題名。その下に理由、ページの場所、この変更で足した根拠。AI に書いてもらうのは、直した理由(`why`)だけで、ほかは変更そのものから作る。
    公開した後は直せないので、入れるのは、実際にしたこと(outcome.did)と、点検を通した文字だけにする。
    """
    if not outcome.did:
        return ""
    placed = {pages.stem_of(e["path"]): e["title"] for e in change.get("evidence", []) if e["path"] in outcome.evidence}

    def proofs(op: dict) -> str:
        """この操作の根拠の題名。置かなかった根拠は、点検も通していない。"""
        return " / ".join(filter(None, (_still(placed.get(i)) for i in dict.fromkeys([*(op.get("evidence") or []), *pages.cited_ids(op.get("text") or "")]))))

    def called(op: dict) -> str:
        """相手のページの題名。読めないか、点検に通らなければ、場所。"""
        doc = load(tree, op["path"], soft=True)
        return (_still(doc.get("title")) if doc else "") or _name(op)

    first, alone = outcome.did[0], len(outcome.did) == 1
    untitled = first["did"] in UNTITLED
    head = VERBS["init"] if first["did"] == "init" else f"{_name(first)} を{VERBS[first['did']]}" if untitled else f"{VERBS[first['did']]}「{called(first)}」"
    lines = [f"wiki: {head}" + ("" if alone else f"(ほか {len(outcome.did) - 1} 件)"), ""]
    if alone and (told := _told(first)):
        lines += [f" {told}" if told.startswith(("Wiki-", "- ")) else told, ""]  # 行の頭の `Wiki-` は末尾の記録、`- ` は場所と読まれる(published_as・places)
    for op in [] if alone and untitled else outcome.did:  # 題名を書かない操作が 1 つだけなら、場所は 1 行目にある
        lines.append(f"- {VERBS[op['did']]}: {_name(op)}" + (f" → {visible(short(op['to']))}" if op.get("to") else "") + ("" if alone or op["did"] in UNTITLED else f"「{called(op)}」"))
        if not alone and (told := _told(op)):
            lines.append(f"  {told}")
        if found := proofs(op):
            lines.append(f"  根拠: {found}")
    if lines[-1]:
        lines.append("")
    if missed := [f"{what} {_name(op)}" for op in outcome.dropped if (what := _missed(op, change))]:
        lines += [f"今のページに合わず、入れなかった操作: {', '.join(missed)}", ""]
    # 確かめた記録だけの審査は、文章の審査と分ける(審査を通らずに入った文章まで、審査に通ったことにしない)
    reviewed = "not-needed" if not outcome.needs_review else "none" if not change.get("reviewer") else f"{'pass' if outcome.rewritten or outcome.retired else 'verify-pass'} {change['reviewer']}"
    # 一緒に触れただけ(確かめた・タグや日数だけを変えた・移した)のページの文章は、審査していない(report.unreviewed と、画面の履歴が読む)
    only = [path for path in outcome.touched if is_page(path) and path not in (*outcome.rewritten, *outcome.relinked, *outcome.retired)] if reviewed.startswith("pass ") else []
    # 末尾の行の間には、空行を入れない(git が、最後のまとまりだけを読む)
    return "\n".join([*lines, f"Wiki-Change: {change['id']}", f"Wiki-By: {change['by']}", f"{plugin_line(change.get('plugin'))}Wiki-Review: {reviewed}", *(["Wiki-Unattended: yes"] if change.get("unattended") else []),
                      *(f"{UNREVIEWED}: {path}" for path in only)]) + "\n"


def places(subject: str, body: str) -> list[str]:
    """コミットの文に並べた場所。1 行目に出ているものと、重なりは除く。この道具が書いたコミットでなければ、空。"""
    found = dict.fromkeys(place.strip() for place in re.findall(r"^- [^:\n]+: ([^「\n]+)", body, re.MULTILINE)) if subject.startswith("wiki: ") else {}
    return [place for place in found if place not in subject.split()]


def plugin_line(version: str | None) -> str:
    """書いた時の、プラグインの版。分からなければ、行ごと省く。"""
    return f"Wiki-Plugin: {version}\n" if version else ""


# ---------------------------------------------------------------------------
# 出す
# ---------------------------------------------------------------------------

def _needs(change: dict) -> set[str]:
    """この変更が、どの(書いた時に未公開だった)変更の上に重ねて書かれたか。"""
    return {i for op in change["ops"] for i in [*(op.get("needs") or []), *(op.get("to_needs") or [])]}


def _made(change: dict) -> set[str]:
    """変更が、新しく作るファイル。"""
    ops = change["ops"]
    return {*(e["path"] for e in change.get("evidence", [])), *(op["to"] for op in ops if op["op"] == "move"), *(op["path"] for op in ops if op["op"] in ("page", "scope", "init") and not op.get("base"))}


def on_top_of(roots: Iterable[str], queue: list[dict], links: bool = False) -> list[dict]:
    """roots の上に(間に別の変更を挟んでも)重ねて書かれた変更。queue は、当てる順。links なら、リンクの先だけで寄りかかっているもの(Builder._leans_on)も。"""
    found = set(roots)
    out = []
    for change in queue:
        if change["id"] not in found and found & {*_needs(change), *(i for op in change["ops"] if links for i in op.get("leans") or [])}:
            found.add(change["id"])
            out.append(change)
    return out


def why_returned(outcome: Outcome, problems: dict[str, list]) -> str:
    """今のページに合わなかった理由を、1 行で。"""
    return " / ".join([*(c.describe() for c in outcome.conflicts), *(f"{f.where}: {f.message}" for found in problems.values() for f in found)]) or "今のページに合わない"


def _already_in(repo: Repo, queue: list[dict]) -> dict[str, str]:
    """前に push を試した変更のうち、実は main に入っていたもの(返事が届く前に落ちた、など)の番号と、入る前のコミット(最初の 1 つなら空)。"""
    tried = [c for c in queue if c.get("tried")]
    tip = repo.tip()
    if not tried or not tip:
        return {}

    def read(*args: str, **more: dict[str, str]) -> dict[str, str]:
        rows = [row.partition("\t") for row in repo.log("--format=%(trailers:key=Wiki-Change,valueonly,separator=%x20)%x09%P", *args, **more).splitlines()]
        return {number: before.partition(" ")[0] for numbers, _, before in rows for number in numbers.split()}

    found: dict[str, str] = {}
    for since in {c.get("since") or "" for c in tried}:
        # since は、書き直されて捨てられた履歴のものかもしれない。無ければ、サーバーから取り寄せずに、最近の分を見る
        found |= read("-n", "2000", f"{since}..{tip}" if since else tip, env={"GIT_NO_LAZY_FETCH": "1"}) or read("-n", "500", tip)
    return found


def _arrived(repo: Repo, before: str, change: dict, config: dict, now: datetime, lost: dict) -> Outcome:
    """もう main に入っていた変更の、当てた結果。まだだれにも伝えていないので、入る前(before)の木に、もう一度当てて調べる。"""
    with contextlib.suppress(WikiError):  # 調べられなくても、公開は済んでいるので、止まらない
        outcome = build(Tree(repo, before), change, custom.config_in(custom.read(repo), config), now, deferred=True, lost=lost)[1]
        if not outcome.unfit:
            return outcome
    outcome, first = Outcome(), names_of({"ops": change["ops"][:1]}) + (" など" if change["ops"][1:] else "")
    # 1 つにつなぐと、返事に出すときに途中で切れる。場所の下に字下げした行だけを、その場所につなぐ
    outcome.notes += [f"{first}: もう公開されていた。コミットの文: {one_line(line)}" for line in re.sub(r"\n +", " ", published_as(repo, change["id"])).splitlines() if line.strip()]
    return outcome


def publish(repo: Repo, config: dict, now: datetime, own: dict | None = None, held: bool = False) -> Result:
    """たまっている分と own(今書いている分)を出す。held なら、submit を待っている分も出す。"""
    result, outbox = Result(), Outbox(repo)
    with repo.lock():
        problem = repo.sync()
        queue = [c for c in outbox.load() if held or not c.get("held")]
        if own:
            queue.insert(0 if _removes(own) else len(queue), own)
        result.synced = not problem
        if problem:
            result.pending = problem
        else:
            _push_all(repo, config, now, queue, own, held, outbox, result)
        if own and not result.has(own):
            outbox.save(own)
        # まだ空なだけなら、つながってはいるので、待たずに次も見る
        repo.update_state(retry_after=time.time() + RETRY_SECONDS if result.pending not in ("", EMPTY) else 0)
        refresh_view(repo, config, now)
    return result


def _push_all(repo: Repo, config: dict, now: datetime, queue: list[dict], own: dict | None, held: bool, outbox: Outbox, result: Result) -> None:
    refused: dict[str, str] = {}
    lost = dict(repo.state().get("lost") or {})
    one_by_one, pushed, races, doubted = False, False, 0, False

    def finish(change: dict, outcome: Outcome) -> None:
        queue.remove(change)
        _settle(repo, outbox, change, outcome, own=change is own)
        result.published.append((change, outcome))

    def take_out(change: dict, state: str, reason: str) -> None:
        """下書きに戻し、上に重ねた分のために覚えてから、出す順番から外す(どこで落ちても、文章も、土台が無いことも残る)。"""
        give_back(repo, change, state, reason)
        put_away(change)

    def put_away(change: dict) -> None:
        remember_lost(repo, change)
        queue.remove(change)
        outbox.remove(change)
        lost[change["id"]] = homes_of(change, lost)

    while True:
        inside = _already_in(repo, queue)
        for change in [c for c in queue if c["id"] in inside]:
            finish(change, _arrived(repo, inside[change["id"]], change, config, now, lost))
        for change in [c for c in queue if c.get("stop")]:
            news.keep(repo, _halted(repo, change, arrived=False))
            _drop(repo, change)
            put_away(change)
        # 断られた書き込みの上に重ねた分は、その行き先が決まるまで待つ
        waiting = {*refused, *(c["id"] for c in on_top_of(refused, queue, links=True))}
        batch, tip = [c for c in queue if c["id"] not in waiting], repo.tip()
        if not batch:
            break
        tree, made, moved = Tree(repo, tip), [], False
        try:
            outdated = wiki_format(tree) > FORMAT
            config = custom.config_in(custom.read(repo), config)  # 取り込むたびに、決まりも新しくなっていることがある
        except Unreadable as e:
            result.pending = str(e)
            break
        if outdated:
            result.pending = OUTDATED
            break
        if not_started(tree):  # 空で作り直されたリポジトリに、残っていた書き込みを、最初の中身より先に入れない
            batch = [c for c in batch if c["ops"][0]["op"] == "init"]
            if not batch:
                result.pending = NOT_FETCHED if tip is None and repo.unsure() else EMPTY
                break
        if one_by_one or _removes(batch[0]):
            batch = batch[:1]
        for change in batch:
            answering = change is own or bool(held and change.get("held"))
            try:
                trial, outcome, problems = build(tree, change, config, now, deferred=not answering, lost=lost)
            except Unreadable as e:
                result.pending = str(e)
                return
            if answering and (outcome.conflicts or problems):
                take_out(change, "conflict" if outcome.conflicts else "errors", why_returned(outcome, problems))
                result.returned.append((change, outcome, problems))
                continue
            if outcome.unfit:
                reason = why_returned(outcome, problems)
                take_out(change, "conflict", reason)
                result.put_back.append((change, reason))
                continue
            if not judged(change.get("judged"), marks(trial, outcome)):
                take_out(change, "review", "")
                (result.unjudged if answering else result.put_back).append((change, outcome if answering else ""))
                continue
            outcome.idle = not trial.save(message(change, outcome, trial), (change["user"], change["email"]))
            moved = moved or not outcome.idle
            tree = trial
            made.append((change, outcome))
        if moved:
            for change, _ in made:
                if not change.get("tried"):
                    change.update(tried=True, since=tip)
                outbox.save(change)
            reason = repo.push(tree.commit)
            if reason:
                beaten = bool(RACE_RE.search(reason))  # 先を越された。取り込んで、当て直す
                races += beaten
                if beaten and races < config["push_attempts"]:  # 取り込む前に休む。取り込んだ後に休むと、その間に、また先を越される
                    time.sleep(random.uniform(0.1, 0.5) * min(2 ** races, 12))
                problem = repo.sync()
                if problem:
                    result.pending = problem
                    break
                if beaten:
                    if races < config["push_attempts"]:
                        continue
                    result.pending = "同時に書いている人が多く、順番が来なかった"
                    break
                # サーバーが別の理由を付けて断ったのに、その間にほかの人が書いただけで「先を越された」と取り違えない。
                # 知らない言い方の「先を越された」かもしれないので、1 回だけは当て直す
                if repo.tip() != tip and "[remote rejected]" in reason and not doubted:
                    doubted = True
                elif len(made) > 1:
                    one_by_one = True  # どれが断られたのかを、1 件ずつ出して確かめる
                else:
                    refused[made[0][0]["id"]] = reason
                continue
            pushed = True
        for change, outcome in made:
            finish(change, outcome)

    freed: list[dict] = []
    for change in [c for c in queue if c["id"] in refused]:
        reason = refused[change["id"]]
        if pushed and "[remote rejected]" in reason:
            # ほかは通ったので、権限でも通信でもなく、この変更の中身が理由。残しておくと、毎回断られ続ける
            take_out(change, "errors", f"サーバーが受け取らなかった: {reason}")
            result.refused.append((change, reason))
            freed += on_top_of([change["id"]], queue, links=True)
            for later in on_top_of([change["id"]], queue):
                reason = f"土台にした {names_of(change)} が受け取られなかった: {refused[change['id']]}"
                take_out(later, "errors", reason)
                result.refused.append((later, reason))
        else:
            result.stuck.append((change, reason))
            result.pending = f"push が通らなかった: {reason}"
    stuck = on_top_of([c["id"] for c in queue if c["id"] in refused], queue, links=True)
    if again := [c for c in queue if c in freed and c not in stuck]:  # リンクの先だけで寄りかかっていた分は、待つ相手がいなくなったので、続けて出す
        _push_all(repo, config, now, again, own, held, outbox, result)


def _settle(repo: Repo, outbox: Outbox, change: dict, outcome: Outcome, own: bool = False) -> None:
    """公開を終えた書き込みを片付ける。何が変わったかは、返事に出し終えるまで残す(今書いている分(own)は、そのまま返事になる)。"""
    if not own:
        news.keep(repo, [*_halted(repo, change, arrived=True), *told_of(change, outcome)])
    forget_draft(repo, change)  # 先に消す。間で落ちても、outbox に残っていれば、もう出したことが次に分かる
    outbox.remove(change)


# ---------------------------------------------------------------------------
# 公開する前に取り下げる
# ---------------------------------------------------------------------------

STOPPED = "この PC からは、もう出さない。届いていたかは、次につながったときに確かめる"


class Stop(NamedTuple):
    """取り下げるわけと、伝えること。前に出そうとした書き込みは、つながるまで届いたかが分からないので、これを付けて、もう出さずに待つ。"""

    reason: str  # 下書きに戻すときの理由
    then: str = ""  # つながらないので、まだ取り下げられないとき
    missed: str = ""  # もう公開されていたとき
    back: str = ""  # 下書きに戻した後に、すること
    again: str = ""  # どちらでも、最後にすること
    without: tuple[str, ...] = ()  # 下書きに戻さないページ(消すもの)

    def onto(self, old: dict | None) -> dict:
        """前に頼まれた分(old)に重ねる。消すために取り下げた分は、後から直しを渡されても、消すページを戻さず、消し終えたかを確かめることも伝える。"""
        old = old or {}
        again = [old.get("again", ""), "" if self.again in old.get("again", "") else self.again]
        return {**self._asdict(), **({"reason": old["reason"], "back": old["back"]} if again[0] and not self.again else {}),
                "again": "。".join(filter(None, again)), "missed": self.missed or old.get("missed", ""), "without": sorted({*self.without, *old.get("without", [])})}


CHANGED = Stop("公開する前に、直しか `--later` を渡された", "届いていなければ下書きに戻すので、いま渡したものは、つながるようになってから、もう一度渡す",
               "後から渡された直しか `--later` は、入っていない。直すなら、ページを show で読み、base を付けて新しく渡す", "もう一度渡す")
CANCELED = Stop("公開する前に取り消した", "届いていなければ、そこで取り消す", "取り消せていない")


class Doubtful(WikiError):
    """届いたかが分からず、つながらないので、取り下げられなかった(もう出さない印は付けた)。"""

    def __init__(self, then: str, problem: str) -> None:
        super().__init__(f"前に出そうとした書き込みなので、もう届いているかもしれない。{STOPPED}。{then}: {problem}", state="errors")
        self.problem = problem


def canceled(change: dict) -> bool:
    """もう出さずに待っている分のうち、下書きに戻さずに消すもの。後から直しを渡されても、これは変えない(withdraw)。"""
    return bool(change.get("stop")) and not change["stop"]["keep"]


def _drop(repo: Repo, change: dict) -> None:
    """もう出さない書き込みを、下書きに戻すか、消す。"""
    if change["stop"]["keep"]:
        give_back(repo, change, "errors", change["stop"]["reason"], owed=True, without=change["stop"]["without"])
    else:
        forget_draft(repo, change)


def _halted(repo: Repo, change: dict, arrived: bool) -> list[str]:
    """もう出さないことにしていた書き込みが、届いていたか(arrived)と、どうなったか。"""
    if not (stop := change.get("stop")):
        return []
    if arrived:
        end = "。".join(filter(None, ("もう公開されていた", stop["missed"])))
    elif stop["keep"]:
        end = f"届いていなかったので、公開せずに下書きに戻した({stop['reason']})。wiki-ingest スキルで `save --id {change['draft']['id']}` を使い、{stop['back']}"
    else:
        end = f"届いていなかったので、公開せずに取り消した。{left_on_pc(repo)}"
    return ["。".join(filter(None, (f"届いたかが分からなかった書き込み({names_of(change)})は、{end}", stop["again"])))]


def withdraw(repo: Repo, config: dict, now: datetime, change: dict, keep: bool, stop: Stop, problem: str | None = None) -> list[dict] | None:
    """まだ公開していない書き込みを取り下げる。もう出していない分に無ければ(公開されたなど)、何もせずに None を返す。

    keep なら下書きに戻す。この上に重ねて書いた分は、いつも下書きに戻し、それを返す。
    problem は、もう確かめてあるなら、つながらない理由(つながったなら空)。続けて取り下げるときに、1 件ごとに待たない。
    """
    outbox = Outbox(repo)
    with repo.lock():
        # ロックを待つ間に、別のセッションが出し終えていることがある
        change = next((c for c in outbox.load() if c["id"] == change["id"]), None)
        if change is None:
            return None
        refused = keep and canceled(change)  # 取り消したものを、後から渡された直しで、下書きに戻さない
        if not refused:
            change["stop"] = {**stop.onto(change.get("stop")), "keep": keep and bool(change.get("draft"))}

        def check_later() -> None:
            """前に頼まれた、最後にすること(消し終えたかの確かめ)は、いま頼んだ人への返事には出ないので、残す。"""
            if change["stop"]["again"] and not stop.again:
                news.keep(repo, [f"{names_of(change)}: {change['stop']['again']}"])

        if change.get("tried"):
            problem = repo.sync() if problem is None else problem
            if problem:  # 届いていたかは、次につながったときに確かめる(_push_all)。それまでに、直す前の文章や、取り消した答えを出さない
                outbox.save({**change, "held": False})  # もう出さないので、頼まれるまで待つ分にも入れない
                raise Doubtful("取り消しを頼まれているので、いま渡したものは受け取らない。書くなら、`--id` を付けずに、全部を新しく渡す" if refused else stop.then, problem)
            if (before := _already_in(repo, [change]).get(change["id"])) is not None:  # 返事が届かなかったか、出した直後に落ちて、片付けだけが残っていた
                # 取り下げられなかったことは、いま頼んだ人への返事で伝わる。何が変わったかだけを残す
                check_later()
                _settle(repo, outbox, {**change, "stop": None}, _arrived(repo, before, change, config, now, repo.state().get("lost") or {}))
                refresh_view(repo, config, now)
                return None
        check_later()
        _drop(repo, change)
        remember_lost(repo, change)
        outbox.remove(change)
        back: list[dict] = []
        base = Stop(f"土台にした書き込み({names_of(change)})を取り消した", "届いていなければ下書きに戻す", "土台にした分は取り消したので、中身を確かめる", "続きを直す")
        for later in outbox.load():
            if change["id"] in _needs(later) and (more := withdraw(repo, config, now, later, True, base, problem)) is not None:
                if canceled(later):  # これを取り消してと頼んだ人には、まだ、どうなったかを伝えていない
                    news.keep(repo, _halted(repo, later, arrived=False))
                back += [*([] if canceled(later) else [later]), *more]
        refresh_view(repo, config, now)
    return back


def left_on_pc(repo: Repo) -> str:
    """取り消した分の中身は、どこからも辿れない形で、手元の git に残る。今ほかのセッションが読んでいるページもその形なので、消さずに伝える。"""
    return f"中身の写しは、この PC の `~/.llm-wiki/{repo.dir.name}/` に残る。鍵などで、それも消したいなら、書きかけも出していない書き込みも無いことを `status` で確かめて、人がこのフォルダを消す(次に使うときに作り直す)"


def back_notes(back: list[dict]) -> list[str]:
    """取り消した書き込みの上に重ねてあった分が、どうなったか。"""
    return [f"この上に重ねて書いた {c['draft']['id']}({names_of(c)})は、公開せずに下書きに戻した。wiki-ingest スキルで `save --id {c['draft']['id']}` を動かして直すか、`discard {c['draft']['id']}` で消す"
            for c in back if c.get("draft")]


# ---------------------------------------------------------------------------
# 読む前の支度
# ---------------------------------------------------------------------------

def _laid(tree: Tree, change: dict, before: dict[str, list], now: datetime) -> dict[str, list]:
    """変更が書くページごとの、重ねた日時と、その下にあるもの。下が前と同じなら、前の日時を使う。

    重ね直すたびに日時を変えると、だれも書いていないのに、ページが変わったように見える。時計が進んでいた間の日時は、使い続けない。
    """
    sources, out = sources_of(change), {}
    for op in change["ops"]:
        under = out.setdefault(op["path"], [format_time(now), []])[1]
        under += [tree.oids.get(p, "") for p in (op["path"], sources[op["path"]], op.get("to") or "")]
    for path, row in out.items():
        at, under = before.get(path) or ("", None)
        if under == row[1] and parse_time(at) <= now + CLOCK_SKEW:
            row[0] = at
    return out


def refresh_view(repo: Repo, config: dict, now: datetime) -> None:
    """読む位置を、最新の main に、まだ出していない変更を重ねたものにする(ロックの中で呼ぶ)。"""
    changes, tip = Outbox(repo).load(), repo.tip()
    if tip is None and repo.unsure():  # 先端が読めない。空の木に重ねると、公開済みのページが「無い」ことになる
        repo.update_state(view="", fetched=0)  # 次のコマンドが、取り込んで重ね直す
        return
    try:
        rules = custom.read(repo) if changes else custom.NONE
    except Unreadable:  # 読む側は、プラグインの値で続ける
        rules = None
    config = custom.config_in(rules, config)
    key = hashlib.sha256(json.dumps([tip, [c["id"] for c in changes], [config[k] for k in custom.KEYS]]).encode()).hexdigest()  # 確定の条件が変われば、重ねたページの状態も変わる
    if repo.state().get("view") == key and (not changes or repo.view() != tip):  # 重ねたコミットが壊れて読めないときは、重ね直す
        return
    tree, lost = Tree(repo, tip) if changes else None, dict(repo.state().get("lost") or {})
    before = repo.state().get("layered") or {}
    layered = {c["id"]: before[c["id"]] for c in changes if c["id"] in before}
    layers: dict[str, list[str]] = {}
    skipped: dict[str, list[str]] = {}  # 取り寄せられないものがあって、重ねられなかった書き込みと、そのファイル(読む位置には、前の文章があるか、何も無い)
    for change in changes:
        unread, laid = False, _laid(tree, change, layered.get(change["id"]) or {}, now)
        times = {path: parse_time(at) for path, (at, _) in laid.items()}
        moment = max(times.values(), default=now)
        try:
            trial, outcome, _ = build(tree, change, config, moment, deferred=True, lost=lost, times=times)
        except Unreadable:
            unread, key = True, ""  # 次に読むときに、もう一度重ねる
            try:
                trial, outcome, _ = build(tree, change, config, moment, deferred=True, lost=lost, loose=True, times=times)
            except Unreadable:
                outcome = None
        # 確かめた記録だけなら、ページが無くても unfit にならず、根拠のファイルごと落ちる
        if outcome is None or outcome.unfit or outcome.dropped and skipped.keys() & _needs(change):
            if outcome and not unread:
                lost[change["id"]] = homes_of(change, lost)
            if unread or skipped.keys() & _needs(change) or refers(change, sum(skipped.values(), []), tree):  # 重ねられなかった分を土台にしたものも
                # 木にも、待っている分が作るファイルにも無いページは、ほかの人が消した
                skipped[change["id"]] = [p for p in [*paths_of(change), *(e["path"] for e in change.get("evidence", []))] if p in tree or any(p in _made(c) for c in changes)]
            continue
        tree = trial
        # 中身が変わったページにだけ重ねる(根拠だけを置いたページも含む)
        sources = sources_of(change)
        above = {**layers, **{path: [*layers.get(sources.get(path, path), []), change["id"]] for path in outcome.touched}}
        if tree.save(f"{message(change, outcome, tree)}{LAYERS}: {json.dumps(above)}\n", (change["user"], change["email"]), format_time(moment)):
            layers = above
        layered[change["id"]] = laid
    repo.set_view(tree.commit if tree else None)
    # どの読む位置と書き込みのことかも書く。この記録を知らない版が重ね直すと、これだけが残る
    repo.update_state(view=key, layered=layered, hidden=[tree.commit if tree else tip, skipped])


def read_view(repo: Repo) -> tuple[Tree, list[str]]:
    """読む位置の木と、まだ公開していない書き込みにあるのに、そこに重ねられなかったファイル(根拠も)。"""
    for wait in (0.02, 0.1, 0):  # 別のセッションが重ね直している間に読むと、読む位置と、重ねられなかった分の記録が食い違う
        commit, (at, skipped) = repo.view(), repo.state().get("hidden") or (None, {})
        if at == commit or not skipped and not any(repo.outbox.glob("*.json")):
            break
        time.sleep(wait)
    # 取り消した分は外す。公開したばかりで、まだ読む位置に無い分は残す
    waiting = [n for n in skipped if (repo.outbox / f"{n}.json").is_file() or published_as(repo, n)] if at == commit else []
    return Tree(repo, commit), sorted({p for n in waiting for p in skipped[n]})


def refers(change: dict, hidden: Iterable[str], tree: Tree) -> list[str]:
    """変更がリンクする・引用するファイルのうち、hidden にあって、tree には無いもの(前の文章があれば、リンクは切れない)。"""
    missing = {p for p in hidden if p not in tree}
    stems = {pages.stem_of(p): p for p in missing if is_evidence(p)}
    found: set[str | None] = set()
    for op in change["ops"]:
        text = op.get("text") or ""
        links = [pages.resolve(op["path"], link) or "" for link in pages.links_in(text)]
        found |= {*links, *(f"{link}.md" for link in links), *(stems.get(i) for i in [*(op.get("evidence") or []), *pages.cited_ids(text)])}
    return sorted(missing & found)


def layers_of(tree: Tree) -> dict[str, list[str]]:
    """この木の文章に重なっている、まだ公開していない書き込み(ページごと)。木のコミットに書いてあるので、読んでいる文章と必ず合う。"""
    text = tree.repo.log("-1", f"--format=%(trailers:key={LAYERS},valueonly)", tree.commit) if tree.commit else ""
    try:
        found = json.loads(text or "{}")
    except (ValueError, RecursionError):  # 道具を通さずに入ったコミットの説明には、何でも書ける
        found = {}
    if not isinstance(found, dict):
        return {}
    return {path: ids for path, ids in found.items() if isinstance(ids, list) and all(re.fullmatch(_CHANGE_ID, str(i)) for i in ids)}


def base_of(tree: Tree, path: str) -> str:
    """直すときに `base` に書いてもらう番号。"""
    layers = layers_of(tree).get(path)
    return "+".join(["u" + tree.oids[path], *layers]) if layers else tree.oids[path]


def read_base(base: str) -> tuple[str, list[str]] | None:
    """base の番号を、git の番号と、読んだ文章に重なっていた書き込みに分ける。途中までしか写していなければ None。"""
    m = _BASE_RE.match(base)
    return (m.group(2), m.group(3).split("+")[1:]) if m and bool(m.group(1)) == bool(m.group(3)) else None


def release(repo: Repo) -> None:
    """「頼んだとき」に出す設定をやめた人の、ためてある分を、自動で出す分に変える。"""
    outbox = Outbox(repo)
    if any(c.get("held") for c in outbox.load()):
        try:
            with repo.lock(timeout=3):
                for change in outbox.load():
                    if change.pop("held", None):
                        outbox.save(change)
        except Busy:
            pass  # 次に使うときに行う


def published_as(repo: Repo, number: str) -> str:
    """その番号の下書きか、管理の操作を公開したコミットの文(末尾の記録は除く)。まだ公開していなければ空。"""
    tip = repo.tip()
    if not tip or not re.fullmatch(r"([0-9]{14}-)?[0-9a-f]{8}|[0-9]{14}-admin[0-9a-f]+", number):
        return ""
    return repo.log("-n1", "--format=%B", "--extended-regexp", f"--grep=^Wiki-Change: ([0-9]+-)?{number}$", tip).partition("\nWiki-Change: ")[0].strip()


def _resting(repo: Repo) -> bool:
    """少し前に出せなかったので、休んでいる。

    時計が大きく戻った PC で、いつまでも待ち続けない。合わせ直されて少し戻っただけなら、休んだままにする(purge の下見の後に、消したい書き込みを出さない)。
    """
    return 0 < float(repo.state().get("retry_after") or 0) - time.time() <= RETRY_SECONDS * 2


def offline(repo: Repo) -> bool:
    """つながらなかった直後。取り込むのも休む。"""
    return _resting(repo) and bool(repo.state().get("unsynced"))


def catch_up(repo: Repo, config: dict, now: datetime, shared: bool = True) -> str | None:
    """最新を 1 回だけ取り込み、読む位置も合わせる(ロックの中で呼ぶ)。取り込めなければ理由。shared は Repo.sync と同じ。"""
    problem = repo.sync(shared)
    if problem and shared:
        repo.update_state(retry_after=time.time() + RETRY_SECONDS)
    refresh_view(repo, config, now)
    return problem


def refresh(repo: Repo, config: dict, now: datetime, send: bool, latest: bool = False) -> list[str]:
    """探す・読む前に、最新を取り込み、出せていなかった分を出す。待たせないよう、だめなら手元の分で続ける。返すのは、今のことの知らせだけ(公開した分は、news に残す)。

    send は、その人が登録している wiki か。登録を外した後なら、残っている分があっても出さず、取り込むだけにする。
    latest なら、少し前に取り込んだばかりでも、もう一度取り込む。できなければ、いつも知らせる。
    """
    repo.ensure_clone()
    rest = ["少し前に最新を取り込めなかったので、手元にある分で答える"] if latest and not repo.rewritten() else []
    if offline(repo):
        return rest
    # つながるのに出せなかった直後は、出すのだけを休む。取り込みまで休むと、古い中身で答えたり、同じ話題のページを重ねて書いたりする
    waiting = send and not _resting(repo) and any(not c.get("held") for c in Outbox(repo).load())
    # 先端が読めなければ、間を空けずに取り込む。写しが壊れているなら、そこで作り直される
    if not latest and not waiting and repo.fresh(config["fetch_interval_seconds"]) and (repo.tip() or not repo.unsure()):
        return []
    notes: list[str] = []
    try:
        with repo.lock(timeout=30 if repo.torn() else 3):  # 写しが壊れていれば、別のセッションが作り直すのを待つ
            if offline(repo):  # 待つ間に、別のセッションが、つながらないのを確かめた
                return rest
            if waiting and not _resting(repo):  # ロックを待つ間に、purge の下見が、出すのを止めていることがある
                result = publish(repo, config if latest else {**config, "push_attempts": min(config["push_attempts"], QUICK_ATTEMPTS)}, now)
                notes += result.troubles()
                problem = "" if result.synced else result.pending
                if result.synced and result.pending and not result.stuck:
                    notes.append(Unsent(f"まだ出せていない書き込みがある: {result.pending}"))
            else:
                problem = catch_up(repo, config, now)  # 取り込めたときも、出すのを休んでいる間なら、その残りは変えない
            if problem and problem != REWRITTEN:  # 書き直されていることは、答えの先頭に、いつも出る(report.with_heading)
                notes.append(f"最新を取り込めないので、手元にある分で答える: {problem.splitlines()[-1]}")
    except Busy:
        notes += ["この PC で、ほかの AI が書いているので、最新を取り込まずに、手元にある分を読んだ"] if latest else []
    return notes


def settle(notes: list[str], result: Result) -> None:
    """refresh の後に、全部を出し終えた。その時の、出せずに残っているという知らせは、もう古いので外す。"""
    if not result.pending:
        notes[:] = [n for n in notes if not isinstance(n, Unsent)]


def switched(wikis: list[str], added: list[str], manual: bool, save: Callable[[], object] | None) -> list[str]:
    """出すときの設定を変えるか、外していた wiki を登録し直す(added)と、まだ出していない書き込みがどうなるか。save は、設定を書く処理(無ければ、答えるだけ)。

    「頼んだとき」に変えるなら、頼まれるまで出さない印を付けてから、設定を書く。順番が来なければ、どちらも変えない。
    """
    out = []
    repos = [Repo(url) for url in wikis]
    with contextlib.ExitStack() as locks:
        for repo in repos if save and manual else []:
            if repo.dir.exists():
                locks.enter_context(repo.lock())
        for url, repo in zip(wikis, repos):
            outbox = Outbox(repo)
            drafts = [c for c in outbox.load() if c.get("draft") and not c.get("stop")]
            found = [c for c in drafts if url in added or bool(c.get("held")) != manual]
            if found:
                out.append(f"まだ出していない書き込み {len(found)} 件({' / '.join(map(names_of, found))})は、{'頼まれるまで出さない' if manual else '次に wiki を使うときに公開する'}")
            for change in drafts if save and manual else []:
                outbox.save({**change, "held": True})
        if save:
            save()
    return out
