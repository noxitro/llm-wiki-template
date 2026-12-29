# LLM Wiki

AI が作業の中で確かめた知見を溜め、次の作業で AI が読む場所です。ページも根拠も AI が書きます。

- 読む・書くのは、[llm-wiki プラグイン](https://github.com/noxitro/llm-wiki-template)のスキルです。このリポジトリを手元に clone したり、手で直したりする必要はありません。
- 使い始めるには、プラグインを入れて `wiki-setup` スキルを呼びます。
- 間違いを見つけたら、AI に「wiki の〇〇のページを直して」と頼んでください。

| 場所 | 中身 |
| --- | --- |
| `wiki/common/` | だれにでも当てはまる知見 |
| `wiki/<scope>/` | その scope の中でだけ成り立つ知見 |
| `wiki/raw/<年>/<月>/<日>/` | 根拠(コマンドの出力、ファイルと文書の抜粋)。後から変えない |
| `wiki.config.json` | この wiki だけの設定(種類と見出し・確定の条件・日数)。無ければプラグインの既定 |
| `wiki.rules.md` | この wiki だけの決まり。AI が読む。無くてよい |

設定と決まりは、`wiki-setup` スキルに頼んで変えます。
ページは [Open Knowledge Format](https://github.com/open-knowledge-format/open-knowledge-format) v0.3 の形です。
