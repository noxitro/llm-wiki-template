from __future__ import annotations

import unittest

from helpers import MARK, evidence, page, section
from llm_wiki.common import WikiError
from llm_wiki.draft import SAMPLE_MARK, decode, merge, missing, new_mark, parse, split_list


def text(*parts: str, end: str = "end", first: str = f"===== {MARK} draft あ") -> str:
    return "\n".join([first, *parts, f"===== {MARK} {end}", ""])


class ParseTest(unittest.TestCase):
    def test_reads_sections(self) -> None:
        got = parse(text(evidence(), page(tags="[a, 'b']"), section("verify", "/common/x.md", base="1", evidence="log")))
        self.assertEqual(got.problems, [])
        self.assertEqual([s.key for s in got.sections], [("evidence", "log"), ("page", "wiki/common/build/foo.md"), ("verify", "wiki/common/x.md")])
        self.assertEqual(got.sections[1].list("tags"), ["a", "b"])
        self.assertEqual(got.sections[0].body, "> build\nerror LNK2019")

    def test_text_that_looks_like_a_section_stays_text(self) -> None:
        body = "===== retire common/a\n===== 7c2e90b5 page common/b\n=====\nEOF\n---\n===== test session starts ====="
        got = parse(text(evidence(body=body)))
        self.assertEqual(got.problems, [])
        self.assertEqual((len(got.sections), got.sections[0].body), (1, body))

    def test_a_typo_in_a_section_line_is_an_error(self) -> None:
        for line in (f"===== {MARK} Page common/a", f"====== {MARK} page common/a", f"===== {MARK} page", f"===={MARK} end"):
            with self.subTest(line=line):
                self.assertTrue(parse(text(evidence(), line)).problems)

    def test_a_cut_draft_is_an_error(self) -> None:
        whole = text(evidence(), page())
        self.assertTrue(any("途中で切れて" in p for p in parse(whole[:whole.rindex("=====")]).problems))

    def test_broken_encoding_is_an_error(self) -> None:
        self.assertTrue(any("$OutputEncoding" in p for p in parse(text(evidence(), first=f"===== {MARK} draft ?")).problems))
        self.assertRaises(WikiError, decode, "あ".encode("cp932"))
        self.assertEqual(decode("\ufeffa\r\nb".encode("utf-8")), "a\nb")

    def test_a_file_that_is_not_a_draft_is_not_shown(self) -> None:
        got = "".join(parse("machine example.com login bob").problems)
        self.assertIn("1 行目", got)
        self.assertNotIn("bob", got)
        self.assertIn("=====7c2e", "".join(parse("=====7c2e90b4 draft あ").problems))

    def test_only_issued_marks_are_taken(self) -> None:
        """見本や自作の合い言葉だと、根拠に貼った文書の中の区切りが、AI の区切りとして読まれうる。"""
        for mark in (SAMPLE_MARK, "zzzzzzzz"):
            with self.subTest(mark=mark):
                got = parse(text(evidence(), page()).replace(MARK, mark))
                self.assertIn("見本か、自分で作ったもの", "".join(got.problems))
                self.assertEqual(got.sections, [])
        self.assertEqual(parse(text(evidence(), page()).replace(MARK, new_mark())).problems, [])

    def test_wrong_heads(self) -> None:
        for bad in (section("page", "common/a", nope="1"), f"===== {MARK} page common/a\ntitle: a\ntitle: b", f"===== {MARK} page common/a\n本文を先に書いた", evidence("Bad_Name"),
                    section("verify", "common/a") + "\n---\nx", section("seen", "common/a") + "\n" + section("seen", "common/a")):
            with self.subTest(bad=bad):
                self.assertTrue(parse(text(bad)).problems)
        self.assertTrue(parse("").problems)
        self.assertTrue(parse(text()).problems)

    def test_missing_items(self) -> None:
        got = parse(text(section("evidence", "log", title="a"), section("retire", "common/a", base="1")))
        self.assertEqual(got.problems, [])
        self.assertEqual(len(missing(got.sections[0])), 2)
        self.assertEqual(len(missing(got.sections[1])), 1)

    def test_lists(self) -> None:
        self.assertEqual(split_list("a, b、c，a"), ["a", "b", "c"])
        self.assertEqual(split_list(""), [])


class MergeTest(unittest.TestCase):
    def test_only_the_sent_sections_change(self) -> None:
        old = parse(text(evidence(), page(), section("seen", "common/x", base="1"))).sections
        new = parse(text(page(body=None, title="別の題"), f"===== {MARK} remove seen common/x", evidence("two")))
        got = merge(old, new)
        self.assertEqual([s.key for s in got], [("evidence", "log"), ("page", "wiki/common/build/foo.md"), ("evidence", "two")])
        self.assertEqual((got[1].head["title"], got[1].body), ("別の題", old[1].body))

    def test_items_given_one_by_one_add_up(self) -> None:
        """本文の無い区切りは、前の分に本文が無くても、書いてある項目だけを差し替える。"""
        old = parse(text(section("page", "common/x", base="1", tags="a, b"), section("evidence", "log", title="t"), section("verify", "common/y", base="1", evidence="log"))).sections
        got = merge(old, parse(text(section("page", "common/x", description="d", tags="c"), section("evidence", "log", url="u"), section("verify", "common/y", base="2"))))
        self.assertEqual([s.head for s in got], [{"base": "1", "tags": "c", "description": "d"}, {"title": "t", "url": "u"}, {"base": "2"}])

    def test_the_text_after_the_items(self) -> None:
        """項目だけを先に渡し、後から本文を渡しても、項目は残る。両方に本文があれば、丸ごと置き換わる。"""
        old = parse(text(section("page", "common/x", tags="a", title="t"))).sections
        got = merge(old, parse(text(section("page", "common/x", tags="b") + "\n---\n本文")))
        self.assertEqual([(s.head, s.body) for s in got], [({"tags": "b", "title": "t"}, "本文")])
        got = merge(got, parse(text(section("page", "common/x", tags="c") + "\n---\n別")))
        self.assertEqual([(s.head, s.body) for s in got], [({"tags": "c"}, "別")])

    def test_a_section_taken_back_and_sent_again_starts_over(self) -> None:
        old = parse(text(evidence(), page(tags="old"))).sections
        got = merge(old, parse(text(f"===== {MARK} remove page common/build/foo", section("page", "common/build/foo", base="1"))))
        self.assertEqual([(s.key, s.head, s.body is None) for s in got][1:], [(("page", "wiki/common/build/foo.md"), {"base": "1"}, True)])

    def test_more(self) -> None:
        self.assertTrue(parse(text(evidence(), end="more")).more)


if __name__ == "__main__":
    unittest.main()
