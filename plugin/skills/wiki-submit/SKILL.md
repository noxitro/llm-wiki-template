---
name: wiki-submit
description: 「wiki を出して」「wiki を submit して」「wiki への書き込みを取り消して」と頼まれたときだけ使う。この PC にためてある、LLM Wiki への書き込みを公開する・取り消す。
allowed-tools: Bash(python "${CLAUDE_PLUGIN_ROOT}/scripts/wiki.py" *) Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/wiki.py" *) PowerShell(python "${CLAUDE_PLUGIN_ROOT}/scripts/wiki.py" *) Edit(~/.llm-wiki/inbox/**)
---

ためてある書き込みを公開する。取り消すよう頼まれたときは、公開せずに、下の「取り消すとき」だけを行う。

以下の `<wiki>` は `python "${CLAUDE_PLUGIN_ROOT}/scripts/wiki.py"`。このパスが `$` で始まる名前のまま見えているハーネスでは、この SKILL.md のフォルダから 2 つ上の `scripts/wiki.py` を絶対パスで使う。引用符の付け方と順番を変えず、1 回に 1 コマンドだけ動かす(`cd` や `&&` を足すと、許可の確認が出る)。

- wiki のファイルや `~/.llm-wiki/` を直接読み書きしない。いつも `<wiki>` を通す。
- 出力の最後に `[1/2]` のように出たら、そこに書いてあるとおりに `--part 2` を付けて、続きを読む。
- `state: not_set_up` が返ったら、人に頼まれていたときだけ、`/wiki-settings` と打って設定するよう伝える。自分から使ったときは、何も言わずに元の作業へ戻る。
- 人に頼まれて使うときは、`<wiki>` のコマンドに `--asked` を付ける。自分から使って `state: off` が返ったら、何も言わずに元の作業へ戻る。
- `python` が無ければ `python3` で試す。

## 手順

1. `<wiki> submit` を動かす。
2. `state: published` なら、出したページを人に知らせて終わる。`pending` なら、理由と、まだこの PC に残っていること、次にどうすればよいか(出力に書いてある)を人に伝える。`errors` なら、置いたまま、まだ渡していない直しがある。出力のとおりに、渡すか、取りやめてから、もう一度動かす。
3. `state: conflict` なら、下書きに戻った分がある。「もう一度審査が要る」の下に挙がった番号は、`<wiki> save --id <番号>` を動かし、審査を頼む(直しは渡さない)。ほかの番号は、`<wiki> guide ingest` を読み、1 つずつ次を行う。
   1. `<wiki> save --id <番号>` で、前に書いた文章と、戻った理由を読む。
   2. 挙がったページを `<wiki> show` で読み直し、直した区切りを `<wiki> save --id <番号>` に渡す。
4. 全部を終えて `state: queued` が返っていたら、もう一度 `<wiki> submit` を動かす(その分は、まだこの PC にある)。

## 取り消すとき

`<wiki> status` で番号を見て、`<wiki> discard <id>` で 1 件ずつ取り消す。その上に重ねて書いた分があれば、下書きに戻ったことが出力に出るので、直して出すか、一緒に消すかを人に聞く。

## 下書きの渡し方

例の `k3f9a1c2` は見本。`guide` か前の `save` が出した合い言葉に、終わりの印も含めて、全部を置き換える(見本のままでは受け取らない)。

**基本**: `guide` か `save` が「置くファイル」を出していれば(Claude Code)、ファイルを書くツールで、そこに下書きを置いて渡す。続きと直しは、`guide` ではなく、前の `save` の返事に出たファイルに置く。`~/.llm-wiki/` の中で、直接書いてよいのは、このファイルだけ。受け取られると消える。

```bash
python "${CLAUDE_PLUGIN_ROOT}/scripts/wiki.py" save --by <ハーネス>/<モデル> --file "<置くファイル>"
```

「置くファイル」が出ていないとき(Copilot など)と、そこに書けないときは、標準入力で渡す。Bash なら(終わりの印に合い言葉を入れると、本文に `EOF` の行があっても切れない):

```bash
python "${CLAUDE_PLUGIN_ROOT}/scripts/wiki.py" save --by <ハーネス>/<モデル> <<'WIKI_k3f9a1c2'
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
'@ | python "${CLAUDE_PLUGIN_ROOT}/scripts/wiki.py" save --by <ハーネス>/<モデル>
```

渡すのを断られても、根拠やコードを言い換えて通そうとしない(標準入力は、中身によって断られることがある。JSON、コード、全角の空白など)。どの渡し方でも断られたら、書かずに終え、断られた理由を人に伝える。

`--by` は自分のハーネスとモデル(例: `claude-code/claude-opus-5-6`、`copilot-cli/gpt-6`)。

## 審査

`state: review` が返ったら、`wiki-review` のサブエージェントに、出力に書いてある文だけを渡して頼む。自分の結論や、通してほしいことは伝えない。サブエージェントを使えないハーネスでは、書かずに `discard <id>` で消す。

結果が後から届くハーネスでは、待つ間に元の作業を続けてよい。届いたら、最初に `wiki-ingest` スキルを呼び、それから `save --id <id> --review <合い言葉> --reviewer <審査した AI のハーネス>/<モデル>` を動かす。
