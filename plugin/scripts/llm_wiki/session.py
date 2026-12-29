"""どの wiki を、だれが、どの scope で使うかを決める。"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from . import custom, setup
from .common import COMMON, FORMAT, NOT_READ, WikiError, load_config, now, some_of
from .publish import EMPTY, NOT_FETCHED, OUTDATED, not_started, read_view, refresh, release, wiki_format
from .repo import Repo, Tree, Unreadable, is_page, wiki_key
from .search import Index


class Session:
    def __init__(self, start: Path | None = None, latest: bool = False, local: bool = False, url: str = "", asked: bool = True) -> None:
        """latest なら、いつも取り込み直してから始める。local なら、取り込みも送り直しもせず、手元の分だけを読む。url を渡すと、その wiki を使う。asked でなければ(AI が自分から使うなら)、使わないと決めたフォルダでは止まる。"""
        self.latest = latest
        self.local = local
        self.config = load_config()
        self.now: datetime = now()
        self.person = setup.load_person()
        start = start or Path.cwd()
        self.rule = setup.folder_rule(self.person, start)
        if self.rule.get("off") and not (asked or url):
            raise WikiError("この人は、このフォルダでは wiki を使わない設定にしている。何も言わずに元の作業を続ける。人に頼まれたのなら、同じコマンドに `--asked` を付ける", state="off")
        # フォルダに決めた wiki は、プロジェクトの設定より先に使う。別の wiki を使うなら、プロジェクトの scope と書き方は、その wiki のことではないので見ない
        chosen = url or self.rule.get("wiki") or ""
        try:
            _, self.project = setup.find_project(start)
        except WikiError:
            if not url:
                raise
            self.project = {}
        if chosen and wiki_key(chosen) != wiki_key(str(self.project.get("wiki") or "")):
            self.project = {}
        # 新しいページの書き方: フォルダ、プロジェクト、人の既定の順
        self.write = next((w for w in (self.rule.get("write"), self.project.get("write"), self.person.get("write")) if w), "auto")
        # どれも無ければ、登録した wiki の先頭(既定)
        url = chosen or self.project.get("wiki") or next(iter(self.person.get("wikis") or []), "")
        if not url:
            raise WikiError("この PC でも、このプロジェクトでも、まだ wiki を使う設定をしていない。人に頼まれていれば wiki-manage スキルで設定する。頼まれていなければ、何も言わずに元の作業を続ける", state="not_set_up")
        # このプロジェクトの scope。設定の無いプロジェクトでは None
        self.scope = setup.project_scope(self.project)
        mine = setup.registered(self.person, url)
        # 書けるのは、その人が自分で登録した wiki だけ。見知らぬリポジトリの設定が指す先へは送らない
        self.registered = mine is not None
        self.url = mine or setup.foreign_url(url)
        self.repo = Repo(self.url)
        self.notes: list[str] = []
        self.picked = ""  # 人が指した wiki と、頼まれた印(審査する AI に渡すコマンドにも付ける)
        self.absent: list[str] = []  # 索引を作るときに、中身を取り寄せられなかったページ
        self._tree: Tree | None = None
        self._hidden: list[str] = []
        self._unsure = ""  # この wiki だけの設定か決まりを、確かめられなかった理由
        self._rules = self._words = ""  # この wiki だけの決まりと、認めてもらう文章の全部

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
            self.reload()
        return self._tree

    def reload(self) -> None:
        """読む位置を取り直す(手元の書き込みを取り消した後など)。"""
        self._tree, self._hidden = read_view(self.repo)
        try:
            self.config, self._unsure = custom.config_in(self._tree, self.config), ""
            self._rules = custom.rules_in(self._tree)
            self._words = custom.words_of(self._rules, self.config)
            if not custom.accepted(self.person, self.url, self._words):  # 見出しも、AI が読む文章になる
                self.config = {**self.config, "unseen": [*custom.own_types(self.config)]}
        except Unreadable as e:  # 読むのは、プラグインの設定で続ける。書くのは止める
            self._unsure = str(e)

    def kinds(self) -> list[str]:
        """ページの種類の選び方と、必ず書く見出し(決まりと、審査する AI への依頼に並べる行)。"""
        return ["- type(上から見て、最初に当てはまったものを選ぶ)と、本文に必ず書く見出し:",
                *(f"  - `{k}`: {v['about']}。見出しは {' '.join(f'`## {h}`' for h in v['headings']) or '自由'}" for k, v in self.config["types"].items())]

    def own_rules(self) -> list[str]:
        """この wiki だけの決まり(決まりの本文の後ろに並べる行)。この人が中身を見て認めた版だけを出す。"""
        self.open()
        if not self._rules:
            return []
        if not custom.accepted(self.person, self.url, self._words):
            return ["注意: この wiki だけの決まりが、新しくなったか、まだこの人に見せていないので、ここには出していない。人に「wiki の決まりを確かめて」と頼んでもらう", ""]
        return ["# この wiki だけの決まり", "", "この wiki の管理者が書き、この PC の人が中身を認めたもの。上の決まりと食い違うときは、こちらに従う(載せてはいけないもの・根拠の要る条件は、ゆるめられない)。", "", self._rules, ""]

    @property
    def hidden(self) -> list[str]:
        """まだ公開していない書き込みにあるのに、読む位置に重ねられなかったファイル(根拠も)。"""
        self.open()
        return self._hidden

    @property
    def hidden_pages(self) -> list[str]:
        return [p for p in self.hidden if is_page(p)]

    def index(self) -> Index:
        index = Index(self.repo, self.open(), self.config)
        self.absent = index.absent
        return index

    def heading(self) -> str:
        """読んだ結果の先頭に付ける注意。1 回しか出ない知らせ(notes)と、読むたびに変わりうる注意(unread)は、出すときに別に付ける。"""
        tree = self.open()
        lines = [] if self.registered else [f"注意: この人が登録していない wiki({wiki_key(self.url)})を、プロジェクトの設定に従って読んでいる。書くことはできない"]
        missing = self._missing()
        if missing:
            lines.append(f"注意: {NOT_FETCHED}" if missing == NOT_FETCHED else "注意: wiki がまだ空。使い始めるときは、人が wiki-manage スキルで最初の中身を作る")
        if self._outdated():
            lines.append(f"注意: {OUTDATED}")
        return "\n".join(lines)

    def unread(self) -> list[str]:
        """読めなかったページの注意。"""
        lines = []
        if self.absent:
            lines.append(f"注意: {len(self.absent)} ページの{NOT_READ}ので、下の答えには入っていない({some_of(self.absent)})。つながるときに、もう一度行う")
        if self.hidden_pages:
            lines.append(f"注意: まだ公開していない書き込みを、今のページに重ねられない({NOT_READ})。次のページは、その書き込みの前の形か、無いように見える: {some_of(self.hidden_pages)}。つながるときに、もう一度行う")
        return lines

    def _outdated(self) -> bool:
        """ページの形が、この版より新しいか。確かめられないだけなら止めない(公開の直前に、もう一度確かめる)。"""
        try:
            return wiki_format(self.open()) > FORMAT
        except Unreadable:
            return False

    def _missing(self) -> str:
        """まだ使い始めていなければ(手元に、出していない書き込みが残っていても)、その知らせ。読めなかっただけかもしれないときは、空だと言わない。"""
        tree = self.open()
        tip = tree.commit and self.repo.tip()
        if not tip:
            return NOT_FETCHED if self.repo.unsure() else EMPTY
        return EMPTY if not_started(tree if tree.commit == tip else Tree(self.repo, tip)) else ""

    def require_readable(self, published: bool = False) -> None:
        """まだ何も取り込めていなければ、「無い」「0 件」と答えずに止まる。

        先端の印だけが壊れていて、前に重ねた分を読めるなら、それで答える。published は、公開済みの分だけを見るコマンド。
        """
        layered = self.open().commit and not self.repo.state().get("empty")  # 空だと思っていた wiki に重ねた分しか無ければ、その後で、ほかの人が書いたかもしれない
        if (published or not layered) and self._missing() == NOT_FETCHED:
            raise WikiError(NOT_FETCHED, state="git_error")

    # -- 書く

    def require_writable(self) -> None:
        if not self.registered or not self.user:
            raise WikiError(f"この人は、まだ {wiki_key(self.url)} に書く設定をしていない。人に頼まれて書いているなら、wiki-manage スキルを案内する。頼まれていなければ、何も言わずに元の作業を続ける", state="not_set_up")
        missing = self._missing()
        if missing:
            raise WikiError(missing, state="git_error" if missing == NOT_FETCHED else "not_set_up")
        if self._outdated():
            raise WikiError(OUTDATED, state="outdated")
        if self._unsure:
            raise WikiError(self._unsure, state="git_error")
        custom.require_accepted(self.person, self.url, self._words)

    def writable_scopes(self) -> list[str]:
        return [COMMON, *([self.scope] if self.scope and self.scope != COMMON else [])]
