# llm-wiki テンプレートの開発

このリポジトリは、LLM Wiki のテンプレートそのものを作る場所。ここ自体は vault ではない。

| 場所 | 中身 |
| --- | --- |
| `vault-template/` | vault の雛形。使う人が中身を新しいリポジトリにコピーする。**vault の規約はその中の `AGENTS.md`**。スキル 5 本と作業用 clone を管理する `wiki_vault.py` は、vault を marketplace として配るプラグイン `vault-template/.plugin/`(マニフェストは `vault-template/.claude-plugin/marketplace.json`) |
| `tests/` | `vault-template/scripts/` の `wiki_lint.py`・`wiki_update.py`・`wiki_search.py`・`setup.py` と、`vault-template/.plugin/scripts/wiki_vault.py` のテスト |

- vault の規約(`vault-template/AGENTS.md`)を変えたら、点検(`wiki_lint.py`)・スキル(`vault-template/.plugin/skills/`)・README が同じ変更で揃っているかを確かめる。規約の中身はスキルに写さない(スキルは「vault の AGENTS.md を読んで従う」だけにする)。
- 導入先の vault は、規約・スキル・設定・CI を自分で直して使う。テンプレートから導入先に写すのは `scripts/`・`.githooks/`・`.plugin/scripts/`・起動用のファイルだけ(`setup.py --update-scripts`)。スクリプトの直しはここで行い、テストを通す。
- `index.md` と `log.md` は `wiki_update.py` の生成物なので、`vault-template/` に置かない。
- テスト: `python -m unittest discover -s tests`。点検: `python vault-template/scripts/wiki_lint.py`。
- スクリプトは Python 3.10 以上の標準ライブラリだけで書く(使う人の PC に追加のインストールを求めない)。
- 機能を変えたら README.md(日本語)を同じ変更で直す。
