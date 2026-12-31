---
name: wiki-query
description: LLM Wiki(作業の中で確かめた知見)を探して読む。プロジェクトに .llm-wiki.json があるか、LLM Wiki の案内を読み込んでいるときは、調査・設計・不具合の対応・ビルドや環境の問題に取りかかる前に、頼まれなくても使う。「wiki に聞いて」「wiki を開いて」「wiki の一覧」「だれが書いたか」「wiki の設定と、出していない書き込みを見せて」「wiki の閲覧のサーバーを止めて」と頼まれたときも使う。どちらも無く、頼まれてもいないときは使わない。
allowed-tools: Bash(python "${CLAUDE_PLUGIN_ROOT}/scripts/wiki.py" *) Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/wiki.py" *) PowerShell(python "${CLAUDE_PLUGIN_ROOT}/scripts/wiki.py" *)
---

LLM Wiki を探して読む。

以下の `<wiki>` は `python "${CLAUDE_PLUGIN_ROOT}/scripts/wiki.py"`。このパスが `$` で始まる名前のまま見えているハーネスでは、この SKILL.md のフォルダから 2 つ上の `scripts/wiki.py` を絶対パスで使う。引用符の付け方と順番を変えず、1 回に 1 コマンドだけ動かす(`cd` や `&&` を足すと、許可の確認が出る)。

- wiki のファイルや `~/.llm-wiki/` を直接読み書きしない。いつも `<wiki>` を通す。
- 出力の最後に `[1/2]` のように出たら、そこに書いてあるとおりに `--part 2` を付けて、続きを読む。
- `state: not_set_up` が返ったら、人に頼まれていたときだけ、`/wiki-settings` と打って設定するよう伝える。自分から使ったときは、何も言わずに元の作業へ戻る。
- 人に頼まれて使うときは、`<wiki>` のコマンドに `--asked` を付ける。自分から使って `state: off` が返ったら、何も言わずに元の作業へ戻る。
- `python` が無ければ `python3` で試す。

## 手順

1. この会話でまだ読んでいなければ、`<wiki> guide query` で決まりを読む。
2. `<wiki> search <語> <語> ...` で探す。語が `/` や `C:\` で始まるときは、`<wiki> search -` にして、標準入力から 1 行に 1 語で渡す(Claude Code では、Bash のヒアドキュメントで渡せば確認が出ない)。
   タグで絞るなら `<wiki> search --tag <タグ> <語> ...`(語を付けなければ、そのタグのページ全部)。
3. 関係のあるページだけを `<wiki> show <パス> ...` で読む。根拠まで見るなら、出てきた `raw/...` も同じように読む。
4. 決まりのとおりに使う・答える。

人に頼まれたときだけ使うもの:

- 一覧: `<wiki> list`(`--scope`・`--state draft|stable|stale|unchecked|deprecated|closed`・`--type`・`--user` で絞る)
- だれが何を書いたか: `<wiki> history [パス]`
- 設定と、まだ出していない書き込み: `<wiki> status`
- フォルダに決めた wiki と違う方を、1 回だけ使う: `<wiki>` のコマンドに `--wiki <URL かリポジトリの名前>` を付ける
- 人がブラウザで読む画面を開く: `<wiki> browse [パス]`。画面を動かすサーバーは裏に残り、コマンドはすぐに戻るので、裏のタスクにせず 1 回だけ動かす。返事に URL が出たら、人にそのまま見せる(開けるのは 1 回だけなので、自分では開かない)。止めるのは `<wiki> browse --stop`
