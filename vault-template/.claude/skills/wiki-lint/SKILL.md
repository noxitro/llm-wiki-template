---
name: wiki-lint
description: 「wiki を点検して」「wiki の lint」と頼まれたときだけ使う。LLM Wiki を機械の点検と意味の点検の 2 層で点検し、結果を表で報告して、承認された項目だけを直す。先頭に --vault <名前> を付けると既定以外の vault を対象にする。コードの lint とは無関係。
---

LLM Wiki を点検する。対象は `default` の vault(`--vault` の指定があればその vault)。

## vault の場所と設定

推測で探さず、次の順で決める。

1. 作業フォルダから親のフォルダへ順に `.llm-wiki.json` を探し、無ければ `~/.llm-wiki.json` を見る。どちらにも無ければ止まり、人に `/wiki-setup` を勧める。
2. そこに書かれたどれかの vault の `path` で `python <path>/scripts/setup.py --show <作業フォルダ>` を実行し、出力の JSON を読む。以降はこの JSON に従う。
   - `default`: 作業フォルダの既定の vault(public)/ `personal`: personal の vault の名前の一覧 / `scope.effective`: 使う scope
   - `vaults.<名前>`: `path`(場所)・`found`(vault が見つかったか)・`role`・`approval`・`submit`・`outdated`(personal だけ)・`skills_missing`(public だけ)
3. 頼まれた文(スキルに渡された引数を含む)の先頭が `--vault <名前>` なら、その vault だけを対象にする。残りが本来の依頼になる。
4. `found` が false の vault は使わず、人に伝える(vault のフォルダを動かしたなら `/wiki-setup` をやり直す)。
5. vault が作業フォルダの外にあって読めない(許可されない)ときは、vault を追加のディレクトリとして許可するよう人に伝えて止まる(Claude Code と Copilot CLI は `--add-dir <vault>`)。シェルで無理に読み書きしにいかない。
6. personal の vault の `outdated` が true なら、その vault の規約とスクリプトが public より古い。作業は続けてよいが、人に `python <public の vault の path>/scripts/setup.py --personal <personal の vault の path>` で揃えるよう伝える。
7. public の vault の `skills_missing` に名前があれば、vault を pull して増えたスキルのリンクがまだ無い。人に `python <その vault の path>/scripts/setup.py --skills` を勧める。

## 手順

1. vault の `AGENTS.md`(規約)を読む。以降はその規約に従う。
2. vault で `python scripts/wiki_update.py` を実行し、`index.md` と `log.md` を最新にする。
3. **機械の点検**: vault で `python scripts/wiki_lint.py` を実行し、出力をそのまま受け取る。結果を自分の判断で言い換えたり、エラーを見逃したりしない。
4. **意味の点検**: 規約の「Lint」の 2 に挙げた項目を見る。
   - 本文と根拠の突き合わせは、できればサブエージェントなど、そのページを書いていない別のエージェントにやらせる。渡すのはページと `sources` の根拠ファイルだけにし、自分の結論は渡さない。
   - 「要再確認」のページ(`watch` の題材が変わった、`stale_after` を過ぎた)は、根拠を取り直して今も成り立つかを確かめる(コマンドを実行する・ファイルを開き直す・文書を開く)。
5. 結果を表で人に報告する: 種類 / 対象 / 内容 / 直し方の案。**ここで止まり、人の承認を待つ。承認の前に vault へ書かない**。
6. 承認された項目だけを、規約の「Lint」の 3 のとおりに直す。
7. 機械の点検をもう一度通し(エラー 0)、規約の「git」に従ってコミットする(`lint: <概要>`)。push はしない(外に出すのは `/wiki-submit`)。

「知識の穴」や「次に聞くべき問い」は wiki に書かず、報告に挙げるだけにする。
