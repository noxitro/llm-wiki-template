"""wiki_search.py(ページの検索)のテスト。"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import time
import unittest

from helpers import PAGE, RAW, TEMPLATE, VaultCase, git, run

sys.path.insert(0, str(TEMPLATE / "plugin" / "scripts"))
spec = importlib.util.spec_from_file_location("wiki_search", TEMPLATE / "plugin" / "scripts" / "wiki_search.py")
wiki_search = importlib.util.module_from_spec(spec)
sys.modules["wiki_search"] = wiki_search  # dataclass が自分のモジュールを引くので、先に登録する
spec.loader.exec_module(wiki_search)

SCOPES = {"project": {"unity": "Unity", "ue5": "UE5"}, "role": {"ta": "TA"}}


def page(title: str, description: str, tags: str = "[build]", extra: str = "", body: str = "本文。", status: str = "stable") -> str:
    return (PAGE
            .replace("status: stable", f"status: {status}")
            .replace("title: SDK のリンクに要るライブラリ", f"title: {title}")
            .replace("description: SDK 3.2 の静的リンクには foo.lib と bar.lib が要る。", f"description: {description}")
            .replace("tags: [build]", f"tags: {tags}" + (f"\n{extra}" if extra else ""))
            .replace("# SDK のリンクに要るライブラリ", f"# {title}")
            .replace("- 確かめた日と環境: 2026-10-26", body))


class TokenizeTest(unittest.TestCase):
    def test_tokens(self):
        self.assertEqual(wiki_search.tokenize("描画処理"), ["描画", "画処", "処理"])
        self.assertEqual(wiki_search.tokenize("LoadAsset"), ["loadasset", "load", "asset"])
        self.assertEqual(wiki_search.tokenize("max_changed_pages"), ["max_changed_pages", "max", "changed", "pages"])
        self.assertEqual(wiki_search.tokenize("ＬＮＫ２０１９"), ["lnk2019", "lnk", "2019"], "全角は半角にそろえる")

    def test_query_drops_particles_but_keeps_hiragana_words(self):
        self.assertEqual(wiki_search.query_tokens(["描画の処理"]), ["描画", "処理"])
        self.assertEqual(wiki_search.query_tokens(["ふるまい"]), ["ふる", "るま", "まい"])
        self.assertEqual(wiki_search.query_tokens(["where is the buffer"]), ["buffer"])


class SearchTest(VaultCase):
    def setUp(self) -> None:
        super().setUp()
        self.settings(scopes=SCOPES)
        self.write("raw/2026-10-26-sdk-link.md", RAW)
        self.write("wiki/build/link.md", page("SDK のリンクに要るライブラリ", "静的リンクには foo.lib と bar.lib が要る。",
                                              extra="keywords: [LNK2019, 未解決の外部シンボル]"))
        self.write("wiki/build/unity.md", page("Unity のビルドが遅い", "Unity のビルドはキャッシュで速くなる。", "[build, unity]"))
        self.write("wiki/build/ue5.md", page("UE5 のビルドが遅い", "UE5 のビルドは共有キャッシュで速くなる。", "[build, ue5]"))
        self.write("wiki/build/old.md", page("古いビルドの手順", "前の版のビルドの手順。", status="deprecated"))
        self.write("wiki/build/body.md", page("本文にだけ語がある", "説明。", body="ここに FooBarBaz と書く。"))

    def search(self, *args: str, root=None, env=None) -> str:
        script = (root or self.vault) / "plugin" / "scripts" / "wiki_search.py"
        result = run(sys.executable, str(script), *args, env={"LLM_WIKI_HOME": str(self.home), **(env or {})})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    def search_json(self, *args: str, root=None) -> dict:
        return json.loads(self.search("--json", *args, root=root))

    def rels(self, data: dict) -> list[str]:
        return [hit["rel"] for hit in data["hits"]]

    def test_keywords_find_a_page_by_another_name(self):
        for word in ("LNK2019", "未解決の外部シンボル", "lnk2019"):
            with self.subTest(word=word):
                self.assertEqual(self.rels(self.search_json(word))[0], "wiki/build/link.md")

    def test_title_ranks_above_body(self):
        self.write("wiki/build/title.md", page("FooBarBaz の使い方", "説明。"))
        self.assertEqual(self.rels(self.search_json("FooBarBaz"))[:2], ["wiki/build/title.md", "wiki/build/body.md"])

    def test_identifier_parts_match(self):
        self.assertIn("wiki/build/body.md", self.rels(self.search_json("bar")))

    def test_deprecated_is_hidden_unless_asked(self):
        data = self.search_json("手順")
        self.assertNotIn("wiki/build/old.md", self.rels(data))
        self.assertEqual(data["deprecated"], 1)
        self.assertIn("wiki/build/old.md", self.rels(self.search_json("手順", "--include-deprecated")))

    def test_scope_filters_tagged_pages_and_keeps_common_ones(self):
        data = self.search_json("ビルド", "--scope", "unity")
        self.assertIn("wiki/build/unity.md", self.rels(data))
        self.assertNotIn("wiki/build/ue5.md", self.rels(data))
        self.assertEqual(data["outside_scope"], 1)
        self.assertIn("wiki/build/ue5.md", self.rels(self.search_json("ビルド", "--scope", "unity", "--all-scopes")))

    def test_index_follows_changes_without_hooks(self):
        self.assertEqual(self.rels(self.search_json("ZZZ新語")), [])
        self.write("wiki/build/new.md", page("ZZZ新語のページ", "説明。"))
        self.assertEqual(self.rels(self.search_json("ZZZ新語")), ["wiki/build/new.md"])
        time.sleep(0.01)
        self.write("wiki/build/new.md", page("別の題名", "説明。"))
        self.assertEqual(self.rels(self.search_json("ZZZ新語")), [])
        (self.vault / "vault/wiki/build/link.md").unlink()
        self.assertEqual(self.rels(self.search_json("LNK2019")), [])

    def test_scan_gives_the_same_order(self):
        for words in (["LNK2019"], ["ビルド", "キャッシュ"], ["FooBarBaz"]):
            with self.subTest(words=words):
                self.assertEqual(self.rels(self.search_json(*words, "--no-index")), self.rels(self.search_json(*words)))

    def test_cache_is_not_part_of_the_bundle(self):
        self.search("ビルド")
        self.assertTrue((self.vault / ".cache" / "wiki-search.sqlite").is_file())
        git(self.vault, "init", "-q")
        self.assertEqual(git(self.vault, "check-ignore", "-q", ".cache/wiki-search.sqlite").returncode, 0)
        result = self.lint()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertNotIn(".cache", result.stdout, "索引は OKF のバンドルに入らない")

    def test_human_output(self):
        out = self.search("LNK2019")
        self.assertIn("1. SDK のリンクに要るライブラリ — wiki/build/link.md (stable / ◎) #build", out)
        self.assertIn("   静的リンクには foo.lib と bar.lib が要る。", out)
        self.assertIn("当たりなし", self.search("存在しない語ですよ"))

    def test_work_searches_global_and_personal_with_scope(self):
        work = self.tmp / "app"
        work.mkdir()
        git(work, "init", "-q")
        personal = self.tmp / "personal"
        self.assertEqual(self.setup_script(str(work), "--scope", "unity").returncode, 0)
        self.assertEqual(self.setup_script("--personal", str(personal)).returncode, 0)
        self.write("wiki/env/mine.md", page("自分の PC のビルドの設定", "手元の設定。", "[env]"), personal)

        data = self.search_json("--work", str(work), "ビルド")
        self.assertEqual(data["scope"], ["unity"])
        found = {(hit["vault"], hit["rel"]) for hit in data["hits"]}
        self.assertIn(("my-wiki", "wiki/build/unity.md"), found)
        self.assertIn(("personal", "wiki/env/mine.md"), found)
        self.assertNotIn(("my-wiki", "wiki/build/ue5.md"), found)
        self.assertIn("[personal] wiki/env/mine.md", self.search("--work", str(work), "ビルド"))


class LintKeywordsTest(VaultCase):
    def setUp(self) -> None:
        super().setUp()
        self.write("raw/2026-10-26-sdk-link.md", RAW)

    def test_keywords_must_be_a_list(self):
        self.write("wiki/build/sdk-link.md", page("SDK のリンク", "説明。", extra="keywords: LNK2019"))
        self.assertFinding(self.lint(), "ERROR", "keywords が [a, b] の形の一覧でない")

    def test_same_title_is_warned(self):
        self.write("wiki/build/a.md", page("SDK のリンク", "説明。"))
        self.write("wiki/sdk/b.md", page("ＳＤＫ の リンク", "説明。"))
        self.assertFinding(self.lint(), "WARN", "題名が wiki/build/a.md と同じ")


if __name__ == "__main__":
    unittest.main()
