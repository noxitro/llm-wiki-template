---
name: wiki-submit
description: 「wiki を提出して」「wiki-submit」と頼まれたときだけ使う。LLM Wiki の vault の手元のコミットを、vault の設定(submit)に従って外に出す(GitHub の PR を作って点検が通れば自動でマージ、または push)。先頭に --vault <名前> を付けるとその vault だけを対象にする。
---

LLM Wiki の手元のコミットを外に出す。人がこのスキルを頼んだことが、push の承認になる。ほかのスキルや自動の書き込みからは push しない。

## vault の場所と設定

推測で探さず、次の順で決める。

1. 作業フォルダから親のフォルダへ順に `.llm-wiki.json` を探し、無ければ `~/.llm-wiki.json` を見る。どちらにも無ければ止まり、人に `/wiki-setup` を勧める。
2. そこに書かれたどれかの vault の `path` で `python <path>/scripts/setup.py --show <作業フォルダ>` を実行し、出力の JSON を読む。以降はこの JSON に従う。
   - `vaults.<名前>`: `path`(場所)・`found`(vault が見つかったか)・`role`・`submit`
3. 頼まれた文(スキルに渡された引数を含む)の先頭が `--vault <名前>` なら、その vault だけを対象にする。無ければ `found` が true のすべての vault が対象。
4. vault が作業フォルダの外にあって読めない(許可されない)ときは、vault を追加のディレクトリとして許可するよう人に伝えて止まる(Claude Code と Copilot CLI は `--add-dir <vault>`)。

## 手順

1. 対象の vault ごとに、`AGENTS.md`(規約)の「Submit」を読む。以降はその手順に従う。
2. `submit` が `none` の vault(多くは personal)は出さない。手元のコミットの件数だけを伝える。
3. 出す vault では、まず何を出すかを確かめる: 上流(`@{upstream}`、無ければ `<リモート>/<既定ブランチ>`)に無いコミットの件名と、変わるページの件数。出すものが無ければ、そう伝えて次の vault へ。
4. 規約の「Submit」のとおりに、取り込み → 競合の解決 → 機械の点検 → push(と PR の作成・自動マージの設定)を行う。
   - 点検のエラーは、出す前に直す。public の vault で個人の情報のエラーが出たら、伏せるか、その人だけに当てはまるなら personal の vault に移す。
   - 1 回で変わるページが `max_changed_pages` を超えたら出さずに止まり、人に伝える(分けて出すか、人が中身を確かめて決める)。
   - 競合の解決で片方の変更を落とさない。解決の中身は報告に書く。
   - push を強制しない(`--force` を使わない)。拒まれたら、取り込みからやり直す。
5. vault ごとに、出したもの(ブランチ・PR の URL・コミットの件数)と、出さなかったものとその理由を報告する。

自動マージは、vault のリポジトリの CI(機械の点検)が通ったときだけ行われる。CI の結果を待って見張ることはしない。
