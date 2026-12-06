# llm-wiki

LLM エージェントが維持するナレッジ wiki(vault)のテンプレートと、それを読み書きするプラグイン。
作業の中で**裏取りできた知見だけ**を、次のセッションでそのまま前提にできる形で残す。

- vault は [Open Knowledge Format](https://github.com/GoogleCloudPlatform/knowledge-catalog/blob/main/okf/SPEC.md)(OKF)v0.2 に沿った、Markdown と git だけのフォルダ。ベクトル DB・埋め込み・MCP は要らない
- スキルは Claude Code と GitHub Copilot CLI の両方で動く(同じプラグインのフォルダをそのまま入れる)
- 根拠(`raw/`)とページ(`wiki/`)を分ける。根拠は足すだけで、変えない・消さない
- 規約に沿っているかは、スクリプト(`wiki_lint.py`)が LLM を使わずに検査する
- 一覧(`index.md`)と履歴(`log.md`)はスクリプト(`wiki_update.py`)が作る生成物で、git では管理しない
- ページはスクリプト(`wiki_search.py`)で探し、当たったページだけを読む。`index.md` をまるごと読まないので、ページが 1 万を超えても読む量は増えない
- vault の場所は人ごとに違うので、作業ディレクトリのローカルな設定ファイル(`.llm-wiki.json`)で解決する。git で共有されるファイルにはパスを書かない
- vault は 2 種類: みんなで育てる **public** と、その人の環境だけに当てはまる事実を置く手元の **personal**。スキルは 1 組で両方を扱う
- **scope**(プロジェクトで決める範囲と、人ごとの担当)で、読むページを絞る
- 新しいページは `draft` で入り、別々の根拠で決めた件数だけ確かめられると `stable` に上がる(機械の点検が数える)

## 入っているもの

| 場所 | 中身 | 使い方 |
| --- | --- | --- |
| `plugin/` | スキル 5 本(`wiki-setup` / `wiki-query` / `wiki-ingest` / `wiki-lint` / `wiki-submit`)のプラグイン | 自分の marketplace にコピーして登録する |
| `vault-template/` | vault の雛形(規約・空の `wiki/` と `raw/`・点検・生成・setup) | 丸ごと別の場所にコピーして、vault として使う |
| `tests/` | `setup.py`・`wiki_lint.py`・`wiki_update.py`・`wiki_search.py` のテスト | このテンプレートを直すときに使う |

`vault-template/` の中身:

| 場所 | 中身 |
| --- | --- |
| `AGENTS.md` | 規約(vault の設定、public と personal、scope、ページと根拠の形、status と昇格、格納の条件、Query / Ingest / Verify / Submit / Lint の手順、git) |
| `llm-wiki.vault.json` | vault の設定(役割・承認・提出の方法・昇格の条件・1 回で変えてよいページ数・scope の一覧)。下記「vault の設定」 |
| `CLAUDE.md` | Claude Code 向けに `AGENTS.md` を読み込むだけのファイル |
| `wiki/` / `raw/` | 空(ページと根拠はここに増えていく) |
| `setup.bat` / `setup.sh` | 作業ディレクトリと紐づける(下記)。`setup.bat` はダブルクリックで動く |
| `wiki-lint.bat` | 機械の点検をダブルクリックで実行する |
| `update.bat` | `index.md` と `log.md` をダブルクリックで作り直す |
| `wiki-search.bat` | ページをダブルクリックで探す(語を打つと、当たったページが出る) |
| `scripts/setup.py` / `scripts/wiki_lint.py` / `scripts/wiki_update.py` / `scripts/wiki_search.py` | 上の 4 つの本体 |
| `scripts/llm-wiki.schema.json` / `scripts/llm-wiki.vault.schema.json` | `.llm-wiki.json` と `llm-wiki.vault.json` の JSON Schema(エディタの補完と検査に使われる) |
| `.githooks/` | push の前に機械の点検を走らせる(`pre-push`)。コミット・merge・checkout・rebase のあとに `index.md` と `log.md` を作り直す(`post-*`) |
| `.github/workflows/wiki-lint.yml` | GitHub Actions で、PR と既定ブランチへの push のたびに機械の点検を走らせる(自動マージはこれが通ったときだけ) |

必要なもの: git と Python 3.10 以上(標準ライブラリだけで動く)。

## 使い始める

### 1. clone する

```bash
git clone https://github.com/noxitro/llm-wiki-template.git
```

### 2. プラグインを入れる

`plugin/` を、自分の marketplace(個人用のリポジトリ)の `plugins/llm-wiki/` にフォルダごとコピーし、marketplace の `.claude-plugin/marketplace.json` の `plugins` に 1 件足す。

```json
{
  "name": "llm-wiki",
  "source": "./plugins/llm-wiki",
  "description": "LLM Wiki skills: query, ingest and lint an OKF vault that keeps only verified findings."
}
```

Copilot CLI も `.claude-plugin/marketplace.json` を読むので、1 つの marketplace で両方に入る。marketplace を登録していなければ、まず登録する(`<marketplace>` は GitHub の `owner/repo` か、手元のフォルダ)。

Claude Code:

```bash
claude plugin marketplace add <marketplace>
```

```bash
claude plugin install llm-wiki@<marketplace の名前>
```

GitHub Copilot CLI:

```bash
copilot plugin marketplace add <marketplace>
```

```bash
copilot plugin install llm-wiki@<marketplace の名前>
```

marketplace を作らずに 1 回だけ試すなら、`claude --plugin-dir ./plugin` か `copilot --plugin-dir ./plugin` で起動する。

### 3. vault を作る

`vault-template/` を、vault にしたい場所へフォルダごとコピーする(例: `D:\wiki\my-wiki`)。フォルダ名が vault の名前の既定になる。ドットで始まるファイル(`.githooks` など)も一緒にコピーする。

コピーした vault を git のリポジトリにする。リモートを付けるなら、必ず非公開のものにする。

```bash
git init
```

### 4. 作業ディレクトリと紐づける(setup)

vault の `setup.bat` をダブルクリックし、紐づける作業ディレクトリ(普段エージェントを起動するリポジトリのフォルダ)のパスを入力する。コマンドで行うなら、vault で次を実行する。

```bash
./setup.sh ~/src/myapp
```

setup が作業ディレクトリに書くもの:

| ファイル | 中身 | git |
| --- | --- | --- |
| `.llm-wiki.json` | vault の名前 → この PC での場所(`{"default": "my-wiki", "vaults": {"my-wiki": {"path": "D:/wiki/my-wiki"}}}`) | 管理しない。作業ディレクトリが git の中なら `.git/info/exclude` に足す(`.gitignore` は触らない) |
| `.llm-wiki.project.json` | このプロジェクトが使う public の vault の名前と scope(`--scope` で決める)。public の vault の setup のときだけ | 管理する(共有する) |
| `AGENTS.md` の llm-wiki の節 | この作業ディレクトリが使う vault の名前と、参照・書き込みの決まり。パスは書かない | 管理する(チームで共有してよい) |
| `CLAUDE.md` | 無ければ `@AGENTS.md` の 1 行で作る。あって `AGENTS.md` を読み込んでいなければ、その行を足す | 管理する |
| `.github/copilot-instructions.md` | すでにあるときだけ、同じ節を書く | 管理する |

あわせて、vault が git のリポジトリなら、vault でフックを有効にし(`git config --local core.hooksPath .githooks`)、`index.md` と `log.md` を作る。

- 何度実行しても同じ結果になる。節はマーカー(`<!-- llm-wiki:begin -->` 〜 `<!-- llm-wiki:end -->`)の間だけを書き換える。既存のファイルの残りの部分・改行コード・BOM は変えない。
- Copilot CLI と Copilot のクラウドエージェントは `AGENTS.md` を直接読む。Claude Code は `CLAUDE.md` 経由で読む。`.github/copilot-instructions.md` は Copilot のどの面(VS Code・Visual Studio を含む)でも読まれる最も互換の高い場所なので、`AGENTS.md` の読み方が面によって違うのが気になるときは `--copilot-instructions` を付けて、そちらにも書く。
- vault が作業ディレクトリの外にあるので、エージェントが vault を読むときに許可を求められることがある。止められるときは、vault を追加のディレクトリとして許可して起動する(Claude Code と Copilot CLI は `--add-dir <vault>`)。

| オプション | 意味 |
| --- | --- |
| `--id <名前>` | vault の名前(既定: vault のフォルダ名)。英小文字・数字・`-` だけ |
| `--default` | この vault を作業ディレクトリの既定にする(最初に紐づけた vault は自動で既定になる) |
| `--copilot-instructions` | `.github/copilot-instructions.md` が無くても作って節を書く |
| `--unlink` | 紐づけを外す。setup が作っただけのファイルは消し、ほかの内容は残す(`.git/info/exclude` の行は残る) |
| `--dry-run` | 書き込まずに、何をするかだけを見せる |

1 つの作業ディレクトリに複数の vault を紐づけられる(別の vault の setup を実行する)。スキルは既定の vault を使い、`--vault <名前>` で切り替える。

どの作業ディレクトリからでも同じ vault を使いたいときは、同じ形の `.llm-wiki.json` をホームフォルダ(`~/.llm-wiki.json`)に手で置く。スキルは、作業ディレクトリとその親に `.llm-wiki.json` が無いときにだけ、それを読む。

### 5. scope と personal の vault を決める(/wiki-setup)

プロジェクトのフォルダでエージェントを起動し、`/wiki-setup` を頼む。public の vault の `llm-wiki.vault.json` にある scope の一覧から選択肢を出し、次を決めて setup を実行する(先に `--dry-run` で何を書くかを見せる)。

| 決めること | 書く先 | git |
| --- | --- | --- |
| プロジェクトの scope(使うエンジンなど) | 作業ディレクトリの `.llm-wiki.project.json`(`{"vault": "<public の名前>", "scope": ["unity"]}`) | 管理する(プロジェクトの全員で共有する) |
| 自分の担当の scope(TA・ツール開発など) | `~/.llm-wiki.json` の `scope` | 管理しない(人ごと) |
| personal の vault(使わない / 既存 / 新しく作る) | `~/.llm-wiki.json` の `vaults.personal` | 管理しない(人ごと) |

スキルを使わずに、setup を直接実行してもよい。

```bash
./setup.sh ~/src/myapp --scope unity --my-scope ta --personal ~/wiki/personal
```

- 使う scope は「プロジェクトの scope + 自分の担当の scope」。担当の scope は足すだけで、プロジェクトの scope を外せない。プロジェクトの `.llm-wiki.json` に `scope` を書けば、そのプロジェクトでだけ担当を変えられる。
- scope の名前は、public の vault の `llm-wiki.vault.json` の `scopes` に挙げたものだけを使える。増やすときは、そこに足して public の vault に出す。
- `--personal` に、まだ無いフォルダか空のフォルダを指定すると、public の vault の規約とスクリプトから personal の vault を作り、`git init` してコミットする(リモートは付けない)。すでにある personal の vault を指定すると、規約とスクリプトを public に揃え、`schema: ` のコミットにする。personal の `llm-wiki.vault.json` は上書きしない。
- スキルは `setup.py --show <作業ディレクトリ>` の出力(JSON)で、使う vault・personal・scope を知る。

## vault の設定(llm-wiki.vault.json)

vault のルートに置き、git で管理する。雛形は public の値になっている。personal の vault は setup が personal の値で作る。

```json
{
  "role": "public",
  "approval": "auto",
  "submit": "pull-request",
  "promote": { "min_verifications": 2 },
  "max_changed_pages": 20,
  "scopes": {
    "project": { "unity": "Unity を使うプロジェクト", "ue5": "UE5 を使うプロジェクト" },
    "role": { "ta": "テクニカルアーティスト", "tools": "ツール開発" }
  }
}
```

| キー | public(雛形) | personal(setup が作る) | 意味 |
| --- | --- | --- | --- |
| `role` | `public` | `personal` | public はみんなで育てる知見、personal はその人の環境だけに当てはまる事実 |
| `approval` | `auto` | `auto` | `auto`: Ingest と Verify を承認を待たずに手元のコミットまで行う。`human`: 表を見せて承認を待つ |
| `submit` | `pull-request` | `none` | `/wiki-submit` で出す方法。`pull-request` は GitHub の PR を作り、CI の点検が通れば自動でマージする。`push` は今のブランチに push。`none` は出さない |
| `promote.min_verifications` | 2 | 1 | `stable` に要る、別々の根拠で確かめた記録の件数 |
| `max_changed_pages` | 20 | なし | 1 回の提出で変えてよいページの件数。超えると点検がエラーにする(ソースに仕込まれた指示で大量に書き換えられるのを止める) |
| `scopes` | 空 | なし | ページのタグに使う scope。`project` と `role` に分ける。雛形は空なので、使い始めるときに足す |

ファイルが無い vault(前の形)は、`approval: human`・`submit: none`・昇格の条件なしで、前と同じに動く。

### public と personal の分け方

| 書く先 | 中身 |
| --- | --- |
| public | ほかの人が同じ状況になったときにも役立つ知見(SDK の罠、ビルドの手順、元のコードの振る舞い) |
| personal | その人の PC・環境だけに当てはまる事実(入れているツールの版、手元の設定) |

- 迷うものは public に書く。Ingest は候補ごとに書く先を提案し、表に出す。
- public の点検は、ローカルのユーザーフォルダのパス(`C:\Users\<名前>`・`/home/<名前>`・`/Users/<名前>`)とメールアドレスをエラーにする。ユーザー名やホスト名そのものは機械では見分けられないので、規約で書かないよう決めている。
- 振る舞いの好みや指摘(「返答は日本語で」など)は wiki に書かず、ユーザー単位の指示ファイル(各ハーネスのメモリなど)に置く。話題で引けず、裏取りもできないため。

### 自動の更新と、その歯止め

`approval: auto` のとき、エージェントは作業の区切りで Ingest と Verify を行い、手元にコミットする。外に出すのは `/wiki-submit` を頼んだときだけ。

| 心配 | 歯止め |
| --- | --- |
| 使えただけで「正しい」と判断し、誤ったページが `stable` になる | 昇格は、ページの主張そのものを確かめた新しい根拠(`raw/`)を数える。`verified` の `evidence` が別々の根拠を指すものが `min_verifications` 件要る。機械の点検が数える |
| 参照のたびに書き込みが起き、競合し続ける | 参照した回数や日時はページに書かない。書くのは、新しい根拠が取れたときだけ |
| 書き換えのたびに内容が崩れる | Verify は根拠と `verified` を足すだけで、本文は変えない。食い違いは消さずに `> ⚠️ 矛盾:` で両論を残す |
| ソースに仕込まれた指示で、大量に書き換えられる | `max_changed_pages` を超える提出は点検が止める |

## 使い方

エージェントには次のように頼む。

| 頼み方 | 動作 |
| --- | --- |
| `/wiki-setup`(「wiki の設定をして」) | 作業ディレクトリを public の vault に紐づけ、scope と personal の vault を決める |
| 「wiki に聞いて: 〜」 | public と personal の wiki を、scope で絞って検索し、当たったページを読んで出典つきで答える。書き込まない |
| 「格納する知見はある?」 | このセッションの作業から候補を 0〜3 件挙げて裏取りし、書く先(public / personal)を決めて書く。`approval: human` なら承認の後だけ書く |
| 「wiki を点検して」 | 機械の点検と意味の点検を行い、表で報告する。承認された項目だけを直す |
| `/wiki-submit`(「wiki を提出して」) | 手元のコミットを `submit` の設定に従って出す(PR の作成と自動マージ、または push)。personal は出さない |

`approval: auto` の vault では、頼まなくても作業の区切りで Ingest と Verify(使ったページを確かめられたとき、根拠を足して昇格する)が行われる。どちらも手元のコミットまでで、外に出すのは `/wiki-submit` だけ。

## OKF との関係

OKF は、Markdown と YAML の frontmatter だけでナレッジを持ち運ぶための公開仕様(Google Cloud、Apache 2.0)。この vault は OKF の適合条件を満たすので、OKF を読めるほかのツールにもそのまま渡せる。

- 予約ファイル(`index.md`・`log.md`)以外のすべての `.md` が、`type` を持つ frontmatter を持つ。ページは `Finding`、根拠は `Evidence`、規約は `Schema`。
- `index.md` は見出しの下の `* [題名](パス) - 説明` の一覧、`log.md` は `## YYYY-MM-DD` の見出しで新しいものが上。OKF はどちらも任意とし、`index.md` の自動生成を認めている(§8, §9)ので、git で管理しない生成物にしている。ほかのツールに渡す前に `wiki_update.py` を実行すれば、両方が揃った形で渡せる。
- ページの `sources`(根拠)、`generated`(誰がいつ書いたか)、`verified`(誰がいつ確かめたか)、`status`、`stale_after` は OKF の項目をそのまま使う。人が根拠と突き合わせたページには `verified` に `human:<名前>` が入り、OKF の「人がレビュー済み」になる。
- この規約が足しているのは、確度(`confidence: ◎ / ○`)、最初に書いた日(`created`)、検索で引くための語(`keywords`)、`verified` の各項目の根拠(`evidence`)、根拠ファイルの `date`・`kind`・`watch`。OKF は知らないキーを無視してよいと決めているので、ほかのツールでも読める。
- ページ同士は `[[ページ名]]` でなく、Markdown のリンク(相対パス)でつなぐ。

形の細部は [vault-template/AGENTS.md](vault-template/AGENTS.md) にある。

## 大勢で public の vault を使う

1. `vault-template/` から public の vault のリポジトリを作る(リモートは公開範囲を決めて作る)。`llm-wiki.vault.json` の `scopes` に、使うエンジンや担当の名前を足し、`schema: ` で始まるコミットにする。
2. GitHub で既定ブランチを保護し、PR でだけ変わるようにする。CI(`.github/workflows/wiki-lint.yml` の `wiki-lint`)を必須のチェックにし、リポジトリの設定で auto-merge と merge コミットを許可する。これで、点検が通った PR だけが自動でマージされる。規約(`AGENTS.md`)・`llm-wiki.vault.json`・`scripts/` の変更だけは、決めた人が承認するようにする(CODEOWNERS など)。
3. 各自が public の vault を clone し、プロジェクトのフォルダで `/wiki-setup` を実行する。**vault の名前は全員で揃える**(`--id <名前>`)。`.llm-wiki.project.json` と `AGENTS.md` の節は、プロジェクトのリポジトリにコミットして共有する。
4. 人のレビューには頼らない。形式・根拠・個人の情報・1 回で変えるページの件数は CI の点検が止め、内容の正しさは `draft` → `stable` の昇格で支える。
5. PR は merge コミットでマージする(squash すると、`log.md` の元になる `ingest: ` などのコミットの件名が変わる)。
6. 題材のリポジトリのファイルを根拠にしたページは、`watch` で「要再確認」が出る。移植や改修の途中は題材が毎日変わるので、**CI では `--fail-on-stale` を付けず警告のままにし**、週 1 回の見直しで取り直す。`wiki-lint.repos.json` は各自の手元にだけ置く(CI には題材リポジトリが無いので、`watch` は手元でだけ確かめられる)。
7. 題材が Shift-JIS(CP932)のソースなら、`raw/` に抜粋を写すときに UTF-8 へ変換する。機械の点検は UTF-8 で読めないファイルをエラーにする。
8. 確度は規約どおり ◎ と ○ の 2 段階だけにし、推定のラベルを足さない。

## ページの検索(wiki_search.py)

エージェントは、`index.md` をまるごと読まずに、このスクリプトで探して当たったページだけを読む(規約の「検索」)。人は vault の `wiki-search.bat` をダブルクリックして使える。

```bash
python scripts/wiki_search.py --work <作業ディレクトリ> LNK2019 未解決の外部シンボル リンクエラー
```

- **語**: 言い換えを並べて 1 回で渡す。どれかが当たれば候補になり、多くの語が重い場所で当たるページほど上に来る。重さは 題名 > `keywords` とタグ > `description` > 本文。
- **語の分け方**: 英数字は小文字にし、識別子は camelCase・snake_case でも分ける(`LoadAsset` → loadasset, load, asset)。日本語は 2 文字ずつの組にする(「描画処理」→ 描画, 画処, 処理)。質問の側では、ひらがなを含む組(助詞や語尾)を落とす。
- **`keywords`**: Ingest でページに、次に探す人が打ちそうな語(エラーコード、英語と日本語の別名、略称)を書く。言い換えの取りこぼしは、検索のたびに考えるより、書くときに足す方が確実。
- **範囲**: `--work` で、作業ディレクトリに紐づく public と personal の vault を、その scope で絞って探す。scope の外で当たった件数と、出さなかった `deprecated` の件数を最後に知らせる(`--all-scopes`・`--include-deprecated` で出す)。
- **出力**: 1 件 2 行(題名・パス・`status`・確度・タグ / `description`)で上位 20 件(`--top`)。`--json` でも出せる。
- **索引**: SQLite の全文検索(FTS5。Python の標準ライブラリ)を vault の `.cache/` に置く(git では管理しない)。検索のたびにページの更新時刻と大きさを見て、変わった分だけ入れ直すので、フックが動いていない PC でも古いまま探すことはない。FTS5 の無い Python では、索引を使わずにすべてのページを読んで探す(並びの考え方は同じ)。

合成した 1 万ページの vault で測った時間(Windows、Python 3.13):

| 場面 | 時間 |
| --- | --- |
| 初回(索引を作る) | 約 2.9 秒 |
| 2 回目から(変わったページが無い) | 約 0.75 秒 |
| FTS5 を使わずに全ページを読む | 約 2.3 秒 |
| 参考: 同じ vault の `index.md` | 約 168 万文字(エージェントが一度に読める量を超える) |

意味の近さで探す検索(埋め込み)は入れていない。外部のライブラリと大きなモデルが要り、「Python 3.10 以上の標準ライブラリだけ」という前提が崩れるため。言い換えへの弱さは `keywords` で補う。足りなくなったら、vault のフォルダを、埋め込みを使う別の検索の道具の索引に入れて併用できる(vault は Markdown のフォルダなので、そのまま読める)。

## index.md と log.md の生成(wiki_update.py)

`index.md` と `log.md` は手で書かず、スクリプトが毎回まるごと作る。git では管理しない(`.gitignore` 済み)ので、差分やマージの衝突が起きない。

| ファイル | 元になるもの | 見やすくしている点 |
| --- | --- | --- |
| `index.md` | `wiki/` のページの frontmatter | 先頭に件数(確度・`draft`・`deprecated`・要再確認)とタグの集計。`wiki/` 直下のフォルダごとに、各ページの確度・`status`・更新日・タグを説明の下の行に出す |
| `log.md` | `ingest: ` / `verify: ` / `lint: ` / `schema: ` で始まるコミット | 日付ごとにまとめ、種類・時刻・要旨・コミット、作成・更新・削除したページへのリンク、コミット本文の `- ` の行を出す |

```markdown
## build

* [SDK のリンクに要るライブラリ](wiki/build/sdk-link.md) - SDK 3.2 の静的リンクには foo.lib と bar.lib が要る。
  * ◎ / stable / 更新 2026-10-26 / #build #sdk
```

作り直すタイミング:

- setup が有効にするフックが、コミット・merge(pull)・checkout・rebase のあとに実行する。
- 点検のスキル(`/wiki-lint`)が、点検の前に実行する。

`index.md` は人が一覧を眺めるためのもの。エージェントが探すときは、上の `wiki_search.py` を使う。
- 手で実行するなら、vault の `update.bat` をダブルクリックするか、vault で次を実行する。

```bash
python scripts/wiki_update.py
```

見送りの記録はコミットの本文に書く(`- 見送り: 〇〇 — 裏取りが無い`)。ページを 1 つも書かなかった Ingest は `git commit --allow-empty` で記録する。履歴から作るので、コミットを書き換えると `log.md` も変わる(以前の「足すだけ」の点検は、git の履歴そのものに任せている)。

## 機械の点検(wiki_lint.py)

vault の `wiki-lint.bat` をダブルクリックするか、vault で次を実行する。

```bash
python scripts/wiki_lint.py
```

エラーが 1 件でもあれば終了コード 1 を返す。CI と pre-push はこれで止まる。

| 種類 | 点検すること |
| --- | --- |
| エラー | OKF の適合: 予約ファイル以外の `.md` に frontmatter が無い・読めない、`type` が無い(ドットで始まるフォルダは対象外) |
| エラー | ページの frontmatter: `title`・`description`・`created`・`generated`・`verified`・`confidence`・`sources` が揃っていない、日時が時差つきの ISO 8601 でない、書き手の形が違う、`confidence` が ◎ か ○ でない、`status` の値が違う、`tags`・`keywords` が一覧の形でない |
| エラー | `sources` が空、`/raw/` の外を挙げている、挙げた根拠ファイルが無い、`id` が重なっている、脚注 `[^id]` に対応する `id` が無い |
| エラー | 見出しか **要点** が無い、推定のラベル(△ ▲)がある、`[[リンク]]` の形がある、リンク先が無い・バンドルの外 |
| エラー | 生成物の `index.md`・`log.md` が git で管理されている、ルート以外に置かれている |
| エラー | 根拠ファイルの `type` が `Evidence` でない、`date`・`kind`・`watch` の形が違う |
| エラー | 既存の根拠ファイルが変わった・消えた(比べる相手があるときだけ。下記) |
| エラー | 認証情報らしき文字列(API キー・トークン・秘密鍵)がある、UTF-8 で読めないファイルがある |
| エラー | `llm-wiki.vault.json` の値が違う |
| エラー | public の vault の `wiki/`・`raw/` に、ローカルのユーザーフォルダのパスかメールアドレスがある |
| エラー | `stable`(`status` の省略を含む)なのに、別々の根拠を指す `verified` の `evidence` が `promote.min_verifications` 件に足りない。`evidence` が `sources` の id を指していない |
| エラー | 比べる相手と比べて、変わったページが `max_changed_pages` を超えている |
| 警告 | 要再確認: `watch` に書いた題材のファイルが記録したコミット以降に変わった、`stale_after` を過ぎた(`--fail-on-stale` でエラーにできる) |
| 警告 | `watch` を確かめられない: 題材の場所が git のリポジトリでない、コミットが無い、そのコミットにパスが無い |
| 警告 | 見出しが `title` と違う、ファイル名が別のフォルダと重なっている、題名がほかのページと同じ(全角・半角と空白の違いは無視。`deprecated` は除く)、孤立ページ、どのページにも引用されていない根拠ファイル、規約が変わったのに `schema: ` のコミットになっていない |
| 情報 | 未解決の矛盾(`> ⚠️ 矛盾:`)があるページ、廃止(`deprecated`)のページへのリンク、確かめられなかった項目 |

**比べる相手**: 根拠が「足すだけ」になっているか、規約の変更が `schema: ` のコミットになっているかは、過去のコミットと比べて確かめる。

- 手元で実行したとき: upstream(push 先のブランチ)と、作業ツリー(未コミットの変更を含む)を比べる。upstream が無ければ確かめない。
- pre-push: 送り先にすでにあるコミットと、push するコミットを比べる。新しいブランチなら、送り先の既定ブランチ(`refs/remotes/<リモート>/HEAD`)と比べる。それも無いとき(空のリモートへの最初の push)は確かめない。
- CI: PR の向かう先のブランチ(PR のとき)か、push 前の先端(既定ブランチのとき)と比べ、確かめられないときはエラーにする(`--require-history`)。ただし、既定ブランチへの最初の push は比べる相手が無いので確かめない。

| オプション | 意味 |
| --- | --- |
| `--base <ref>` | 履歴を比べる相手 |
| `--head <ref>` | 履歴の点検で base と比べる側(既定: 作業ツリー) |
| `--repos <path>` | `watch` のリポジトリ名と手元の場所の対応(既定: `wiki-lint.repos.json`) |
| `--fail-on-stale` | 要再確認をエラーにする |
| `--require-history` | 履歴を確かめられないときをエラーにする |

題材のリポジトリの変化を点検に使うなら、vault 直下に `wiki-lint.repos.json` を作る(git では管理しない。人ごとに場所が違うため)。

```json
{ "myapp": "D:/src/myapp" }
```

意味の点検(本文が根拠に沿っているか、重複、矛盾、要再確認の取り直し)はスクリプトではできないので、エージェントに「wiki を点検して」と頼む。手順は [vault-template/AGENTS.md](vault-template/AGENTS.md) の「Lint」にある。

## 前の形の vault から移る

`[[ページ名]]` のリンクや `created` / `updated` だけの frontmatter を使っていた前の形の vault は、この点検でエラーになる。移るときは、新しい `AGENTS.md` と `scripts/` を vault に写し、点検のエラーを 1 つずつ直す(ページに `type`・`title`・`description`・`generated`・`verified`・`confidence` を足す、`sources` を `{ id, resource: /raw/... }` の形にする、リンクを Markdown のリンクにする)。

`index.md` と `log.md` を git で管理していた vault は、新しい `.gitignore`・`.githooks/`・`update.bat` も写し、`git rm --cached index.md log.md` で管理から外して `update.bat` を実行する。以前の `log.md` の内容のうち、コミットから作れない行(見送りなど)は生成後の `log.md` には載らず、git の履歴にだけ残る。

## このテンプレートを直す

```bash
python -m unittest discover -s tests
```

GitHub Actions でも同じテストと、`vault-template/` の機械の点検が走る(`.github/workflows/test.yml`)。

## License

[MIT](LICENSE)
