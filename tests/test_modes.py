"""新しいページの書き方(自動・提案・頼んだときだけ)、PC 全体での利用、フォルダごとの設定。"""
from __future__ import annotations

import json
import re
import shutil
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from helpers import MARK, WikiTest, World, evidence, git, page, section, swapped
from llm_wiki import common, settings, setup
from llm_wiki.repo import Busy, wiki_key

TWO = (evidence("two"), page("common/two", title="影がちらつく", keywords="shadow", body="**要点**: 影。[^two]"))


class ProposeCase(WikiTest):
    def setUp(self) -> None:
        super().setUp()
        self.a = self.world.pc("alice")
        self.setting(write="propose")

    def setting(self, pc=None, **values: object) -> None:
        path = (pc or self.a).home / ".llm-wiki.json"
        path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), **values}), encoding="utf-8")


class DoubtTest(ProposeCase):
    """中身に迷ったときに、人の答えを待つ。"""

    def test_doubts_are_kept_with_the_candidate_in_every_mode(self) -> None:
        """人に聞けない所で迷ったら、書き方の設定がどれでも、黙ってやめずに候補に残し、次に人がいるときに一緒に聞く。"""
        doubt = "範囲は foo だけか bar も入れるか"
        for write, args in (("auto", ()), ("propose", ()), ("ask", ("--asked",))):
            with self.subTest(write=write):
                self.setting(write=write)
                reply = self.assertState(self.a.save(evidence(), page(), args=(*args, "--later", doubt)), "later")
                self.assertNotIn("wiki/common/build/foo.md", self.world.files())
                self.assertIn(doubt, self.assertState(self.a.save_again(reply.id), "ask"))
                self.a.wiki("discard", reply.id)
        # 答えで変わった所は、選んだ印と一緒に渡せる(パスが変わっても)
        self.setting(write="auto")
        reply = self.a.save(evidence(), page(), args=("--later", doubt))
        self.assertNotIn("新しく書きますか", self.a.save_again(reply.id))  # 書くことは決まっている
        moved = self.a.save(f"===== {MARK} remove page common/build/foo", page("common/build/foo-and-bar"), draft=reply.id, args=("--answered",))
        self.assertState(self.a.approve(self.assertState(moved, "review")), "published")
        self.assertIn("wiki/common/build/foo-and-bar.md", self.world.files())
        self.assertNotIn("wiki/common/build/foo.md", self.world.files())

    def drafts(self) -> list:
        return sorted((self.a.repo.dir / "drafts").glob("*.json"))

    def test_a_doubtful_change_waits_for_the_answer(self) -> None:
        """今あるページの直しも、迷った所の答えをもらうまで、どの続け方でも公開に進まない。"""
        self.setting(write="auto")
        self.a.write(evidence(), page())
        base = self.a.base("common/build/foo")
        change = page(base=base, description="迷っている直し。", body=None)
        self.assertIn("見直しの下書き", self.assertState(self.a.save(change, args=("--later", "足すか"), maintain=True), "errors"))
        one = self.assertState(self.a.save(change, args=("--later", "足すか分けるか")), "later")
        half = self.assertState(self.a.save(change, args=("--later", "足すか分けるか"), end="more"), "more")
        wrong = self.assertState(self.a.save(page(base=base, confidence="?", body=None), args=("--later", "足すか分けるか")), "errors")
        self.assertIn("まだ人に聞いていない、迷った所: 足すか分けるか", wrong)
        self.assertIn("足すか分けるか", self.a.wiki("status"))
        for reply in (self.a.save_again(one.id), self.a.save(change, draft=half.id), self.a.save(page(base=base, confidence="○", body=None), draft=wrong.id)):
            self.assertIn("足すか分けるか", self.assertState(reply, "ask"))
            self.assertIn("その画面だけを読めば答えられるように書く", reply)
            self.assertNotIn("新しく書きますか", reply)
        self.assertNotIn("迷っている直し", self.world.read("common/build/foo"))
        self.assertState(self.a.approve(self.assertState(self.a.wiki("save", "--id", one.id, "--answered", stdin=""), "review")), "published")
        self.assertIn("迷っている直し", self.world.read("common/build/foo"))

    def test_a_doubt_names_the_page(self) -> None:
        """迷った所だけを聞くときも、どのページのことかを質問に書けるように、題名を渡す。"""
        self.setting(write="auto")
        self.a.write(evidence(), page())
        base = self.a.base("common/build/foo")
        old = "common/build/foo: foo のリンクが止まる"
        for given, shown in (((page(base=base, description="直した。", body=None),), [old]),
                             ((page(base=base, title="新しい題名", body=None),), ["common/build/foo: 新しい題名"]),
                             ((section("move", "common/build/foo", base=base, to="common/foo"), page("common/foo", base=base, description="直した。", body=None)), ["common/foo: foo のリンクが止まる"]),
                             ((section("move", "common/build/foo", base=base, to="common/foo"), page("common/foo", title="新しい題名", base=base, body=None)), ["common/foo: 新しい題名"]),
                             ((section("move", "common/build/foo", base=base, to="common/foo"),), [old]),
                             ((section("close", "common/build/foo", base=base, why="もう使わない"), *TWO), [old, "common/two: 影がちらつく"])):  # 「使わない」にするかと、一緒に聞くとき
            with self.subTest(shown=shown):
                reply = self.assertState(self.a.save(*given, args=("--later", "範囲")), "later")
                asked = self.assertState(self.a.save_again(reply.id), "ask")
                self.assertIn("\n".join(["題名で、質問の文に書く:", *(f"- {line}" for line in shown), "", "まだ人に聞いていない、迷った所: 範囲"]), asked)
                self.a.wiki("discard", reply.id)

    def test_a_doubt_while_giving_the_rest(self) -> None:
        self.setting(write="auto")
        half = self.a.save(evidence(), page(), end="more")
        self.assertState(self.a.wiki("save", "--id", half.id, "--later", "迷い", stdin=""), "more")
        self.assertIn("最後の分と一緒に", self.assertState(self.a.wiki("save", "--id", half.id, "--answered", stdin=""), "errors"))
        self.assertIn("迷い", self.assertState(self.a.save(evidence(), draft=half.id), "ask"))

    def test_an_answer_that_changes_the_place_is_not_asked_again(self) -> None:
        reply = self.a.save(evidence(), page())
        self.a.wiki("save", "--id", reply.id, "--pick", "common/build/foo", stdin="")
        self.a.wiki("save", "--id", reply.id, "--later", "置き場所", stdin="")
        moved = self.a.save(f"===== {MARK} remove page common/build/foo", page("render/foo"), draft=reply.id, args=("--answered",))
        self.assertState(moved, "review")

    def test_another_session_can_see_what_it_asks_about(self) -> None:
        reply = self.a.save(evidence(), page(), args=("--later", "範囲"))
        self.assertIn("bar.lib が要る。[^log]", self.assertState(self.a.save_again(reply.id), "ask"))

    def test_a_question_that_is_closed_again_and_again(self) -> None:
        self.setting(write="auto")
        reply = self.a.save(evidence(), page(), args=("--later", "範囲"))
        for _ in range(2):
            self.assertNotIn("要らないものとして", self.assertState(self.a.save_again(reply.id), "ask"))
            self.assertState(self.a.wiki("save", "--id", reply.id, "--later", "範囲", stdin=""), "later")
        self.assertIn("要らないものとして", self.assertState(self.a.save_again(reply.id), "ask"))
        self.assertEqual(json.loads(self.drafts()[0].read_text(encoding="utf-8"))["state"], "doubt")  # 日がたっても消さない

    def test_what_is_waiting_to_go_out_stays_when_refused(self) -> None:
        path = self.a.home / ".llm-wiki.json"
        path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), "submit": "manual", "write": "auto"}), encoding="utf-8")
        reply = self.a.save(evidence(), page())
        self.assertState(self.a.approve(reply), "queued")
        self.assertState(self.a.save(evidence("b"), draft=reply.id, args=("--answered",), end="more"), "errors")
        self.assertEqual(len(self.a.outbox()), 1)

    def test_a_doubt_about_a_similar_page(self) -> None:
        self.setting(write="auto")
        self.a.write(evidence(), page())
        near = (evidence(), page("common/build/foo2"))
        self.setting(write="propose")
        plain = self.assertState(self.a.save(*near), "similar")
        self.assertState(self.a.wiki("save", "--id", plain.id, "--later", stdin=""), "later")  # 書かなくても、似たページのことだと分かる
        self.assertIn("似たページに足すか", self.assertState(self.a.save_again(plain.id), "ask"))
        self.a.wiki("discard", plain.id)
        self.setting(write="auto")
        reply = self.assertState(self.a.save(*near, args=("--later", "足すか分けるか")), "later")
        asked = self.assertState(self.a.save_again(reply.id), "ask")
        for text in ("足すか分けるか", "似たページがある", "different_from", "次に渡す下書きの合い言葉"):
            self.assertIn(text, asked)
        self.assertState(self.a.wiki("save", "--id", reply.id, "--answered", stdin=""), "similar")  # 答えに合わせて直すまでは、進まない
        self.assertState(self.a.save(page("common/build/foo2", different_from="common/build/foo"), draft=reply.id), "review")

    def test_a_doubt_after_the_choice(self) -> None:
        """選んでもらった後に迷ったら、次に聞くのは迷った所だけ。日がたっても消さない。"""
        reply = self.a.save(evidence(), page())
        self.assertState(self.a.wiki("save", "--id", reply.id, "--pick", "common/build/foo", stdin=""), "review")
        self.assertState(self.a.wiki("save", "--id", reply.id, "--later", "範囲", stdin=""), "later")
        path = self.drafts()[0]
        path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), "since": time.time() - 99 * 86400, "updated": time.time() - 99 * 86400}), encoding="utf-8")
        self.assertIn("迷った所: 範囲", self.a.wiki("search", "zzz"))
        self.assertNotIn("新しく書きますか", self.assertState(self.a.save_again(reply.id), "ask"))
        self.assertState(self.a.wiki("save", "--id", reply.id, "--answered", stdin=""), "review")

    def test_a_page_given_with_the_choice_is_not_lost(self) -> None:
        reply = self.a.save(evidence(), page())
        lost = self.assertState(self.a.save(*TWO, draft=reply.id, args=("--pick", "common/build/foo")), "errors")
        self.assertIn("common/two", lost)
        both = self.a.save(*TWO, draft=reply.id, args=("--pick", "common/build/foo", "common/two"))
        self.assertState(self.a.approve(self.assertState(both, "review")), "published")
        self.assertIn("wiki/common/two.md", self.world.files())
        # 前からあって選ばれなかった分は、取り消したと伝える
        reply = self.a.save(page("common/three", "三つ目の話題", keywords="three"), evidence(), page("common/four", "別の罠", keywords="four"))
        self.assertIn("選ばれなかったので取り消した: common/four", self.a.wiki("save", "--id", reply.id, "--pick", "common/three", stdin=""))

    def test_a_choice_that_was_not_received(self) -> None:
        reply = self.a.save(evidence(), page())
        self.assertIn(f"save --id {reply.id} --pick common/build/foo`", self.assertState(self.a.save(page(), draft=reply.id, args=("--pick", "common/build/foo"), end="en"), "errors"))
        self.assertIn("最後の分と一緒に", self.assertState(self.a.save(evidence("more"), draft=reply.id, args=("--pick",), end="more"), "errors"))
        self.assertState(self.a.save_again(reply.id), "ask")  # 下書きは残っている

    def test_what_was_decided_is_not_asked_elsewhere(self) -> None:
        self.setting(write="auto")
        reply = self.assertState(self.a.save(evidence(), page(confidence="?")), "errors")
        self.setting(write="propose")
        self.assertState(self.a.save(page(), draft=reply.id), "review")


class WriteTest(ProposeCase):
    def test_new_pages_are_chosen_first(self) -> None:
        reply = self.assertState(self.a.save(evidence(), page(), *TWO), "ask")
        for text in ("下記の知見を wiki に新しく書きますか?", "foo のリンクが止まる — foo には", "影がちらつく", f"--id {reply.id} --pick", "--later"):
            self.assertIn(text, reply)
        self.assertEqual(self.world.files().count("wiki/common/two.md"), 0)
        picked = self.assertState(self.a.wiki("save", "--id", reply.id, "--pick", "common/two", stdin=""), "review")
        self.assertState(self.a.approve(picked), "published")
        self.assertIn("wiki/common/two.md", self.world.files())
        self.assertNotIn("wiki/common/build/foo.md", self.world.files())
        self.assertFalse([f for f in self.world.files() if "/log-" in f])  # 選ばれなかった分の根拠も出さない

    def test_what_was_chosen_before_the_draft_is_not_asked(self) -> None:
        """下書きの前に選んでもらったページは、聞かずに審査へ進む。直しても、分けて渡しても、聞き直さない。"""
        reply = self.assertState(self.a.save(evidence(), page(), args=("--pick", "common/build/foo")), "review")
        self.assertState(self.a.save(page(description="直した説明。", body=None), draft=reply.id), "review")
        self.assertState(self.a.save(page(description="もう一度直した説明。", body=None), draft=reply.id, args=("--pick", "common/build/foo")), "review")
        self.assertState(self.a.approve(self.a.save_again(reply.id)), "published")
        self.assertIn("wiki/common/build/foo.md", self.world.files())
        wrong = self.assertState(self.a.save(*TWO, page("common/five", "五つ目の話題", keywords="five", confidence="?"), args=("--pick", "common/two", "common/five")), "errors")
        self.assertNotIn("新しく書きますか", self.a.save(page("common/five", "五つ目の話題", keywords="five"), draft=wrong.id))

    def test_what_was_not_chosen_before_the_draft_is_still_asked(self) -> None:
        """選んでもらっていないページが混ざっていれば、黙って書かず、黙って捨てもしない。"""
        reply = self.assertState(self.a.save(evidence(), page(), *TWO, args=("--pick", "common/two")), "ask")
        self.assertIn("foo のリンクが止まる — ", reply)
        self.assertNotIn("影がちらつく — ", reply)
        again = self.assertState(self.a.wiki("save", "--id", reply.id, "--pick", "common/two", stdin=""), "ask")  # 選んである分だけを挙げ直しても、聞いていない分は残る
        self.assertIn("foo のリンクが止まる — ", again)
        for args in (("--pick",), ("--pick", "common/none"), ("--answered",)):
            self.assertState(self.a.save(evidence(), page(), args=args), "errors")
        self.a.env = {"CLAUDE_CODE_SESSION_ATTENDED": "0"}  # 人がいなければ、選んだと言えない
        alone = self.assertState(self.a.save(evidence(), page(), args=("--pick", "common/build/foo")), "errors")
        self.assertIn("人が見ていない実行では", alone)
        self.assertIn("`--later` も付けて", alone)
        self.assertNotIn("--id", alone)  # まだ番号が無い
        self.assertState(self.a.save(evidence(), page(), args=("--later",)), "later")

    def test_what_was_never_shown_is_not_dropped(self) -> None:
        """分けて渡した前の分や、直す前に渡した分は、人に見せていない。選ばれた分だけを挙げても、取り消さない。"""
        for write, state in (("propose", "ask"), ("auto", "review")):
            self.setting(write=write)
            first = self.assertState(self.a.save(evidence(), page(), end="more"), "more")
            reply = self.assertState(self.a.save(*TWO, draft=first.id, args=("--pick", "common/two")), state)
            self.assertNotIn("取り消した", reply)
            self.assertIn("foo のリンクが止まる", reply if write == "propose" else self.a.wiki("packet", reply.id))
            self.a.wiki("discard", reply.id)
        self.setting(write="propose")
        wrong = self.assertState(self.a.save(evidence(), page(), page("common/five", "五つ目の話題", keywords="five", confidence="?")), "errors")
        reply = self.assertState(self.a.save(page("common/five", "五つ目の話題", keywords="five"), draft=wrong.id, args=("--pick", "common/five")), "ask")
        self.assertIn("foo のリンクが止まる — ", reply)
        gone = self.assertState(self.a.wiki("save", "--id", reply.id, "--pick", stdin=""), "review")  # 見せた後なら、選ばれなかった分を取り消す
        self.assertIn("選ばれなかったので取り消した: common/build/foo", gone)

    def test_only_what_the_reply_named_is_dropped(self) -> None:
        """似たページがあると言われた分や、残しておいた分を片付けるときに、返事に出ていないページを取り消さない。"""
        self.setting(write="auto")
        self.a.write(evidence(), page())
        for write, state in (("propose", "ask"), ("auto", "review")):
            with self.subTest(write=write):
                self.setting(write=write)
                like = self.assertState(self.a.save(evidence(), page("common/build/foo2"), *TWO), "similar")
                self.assertNotIn("common/two", like)
                reply = self.assertState(self.a.save(page("common/build/foo2", different_from="common/build/foo", body=None), draft=like.id, args=("--pick", "common/build/foo2")), state)
                self.assertNotIn("取り消した", reply)
                self.assertIn("影がちらつく", reply if write == "propose" else self.a.wiki("packet", reply.id))
                self.a.wiki("discard", reply.id)
        self.setting(write="propose")
        self.a.env = {"CLAUDE_CODE_SESSION_ATTENDED": "0"}
        kept = self.assertState(self.a.save(*TWO, args=("--later",)), "later")
        self.a.env = {}
        reply = self.assertState(self.a.save(evidence(), page("common/net/bar", "bar の接続が切れる", keywords="reset"), draft=kept.id, args=("--pick", "common/net/bar")), "ask")
        self.assertIn("影がちらつく — ", reply)

    def test_nothing_chosen_does_not_drop_the_unseen(self) -> None:
        """どれも選ばれなかったときも、人に見せていないページは、消さずに断る。"""
        reply = self.assertState(self.a.save(evidence(), page()), "ask")
        self.assertState(self.a.save(TWO[0], page("common/two", "影がちらつく", body="**要点**: 影。[^two]", keywords="shadow", confidence="?"), draft=reply.id), "errors")
        refused = self.assertState(self.a.wiki("save", "--id", reply.id, "--pick", stdin=""), "errors")
        self.assertIn("まだ見せていない新しいページがあるので、`--pick` では、どれも取り消さない: common/two", refused)
        self.assertIn("書かないことになった common/build/foo を `remove page` で外し", refused)
        self.assertIn(reply.id, self.a.wiki("status"))

    def test_a_doubt_nobody_heard_is_kept(self) -> None:
        """迷った所を人に聞く前に、ほかのページを選んだことにしても、聞いたことにはしない。"""
        for write in ("propose", "auto"):
            with self.subTest(write=write):
                self.setting(write=write)
                five = ("common/five", "五つ目の話題")
                wrong = self.assertState(self.a.save(evidence(), page(), page(*five, keywords="five", confidence="?"), args=("--later", "範囲は foo だけか")), "errors")
                reply = self.assertState(self.a.save(page(*five, keywords="five"), draft=wrong.id, args=("--pick", "common/five")), "ask")
                self.assertIn("範囲は foo だけか", reply)
                how = ("--pick", "common/build/foo") if write == "propose" else ("--answered",)  # 聞いた後は、答えで進む
                self.assertState(self.a.wiki("save", "--id", reply.id, *how, stdin=""), "review")
                self.a.wiki("discard", reply.id)

    def test_a_doubt_added_after_the_question_is_kept(self) -> None:
        """一度聞いた後で書き足した、別の迷った所は、前の質問の答えでは消えない。"""
        reply = self.assertState(self.a.save(evidence(), page()), "ask")
        five = ("common/five", "五つ目の話題")
        self.assertState(self.a.save(page(*five, keywords="five", confidence="?"), draft=reply.id, args=("--later", "置き場所")), "errors")
        again = self.assertState(self.a.save(page(*five, keywords="five"), draft=reply.id, args=("--pick", "common/build/foo", "common/five")), "ask")
        self.assertIn("置き場所", again)

    def test_an_answer_is_used_only_once(self) -> None:
        """答えをもらった後で、同じ文の迷った所が付いても、聞いたことにはしない。"""
        doubt = "置き場所は common か"
        five = ("common/five", "五つ目の話題")
        for how in (("--pick", "common/build/foo"), ("--pick", "common/build/foo", "--answered")):
            with self.subTest(how=how):
                kept = self.assertState(self.a.save(evidence(), page(), args=("--later", doubt)), "later")
                self.assertIn(doubt, self.assertState(self.a.wiki("save", "--id", kept.id, stdin=""), "ask"))
                self.assertState(self.a.wiki("save", "--id", kept.id, *how, stdin=""), "review")
                self.assertState(self.a.save(page(*five, keywords="five", confidence="?"), draft=kept.id, args=("--later", doubt)), "errors")
                self.assertIn(doubt, self.assertState(self.a.save(page(*five, keywords="five"), draft=kept.id, args=("--pick", "common/five")), "ask"))
                self.a.wiki("discard", kept.id)

    def test_an_answer_for_what_was_kept_goes_on_at_once(self) -> None:
        """残しておいた分の、書くかと迷った所の答えを、一緒に渡せば、聞き直さずに進む。"""
        kept = self.assertState(self.a.save(evidence(), page(), args=("--later", "範囲")), "later")
        self.assertState(self.a.wiki("save", "--id", kept.id, "--pick", "common/build/foo", "--answered", stdin=""), "review")

    def test_a_removed_page_is_asked_again(self) -> None:
        """選ばれたページを外した後、同じパスに別の中身を書いたら、もう一度選んでもらう。"""
        first = self.assertState(self.a.save(evidence(), page(), *TWO, args=("--pick", "common/build/foo", "common/two")), "review")
        self.assertState(self.a.save(f"===== {MARK} remove page common/two", f"===== {MARK} remove evidence two", draft=first.id), "review")
        again = self.assertState(self.a.save(TWO[0], page("common/two", "影の色が変わる", body="**要点**: 色。[^two]", keywords="color"), draft=first.id), "ask")
        self.assertIn("影の色が変わる", again)
        self.assertNotIn("foo のリンク", again)

    def test_an_unreadable_first_draft_keeps_the_answer(self) -> None:
        """初めての下書きを読めなかったときも、選んでもらったことを、付け直すように言う。"""
        self.assertIn("`--pick common/build/foo` も、もう一度付ける", self.assertState(self.a.save("===== nothing here", args=("--pick", "common/build/foo")), "errors"))

    def test_when_the_guide_says_to_ask_first(self) -> None:
        """聞き方が出るのは、書き方が「提案」で、人がいて、頼まれていないときだけ。"""
        head = "# 先に選んでもらう"
        for name in ("delegate", "ingest"):
            self.assertIn(head, self.a.guide(name))
            self.assertNotIn(head, self.a.guide(name, "--asked"))
        self.assertNotIn(head, self.a.guide("maintain"))
        given = self.a.guide("delegate")  # 行う順に並べる。後ろに置くと、聞く前に任せてしまう
        self.assertLess(given.index("# 書いてよい条件"), given.index(head))
        self.assertLess(given.index(head), given.index("# 裏の `wiki-write` に任せる"))
        self.assertLess(given.index("人の答えをもらうまで、`wiki-write` に渡さない"), given.index("# 書いてよい条件"))
        self.setting(write="auto")
        self.assertNotIn(head, self.a.guide("delegate"))
        self.assertNotIn("人の答えをもらうまで", self.a.guide("delegate"))
        self.setting(write="propose")
        self.a.env = {"CLAUDE_CODE_SESSION_ATTENDED": "0"}
        alone = self.a.guide("ingest")
        self.assertNotIn(head, alone)
        self.assertIn("- 書き方: 提案。人が見ていないので", alone)

    def test_the_question_says_where_to_read(self) -> None:
        """題名と説明を質問の画面の中に書かせ、会話の文章を読むのかと、人を迷わせない。"""
        one = self.assertState(self.a.save(evidence(), page()), "ask")
        self.assertIn("「下記の知見を wiki に新しく書きますか?」その下に、行を分けて、題名と説明を書く", one)
        two = self.assertState(self.a.save(*TWO, draft=one.id), "ask")
        self.assertIn("選択肢に説明を付けられないツールなら、質問の文の下に、題名と説明を並べる", two)
        for reply in (one, two):
            self.assertIn("その画面だけを読めば答えられるように書く", reply)
            self.assertNotRegex(reply, "(この|これらの)知見")

    def test_the_question_shows_the_page_as_it_is_written(self) -> None:
        """題名と説明を、下書きの文のまま出させる。言い換えると、書くほどのことかを選ぶ材料が落ちる。"""
        pages = ("foo のリンクが止まる — foo には bar.lib が要る。", "影がちらつく — foo には bar.lib が要る。")
        one = self.assertState(self.a.save(evidence(), page()), "ask")
        two = self.assertState(self.a.save(*TWO, draft=one.id), "ask")
        for reply, shown in ((one, pages[:1]), (two, pages)):
            lines = reply.splitlines()
            at = [i for i, line in enumerate(lines) if line.endswith(pages)]
            self.assertEqual(tuple(lines[i].split(": ", 1)[1] for i in at), shown, reply)
            self.assertIn("文のまま", lines[at[0] - 1])

    def test_a_fix_after_the_choice_does_not_ask_again(self) -> None:
        reply = self.a.save(evidence(), page())
        self.assertState(self.a.wiki("save", "--id", reply.id, "--pick", "common/build/foo", stdin=""), "review")
        self.assertState(self.a.save(page(description="直した説明。", body=None), draft=reply.id), "review")

    def test_nothing_chosen(self) -> None:
        reply = self.a.save(evidence(), page())
        self.assertIn("書かないことになった", self.assertState(self.a.wiki("save", "--id", reply.id, "--pick", stdin=""), "published"))
        self.assertState(self.a.save_again(reply.id), "errors")  # もう無い
        self.assertState(self.a.wiki("save", "--id", self.a.save(evidence(), page()).id, "--pick", "common/none", stdin=""), "errors")

    def test_changes_to_a_page_are_not_asked(self) -> None:
        self.a.approve(self.a.save(evidence(), page(), args=("--asked",)))  # 頼まれて書くなら聞かない
        base = self.a.base("common/build/foo")
        self.assertState(self.a.save(page(base=base, description="直した。", body=None)), "review")
        # 新しいページと一緒なら聞く。選ばれなければ、直しだけを進める
        reply = self.assertState(self.a.save(page(base=base, description="直した。", body=None), *TWO), "ask")
        self.assertState(self.a.approve(self.a.wiki("save", "--id", reply.id, "--pick", stdin="")), "published")
        self.assertIn("直した。", self.world.read("common/build/foo"))
        self.assertNotIn("wiki/common/two.md", self.world.files())

    def test_what_nobody_could_answer_is_kept_for_a_while(self) -> None:
        reply = self.a.save(evidence(), page())
        self.assertState(self.a.wiki("save", "--id", reply.id, "--later", stdin=""), "later")
        self.assertNotIn("まだ人に選んでもらっていない", self.a.wiki("search", "zzz"))  # いま残した本人には、すぐには言わない
        path = next((self.a.repo.dir / "drafts").glob("*.json"))

        def age(seconds: float) -> None:
            path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), "since": time.time() - seconds, "updated": time.time() - min(seconds, 2 * 86400)}), encoding="utf-8")
        age(3600)
        self.assertIn(f"- {reply.id}: common/build/foo", self.a.wiki("search", "zzz"))
        self.assertState(self.a.save_again(reply.id), "ask")
        age(13 * 86400)
        self.assertIn(reply.id, self.a.wiki("search", "zzz"))
        age(15 * 86400)
        self.assertNotIn(reply.id, self.a.wiki("search", "zzz"))
        self.assertFalse(path.exists())

    def test_a_candidate_is_asked_wherever_it_is_continued(self) -> None:
        reply = self.a.save(evidence(), page())
        self.a.wiki("save", "--id", reply.id, "--later", stdin="")
        for write in ("auto", "ask"):
            self.setting(folders=[{"path": str(self.a.project), "write": write}])
            self.assertState(self.a.save_again(reply.id), "ask")
        self.setting(folders=[{"path": str(self.a.project), "off": True}])
        for _ in range(2):  # 頼まれた印は、選んでもらうのをやめる印ではない
            self.assertState(self.a.wiki("save", "--id", reply.id, "--asked", stdin=""), "ask")
        self.assertState(self.a.wiki("save", "--id", reply.id, "--asked", "--pick", "common/build/foo", stdin=""), "review")

    def test_the_guide_says_how_to_start(self) -> None:
        self.assertIn("- 書き方: 提案。", self.a.guide("ingest"))
        self.assertNotIn("# 頼まれて書くとき", self.a.guide("ingest"))
        self.assertIn("- 書き方: 人に頼まれた。", self.a.guide("ingest", "--asked"))
        self.assertIn("# 頼まれて書くとき", self.a.guide("ingest", "--asked"))

    def test_what_the_one_who_hands_over_has_to_read(self) -> None:
        """任せる側が読むのは、選ぶ条件と渡し方だけ。ページの形と今の wiki の様子は、書く側が読む。"""
        given, whole = self.a.guide("delegate"), self.a.guide("ingest")
        for text, there in (("# 裏の `wiki-write` に任せる", (True, False)), ("# 書いてよい条件", (True, True)), ("# 書く手順", (False, True)), ("# 今の wiki", (False, True)), ("下書きの合い言葉", (False, True))):
            self.assertEqual((text in given, text in whole), there, text)
        self.assertLess(len(given), len(whole) / 2)
        # 人に頼まれたときと、人が見ていないときは、任せても早くならない。自分で書く決まりが返る
        self.assertIn("# 頼まれて書くとき", self.a.guide("delegate", "--asked"))
        self.a.env = {"CLAUDE_CODE_SESSION_ATTENDED": "0"}
        alone = self.a.guide("delegate")
        self.assertIn("裏には任せずに", alone)
        self.assertIn("# 今の wiki", alone)
        self.assertNotIn("# 裏の `wiki-write` に任せる", alone)

    def test_the_writer_behind_hands_every_question_back(self) -> None:
        """裏の書き役は人と話せない。どの形の質問でも、最初に、頼んだ側へ返すように言う。"""
        self.setting(write="auto")
        self.a.write(evidence(), page())
        doubt = self.a.save(*TWO, args=("--later", "範囲"))
        closing = self.a.save(section("close", "common/build/foo", base=self.a.base("common/build/foo"), why="もう使わない"))
        self.setting(write="propose")
        fresh = self.a.save(evidence("three"), page("common/three", "三つ目の話題", keywords="three", body="**要点**: 三。[^three]"))
        for reply in (self.a.save_again(doubt.id), closing, fresh):
            self.assertRegex(self.assertState(reply, "ask"), r"\A[^\n]+\n[^\n]+\n\n裏で書いている `wiki-write` なら、聞かずに、この返事の全部を")
        self.a.env = {"CLAUDE_CODE_SESSION_ATTENDED": "0"}
        self.assertNotIn("wiki-write", self.assertState(self.a.save_again(fresh.id), "ask"))  # 返しても、聞ける人がいない

    def test_an_unfinished_page_is_asked_wherever_it_is_continued(self) -> None:
        wrong = self.assertState(self.a.save(evidence(), page(confidence="?")), "errors")
        half = self.assertState(self.a.save(evidence(), end="more"), "more")
        self.setting(write="auto")
        self.assertState(self.a.save(page(), draft=wrong.id), "ask")
        self.assertState(self.a.save(page(), draft=half.id), "ask")

    def test_what_is_waiting_stays_when_the_switch_cannot_finish(self) -> None:
        """「頼んだとき」に変えるのは、印を付けられたときだけ。"""
        self.setting(write="auto")
        reply = self.a.save(evidence(), page())
        token = self.a.review(reply)
        gone = self.world.dir / "gone"
        self.world.remote.rename(gone)
        self.assertState(self.a.approve(reply, token), "pending")
        gone.rename(self.world.remote)
        with swapped(LLM_WIKI_HOME=str(self.a.home)):
            with mock.patch("llm_wiki.repo.file_lock", side_effect=Busy()), self.assertRaises(Busy):
                settings.change({"submit": "manual"})
            self.assertEqual(settings.show()["submit"], "auto")
            self.assertIn("頼まれるまで出さない", settings.change({"submit": "manual"})["told"][0])
        self.a.wiki("search", "zzz")
        self.assertNotIn("wiki/common/build/foo.md", self.world.files())

    def test_a_page_added_after_the_choice_is_asked(self) -> None:
        reply = self.a.save(evidence(), page())
        self.a.wiki("save", "--id", reply.id, "--pick", "common/build/foo", stdin="")
        again = self.assertState(self.a.save(*TWO, draft=reply.id), "ask")
        self.assertIn("下記の知見を wiki に", again)  # 選んだ分は、もう聞かない
        self.assertNotIn("foo のリンクが止まる", again)
        self.assertState(self.a.approve(self.a.wiki("save", "--id", reply.id, "--pick", stdin="")), "published")
        self.assertIn("wiki/common/build/foo.md", self.world.files())  # 前に選んだ分は残る
        self.assertNotIn("wiki/common/two.md", self.world.files())

    def test_changes_do_not_wait_for_the_choice(self) -> None:
        self.a.approve(self.a.save(evidence(), page(), args=("--asked",)))
        b = self.world.pc("bob")
        self.setting(b, write="propose")
        given = (evidence("again", body="> build\nok"), section("verify", "common/build/foo", base=b.base("common/build/foo"), evidence="again"), *TWO)
        reply = b.wiki("save", "--id", self.assertState(b.save(*given), "ask").id, "--later", stdin="")
        self.assertIn("(common/two)は、候補", self.assertState(reply, "review"))
        self.assertState(b.approve(reply), "published")
        self.assertIn('status: "stable"', self.world.read("common/build/foo"))
        # 選ばれないまま日がたっても、消すのは新しいページだけ
        base = b.base("common/build/foo")
        reply = b.save(page(base=base, description="直した。", body=None), *TWO)
        for path in (b.repo.dir / "drafts").glob("*.json"):
            path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), "since": time.time() - 15 * 86400, "updated": time.time() - 15 * 86400}), encoding="utf-8")
        self.assertIn(f"- {reply.id}(ready): common/build/foo", b.wiki("search", "zzz"))
        self.assertEqual(len(list((b.repo.dir / "drafts").glob("*.json"))), 1)

    def test_reviewing_the_whole_wiki_does_not_ask(self) -> None:
        self.assertState(self.a.save(evidence(), page(), maintain=True), "review")

    def test_only_when_asked(self) -> None:
        self.setting(write="ask")
        for reply in (self.a.wiki("guide", "delegate"), self.a.wiki("guide", "ingest"), self.a.save(evidence(), page())):
            self.assertState(reply, "off")
        self.assertEqual(self.a.code, 0)
        self.assertIn("今の wiki", self.a.wiki("guide", "ingest", "--asked"))
        self.assertState(self.a.save(evidence(), page(), args=("--asked",)), "review")
        self.assertNotIn("state: off", self.a.wiki("search", "zzz"))  # 探すのは止めない

    def test_the_person_comes_before_the_project(self) -> None:
        """書き方は、本人が決めていれば、それが先。フォルダの設定、いつもの書き方、プロジェクトの設定、自動の順。"""
        person = self.a.home / ".llm-wiki.json"
        plain_one = json.loads(person.read_text(encoding="utf-8"))
        plain_one.pop("write", None)
        person.write_text(json.dumps(plain_one), encoding="utf-8")
        self.assertIn("新しいページの書き方: 自動(中身に迷った所だけ聞く)(だれも決めていない)", self.a.wiki("status"))
        self.a.project.joinpath(".llm-wiki.json").write_text(json.dumps({"wiki": self.world.url, "write": "ask"}), encoding="utf-8")
        self.assertState(self.a.save(evidence(), page()), "off")
        self.assertIn("(プロジェクトの設定)", self.a.wiki("status"))
        self.setting(write="auto")
        self.assertState(self.a.save(evidence(), page()), "review")
        self.assertIn("(本人の設定)", self.a.wiki("status"))
        self.setting(folders=[{"path": str(self.a.project), "write": "ask"}])
        self.assertState(self.a.save(evidence(), page()), "off")
        self.assertIn("(このフォルダの設定)", self.a.wiki("status"))

    def test_the_person_can_leave_it_to_the_project(self) -> None:
        self.a.project.joinpath(".llm-wiki.json").write_text(json.dumps({"wiki": self.world.url, "write": "ask"}), encoding="utf-8")
        self.assertIn("新しいページの書き方: 自動", self.a.admin("settings", "--write", "auto", "--yes"))
        self.assertState(self.a.save(evidence(), page()), "review")
        self.assertIn("新しいページの書き方: 決めない(プロジェクトに任せる)", self.a.admin("settings", "--write", "none", "--yes"))
        self.assertNotIn("write", json.loads((self.a.home / ".llm-wiki.json").read_text(encoding="utf-8")))
        self.assertState(self.a.save(evidence(), page()), "off")


class FolderTest(WikiTest):
    def setUp(self) -> None:
        super().setUp()
        self.other = World()
        self.addCleanup(self.other.close)
        self.other.start()
        self.a = self.world.pc("alice")

    def add(self, *args: str) -> str:
        return self.a.admin("settings", *args, "--yes")

    def test_a_folder_uses_its_own_wiki(self) -> None:
        self.assertIn("登録していない wiki は選べない", self.add("--folder", str(self.a.project), "--wiki", self.other.url))
        self.a.admin("setup-user", "--user", "alice", "--email", "alice@users.noreply.github.com", "--wiki", self.other.url, "--yes")
        self.assertIn("変えた", self.add("--folder", str(self.a.project.parent), "--off"))
        self.assertState(self.a.wiki("search", "x"), "off")
        self.assertIn("当たり", self.a.wiki("search", "x", "--asked"))
        # いちばん深いフォルダの設定が効く。プロジェクトの設定(scope も)より先
        self.add("--folder", str(self.a.project), "--wiki", self.other.url)
        self.a.write(evidence(), page())
        self.assertIn("wiki/common/build/foo.md", self.other.files())
        self.assertNotIn("wiki/common/build/foo.md", self.world.files())
        self.assertState(self.a.save(evidence(), page("render/x", title="別の話", keywords="q")), "errors")
        # 1 回だけ、別の方を使う
        name = self.world.url.rstrip("/").replace("\\", "/").rsplit("/", 1)[-1].removesuffix(".git")
        if name != self.other.url.rstrip("/").replace("\\", "/").rsplit("/", 1)[-1].removesuffix(".git"):
            self.assertIn("当たり 0", self.a.wiki("search", "foo", "--wiki", name))
        reply = self.a.wiki("search", "foo", "--wiki", self.world.url)
        self.assertNotIn("common/build/foo", reply)
        self.assertIn("`--wiki", reply)
        self.assertIn(self.other.url, self.a.admin("wiki-config"))  # 管理の操作も、同じ wiki に対して行う
        self.add("--folder", str(self.a.project), "--forget")
        self.assertState(self.a.wiki("search", "x"), "off")

    def test_a_folder_under_one_that_is_off(self) -> None:
        self.add("--folder", str(self.a.project.parent), "--off")
        with mock.patch("llm_wiki.setup.home", lambda: self.a.home):
            now = settings.change({"folder": {"path": str(self.a.project)}})  # 足しただけ
        self.assertEqual([r["used"] for r in now["folders"]], [False, False])
        self.assertState(self.a.wiki("search", "x"), "off")
        self.add("--folder", str(self.a.project), "--write", "ask")
        self.assertIn("当たり", self.a.wiki("search", "x"))
        self.add("--folder", str(self.a.project), "--forget")
        self.assertState(self.a.wiki("search", "x"), "off")
        self.add("--folder", str(self.a.project), "--on")
        self.assertIn("当たり", self.a.wiki("search", "x"))

    def register(self) -> None:
        self.a.admin("setup-user", "--user", "alice", "--email", "alice@users.noreply.github.com", "--wiki", self.other.url, "--yes")

    def used(self) -> str:
        return self.other.url if f"wiki: {wiki_key(self.other.url)}\n" in self.a.wiki("status", "--asked") else self.world.url

    def test_a_deeper_folder_keeps_what_it_does_not_set(self) -> None:
        self.register()
        self.a.project.joinpath(".llm-wiki.json").unlink()
        self.add("--folder", str(self.a.project), "--wiki", self.other.url)
        sub = self.a.project / "sub"
        sub.mkdir()
        self.assertIn(f"{self.other.url}(上のフォルダの設定)", self.add("--folder", str(sub), "--write", "propose"))
        self.a.project = sub
        self.assertEqual(self.used(), self.other.url)
        self.assertState(self.a.save(evidence(), page()), "ask")

    def test_another_working_tree_of_the_folder(self) -> None:
        self.register()
        main, tree = self.a.project, self.world.dir / "tree"
        main.joinpath(".llm-wiki.json").unlink()
        shutil.rmtree(main / ".git", ignore_errors=True)
        git("init", "-q", "-b", "main", str(main), cwd=main)
        git("-c", "user.name=x", "-c", "user.email=x@example.com", "commit", "-q", "--allow-empty", "-m", "x", cwd=main)
        git("worktree", "add", "-q", str(tree), cwd=main)
        self.add("--folder", str(main), "--wiki", self.other.url)
        self.add("--folder", str(self.world.dir), "--wiki", self.world.url)  # 作業ツリーを置いた所の設定より、本体の設定が先
        self.a.project = tree
        self.assertEqual(self.used(), self.other.url)
        self.add("--folder", str(main), "--off")
        self.assertState(self.a.wiki("search", "x"), "off")
        self.add("--folder", str(tree), "--wiki", self.world.url)  # 作業ツリーそのものに決めれば、それが先
        self.assertEqual(self.used(), self.world.url)
        self.assertIn("当たり", self.a.wiki("search", "x"))

    def test_the_same_wiki_keeps_the_scope_of_the_project(self) -> None:
        self.a.project.joinpath(".llm-wiki.json").write_text(json.dumps({"wiki": self.world.url, "scope": "render", "write": "propose"}), encoding="utf-8")
        self.add("--folder", str(self.a.project.parent), "--wiki", self.world.url)
        self.assertState(self.a.save(evidence(), page("render/x")), "ask")

    def test_asked_in_a_folder_that_is_off(self) -> None:
        self.a.write(evidence(), page())
        base = self.a.base("common/build/foo")
        self.add("--folder", str(self.a.project), "--off")
        reply = self.assertState(self.a.save(page(base=base, description="直した。", body=None), args=("--asked",)), "review")
        self.assertIn(f"packet {reply.id} --asked`", reply)
        self.assertIn("この後に動かすコマンドにも、`--asked` を付ける", reply)
        packet = self.a.wiki("packet", reply.id, "--asked")
        for command in re.findall(r'wiki\.py" (show [^`]+)`', packet):
            self.assertNotIn("state: off", self.a.wiki(*command.split()))

    def test_browsing_another_wiki(self) -> None:
        self.register()
        seen = []
        with mock.patch("llm_wiki.browse.process.elsewhere", lambda: ""), mock.patch("llm_wiki.browse.process.show", lambda place, browser: place), mock.patch("wiki.launcher.prepare"), \
                mock.patch("wiki.launcher.hint", lambda: ""), mock.patch("llm_wiki.browse.wikis.place_of", lambda session: seen.append(session.url) or mock.Mock(id="x")):
            self.a.wiki("browse", "--no-open", "--wiki", self.other.url)
        self.assertEqual(seen, [self.other.url])

    def test_settings_are_checked(self) -> None:
        path = self.world.dir / "s.json"
        for bad in ({"write": "x"}, {"unknown": 1}, {"everywhere": "yes"}, {"wikis": []}, {"folders": [{"path": "relative"}]}, {"folders": [{"path": str(self.world.dir), "write": "x"}]},
                    {"folders": [{"path": str(self.world.dir)}] * 2}, [1]):
            path.write_text(json.dumps(bad), encoding="utf-8")
            with self.subTest(bad):
                self.assertState(self.add("--file", str(path)), "errors")
        now = json.loads(self.a.admin("settings", "--json"))
        self.assertEqual((now["write"], now["everywhere"], now["wikis"]), ("", False, [self.world.url]))
        self.assertIn("変わる所", self.add("--write", "propose", "--mark", now["mark"]))
        self.assertState(self.add("--write", "ask", "--mark", now["mark"]), "conflict")  # 見せたときから変わっている
        self.assertIn("まだ何も変えていない", self.a.admin("settings", "--write", "ask"))
        self.assertEqual(json.loads(self.a.admin("settings", "--json"))["write"], "propose")


    def test_one_change_at_a_time(self) -> None:
        """設定の画面が送る形。"""
        with mock.patch("llm_wiki.setup.home", lambda: self.a.home):
            here = str(self.a.project)
            now = settings.change({"folder": {"path": here, "write": "ask"}})
            self.assertEqual([(r["write"], r["off"], r["used"]) for r in now["folders"]], [("ask", None, True)])
            now = settings.change({"folder": {"path": here, "off": True}}, now["mark"])
            self.assertEqual([(r["write"], r["off"], r["used"]) for r in now["folders"]], [("ask", True, False)])  # 渡していない項目は残す
            sub = settings.change({"folder": {"path": str(self.a.project / "sub")}})["folders"][1]
            self.assertEqual(sub["above"], {"write": "ask"})
            with self.assertRaises(common.WikiError) as caught:
                settings.change({"write": "ask"}, now["mark"])
            self.assertEqual(caught.exception.state, "conflict")
            self.assertEqual(len(settings.change({"forget": here})["folders"]), 1)
            self.assertEqual(settings.change({"write": "propose"}, yes=False)["changed"], ['write: "" → "propose"'])
            self.assertEqual(settings.show()["write"], "")

    def test_changes_at_the_same_time(self) -> None:
        """同じ印で同時に届いたら、1 つだけが通る。"""
        with mock.patch("llm_wiki.setup.home", lambda: self.a.home):
            mark, got = settings.show()["mark"], []

            def send(wanted: dict) -> None:
                try:
                    got.append(settings.change(wanted, mark) and "ok")
                except common.WikiError as e:
                    got.append(e.state)
            threads = [threading.Thread(target=send, args=(w,)) for w in ({"write": "ask"}, {"folder": {"path": str(self.a.project), "off": True}}, {"write": "propose"})]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            self.assertEqual(sorted(got), ["conflict", "conflict", "ok"])
            # 印の無い、別々のフォルダの変更は、どれも残る
            mark = ""
            threads = [threading.Thread(target=send, args=({"folder": {"path": str(self.a.project / name), "off": True}},)) for name in "abcd"]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            self.assertEqual(got[3:], ["ok"] * 4)
            self.assertEqual({r["path"][-1] for r in settings.show()["folders"]} & set("abcd"), set("abcd"))

    def test_reading_while_the_file_is_replaced(self) -> None:
        """Windows では、ほかのプロセスが置き換えている一瞬だけ、読むのを断られる。少し待って読み直す。"""
        path, real, tries = self.a.home / "some.json", Path.read_text, []
        common.write_json(path, {"n": 1})

        def busy(times: int):
            def read(this: Path, *args, **kwargs) -> str:
                tries.append(this)
                if len(tries) <= times:
                    raise PermissionError(13, "Permission denied")
                return real(this, *args, **kwargs)
            return read
        with mock.patch.object(Path, "read_text", busy(3)), mock.patch("time.sleep"):
            self.assertEqual(common.read_json(path), {"n": 1})
        self.assertEqual(len(tries), 4)
        tries.clear()
        with mock.patch.object(Path, "read_text", busy(1000)), mock.patch("time.sleep"), self.assertRaises(common.WikiError) as caught:
            common.read_json(path)  # ずっと読めないなら、理由を言って止まる
        self.assertIsInstance(caught.exception.__cause__, PermissionError)

    def test_back_to_the_usual_keeps_the_folder_in_use(self) -> None:
        self.add("--folder", str(self.a.project.parent), "--off")
        with mock.patch("llm_wiki.setup.home", lambda: self.a.home):
            here = str(self.a.project)
            settings.change({"folder": {"path": here, "write": "ask"}})
            self.assertEqual([r["used"] for r in settings.change({"folder": {"path": here, "write": ""}})["folders"]], [False, True])


class EverywhereTest(WikiTest):
    def test_no_files_for_the_ai(self) -> None:
        """AI への案内は、フックで渡す。PC にもプロジェクトにも、案内のファイルは置かない。"""
        a = self.world.pc("alice")
        def placed(folder: Path) -> list[str]:
            return sorted(n for p in folder.rglob("*") if (n := p.relative_to(folder).as_posix()).split("/")[0] not in (".git", ".llm-wiki"))
        a.project.joinpath(".llm-wiki.json").unlink()
        home, project = placed(a.home), placed(a.project)
        a.admin("settings", "--everywhere", "on", "--yes")
        self.assertIn("PC 全体", a.wiki("status"))
        a.write(evidence(), page())  # scope を決めていなくても、common に書ける
        a.admin("setup-project", "--scope", "render", "--yes")
        self.assertEqual((placed(a.home), placed(a.project)), (home, sorted([*project, ".llm-wiki.json"])))
        a.admin("settings", "--everywhere", "off", "--yes")
        self.assertEqual(placed(a.home), home)

    def test_a_project_without_a_scope(self) -> None:
        a = self.world.pc("alice")
        self.assertIn("決めない", a.admin("setup-project", "--write", "ask", "--yes"))
        self.assertEqual(json.loads(a.project.joinpath(".llm-wiki.json").read_text(encoding="utf-8")), {"wiki": self.world.url, "write": "ask"})
        with swapped(LLM_WIKI_HOME=str(a.home)):
            guide = setup.session_guide(a.project, "claude")
        self.assertIn("LLM Wiki を使う。", guide)
        self.assertNotIn("scope", guide)
        for args, want in (((), {"write": "ask"}), (("--write", "none"), {})):  # 省くと、今のまま。none なら、決めないに戻す
            a.admin("setup-project", *args, "--yes")
            self.assertEqual(json.loads(a.project.joinpath(".llm-wiki.json").read_text(encoding="utf-8")), {"wiki": self.world.url, **want})


class PersonFileTest(unittest.TestCase):
    def test_defaults(self) -> None:
        self.assertEqual(common.load_config()["candidate_days"], 14)


if __name__ == "__main__":
    unittest.main()
