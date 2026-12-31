"""その wiki だけの決まり(`rules` ブランチ): 取り寄せる・読む・見せる範囲・書き換える。"""
from __future__ import annotations

import json
import re
import threading
import time
import unittest
from unittest import mock

from helpers import NOW, WikiTest, evidence, git, page, section, swapped
from llm_wiki import common, custom, manage
from llm_wiki.browse import wikis
from llm_wiki.output import FENCE_NOTE, POLICY_NOTE
from llm_wiki.repo import RULES, GitError, Repo

CONFIG = common.WIKI_CONFIG
SELF = json.dumps({"confirm_by": "self"})
HEADING = "# この wiki の方針"
BY_SELF, BY_OTHER = "書いた本人でもよい", "書いた人とは別の人の AI が"


class _Rules(WikiTest):
    def setUp(self) -> None:
        super().setUp()
        custom._known.clear()
        self.a = self.world.pc("alice")

    def blob(self, path: str) -> str:
        return git("rev-parse", f"rules:{path}", cwd=self.world.remote)

    def drop(self) -> None:
        git("update-ref", "-d", "refs/heads/rules", cwd=self.world.remote)

    def file(self, text: str) -> str:
        path = self.world.dir / "own.txt"
        path.write_text(text, encoding="utf-8")
        return str(path)

    def refuse(self, name: str = "refs/heads/rules") -> None:
        """サーバーが、このブランチだけを受け取らない(保護したブランチの代わり)。フックは、PC の git の設定しだいで動かないので使わない。もうあるブランチには使えない(先端も隠れて、先を越されたのと同じ返事になる)。"""
        git("config", "receive.hideRefs", name, cwd=self.world.remote)


class FetchTest(_Rules):
    """リモートの先端に追いつく。「無い」と「取り寄せられない」を取り違えない。"""

    def no_fetch(self):
        """`rules` を取り寄せるときだけ失敗する。"""
        real = Repo.git

        def git_(repo: Repo, *args: str, **kwargs):
            if "fetch" in args and "refs/heads/rules" in args:
                raise GitError(args, 128, "fatal: 取り寄せられない")
            return real(repo, *args, **kwargs)
        return mock.patch.object(Repo, "git", git_)

    def assertStopped(self) -> None:
        """読むのは、プラグインの値で続ける。書くのは止める。"""
        shown = self.a.wiki("list")
        self.assertIn("確定の条件と方針を確かめられない", shown)
        self.assertIn("0 ページ", shown)
        self.assertState(self.a.wiki("guide", "ingest"), "git_error")
        self.assertState(self.a.save(evidence(), page()), "git_error")

    def test_a_wiki_without_the_branch_uses_the_plugin(self) -> None:
        self.assertIn(BY_OTHER, self.a.guide("ingest"))
        self.assertEqual(self.a.repo.state()["rules"], "")
        self.a.write(evidence(), page())

    def test_the_first_copy_has_them(self) -> None:
        tip = self.world.rules({CONFIG: SELF})
        self.a.fetch_interval = 60  # 作った直後は、取り込んだばかりとして扱う
        self.assertIn(BY_SELF, self.a.guide("ingest"))
        self.assertEqual(self.a.repo._at(RULES), tip)

    def test_changes_are_followed(self) -> None:
        self.a.wiki("list")
        self.world.rules({CONFIG: SELF})
        self.assertIn(BY_SELF, self.a.guide("ingest"))
        self.world.rules({CONFIG: "{}"})
        self.assertIn(BY_OTHER, self.a.guide("ingest"))
        self.world.rules({CONFIG: SELF}, afresh=True)  # つながらない履歴に書き直された
        self.assertEqual(git("rev-list", "--count", "rules", cwd=self.world.remote), "1")
        self.assertIn(BY_SELF, self.a.guide("ingest"))
        self.drop()
        self.assertIn(BY_OTHER, self.a.guide("ingest"))
        self.assertEqual(self.a.repo._at(RULES), "")

    def test_a_branch_that_cannot_be_fetched_is_not_missing(self) -> None:
        self.world.rules({CONFIG: SELF})
        with self.no_fetch():
            self.assertStopped()  # 写しを新しく作るとき
        self.a.repo.update_state(retry_after=0)  # 取り込めなかった後は、少しの間、取り込みを休む
        self.assertIn(BY_SELF, self.a.guide("ingest"))
        self.world.rules({CONFIG: "{}"})
        with self.no_fetch():
            self.assertStopped()  # 後から変わったとき。古い条件で書かない
        self.a.repo.update_state(retry_after=0)
        self.assertIn(BY_OTHER, self.a.guide("ingest"))
        self.a.write(evidence(), page())

    def test_contents_that_cannot_be_fetched_are_not_missing(self) -> None:
        self.world.rules({CONFIG: SELF, "rules/common.md": "- 書かない: 見積もり"})
        for name in (CONFIG, "rules/common.md"):
            with self.subTest(name), self.world.out_of_reach(self.blob(name)):
                custom._known.clear()
                self.assertStopped()
                self.assertIn("rules ブランチ", self.a.wiki("lint"))
        self.assertIn(BY_SELF, self.a.guide("ingest"))

    def test_without_the_net_the_last_ones_are_used(self) -> None:
        self.world.rules({CONFIG: SELF, "rules/common.md": "- 書かない: 見積もり"})
        self.a.repo.ensure_clone()  # 中身は、まだ 1 回も読んでいない
        self.world.remote.rename(self.world.dir / "gone")
        got = self.a.guide("ingest")
        self.assertIn(BY_SELF, got)
        self.assertIn("見積もり", got)
        self.assertState(self.a.approve(self.a.save(evidence(), page())), "pending")

    def test_a_broken_mark_is_written_again(self) -> None:
        self.world.rules({CONFIG: SELF})
        self.a.wiki("list")
        (self.a.repo.git_dir / RULES).write_bytes(b"")
        self.assertIn(BY_SELF, self.a.guide("ingest"))

    def test_a_broken_tip_is_fetched_again(self) -> None:
        """電源断で、先端のコミットが空か、壊れた中身で残っても、待たせたままにしない。"""
        for left in (b"", b"garbage"):
            for moved in (False, True):
                with self.subTest(left=left, moved=moved):
                    tip = self.world.rules({CONFIG: SELF, "rules/common.md": f"- {left!r} {moved}"})
                    self.assertIn(BY_SELF, self.a.guide("ingest"))
                    loose = self.a.repo._loose(tip)
                    loose.chmod(0o644)
                    loose.write_bytes(left)
                    if moved:
                        self.world.rules({"rules/common.md": "- 先へ進んだ"})
                    custom._known.clear()
                    self.assertIn(BY_SELF, self.a.guide("ingest"))
                    self.assertEqual(self.a.repo._at(RULES), git("rev-parse", "rules", cwd=self.world.remote))

    def test_the_other_session_waits_for_the_fetch(self) -> None:
        """別のセッションが取り寄せている間に読んでも、「確かめられない」と答えない。"""
        self.a.wiki("list")
        tip, real, seen = self.world.rules({CONFIG: SELF}), Repo.git, []

        def look() -> None:
            try:
                seen.append(Repo(self.world.url).rules_tip())
            except common.WikiError as e:
                seen.append(str(e))
        other = threading.Thread(target=look)

        def slow(repo: Repo, *args: str, **kwargs):
            if "fetch" in args and "refs/heads/rules" in args:
                other.start()
                time.sleep(1)
            return real(repo, *args, **kwargs)
        with swapped(LLM_WIKI_HOME=str(self.a.home)):
            with mock.patch.object(Repo, "git", slow):
                self.a.wiki("list")
            other.join(30)
        self.assertEqual(seen, [tip])

    def test_what_waited_is_sent_with_the_condition(self) -> None:
        """つながらない間に確かめた記録も、出すときの条件で数える。"""
        self.world.rules({CONFIG: SELF})
        self.a.work = "one"
        self.a.write(evidence(), page())
        self.a.now, self.a.work = "2026-12-24T10:00:00Z", "two"
        base = self.a.base("common/build/foo")
        away = self.world.dir / "gone"
        self.world.remote.rename(away)
        self.assertState(self.a.verify("common/build/foo", base=base), "pending")
        away.rename(self.world.remote)
        self.a.repo.update_state(retry_after=0)
        self.a.now = "2026-12-24T11:00:00Z"
        self.a.wiki("search", "x")
        self.assertEqual(self.a.outbox(), [])
        self.assertIn('status: "stable"', self.world.read("common/build/foo"))

    def test_waiting_pages_follow_the_condition(self) -> None:
        """まだ公開していない書き込みを重ねたページの状態も、条件が変わったら変わる。"""
        self.world.rules({CONFIG: SELF})
        a = self.world.pc("carol", submit="manual")
        a.work = "one"
        a.approve(a.save(evidence(), page()))
        a.now, a.work = "2026-12-24T10:00:00Z", "two"
        a.verify("common/build/foo")
        self.assertIn("確定", a.wiki("list"))
        self.world.rules({CONFIG: "{}"})
        self.assertNotIn("確定", a.wiki("list"))


class BrowseTest(_Rules):
    """ブラウザで読む画面も、同じ条件で、ページの状態を決める。"""

    def state(self) -> str:
        self.wiki._read()
        self.wiki._fetch()
        self.wiki._read()
        return {r["path"]: r["state"] for r in self.wiki.library.rows}["common/build/foo"]

    def test_the_condition_reaches_the_screen(self) -> None:
        self.world.rules({CONFIG: SELF})
        self.a.work = "one"
        self.a.write(evidence(), page())
        self.a.now, self.a.work = "2026-12-24T10:00:00Z", "two"
        self.a.verify("common/build/foo")
        env = swapped(LLM_WIKI_HOME=str(self.a.home), LLM_WIKI_NOW=NOW)
        env.__enter__()
        self.addCleanup(env.__exit__, None, None, None)
        config = mock.patch("llm_wiki.session.load_config", return_value=self.config)
        config.start()
        self.addCleanup(config.stop)
        self.wiki = wikis.Wiki(wikis.places()[0])
        self.addCleanup(setattr, self.wiki, "_seen", -1e9)  # 裏のスレッドを休ませる
        self.assertEqual(self.state(), "stable")
        before = self.wiki.library.version
        self.drop()
        self.assertEqual(self.state(), "draft")
        self.assertNotEqual(self.wiki.library.version, before)
        self.world.rules({CONFIG: SELF})
        self.assertEqual(self.state(), "stable")


class BranchTest(_Rules):
    """`rules` ブランチがあっても、ページのブランチの見分けが壊れない。"""

    started = False

    def test_only_the_rules_are_there(self) -> None:
        """ページのブランチがまだ無ければ、空の wiki。最初の中身を入れられる。もう決めてある条件は、変えない。"""
        there = '{"confirm_by": "other", "min_verifications": 3}'
        self.world.rules({CONFIG: there})
        with swapped(LLM_WIKI_HOME=str(self.a.home)):
            self.assertEqual(manage.reach(self.world.url), (True, ""))
        for _ in range(2):
            got = self.a.wiki("search", "x")
            self.assertIn("wiki がまだ空", got)
        got = self.assertState(self.a.admin("init-wiki", "--confirm-by", "self", "--yes"), "conflict")
        self.assertIn("公開した", got)
        self.assertIn("もう決めてある(今は「別の人が確かめたとき」、3 人)ので、変えていない", got)
        self.assertIn("wiki/index.md", self.world.files())
        self.assertEqual(self.world.rule(CONFIG), there)

    def test_the_policy_alone_does_not_decide_the_condition(self) -> None:
        self.world.rules({"rules/common.md": "- 先に書いた方針。"})
        self.assertIn("公開した", self.a.admin("init-wiki", "--confirm-by", "self", "--yes"))
        self.assertEqual((json.loads(self.world.rule(CONFIG)), self.world.rule("rules/common.md")), ({"confirm_by": "self"}, "- 先に書いた方針。"))

    def test_two_start_at_the_same_time(self) -> None:
        """公開する前に、ほかの人が先に始めて条件を決めていれば、知らせて、変えない。"""
        real, b = manage.publish_own, self.world.pc("bob")

        def late(*args, **kwargs):
            manage.publish_own = real
            b.admin("init-wiki", "--confirm-by", "other", "--yes")
            return real(*args, **kwargs)
        with mock.patch.object(manage, "publish_own", late):
            got = self.assertState(self.a.admin("init-wiki", "--confirm-by", "self", "--yes"), "conflict")
        self.assertIn("もう決めてある(今は「別の人が確かめたとき」、1 人)", got)
        self.assertEqual(json.loads(self.world.rule(CONFIG)), {"confirm_by": "other"})

    def test_the_condition_comes_just_before_ours(self) -> None:
        real = Repo.push

        def late(repo: Repo, commit: str, rules: bool = False):
            if rules and not self.world.rule(CONFIG):
                self.world.rules({CONFIG: '{"confirm_by": "other"}'})
            return real(repo, commit, rules)
        with mock.patch.object(Repo, "push", late):
            self.assertIn("もう決めてある", self.assertState(self.a.admin("init-wiki", "--confirm-by", "self", "--yes"), "conflict"))
        self.assertEqual(json.loads(self.world.rule(CONFIG)), {"confirm_by": "other"})

    def test_the_rules_are_never_the_pages(self) -> None:
        self.world.rules({CONFIG: "{}"})
        git("symbolic-ref", "HEAD", "refs/heads/rules", cwd=self.world.remote)
        for args in (("init-wiki",), ("init-wiki", "--confirm-by", "self", "--yes")):
            self.assertIn("既定ブランチが、決まりを置く `rules`", self.a.admin(*args))
        self.assertEqual(git("ls-tree", "-r", "--name-only", "rules", cwd=self.world.remote), CONFIG)
        # 使い始めた後で、既定が替わったとき
        git("symbolic-ref", "HEAD", "refs/heads/main", cwd=self.world.remote)
        self.world.start()
        b = self.world.pc("bob")
        b.write(evidence(), page())
        self.world.rules({CONFIG: "{}"})
        git("symbolic-ref", "HEAD", "refs/heads/rules", cwd=self.world.remote)
        got = b.wiki("list")
        self.assertIn("既定ブランチが、決まりを置く `rules`", got)
        self.assertIn("common/build/foo", got)
        self.assertEqual(b.repo.branch, "main")

    def test_the_pages_are_published_first(self) -> None:
        pushed, real = [], Repo.push
        with mock.patch.object(Repo, "push", lambda repo, commit, rules=False: pushed.append(rules) or real(repo, commit, rules)):
            self.assertIn("別の作業で確かめたとき", self.a.admin("init-wiki"))
            self.assertState(self.a.admin("init-wiki", "--yes"), "errors")
            self.assertEqual(pushed, [], "条件を選ぶまで、何も公開しない")
            self.assertIn("公開した", self.a.admin("init-wiki", "--confirm-by", "other", "--yes"))
        self.assertEqual(pushed, [False, True])
        self.assertEqual(json.loads(self.world.rule(CONFIG)), {"confirm_by": "other"})
        self.assertEqual(git("merge-base", "main", "rules", cwd=self.world.remote, check=False), "", "ページとはつながらない履歴")
        self.assertNotIn(CONFIG, self.world.files())

    def test_the_first_contents_fail_halfway(self) -> None:
        """ページだけを公開できて止まったら、もう一度動かすと、条件が入る。"""
        self.refuse()
        got = self.a.admin("init-wiki", "--confirm-by", "self", "--yes")
        self.assertRegex(self.assertState(got, "git_error"), r"(?s)公開した.*確定の条件は書けなかったので、もう一度選ぶ")
        self.assertIn("wiki/index.md", self.world.files())
        self.refuse("refs/none")
        self.assertIn("確定の条件を変えた", self.a.admin("init-wiki", "--confirm-by", "self", "--yes"))
        # もう入っていれば、変えない。選んだものと同じなら、できたのと同じ
        self.assertIn("「書いたときとは別の作業で確かめたとき」", self.assertState(self.a.admin("init-wiki", "--confirm-by", "other", "--yes"), "conflict"))
        self.assertState(self.a.admin("init-wiki", "--confirm-by", "self", "--yes"), "")
        self.assertEqual(json.loads(self.world.rule(CONFIG)), {"confirm_by": "self"})

    def test_the_rules_are_not_made_before_the_pages(self) -> None:
        for command in ("wiki-config", "wiki-rules"):
            self.assertState(self.a.admin(command, "--file", self.file("{}"), "--yes"), "not_set_up")
        self.assertEqual(git("for-each-ref", cwd=self.world.remote), "")


class PolicyTest(_Rules):
    """書くこと・書かないことの方針を、どこに出すか。"""

    def test_nothing_is_said_when_there_is_none(self) -> None:
        """置かないのが普通の使い方。催促も、見出しも出さない。今までどおりの条件で書ける。"""
        reply = self.assertState(self.a.save(evidence(), page()), "review")
        texts = [self.a.guide(name) for name in ("query", "ingest", "maintain", "review")] + [self.a.wiki("packet", reply.id), self.a.wiki("status"), self.a.wiki("lint")]
        for rules in ({}, {CONFIG: SELF}, {"rules/common.md": "\n"}):
            if rules:
                self.world.rules(rules)
                texts += [self.a.guide("ingest"), self.a.guide("review"), self.a.wiki("packet", reply.id), self.a.wiki("status"), self.a.wiki("lint")]
        for text in texts:
            self.assertNotIn(HEADING, text)
        self.assertNotRegex("".join(texts[-2:]), "方針|rules")
        self.assertIn("エラー 0 件 / 警告 0 件", texts[-1])
        self.assertState(self.a.approve(reply), "published")

    def test_each_scope_is_shown_where_it_can_be_written(self) -> None:
        self.world.rules({"rules/common.md": "- 共通の方針。", "rules/render.md": "- 描画の方針。", "rules/net.md": "- 通信の方針。"})
        for name, there in (("query", ""), ("delegate", "共通 描画"), ("ingest", "共通 描画"), ("review", "共通 描画"), ("maintain", "共通 描画 通信")):
            text = self.a.guide(name)
            with self.subTest(name):
                self.assertEqual(HEADING in text, bool(there))
                for word in ("共通", "描画", "通信"):
                    self.assertEqual(f"- {word}の方針。" in text, word in there, word)
        plain = self.world.pc("bob", scope=None)
        self.assertNotIn("描画の方針", plain.guide("ingest"))

    def test_the_packet_has_the_policy_of_the_page(self) -> None:
        self.world.rules({"rules/common.md": "- 共通の方針。", "rules/render.md": "- 描画の方針。", "rules/net.md": "- 通信の方針。"})
        reply = self.assertState(self.a.save(evidence(), page()), "review")
        got = self.whole(reply.id)
        self.assertIn("- 共通の方針。", got)
        self.assertIn("- 描画の方針。", got)
        self.assertNotIn("- 通信の方針。", got)
        # 見直しでは、このプロジェクトのほかの scope にも置ける
        reply = self.assertState(self.a.save(evidence("n"), page("net/foo", title="別の話", keywords="zzz", body="**要点**: 別。[^n]"), maintain=True), "review")
        self.assertIn("- 通信の方針。", self.whole(reply.id))

    def whole(self, draft: str) -> str:
        text = self.a.wiki("packet", draft)
        part = 2
        while f"[{part - 1}/" in text and f"--part {part}" in text:
            text += self.a.wiki("packet", draft, "--part", str(part))
            part += 1
        return text

    def test_the_rest_of_a_policy_is_not_called_reading(self) -> None:
        """方針が部の切れ目にかかっても、続きに「従わない」とだけ書かない。"""
        line, names, cut = "- 書かない: 見積もりと、まだ決まっていない予定。\n", ("ingest", "maintain", "review"), set()
        for size in (3900, 3500):  # 決まりの文章の長さによっては、切れ目が、2 つの方針のちょうど間に来る。長さを変えれば、どちらかでは、方針の途中に来る
            self.world.rules({f"rules/{name}.md": line * (size // len(line)) for name in ("common", "render")})
            for name in names:
                with self.subTest(name, size=size):
                    text = self.a.guide(name)
                    self.assertEqual(text.count(line), size // len(line) * 2)
                    self.assertNotRegex(text, rf"{FENCE_NOTE[-20:]}\n\n<<<資料 [0-9a-f]+: この wiki の方針")
                    if re.search(r"\(続き\)\n- 書かない", text):
                        self.assertIn(POLICY_NOTE, text)
                        cut.add(name)
        self.assertEqual(cut, {*names})

    def test_a_policy_with_strange_letters_is_not_shown(self) -> None:
        self.world.rules({"rules/common.md": "- 見えない\u202e文字", "rules/render.md": "x" * (custom.MAX_POLICY + 1)})
        got = self.a.guide("ingest")
        self.assertNotIn("\u202e", got)
        self.assertNotIn("x" * 100, got)
        self.assertIn("rules/common.md は、使えない所があるので出していない", got)
        self.assertIn("長すぎる", got)
        lint = self.a.wiki("lint")
        self.assertRegex(lint, r"ERROR +rules ブランチの rules/common\.md")
        self.assertRegex(lint, r"ERROR +rules ブランチの rules/render\.md")


class PlaceTest(_Rules):
    def test_files_in_main_are_not_used(self) -> None:
        self.world.seed({CONFIG: SELF, "rules/common.md": "- main の方針。"})
        got = self.a.guide("ingest")
        self.assertIn(BY_OTHER, got)
        self.assertNotIn("main の方針", got)
        lint = self.a.wiki("lint")
        for name in (CONFIG, "rules/common"):
            self.assertRegex(lint, rf"WARN +{name}.*使っていない.*`rules` ブランチに置く")

    def test_what_does_not_belong_is_named(self) -> None:
        self.world.rules({CONFIG: '{"valid_days": 30}', "rules/none.md": "- x", "README.md": "x", "rules/Bad Name.md": "x"})
        lint = self.a.wiki("lint")
        self.assertRegex(lint, r"ERROR +rules ブランチの wiki\.config\.json.*`valid_days` は、wiki ごとには変えられない")
        self.assertIn("scope「none」が無い", lint)
        for name in ("README.md", "rules/Bad Name.md"):
            self.assertIn(f"rules ブランチの {name}", lint)
        self.assertIn(BY_OTHER, self.a.guide("ingest"))
        self.a.write(evidence(), page())  # 使えない値は、使わないだけ

    def test_only_the_condition_can_differ(self) -> None:
        base = common.load_config()
        self.assertEqual(custom.overlay(base, SELF), ({**base, "confirm_by": "self"}, []))
        for bad in ('{"valid_days": 30}', '{"types": {}}', '{"min_verifications": 0}', '{"min_verifications": true}', '{"confirm_by": "me"}', "[]", "{", "x" * 5000):
            with self.subTest(bad[:20]):
                got, wrong = custom.overlay(base, bad)
                self.assertEqual((got, bool(wrong)), (base, True))
        self.assertEqual(custom.config_in(custom.NONE, {**base, "confirm_by": "self"})["confirm_by"], base["confirm_by"], "前に当てた条件を残さない")


class ChangeTest(_Rules):
    """管理者が書き換える。"""

    def test_the_command_shows_first(self) -> None:
        path = self.file(SELF)
        self.assertIn("プラグインの既定のまま", self.a.admin("wiki-config"))
        self.assertIn("まだ何も変えていない", self.a.admin("wiki-config", "--file", path))
        self.assertIsNone(self.world.rule(CONFIG))
        before = self.world.commits()
        self.assertIn("確定の条件を変えた", self.a.admin("wiki-config", "--file", path, "--yes"))
        self.assertIn("今の中身と同じ", self.a.admin("wiki-config", "--file", path, "--yes"))
        self.assertIn("confirm_by: self", self.a.admin("wiki-config"))
        self.assertEqual((self.world.commits(), git("rev-list", "--count", "rules", cwd=self.world.remote)), (before, "1"))
        self.assertEqual(self.a.outbox(), [])

    def test_a_policy_for_each_scope(self) -> None:
        self.assertIn("まだ何も変えていない", self.a.admin("wiki-rules", "--file", self.file("- 共通。")))
        self.a.admin("wiki-rules", "--file", self.file("- 共通。"), "--yes")
        self.a.admin("wiki-rules", "--scope", "render", "--file", self.file("- 描画。"), "--yes")
        self.assertEqual((self.world.rule("rules/common.md"), self.world.rule("rules/render.md")), ("- 共通。\n", "- 描画。\n"))
        self.assertIn("- 描画。", self.a.admin("wiki-rules", "--scope", "render"))
        self.assertIn("無い", self.assertState(self.a.admin("wiki-rules", "--scope", "none"), "errors"))
        # 空のファイルなら、その方針だけを消す
        self.a.admin("wiki-rules", "--scope", "render", "--file", self.file(""), "--yes")
        self.assertEqual((self.world.rule("rules/common.md"), self.world.rule("rules/render.md")), ("- 共通。\n", None))
        self.a.admin("wiki-rules", "--file", self.file(""), "--yes")
        self.assertEqual(git("ls-tree", "-r", "rules", cwd=self.world.remote), "")
        self.assertNotIn(HEADING, self.a.guide("ingest"))
        self.a.admin("wiki-rules", "--file", self.file("- もう一度。"), "--yes")
        self.assertIn("もう一度", self.world.rule("rules/common.md"))

    def test_the_policy_of_a_scope_that_is_gone_can_be_removed(self) -> None:
        self.world.rules({"rules/gone.md": "- x"})
        self.assertState(self.a.admin("wiki-rules", "--scope", "gone", "--file", self.file("- y"), "--yes"), "errors")
        self.a.admin("wiki-rules", "--scope", "gone", "--file", self.file(""), "--yes")
        self.assertIsNone(self.world.rule("rules/gone.md"))

    def test_what_cannot_be_used_does_not_get_in(self) -> None:
        for bad in ("a\u202eb", "x" * (custom.MAX_POLICY + 1), "ghp_" + "a1B2" * 9):
            self.assertState(self.a.admin("wiki-rules", "--file", self.file(bad), "--yes"), "errors")
        for bad in ('{"valid_days": 30}', "{"):
            self.assertState(self.a.admin("wiki-config", "--file", self.file(bad), "--yes"), "errors")
        self.assertEqual(git("branch", "--list", "rules", cwd=self.world.remote), "")

    def test_someone_else_was_first(self) -> None:
        """先に見た中身から変わっていても、出す直前に先を越されても、上書きしない。"""
        real = Repo.push

        def late(repo: Repo, commit: str, rules: bool = False):
            self.world.rules({"rules/common.md": "- ほかの人。"})
            return real(repo, commit, rules)
        for _ in ("ブランチが無い", "ブランチがある"):
            with mock.patch.object(Repo, "push", late):
                got = self.assertState(self.a.admin("wiki-rules", "--file", self.file("- 自分。"), "--yes"), "conflict")
                self.assertIn("`rules` ブランチを変えたので、何も変えていない", got)
            self.assertEqual(self.world.rule("rules/common.md"), "- ほかの人。")
        with mock.patch.object(Repo, "push", late):  # 別のファイルが変わったのを、このファイルが変わったと言わない
            self.assertNotIn(CONFIG, self.assertState(self.a.admin("wiki-config", "--file", self.file(SELF), "--yes"), "conflict"))
        self.assertIn("ほかの人", self.a.guide("ingest"))
        # 別のファイルを変えられただけなら、その上に書く
        with swapped(LLM_WIKI_HOME=str(self.a.home)):
            self.world.rules({CONFIG: SELF})
            manage.change_rules(self.a.repo, {"user": "alice", "email": "alice@users.noreply.github.com", "wikis": [self.world.url]}, "rules/common.md", "- 自分。", self.blob("rules/common.md"))
        self.assertEqual((self.world.rule(CONFIG), self.world.rule("rules/common.md")), (SELF, "- 自分。\n"))

    def test_what_was_shown_is_what_is_replaced(self) -> None:
        """見せてから、人がよいと言うまでの間に変わっていれば、止まる。"""
        def shown(*args: str) -> str:
            return re.search(r"`--yes --mark (\w+)`", self.a.admin(*args))[1]
        for command, path, first, other, mine in (("wiki-rules", "rules/common.md", "- 前。", "- ほかの人。", "- 自分。"), ("wiki-config", CONFIG, "{}", '{"min_verifications": 2}', SELF)):
            for there in (None, first):  # まだ無いときと、あるとき
                with self.subTest(command, there=there):
                    self.world.rules({path: there})
                    args = (command, "--file", self.file(mine))
                    mark = shown(*args)
                    self.assertEqual(mark, self.blob(path) if there else "none")
                    self.world.rules({path: other})
                    self.assertIn(path, self.assertState(self.a.admin(*args, "--yes", "--mark", mark), "conflict"))
                    self.assertEqual(self.world.rule(path), other)
                    self.assertIn("変えた", self.a.admin(*args, "--yes", "--mark", shown(*args)))
                    self.assertEqual(self.world.rule(path).strip(), mine)

    def test_a_push_without_an_answer(self) -> None:
        """返事が来なかっただけなら、「何も変えていない」と決めつけない。"""
        said = "120 秒待っても終わらなかった"

        def arrived(repo: Repo, commit: str, rules: bool = False):
            git("fetch", "--quiet", str(repo.git_dir), f"{commit}:refs/heads/rules", cwd=self.world.remote)
            return said
        with mock.patch.object(Repo, "push", arrived):
            self.assertIn("確定の条件を変えた", self.assertState(self.a.admin("wiki-config", "--file", self.file(SELF), "--yes"), ""))
        self.assertIn(BY_SELF, self.a.guide("ingest"))
        with mock.patch.object(Repo, "push", return_value=said):
            self.assertIn("何も変えていない", self.assertState(self.a.admin("wiki-rules", "--file", self.file("- 自分。"), "--yes"), "git_error"))
        gone = self.world.dir / "gone"

        def cut(repo: Repo, commit: str, rules: bool = False):
            self.world.remote.rename(gone)
            return said
        with mock.patch.object(Repo, "push", cut):
            got = self.assertState(self.a.admin("wiki-rules", "--file", self.file("- 自分。"), "--yes"), "git_error")
        self.assertIn("変わったかどうかを確かめられない", got)
        self.assertNotIn("何も変えていない", got)
        gone.rename(self.world.remote)

    def test_a_refused_push_is_explained_and_not_kept(self) -> None:
        self.refuse()
        got = self.assertState(self.a.admin("wiki-rules", "--file", self.file("- 試しの一文。"), "--yes"), "git_error")
        self.assertIn("push できるのは管理者だけ", got)
        self.assertIn("[remote rejected]", got)
        self.assertEqual(self.a.outbox(), [])
        self.assertNotIn("試しの一文", self.a.guide("ingest"))
        self.a.write(evidence(), page())  # ページは書ける

    def test_a_refusal_is_not_taken_for_a_race(self) -> None:
        """もうあるブランチで断られたのを、「ほかの人が変えた」と伝えない。"""
        self.world.rules({"rules/common.md": "- 前からの方針。"})
        self.a.wiki("list")
        git("config", "receive.maxInputSize", "10", cwd=self.world.remote)  # 先端は見せて、受け取りだけを断る
        got = self.assertState(self.a.admin("wiki-rules", "--file", self.file("- 試しの一文。"), "--yes"), "git_error")
        self.assertIn("push できるのは管理者だけ", got)
        self.assertEqual(self.world.rule("rules/common.md"), "- 前からの方針。")
        self.assertIn("前からの方針", self.a.guide("ingest"))

    def test_without_the_net_nothing_is_kept_for_later(self) -> None:
        self.a.wiki("list")
        with mock.patch.object(Repo, "sync", return_value="つながらない"):
            self.assertState(self.a.admin("wiki-rules", "--file", self.file("- 自分。"), "--yes"), "git_error")
        self.a.wiki("list")
        self.assertIsNone(self.world.rule("rules/common.md"))

    def test_only_the_person_who_registered(self) -> None:
        b = self.world.pc("bob")
        (b.home / ".llm-wiki.json").write_text(json.dumps({"user": "bob", "email": "bob@users.noreply.github.com", "wikis": []}), encoding="utf-8")
        self.assertIn("登録", b.admin("wiki-rules", "--wiki", self.world.url, "--file", self.file("- x"), "--yes"))
        self.assertIsNone(self.world.rule("rules/common.md"))


if __name__ == "__main__":
    unittest.main()
