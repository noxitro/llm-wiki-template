---
name: wiki-setup
description: 「wiki の設定をして」「wiki-setup」と頼まれたときだけ使う。作業フォルダ(プロジェクト)を LLM Wiki の global の vault に紐づけ、プロジェクトの scope・自分の担当の scope・personal の vault を決める。personal の vault が無ければ作る。
---

作業フォルダと LLM Wiki の vault を紐づける。書くのは vault の `plugin/scripts/setup.py` で、このスキルは選択肢を出して引数を決めるだけ。

このスキルは、vault を marketplace として登録して入れたプラグインの一部。vault は手で clone しない。スキルのスクリプトが、ホームフォルダの `~/.llm-wiki/vaults/<vault の名前>/` に作業用の clone を作る。

以下、`<wv>` は `python "${CLAUDE_SKILL_DIR}/../../scripts/wiki_vault.py"`(このプラグインのスクリプト)。`${CLAUDE_SKILL_DIR}` が置き換わっていないハーネスでは、この SKILL.md のあるフォルダから 2 つ上の `scripts/wiki_vault.py` を使う。

## 手順

1. **vault を用意する**: `<wv> sync` を実行し、出力の JSON を読む。`vaults[0]` がこのプラグインの vault で、`path` が作業用 clone の場所。
   - `error` があれば、そのまま人に伝えて止まる。clone できないときは、git の資格情報を用意してもらう(`gh auth login` のあと `gh auth setup-git`)。
2. **今の設定を見る**: `python <path>/plugin/scripts/setup.py --show <作業フォルダ>` を実行して、今の設定(既定の vault・scope・personal)を読む。
   - global の vault の `managed` が false なら、作業フォルダが前の形(手で clone した場所)を指している。この setup で作業用 clone に付け替わることを伝える。前の形からの移り方(未提出のコミットの引き取り、`--remove-skills`)は、vault の README か規約にあるので、人に案内する。
3. **選択肢を読む**: `<path>/vault/llm-wiki.vault.json` の `scopes.project` と `scopes.role`(名前と説明)を読む。
4. **人に聞く**。選択肢を出す仕組みがあれば使う(Claude Code の質問のダイアログなど)。無ければ番号つきの一覧で聞く。すでに決まっている項目は、変えるかどうかだけを聞く。
   1. プロジェクトの scope(`scopes.project` から複数選んでよい)。プロジェクトの全員で共有される(`.llm-wiki.project.json` にコミットする)ことを添える。
   2. 自分の担当の scope(`scopes.role` から複数選んでよい)。自分の PC の `~/.llm-wiki.json` にだけ書かれる。
   3. personal の vault: 使わない / すでにあるフォルダを使う / 新しく作る(場所を聞く。候補は `~/.llm-wiki/personal`)。登録済みなら、規約とスクリプトを global に揃えるかだけを聞く。
   - 選択肢に無い scope が要るときは、global の vault の `vault/llm-wiki.vault.json` の `scopes` に足す変更になる(vault を管理する人が、人の確かめる PR で出す。`/wiki-submit` では出せない)ことを伝え、ここでは足さない。
5. **何を書くかを見せる**: 決めた値で、まず `--dry-run` を付けて実行し、出力を人に見せて確認を取る。
   ```
   python <path>/plugin/scripts/setup.py <作業フォルダ> --scope <a,b> --my-scope <c> --personal <personal の vault の場所> --dry-run
   ```
   決めなかった項目の引数は付けない(`--scope` を付けなければ、プロジェクトの scope は変わらない)。
6. 確認が取れたら `--dry-run` を外して実行する。
7. `--show` をもう一度実行して結果を確かめ、人に伝える。
   - 共有するファイル(`.llm-wiki.project.json`、`AGENTS.md` の llm-wiki の節、`CLAUDE.md`)は、プロジェクトのリポジトリにコミットしてよい。`.llm-wiki.json` は各自の手元にだけ置かれる(git で管理しない)。コミットするかは人が決める。
   - vault の作業用 clone と書き込み用の worktree は `~/.llm-wiki/` の下にあり、作業フォルダの外なので、エージェントが読み書きするときに許可を求められることがある。止められるときは `~/.llm-wiki` を追加のディレクトリとして許可して起動するよう伝える(Claude Code と Copilot CLI は `--add-dir`)。設定を変えるのは人で、このスキルは変えない。

setup の出力にエラーがあれば、言い換えずにそのまま伝える。
