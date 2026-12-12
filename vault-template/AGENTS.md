# この vault のリポジトリ

LLM Wiki の vault のリポジトリ。中身(`vault/`)と道具(`plugin/` など)を分けて置いている。

このファイルは、リポジトリ自体(規約・スクリプト・スキル・設定・CI)を直す人とエージェントのためのもの。**wiki を読み書きするだけなら、このファイルではなく `vault/AGENTS.md`(この vault 固有の決まり)と `plugin/schema.md`(共通の規約)を読む。**

## 構成

| 場所 | 中身 | 直す場所 |
| --- | --- | --- |
| `vault/wiki/`・`vault/raw/` | ページと根拠(OKF のバンドルの中身) | Ingest / Verify / Lint の手順で(`plugin/schema.md`) |
| `vault/AGENTS.md`・`vault/CLAUDE.md` | この vault 固有の決まり | この vault で、人が決めたときだけ |
| `vault/llm-wiki.vault.json` | vault の設定(役割・承認・提出・scope など) | この vault で、人が決めたときだけ |
| `vault/index.md`・`vault/log.md` | 一覧と履歴(生成物。git で管理しない) | 直さない(`plugin/scripts/wiki_update.py` が作る) |
| `plugin/schema.md` | 共通の規約(機械の点検と同じ版) | テンプレートで直して写す |
| `plugin/scripts/` | 点検・検索・生成・setup・作業用 clone の管理のスクリプト、設定の JSON Schema | テンプレートで直して写す |
| `.githooks/`・`setup.bat`・`setup.sh`・`update.bat`・`wiki-lint.bat`・`wiki-search.bat` | git のフックと起動用のファイル | テンプレートで直して写す |
| `plugin/skills/`・`plugin/.claude-plugin/`・`.claude-plugin/marketplace.json` | スキルとプラグインのマニフェスト | この vault で |
| `.github/` | CI(機械の点検) | この vault で |
| `AGENTS.md`・`CLAUDE.md`(ルート) | このファイル | この vault で |

「テンプレートで直して写す」ものは、この vault の元にしたテンプレートで直し、テンプレートの setup の `--update-scripts <作業フォルダ>` で写す。この vault で直すと、次に写したときに上書きされる。

## 変え方

上の表の `vault/wiki/`・`vault/raw/` 以外は、人が決めたときだけ変える。

- 変えるのは、プラグインの作業用 clone(`~/.llm-wiki/`)とは別に、人が手で clone した場所で、リモートの既定ブランチから始めて行う(`git clone` か、`git fetch` のあと `git worktree add ../<vault>-dev -b <ブランチ> origin/<既定ブランチ>`)。作業用 clone では Ingest が `wiki/pending` に書くので、そこから始めると、まだ出していないページが混ざる。
- 直す場所は上の表に従う。vault 固有の決まり・スキル・設定・CI は、この vault の使い方に合わせて直してよい。共通の規約とスクリプトを変えたいときは、テンプレートで直す。
- 人が確かめる PR で出す(`/wiki-submit` では出さない)。規約の変更に合わせてページも直す必要があるときは、同じ PR に入れてよい(人が確かめるので)。規約(`plugin/schema.md`・`vault/AGENTS.md`)やスクリプトを変えたコミットは `schema: ` で始める(`vault/log.md` に載る)。
- マージすれば、規約とスクリプトは、各 PC の次の `wiki_vault.py sync` で新しくなる。スキル(プラグイン)は、各 PC で `/plugin marketplace update <vault の名前>` のあと `/reload-plugins`(自動更新を有効にしていれば、次の起動で)新しくなる。古いままだと `sync` が `plugin_outdated` で知らせる。personal の vault の共通の規約とスクリプトは、setup の `--personal` でそろえる(`setup.py --show` が知らせる)。
