"""どの wiki を、だれが、どの scope で使うかを決める。"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from . import setup
from .common import COMMON, FORMAT, WikiError, load_config, now
from .publish import OUTDATED, refresh, release, wiki_format
from .repo import Repo, Tree, check_url, wiki_key
from .search import Index


class Session:
    def __init__(self, start: Path | None = None, latest: bool = False, local: bool = False) -> None:
        """latest なら、いつも取り込み直してから始める。local なら、取り込みも送り直しもせず、手元の分だけを読む。"""
        self.latest = latest
        self.local = local
        self.config = load_config()
        self.now: datetime = now()
        self.person = setup.load_person()
        self.project_dir, self.project = setup.find_project(start or Path.cwd())
        wikis = [u for u in self.person.get("wikis") or [] if isinstance(u, str)]
        url = self.project.get("wiki") or (wikis[0] if wikis else "")
        if not url:
            raise WikiError("この PC でも、このプロジェクトでも、まだ wiki を使う設定をしていない。人に頼まれていれば wiki-setup スキルで設定する。頼まれていなければ、何も言わずに元の作業を続ける", state="not_set_up")
        mine = setup.registered(self.person, url)
        # 書けるのは、その人が自分で登録した wiki だけ。見知らぬリポジトリの設定が指す先へは送らない
        self.registered = mine is not None
        self.url = mine or check_url(url)
        self.repo = Repo(self.url)
        self.notes: list[str] = []
        self._tree: Tree | None = None

    @property
    def user(self) -> str:
        return str(self.person.get("user") or "")

    @property
    def scope(self) -> str | None:
        """このプロジェクトの scope。人が登録していない wiki や、設定の無いプロジェクトでは None。"""
        return setup.project_scope(self.project)

    @property
    def manual(self) -> bool:
        return self.person.get("submit") == "manual"

    # -- 読む

    def open(self) -> Tree:
        """最新を取り込んで、読む位置の木を返す。"""
        if self._tree is None:
            if self.local:
                self.repo.ensure_clone()
            else:
                if self.registered and not self.manual:
                    release(self.repo)
                self.notes += refresh(self.repo, self.config, self.now, self.latest)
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
        if self.repo.tip() is None:
            lines.append("注意: wiki のリポジトリがまだ空。使い始めるときは、人が wiki-setup スキルで最初の中身を作る")
        if wiki_format(tree) > FORMAT:
            lines.append(f"注意: {OUTDATED}")
        return "\n".join(lines)

    # -- 書く

    def require_writable(self) -> None:
        if not self.registered or not self.user:
            raise WikiError(f"この人は、まだ {wiki_key(self.url)} に書く設定をしていない。人に頼まれて書いているなら、wiki-setup スキルを案内する。頼まれていなければ、何も言わずに元の作業を続ける", state="not_set_up")
        tree = self.open()
        if self.repo.tip() is None:
            raise WikiError("wiki のリポジトリがまだ空。wiki-setup スキルで最初の中身を作る", state="not_set_up")
        if wiki_format(tree) > FORMAT:
            raise WikiError(OUTDATED, state="outdated")

    def writable_scopes(self) -> list[str]:
        return [COMMON, *([self.scope] if self.scope and self.scope != COMMON else [])]
