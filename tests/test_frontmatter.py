from __future__ import annotations

import unittest

import helpers  # noqa: F401
from llm_wiki.frontmatter import Doc, Plain, YamlError, dicts_of, list_of, quote, strings_of, text_of


def doc(head: str, body: str = "本文\n") -> Doc:
    return Doc.parse(f"---\n{head}\n---\n{body}")


class ReadTest(unittest.TestCase):
    def test_reads_the_forms_we_write(self) -> None:
        d = doc('type: Finding\ntags: [build, "a, b"]\ngenerated: { by: "x/y", at: 2026-01-02T03:04:05Z }\nverified:\n  - { by: a, n: 1 }\n  - by: b\n    ok: true\n')
        self.assertEqual(d.get("type"), "Finding")
        self.assertEqual(d.get("tags"), ["build", "a, b"])
        self.assertEqual(d.get("generated"), {"by": "x/y", "at": "2026-01-02T03:04:05Z"})
        self.assertEqual(d.get("verified"), [{"by": "a", "n": 1}, {"by": "b", "ok": True}])

    def test_rejects_forms_it_cannot_read(self) -> None:
        for head in ("a: |\n  x", "a: [1", 'a: "x', "a: b: c", "a: &x 1", "a: 1\na: 2", " a: 1", "a: {b}", "a: @x", "a: x #c: d: e", "\ta: 1", "a: [[[[[[[[[[1]]]]]]]]]]"):
            with self.subTest(head=head):
                if head == "a: x #c: d: e":
                    self.assertEqual(doc(head).get("a"), "x")
                else:
                    self.assertRaises(YamlError, doc, head)

    def test_hostile_values_do_not_crash(self) -> None:
        for value in ("[" * 2000, "9" * 5000, '"\\ud83d"', "1e999", "{a: " * 500, "'" * 3001):
            with self.subTest(value=value[:10]):
                self.assertRaises(YamlError, doc, f"a: {value}")
        self.assertRaises(YamlError, doc, "a: " + "x" * 40000)

    def test_no_frontmatter(self) -> None:
        self.assertRaises(YamlError, Doc.parse, "# 見出し\n")
        self.assertRaises(YamlError, Doc.parse, "---\na: 1\n")


class WriteTest(unittest.TestCase):
    def test_unchanged_keys_keep_their_text(self) -> None:
        d = doc("z: 'x'   \ncustom:\n  a: 1 # c\ntitle: old")
        d.set("title", "新しい「題」: # \"x\"")
        text = d.render(("title",))
        self.assertIn("z: 'x'", text)
        self.assertIn("custom:\n  a: 1 # c", text)
        self.assertTrue(text.startswith("---\ntitle: "))
        self.assertEqual(Doc.parse(text).get("title"), "新しい「題」: # \"x\"")

    def test_round_trip_of_awkward_strings(self) -> None:
        for value in ("true", "123", "- x", "a: b", "\\n", "\n", "\u2028", "\x85", "\ufffe", "😀", "'", '"', "", " x ", "#", "null", "2026-01-01"):
            with self.subTest(value=value):
                d = Doc({"type": "x"}, "b")
                d.set("v", value)
                d.set("m", {"k": value})
                again = Doc.parse(d.render())
                self.assertEqual((again.get("v"), again.get("m")), (value, {"k": value}))

    def test_plain_values_with_commas_can_go_into_one_line(self) -> None:
        d = doc("sources:\n  - id: a\n    title: first, second\n    tags:\n      - x, y\n      - z")
        d.set("sources", [*dicts_of(d.get("sources")), {"id": "b"}])
        got = dicts_of(Doc.parse(d.render()).get("sources"))
        self.assertEqual((got[0]["title"], got[0]["tags"], got[1]["id"]), ("first, second", ["x, y", "z"], "b"))

    def test_setting_the_same_value_changes_nothing(self) -> None:
        d = doc("a: plain\nb: 1")
        before = d.render()
        d.set("a", "plain")
        d.set("b", 1)
        self.assertEqual(d.render(), before)
        d.set("b", True)
        self.assertIn("b: true", d.render())

    def test_quote_escapes_what_yaml_treats_as_breaks(self) -> None:
        self.assertEqual(quote("a\u2028b\x7f"), '"a\\u2028b\\u007f"')

    def test_readers_accept_loose_shapes(self) -> None:
        self.assertEqual(list_of(None), [])
        self.assertEqual(list_of("a"), ["a"])
        self.assertEqual(strings_of([Plain("a"), 1, None, True, " "]), ["a", "1"])
        self.assertEqual(dicts_of({"a": 1}), [{"a": 1}])
        self.assertEqual(text_of(5), "")


if __name__ == "__main__":
    unittest.main()
