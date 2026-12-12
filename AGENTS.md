# llm-wiki テンプレートの開発

このリポジトリは、LLM Wiki のテンプレートそのものを作る場所。ここ自体は vault ではない。

| 場所 | 中身 |
| --- | --- |
| `vault-template/` | vault のリポジトリの雛形。使う人が中身を新しいリポジトリにコピーする。中身(ページ・根拠・vault 固有の決まり `AGENTS.md`・設定)は `vault-template/vault/`、道具は `vault-template/plugin/`。**共通の規約は `vault-template/plugin/schema.md`**。スキル 5 本は `plugin/skills/`、スクリプト(点検・生成・検索・setup・作業用 clone を管理する `wiki_vault.py`)は `plugin/scripts/`。vault を marketplace として配る(マニフェストは `vault-template/.claude-plugin/marketplace.json`) |
| `tests/` | `vault-template/plugin/scripts/` の `wiki_lint.py`・`wiki_update.py`・`wiki_search.py`・`setup.py`・`wiki_vault.py` のテスト |

- 共通の規約(`vault-template/plugin/schema.md`)を変えたら、点検(`wiki_lint.py`)・スキル(`vault-template/plugin/skills/`)・README が同じ変更で揃っているかを確かめる。規約の中身はスキルに写さない(スキルは「vault の規約を読んで従う」だけにする)。`vault-template/vault/AGENTS.md` は導入先が手で書く固有の決まりの雛形なので、共通の決まりを書かない。
- 導入先の vault は、vault 固有の決まり・スキル・設定・CI を自分で直して使う。テンプレートから導入先に写すのは `plugin/schema.md`・`plugin/scripts/`・`.githooks/`・起動用のファイルだけ(`setup.py --update-scripts`)。共通の規約とスクリプトの直しはここで行い、テストを通す。
- `index.md` と `log.md` は `wiki_update.py` の生成物なので、`vault-template/vault/` に置かない。
- テスト: `python -m unittest discover -s tests`。点検: `python vault-template/plugin/scripts/wiki_lint.py`。
- スクリプトは Python 3.10 以上の標準ライブラリだけで書く(使う人の PC に追加のインストールを求めない)。
- 機能を変えたら README.md(日本語)を同じ変更で直す。
