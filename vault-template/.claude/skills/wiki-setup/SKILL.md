---
name: wiki-setup
description: 「wiki の設定をして」「wiki-setup」と頼まれたときだけ使う。作業フォルダ(プロジェクト)を LLM Wiki の public の vault に紐づけ、プロジェクトの scope・自分の担当の scope・personal の vault を決める。personal の vault が無ければ作る。
---

作業フォルダと LLM Wiki の vault を紐づける。書くのは vault の `scripts/setup.py` で、このスキルは選択肢を出して引数を決めるだけ。

このスキル自体は public の vault の `.claude/skills/` にあり、setup がホームフォルダのスキルの場所(`~/.claude/skills`・`~/.agents/skills`)にリンクを張って使えるようにする。まだリンクの無い PC では、vault の `setup.bat`(または `python scripts/setup.py <作業フォルダ>`)を人に先に実行してもらう。

## 手順

1. **今の設定を見る**: 作業フォルダから親へ順に `.llm-wiki.json` を探し、無ければ `~/.llm-wiki.json` を見る。どれかの vault の `path` が分かれば、`python <path>/scripts/setup.py --show <作業フォルダ>` を実行して今の設定(既定の vault・scope・personal)を読む。
2. **public の vault を決める**: すでに既定の vault があり、その `role` が `public` ならそれを使う。無ければ、人に public の vault を clone した場所を聞く。その場所に `AGENTS.md` と `scripts/setup.py` と `llm-wiki.vault.json` が揃っていなければ止まって伝える。
3. **選択肢を読む**: public の vault の `llm-wiki.vault.json` の `scopes.project` と `scopes.role`(名前と説明)を読む。
4. **人に聞く**。選択肢を出す仕組みがあれば使う(Claude Code の質問のダイアログなど)。無ければ番号つきの一覧で聞く。すでに決まっている項目は、変えるかどうかだけを聞く。
   1. プロジェクトの scope(`scopes.project` から複数選んでよい)。プロジェクトの全員で共有される(`.llm-wiki.project.json` にコミットする)ことを添える。
   2. 自分の担当の scope(`scopes.role` から複数選んでよい)。自分の PC の `~/.llm-wiki.json` にだけ書かれる。
   3. personal の vault: 使わない / すでにあるフォルダを使う / 新しく作る(場所を聞く。候補は public の vault の隣の `personal` フォルダ)。登録済みなら、規約とスクリプトを public に揃えるかだけを聞く。
   - 選択肢に無い scope が要るときは、public の vault の `llm-wiki.vault.json` の `scopes` に足す変更になる(public の vault を変えて、人が確かめる PR で出す。`/wiki-submit` では出せない)ことを伝え、ここでは足さない。
5. **何を書くかを見せる**: 決めた値で、まず `--dry-run` を付けて実行し、出力を人に見せて確認を取る。
   ```
   python <public の vault>/scripts/setup.py <作業フォルダ> --scope <a,b> --my-scope <c> --personal <personal の vault の場所> --dry-run
   ```
   決めなかった項目の引数は付けない(`--scope` を付けなければ、プロジェクトの scope は変わらない)。
6. 確認が取れたら `--dry-run` を外して実行する。
7. `--show` をもう一度実行して結果を確かめ、人に伝える。
   - 共有するファイル(`.llm-wiki.project.json`、`AGENTS.md` の llm-wiki の節、`CLAUDE.md`)は、プロジェクトのリポジトリにコミットしてよい。`.llm-wiki.json` は各自の手元にだけ置かれる(git で管理しない)。コミットするかは人が決める。
   - setup の出力の「スキル」の行で、スキルのリンクを張った・差し替えた場所を伝える。リンクでない同名のフォルダがあって張れなかったときは、その場所を伝え、人に退けてもらう。
   - vault が作業フォルダの外にあるので、エージェントが読むときに許可を求められることがある。止められるときは `--add-dir <vault>` で起動する(Claude Code と Copilot CLI)。

setup の出力にエラーがあれば、言い換えずにそのまま伝える。
