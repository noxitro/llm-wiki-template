---
name: wiki-lint
description: 「wiki を点検して」「wiki の lint」と頼まれたときだけ使う。LLM Wiki を機械の点検と意味の点検の 2 層で点検し、結果を表で報告して、承認された項目だけを直す。先頭に --vault <名前> を付けると既定以外の vault を対象にする。コードの lint とは無関係。
---

LLM Wiki を点検する。対象は `default` の vault(`--vault` の指定があればその vault)。

## vault の用意

推測で探さず、次の順で決める。以下、`<wv>` は `python "${CLAUDE_SKILL_DIR}/../../scripts/wiki_vault.py"`(このプラグインのスクリプト)。`${CLAUDE_SKILL_DIR}` が置き換わっていないハーネスでは、`~/.llm-wiki.json` の vault の `path` の `plugin/scripts/wiki_vault.py` を使い、それも無ければこの SKILL.md のあるフォルダから 2 つ上の `scripts/wiki_vault.py` を使う。

1. `<wv> sync` を実行し、出力の JSON を読む。vault の作業用 clone(`~/.llm-wiki/vaults/<名前>/`)が無ければ作り、あれば fetch して読む位置を新しくする。`vaults[]` の各項目:
   - `error`: その vault は使えない。そのまま人に伝える(clone できないときは、git の資格情報を用意してもらう: `gh auth login` のあと `gh auth setup-git`)。
   - `fetched` が false: 手元にある分で続け、最新でないかもしれないことを伝える(`fetch_error` に理由)。
   - `read.dirty`: 読む用の作業ツリーが手で変えられていて、読む位置を新しくできなかった(`read.checkout_error` も同じ)。中身(変わったファイル)を人に伝える。そこは読むためだけの場所なので、変更が要らなければ人が戻す。
   - `plugin_outdated` が true: このスキルが vault の最新より古い。作業は続けてよいが、人に `/plugin marketplace update <vault の名前>` と `/reload-plugins` を勧める。
   - `leftovers`: 前に書きかけて残った worktree(`path`・`state`)。人に伝え、続きを書くか消すかを聞く。消すのは承認を得てから `<wv> discard <path>`。
   - `conflict` が true(`behind` はリモートの新しいコミットの件数): まだ出していないコミットが、リモートの最新と競合している。人に `/<vault の名前>:wiki-submit` を勧める。`submit_soon` が true なら、出していないページが上限に近いので、同じく提出を勧める。
   - `read.rescued`: 読む用の作業ツリーで直接コミットされていたので、そのブランチに退けた。人に伝える。
2. 作業フォルダの設定を読む: `python <sync が返した path>/plugin/scripts/setup.py --show <作業フォルダ>` の JSON。以降はこの JSON に従う。
   - `default`: 作業フォルダの既定の vault(global)/ `personal`: personal の vault の名前の一覧 / `scope.effective`: 使う scope
   - `vaults.<名前>`: `path`(vault のリポジトリの場所)・`bundle`(その中のページと根拠の場所 `vault/`)・`schema`・`rules`(規約)・`found`・`role`・`approval`・`submit`・`outdated`(personal だけ)・`managed`(global だけ)
   - `default` が無ければ、作業フォルダが紐づいていない。読むことは sync した vault でできるが、人に `/<vault の名前>:wiki-setup` を勧める。
3. 頼まれた文(スキルに渡された引数を含む)の先頭が `--vault <名前>` なら、その vault だけを対象にする。残りが本来の依頼になる。
4. `found` が false の vault は使わず、人に伝える。global の vault の `managed` が false なら、作業フォルダが前の形(手で clone した場所)を指している。人に `/<vault の名前>:wiki-setup` のやり直しを勧める。
5. vault が作業フォルダの外にあって読めない(許可されない)ときは、`~/.llm-wiki`(と personal の vault)を追加のディレクトリとして許可するよう人に伝えて止まる(Claude Code と Copilot CLI は `--add-dir`)。シェルで無理に読み書きしにいかない。
6. personal の vault の `outdated` が true なら、その vault の規約とスクリプトが global より古い。作業は続けてよいが、人に `python <global の vault の path>/plugin/scripts/setup.py --personal <personal の vault の path>` で揃えるよう伝える。

## 書く場所

global の vault の `path` は**読むためだけ**の作業用 clone。そこで書かない・コミットしない(規約の「手元の形」)。

1. 書く vault ごとに `<wv> begin --vault <名前>` を実行する。`path` が書く場所(リポジトリ全体)、`bundle` がその中のページと根拠の場所(`<path>/vault/`)、`lint` が点検に付ける引数。personal の vault は `mode: direct` で、その vault の場所が返る。
2. 書く場所の中へ `cd` しない。ファイルは絶対パスで読み書きし、git は `git -C <書く場所>`、点検は `python <書く場所>/plugin/scripts/wiki_lint.py <lint の引数>` で実行する。
3. コミットしたら `<wv> end <書く場所>` を実行する(`mode: direct` のときは要らない)。
   - `state: conflict`: ほかのセッションの書き込みと競合し、書く場所は rebase の途中で残っている(`files` が競合したファイル)。規約の「競合の解決」で直し、`git -C <書く場所> add` のあと `git -C <書く場所> -c core.editor=true rebase --continue` で続けて、もう一度 `end` する。直し方が決まらなければ、`git -C <書く場所> rebase --abort` で戻して人に伝える(書いたものは残り、あとで `end` をやり直せる)。
   - ほかの `error`: 書く場所は残っているので、そのまま人に伝える。

## 手順

1. vault の規約(`plugin/schema.md` の共通の規約と、`vault/AGENTS.md` の vault 固有の決まり。場所は `setup.py --show` の `schema` と `rules`)を読む。以降はその規約に従う。
2. `python <vault の path>/plugin/scripts/wiki_update.py` を実行し、`vault/index.md` と `vault/log.md` を最新にする。
3. **機械の点検**: `python <vault の path>/plugin/scripts/wiki_lint.py` を実行し、出力をそのまま受け取る(global の vault では `--base origin/<既定ブランチ>` を付け、まだ出していないコミットも比べる)。結果を自分の判断で言い換えたり、エラーを見逃したりしない。
4. **意味の点検**: 規約の「Lint」の 2 に挙げた項目を見る。
   - 本文と根拠の突き合わせは、できればサブエージェントなど、そのページを書いていない別のエージェントにやらせる。渡すのはページと `sources` の根拠ファイルだけにし、自分の結論は渡さない。
   - 「要再確認」のページ(`watch` の題材が変わった、`stale_after` を過ぎた)は、根拠を取り直して今も成り立つかを確かめる(コマンドを実行する・ファイルを開き直す・文書を開く)。
5. 結果を表で人に報告する: 種類 / 対象 / 内容 / 直し方の案。**ここで止まり、人の承認を待つ。承認の前に vault へ書かない**。
6. 承認された項目だけを、上の「書く場所」で得た場所で、規約の「Lint」の 3 のとおりに直す。
7. その場所で機械の点検をもう一度通し(エラー 0)、規約の「git」に従ってコミットし(`lint: <概要>`)、`<wv> end <書く場所>`。push はしない(外に出すのは `/<vault の名前>:wiki-submit`)。

「知識の穴」や「次に聞くべき問い」は wiki に書かず、報告に挙げるだけにする。
