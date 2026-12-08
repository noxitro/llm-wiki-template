# llm-wiki

LLM エージェントが維持するナレッジ wiki(vault)の雛形。vault を読み書きするスキルも、vault の中に入っている。
作業の中で**裏取りできた知見だけ**を、次のセッションでそのまま前提にできる形で残す。

- vault は [Open Knowledge Format](https://github.com/GoogleCloudPlatform/knowledge-catalog/blob/main/okf/SPEC.md)(OKF)v0.2 に沿った、Markdown と git だけのフォルダ。ベクトル DB・埋め込み・MCP は要らない
- **1 つのリポジトリ = 1 つの vault + その vault 専用のスキル**。規約・スクリプト・スキルが一緒に変わるので、vault を pull すれば全部がそろって新しくなる(下記「vault とスキルを 1 つのリポジトリにする理由」)
- スキルは Claude Code と GitHub Copilot CLI の両方で動く。setup がホームフォルダのスキルの場所にリンクを張る(プラグインや marketplace は使わない)
- 根拠(`raw/`)とページ(`wiki/`)を分ける。根拠は足すだけで、変えない・消さない
- 規約に沿っているかは、スクリプト(`wiki_lint.py`)が LLM を使わずに検査する
- 一覧(`index.md`)と履歴(`log.md`)はスクリプト(`wiki_update.py`)が作る生成物で、git では管理しない
- ページはスクリプト(`wiki_search.py`)で探し、当たったページだけを読む。`index.md` をまるごと読まないので、ページが 1 万を超えても読む量は増えない
- vault の場所は人ごとに違うので、作業ディレクトリのローカルな設定ファイル(`.llm-wiki.json`)で解決する。git で共有されるファイルにはパスを書かない
- vault は 2 種類: みんなで育てる **global** と、その人の環境だけに当てはまる事実を置く手元の **personal**。スキルは global の vault にあり、personal も扱う
- **scope**(プロジェクトで決める範囲と、人ごとの担当)で、読むページを絞る
- 新しいページは `draft` で入り、別々の根拠で決めた件数だけ確かめられると `stable` に上がる(機械の点検が数える)

## 入っているもの

| 場所 | 中身 | 使い方 |
| --- | --- | --- |
| `vault-template/` | vault の雛形(規約・スキル・空の `wiki/` と `raw/`・点検・生成・検索・setup) | 中身を新しいリポジトリにコピーして、vault として使う |
| `tests/` | `setup.py`・`wiki_lint.py`・`wiki_update.py`・`wiki_search.py` のテスト | このテンプレートを直すときに使う |

`vault-template/` の中身:

| 場所 | 中身 |
| --- | --- |
| `AGENTS.md` | 規約(vault の設定、global と personal、scope、ページと根拠の形、status と昇格、格納の条件、Query / Ingest / Verify / Submit / Lint の手順、git、規約・スクリプト・スキルの変え方) |
| `llm-wiki.vault.json` | vault の設定(役割・承認・提出の方法・昇格の条件・1 回で変えてよいページ数・scope の一覧)。下記「vault の設定」 |
| `CLAUDE.md` | Claude Code 向けに `AGENTS.md` を読み込むだけのファイル |
| `.claude/skills/` | スキル 5 本(`wiki-setup` / `wiki-query` / `wiki-ingest` / `wiki-lint` / `wiki-submit`)。この vault に合わせて書き足してよい。ドットで始まるフォルダなので、wiki のページとしては扱われない |
| `wiki/` / `raw/` | 空(ページと根拠はここに増えていく) |
| `setup.bat` / `setup.sh` | 作業ディレクトリと紐づけ、スキルのリンクを張る(下記)。`setup.bat` はダブルクリックで動く |
| `wiki-lint.bat` | 機械の点検をダブルクリックで実行する |
| `update.bat` | `index.md` と `log.md` をダブルクリックで作り直す |
| `wiki-search.bat` | ページをダブルクリックで探す(語を打つと、当たったページが出る) |
| `scripts/setup.py` / `scripts/wiki_lint.py` / `scripts/wiki_update.py` / `scripts/wiki_search.py` | 上の 4 つの本体 |
| `scripts/llm-wiki.schema.json` / `scripts/llm-wiki.vault.schema.json` | `.llm-wiki.json` と `llm-wiki.vault.json` の JSON Schema(エディタの補完と検査に使われる) |
| `.githooks/` | push の前に機械の点検を走らせる(`pre-push`)。コミット・merge・checkout・rebase のあとに `index.md` と `log.md` を作り直す(`post-*`) |
| `.github/workflows/wiki-lint.yml` | GitHub Actions で、PR と既定ブランチへの push のたびに機械の点検を走らせる(自動マージはこれが通ったときだけ) |

必要なもの: git と Python 3.10 以上(標準ライブラリだけで動く)。

## 使い始める

### 1. vault のリポジトリを作る(最初の 1 回だけ)

このリポジトリを clone し、`vault-template/` の**中身**を新しいフォルダにコピーする。ドットで始まるファイルとフォルダ(`.claude`・`.githooks`・`.github` など)も一緒にコピーする。フォルダ名が vault の名前の既定になる。

Windows(PowerShell)の例:

```powershell
git clone https://github.com/noxitro/llm-wiki-template.git
```

```powershell
robocopy llm-wiki-template\vault-template D:\wiki\my-wiki /E
```

git のリポジトリにして、最初のコミットを作る。リモートを付けるなら、必ず非公開のものにする。

```powershell
cd D:\wiki\my-wiki; git init; git add -A; git commit -m "schema: llm-wiki の雛形から作る"
```

`llm-wiki.vault.json` の `scopes` と `submit` を、使い方に合わせて直す(下記「vault の設定」)。直したら `schema: ` で始まるコミットにする。

GitHub の GitHub Actions を使うなら、ここで非公開のリポジトリを作って push する。テンプレートからもう一度作るのは、別の vault が要るときだけ。

### 2. 各 PC で vault を clone して setup する

2 台目以降の PC は、テンプレートから作り直さず、**1 で作った vault のリポジトリを clone する**(PC ごとに作ると、wiki が PC ごとに分かれてしまう)。最初の PC では、1 で作ったフォルダをそのまま使う。

vault の `setup.bat` をダブルクリックし、紐づける作業ディレクトリ(普段エージェントを起動するリポジトリのフォルダ)のパスを入力する。コマンドで行うなら、vault で次を実行する。

```bash
./setup.sh ~/src/myapp
```

setup がすること:

| 対象 | 中身 | git |
| --- | --- | --- |
| `~/.claude/skills/wiki-*`・`~/.agents/skills/wiki-*` | vault の `.claude/skills/wiki-*` へのリンク(Windows はジャンクションなので、管理者の権限は要らない)。Claude Code は `~/.claude/skills`、GitHub Copilot CLI は `~/.agents/skills` を読む | (ホームフォルダ) |
| `.llm-wiki.json` | vault の名前 → この PC での場所(`{"default": "my-wiki", "vaults": {"my-wiki": {"path": "D:/wiki/my-wiki"}}}`) | 管理しない。作業ディレクトリが git の中なら `.git/info/exclude` に足す(`.gitignore` は触らない) |
| `.llm-wiki.project.json` | このプロジェクトが使う global の vault の名前と scope(`--scope` で決める)。global の vault の setup のときだけ | 管理する(共有する) |
| `AGENTS.md` の llm-wiki の節 | この作業ディレクトリが使う vault の名前と、参照・書き込みの決まり。パスは書かない | 管理する(チームで共有してよい) |
| `CLAUDE.md` | 無ければ `@AGENTS.md` の 1 行で作る。あって `AGENTS.md` を読み込んでいなければ、その行を足す | 管理する |
| `.github/copilot-instructions.md` | すでにあるときだけ、同じ節を書く | 管理する |

あわせて、vault が git のリポジトリなら、vault でフックを有効にし(`git config --local core.hooksPath .githooks`)、`index.md` と `log.md` を作る。

- 何度実行しても同じ結果になる。節はマーカー(`<!-- llm-wiki:begin -->` 〜 `<!-- llm-wiki:end -->`)の間だけを書き換える。既存のファイルの残りの部分・改行コード・BOM は変えない。
- スキルのリンク: 同じ名前のリンクが別の場所を指していれば、この vault に張り替える(前のリンク先の中身は消さない)。リンクでない同じ名前のフォルダがあれば触らずに警告するので、退けてからもう一度実行する。vault から消えたスキルのリンクは外す。
- 1 台の PC でスキルのリンクを持てる global の vault は 1 つ(スキルの名前が同じなので)。2 つ目の vault を紐づけるときは `--no-skills` を付ける。
- Copilot CLI と Copilot のクラウドエージェントは `AGENTS.md` を直接読む。Claude Code は `CLAUDE.md` 経由で読む。`.github/copilot-instructions.md` は Copilot のどの面(VS Code・Visual Studio を含む)でも読まれる最も互換の高い場所なので、`AGENTS.md` の読み方が面によって違うのが気になるときは `--copilot-instructions` を付けて、そちらにも書く。
- vault が作業ディレクトリの外にあるので、エージェントが vault を読むときに許可を求められることがある。止められるときは、vault を追加のディレクトリとして許可して起動する(Claude Code と Copilot CLI は `--add-dir <vault>`)。

| オプション | 意味 |
| --- | --- |
| `--id <名前>` | vault の名前(既定: vault のフォルダ名)。英小文字・数字・`-` だけ。**全部の PC で揃える** |
| `--default` | この vault を作業ディレクトリの既定にする(最初に紐づけた vault は自動で既定になる) |
| `--copilot-instructions` | `.github/copilot-instructions.md` が無くても作って節を書く |
| `--no-skills` | スキルのリンクを張らない |
| `--skills` | スキルのリンクを張る(作業ディレクトリを指定しなくてよい)。`git worktree` の作業フォルダで setup を実行したときは既定で張らないので、そこに張りたいときもこれを付ける |
| `--remove-skills` | この vault を指すスキルのリンクを外す(ほかのリンクとフォルダは触らない) |
| `--unlink` | 紐づけを外す。setup が作っただけのファイルは消し、ほかの内容は残す(`.git/info/exclude` の行とスキルのリンクは残る) |
| `--dry-run` | 書き込まずに、何をするかだけを見せる |

1 つの作業ディレクトリに複数の vault を紐づけられる(別の vault の setup を実行する)。スキルは既定の vault を使い、`--vault <名前>` で切り替える。

どの作業ディレクトリからでも同じ vault を使いたいときは、同じ形の `.llm-wiki.json` をホームフォルダ(`~/.llm-wiki.json`)に手で置く。スキルは、作業ディレクトリとその親に `.llm-wiki.json` が無いときにだけ、それを読む。

### 3. 更新する

vault を pull するだけ。規約・スクリプト・スキルがそろって新しくなる(スキルはリンクなので、入れ直しは要らない)。ただし、スキルが**増えた**ときは、そのリンクを張るために `setup.bat --skills` を 1 回実行する(スキルが `setup.py --show` の `skills_missing` を見て知らせる)。

```bash
git pull
```

personal の vault の規約とスクリプトは自動ではそろわない。古くなるとスキルが知らせるので、そのときに `setup.bat --personal <personal の vault>` を実行する。

### 4. scope と personal の vault を決める(/wiki-setup)

プロジェクトのフォルダでエージェントを起動し、`/wiki-setup` を頼む。global の vault の `llm-wiki.vault.json` にある scope の一覧から選択肢を出し、次を決めて setup を実行する(先に `--dry-run` で何を書くかを見せる)。

| 決めること | 書く先 | git |
| --- | --- | --- |
| プロジェクトの scope(使うエンジンなど) | 作業ディレクトリの `.llm-wiki.project.json`(`{"vault": "<global の名前>", "scope": ["unity"]}`) | 管理する(プロジェクトの全員で共有する) |
| 自分の担当の scope(TA・ツール開発など) | `~/.llm-wiki.json` の `scope` | 管理しない(人ごと) |
| personal の vault(使わない / 既存 / 新しく作る) | `~/.llm-wiki.json` の `vaults.personal` | 管理しない(人ごと) |

スキルを使わずに、setup を直接実行してもよい。

```bash
./setup.sh ~/src/myapp --scope unity --my-scope ta --personal ~/wiki/personal
```

- 使う scope は「プロジェクトの scope + 自分の担当の scope」。担当の scope は足すだけで、プロジェクトの scope を外せない。プロジェクトの `.llm-wiki.json` に `scope` を書けば、そのプロジェクトでだけ担当を変えられる。
- scope の名前は、global の vault の `llm-wiki.vault.json` の `scopes` に挙げたものだけを使える。増やすときは、そこに足して global の vault に出す。
- `--personal` に、まだ無いフォルダか空のフォルダを指定すると、global の vault の規約とスクリプトから personal の vault を作り(スキルは写さない。global の vault のスキルが personal も扱う)、`git init` してコミットする(リモートは付けない)。すでにある personal の vault を指定すると、規約とスクリプトを global に揃え、`schema: ` のコミットにする。personal の `llm-wiki.vault.json` は上書きしない。
- スキルは `setup.py --show <作業ディレクトリ>` の出力(JSON)で、使う vault・personal・scope を知る。personal の vault の規約とスクリプトが global より古いと、その vault に `"outdated": true` が付く。

### 5. 導入先で調整する・テンプレートの直しを取り込む

作った vault(導入先)が本体になる。テンプレートは、最初の雛形と、スクリプトを直す場所として使う。

| 変えたいもの | 直す場所 |
| --- | --- |
| スキルの挙動(`.claude/skills/`)・規約(`AGENTS.md`)・設定(`llm-wiki.vault.json`)・CI | **導入先**で直す。使い方の好みで決まるもので、テンプレートに戻さなくてよい |
| スクリプト(`scripts/`)・フック(`.githooks/`)の不具合の修正や機能の追加 | **テンプレート**で直してテストを通し、導入先に写す(テストはテンプレートにだけある) |

導入先での直し方は、規約の「規約・スクリプト・スキルを変える」のとおり(別の作業フォルダで直し、人が確かめる PR で出す)。

テンプレートのスクリプトとフックを導入先に写すには、テンプレートの setup を、導入先の作業フォルダを指して実行する。写すのは `scripts/`・`.githooks/`・起動用の `.bat` と `setup.sh` だけで、導入先で直した規約・スキル・設定・CI には触れない。コミットはしないので、差分を確かめてから `schema: ` で始まるコミットにして PR で出す。

```powershell
cd D:\wiki\my-wiki; git fetch; git worktree add ..\my-wiki-dev -b schema/update-scripts origin/main
```

```powershell
python llm-wiki-template\vault-template\scripts\setup.py --update-scripts D:\wiki\my-wiki-dev
```

- 先に `--dry-run` を付けると、何が変わるかだけを見られる。
- 導入先にしか無いスクリプトは消さずに残し、そう知らせる。CI(`.github/workflows/wiki-lint.yml`)がテンプレートと違うときも知らせる(点検の呼び方が変わっていれば手で直す)。
- 導入先のスクリプトにコミットしていない変更があると、上書きせずに止まる。
- 導入先で、点検(`wiki_lint.py`)が確かめている決まり(frontmatter のキー、`status` の値、昇格の条件など)を変えると、点検とずれる。その場合は、点検もテンプレートで直してから写す。書き方の指示やスキルの手順だけの変更なら、この心配はない。

## vault の設定(llm-wiki.vault.json)

vault のルートに置き、git で管理する。雛形は global の値になっている。personal の vault は setup が personal の値で作る。

```json
{
  "role": "global",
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

| キー | global(雛形) | personal(setup が作る) | 意味 |
| --- | --- | --- | --- |
| `role` | `global` | `personal` | global はみんなで育てる知見、personal はその人の環境だけに当てはまる事実 |
| `approval` | `auto` | `auto` | `auto`: Ingest と Verify を承認を待たずに手元のコミットまで行う。`human`: 表を見せて承認を待つ |
| `submit` | `pull-request` | `none` | `/wiki-submit` で出す方法。`pull-request` は GitHub の PR を作り、CI の点検が通れば自動でマージする。`push` は今のブランチに push。`none` は出さない |
| `promote.min_verifications` | 2 | 1 | `stable` に要る、別々の根拠で確かめた記録の件数 |
| `max_changed_pages` | 20 | なし | 1 回の提出で変えてよいページの件数。超えると点検がエラーにする(ソースに仕込まれた指示で大量に書き換えられるのを止める) |
| `scopes` | 空 | なし | ページのタグに使う scope。`project` と `role` に分ける。雛形は空なので、使い始めるときに足す |

ファイルが無い vault(前の形)は、`approval: human`・`submit: none`・昇格の条件なしで、前と同じに動く。

### global と personal の分け方

| 書く先 | 中身 |
| --- | --- |
| global | ほかの人が同じ状況になったときにも役立つ知見(SDK の罠、ビルドの手順、元のコードの振る舞い) |
| personal | その人の PC・環境だけに当てはまる事実(入れているツールの版、手元の設定) |

- 迷うものは global に書く。Ingest は候補ごとに書く先を提案し、表に出す。
- global の点検は、ローカルのユーザーフォルダのパス(`C:\Users\<名前>`・`/home/<名前>`・`/Users/<名前>`)とメールアドレスをエラーにする。ユーザー名やホスト名そのものは機械では見分けられないので、規約で書かないよう決めている。
- 振る舞いの好みや指摘(「返答は日本語で」など)は wiki に書かず、ユーザー単位の指示ファイル(各ハーネスのメモリなど)に置く。話題で引けず、裏取りもできないため。

### 自動の更新と、その歯止め

`approval: auto` のとき、エージェントは作業の区切りで Ingest と Verify を行い、手元にコミットする。外に出すのは `/wiki-submit` を頼んだときだけ。

| 心配 | 歯止め |
| --- | --- |
| 使えただけで「正しい」と判断し、誤ったページが `stable` になる | 昇格は、ページの主張そのものを確かめた新しい根拠(`raw/`)を数える。`verified` の `evidence` が別々の根拠を指すものが `min_verifications` 件要る。機械の点検が数える |
| 参照のたびに書き込みが起き、競合し続ける | 参照した回数や日時はページに書かない。書くのは、新しい根拠が取れたときだけ |
| 書き換えのたびに内容が崩れる | Verify は根拠と `verified` を足すだけで、本文は変えない。食い違いは消さずに `> ⚠️ 矛盾:` で両論を残す |
| ソースに仕込まれた指示で、大量に書き換えられる | `max_changed_pages` を超える提出は点検が止める |
| 自動の提出に、規約・スクリプト・スキルの変更が紛れて自動でマージされる | Ingest などのコミットは `wiki/` と `raw/` だけ。`/wiki-submit` はそれ以外に触れるコミットを出さない。`/wiki-submit` が作る `wiki/` で始まるブランチは、pre-push と CI の点検(`--content-only`)が `wiki/` と `raw/` 以外の変更をエラーにする。人が出すほかのブランチの PR は、ページと一緒でもよい(人が確かめる) |

## 使い方

エージェントには次のように頼む。

| 頼み方 | 動作 |
| --- | --- |
| `/wiki-setup`(「wiki の設定をして」) | 作業ディレクトリを global の vault に紐づけ、scope と personal の vault を決める |
| 「wiki に聞いて: 〜」 | global と personal の wiki を、scope で絞って検索し、当たったページを読んで出典つきで答える。書き込まない |
| 「格納する知見はある?」 | このセッションの作業から候補を 0〜3 件挙げて裏取りし、書く先(global / personal)を決めて書く。`approval: human` なら承認の後だけ書く |
| 「wiki を点検して」 | 機械の点検と意味の点検を行い、表で報告する。承認された項目だけを直す |
| `/wiki-submit`(「wiki を提出して」) | 手元のコミットを `submit` の設定に従って出す(PR の作成と自動マージ、または push)。personal は出さない |

`approval: auto` の vault では、頼まなくても作業の区切りで Ingest と Verify(使ったページを確かめられたとき、根拠を足して昇格する)が行われる。どちらも手元のコミットまでで、外に出すのは `/wiki-submit` だけ。

## OKF との関係

OKF は、Markdown と YAML の frontmatter だけでナレッジを持ち運ぶための公開仕様(Google Cloud、Apache 2.0)。この vault は OKF の適合条件を満たすので、OKF を読めるほかのツールにもそのまま渡せる。

- 予約ファイル(`index.md`・`log.md`)以外のすべての `.md` が、`type` を持つ frontmatter を持つ。ページは `Finding`、根拠は `Evidence`、規約は `Schema`。
- `index.md` は見出しの下の `* [題名](パス) - 説明` の一覧、`log.md` は `## YYYY-MM-DD` の見出しで新しいものが上。OKF はどちらも任意とし、`index.md` の自動生成を認めている(§8, §9)ので、git で管理しない生成物にしている。ほかのツールに渡す前に `wiki_update.py` を実行すれば、両方が揃った形で渡せる。
- ページの `sources`(根拠)、`generated`(誰がいつ書いたか)、`verified`(誰がいつ確かめたか)、`status`、`stale_after` は OKF の項目をそのまま使う。人が根拠と突き合わせたページには `verified` に `human:<名前>` が入り、OKF の「人がレビュー済み」になる。
- この規約が足しているのは、確度(`confidence: ◎ / ○`)、最初に書いた日(`created`)、検索で引くための語(`keywords`)、`verified` の各項目の根拠(`evidence`)、根拠ファイルの `date`・`kind`・`watch`。OKF は知らないキーを無視してよいと決めているので、ほかのツールでも読める。
- OKF は `status` を任意とし、省略を `stable` と読む(§5.4)。この規約は `status` を必須にして、書き忘れが `stable` として通らないようにしている。必ず書いてあるページは OKF としてもそのまま読める。
- ページ同士は `[[ページ名]]` でなく、Markdown のリンク(相対パス)でつなぐ。

### 使っていない OKF の項目

OKF はどれも任意としているので、使わなくても適合は崩れない。項目を足すか迷ったら、この表の理由がまだ成り立つかを先に確かめる。

| OKF の項目 | 節 | 使わない理由 |
| --- | --- | --- |
| `sources` の `usage_count`・`usage_window`(根拠が使われた回数と期間) | §5.1 | 参照のたびに書き込みが要り、競合し続ける(上の「自動の更新と、その歯止め」)。書くのは新しい根拠が取れたときだけにしている |
| `sources` の `last_modified`(根拠が最後に変わった日時) | §5.1 | 根拠ファイルは足すだけで変えないので、値が変わらない |
| `sources` の `title`・`author` | §5.1 | 根拠は `raw/` のファイルで、表示名はそのファイルの `title` に、確かめた者と日時はページの `verified` にある。同じことを 2 か所に書くことになる |
| ページ直下の `resource`(ページが説明する実体の URI) | §4.1 | ページは 1 つの話題の知見で、1 つの実体に結び付くとは限らない。題材のファイルが変わったら確かめ直す役は、根拠ファイルの `watch` が担っている |
| Attested Computation(`runtime`・`parameters`・`computation`・`executor`・`attester`) | §10 | 指標の決まった計算方法と、その実行の証明のための仕組み。この vault が置くのは開発の知見で、対象が違う。`type` も `Finding`・`Evidence`・`Schema` の 3 つに絞っている |
| `references/` フォルダ | §6.3 | 根拠の置き場所は `raw/` にしている。OKF でも慣習で、適合条件ではない |
| 本文の見出し `# Schema`・`# Examples`・`# Computation` | §4.2 | データ資産の説明のための慣習。ページは `# <title>` と `**要点**` で始める形にしている |
| サブフォルダごとの `index.md` | §3 | 一覧はルートの 1 つを生成している。ページが増えて 1 つでは読めなくなったら見直す |

逆に、OKF より狭くしているところもある。`title`・`description`・`generated`・`verified`・`sources`・`status` と `sources` の `id` は必須(OKF は任意か推奨)、`sources` の `resource` は `/raw/` のファイルだけ(OKF は URL も認める)、リンク切れは点検のエラー(OKF は読む側が拒否しないよう求めている)。裏取りのある知見だけを置くための決まりで、理由は [vault-template/AGENTS.md](vault-template/AGENTS.md) の各節にある。

形の細部は [vault-template/AGENTS.md](vault-template/AGENTS.md) にある。

## 大勢で global の vault を使う

1. `vault-template/` から global の vault のリポジトリを作る(リモートは公開範囲を決めて作る)。`llm-wiki.vault.json` の `scopes` に、使うエンジンや担当の名前を足し、`schema: ` で始まるコミットにする。
2. GitHub で既定ブランチを保護し、PR でだけ変わるようにする。CI(`.github/workflows/wiki-lint.yml` の `wiki-lint`)を必須のチェックにし、リポジトリの設定で auto-merge と merge コミットを許可する。これで、点検が通った PR だけが自動でマージされる。`wiki/` と `raw/` の外(規約・設定・`scripts/`・`.claude/skills/`・`.githooks/`・`.github/`)の変更だけは、決めた人が承認するようにする。例: `.github/CODEOWNERS` に `* @<担当のチーム>` と書き、`/wiki/` と `/raw/` にはオーナーを付けない行を足して、ルールセットで「コードオーナーのレビュー」を必須にする(オーナーの付いたファイルを変えた PR にだけかかる)。`/wiki-submit` が作る `wiki/` で始まるブランチの PR に、ページと根拠以外の変更が入っていれば CI の点検が落とす。
3. 各自が global の vault を clone し、vault の `setup.bat` でスキルのリンクを張ってから、プロジェクトのフォルダで `/wiki-setup` を実行する。**vault の名前は全員で揃える**(`--id <名前>`)。`.llm-wiki.project.json` と `AGENTS.md` の節は、プロジェクトのリポジトリにコミットして共有する。
4. 人のレビューには頼らない。形式・根拠・個人の情報・1 回で変えるページの件数は CI の点検が止め、内容の正しさは `draft` → `stable` の昇格で支える。
5. PR は merge コミットでマージする(squash すると、`log.md` の元になる `ingest: ` などのコミットの件名が変わる)。
6. 題材のリポジトリのファイルを根拠にしたページは、`watch` で「要再確認」が出る。移植や改修の途中は題材が毎日変わるので、**CI では `--fail-on-stale` を付けず警告のままにし**、週 1 回の見直しで取り直す。`wiki-lint.repos.json` は各自の手元にだけ置く(CI には題材リポジトリが無いので、`watch` は手元でだけ確かめられる)。
7. 題材が Shift-JIS(CP932)のソースなら、`raw/` に抜粋を写すときに UTF-8 へ変換する。機械の点検は UTF-8 で読めないファイルをエラーにする。
8. 確度は規約どおり ◎ と ○ の 2 段階だけにし、推定のラベルを足さない。
9. 規約・スクリプト・スキルを直す人は、普段の clone とは別の作業フォルダで、リモートの既定ブランチから始めて直し(`git worktree add ../<vault>-dev -b <ブランチ> origin/main`)、人が確かめる PR で出す(vault の `AGENTS.md` の「規約・スクリプト・スキルを変える」)。マージされれば、全員が pull するだけでそろう。

## vault とスキルを 1 つのリポジトリにする理由

スキルを marketplace(別のリポジトリ)で配り、vault に規約を置く形だと、規約を変えるたびにスキルも直して、2 か所で PR を出し、各 PC で 2 つを更新することになる。スキルを薄くしても、この手間は消えない。vault の中にスキルを置けば、規約・スクリプト・スキルが 1 つの PR で変わり、ずれた状態が起きない。

| 場面 | vault の中にスキル(この形) | スキルを別のリポジトリで配る |
| --- | --- | --- |
| 知見が増える | 同じ(`wiki/` と `raw/` にコミットして `/wiki-submit`) | 同じ |
| 規約やスキルを直す | PR 1 つ、各 PC は pull 1 回 | 2 つのリポジトリで PR と更新 |
| 新しい PC | vault を clone して setup | vault と marketplace の両方を入れる |
| 2 つ目の vault・別のチーム | スキルの名前がぶつかる(`--no-skills` で片方だけにする) | 1 組のスキルを使い回せる |

決め方: **1 台の PC で使う global の vault が 1 つで、スキルを使う人がみなその vault を読めるなら、この形**。どちらかが崩れたら、vault の `.claude/skills/` をプラグインとして別に配る形を考える。

## ページの検索(wiki_search.py)

エージェントは、`index.md` をまるごと読まずに、このスクリプトで探して当たったページだけを読む(規約の「検索」)。人は vault の `wiki-search.bat` をダブルクリックして使える。

```bash
python scripts/wiki_search.py --work <作業ディレクトリ> LNK2019 未解決の外部シンボル リンクエラー
```

- **語**: 言い換えを並べて 1 回で渡す。どれかが当たれば候補になり、多くの語が重い場所で当たるページほど上に来る。重さは 題名 > `keywords` とタグ > `description` > 本文。
- **語の分け方**: 英数字は小文字にし、識別子は camelCase・snake_case でも分ける(`LoadAsset` → loadasset, load, asset)。日本語は 2 文字ずつの組にする(「描画処理」→ 描画, 画処, 処理)。質問の側では、ひらがなを含む組(助詞や語尾)を落とす。
- **`keywords`**: Ingest でページに、次に探す人が打ちそうな語(エラーコード、英語と日本語の別名、略称)を書く。言い換えの取りこぼしは、検索のたびに考えるより、書くときに足す方が確実。
- **範囲**: `--work` で、作業ディレクトリに紐づく global と personal の vault を、その scope で絞って探す。scope の外で当たった件数と、出さなかった `deprecated` の件数を最後に知らせる(`--all-scopes`・`--include-deprecated` で出す)。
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
| エラー | ページの frontmatter: `title`・`description`・`created`・`generated`・`verified`・`confidence`・`sources`・`status` が揃っていない、日時が時差つきの ISO 8601 でない、書き手の形が違う、`confidence` が ◎ か ○ でない、`status` の値が違う、`tags`・`keywords` が一覧の形でない |
| エラー | `sources` が空、`/raw/` の外を挙げている、挙げた根拠ファイルが無い、`id` が重なっている、脚注 `[^id]` に対応する `id` が無い |
| エラー | 見出しか **要点** が無い、推定のラベル(△ ▲)がある、`[[リンク]]` の形がある、リンク先が無い・バンドルの外 |
| エラー | 生成物の `index.md`・`log.md` が git で管理されている、ルート以外に置かれている |
| エラー | 根拠ファイルの `type` が `Evidence` でない、`date`・`kind`・`watch` の形が違う |
| エラー | 既存の根拠ファイルが変わった・消えた(比べる相手があるときだけ。下記) |
| エラー | 認証情報らしき文字列(API キー・トークン・秘密鍵)がある、UTF-8 で読めないファイルがある |
| エラー | `llm-wiki.vault.json` の値が違う |
| エラー | global の vault の `wiki/`・`raw/` に、ローカルのユーザーフォルダのパスかメールアドレスがある |
| エラー | `stable` なのに、別々の根拠を指す `verified` の `evidence` が `promote.min_verifications` 件に足りない。`evidence` が `sources` の id を指していない |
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

みんなで育てる vault の `role` は、前は `public` という名前だった(公開のリポジトリと紛らわしいので `global` に変えた)。`llm-wiki.vault.json` に `"role": "public"` と書いてある vault はそのまま `global` として読まれるが、エディタの検査には出るので `"role": "global"` に書き直す。導入先の規約とスキルの「public」も、合わせて「global」に直す。

`status` を省略していたページも、この点検でエラーになる(以前は省略を `stable` と読んでいた)。`--update-scripts` でスクリプトを写したら、導入先の規約の `status` を必須に直し、省略していたページに `status: stable` を足す(`promote.min_verifications` が 2 以上で、確かめた記録が足りないページは `status: draft`)。

`index.md` と `log.md` を git で管理していた vault は、新しい `.gitignore`・`.githooks/`・`update.bat` も写し、`git rm --cached index.md log.md` で管理から外して `update.bat` を実行する。以前の `log.md` の内容のうち、コミットから作れない行(見送りなど)は生成後の `log.md` には載らず、git の履歴にだけ残る。

### プラグイン(marketplace)でスキルを入れていた場合

前の版はスキルを `plugin/` に分けていた。移るときは:

1. 前のスキルを外す(`claude plugin uninstall llm-wiki` など。`~/.claude/skills` などに手でリンクしていたなら、そのリンクを消す。setup はリンクなら張り替えるので、消さなくてもよい)。
2. vault に、このテンプレートの `vault-template/.claude/skills/` と新しい `AGENTS.md`・`scripts/`・`.gitignore` を写し、`schema: ` で始まるコミットにする。
3. 各 PC で vault を pull し、`setup.bat --skills` を実行する。

## このテンプレートを直す

```bash
python -m unittest discover -s tests
```

GitHub Actions でも同じテストと、`vault-template/` の機械の点検が走る(`.github/workflows/test.yml`)。

## License

[MIT](LICENSE)
