# llm-wiki

AI エージェントが作業の中で**確かめた知見だけ**を溜め、次の作業で AI が読む、チームの wiki。
Claude Code と GitHub Copilot のプラグインとして配っています。

- 作業の前に、AI が同じ話題のページを探して読みます。作業の区切りで、確かめられた知見があれば AI が書きます。人が頼む必要はありません。
- ページは Markdown で、git のリポジトリ 1 つに入ります。サーバーもデータベースも要りません。GitHub のどのプランでも動きます。
- 公開の前に、スクリプトが形を点検し、**書いた AI とは別の AI** が中身を審査します。人の承認待ちはありません。
- 大勢が同時に書いても壊れません。ぶつかったときは、後から出した側の AI が書き直します。
- 使う人は、wiki のリポジトリを clone しません。手で直すこともありません。

## しくみ

リポジトリは 2 つに分かれます。

| リポジトリ | 中身 | だれが変えるか |
| --- | --- | --- |
| このリポジトリ(プラグイン) | スキル・決まり・スクリプト・設定 | 人が、レビューを通して |
| ページのリポジトリ(使うチームが 1 つ作る) | `README.md` と `wiki/` だけ | AI が、スクリプトを通して |

```text
ページのリポジトリ
├─ README.md
└─ wiki/
   ├─ index.md                 目印(題名と scope の一覧)
   ├─ common/                  だれにでも当てはまる知見
   ├─ <scope>/                 その scope の中でだけ成り立つ知見
   └─ raw/<年>/<月>/<日>/      根拠(コマンドの出力、ファイルと文書の抜粋)
```

**scope** は、チームのように、知見が通じる範囲の単位です。プロジェクトごとに 1 つ決めます。「ほかのプロジェクトの人がそのまま使えるか」で、使えるなら `common/`、そこでしか成り立たないなら scope のフォルダに、AI が書き分けます。探すときは、ほかの scope のページも下の方に出ます。

## 必要なもの

- git 2.31 以上と、Python 3.10 以上(`python` か `python3` で動くもの。追加のインストールは要りません)
- Claude Code か、GitHub Copilot
- ページのリポジトリに push できる git の資格情報(GitHub なら `gh auth login` のあと `gh auth setup-git`)。ssh なら、git にいつも使わせている ssh の設定をそのまま使います。鍵の合い言葉は聞けないので、ssh-agent に入れておきます
- push のコマンドに `force` の字があると止めるフックを PC に入れているなら、ページのリポジトリでは止めないようにしておきます。履歴は書き換えませんが、読んだ時から `main` が動いていないときだけ通すために、`--force-with-lease` を付けて push します

## 使い始める

### 1. ページのリポジトリを作る(最初の 1 人だけ)

1. GitHub に、中身の無いリポジトリを作ります。書く人全員に、書き込みの権限を付けます。`main` へ直接 push するので、`main` に「PR を必須にする」決まりは付けません。
2. 下の 2 と同じようにプラグインを入れ、AI に「wiki をセットアップして。リポジトリはまだ空」と頼みます。最初の中身と scope を作ります。

根拠にはコマンドの出力などが入ります。リポジトリを読めるのは、それを見せてよい人だけにしてください。

### 2. プラグインを入れて、設定する(PC ごとに 1 回)

Claude Code:

```text
/plugin marketplace add noxitro/llm-wiki-template
/plugin install llm-wiki@llm-wiki
```

GitHub Copilot CLI:

```powershell
copilot plugin marketplace add noxitro/llm-wiki-template
```

```powershell
copilot plugin install llm-wiki@llm-wiki
```

GitHub Copilot app: サイドバーの **Customize** を開き、marketplace の選択の横にある設定から `noxitro/llm-wiki-template` を足します。一覧に出る `llm-wiki` を **Install** で入れます([公式の説明](https://docs.github.com/en/copilot/how-tos/github-copilot-app/customize-github-copilot-app#adding-plugins))。

GitHub Copilot CLI は、同じ名前のスキルが自分の設定(`~/.copilot/skills/`・`~/.agents/skills/`)かプロジェクトにあると、そちらだけを使い、プラグインの方を知らせずに外します([公式の説明](https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-plugin-reference#loading-order-and-precedence))。Claude Code では両方が残り、プラグインの方は `llm-wiki:wiki-query` のような名前になります([公式の説明](https://code.claude.com/docs/en/skills#resolve-skills-that-share-a-name))。どちらでも取り違えのもとになるので、`wiki-query` や `wiki-ingest` という名前のスキルをすでに持っていたら、名前を変えるか外してください。

入れたら、AI に「wiki を使えるようにして」と頼みます。聞かれるのは 2 つです。

| 聞かれること | 選べるもの |
| --- | --- |
| ページのリポジトリの URL | — |
| いつ公開するか | 書き終わるたび(既定)/「wiki を出して」と頼んだとき |

どちらも、後から同じように頼めば変えられます。wiki を 2 つ以上登録したときは、プロジェクトの設定(次の 3)があればその wiki を、無い所では最初に登録した wiki(既定)を使います。既定を替えたいときは「こちらを既定にして」と頼みます。

履歴には、GitHub のユーザー名と noreply のアドレスだけが残ります。この名前は PC の設定から入れるもので、本人であることを GitHub が確かめたものではありません。だれの資格情報で push されたかは、GitHub のリポジトリの Activity で分かります。

### 3. プロジェクトで使う(プロジェクトごとに 1 回)

プロジェクトのフォルダで「このプロジェクトで wiki を使えるようにして」と頼み、scope を選びます。次の 3 つのファイルができるので、コミットして全員で共有します。ほかの人は、2 だけで使えます。もう一度頼むと、案内は書き直されます。手で直した案内があるときは、書く前に、どのファイルを上書きするかを見せます。

| ファイル | 中身 |
| --- | --- |
| `.llm-wiki.json` | ページのリポジトリの URL と scope |
| `.claude/rules/llm-wiki.md` | Claude Code への短い案内(いつ探し、いつ書くか) |
| `.github/instructions/llm-wiki.instructions.md` | 同じ案内の、Copilot 向け |

`.llm-wiki.json` が無いプロジェクトでは、AI は自分からは wiki を使いません。頼めば使います。URL の書かれていない `.llm-wiki.json` があるときは、動かずに、直し方を伝えます。

### 許可の確認を減らす

Claude Code は、AI が初めてスキルを使うときに許可を求めます。プロジェクトの全員の分をまとめて許可するなら、プロジェクトの `.claude/settings.json` に書きます。

```json
{
  "permissions": {
    "allow": ["Skill(llm-wiki:wiki-query)", "Skill(llm-wiki:wiki-ingest)", "Agent(llm-wiki:wiki-review)"]
  }
}
```

Claude Code でスキルが許可を取るのは、読み書きの入口 `wiki.py` だけです。設定を変えたり中身を消したりする `wiki_admin.py` は含みません。

GitHub Copilot CLI では、`wiki.py` を動かすたびに確認が出ます(1.0.130 では、スキルに書いた許可が効きません)。`copilot --allow-tool='shell(python:*)'` で起動するか、確認で「これからも許す」方を選ぶと減りますが、どちらも、`wiki_admin.py` を含むすべての `python` を確認なしで動かすことになります。

## 使い方

| したいこと | 頼み方の例 | スキル |
| --- | --- | --- |
| 探す・聞く | (AI が自分から探す)「wiki に聞いて」「wiki の一覧」「だれが書いた?」 | `wiki-query` |
| 書く・直す・確かめた記録を足す | (AI が自分から書く)「wiki に書いて」「wiki のあのページを直して」 | `wiki-ingest` |
| 設定と、出していない書き込みを見る | 「wiki の設定と、出していない書き込みを見せて」 | `wiki-query` |
| ためた分を公開する・取り消す | 「wiki を出して」(公開を「頼んだとき」にした人だけ)「wiki への書き込みを取り消して」 | `wiki-submit` |
| 全体を点検して見直す | Claude Code は `/llm-wiki:wiki-lint`、Copilot CLI は `/wiki-lint`(人が呼んだときだけ動く) | `wiki-lint` |
| 設定する・scope を足す・根拠を消す | 「wiki をセットアップして」「scope を足して」「この根拠を消して」 | `wiki-setup` |

## 書いてから公開されるまで

1. AI が、条件に合う知見だけを選びます。コマンドの出力・自分が変えていないファイル・一次文書のどれかで確かめ、その記録を根拠として残せることが条件です。条件は [ingest.md](plugin/rules/ingest.md) にあります。
2. スクリプトが下書きを点検し、似たページがあれば知らせます。よくある形の鍵やメールアドレス、画面を書き換える文字や見えない文字、壊れたリンク、根拠の無いページはここで止まります。機械で見つけられる鍵は、決まった形のものだけです。ほかの形のものは、書く AI が置き換える決まりにしていて、審査があるとき(次の 3)は、そこでも見ます。
3. 文章を書いた・変えた・まとめたときは、別の AI が根拠と読み比べて審査します。観点は [review.md](plugin/rules/review.md) にあります。確かめた記録を足すだけのときと、タグ・keywords・期限の日数だけを変えるときは、審査はありません。別の AI に頼むことは手順で決めていて、本当に別の AI が読んだかまでは、スクリプトでは確かめられません。
4. スクリプトが最新の `main` に合わせ直して push します。

何度直しても通らなければ、公開せずにやめて、AI がそのことを 1 行で伝えます。

### 同時に書いたとき・通信できないとき

| 起きたこと | どうなるか |
| --- | --- |
| ほかの人が先に push した | 取り込んで当て直し、もう一度出す |
| 同じページの離れた所を直した | 両方が入る |
| 同じ文か、すぐ隣の行を直した | 後から出した側の AI が、相手の文章を読んで書き直す |
| 2 つのページをまとめる間に、残す方のページが変わった | 公開しない。AI が今の文章を読み、廃止する方の事実が残っているかを確かめ直す |
| 同じ PC で複数のセッションが書いた | 順番に出す |
| 通信できない | PC に残り、次に探すか書くときに自動で出る。公開を「頼んだとき」にした人の分は自動では出ないので、つながったら、もう一度「wiki を出して」と頼む |
| 残った分を出すときに、ページが変わっていた | 文章を書いた分は、公開せずに下書きに戻す。次に wiki を使った AI に知らせ、AI が今のページを読んで直す。確かめた記録だけの分は、その根拠をページに付けておき、見直しのときに使う。「wiki を出して」と頼んだときは、どちらも下書きに戻し、頼まれた AI がその場で直す |
| サーバーが 1 件だけ受け取らない | ほかの書き込みは出し、その 1 件は理由を付けて下書きに戻す。AI が直して出し直す |
| 権限が無い、PC の push 前の検査に止められた | PC に残し、理由を AI に知らせる。中身が理由なら AI が直し、権限や設定なら人に伝える |

書いている途中のものと、まだ出していないものは `~/.llm-wiki/` にあります。「wiki の設定と、出していない書き込みを見せて」と頼むと分かります。出していないものは「wiki への書き込みを取り消して」と頼めば、公開せずに消せます。その上に重ねて書いた分は、消さずに下書きに戻します。登録を外した wiki には、残っていても出しません。

## ページの状態

| 表示 | 意味 |
| --- | --- |
| 下書き | 書いた人とは別の人の AI が、まだ確かめていない |
| 確定 | 今の文章を、書いた人とは別の人の AI も確かめた |
| 要再確認 | 確かめた記録が付いてから 180 日が過ぎた(ページごとに短くできる) |
| 廃止 | 別のページにまとめた。探すと、まとめた先が出る |
| 未点検 | スクリプトを通さずに置かれ、書いた記録か根拠が無い。frontmatter の無いものは、探しても出ない |

状態は人も AI も選びません。だれが書き、だれが確かめたかの記録から、スクリプトが決めます。文章を書き換えると下書きに戻ります。ただし、スクリプトを通さずに `main` へ直接 push した書き換えは止められず、表示も変わりません。そうした文章は、見直しの候補に挙がります。

## ページの形

[Open Knowledge Format](https://github.com/open-knowledge-format/open-knowledge-format)(OKF)v0.3 に沿っています。`wiki/` が OKF のルートです。

```markdown
---
type: "Trap"
title: "foo SDK の静的リンクが LNK2019 で止まる"
description: "foo SDK 3.2 を静的リンクするには、foo.lib に加えて bar.lib が要る。"
tags: ["build", "linker"]
status: "draft"
generated: { by: "claude-code/claude-opus-5-6", at: "2026-12-22T10:00:00Z", x-llm-wiki-user: "octocat" }
sources:
  - { id: "link-error-3f9a1c2b", resource: "/raw/2026/12/22/link-error-3f9a1c2b.md", title: "foo.lib だけで静的リンクした出力" }
  - { id: "link-ok-7d20e4aa", resource: "/raw/2026/12/22/link-ok-7d20e4aa.md", title: "bar.lib も足して静的リンクした出力" }
x-llm-wiki-created: "2026-12-22"
x-llm-wiki-confidence: "◎"
x-llm-wiki-keywords: ["LNK2019", "静的リンク"]
---
# foo SDK の静的リンクが LNK2019 で止まる

**要点**: foo SDK 3.2 の静的リンクには、foo.lib と bar.lib の両方が要る。[^link-error-3f9a1c2b][^link-ok-7d20e4aa]

[^link-error-3f9a1c2b]: foo.lib だけで静的リンクした出力
[^link-ok-7d20e4aa]: bar.lib も足して静的リンクした出力
```

OKF は `type` と `tags` に使う値を決めていないので、この wiki では次のようにしています。

- **`type`**: [wiki.config.json](plugin/wiki.config.json) の一覧(`Finding`・`Trap`・`Recipe`・`QA`)から選びます。一覧に無い値は点検で止まります。
- **`tags`**: 決まった一覧はありません。今使われているタグを件数つきで AI に見せ、まずそこから選ばせます。合うものが無いときだけ、英小文字・数字・ハイフンで新しく作れます。表記のゆれは点検が知らせます。

`x-llm-wiki-` で始まる項目が、この wiki で足したものです。ほかの OKF の道具は無視してよく、ほかの道具が足した項目も、この wiki は消しません。

| 足した項目 | 中身 |
| --- | --- |
| `x-llm-wiki-confidence` | 確度。`◎` はじかに確かめた、`○` は間接的な裏付けがある |
| `x-llm-wiki-keywords` | 探すときの語(エラーコード、別名) |
| `x-llm-wiki-created` | 最初に書いた日 |
| `x-llm-wiki-valid-days` | 期限を早めるときの日数 |
| `x-llm-wiki-unused` | まだ文章に使われていない根拠 |
| `x-llm-wiki-seen` | 見直しで最後に見た日時 |
| `x-llm-wiki-user`・`x-llm-wiki-with` | 書いた人・確かめた人と、今の文章にかかわったほかの人 |
| `x-llm-wiki-read`・`x-llm-wiki-evidence` | 確かめたときに読んだ版と、そのときの根拠 |
| `x-llm-wiki-kind`・`x-llm-wiki-from`・`x-llm-wiki-purged` | 根拠の種類(`command`・`file`・`doc`)と、ファイルの場所と版、中身を消した印 |
| `x-llm-wiki-format` | ページの形の番号(`wiki/index.md`) |

OKF より狭くしている所もあります。`title`・`description`・`status`・`generated`・`sources` と、書いた人・確度・最初に書いた日(`x-llm-wiki-` の項目)は必須です。`sources` は `/raw/` のファイルだけを指します。本文は `**要点**: ` で始め、根拠の脚注を付けます。ほかのページへのリンクは、その場に行き先を書く形だけを使い(`[表示][名前]` や `[[名前]]` は使いません)、リンク切れは点検のエラーにします。

## 見直し

書くときの点検をすり抜けたもの、期限の切れたもの、重なったものは、`wiki-lint` スキル(Claude Code は `/llm-wiki:wiki-lint`、Copilot CLI は `/wiki-lint`)で AI に見直させます。スクリプトが急ぐ順に候補を選び、AI が [maintain.md](plugin/rules/maintain.md) に従って直し、いつもと同じ点検と審査を通して公開します。

定期的に動かすかどうか、どこで動かすかは、使う側で決めてください。GitHub Actions で動かす見本が [examples/wiki-maintain.yml](examples/wiki-maintain.yml) にあります。**非公開で、書ける人を絞った、別のリポジトリに置いてください。**

- ページのリポジトリには置きません。大勢が直接 push できるので、そこに鍵を使うワークフローを置くと、だれでも書き換えて鍵を使えてしまいます。
- 公開のリポジトリには置きません。実行の記録に、ページの名前と直した内容が出ます。このリポジトリの fork も公開になるので、そこにも置きません。

## 根拠を消す

鍵などを根拠に入れてしまったら、AI に「この根拠を消して」と頼みます。中身が消え、消したことだけが残ります。まだ公開していなければ、公開せずに書き込みごと取り消します(中身の写しは、その PC の `~/.llm-wiki/` に残ります。それも消すときのフォルダは、返事に出ます)。書きかけの下書きにも同じ中身があれば、その番号を知らせるので、下書きごと消します。公開済みのページを消すときに、別のページも一緒に書いた未公開の分があれば、下書きに戻して知らせます。公開済みの根拠を消すときは、それを引用している未公開の分も、同じように戻します。ページを消すときは、リンクが切れるほかのページを先に見せます。根拠を消しても、それを引用しているページの文章は残り、ページを消しても、その根拠は残ります。残る方の名前が返事に出るので、同じ中身があれば、続けて消すか直すよう頼んでください。通信できないなどで消せなかったときは、AI がそう伝えます。ほかの書き込みと違い、後で自動では消えないので、もう一度頼んでください。公開済みなら git の履歴には残るので、**鍵はすぐに無効にしてください**。履歴からも消すには、リポジトリの管理者が履歴を書き直します。

## 更新する

| 使うもの | 更新の仕方 |
| --- | --- |
| Claude Code | `/plugin` の Marketplaces で `llm-wiki` の自動更新を有効にする。手で行うなら `/plugin marketplace update llm-wiki` |
| GitHub Copilot CLI | `copilot plugin update llm-wiki` |

ページの形が変わる更新があったとき、古い版のプラグインは、読めますが、更新するまで書けません。

## 決まりや設定を変える

決まり([plugin/rules/](plugin/rules/))、設定([plugin/wiki.config.json](plugin/wiki.config.json))、スキル、スクリプトは、すべてプラグインに入っています。自分のチームに合わせて変えるときは、このリポジトリを fork し、その fork を marketplace として登録してください。fork は公開になるので、非公開にしたいときは、中身を写した新しいリポジトリを作ります。

- 変えるたびに、[plugin.json](plugin/.claude-plugin/plugin.json) の `version` を上げます。上げないと、入れてある人に届きません。
- marketplace の名前は同じ `llm-wiki` です。元のものを先に登録していたら、外してから登録します。Claude Code では `/plugin marketplace remove llm-wiki`、Copilot CLI では `copilot plugin marketplace remove llm-wiki --force` です。外すとプラグインも消えるので、登録した後に入れ直します。
- [ページのリポジトリの README](plugin/page-repo/README.md) のリンクと、[見本](examples/wiki-maintain.yml) の `repository` は、このリポジトリを指しています。自分のものに変えます。

設定に使えない値(範囲の外の数など)があると、どの設定のことかを知らせて止まります。

| 設定 | 意味 |
| --- | --- |
| `types` | ページの種類と、その説明 |
| `min_verifications` | 確定に要る、別の人の確認の数(1 以上)。変えると、公開済みのページの状態も、読むときに決め直される |
| `valid_days` | 確かめてから要再確認になるまでの日数。短くすると、公開済みのページにも効く |
| `max_pages_per_save`・`max_page_lines`・`max_evidence_chars`・`max_name_length`・`max_tags`・`max_keywords`・`max_contradictions` | 1 回に書くページの数、ページの行数、根拠の文字数、名前の長さ、タグ・keywords・未決着の矛盾の数の上限 |
| `similar_threshold` | 似たページとみなす近さ(0〜1) |
| `search_results`・`search_other_scopes` | 検索で出す件数と、そのうちほかの scope の件数 |
| `max_reviews` | 審査をやり直す回数の上限 |
| `push_attempts` | 先を越されたときに、続けて試す回数。検索するときやページを開くときに、残っている分をついでに出すなら、待たせないように 2 回まで |
| `fetch_interval_seconds` | 続けて探すときに、取り込み直さない秒数 |
| `maintain_items`・`maintain_samples`・`maintain_recheck_days` | 見直しの 1 回の件数、そのうち最近入ったページから抜き取る件数、見直した後に候補から外す日数 |

## このリポジトリを直す

構成と決まりは [AGENTS.md](AGENTS.md) にあります。

```powershell
python tests/run.py
```

## License

[MIT](LICENSE)
