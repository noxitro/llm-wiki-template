"""設定・scope・最初の中身・消す、と、一覧や見直しの候補。"""
from __future__ import annotations

import json
import re
import unittest
from unittest import mock

from helpers import MARK, WikiTest, evidence, git, page, section
from llm_wiki import report, setup
from llm_wiki.repo import Repo

NOREPLY = "1+alice@users.noreply.github.com"


def setup_of(pc) -> dict:
    return json.loads((pc.home / ".llm-wiki.json").read_text(encoding="utf-8"))


class EmptyTest(WikiTest):
    started = False

    def test_from_an_empty_repository_to_the_first_page(self) -> None:
        a = self.world.pc("alice")
        for path in (a.home, a.project):
            path.joinpath(".llm-wiki.json").unlink()
        self.assertEqual(a.wiki("search", "x").state, "not_set_up")
        # --yes を付けるまでは、何も変えない
        shown = a.admin("setup-user", "--user", "alice", "--email", NOREPLY, "--wiki", self.world.url)
        self.assertIn("まだ何も変えていない", shown)
        self.assertFalse((a.home / ".llm-wiki.json").exists())
        a.admin("setup-user", "--user", "alice", "--email", NOREPLY, "--wiki", self.world.url, "--yes")
        self.assertEqual(json.loads((a.home / ".llm-wiki.json").read_text(encoding="utf-8")), {"user": "alice", "email": NOREPLY, "submit": "auto", "wikis": [self.world.url]})
        self.assertIn("まだ何も変えていない", a.admin("init-wiki"))
        a.admin("init-wiki", "--yes")
        self.assertEqual(self.world.files(), ["README.md", "wiki/common/.gitkeep", "wiki/index.md"])
        self.assertIn("もうある", a.admin("init-wiki", "--yes"))
        self.assertIn("無い", a.admin("setup-project", "--scope", "render", "--yes"))
        self.assertIn("まだ何も変えていない", a.admin("add-scope", "render", "--description", "描画"))
        self.assertIn("公開した", a.admin("add-scope", "render", "--description", "描画", "--yes"))
        self.assertEqual(a.admin("scopes").split(), ["common", "render"])
        self.assertIn("render", self.world.read("wiki/index.md"))
        self.assertIn("まだ何も変えていない", a.admin("setup-project", "--scope", "render"))
        self.assertFalse((a.project / ".llm-wiki.json").exists())
        a.admin("setup-project", "--scope", "render", "--yes")
        self.assertEqual(json.loads((a.project / ".llm-wiki.json").read_text(encoding="utf-8")), {"wiki": self.world.url, "scope": "render"})
        self.assertIn("(変わらない)", a.admin("setup-project", "--scope", "render", "--yes"))
        a.write(evidence(), page("render/foo"))
        self.assertIn("wiki/render/foo.md", self.world.files())
        self.assertIn("エラー 0 件 / 警告 0 件", a.wiki("lint"))

    def test_an_empty_repository_is_explained(self) -> None:
        a = self.world.pc("alice")
        got = a.wiki("search", "x")
        self.assertIn("まだ空", got)


class SetupTest(WikiTest):
    def test_only_the_noreply_address(self) -> None:
        a = self.world.pc("alice")
        self.assertIn("noreply", a.admin("setup-user", "--user", "alice", "--email", "alice@example.com", "--yes"))
        self.assertIn("使えない", a.admin("setup-user", "--user", "a b", "--email", NOREPLY, "--yes"))

    def test_changing_one_setting_keeps_the_others(self) -> None:
        a = self.world.pc("alice")
        with mock.patch.object(setup, "guess_user", return_value={}):
            a.admin("setup-user", "--submit", "manual", "--yes")
        self.assertEqual(json.loads((a.home / ".llm-wiki.json").read_text(encoding="utf-8")), {"user": "alice", "email": "alice@users.noreply.github.com", "submit": "manual", "wikis": [self.world.url]})

    def test_another_user_does_not_inherit_the_address(self) -> None:
        a = self.world.pc("alice")
        with mock.patch.object(setup, "guess_user", return_value={}):
            a.admin("setup-user", "--user", "Alice", "--yes")
            self.assertEqual(setup_of(a)["email"], "alice@users.noreply.github.com")
            a.admin("setup-user", "--user", "bob", "--yes")
        self.assertEqual((setup_of(a)["user"], setup_of(a)["email"]), ("bob", "bob@users.noreply.github.com"))

    def test_a_new_destination_is_pointed_out(self) -> None:
        a = self.world.pc("alice")
        other = self.world.dir / "other.git"
        git("init", "-q", "--bare", str(other), cwd=self.world.dir)
        got = a.admin("setup-user", "--user", "alice", "--email", NOREPLY, "--wiki", other.as_uri())
        self.assertIn("別の場所", got)
        self.assertIn("まだ空", got)

    def test_a_place_that_cannot_be_reached_is_not_registered(self) -> None:
        a = self.world.pc("alice")
        before = (a.home / ".llm-wiki.json").read_text(encoding="utf-8")
        got = a.admin("setup-user", "--user", "alice", "--email", NOREPLY, "--wiki", (self.world.dir / "none.git").as_uri(), "--yes")
        self.assertIn("つながらない", got)
        self.assertEqual((a.home / ".llm-wiki.json").read_text(encoding="utf-8"), before)

    def test_both_harnesses_read_the_same_text(self) -> None:
        a = self.world.pc("alice")
        a.admin("setup-project", "--scope", "render", "--yes")
        claude = (a.project / setup.CLAUDE_GUIDE).read_text(encoding="utf-8")
        copilot = (a.project / setup.COPILOT_GUIDE).read_text(encoding="utf-8")
        self.assertEqual(copilot, f'---\napplyTo: "**"\n---\n{claude}')
        self.assertIn("scope: `render`", claude)

    def test_the_project_is_found_from_a_subfolder_only_up_to_the_repository(self) -> None:
        a = self.world.pc("alice")
        deep = a.project / "x" / "y"
        deep.mkdir(parents=True)
        self.assertEqual(setup.find_project(deep)[0], a.project.resolve())
        (a.project / "x" / ".git").mkdir()
        self.assertEqual(setup.find_project(deep), (None, {}))

    def test_a_project_without_a_scope_writes_to_common_only(self) -> None:
        a = self.world.pc("alice", scope=None)
        self.assertIn("scope の設定が無い", a.wiki("guide", "ingest"))
        self.assertIn("置けるのは common だけ", a.save(evidence(), page("render/x")))
        a.write(evidence(), page())

    def test_scope_names(self) -> None:
        a = self.world.pc("alice")
        for name in ("Raw", "raw", "common", "aux", "a/b", "日本語", "-x", "a" * 81):
            with self.subTest(name=name):
                try:
                    got = a.admin("add-scope", "--description", "d", "--yes", "--", name)
                except SystemExit:
                    continue
                self.assertNotIn("公開した", got)
        self.assertIn("もうある", a.admin("add-scope", "render", "--description", "d", "--yes"))


class PurgeTest(WikiTest):
    def test_the_contents_go_and_the_file_stays(self) -> None:
        a = self.world.pc("alice")
        a.write(evidence(body="消したい行"), page())
        path = next(f for f in self.world.files() if "/raw/" in f)
        self.assertIn("まだ何も変えていない", a.admin("purge", path))
        self.assertIn("消したい行", self.world.read(path))
        self.assertIn("公開した", a.admin("purge", path, "--yes"))
        self.assertNotIn("消したい行", self.world.read(path))
        self.assertIn("エラー 0 件 / 警告 0 件", a.wiki("lint"))

    def test_an_extra_file(self) -> None:
        self.world.seed({"why?.txt": "x"})
        a = self.world.pc("alice")
        self.assertIn("公開した", a.admin("purge", "why?.txt", "--yes"))
        self.assertNotIn("why?.txt", self.world.files())
        self.assertIn("が無い", a.admin("purge", "none.txt", "--yes"))

    def pending(self, a, *sections: str):
        """圏外で書いた後、つながって、送り直しの待ち時間も過ぎた状態。"""
        reply = a.save(*sections)
        token = a.review(reply) if reply.state == "review" else ""
        with mock.patch.object(Repo, "push", return_value="通信できない"):
            a.approve(reply, token) if token else a.save_again(reply.id)
        self.assertEqual(len(a.outbox()), 1)
        a.repo.update_state(retry_after=0)

    def test_a_page_that_was_never_published(self) -> None:
        """「消して」と頼まれた操作が、消したい中身を公開してしまわないこと。"""
        a = self.world.pc("alice")
        self.pending(a, evidence(), page(body="**要点**: 消したい文。[^log]"))
        told = a.admin("purge", "common/build/foo")
        self.assertIn("公開せずに取り消す", told)
        self.assertNotIn("公開済み", told)
        self.assertEqual(self.world.commits(), 1)
        self.assertIn("どこにも公開していない", a.admin("purge", "common/build/foo", "--yes"))
        self.assertEqual((a.outbox(), self.world.commits()), ([], 1))

    def test_a_published_page_with_an_unpublished_check(self) -> None:
        a, m = self.world.pc("alice"), self.world.pc("mia", submit="manual")
        a.write(evidence(), page())
        base = m.base("common/build/foo")
        self.assertState(m.save(evidence("chk"), section("verify", "common/build/foo", base=base, evidence="chk")), "queued")
        self.assertIn("公開済みのファイルも消す", m.admin("purge", "common/build/foo"))
        self.assertIn("公開した", m.admin("purge", "common/build/foo", "--yes"))
        self.assertEqual(m.outbox(), [])
        self.assertNotIn("wiki/common/build/foo.md", self.world.files())

    def test_the_first_push_did_not_go_through(self) -> None:
        self.world.seed({path: None for path in self.world.files()})
        a = self.world.pc("alice")
        with mock.patch.object(Repo, "push", return_value="error: failed to push some refs"):
            self.assertIn("push が通らなかった", a.admin("init-wiki", "--yes"))
            self.assertIn("まだ公開できていない", a.admin("init-wiki", "--yes"))
            # 上に重ねた分も、一緒に待つ
            self.assertIn("push が通らなかった", a.admin("add-scope", "gpu", "--description", "計算", "--yes"))
            self.assertIn("もうある。ただし、まだ公開できていない", a.admin("add-scope", "gpu", "--description", "計算", "--yes"))
        a.repo.update_state(retry_after=0)
        self.assertEqual(a.admin("scopes").split()[-2:], ["common", "gpu"])
        self.assertEqual(self.world.files(), ["README.md", "wiki/common/.gitkeep", "wiki/gpu/.gitkeep", "wiki/index.md"])
        self.assertEqual(a.outbox(), [])

    def test_the_place_an_unpublished_page_moved_to(self) -> None:
        a, m = self.world.pc("alice"), self.world.pc("mia", submit="manual")
        a.write(evidence(), page())
        self.assertState(m.save(section("move", "common/build/foo", base=m.base("common/build/foo"), to="common/bar")), "queued")
        for args in ((), ("--yes",)):  # 文章が公開されたまま残ることを、黙っていない
            told = m.admin("purge", "common/bar", *args)
            self.assertIn("元の文章は common/build/foo に公開されていて、そのまま残る", told)
            self.assertNotIn("どこにも公開していない", told)
        self.assertEqual(m.outbox(), [])

    def test_a_new_page_that_moved_before_it_was_published(self) -> None:
        m = self.world.pc("mia", submit="manual")
        self.assertState(m.approve(m.save(evidence(), page(body="**要点**: 消したい文。[^log]"))), "queued")
        self.assertState(m.save(section("move", "common/build/foo", base=m.base("common/build/foo"), to="common/bar")), "queued")
        self.assertIn("どこにも公開していない", m.admin("purge", "common/bar", "--yes"))
        self.assertEqual((m.outbox(), self.world.commits()), ([], 1))

    def test_another_page_written_in_the_same_change_is_kept(self) -> None:
        a, m = self.world.pc("alice"), self.world.pc("mia", submit="manual")
        a.write(evidence(), page("common/old", title="古い話", keywords="old"))
        a.write(evidence(), page("common/keep", title="残す話", keywords="keep"))
        s, t = (self.world.doc(n).get("sources")[0]["id"] for n in ("common/old", "common/keep"))
        reply = m.save(page("common/old", base=m.base("common/old"), body=f"**要点**: 直し。[^{s}]"), page("common/keep", base=m.base("common/keep"), body=f"**要点**: 残す事実。[^{t}]"))
        self.assertState(m.approve(reply), "queued")
        self.assertIn("下書きに戻す", m.admin("purge", "common/old"))
        self.assertIn(f"{reply.id}(common/old, common/keep)は、下書きに戻した", m.admin("purge", "common/old", "--yes"))
        self.assertNotIn("wiki/common/old.md", self.world.files())
        self.assertState(m.approve(m.save(f"===== {MARK} remove page common/old", draft=reply.id)), "queued")
        self.assertState(m.wiki("submit"), "published")
        self.assertIn("残す事実", self.world.read("common/keep"))

    def test_pages_that_point_at_the_removed_page(self) -> None:
        a = self.world.pc("alice")
        a.write(evidence(), page())
        a.write(evidence("two"), page("common/link", title="別の話題", keywords="z", body="**要点**: [foo](/common/build/foo.md) を見る。[^two]"))
        self.assertState(a.save(section("move", "common/build/foo", base=a.base("common/build/foo"), to="common/zed")), "published")
        told = a.admin("purge", "common/zed")
        self.assertIn("案内だけのページも、一緒に消す: common/build/foo", told)
        self.assertIn("リンクが切れるページ: common/link", told)
        a.admin("purge", "common/zed", "--yes")
        self.assertFalse({"wiki/common/zed.md", "wiki/common/build/foo.md"} & set(self.world.files()))
        # 案内の先が無いページが残っていても、読める
        guide = "---\ntype: Finding\ntitle: x\nstatus: deprecated\nsuperseded_by: /common/none.md\n---\n\n# x\n"
        self.world.seed({"wiki/common/lost.md": guide})
        self.assertIn("# common/lost", a.wiki("show", "common/lost"))

    def test_the_wiki_of_the_project_comes_first(self) -> None:
        a = self.world.pc("alice")
        a.write(evidence(), page())
        file = a.home / ".llm-wiki.json"
        person = json.loads(file.read_text(encoding="utf-8"))
        file.write_text(json.dumps({**person, "wikis": ["https://example.com/other/wiki.git", *person["wikis"]]}), encoding="utf-8")
        self.assertIn("render", a.admin("scopes"))

    def test_a_file_whose_name_cannot_be_shown(self) -> None:
        self.world.seed({"wiki/common/a\nb.md": "x"})
        a = self.world.pc("alice")
        name = "wiki/common/a\\nb.md"
        self.assertIn(name, a.wiki("lint"))
        self.assertIn("公開した", a.admin("purge", name, "--yes"))
        self.assertNotIn("表示できない", a.wiki("lint"))


class MaintainTest(WikiTest):
    def test_pages_are_picked_with_a_reason(self) -> None:
        a, b = self.world.pc("alice"), self.world.pc("bob")
        a.write(evidence(), page())
        a.write(evidence(), page("common/build/two", title="二つ目の題", keywords="two", body="**要点**: b。[^log]\n\n> ⚠️ 矛盾: 甲と乙。[^log]"))
        a.write(evidence(), page("render/three", title="描画が毎回おそい", description="毎回作り直していた。", keywords="three"))
        b.save(evidence("x"), section("verify", "render/three", base=b.base("render/three"), evidence="x"))
        b.now = "2027-08-01T00:00:00Z"
        got = b.wiki("maintain")
        for expected in ("矛盾", "期限が切れた", "だれも確かめていない"):
            self.assertIn(expected, got)
        self.assertLess(got.index("矛盾"), got.index("期限が切れた"))
        # 見直した印を付けると、しばらく出てこない
        self.assertState(b.save(section("seen", "common/build/foo", base=b.base("common/build/foo")), args=("--maintain",)), "published")
        self.assertNotIn("common/build/foo", b.wiki("maintain"))
        self.assertEqual(self.world.doc("common/build/foo").get("status"), "draft")
        self.assertEqual(len(b.wiki("maintain", "--top", "1").split("理由:")), 2)

    def test_a_few_recent_pages_are_always_sampled(self) -> None:
        a = self.world.pc("alice")
        titles = ("描画が遅い", "リンクで止まる", "証明書の期限", "文字が化ける", "音が出ない")
        for i, title in enumerate(titles):
            a.now = f"2026-12-22T1{i}:00:00Z"
            a.write(evidence(), page(f"common/p{i}", title=title, description=f"{title}ときの直し方。", keywords=f"k{i}"))
        got = a.wiki("maintain")
        self.assertEqual(got.count("抜き取り"), self.config["maintain_samples"])
        self.assertIn("common/p4", got)
        self.assertNotIn("common/p0", got)
        # 根拠と読み比べて印を付けたら、書き換わるまで選ばれない
        a.now = "2026-12-22T20:00:00Z"
        self.assertState(a.save(section("seen", "common/p4", base=a.base("common/p4")), args=("--maintain",)), "published")
        self.assertNotIn("common/p4", a.wiki("maintain"))

    def test_a_clock_that_runs_ahead_hides_nothing(self) -> None:
        a = self.world.pc("alice")
        a.write(evidence(), page())
        ahead = self.world.pc("bob")
        ahead.now = "2036-12-22T10:00:00Z"
        self.assertState(ahead.save(section("seen", "common/build/foo", base=ahead.base("common/build/foo")), args=("--maintain",)), "published")
        a.now = "2027-03-01T00:00:00Z"
        self.assertIn("common/build/foo", a.wiki("maintain"))

    def test_a_page_from_the_future_does_not_keep_the_sample(self) -> None:
        a, ahead = self.world.pc("alice"), self.world.pc("bob")
        ahead.now = "2028-12-22T10:00:00Z"
        ahead.write(evidence(), page())
        self.assertState(a.save(section("seen", "common/build/foo", base=a.base("common/build/foo")), args=("--maintain",)), "published")
        self.assertNotIn("抜き取り", a.wiki("maintain"))

    def test_every_page_gets_its_turn(self) -> None:
        """見直しきれないほど候補があっても、いつも同じページばかりにはならない。"""
        a = self.world.pc("alice")
        a.write(evidence(), page())
        text = self.world.read("common/build/foo")
        stem = self.world.doc("common/build/foo").get("sources")[0]["id"]
        event = f'{{ by: "claude-code/x", at: "2026-01-02T00:00:00Z", x-llm-wiki-user: "bob", x-llm-wiki-read: "2026-01-01T00:00:00Z", x-llm-wiki-evidence: ["{stem}"] }}'
        old = re.sub(r'at: "[^"]+"', 'at: "2026-01-01T00:00:00Z"', text)
        files = {f"wiki/common/s{i:02}.md": old.replace("foo のリンクが止まる", f"題{i}番{i * 7}号").replace("LNK2019", f"k{i}").replace('status: "draft"', 'status: "stable"\nstale_after: "2026-07-01T00:00:00Z"')
                 .replace("generated:", f"verified:\n  - {event}\ngenerated:") for i in range(14)}
        self.world.seed({**files, "wiki/common/draft.md": old.replace("foo のリンクが止まる", "古い下書きの題").replace("LNK2019", "zz")})
        shown: set[str] = set()
        with mock.patch.object(report, "_unreviewed", return_value={}):
            for week in range(5):
                a.now = f"2026-12-{23 + week}T00:00:00Z"
                rows = re.findall(r"^\d+\. (\S+)", a.wiki("maintain", "--top", "5"), re.MULTILINE)
                if not rows:
                    break
                self.assertFalse(shown & set(rows))
                shown |= set(rows)
                self.assertState(a.save(*(section("seen", p, base=a.base(p)) for p in rows), args=("--maintain",)), "published")
        self.assertEqual({p for p in shown if p != "common/build/foo"}, {"common/draft", *(f"common/s{i:02}" for i in range(14))})

    def test_a_page_that_skipped_the_review(self) -> None:
        a = self.world.pc("alice")
        a.write(evidence(), page())
        self.assertNotIn("審査を通らずに", a.wiki("maintain"))
        self.world.seed({"wiki/common/build/foo.md": self.world.read("common/build/foo").replace("bar.lib が要る。[", "baz.lib が要る。[")})
        self.assertIn("審査を通らずに入った", a.wiki("maintain"))
        # 確かめた記録を足しても残り、審査を通して書き直せば消える
        b = self.world.pc("bob")
        b.save(evidence("x"), section("verify", "common/build/foo", base=b.base("common/build/foo"), evidence="x"))
        self.assertIn("審査を通らずに入った", a.wiki("maintain"))
        # 読み比べて印を付けたら、日がたっても挙がり直さない
        c = self.world.pc("carol")
        c.now = "2027-12-22T00:00:00Z"
        self.assertState(c.save(section("seen", "common/build/foo", base=c.base("common/build/foo")), args=("--maintain",)), "published")
        c.now = "2028-03-22T00:00:00Z"
        self.assertNotIn("審査を通らずに入った", c.wiki("maintain"))
        stem = self.world.doc("common/build/foo").get("sources")[0]["id"]
        a.write(page(base=a.base("common/build/foo"), body=f"**要点**: 直した。[^{stem}]"))
        self.assertNotIn("審査を通らずに入った", a.wiki("maintain"))

    def test_the_writer_is_not_asked_to_verify(self) -> None:
        a, b = self.world.pc("alice"), self.world.pc("bob")
        a.write(evidence(), page())
        a.now = b.now = "2027-03-01T00:00:00Z"
        self.assertIn("verify はできない", a.wiki("maintain"))
        self.assertIn("確かめて verify", b.wiki("maintain"))
        reply = a.save(evidence("x"), section("verify", "common/build/foo", base=a.base("common/build/foo"), evidence="x"), args=("--maintain",))
        self.assertIn("seen を渡す", reply)

    def test_evidence_added_after_reading_is_kept(self) -> None:
        a, b = self.world.pc("alice"), self.world.pc("bob")
        a.write(evidence(), page())
        text = self.world.read("common/build/foo")
        raw = "/raw/2026/12/22/late-1.md"
        base = b.base("common/build/foo")
        self.world.seed({"wiki" + raw: "---\ntype: Evidence\ntitle: t\n---\nx\n", "wiki/common/build/foo.md": text.replace("x-llm-wiki-created", f'x-llm-wiki-unused: ["{raw}"]\nx-llm-wiki-created')})
        self.assertState(b.save(section("seen", "common/build/foo", base=base), args=("--maintain",)), "published")
        self.assertEqual(self.world.doc("common/build/foo").get("x-llm-wiki-unused"), [raw])

    def test_evidence_that_was_rewritten(self) -> None:
        a = self.world.pc("alice")
        a.write(evidence(), page())
        path = next(f for f in self.world.files() if "/raw/" in f)
        self.world.seed({path: self.world.read(path).replace("LNK2019", "LNK2020")})
        self.assertIn("直接書き換えられたか消された", a.wiki("lint"))

    def test_lists_and_history(self) -> None:
        a = self.world.pc("alice")
        a.write(evidence(), page())
        a.write(evidence(), page("render/three", title="描画が毎回おそい", description="毎回作り直していた。", keywords="three", type="Trap"))
        self.assertIn("\n2 ページ\n", a.wiki("list"))
        for args, count in ((("--scope", "render"), 1), (("--type", "trap"), 1), (("--user", "ALICE"), 2), (("--user", "bob"), 0), (("--state", "stable"), 0), (("--state", "draft"), 2)):
            with self.subTest(args=args):
                self.assertRegex(a.wiki("list", *args), rf"(?m)^{count} ページ")
        got = a.wiki("history", "render/three")
        self.assertEqual(len(re.findall(r"^- ", got, re.MULTILINE)), 1)
        self.assertIn("alice: wiki: render/three を書く", got)


if __name__ == "__main__":
    unittest.main()
