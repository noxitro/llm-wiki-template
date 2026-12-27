"""どの wiki を、だれが、どの scope で使うかを決める。"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from . import setup
from .common import COMMON, FORMAT, WikiError, load_config, now
from .publish import EMPTY, NOT_FETCHED, OUTDATED, not_started, refresh, release, wiki_format
from .repo import Repo, Tree, wiki_key
from .search import Index


class Session:
    def __init__(self, start: Path | None = None, latest: bool = False, local: bool = False, url: str = "") -> None:
        """latest なら、いつも取り込み直してから始める。local なら、取り込みも送り直しもせず、手元の分だけを読む。url を渡すと、プロジェクトの設定を見ずに、その wiki を使う。"""
        self.latest = latest
        self.local = local
        self.config = load_config()
        self.now: datetime = now()
        self.person = setup.load_person()
        _, self.project = (None, {}) if url else setup.find_project(start or Path.cwd())
        # プロジェクトの設定が無ければ、登録した wiki の先頭(既定)
        url = url or self.project.get("wiki") or next(iter(self.person.get("wikis") or []), "")
        if not url:
            raise WikiError("この PC でも、このプロジェクトでも、まだ wiki を使う設定をしていない。人に頼まれていれば wiki-setup スキルで設定する。頼まれていなければ、何も言わずに元の作業を続ける", state="not_set_up")
        # このプロジェクトの scope。設定の無いプロジェクトでは None
        self.scope = setup.project_scope(self.project)
        mine = setup.registered(self.person, url)
        # 書けるのは、その人が自分で登録した wiki だけ。見知らぬリポジトリの設定が指す先へは送らない
        self.registered = mine is not None
        self.url = mine or setup.foreign_url(url)
        self.repo = Repo(self.url)
        self.notes: list[str] = []
        self._tree: Tree | None = None

    @property
    def user(self) -> str:
        return str(self.person.get("user") or "")

    @property
    def manual(self) -> bool:
        return self.person.get("submit") == "manual"

    # -- 読む

    def open(self) -> Tree:
        """最新を取り込んで、読む位置の木を返す。"""
        if self._tree is None:
            if self.local:
                self.repo.ensure_clone()
                if not self.repo.tip() and self.repo.unsure():  # 写しが壊れている。ほかの書き込みは出さずに、作り直すだけ
                    self.notes += refresh(self.repo, self.config, self.now, send=False)
            else:
                if self.registered and not self.manual:
                    release(self.repo)
                self.notes += refresh(self.repo, self.config, self.now, send=self.registered, latest=self.latest)
            self._tree = Tree(self.repo, self.repo.view())
        return self._tree

    def reload(self) -> None:
        """手元の書き込みを取り消した後に、読む位置を取り直す。"""
        self._tree = Tree(self.repo, self.repo.view())

    def index(self) -> Index:
        return Index(self.repo, self.open(), self.config)

    def heading(self) -> str:
        """読んだ結果の先頭に付ける注意。1 回しか出ない知らせ(notes)は、出すときに別に付ける。"""
        tree = self.open()
        lines = [] if self.registered else [f"注意: この人が登録していない wiki({wiki_key(self.url)})を、プロジェクトの設定に従って読んでいる。書くことはできない"]
        missing = self._missing()
        if missing:
            lines.append(f"注意: {NOT_FETCHED}" if missing == NOT_FETCHED else "注意: wiki がまだ空。使い始めるときは、人が wiki-setup スキルで最初の中身を作る")
        if wiki_format(tree) > FORMAT:
            lines.append(f"注意: {OUTDATED}")
        return "\n".join(lines)

    def _missing(self) -> str:
        """まだ使い始めていなければ(手元に、出していない書き込みが残っていても)、その知らせ。読めなかっただけかもしれないときは、空だと言わない。"""
        tree = self.open()
        tip = tree.commit and self.repo.tip()
        if not tip:
            return NOT_FETCHED if self.repo.unsure() else EMPTY
        return EMPTY if not_started(tree if tree.commit == tip else Tree(self.repo, tip)) else ""

    # -- 書く

    def require_writable(self) -> None:
        if not self.registered or not self.user:
            raise WikiError(f"この人は、まだ {wiki_key(self.url)} に書く設定をしていない。人に頼まれて書いているなら、wiki-setup スキルを案内する。頼まれていなければ、何も言わずに元の作業を続ける", state="not_set_up")
        tree = self.open()
        missing = self._missing()
        if missing:
            raise WikiError(missing, state="git_error" if missing == NOT_FETCHED else "not_set_up")
        if wiki_format(tree) > FORMAT:
            raise WikiError(OUTDATED, state="outdated")

    def writable_scopes(self) -> list[str]:
        return [COMMON, *([self.scope] if self.scope and self.scope != COMMON else [])]
