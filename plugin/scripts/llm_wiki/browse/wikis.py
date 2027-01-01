"""開いている間、wiki を最新に保ち、画面の要求に答える。

取り込みと、全ページを並べて初めて分かることの計算は、wiki ごとに 1 本の裏のスレッドで行う。要求のスレッドは、できあがった Library を読むだけなので、待たされない。
ここから書き込みを送り出すことは無い(まだ出していない分を手元で重ねるだけで、push はしない)。
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import Callable, NamedTuple

from .. import settings, setup
from ..common import CONFIDENCES, WikiError, now, plugin_version, read_json, write_json
from ..publish import NOT_FETCHED, refresh_view
from ..repo import MAIN, RULES, VIEW, Busy, Repo, file_lock, reason, ssh_env, wiki_key
from ..session import Session
from . import find, history, process, query, views
from .care import Checked
from .library import UNREADABLE, Library
from .related import Related, together

WATCHED = 90.0     # 最後に画面から見られて、この間は、最新に保つ
LOOK = 2.0         # この PC で書かれていないかを見る間隔
FETCH = 60.0       # よそで書かれていないかを見る間隔
REFUSED = 120.0    # 取り込めなかったとき、もう一度試すまで
CLOCK = 600.0      # 期限が切れたかを、見直す間隔
AGAIN = 15.0       # 読めなかったとき、もう一度試すまで
REST = 0.02        # 根拠をまとめて読む合間に、画面の返事を先に通す時間
LEFT = "この wiki は、登録を外してあります"
RECORD = "wikis.json"  # 登録していないが開いた wiki と、画面の URL に使う名前


class Place(NamedTuple):
    """閲覧できる wiki。id は、URL の最初の名前。"""
    id: str
    url: str
    registered: bool


def _record() -> dict:
    """登録していないが開いた wiki(others)と、いちど付けた id(ids)。"""
    found: object = None
    for attempt in range(20):
        try:
            found = read_json(process.folder() / RECORD)
            break
        except WikiError as e:
            if not isinstance(e.__cause__, OSError):
                break  # 壊れている。作り直す
            if attempt == 19:
                raise
            time.sleep(0.02)  # Windows では、置き換えの瞬間に読めないことがある。「記録なし」とみなすと、空で上書きしてしまう
    others, ids = (found.get("others"), found.get("ids")) if isinstance(found, dict) else (None, None)
    return {"others": [u for u in others if isinstance(u, str)] if isinstance(others, list) else [], "ids": {k: v for k, v in ids.items() if isinstance(v, str)} if isinstance(ids, dict) else {}}


def _write(change: Callable[[dict], dict]) -> dict:
    """記録を読み直して、変えて、書く。サーバーとコマンドが同時に書いても、互いの分を消さない。書いた後の記録を返す。"""
    try:
        with file_lock(process.folder() / "wikis.lock", 5):
            old = _record()
            new = change(old)
            if new != old:
                write_json(process.folder() / RECORD, new)
            return new
    except Busy:
        raise WikiError(f"{process.folder() / RECORD} を、ほかのプログラムが使っている。少し待って、もう一度動かす", state="busy") from None


def places() -> list[Place]:
    """登録した wiki(先頭が既定)と、プロジェクトから開いたことのある wiki。

    id は、いちど付けたものを使い続ける。登録の順で付け直すと、同じ名前の wiki が 2 つあるときに、しおりが別の wiki を指してしまう。
    """
    person = setup.load_person().get("wikis") or []

    def found(record: dict) -> dict[str, tuple[str, bool]]:
        out: dict[str, tuple[str, bool]] = {}
        for url, registered in [*((u, True) for u in person), *((u, False) for u in record["others"])]:
            out.setdefault(wiki_key(url), (url, registered))
        return out

    def named(record: dict) -> dict:
        ids = dict(record["ids"])
        for key in found(record):
            *_, owner, name = ["", *(re.sub(r"[^A-Za-z0-9._-]", "-", part).lstrip(".") for part in key.split("/"))]
            taken = {id for k, id in ids.items() if k != key} | {"", "api", "app"}
            ids.setdefault(key, next(n for n in (name, f"{name}-{owner}", f"{name or 'wiki'}-{hashlib.sha256(key.encode()).hexdigest()[:6]}") if n not in taken))
        return {**record, "ids": ids}
    record = _record()
    if named(record) != record:
        record = _write(named)  # 名前は、記録を握ったまま決める。別々に決めると、同時に開いた 2 つの wiki に、同じ名前が付く
    return [Place(record["ids"][key], url, registered) for key, (url, registered) in found(record).items()]


def place_of(session: Session) -> Place:
    """このプロジェクトの wiki。登録していなければ、サーバーからも読めるように、場所を残す。"""
    if not any(wiki_key(p.url) == session.repo.key for p in places()):
        _write(lambda old: {**old, "others": [session.url, *old["others"]][:20]})
    return next(p for p in places() if wiki_key(p.url) == session.repo.key)


def forget(key: str) -> None:
    """プロジェクトから開いたことのある wiki の一覧から除く。画面の URL に使う名前は残す。"""
    if any(wiki_key(u) == key for u in _record()["others"]):
        _write(lambda old: {**old, "others": [u for u in old["others"] if wiki_key(u) != key]})


def _log() -> None:
    if sys.stderr:
        traceback.print_exc()


class Wiki:
    def __init__(self, place: Place) -> None:
        self.place = place
        self.library: Library | None = None
        self.step, self.done, self.total = "wait", 0, 0  # 初めて読み込むときの、いましていること・終わった数・全部の数
        self.failed = ""   # 読めなかった理由
        self.problem = ""  # 最新を取り込めない理由(手元の分は読める)
        self._related: tuple[Library, Related, dict] | None = None
        self._care: tuple[Library, dict] | None = None
        self._cared = 0.0  # 最後に点検を終えた時
        self._caring: Library | None = None
        self._checked = Checked()
        self.proofs = find.Proofs()
        self._all: tuple[Library, bytes] | None = None
        self._changed = threading.Condition()
        self._wake = threading.Event()
        self._seen = 0.0
        self._thread: threading.Thread | None = None

    # -- 裏のスレッド

    def look(self) -> None:
        """画面が見ている。"""
        self._seen = time.monotonic()
        self._wake.set()
        with self._changed:
            if self._thread is None:
                self._thread = threading.Thread(target=self._keep, daemon=True)
                self._thread.start()

    def _keep(self) -> None:
        marks, due, read = None, 0.0, 0.0
        while True:
            self._wake.clear()
            if time.monotonic() - self._seen > WATCHED:  # 読み込んだ分は、次に見られるときのために持っておく(サーバーは、使われなければ自分で終わる)
                self._wake.wait()
                continue
            try:
                there = self._marks()
                if self.library is None or there != marks or time.monotonic() - read > CLOCK:
                    self._read()
                    marks, read = there, time.monotonic()
                self.failed = ""
                if time.monotonic() >= due:
                    due = time.monotonic() + FETCH  # 途中で失敗しても、続けて何度も試さない
                    due = time.monotonic() + self._fetch()
                    if (self.library.absent or self.library.session.unsure) and not self.problem:
                        marks = None  # 中身を取り寄せられなかったページと決まりを、つながったところで読み直す
                    continue
                if self.proofs.step(self.library):
                    time.sleep(REST)
                    continue
            except WikiError as e:
                self.failed = str(e)
                ssh_env.cache_clear()  # その人が git の設定を直せば、開いたままでも読めるように
            except Exception:  # noqa: BLE001 ここで止まると、開き直すまで更新されなくなる
                _log()
                self.failed = f"この PC の側で失敗しました。詳しいことは、{process.folder() / process.LOG} にあります"
            time.sleep(AGAIN if self.failed else LOOK)

    def _marks(self) -> list:
        """読む位置か、その人の設定が動いたかを、git を動かさずに見分ける印。"""
        repo = Repo(self.place.url)
        out: list = []
        for path in (repo.git_dir / MAIN, repo.git_dir / VIEW, repo.git_dir / RULES, repo.git_dir / "packed-refs", repo.git_dir / "reftable" / "tables.list", setup.person_file()):
            try:
                found = path.stat()
                out.append((found.st_mtime_ns, found.st_size, found.st_ino))
            except OSError:
                out.append(None)
        return [*out, sorted(p.name for p in repo.outbox.glob("*.json"))]

    def _left(self) -> bool:
        """登録を外してあるか。写しが無くても、作り直さない。"""
        return all(p.id != self.place.id for p in places())

    def _read(self) -> None:
        session = Session(local=True, url=self.place.url)
        if not session.repo.exists():
            if self._left():
                raise WikiError(LEFT)
            self.step = "clone"
            session.repo.ensure_clone()
        if not session.repo.tip() and session.repo.unsure():  # 写しが壊れているなど。読めないだけなのに、空の wiki だと見せない
            problem = self._sync(session, 30)
            if problem:
                raise WikiError(problem)
        old = self.library
        if old is None:
            self.step = "read"
        fresh = Library(session, old, self._tell if old is None else None)
        # 読んでいる途中で、写しを読めなくなった。空の wiki や、まだ取り込んでいないという注意を、次に変わるまで見せ続けない
        if session.repo.unsure() and (not fresh.tree.commit or not fresh.tip or NOT_FETCHED in fresh.heading):
            raise WikiError(UNREADABLE)
        # つながりだけが古いのは、前に計算の途中で失敗したとき
        if old is None or fresh.version != old.version or fresh.pending != old.pending or self._related is None or self._related[0] is not old:
            fresh.facts  # 最初の検索が待たされないように、当てる形を先に作る
            self.library = fresh
            self.proofs.follow(fresh)
            related = Related(fresh, self._related[1] if self._related else None)
            changed = together(fresh.repo, fresh.tree.commit, fresh)
            related.around(next(iter(fresh.pages)), changed, 1) if fresh.pages else None  # 言及を、ここで探しておく
            with self._changed:
                self._related = (fresh, related, changed)
                self._changed.notify_all()
        else:
            old.now = fresh.now  # `updated:<7d` は、いまから数える

    def _tell(self, done: int, total: int) -> None:
        self.done, self.total = done, total

    def _fetch(self) -> float:
        """よそで書かれた分を取り込み、次に試すまでの秒数を返す。"""
        try:
            self.problem = self._sync(self.library.session, 3)
        except Busy:
            return AGAIN  # この PC の AI が書いている。その取り込みで、新しくなる
        if not self.problem and self.proofs.missing:
            self.proofs.again(self.library)
        return REFUSED if self.problem else FETCH

    def _sync(self, session: Session, wait: float) -> str:
        """最新を取り込む。できなければ、画面に出す理由。

        publish.refresh は使わない。取り込めなかった印を AI の側と分け合うので、このサーバーの環境(起動した道具の、期限の切れた鍵など)だけの失敗で、AI の側の取り込みと公開まで止まる。
        """
        session.repo.stalled = False  # 前に時間切れになっていても、もう一度取り寄せてみる
        with session.repo.lock(timeout=wait):
            if not session.repo.exists() and self._left():  # 順番を待つ間に、外して消した
                return LEFT
            problem = session.repo.sync(shared=False)
            refresh_view(session.repo, session.config, now())
        if problem:
            ssh_env.cache_clear()
        return f"最新を取り込めません: {reason(problem)}" if problem else ""

    # -- 答える

    def state(self) -> dict:
        self.look()
        library = self.library
        return {"version": library.version if library else "", "step": "ready" if library else self.step, "done": self.done, "total": self.total, "failed": self.failed, "problem": self.problem,
                "fetched": float(library.repo.state().get("fetched") or 0) if library else 0, "proofs": self.proofs.left}

    def now(self) -> Library:
        self.look()
        if self.library is None:
            raise WikiError("まだ読み込んでいます", state="loading")
        return self.library

    def everything(self) -> bytes:
        """一覧・グラフ・素早い切り替えに使う、全ページ分。"""
        library = self.now()
        if self._all is None or self._all[0] is not library:
            session = library.session
            found = {"version": library.version, "id": self.place.id, "key": session.repo.key, "registered": session.registered, "user": session.user, "heading": library.heading, "scopes": library.scopes,
                     "types": {k: {"about": v["about"], "headings": v["headings"]} for k, v in library.config["types"].items()}, "own": library.config["confirm_by"] == "self", "needed": library.config["min_verifications"], "rows": library.rows, "edges": library.edges}
            self._all = (library, json.dumps(found, ensure_ascii=False, separators=(",", ":")).encode("utf-8", "replace"))
        return self._all[1]

    def _relations(self) -> tuple[bool, Library, Related, dict]:
        """今の Library の時点の関係。まだ計算していれば少し待ち、間に合わなければ、前の時点の分(初めの 1 つは False)。"""
        library = self.now()
        with self._changed:
            self._changed.wait_for(lambda: self._related is not None and self._related[0] is library, timeout=5)
            self._changed.wait_for(lambda: self._related is not None, timeout=20)
        if self._related is None:
            raise WikiError("つながりを、まだ計算しています", state="loading")
        return (self._related[0] is library, *self._related)

    def near(self, path: str, top: int = 24) -> dict:
        """1 ページとつながるページ。"""
        ready, library, related, changed = self._relations()
        path = views.path_in(library, path)
        said = [(other, related.words[path].names[name], line) for other, name, line in related.said_by(path)[:top]]
        says = [(other, related.words[other].names[name], line) for other, name, line in related.says(path)[:top]]
        return {"ready": ready, "rows": related.around(path, changed, top), "said": views.mentions(library, said), "says": views.mentions(library, says, path)}

    def ties(self, kind: str) -> dict:
        """グラフに足す、リンクのほかの線。"""
        _, library, related, _ = self._relations()
        if kind not in ("topic", "mention", "evidence", "tag"):
            raise WikiError(f"線の種類が違います: {kind}", state="errors")
        return {"version": library.version, "edges": related.edges(kind)}

    def care(self) -> dict:
        """見直しの要るページ。全ページを点検するので、別のスレッドで計算し、できるまでは、前の分を返す。"""
        library = self.now()
        with self._changed:
            failed = self._care is not None and "failed" in self._care[1] and time.monotonic() - self._cared > AGAIN
            if self._caring is None and (self._care is None or self._care[0] is not library or failed):
                self._caring = library
                threading.Thread(target=self._check, args=(library,), daemon=True).start()
            found, ready = self._care, self._caring is None
        return {"ready": ready, **(found[1] if found else {})}

    def _check(self, library: Library) -> None:
        try:
            found = self._checked.look(library)
        except WikiError as e:
            found = {"rows": [], "findings": [], "failed": str(e)}
        except Exception:  # noqa: BLE001
            _log()
            found = {"rows": [], "findings": [], "failed": "点検の途中で失敗しました"}
        with self._changed:
            self._care, self._cared, self._caring = (library, found), time.monotonic(), None


class Shelf:
    """この PC で閲覧できる wiki の全部。"""

    def __init__(self) -> None:
        self.moved = 0  # いつもの番地が使えず、別の番地で始めたなら、いつものポート
        self._wikis: dict[str, Wiki] = {}
        self._guard = threading.Lock()

    def wiki(self, id: str) -> Wiki:
        found = next((p for p in places() if p.id == id), None) if id not in self._wikis else self._wikis[id].place
        if found is None:
            raise views.NotFound(id)
        with self._guard:
            return self._wikis.setdefault(id, Wiki(found))

    def failing(self) -> bool:
        return any(w.failed or w.problem for w in list(self._wikis.values()))

    def start(self) -> dict:
        """画面が最初に読むもの。呼び名は、検索の書き方と同じものを使う。"""
        return {"wikis": [{"id": p.id, "key": wiki_key(p.url), "registered": p.registered} for p in places()], "user": setup.load_person().get("user") or "", "version": plugin_version(), "moved": self.moved,
                "states": query.STATES, "fields": query.FIELDS, "kinds": query.KINDS, "flags": query.FLAGS, "signs": query.SIGNS, "confidences": list(CONFIDENCES)}

    def answer(self, name: str, args: dict[str, list[str]]) -> object:
        if name == "start":
            return self.start()
        if name == "settings":
            return settings.look()
        id, _, verb = name.partition("/")
        wiki = self.wiki(id)

        def one(key: str) -> str:
            return (args.get(key) or [""])[0]

        def number(key: str, most: int) -> int:
            return min(int(one(key) or 0), most) if one(key).isdigit() else 0

        def commit(key: str) -> str:
            return one(key) if re.fullmatch(r"[0-9a-f]{40,64}", one(key)) else ""
        if verb == "state":
            return wiki.state()
        if verb == "wiki":
            return wiki.everything()
        if verb == "near":
            return wiki.near(one("path"))
        if verb == "ties":
            return wiki.ties(one("kind"))
        if verb == "care":
            return wiki.care()
        library = wiki.now()
        if verb == "page":
            return views.page(library, one("path"))
        if verb == "source":
            return views.source(library, one("path"))
        if verb == "find":
            return find.find(library, wiki.proofs, one("q"), one("sort"), one("as") == "text", number("from", 100_000), number("most", find.MOST_HITS))
        if verb == "match":
            return find.match(library, wiki.proofs, one("q"), one("as") == "text")
        if verb == "lines":
            return find.lines(library, one("path"), args.get("w") or [])
        if verb == "evidence":
            return views.evidence(library, args.get("path") or [])
        if verb == "changes":
            return views.changes(library, one("path"), number("limit", 2000) or 200, commit("at")) if commit("at") or not one("at") else []
        if verb == "diff":
            return history.diff(library.repo, commit("old"), commit("new"))
        raise views.NotFound(name)
