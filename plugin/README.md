# llm-wiki プラグイン

LLM Wiki を読み書きするスキル 5 本を入れるプラグイン。Claude Code と GitHub Copilot CLI の両方で、同じフォルダのまま使える(どちらも `.claude-plugin/plugin.json` と `skills/<名前>/SKILL.md` を読む)。

| スキル | 頼み方 | vault に書くか |
| --- | --- | --- |
| `wiki-setup` | `/wiki-setup`「wiki の設定をして」 | 作業ディレクトリと `~/.llm-wiki.json` に設定を書く。personal の vault が無ければ作る |
| `wiki-query` | 「wiki に聞いて: 〜」 | 書かない |
| `wiki-ingest` | 「格納する知見はある?」「wiki に取り込んで」 | 書く(手元のコミットまで。vault の `approval` が `human` なら承認の後だけ) |
| `wiki-lint` | 「wiki を点検して」 | 書く(人の承認の後だけ) |
| `wiki-submit` | `/wiki-submit`「wiki を提出して」 | 手元のコミットを外に出す(vault の `submit` の設定に従う) |

1 組のスキルで、public の vault と personal の vault の両方を扱う。どのスキルも、先頭に `--vault <名前>` を付けるとその vault だけを対象にする。

スキルは vault の場所と scope を、vault の `scripts/setup.py --show <作業フォルダ>` の出力から読む。設定のファイル(`.llm-wiki.project.json`・`.llm-wiki.json`・`~/.llm-wiki.json`)は vault の `setup` が書く。規約の中身と vault ごとの違い(承認・提出の方法など)はスキルに書いておらず、vault の `AGENTS.md` と `llm-wiki.vault.json` を読んで従う。

導入の手順はリポジトリの [README](../README.md) の「2. プラグインを入れる」にある。
