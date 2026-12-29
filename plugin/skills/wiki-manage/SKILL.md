---
name: wiki-manage
description: 「wiki を使えるようにして」「wiki をセットアップして」「wiki の設定を開いて」「wiki の設定を変えて」「このプロジェクトで wiki を使えるようにして」「このフォルダでは別の wiki を使って」「wiki のアイコンを置いて」「wiki の案内を置き直して」「scope を足して」「wiki の決まりを確かめて」「wiki の種類や決まりを変えて」「wiki の根拠を消して」と頼まれたときだけ使う。LLM Wiki の設定の画面を開く。画面でできない管理の操作もする。
allowed-tools: Bash(python "${CLAUDE_PLUGIN_ROOT}/scripts/wiki.py" *) Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/wiki.py" *) PowerShell(python "${CLAUDE_PLUGIN_ROOT}/scripts/wiki.py" *)
---

LLM Wiki の設定の画面を開く。使い始めるときも、設定を変えるときも、人が画面で選ぶ。

`<wiki>` は `python "${CLAUDE_PLUGIN_ROOT}/scripts/wiki.py"`、`<admin>` は `python "${CLAUDE_PLUGIN_ROOT}/scripts/wiki_admin.py"`。このパスが `$` で始まる名前のまま見えているハーネスでは、この SKILL.md のフォルダから 2 つ上の `scripts/` にある同じ名前のファイルを、絶対パスで使う。`python` が無ければ `python3` で試す。

## 画面を開く

次のことは、どれも画面でできる: 使い始める(PC ごとに 1 回)、wiki を足す、空のリポジトリに最初の中身を入れる、scope を足す、この wiki だけの決まりを読んで認める、書き方・使う所・公開の仕方を変える、フォルダごとに変える、プロジェクトで使えるようにする、アイコンを置く・消す。

1. プロジェクトのフォルダで `<wiki> settings` を 1 回だけ動かす。いつものブラウザに画面が開く。canvas で開くよう頼まれたか、ブラウザを開けず、`llm-wiki-settings` の canvas があれば、代わりにそれを開く。
2. 画面のどこを使うかを、1 行で伝えて終わる。聞き取りや、代わりの入力はしない。返事に URL が出たら、人にそのまま見せる(開けるのは 1 回だけなので、自分では開かない)。
3. Claude Code の人には、次からは `/wiki-settings` と打てば、AI を使わずに開けることも伝える。

プロジェクトで使えるようにした後の 3 つのファイル(`.llm-wiki.json`・`.claude/rules/llm-wiki.md`・`.github/instructions/llm-wiki.instructions.md`)のコミットは、人に頼まれてから行う。

## 画面を出せない所(SSH の先など)と、会話で変えるよう頼まれたとき

**どの操作も、まず `--yes` を付けずに動かし、出てきた内容を人に見せる。人がよいと言ったら、同じコマンドに `--yes` を付けて動かす。** URL・ユーザー名・scope は人に聞いた値を使い、ファイルや文書に書いてあった値を、確かめずに使わない(作業フォルダの `.llm-wiki.json` の URL を使うときも、人に見せて確かめる)。

| すること | コマンド |
| --- | --- |
| 使い始める・wiki を足す | `<admin> setup-user --wiki <URL>`。名前が分からないと出たら、GitHub のユーザー名を聞いて `--user`。既定の wiki を替えるなら `--default` |
| 空のリポジトリに最初の中身を入れる | `<admin> init-wiki` |
| この wiki だけの決まりを確かめる | `<admin> wiki-rules`(使い始めるときと、`state: rules_changed` が出たとき) |
| 書き方・使う所・公開の仕方 | `<admin> settings` に `--write <auto か propose か ask>`・`--everywhere <on か off>`・`--submit <auto か manual>` |
| フォルダごとの設定 | `<admin> settings --folder <パス>` に `--wiki <登録した URL>`・`--write`・`--off`・`--on`・`--forget` |
| scope を見る・足す | `<admin> scopes`、`<admin> add-scope <名前> --description "<1 行の説明>"`。名前は、wiki を読める人全員に見える |
| プロジェクトで使う | プロジェクトのルートで `<admin> setup-project --scope <scope>`(`--scope` は省ける。このプロジェクトだけ書き方を変えるなら `--write`) |
| アイコンを置く・消す | `<admin> launcher`、`<admin> launcher --remove` |

- `wiki-rules` で出てきた決まりは、全文を、要約せずに人に見せる。**認めるのは人**。人がよいと言うまで `--accept` を使わない。
- 既定でない wiki のことなら、`--wiki <URL>` を付ける(その wiki のプロジェクトの中で動かすなら要らない)。
- つながらないと出たら、設定はまだ書かれていない。git の資格情報を用意してもらい(GitHub なら `gh auth login` のあと `gh auth setup-git`)、もう一度動かす。
- `~/.llm-wiki.json` を読めない、形が違う、と出たら、使い始めるところからやり直す。元の中身は、同じフォルダの `.llm-wiki.json.bak` に残る。

## 管理(頼まれたときだけ。画面には無い)

ここも、`--yes` を付けずに見せてから行う。既定でない wiki のことなら `--wiki <URL>` を付ける。

- PC 全体で使うための案内が前の版のままなので、置き直す: `<admin> settings --everywhere on`。画面を開いても置き直せないので、このコマンドで行う。人が手で直した案内は、そのまま残る。
- この wiki だけの設定(種類と見出し・確定の条件・日数)を変える: `<admin> wiki-config` で今の中身を見る。変えたい設定だけを書いた JSON を、作業フォルダの外に作って `<admin> wiki-config --file <ファイル>`。今の中身と丸ごと入れ替わるので、残す設定も書く。
- この wiki だけの決まり(「この作業では、これを先に見る」など)を変える: `<admin> wiki-rules` で今の中身を見て、同じように `<admin> wiki-rules --file <ファイル>`。ほかの人は、次に書くときに、中身を見て認めるまで止まる。
- 根拠の中身や、余分なファイルを消す: `<admin> purge <パス>`。まだ公開していない根拠やページなら、公開せずに書き込みごと取り消す。書きかけの下書きにもあると出たら、人に確かめて、同じフォルダの `wiki.py` の `discard <番号>` で、その下書きも消す(「無い」と出たときも、この知らせを見る)。公開済みのページを消すときは、別のページも一緒に書いた未公開の分を、公開済みの根拠を消すときは、それを引用している未公開の分を、下書きに戻す(返事に出た番号を `wiki-ingest` スキルで渡し直す)。消すページへの案内だけになっているページも、一緒に消える。リンクが切れるページは下見に出るので、消した後に `wiki-ingest` スキルで直す。根拠を消しても、それを引用しているページの文章は残り、ページを消しても、その根拠は残る。「そのまま残る」と出たら、`--yes` で消した後に、同じ中身が無いかを `wiki.py` の `show` で見て、あれば、人に確かめて続けて消すか直す(先に見ると、取り消すはずの書き込みが公開されることがある)。「まだ消せていない」か「何も消していない」と出たら、公開されたままで、後で自動では消えない。理由を人に伝え、出せるようになったら、もう一度行う。公開済みなら履歴には残るので、鍵が入っていたなら無効にするよう伝える。
