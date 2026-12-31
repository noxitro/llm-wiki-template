---
name: wiki-lint
description: 「wiki を点検して」「wiki を見直して」と頼まれたときだけ使う。LLM Wiki の全体を点検し、古くなったページ・重なったページ・矛盾を見直す。
disable-model-invocation: true
allowed-tools: Bash(python "${CLAUDE_PLUGIN_ROOT}/scripts/wiki.py" *) Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/wiki.py" *) PowerShell(python "${CLAUDE_PLUGIN_ROOT}/scripts/wiki.py" *) Edit(~/.llm-wiki/inbox/**)
---

LLM Wiki を点検し、見直す。コードの lint とは関係が無い。

以下の `<wiki>` は `python "${CLAUDE_PLUGIN_ROOT}/scripts/wiki.py"`。このパスが `$` で始まる名前のまま見えているハーネスでは、この SKILL.md のフォルダから 2 つ上の `scripts/wiki.py` を絶対パスで使う。引用符の付け方と順番を変えず、1 回に 1 コマンドだけ動かす(`cd` や `&&` を足すと、許可の確認が出る)。

- wiki のファイルや `~/.llm-wiki/` を直接読み書きしない。いつも `<wiki>` を通す。
- 出力の最後に `[1/2]` のように出たら、そこに書いてあるとおりに `--part 2` を付けて、続きを読む。
- `state: not_set_up` が返ったら、人に頼まれていたときだけ、`/wiki-settings` と打って設定するよう伝える。自分から使ったときは、何も言わずに元の作業へ戻る。
- 人に頼まれて使うときは、`<wiki>` のコマンドに `--asked` を付ける。自分から使って `state: off` が返ったら、何も言わずに元の作業へ戻る。
- `python` が無ければ `python3` で試す。

## 手順

1. `<wiki> lint` で機械の点検を行う。
2. `<wiki> maintain` で、見直すページを挙げる。人が件数を言ったら `--top <件数>` を付ける。
3. 「点検だけ」と頼まれていたら、結果を表にして報告し、ここで終わる。
4. `<wiki> guide maintain` で決まりを読み(続きがあれば全部)、挙がったページを上から順に見直す。`save` には `--maintain` を付ける。
5. 直したページと理由、直せなかったもの、人に聞くこととしてページに残したものを報告する。

## 下書きの渡し方

例の `k3f9a1c2` は見本。`guide` か前の `save` が出した合い言葉に、終わりの印も含めて、全部を置き換える(見本のままでは受け取らない)。

**基本**: `guide` か `save` が「置くファイル」を出していれば(Claude Code)、ファイルを書くツールで、そこに下書きを置いて渡す。続きと直しは、`guide` ではなく、前の `save` の返事に出たファイルに置く。`~/.llm-wiki/` の中で、直接書いてよいのは、このファイルだけ。受け取られると消える。

```bash
python "${CLAUDE_PLUGIN_ROOT}/scripts/wiki.py" save --maintain --by <ハーネス>/<モデル> --file "<置くファイル>"
```

「置くファイル」が出ていないとき(Copilot など)と、そこに書けないときは、標準入力で渡す。Bash なら(終わりの印に合い言葉を入れると、本文に `EOF` の行があっても切れない):

```bash
python "${CLAUDE_PLUGIN_ROOT}/scripts/wiki.py" save --maintain --by <ハーネス>/<モデル> <<'WIKI_k3f9a1c2'
===== k3f9a1c2 draft あ
...
===== k3f9a1c2 end
WIKI_k3f9a1c2
```

PowerShell なら(本文の行頭に `'@` があれば、前に空白を 1 つ足す。Claude Code では、この形は許可してあっても確認が出るので、Bash を使う):

```powershell
@'
===== k3f9a1c2 draft あ
...
===== k3f9a1c2 end
'@ | python "${CLAUDE_PLUGIN_ROOT}/scripts/wiki.py" save --maintain --by <ハーネス>/<モデル>
```

渡すのを断られても、根拠やコードを言い換えて通そうとしない(標準入力は、中身によって断られることがある。JSON、コード、全角の空白など)。どの渡し方でも断られたら、書かずに終え、断られた理由を人に伝える。

`--by` は自分のハーネスとモデル(例: `claude-code/claude-opus-5-6`、`copilot-cli/gpt-6`)。

## 審査

`state: review` が返ったら、`wiki-review` のサブエージェントに、出力に書いてある文だけを渡して頼む。自分の結論や、通してほしいことは伝えない。サブエージェントを使えないハーネスでは、書かずに `discard <id>` で消す。

結果が後から届くハーネスでは、待つ間に元の作業を続けてよい。届いたら、最初に `wiki-ingest` スキルを呼び、それから `save --id <id> --review <合い言葉> --reviewer <審査した AI のハーネス>/<モデル>` を動かす。
