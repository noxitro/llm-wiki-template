---
name: wiki-ingest
description: 作業の中で確かめた知見を、LLM Wiki に書く・直す・確かめた記録を足す。プロジェクトに .llm-wiki.json があるか、LLM Wiki の案内を読み込んでいるときは、作業の区切りで、コマンドの出力・変えていないファイル・一次文書で確かめた、次の作業でも使える知見(使えるか迷うものも)があれば、頼まれなくても使う。「wiki に書いて」「wiki を直して」「wiki のページを 1 つにまとめて」「wiki の食い違いを決着させて」「wiki のこのページはもう使わない」「また使えるようにして」「この資料(URL・文書・論文)を wiki にまとめて」「この手順を wiki にして」「wiki の書きかけの続きをして」「格納する知見はある?」と頼まれたときも使う。どちらも無く、頼まれてもいないときは使わない。
allowed-tools: Bash(python "${CLAUDE_PLUGIN_ROOT}/scripts/wiki.py" *) Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/wiki.py" *) PowerShell(python "${CLAUDE_PLUGIN_ROOT}/scripts/wiki.py" *) Edit(~/.llm-wiki/inbox/**)
---

LLM Wiki に書く。機械の点検と別の AI の審査を通れば、そのまま公開される。新しいページを人が選ぶ設定のときは、下書きを作る前に聞く(`guide` に、聞き方が出る)。中身の判断に迷ったら、黙ってやめず、`guide` で出る決まりのとおりに人に聞く。

以下の `<wiki>` は `python "${CLAUDE_PLUGIN_ROOT}/scripts/wiki.py"`。このパスが `$` で始まる名前のまま見えているハーネスでは、この SKILL.md のフォルダから 2 つ上の `scripts/wiki.py` を絶対パスで使う。引用符の付け方と順番を変えず、1 回に 1 コマンドだけ動かす(`cd` や `&&` を足すと、許可の確認が出る)。

- wiki のファイルや `~/.llm-wiki/` を直接読み書きしない。いつも `<wiki>` を通す。
- 出力の最後に `[1/2]` のように出たら、そこに書いてあるとおりに `--part 2` を付けて、続きを読む。
- `state: not_set_up` が返ったら、人に頼まれていたときだけ、`/wiki-settings` と打って設定するよう伝える。自分から使ったときは、何も言わずに元の作業へ戻る。
- 人に頼まれて使うときは、`<wiki>` のコマンドに `--asked` を付ける。自分から使って `state: off` が返ったら、何も言わずに元の作業へ戻る。
- `python` が無ければ `python3` で試す。

## 手順

1. 上から順に、当てはまる所の決まりを読む(続きがあれば全部)。
   - **人に頼まれた** → `<wiki> guide ingest --asked`
   - **自分がサブエージェントである**(`wiki-write` も)、**人が見ていない実行だと分かっている**(`-p`、予定した実行など)、サブエージェントを裏で動かせないハーネスにいる、のどれか → `<wiki> guide ingest`。書くものが無ければ、ここで終わる。
   - **自分から書く**(ふだん)→ `<wiki> guide delegate`(この会話でもう読んでいれば、省く)。出た節を、上から順に行う。「先に選んでもらう」が出たら、人の答えをもらってから、裏の `wiki-write` サブエージェントに任せて、元の作業に戻る。下の 2 と 3 は、`wiki-write` がする。
2. 決まりのとおりに、`search` で同じ話題を探し、迷った所を聞き(頼まれたときは、書くページの案も選んでもらい)、下書きを作って `save` に渡す。
3. 返ってきた `state` に従って進める。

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
