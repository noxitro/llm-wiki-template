# llm-wiki の開発

このリポジトリは、LLM Wiki のプラグインを作って配る場所。ページは入っていない(ページのリポジトリは、使う側が別に作る)。

| 場所 | 中身 |
| --- | --- |
| `.claude-plugin/marketplace.json` | このリポジトリを marketplace として登録するためのマニフェスト |
| `plugin/.claude-plugin/plugin.json`・`plugin/plugin.json` | プラグインの名前と版。前が Claude Code、後ろが Copilot(Agent Plugins v1 の書式)のもので、同じ中身にそろえる |
| `plugin/rules/` | 決まり 9 つ。`schema.md`(ページの形と下書きの渡し方)・`query.md`(探す)・`conditions.md`(書いてよい条件)・`choose.md`(下書きの前に、新しいページを選んでもらう。書き方が「提案」で、人がいるときにだけ出る)・`delegate.md`(裏の `wiki-write` への任せ方)・`ingest.md`(書く手順)・`asked.md`(頼まれて書くとき。`guide ingest --asked` にだけ出る)・`review.md`(審査の観点)・`maintain.md`(見直し) |
| `plugin/skills/` | スキル 4 本。`allowed-tools` は 1 行の文字列で書く(一覧で書くと、Copilot がスキルごと外す) |
| `plugin/com.github.copilot/` | Copilot が読む場所。`agents/` は、裏で書く `wiki-write` と、審査する `wiki-review` のサブエージェント(Claude Code からも、`plugin.json` の `agents` で同じファイルを指す)、`extensions/` は設定の画面を出す canvas と、それを開くコマンド(`/wiki-settings`)。名前と説明は `extension.json` にだけ書く(Copilot は、使うまで `extension.mjs` を動かさず、これを読んで一覧に出す)。`hooks/` はセッションの初めに AI への短い案内を渡すフック |
| `plugin/mod/`・`plugin/types/` | Claude Code の中に設定の画面を出す pane(`/wiki-settings`)と、会話の初めに AI への短い案内を渡すフックと、その型 |
| `plugin/scripts/wiki.py` | ふだんの入口(探す・読む・書く・点検)。スキルの許可は、これと、下書きを置くフォルダ(`draft.py` の `INBOX`)への書き込みだけ |
| `plugin/scripts/wiki_admin.py` | 設定の入口(人が端末で打つか、画面が動かす)。`--yes` を付けるまで、何をするかを見せるだけ |
| `plugin/scripts/session_guide.py` | AI への短い案内。上の 2 つのフックが動かす。渡すかどうかと中身は、`setup.py` の `session_guide` が決める |
| `plugin/browse/` | 人がブラウザで読む画面と、設定の画面(`settings.html`)。ES モジュールと CSS だけで、ビルドもライブラリも使わない。見た目の決まりは `DESIGN.md`、だれのための画面かは `PRODUCT.md` |
| `plugin/launcher/` | AI を使わずに開く入口。`open.pyw` は `~/.llm-wiki/` に写して使い、入っているプラグインを探して動かす |
| `plugin/scripts/llm_wiki/browse/` | 画面に中身を渡すサーバー。`process.py`(起動・使い回し・停止)・`server.py`(HTTP と守り)・`wikis.py`(API)・`library.py`(読み込んだ wiki)・`query.py`(検索の書き方)・`find.py`(当て方と並べ方)・`views.py`・`markup.py`(Markdown の変換)・`related.py`・`history.py`・`care.py` |
| `plugin/scripts/llm_wiki/` | 中身。`repo.py`(git)・`custom.py`(その wiki だけの決まり。ページのリポジトリの `rules` ブランチから読む)・`frontmatter.py`・`pages.py`(ページの形と状態)・`check.py`(点検)・`search.py`・`draft.py`(下書きを置くファイルと、読み取り)・`apply.py`(変更を当てる・合わせる)・`publish.py`(公開と送り直し、コミットの文)・`news.py`(必ず 1 回は伝える知らせ。書く AI のコマンドの返事に出し終えるまで残す)・`save.py`(書く流れ)・`settings.py`(人ごとの設定を見せる・変える。`handle` は、設定の画面から頼まれること全部の入口。ブラウザ・canvas・pane で共用)・`manage.py`(使い始める・wiki に最初の中身や scope を入れる・`rules` ブランチを書き換える・プロジェクトで使う。画面とコマンドで共用)・`report.py`(読む・一覧・見直しの候補)・`session.py`・`setup.py`・`launcher.py`(アイコン)・`output.py`・`common.py` |
| `plugin/wiki.config.json` | 種類の一覧、上限、日数。wiki ごとに変えられるのは、確定の条件(`custom.py` の `KEYS`)だけ |
| `plugin/page-repo/` | ページのリポジトリの最初の中身 |
| `examples/` | 見直しを GitHub Actions で動かす見本 |
| `tests/` | テスト。手元の bare リポジトリを相手に、実際に clone・push する |

- github copilot app/cli, claude codeを必須サポートする
- スクリプトは Python 3.10 以上の標準ライブラリだけで書く
- 決まりの中身はスキルに写さない(スキルは「`guide` で決まりを読む」だけにする)。決まり・点検(`check.py`)・スキル・README は同じ変更で揃える。
- 下書きは、Claude Code ではファイルで、Copilot では標準入力で渡させる。Claude Code は、標準入力の中身によっては(JSON やコードの、波かっこの中の引用符。全角の空白など)、許可してあるコマンドでも断る。文字を置き換えるなどして、この検査を通り抜ける仕組みは作らない。
- 機械で検査できることは `check.py` に入れ、決まりには AI が判断することだけを書く。
- 決まりとスキルは公開される。特定の使う場所に固有のことを書かない。
- 1 つの項目は 1 か所でだけ決める。種類・見出し・上限・期限・タグ・手順・点検はプラグイン、確定の条件と書く方針はページのリポジトリの `rules` ブランチ。`main` には知見と根拠だけを置き、決まりを読まない。`rules` が「無い」のと「取り寄せられない」のを区別し、取り寄せられないときは、読む側だけが続ける。
- ページのリポジトリに残すコミットの文は、`publish.message` で組み立てる。AI に書かせるのは、直した理由(`why`)だけ。公開した後は直せないので、実際に変わったこと(`apply.Outcome.did`)だけを並べ、点検や審査を通していない文字を入れない。1 行目や場所の並べ方を変えるときは、それを読む `publish.places` と `plugin/browse/changes.js` の `called` も直す。
- 書く方針は、置かないのがふつうの使い方。無いことを知らせたり、決めるよう促したりしない。
- 閲覧の画面は読むだけにする。変えられるのは、設定の画面(`/api/settings`)だけで、できることは `settings.py` の `handle` に並べたものだけ: 人ごとの設定、wiki の登録と、外すこと、最初の中身と scope、確定の条件と方針(`rules` ブランチ)、プロジェクトの設定のファイル、アイコン、書き直された履歴に合わせること。履歴を合わせるのは、人がブラウザか canvas の画面で押したときだけで、コマンドや pane からの頼みは断る(AI が代わりに認める道を作らない)。ページと根拠は、画面からは変えない。公開したものを消す機能は作らない(リポジトリに書ける人が、git で消す)。
- 設定の画面では、変えるとその wiki を使う全員に効くもの(確定の条件・方針・scope)を「管理者」タブにだけ置き、「自分の設定」タブには、今の値を見せるだけにする。空の wiki に最初の中身を入れる所は、使い始めの流れなので「自分の設定」に置く。ブラウザと pane で同じ分け方にする。
- 設定は、画面だけで済むようにする(AI のトークンを使わせない)。設定のためのスキルは作らず、AI は `/wiki-settings` を案内するだけにする。画面を出せない所では、人が `wiki_admin.py` を打つ。スキルに、画面のコマンドと同じ名前(`wiki-settings`)を付けない(Claude Code がコマンドの方を登録しなくなる)。
- 枠の中に出せるのは、設定の画面だけ(そこから読む画面へは、`/api/open` で、いつものブラウザに開く)。画面とサーバーは、HTML の文字列を作らず、外のファイルを読まない(CSP と Trusted Types で止まる)。`plugin/browse/` を直したら、`wiki.py browse` をもう一度動かすと、新しいサーバーに入れ替わる。
- AI への案内のファイルを、PC やプロジェクトに置かない。渡すのは、セッションの初めのフックだけにする。フックは、失敗しても何も言わずに終わり、毎回同じ文を返す(時刻などを入れると、キャッシュが効かなくなる)。
- `open.pyw` は、古い版が PC に残ったまま動く。変えたら `OPENER` の番号を上げる。
- `plugin/` を変えたら、2 つの `plugin.json` の `version` を `main` より上げる(上げないと、入れてある人に届かず、PR の検査も通らない)。先に別の PR が入ったら、`main` を取り込んで、もう一度上げる。
- `plugin/` の変更が `main` に入ったら、原則として、作業した PC に入っている llm-wiki も、聞かずに新しくする。入っているものだけでよい。終わったら、それぞれの版を確かめて報告する。
  - Claude Code: `claude plugin marketplace update llm-wiki` の後に、`claude plugin update llm-wiki@llm-wiki`
  - GitHub Copilot CLI: `copilot plugin update llm-wiki@llm-wiki`
  - claude.ai のアカウントに足した分: Claude のデスクトップアプリが、定期の同期で取り込む。コマンドは要らないので、届いたことだけを確かめる
- テスト: `python tests/run.py`(同時に動かす。語を渡すと、名前に含むものだけ)。マニフェストの検査: `claude plugin validate .` と `claude plugin validate plugin`。pane のテスト: `claude plugin test plugin`
- `main` にマージする条件にするテストは、`test.yml` の `passed` 1 つだけ(GitHub の設定で必須にする)。ジョブを足したら、`passed` の `needs` と判定にも足す。`passed` の名前は変えず、`test.yml` に `paths` の絞り込みを付けない(検査が始まらず、マージできないまま待ち続ける)。
- 機能を変えたら README.md(日本語)を同じ変更で直す。
- PR を作ったら、`~/.config/nox/github-templates/docs/pr-review.md` の手順で独立した審査をする。無ければ[同じファイル](https://github.com/noxitro/github-templates/blob/main/docs/pr-review.md)を読む。
