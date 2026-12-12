# llm-wiki

LLM エージェントが維持するナレッジ wiki(vault)の雛形。vault を読み書きするスキルも、vault の中にプラグインとして入っている。使う人は vault のリポジトリを marketplace として登録するだけで、手で clone しない。
作業の中で**裏取りできた知見だけ**を、次のセッションでそのまま前提にできる形で残す。

- vault は [Open Knowledge Format](https://github.com/GoogleCloudPlatform/knowledge-catalog/blob/main/okf/SPEC.md)(OKF)v0.2 に沿った、Markdown と git だけのフォルダ。ベクトル DB・埋め込み・MCP は要らない
- **1 つのリポジトリ = 1 つの vault + その vault 専用のスキル(プラグイン)**。vault のリポジトリがそのまま marketplace になる。規約・スクリプト・スキルが 1 つの PR で一緒に変わる(下記「vault とスキルを 1 つのリポジトリにする理由」)
- スキルは Claude Code と GitHub Copilot CLI の両方で、marketplace から入れられる(`/plugin marketplace add <owner>/<vault>`)
- 書き込みは、スキルがホームフォルダに持つ vault の作業用 clone から、一時 worktree を切って行う。まだ出していないコミットは手元のブランチ `wiki/pending` に貯まり、`/<vault>:wiki-submit` で PR になる(下記「手元の作業用 clone」)
- vault のリポジトリは、中身の `vault/`(ページ・根拠・vault 固有の決まり・設定。OKF のバンドル)と、道具の `plugin/`(共通の規約・スキル・スクリプト)に分かれる
- 根拠(`vault/raw/`)とページ(`vault/wiki/`)を分ける。根拠は足すだけで、変えない・消さない
- 規約に沿っているかは、スクリプト(`wiki_lint.py`)が LLM を使わずに検査する
- 一覧(`index.md`)と履歴(`log.md`)はスクリプト(`wiki_update.py`)が作る生成物で、git では管理しない
- ページはスクリプト(`wiki_search.py`)で探し、当たったページだけを読む。`index.md` をまるごと読まないので、ページが 1 万を超えても読む量は増えない
- vault の場所は人ごとに違うので、作業ディレクトリのローカルな設定ファイル(`.llm-wiki.json`)で解決する。git で共有されるファイルにはパスを書かない
- vault は 2 種類: みんなで育てる **global** と、その人の環境だけに当てはまる事実を置く手元の **personal**。スキルは global の vault のプラグインにあり、personal も扱う
- **scope**(プロジェクトで決める範囲と、人ごとの担当)で、読むページを絞る
- 新しいページは `draft` で入り、別々の根拠で決めた件数だけ確かめられると `stable` に上がる(機械の点検が数える)

## 入っているもの

| 場所 | 中身 | 使い方 |
| --- | --- | --- |
| `vault-template/` | vault のリポジトリの雛形(規約・スキル・空の `vault/wiki/` と `vault/raw/`・点検・生成・検索・setup) | 中身を新しいリポジトリにコピーして、vault として使う |
| `tests/` | `setup.py`・`wiki_lint.py`・`wiki_update.py`・`wiki_search.py`・`wiki_vault.py` のテスト | このテンプレートを直すときに使う |

`vault-template/` の中身:

| 場所 | 中身 |
| --- | --- |
| `AGENTS.md` / `CLAUDE.md` | リポジトリ自体(規約・スクリプト・スキル・設定・CI)を直す人とエージェント向けの指示。構成と、どこを直すか、変え方。wiki を読み書きするだけなら読まなくてよい |
| `vault/` | vault の中身。OKF のバンドルはここ(ページのパスや `sources` の `/raw/...` は、ここからのパス) |
| `vault/wiki/` / `vault/raw/` | 空(ページと根拠はここに増えていく) |
| `vault/AGENTS.md` | その vault 固有の決まり。共通の規約に足すだけで、導入先で手で書く。冒頭で `../plugin/schema.md` を読むよう指示している |
| `vault/CLAUDE.md` | Claude Code 向けに `vault/AGENTS.md` と共通の規約を読み込むだけのファイル |
| `vault/llm-wiki.vault.json` | vault の設定(役割・承認・提出の方法・昇格の条件・1 回で変えてよいページ数・scope の一覧)。下記「vault の設定」 |
| `plugin/schema.md` | 共通の規約(vault の設定、global と personal、scope、ページと根拠の形、status と昇格、格納の条件、Query / Ingest / Verify / Submit / Lint の手順、git)。機械の点検と同じ版で、スクリプトと一緒にテンプレートから写す(導入先では直さない) |
| `plugin/skills/` | スキル 5 本(`wiki-setup` / `wiki-query` / `wiki-ingest` / `wiki-lint` / `wiki-submit`。この vault に合わせて書き足してよい) |
| `plugin/.claude-plugin/plugin.json` | プラグインのマニフェスト(名前 = vault の名前、`repository` = vault の URL) |
| `.claude-plugin/marketplace.json` | vault のリポジトリを marketplace として登録するためのマニフェスト。プラグイン 1 つ(`./plugin`)を載せる |
| `setup.bat` / `setup.sh` | 作業ディレクトリと紐づける(下記)。ふだんは `/<vault>:wiki-setup` がスキルから実行するので、手で使うのは vault を管理する人だけ。`setup.bat` はダブルクリックで動く |
| `wiki-lint.bat` | 機械の点検をダブルクリックで実行する |
| `update.bat` | `vault/index.md` と `vault/log.md` をダブルクリックで作り直す |
| `wiki-search.bat` | ページをダブルクリックで探す(語を打つと、当たったページが出る) |
| `plugin/scripts/setup.py` / `wiki_lint.py` / `wiki_update.py` / `wiki_search.py` | 上の 4 つの本体 |
| `plugin/scripts/wiki_vault.py` | スキルが使う、作業用 clone と一時 worktree の管理(下記「手元の作業用 clone」) |
| `plugin/scripts/llm-wiki.schema.json` / `llm-wiki.vault.schema.json` | `.llm-wiki.json` と `llm-wiki.vault.json` の JSON Schema(エディタの補完と検査に使われる) |
| `.githooks/` | push の前に機械の点検を走らせる(`pre-push`)。コミット・merge・checkout・rebase のあとに `vault/index.md` と `vault/log.md` を作り直す(`post-*`) |
| `.github/workflows/wiki-lint.yml` | GitHub Actions で、PR と既定ブランチへの push のたびに機械の点検を走らせる(自動マージはこれが通ったときだけ) |

必要なもの: git と Python 3.10 以上(標準ライブラリだけで動く)。PR で出すなら GitHub CLI(`gh`)。

## 使い始める

### 1. vault のリポジトリを作る(vault を管理する人が最初の 1 回だけ)

このリポジトリを clone し、`vault-template/` の**中身**を新しいフォルダにコピーする。ドットで始まるファイルとフォルダ(`.claude-plugin`・`.githooks`・`.github` など)も一緒にコピーする。

Windows(PowerShell)の例:

```powershell
git clone https://github.com/noxitro/llm-wiki-template.git
```

```powershell
robocopy llm-wiki-template\vault-template D:\wiki\my-wiki /E
```

vault の名前と URL を決めて、マニフェストに書く。名前は英小文字・数字・`-` だけで、`personal` は使えない。**この名前がスキルの名前空間になる**(`/my-wiki:wiki-ingest`)。

| ファイル | 書くもの |
| --- | --- |
| `plugin/.claude-plugin/plugin.json` | `name`: vault の名前 / `repository`: vault のリポジトリの URL(スキルがこの URL から clone する) |
| `.claude-plugin/marketplace.json` | `name`: vault の名前(marketplace の名前)/ `owner.name`: 管理するチームの名前 / `plugins[0].name`: vault の名前 |

`vault/llm-wiki.vault.json` の `scopes` と `submit` を、使い方に合わせて直す(下記「vault の設定」)。この vault だけの決まり(ページのフォルダの分け方など)があれば `vault/AGENTS.md` に書く。git のリポジトリにして最初のコミットを作り、GitHub に**非公開**のリポジトリを作って push する。

```powershell
cd D:\wiki\my-wiki; git init; git add -A; git commit -m "schema: llm-wiki の雛形から作る"
```

マニフェストの名前の食い違いや、`repository` の書き忘れは、機械の点検(`wiki_lint.py`)が知らせる。テンプレートからもう一度作るのは、別の vault が要るときだけ。

### 2. 各 PC でプラグインを入れる

vault は手で clone しない。Claude Code で、vault のリポジトリを marketplace として登録し、プラグインを入れる。

```
/plugin marketplace add <owner>/my-wiki
/plugin install my-wiki@my-wiki
```

GitHub Copilot CLI でも同じ marketplace を使える(`copilot plugin marketplace add <owner>/my-wiki` のあと `copilot plugin install my-wiki@my-wiki`)。

- 非公開のリポジトリは、git の資格情報で読む。Claude Code は自分のトークンを持たないので、先に `gh auth login` のあと `gh auth setup-git` を実行しておく。
- 第三者の marketplace は、自動更新が既定でオフ。`/plugin` の Marketplaces タブで、この marketplace の自動更新を有効にしておくと、規約やスキルの変更が次の起動で届く。
- チームで揃えるなら、プロジェクトの `.claude/settings.json` に `extraKnownMarketplaces` と `enabledPlugins` を書いてコミットする(`/plugin marketplace add <owner>/my-wiki --scope project` で書き出せる)。それでも、各自が一度 install する必要がある。

### 3. プロジェクトを紐づける(/my-wiki:wiki-setup)

プロジェクトのフォルダでエージェントを起動し、`/my-wiki:wiki-setup` を頼む。スキルが、vault の作業用 clone を `~/.llm-wiki/vaults/my-wiki/` に作り(下記「手元の作業用 clone」)、その中の `plugin/scripts/setup.py` で作業ディレクトリを紐づける。scope と personal の vault もここで決める(下記 4)。

setup がすること:

| 対象 | 中身 | git |
| --- | --- | --- |
| `.llm-wiki.json` | vault の名前 → この PC での場所(`{"default": "my-wiki", "vaults": {"my-wiki": {"path": "~/.llm-wiki/vaults/my-wiki"}}}`) | 管理しない。作業ディレクトリが git の中なら `.git/info/exclude` に足す(`.gitignore` は触らない) |
| `.llm-wiki.project.json` | このプロジェクトが使う global の vault の名前と scope(`--scope` で決める)。global の vault の setup のときだけ | 管理する(共有する) |
| `AGENTS.md` の llm-wiki の節 | この作業ディレクトリが使う vault の名前と、参照・書き込みの決まり。パスは書かない | 管理する(チームで共有してよい) |
| `CLAUDE.md` | 無ければ `@AGENTS.md` の 1 行で作る。あって `AGENTS.md` を読み込んでいなければ、その行を足す | 管理する |
| `.github/copilot-instructions.md` | すでにあるときだけ、同じ節を書く | 管理する |

あわせて、vault の作業用 clone でフックを有効にし(`git config --local core.hooksPath .githooks`)、`vault/index.md` と `vault/log.md` を作る。

- 何度実行しても同じ結果になる。節はマーカー(`<!-- llm-wiki:begin -->` 〜 `<!-- llm-wiki:end -->`)の間だけを書き換える。既存のファイルの残りの部分・改行コード・BOM は変えない。
- Copilot CLI と Copilot のクラウドエージェントは `AGENTS.md` を直接読む。Claude Code は `CLAUDE.md` 経由で読む。`.github/copilot-instructions.md` は Copilot のどの面(VS Code・Visual Studio を含む)でも読まれる最も互換の高い場所なので、`AGENTS.md` の読み方が面によって違うのが気になるときは `--copilot-instructions` を付けて、そちらにも書く。
- vault の作業用 clone と一時 worktree は作業ディレクトリの外(`~/.llm-wiki/`)にあるので、エージェントが読み書きするときに許可を求められることがある。止められるときは、`~/.llm-wiki` を追加のディレクトリとして許可して起動する(Claude Code と Copilot CLI は `--add-dir ~/.llm-wiki`)。

| オプション | 意味 |
| --- | --- |
| `--id <名前>` | vault の名前(既定: プラグインの名前)。**全部の PC で揃える** |
| `--default` | この vault を作業ディレクトリの既定にする(最初に紐づけた vault は自動で既定になる) |
| `--copilot-instructions` | `.github/copilot-instructions.md` が無くても作って節を書く |
| `--skills` | スキルのリンクをホームフォルダ(`~/.claude/skills`・`~/.agents/skills`)に張る。**プラグインを使えないハーネスのためだけ**のもの。プラグインと一緒に使うと、スキルが二重に出る |
| `--remove-skills` | この vault を指すスキルのリンクを外す(前の版の `.plugin/skills/`・`.claude/skills/` を指すものも) |
| `--unlink` | 紐づけを外す。setup が作っただけのファイルは消し、ほかの内容は残す(`.git/info/exclude` の行は残る) |
| `--dry-run` | 書き込まずに、何をするかだけを見せる |

1 つの作業ディレクトリに複数の vault を紐づけられる(別の vault のプラグインを入れて、その `wiki-setup` を実行する)。スキルは既定の vault を使い、`--vault <名前>` で切り替える。

どの作業ディレクトリからでも同じ vault を使えるように、スキルの `sync` が `~/.llm-wiki.json` に vault の場所と URL を登録する。`setup.py --show` は、作業ディレクトリ(とその親)の `.llm-wiki.json` と `~/.llm-wiki.json` を合わせて読み、同じ名前の vault は作業ディレクトリの方を使う。

### 4. scope と personal の vault を決める(/my-wiki:wiki-setup)

プロジェクトのフォルダでエージェントを起動し、`/my-wiki:wiki-setup` を頼む。global の vault の `vault/llm-wiki.vault.json` にある scope の一覧から選択肢を出し、次を決めて setup を実行する(先に `--dry-run` で何を書くかを見せる)。

| 決めること | 書く先 | git |
| --- | --- | --- |
| プロジェクトの scope(使うエンジンなど) | 作業ディレクトリの `.llm-wiki.project.json`(`{"vault": "<global の名前>", "scope": ["unity"]}`) | 管理する(プロジェクトの全員で共有する) |
| 自分の担当の scope(TA・ツール開発など) | `~/.llm-wiki.json` の `scope` | 管理しない(人ごと) |
| personal の vault(使わない / 既存 / 新しく作る) | `~/.llm-wiki.json` の `vaults.personal` | 管理しない(人ごと) |

スキルを使わずに、作業用 clone の setup を直接実行してもよい。

```bash
python ~/.llm-wiki/vaults/my-wiki/plugin/scripts/setup.py ~/src/myapp --scope unity --my-scope ta --personal ~/.llm-wiki/personal
```

- 使う scope は「プロジェクトの scope + 自分の担当の scope」。担当の scope は足すだけで、プロジェクトの scope を外せない。プロジェクトの `.llm-wiki.json` に `scope` を書けば、そのプロジェクトでだけ担当を変えられる。
- scope の名前は、global の vault の `vault/llm-wiki.vault.json` の `scopes` に挙げたものだけを使える。増やすときは、そこに足して global の vault に出す。
- `--personal` に、まだ無いフォルダか空のフォルダを指定すると、global の vault と同じ構成で personal の vault を作り(共通の規約・スクリプト・フック・起動用のファイルと、`vault/AGENTS.md` の雛形を写す。スキルは写さない。global の vault のスキルが personal も扱う)、`git init` してコミットする(リモートは付けない)。すでにある personal の vault を指定すると、共通の規約とスクリプトを global に揃え、`schema: ` のコミットにする。personal の `vault/AGENTS.md` と `vault/llm-wiki.vault.json` は上書きしない。
- スキルは `setup.py --show <作業ディレクトリ>` の出力(JSON)で、使う vault・personal・scope を知る。各 vault には、場所(`path`)のほかに、ページと根拠の場所(`bundle`)、共通の規約(`schema`)、vault 固有の決まり(`rules`)のパスも出る。personal の vault の共通の規約とスクリプトが global より古いと、その vault に `"outdated": true` が付く。

### 5. 更新する

- 規約とスクリプトは、スキルの `sync`(どのスキルも最初に実行する)が fetch して、作業用 clone の読む位置を進めるときに新しくなる。
- スキル(プラグイン)は、`/plugin marketplace update my-wiki` のあと `/reload-plugins`(自動更新を有効にしていれば、次の起動で)新しくなる。古いままだと、`sync` が `plugin_outdated` で知らせ、スキルが人に伝える。
- personal の vault の共通の規約とスクリプトは自動ではそろわない。古くなるとスキルが知らせるので、そのときに `/my-wiki:wiki-setup` で揃える(setup の `--personal <personal の vault>`)。

### 6. 導入先で調整する・テンプレートの直しを取り込む

作った vault(導入先)が本体になる。テンプレートは、最初の雛形と、共通の規約とスクリプトを直す場所として使う。

| 変えたいもの | 直す場所 |
| --- | --- |
| vault 固有の決まり(`vault/AGENTS.md`)・設定(`vault/llm-wiki.vault.json`)・スキルの挙動(`plugin/skills/`)・マニフェスト(`.claude-plugin/`・`plugin/.claude-plugin/`)・CI・ルートの `AGENTS.md` | **導入先**で直す。使い方の好みで決まるもので、テンプレートに戻さなくてよい |
| 共通の規約(`plugin/schema.md`)・スクリプト(`plugin/scripts/`)・フック(`.githooks/`)・起動用のファイル | **テンプレート**で直してテストを通し、導入先に写す(テストはテンプレートにだけある) |

規約を共通と固有に分けているのは、点検(`wiki_lint.py`)が確かめる決まりを、点検と同じ版で配るため。共通の規約を導入先で直すと、点検とずれ、次に写したときに上書きされる。その vault だけの決まりは `vault/AGENTS.md` に足す。

導入先での直し方は、導入先のルートの `AGENTS.md` の「変え方」のとおり(プラグインの作業用 clone `~/.llm-wiki/` ではなく、手で clone した場所で直し、人が確かめる PR で出す)。

テンプレートの共通の規約とスクリプトを導入先に写すには、テンプレートの setup を、導入先の作業フォルダを指して実行する。写すのは `plugin/schema.md`・`plugin/scripts/`・`.githooks/`・起動用の `.bat` と `setup.sh` だけで、導入先で直した vault 固有の決まり・スキル・設定・CI には触れない。コミットはしないので、差分を確かめてから `schema: ` で始まるコミットにして PR で出す。

```powershell
cd D:\wiki\my-wiki; git fetch; git worktree add ..\my-wiki-dev -b schema/update-scripts origin/main
```

```powershell
python llm-wiki-template\vault-template\plugin\scripts\setup.py --update-scripts D:\wiki\my-wiki-dev
```

- 先に `--dry-run` を付けると、何が変わるかだけを見られる。
- 導入先にしか無いスクリプトは消さずに残し、そう知らせる。CI(`.github/workflows/wiki-lint.yml`)がテンプレートと違うときも知らせる(点検の呼び方が変わっていれば手で直す)。
- 導入先の共通の規約かスクリプトにコミットしていない変更があると、上書きせずに止まる。
- 点検(`wiki_lint.py`)が確かめている決まり(frontmatter のキー、`status` の値、昇格の条件など)を変えたいときは、共通の規約と点検をテンプレートで一緒に直してから写す。`vault/AGENTS.md` で、共通の規約と食い違う決まりを書かない(点検は共通の規約で確かめる)。

## vault の設定(llm-wiki.vault.json)

`vault/llm-wiki.vault.json` に置き、git で管理する。雛形は global の値になっている。personal の vault は setup が personal の値で作る。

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
| `submit` | `pull-request` | `none` | `/<vault>:wiki-submit` で出す方法。`pull-request` は GitHub の PR を作り、CI の点検が通れば自動でマージする。`push` は既定ブランチに直接 push(push の権限が要る)。`none` は出さない |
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

`approval: auto` のとき、エージェントは作業の区切りで Ingest と Verify を行い、手元(作業用 clone の `wiki/pending`)にコミットする。外に出すのは `/<vault>:wiki-submit` を頼んだときだけ。

| 心配 | 歯止め |
| --- | --- |
| 使えただけで「正しい」と判断し、誤ったページが `stable` になる | 昇格は、ページの主張そのものを確かめた新しい根拠(`raw/`)を数える。`verified` の `evidence` が別々の根拠を指すものが `min_verifications` 件要る。機械の点検が数える |
| 参照のたびに書き込みが起き、競合し続ける | 参照した回数や日時はページに書かない。書くのは、新しい根拠が取れたときだけ |
| 書き換えのたびに内容が崩れる | Verify は根拠と `verified` を足すだけで、本文は変えない。食い違いは消さずに `> ⚠️ 矛盾:` で両論を残す |
| ソースに仕込まれた指示で、大量に書き換えられる | `max_changed_pages` を超える提出は点検が止める |
| 自動の提出に、規約・スクリプト・スキルの変更が紛れて自動でマージされる | Ingest などのコミットは `vault/wiki/` と `vault/raw/` だけ。`wiki-submit` はそれ以外に触れるコミットを出さない。`wiki-submit` が作る `wiki/` で始まるブランチは、pre-push と CI の点検(`--content-only`)が `vault/wiki/` と `vault/raw/` 以外の変更をエラーにする。人が出すほかのブランチの PR は、ページと一緒でもよい(人が確かめる) |
| 既定ブランチに入った規約・スクリプト・スキルが、各 PC で自動で使われる | スキルの `sync` は、fetch した vault のスクリプトとフックを、そのまま各 PC で実行する。既定ブランチを保護し、`vault/wiki/` と `vault/raw/` の外の変更は人のレビューを必須にする(下記「大勢で global の vault を使う」の 2) |

## 使い方

エージェントには次のように頼む。スキルの名前はプラグインの名前(= vault の名前)で始まる(`my-wiki` の例)。

| 頼み方 | 動作 |
| --- | --- |
| `/my-wiki:wiki-setup`(「wiki の設定をして」) | 作業ディレクトリを global の vault に紐づけ、scope と personal の vault を決める |
| 「wiki に聞いて: 〜」 | global と personal の wiki を、scope で絞って検索し、当たったページを読んで出典つきで答える。書き込まない |
| 「格納する知見はある?」 | このセッションの作業から候補を 0〜3 件挙げて裏取りし、書く先(global / personal)を決めて書く。`approval: human` なら承認の後だけ書く |
| 「wiki を点検して」 | 機械の点検と意味の点検を行い、表で報告する。承認された項目だけを直す |
| `/my-wiki:wiki-submit`(「wiki を提出して」) | まだ出していないコミット(`wiki/pending`)を `submit` の設定に従って出す(PR の作成と自動マージ、または push)。personal は出さない |

`approval: auto` の vault では、頼まなくても作業の区切りで Ingest と Verify(使ったページを確かめられたとき、根拠を足して昇格する)が行われる。どちらも手元のコミットまでで、外に出すのは `wiki-submit` だけ。

## 手元の作業用 clone(wiki_vault.py)

スキルは、プラグインのスクリプト `plugin/scripts/wiki_vault.py` で、ホームフォルダの `~/.llm-wiki/` に vault の作業用 clone を持つ。人がこのフォルダを触ることはふつう無い。

| 場所 | 中身 |
| --- | --- |
| `~/.llm-wiki/vaults/<vault>/` | 作業用 clone。作業ツリーは読むためだけ(detached)。まだ出していないページも見える位置(`wiki/pending` の先端)に合わせる |
| `~/.llm-wiki/worktrees/<vault>/<日時>-<種類>-<乱数>/` | 書き込み用・提出用の一時 worktree。書き終えたら外す |
| ブランチ `wiki/pending`(作業用 clone の中) | まだ出していないコミット。**この PC にしか無い**ので、`~/.llm-wiki/` を消すと失われる |

| コマンド | すること |
| --- | --- |
| `sync` | clone(無ければ作る)・fetch・未提出のコミットの載せ直し・読む位置の更新・残骸の片付け。どのスキルも最初に実行する。fetch できなくても(オフライン・認証切れ)、手元にある分で読める |
| `begin` | 書き込み用の一時 worktree を作る。ページと根拠の場所(`bundle` = その中の `vault/`)と、点検に付ける引数(`--base origin/<既定>` など)も返す |
| `end <worktree>` | コミットを `wiki/pending` に入れ、worktree を外す |
| `submit-prepare` | 提出用の worktree を作り、`wiki/pending` をリモートの既定ブランチの最新に載せ直す |
| `submit-done <worktree>` | push した後に、載せ直した結果を `wiki/pending` に入れる。`wiki/pending` は、マージされたあとの `sync` が消す |
| `discard <worktree>` | 人が承認した残骸の worktree を消す |

- **同時に動くセッション**: worktree はどれもブランチを取り出さない(detached)。`end` は `wiki/pending` を比較つきで進め、ほかのセッションが先に進めていたら、その上に載せ直す。同じページを両方で変えて競合したら、worktree を rebase の途中のまま残して止まる。スキルが規約の「競合の解決」で直し、`rebase --continue` のあと、もう一度 `end` する。
- **壊れたとき**: 登録した vault の 1 つが壊れていても、その項目が `error` になるだけで、ほかの vault は使える。clone の中のスクリプトが落ちたときは、プラグインの版で続ける。リモートの既定ブランチの名前が変わったら、取り直す。clone が途中で止まっていたら(最初の取り出しの前など)、次の `sync` が取り出し直す。
- **リモートが進んだとき**: `sync` が `wiki/pending` を既定ブランチの最新に載せ直す。競合したらやめて `conflict` を知らせ(読む位置は `wiki/pending` のまま)、競合は提出のときに解く。
- **残骸**: 1 日より古い worktree のうち、きれいで中身が入っているものは `sync` が外す。書きかけは消さずに知らせ、人が決める。Windows でファイルが掴まれていて外せなかったものも、1 日たったあとの `sync` が片付ける。
- **読む場所で書いてしまったとき**: 作業用 clone の作業ツリーで直接コミットされていると、`sync` が `wiki/rescue-<日時>` のブランチに退けて知らせる。
- **資格情報**: git は入力を求めない設定で動かす(`GIT_TERMINAL_PROMPT=0`)。非公開のリポジトリは、`gh auth setup-git` などで資格情報を用意しておく。
- **スクリプトの版**: プラグインのキャッシュにある `wiki_vault.py` は、clone を用意したあと、clone の中の同じスクリプトに処理を渡す。規約・スクリプトは常に vault の最新で動き、スキルだけが古いときは `plugin_outdated` で知らせる。
- `LLM_WIKI_HOME` を設定すると、`~` の代わりにその場所を使う(テスト用)。

## OKF との関係

OKF は、Markdown と YAML の frontmatter だけでナレッジを持ち運ぶための公開仕様(Google Cloud、Apache 2.0)。この vault は OKF の適合条件を満たすので、OKF を読めるほかのツールにもそのまま渡せる。

- OKF のバンドルは `vault/`。予約ファイル(`index.md`・`log.md`)以外のすべての `.md` が、`type` を持つ frontmatter を持つ。ページは `Finding`、根拠は `Evidence`、vault 固有の決まりは `Schema`。共通の規約(`plugin/schema.md`)とスキルはバンドルの外にある。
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
| サブフォルダごとの `index.md` | §3 | 一覧はバンドルの直下の 1 つを生成している。ページが増えて 1 つでは読めなくなったら見直す |

逆に、OKF より狭くしているところもある。`title`・`description`・`generated`・`verified`・`sources`・`status` と `sources` の `id` は必須(OKF は任意か推奨)、`sources` の `resource` は `/raw/` のファイルだけ(OKF は URL も認める)、リンク切れは点検のエラー(OKF は読む側が拒否しないよう求めている)。裏取りのある知見だけを置くための決まりで、理由は [vault-template/plugin/schema.md](vault-template/plugin/schema.md) の各節にある。

形の細部は [vault-template/plugin/schema.md](vault-template/plugin/schema.md) にある。

## 大勢で global の vault を使う

1. `vault-template/` から global の vault のリポジトリを作る(リモートは公開範囲を決めて作る)。`vault/llm-wiki.vault.json` の `scopes` に、使うエンジンや担当の名前を足し、`schema: ` で始まるコミットにする。
2. GitHub で既定ブランチを保護し、PR でだけ変わるようにする。CI(`.github/workflows/wiki-lint.yml` の `wiki-lint`)を必須のチェックにし、リポジトリの設定で auto-merge と merge コミットを許可する。これで、点検が通った PR だけが自動でマージされる。`vault/wiki/` と `vault/raw/` の外(規約・設定・`plugin/`・`.claude-plugin/`・`.githooks/`・`.github/`)の変更だけは、決めた人が承認するようにする(各 PC の `sync` が、既定ブランチのスクリプトとフックをそのまま実行するので、ここは必ず守る)。例: `.github/CODEOWNERS` に `* @<担当のチーム>` と書き、`/vault/wiki/` と `/vault/raw/` にはオーナーを付けない行を足して、ルールセットで「コードオーナーのレビュー」を必須にする(オーナーの付いたファイルを変えた PR にだけかかる)。`wiki-submit` が作る `wiki/` で始まるブランチの PR に、ページと根拠以外の変更が入っていれば CI の点検が落とす。
3. 各自が vault を marketplace として登録してプラグインを入れ、プロジェクトのフォルダで `/<vault>:wiki-setup` を実行する(上の「使い始める」の 2 と 3)。vault の名前はプラグインの名前で決まるので、全員で揃う。`.llm-wiki.project.json` と `AGENTS.md` の節は、プロジェクトのリポジトリにコミットして共有する。
4. 人のレビューには頼らない。形式・根拠・個人の情報・1 回で変えるページの件数は CI の点検が止め、内容の正しさは `draft` → `stable` の昇格で支える。
5. PR は merge コミットでマージする(squash すると、`log.md` の元になる `ingest: ` などのコミットの件名が変わり、各 PC の `wiki/pending` もマージ済みと判定できずに残り続ける)。
6. 題材のリポジトリのファイルを根拠にしたページは、`watch` で「要再確認」が出る。移植や改修の途中は題材が毎日変わるので、**CI では `--fail-on-stale` を付けず警告のままにし**、週 1 回の見直しで取り直す。`wiki-lint.repos.json` は各自の手元にだけ置く(CI には題材リポジトリが無いので、`watch` は手元でだけ確かめられる)。
7. 題材が Shift-JIS(CP932)のソースなら、`raw/` に抜粋を写すときに UTF-8 へ変換する。機械の点検は UTF-8 で読めないファイルをエラーにする。
8. 確度は規約どおり ◎ と ○ の 2 段階だけにし、推定のラベルを足さない。
9. 規約・スクリプト・スキルを直す人は、プラグインの作業用 clone(`~/.llm-wiki/`)でなく、手で clone した場所で、リモートの既定ブランチから始めて直し、人が確かめる PR で出す(vault のルートの `AGENTS.md` の「変え方」)。マージされれば、規約とスクリプトは各 PC の次の `sync` で、スキルはプラグインの更新でそろう。

## vault とスキルを 1 つのリポジトリにする理由

スキルを別のリポジトリの marketplace で配り、vault に規約を置く形だと、規約を変えるたびにスキルも直して、2 か所で PR を出すことになる。スキルを薄くしても、この手間は消えない。そこで、**vault のリポジトリそのものを marketplace にする**。規約・スクリプト・スキルが 1 つの PR で変わり、使う人は手で clone しない。

| 場面 | vault 自身が marketplace(この形) | スキルを別のリポジトリで配る | 前の版(vault を手で clone してスキルにリンク) |
| --- | --- | --- | --- |
| 知見が増える | 同じ(`wiki/pending` にコミットして `wiki-submit`) | 同じ | 同じ |
| 規約やスキルを直す | PR 1 つ。規約とスクリプトは次の `sync`、スキルはプラグインの更新で届く | 2 つのリポジトリで PR と更新 | PR 1 つ、各 PC は pull 1 回 |
| 新しい PC | marketplace を登録して install | vault と marketplace の両方 | vault を clone して setup |
| 2 つ目の vault・別のチーム | プラグインの名前が vault ごとに違うので、ぶつからない | 1 組のスキルを使い回せる | スキルの名前がぶつかる |
| 手元の作業フォルダ | スキルが `~/.llm-wiki/` に持つ(人は触らない) | 人が clone する | 人が clone する |

スキルの版と vault の版がずれる(プラグインの更新を忘れる)ことはある。規約とスクリプトは vault の最新で動くようにし(キャッシュの `wiki_vault.py` が clone の中のものに処理を渡す)、スキルが古いことは `sync` が知らせる。

## ページの検索(wiki_search.py)

エージェントは、`index.md` をまるごと読まずに、このスクリプトで探して当たったページだけを読む(規約の「検索」)。人は vault の `wiki-search.bat` をダブルクリックして使える。

```bash
python plugin/scripts/wiki_search.py --work <作業ディレクトリ> LNK2019 未解決の外部シンボル リンクエラー
```

- **語**: 言い換えを並べて 1 回で渡す。どれかが当たれば候補になり、多くの語が重い場所で当たるページほど上に来る。重さは 題名 > `keywords` とタグ > `description` > 本文。
- **語の分け方**: 英数字は小文字にし、識別子は camelCase・snake_case でも分ける(`LoadAsset` → loadasset, load, asset)。日本語は 2 文字ずつの組にする(「描画処理」→ 描画, 画処, 処理)。質問の側では、ひらがなを含む組(助詞や語尾)を落とす。
- **`keywords`**: Ingest でページに、次に探す人が打ちそうな語(エラーコード、英語と日本語の別名、略称)を書く。言い換えの取りこぼしは、検索のたびに考えるより、書くときに足す方が確実。
- **範囲**: `--work` で、作業ディレクトリに紐づく global と personal の vault を、その scope で絞って探す。scope の外で当たった件数と、出さなかった `deprecated` の件数を最後に知らせる(`--all-scopes`・`--include-deprecated` で出す)。
- **出力**: 1 件 2 行(題名・パス・`status`・確度・タグ / `description`)で上位 20 件(`--top`)。`--json` でも出せる。
- **索引**: SQLite の全文検索(FTS5。Python の標準ライブラリ)を vault のリポジトリのルートの `.cache/` に置く(git では管理しない)。検索のたびにページの更新時刻と大きさを見て、変わった分だけ入れ直すので、フックが動いていない PC でも古いまま探すことはない。FTS5 の無い Python では、索引を使わずにすべてのページを読んで探す(並びの考え方は同じ)。

合成した 1 万ページの vault で測った時間(Windows、Python 3.13):

| 場面 | 時間 |
| --- | --- |
| 初回(索引を作る) | 約 2.9 秒 |
| 2 回目から(変わったページが無い) | 約 0.75 秒 |
| FTS5 を使わずに全ページを読む | 約 2.3 秒 |
| 参考: 同じ vault の `index.md` | 約 168 万文字(エージェントが一度に読める量を超える) |

意味の近さで探す検索(埋め込み)は入れていない。外部のライブラリと大きなモデルが要り、「Python 3.10 以上の標準ライブラリだけ」という前提が崩れるため。言い換えへの弱さは `keywords` で補う。足りなくなったら、vault のフォルダを、埋め込みを使う別の検索の道具の索引に入れて併用できる(vault は Markdown のフォルダなので、そのまま読める)。

## index.md と log.md の生成(wiki_update.py)

`vault/index.md` と `vault/log.md` は手で書かず、スクリプトが毎回まるごと作る。git では管理しない(`.gitignore` 済み)ので、差分やマージの衝突が起きない。

| ファイル | 元になるもの | 見やすくしている点 |
| --- | --- | --- |
| `index.md` | `wiki/` のページの frontmatter | 先頭に件数(確度・`draft`・`deprecated`・要再確認)とタグの集計。`wiki/` 直下のフォルダごとに、各ページの確度・`status`・更新日・タグを説明の下の行に出す |
| `log.md` | `ingest: ` / `verify: ` / `lint: ` / `schema: ` で始まるコミット(`schema: ` は、共通の規約やスクリプトだけを変えたものも載る) | 日付ごとにまとめ、種類・時刻・要旨・コミット、作成・更新・削除したページへのリンク、コミット本文の `- ` の行を出す |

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
python plugin/scripts/wiki_update.py
```

見送りの記録はコミットの本文に書く(`- 見送り: 〇〇 — 裏取りが無い`)。ページを 1 つも書かなかった Ingest は `git commit --allow-empty` で記録する。履歴から作るので、コミットを書き換えると `log.md` も変わる(以前の「足すだけ」の点検は、git の履歴そのものに任せている)。

## 機械の点検(wiki_lint.py)

vault の `wiki-lint.bat` をダブルクリックするか、vault で次を実行する。

```bash
python plugin/scripts/wiki_lint.py
```

エラーが 1 件でもあれば終了コード 1 を返す。CI と pre-push はこれで止まる。

| 種類 | 点検すること |
| --- | --- |
| エラー | OKF の適合: `vault/` の下の予約ファイル以外の `.md` に frontmatter が無い・読めない、`type` が無い(ドットで始まるフォルダは対象外) |
| エラー | ページの frontmatter: `title`・`description`・`created`・`generated`・`verified`・`confidence`・`sources`・`status` が揃っていない、日時が時差つきの ISO 8601 でない、書き手の形が違う、`confidence` が ◎ か ○ でない、`status` の値が違う、`tags`・`keywords` が一覧の形でない |
| エラー | `sources` が空、`/raw/` の外を挙げている、挙げた根拠ファイルが無い、`id` が重なっている、脚注 `[^id]` に対応する `id` が無い |
| エラー | 見出しか **要点** が無い、推定のラベル(△ ▲)がある、`[[リンク]]` の形がある、リンク先が無い・バンドルの外 |
| エラー | 生成物の `index.md`・`log.md` が git で管理されている、`vault/` の直下以外に置かれている |
| エラー | 根拠ファイルの `type` が `Evidence` でない、`date`・`kind`・`watch` の形が違う |
| エラー | 既存の根拠ファイルが変わった・消えた(比べる相手があるときだけ。下記) |
| エラー | 認証情報らしき文字列(API キー・トークン・秘密鍵)がある、UTF-8 で読めないファイルがある |
| エラー | `vault/llm-wiki.vault.json` の値が違う |
| エラー | global の vault の `vault/wiki/`・`vault/raw/` に、ローカルのユーザーフォルダのパスかメールアドレスがある |
| エラー | `stable` なのに、別々の根拠を指す `verified` の `evidence` が `promote.min_verifications` 件に足りない。`evidence` が `sources` の id を指していない |
| エラー | 比べる相手と比べて、変わったページが `max_changed_pages` を超えている |
| 警告 | 要再確認: `watch` に書いた題材のファイルが記録したコミット以降に変わった、`stale_after` を過ぎた(`--fail-on-stale` でエラーにできる) |
| 警告 | `watch` を確かめられない: 題材の場所が git のリポジトリでない、コミットが無い、そのコミットにパスが無い |
| 警告 | 見出しが `title` と違う、ファイル名が別のフォルダと重なっている、題名がほかのページと同じ(全角・半角と空白の違いは無視。`deprecated` は除く)、孤立ページ、どのページにも引用されていない根拠ファイル、規約(`plugin/schema.md`・`vault/AGENTS.md`)が変わったのに `schema: ` のコミットになっていない |
| 情報 | 未解決の矛盾(`> ⚠️ 矛盾:`)があるページ、廃止(`deprecated`)のページへのリンク、確かめられなかった項目 |

**比べる相手**: 根拠が「足すだけ」になっているか、規約の変更が `schema: ` のコミットになっているかは、過去のコミットと比べて確かめる。

- 手元で実行したとき: upstream(push 先のブランチ)と、作業ツリー(未コミットの変更を含む)を比べる。upstream が無ければ確かめない。
- pre-push: 送り先にすでにあるコミットと、push するコミットを比べる。新しいブランチなら、送り先の既定ブランチ(`refs/remotes/<リモート>/HEAD`)と比べる。それも無いとき(空のリモートへの最初の push)は確かめない。
- CI: PR の向かう先のブランチ(PR のとき)か、push 前の先端(既定ブランチのとき)と比べ、確かめられないときはエラーにする(`--require-history`)。ただし、既定ブランチへの最初の push は比べる相手が無いので確かめない。

| オプション | 意味 |
| --- | --- |
| `--base <ref>` | 履歴を比べる相手 |
| `--head <ref>` | 履歴の点検で base と比べる側(既定: 作業ツリー) |
| `--root <path>` | 点検する vault のリポジトリのルート(既定: スクリプトのある vault。`vault/` を渡してもよい) |
| `--repos <path>` | `watch` のリポジトリ名と手元の場所の対応(既定: `wiki-lint.repos.json`) |
| `--fail-on-stale` | 要再確認をエラーにする |
| `--require-history` | 履歴を確かめられないときをエラーにする |

題材のリポジトリの変化を点検に使うなら、vault のリポジトリのルートに `wiki-lint.repos.json` を作る(git では管理しない。人ごとに場所が違うため)。

```json
{ "myapp": "D:/src/myapp" }
```

意味の点検(本文が根拠に沿っているか、重複、矛盾、要再確認の取り直し)はスクリプトではできないので、エージェントに「wiki を点検して」と頼む。手順は [vault-template/plugin/schema.md](vault-template/plugin/schema.md) の「Lint」にある。

## 前の形の vault から移る

`[[ページ名]]` のリンクや `created` / `updated` だけの frontmatter を使っていた前の形の vault は、この点検でエラーになる。移るときは、下の「フォルダの構成(plugin/ と vault/)へ移る」で構成をそろえてから、点検のエラーを 1 つずつ直す(ページに `type`・`title`・`description`・`generated`・`verified`・`confidence` を足す、`sources` を `{ id, resource: /raw/... }` の形にする、リンクを Markdown のリンクにする)。

みんなで育てる vault の `role` は、前は `public` という名前だった(公開のリポジトリと紛らわしいので `global` に変えた)。`vault/llm-wiki.vault.json` に `"role": "public"` と書いてある vault はそのまま `global` として読まれるが、エディタの検査には出るので `"role": "global"` に書き直す。導入先の vault 固有の決まりとスキルの「public」も、合わせて「global」に直す。

`status` を省略していたページも、この点検でエラーになる(以前は省略を `stable` と読んでいた)。`--update-scripts` で共通の規約とスクリプトを写したら、省略していたページに `status: stable` を足す(`promote.min_verifications` が 2 以上で、確かめた記録が足りないページは `status: draft`)。

`index.md` と `log.md` を git で管理していた vault は、新しい `.gitignore`・`.githooks/`・`update.bat` も写し、`git rm --cached vault/index.md vault/log.md` で管理から外して `update.bat` を実行する。以前の `log.md` の内容のうち、コミットから作れない行(見送りなど)は生成後の `log.md` には載らず、git の履歴にだけ残る。

### フォルダの構成(plugin/ と vault/)へ移る

前の版は、規約(`AGENTS.md`)・ページ・根拠・設定をリポジトリのルートに、スクリプトを `scripts/` に、プラグインを `.plugin/` に置いていた。今の版の setup は、この形の vault を vault と認めない(`--update-scripts` が止まる)。管理する人が、手で clone した場所で、次のように移して `schema: ` で始まるコミットの PR で出す。

```bash
git mv .plugin plugin
git mv scripts/*.py scripts/*.json plugin/scripts/
mkdir vault
git mv wiki raw llm-wiki.vault.json CLAUDE.md vault/
git mv AGENTS.md vault/AGENTS.md
```

1. テンプレートの `plugin/schema.md`(共通の規約)・ルートの `AGENTS.md` と `CLAUDE.md`・`vault/CLAUDE.md`・`.gitignore` を写す。テンプレートの setup の `--update-scripts` で、スクリプト・フック・起動用のファイルもそろえる。
2. `vault/AGENTS.md`(前の規約)から、共通の規約と同じ部分を消し、この vault で足した決まりだけを残す。先頭の frontmatter と、`../plugin/schema.md` を読む指示は、テンプレートの `vault/AGENTS.md` に合わせる。
3. `vault/llm-wiki.vault.json` の `$schema` を `../plugin/scripts/llm-wiki.vault.schema.json` に、`.claude-plugin/marketplace.json` の `source` を `./plugin` に直す。スキルと CI(`.github/workflows/wiki-lint.yml`)のパス(`scripts/` → `plugin/scripts/`、`wiki/`・`raw/` → `vault/wiki/`・`vault/raw/`)も直す。
4. 前の `index.md`・`log.md`(生成物)がルートに残っていれば消し、`update.bat` で `vault/` に作り直す。
5. 機械の点検(`python plugin/scripts/wiki_lint.py`)を通す。

各 PC では、マージのあとの `sync` で作業用 clone が新しい構成になり、プラグインの更新(`/plugin marketplace update <vault>` のあと `/reload-plugins`)でスキルもそろう。まだ出していないコミット(`wiki/pending`)が前の構成で書かれていると、載せ直しで競合するので、移す PR をマージする前に `/<vault>:wiki-submit` で出しておく。

### スキルのリンク(前の版)から移る

前の版は、vault を手で clone し、setup がスキル(vault の `.claude/skills/`)をホームフォルダにリンクしていた。移るときは:

1. 管理する人が、テンプレートの `.claude-plugin/` と `plugin/`(スキルは導入先で直したものを `.claude/skills/` から `plugin/skills/` へ移す)と `.githooks/` を vault に入れ、上の「フォルダの構成へ移る」の形にそろえ、マニフェストに名前と URL を書いて、`schema: ` で始まるコミットの PR で出す。
2. 各 PC で、**手で clone した vault を pull する前に**、その vault でまだ出していないコミットを `/wiki-submit` で出す(出せないものは、`git -C ~/.llm-wiki/vaults/<vault> fetch <前の clone> HEAD:wiki/pending` で作業用 clone に引き取れる。作業用 clone は 4 の後にできる)。
3. 前の clone で `python plugin/scripts/setup.py --remove-skills`(前の構成のままなら `scripts/setup.py`)を実行して、スキルのリンクを外す(残すと、`/wiki-ingest` と `/<vault>:wiki-ingest` が二重に出る)。
4. プラグインを入れ(上の「使い始める」の 2)、作業ディレクトリごとに `/<vault>:wiki-setup` をやり直す。`.llm-wiki.json` の場所が前の clone を指したままだと、そのまま前の clone を読み続ける(`setup.py --show` が、その vault を `"managed": false` として知らせる)。
5. 前の clone は、規約やスクリプトを直すとき(管理する人)にだけ使う。要らなければ消してよい。

さらに前の版(スキルを `plugin/` に分けた別のプラグイン `llm-wiki`)を入れていたなら、`claude plugin uninstall llm-wiki` で外してから、上の手順で入れ直す。

## このテンプレートを直す

```bash
python -m unittest discover -s tests
```

GitHub Actions でも同じテストと、`vault-template/` の機械の点検が走る(`.github/workflows/test.yml`)。

## License

[MIT](LICENSE)
