---
name: wiki-submit
description: 「wiki を提出して」「wiki-submit」と頼まれたときだけ使う。LLM Wiki の vault のまだ出していないコミット(wiki/pending)を、vault の設定(submit)に従って外に出す(GitHub の PR を作って点検が通れば自動でマージ、または push)。先頭に --vault <名前> を付けるとその vault だけを対象にする。
---

LLM Wiki のまだ出していないコミットを外に出す。人がこのスキルを頼んだことが、push の承認になる。ほかのスキルや自動の書き込みからは push しない。

## vault の用意

以下、`<wv>` は `python "${CLAUDE_SKILL_DIR}/../../scripts/wiki_vault.py"`(このプラグインのスクリプト)。`${CLAUDE_SKILL_DIR}` が置き換わっていないハーネスでは、`~/.llm-wiki.json` の vault の `path` の `plugin/scripts/wiki_vault.py` を使い、それも無ければこの SKILL.md のあるフォルダから 2 つ上の `scripts/wiki_vault.py` を使う。

1. `<wv> sync` を実行し、出力の JSON を読む。`vaults[]` の `error` はそのまま人に伝える。`leftovers`(前に書きかけて残った worktree)があれば、出す前に人に伝える(その中身は `wiki/pending` に入っていないので、今回は出ない)。
2. 頼まれた文(スキルに渡された引数を含む)の先頭が `--vault <名前>` なら、その vault だけを対象にする。無ければ、`sync` が返した vault のうち `pending` が 1 以上のものが対象。
3. 対象の vault の `path` の `vault/llm-wiki.vault.json` で `submit` を見る。personal の vault(`role: personal`)は出さない。

## 手順

1. 対象の vault ごとに、`plugin/schema.md`(共通の規約)の「Submit」と「競合の解決」と、`vault/AGENTS.md`(vault 固有の決まり)を読む。以降はその手順に従う。
2. `submit` が `none` の vault は出さない。まだ出していないコミットの件数(`pending`)だけを伝える。
3. 出す vault では `<wv> submit-prepare --vault <名前>` を実行する。
   - `state: nothing`: 出すものが無い。そう伝えて次の vault へ。
   - `state: conflict`: 規約の「競合の解決」で直す。片方の変更を落とさない。解決の中身は報告に書く。
   - 返された `path` が提出用の worktree。中へ `cd` せず、`git -C <path>` と絶対パスで扱う。
4. 出すものを確かめる: 返された `commits`(コミットの件名)と、変わるページの件数。それらのコミットが `vault/wiki/` と `vault/raw/` の外(規約・スクリプト・スキル・設定など)に触れていたら、その vault は出さずに止まり、人に伝える(人が確かめる PR で別に出すもの)。
5. 返された `lint` の引数を付けて `python <path>/plugin/scripts/wiki_lint.py <lint の引数>` を実行する。
   - エラーは出す前に直し(直したら `git -C <path> commit`)、点検を通し直す。global の vault で個人の情報のエラーが出たら、伏せるか、その人だけに当てはまるなら personal の vault に移す。
   - 1 回で変わるページが `max_changed_pages` を超えたら出さずに止まり、人に伝える(人が中身を確かめて決める)。
6. 規約の「Submit」のとおりに push する(`pull-request` なら、返された `branch` に短い名前を足したブランチで push し、PR の作成と自動マージの設定まで)。PR を作る `gh` には `--repo <owner>/<repo>`(vault の URL から)を付ける。
   - push を強制しない(`--force` を使わない)。拒まれたら、`<wv> discard <path>` で worktree を外し、`submit-prepare` からやり直す。
7. push できたら `<wv> submit-done <path>` を実行する。出さないと決めたときは `<wv> discard <path>`(`wiki/pending` はそのまま残る)。
8. vault ごとに、出したもの(ブランチ・PR の URL・コミットの件数)と、出さなかったものとその理由を報告する。

自動マージは、vault のリポジトリの CI(機械の点検)が通ったときだけ行われる。CI の結果を待って見張ることはしない。マージされたあとの `sync` が、手元の `wiki/pending` を片付ける。
