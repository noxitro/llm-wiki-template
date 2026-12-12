#!/usr/bin/env python3
"""この vault を作業ディレクトリに紐づける(LLM Wiki の setup)。

作業ディレクトリに次を書く。

- `.llm-wiki.json`: vault の名前 → この PC での場所。人ごとに違うので git では管理しない(.git/info/exclude に足す)
- `.llm-wiki.project.json`: このプロジェクトが使う global の vault の名前と scope。git で共有する(global の vault のときだけ)
- `AGENTS.md` の llm-wiki の節: この作業ディレクトリが使う vault の名前と、参照・書き込みの決まり(パスは含まない)
- `CLAUDE.md`: 無ければ `@AGENTS.md` の 1 行で作る。あって AGENTS.md を読み込んでいなければ、その行を足す
- `.github/copilot-instructions.md`: すでにあるときだけ、同じ節を書く(`--copilot-instructions` で新しく作る)

あわせて、vault が git のリポジトリなら .githooks(push 前の点検、index.md と log.md の生成)を有効にし、
vault/index.md と vault/log.md を作る。

vault のリポジトリは、道具の plugin/(共通の規約 schema.md・スキル・スクリプト)と、中身の vault/
(ページ・根拠・vault 固有の決まり・設定)に分かれる。このスクリプトは plugin/scripts/ にある。
スキルは plugin/ にあり、vault を marketplace として登録して入れる(プラグイン)。
プラグインを使えないハーネスのために、`--skills` でホームフォルダのスキルの場所
(`~/.claude/skills`・`~/.agents/skills`)にリンクを張ることもできる(プラグインと一緒に使うと二重になる)。

ほかに、人ごとの設定(`~/.llm-wiki.json`)として、担当の scope と personal の vault を登録する。
personal の vault が無ければ、この vault の規約とスクリプトから作る。

    python plugin/scripts/setup.py <作業ディレクトリ>                          # 紐づける
    python plugin/scripts/setup.py <作業ディレクトリ> --scope unity           # プロジェクトの scope も決める
    python plugin/scripts/setup.py --my-scope ta --personal D:/wiki/personal  # 担当の scope と personal の vault
    python plugin/scripts/setup.py --show <作業ディレクトリ>                   # スキルが読む、まとめた設定を JSON で出す
    python plugin/scripts/setup.py <作業ディレクトリ> --unlink                 # 紐づけを外す
    python plugin/scripts/setup.py --skills                                    # プラグインを使えないハーネスのために、スキルのリンクを張る
    python plugin/scripts/setup.py --remove-skills                             # この vault を指すスキルのリンクを外す
    python plugin/scripts/setup.py --update-scripts D:/wiki/my-wiki-dev        # テンプレートの共通の規約とスクリプトを導入先に写す

標準ライブラリだけで動く(Python 3.10 以上)。終了コード: 0 = 成功 / 1 = 失敗 / 2 = 使い方の誤り
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from wiki_lint import (BUNDLE_DIR, LOCAL_RULES, PLUGIN_DIR, SCHEMA_FILE, SCRIPT_VAULT, SCRIPTS_DIR, SETTINGS_FILE, is_vault,
                       load_settings)

CONFIG_NAME = ".llm-wiki.json"
SCHEMA_NAME = "llm-wiki.schema.json"
BEGIN = "<!-- llm-wiki:begin -->"
END = "<!-- llm-wiki:end -->"
BLOCK_RE = re.compile(re.escape(BEGIN) + r".*?" + re.escape(END) + r"\n?", re.S)
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
CLAUDE_IMPORT = "@AGENTS.md"
PROJECT_NAME = ".llm-wiki.project.json"
PERSONAL_ID = "personal"
# 起動用のファイル(vault のリポジトリのルート。ダブルクリックで動かす)
LAUNCHERS = ("setup.bat", "setup.sh", "update.bat", "wiki-lint.bat", "wiki-search.bat")
# personal の vault を作る・揃えるときに写すもの(ページ・根拠・vault 固有の決まり・設定・スキル・CI は写さない)
SHARED_FILES = ("AGENTS.md", "CLAUDE.md", ".gitignore", ".gitattributes", *LAUNCHERS, SCHEMA_FILE)
SHARED_DIRS = (SCRIPTS_DIR, ".githooks")
# personal の vault を作るときだけ写すもの(作ったあとは、その vault で直す)
PERSONAL_SEED = (LOCAL_RULES, f"{BUNDLE_DIR}/CLAUDE.md")
# --update-scripts で、テンプレートから導入先の vault に写すもの: 共通の規約とスクリプト。
# vault 固有の決まり(vault/AGENTS.md)・スキル・設定・CI は写さない(導入先で直すもの)
SCRIPT_FILES = (*LAUNCHERS, SCHEMA_FILE)
SCRIPT_DIRS = (SCRIPTS_DIR, ".githooks")
# 写さないが、テンプレートと違っていたら知らせるもの(点検の呼び方が変わったときに直す必要がある)
SCRIPT_RELATED = (".github/workflows/wiki-lint.yml",)
# スキルの置き場所(vault の中のプラグイン)と、--skills でリンクを張るホームフォルダの中の場所
SKILLS_DIR = Path(PLUGIN_DIR) / "skills"
PLUGIN_MANIFEST = Path(PLUGIN_DIR) / ".claude-plugin" / "plugin.json"
# 前の版の置き場所(--remove-skills で、ここを指すリンクも外す)
LEGACY_SKILLS_DIRS = (Path(".plugin") / "skills", Path(".claude") / "skills")
# スキルが作業用 clone を置く場所(ホームフォルダの下。plugin/scripts/wiki_vault.py と同じ)
MANAGED_DIR = Path(".llm-wiki") / "vaults"
SKILL_HOMES = (Path(".claude") / "skills", Path(".agents") / "skills")
PERSONAL_SETTINGS = {
    "$schema": "../plugin/scripts/llm-wiki.vault.schema.json",
    "role": "personal",
    "approval": "auto",
    "submit": "none",
    "promote": {"min_verifications": 1},
    "max_changed_pages": None,
}

VAULT_ROOT = SCRIPT_VAULT


class SetupError(Exception):
    pass


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig").replace("\r\n", "\n") if path.is_file() else ""


def git(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, encoding="utf-8", errors="replace")


def slug(name: str) -> str:
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9-]", "-", name.lower())).strip("-")


def posix(path: Path) -> str:
    return path.resolve().as_posix()


def render_block(config: dict) -> str:
    vaults = config.get("vaults", {})
    default = config.get("default")
    names = ", ".join(f"`{name}`" + ("(既定)" if name == default else "") for name in sorted(vaults))
    return f"""{BEGIN}
## LLM Wiki

<!-- この節は LLM Wiki の setup が書く。手で直さない(外すときは vault で setup --unlink)。 -->

この作業ディレクトリは LLM Wiki の vault {names} を使う。スキルは vault のプラグイン(`/<vault の名前>:wiki-query` など)。プロジェクトの scope は `{PROJECT_NAME}`(共有)に、vault の手元の場所は `{CONFIG_NAME}` と `~/{CONFIG_NAME}`(各自。git で管理しない)にある。

- 以下の `<vault>` は vault のリポジトリの場所。スクリプトは `<vault>/plugin/scripts/`、ページと根拠は `<vault>/vault/` の下にある。
- 使う vault・場所・scope は推測せず、どれかの vault で `python <vault>/plugin/scripts/setup.py --show <この作業ディレクトリ>` を実行して確かめる。紐づいていなければ、人に `/<vault の名前>:wiki-setup` を勧める。
- 参照: 新しい課題・調査・設計判断に着手するとき、過去に扱った可能性があれば、`python <vault>/plugin/scripts/wiki_search.py --work <この作業ディレクトリ> <語...>` で探す(語は言い換えを並べる。`index.md` はまるごと読まない)。global と personal の vault を、この作業の scope で絞って探す。当たったページを精読して前提にし、vault の名前とページの題名を出典として挙げる。無ければ何も言わずに続ける。
- 書き込みの規約は vault の `plugin/schema.md`(共通)と `vault/AGENTS.md`(その vault 固有)にある。vault の設定 `approval` が `auto` なら、作業の区切りで Ingest と Verify を承認を待たずに行い、手元にコミットする。`human` なら人に頼まれたときだけ行う。
- global の vault の場所は**読むためだけ**の作業用 clone。そこで書かない・コミットしない。書く前に `python <vault>/plugin/scripts/wiki_vault.py sync` で最新にし、`python <vault>/plugin/scripts/wiki_vault.py begin` が返す一時 worktree で書いてコミットし、`python <vault>/plugin/scripts/wiki_vault.py end <worktree>` で戻す(規約の「手元の形」と「git」)。
- 外へ出す(push・PR)のは、人が `/<vault の名前>:wiki-submit` を頼んだときだけ。
{END}
"""


def upsert_block(text: str, block: str) -> str:
    if BLOCK_RE.search(text):
        return BLOCK_RE.sub(lambda _: block, text, count=1)
    if not text.strip():
        return block
    return text.rstrip("\n") + "\n\n" + block


def remove_block(text: str) -> str:
    return re.sub(r"\n{3,}", "\n\n", BLOCK_RE.sub("", text)).strip("\n") + "\n" if text.strip() else ""


class Plan:
    """書き込みをためておき、--dry-run ならそれを見せるだけにする。"""

    def __init__(self, dry_run: bool) -> None:
        self.dry_run = dry_run
        self.lines: list[str] = []

    def write(self, path: Path, text: str, label: str) -> None:
        old = read(path) if path.is_file() else None
        if old == text:
            self.lines.append(f"変更なし  {path}({label})")
            return
        self.lines.append(f"{'作成' if old is None else '更新'}      {path}({label})")
        if not self.dry_run:
            # 既存のファイルの改行(CRLF)と BOM は保つ
            raw = path.read_bytes() if path.is_file() else b""
            path.parent.mkdir(parents=True, exist_ok=True)
            # Path.write_text の newline 引数は Python 3.10 以降なので、open で書く
            with path.open("w", encoding="utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else "utf-8",
                           newline="\r\n" if b"\r\n" in raw else "\n") as f:
                f.write(text)

    def copy(self, source: Path, path: Path, label: str) -> None:
        if path.is_file() and path.read_bytes() == source.read_bytes():
            return
        self.lines.append(f"{'作成' if not path.is_file() else '更新'}      {path}({label})")
        if not self.dry_run:
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, path)  # フックとシェルの実行権限も写す

    def delete(self, path: Path, label: str) -> None:
        if path.is_file():
            self.lines.append(f"削除      {path}({label})")
            if not self.dry_run:
                path.unlink()

    def note(self, line: str) -> None:
        self.lines.append(line)


def load_config(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        data = json.loads(read(path))
    except json.JSONDecodeError as exc:
        raise SetupError(f"{path} を JSON として読めない: {exc}(直すか消してから実行し直す)") from None
    if not isinstance(data, dict) or not isinstance(data.get("vaults", {}), dict):
        raise SetupError(f"{path} の形が違う(vaults が名前 → {{ path }} の対応になっていない)")
    return data


def dump_config(config: dict) -> str:
    ordered = {key: config[key] for key in ("$schema", "default", "scope", "vaults") if key in config}
    ordered.update({k: v for k, v in config.items() if k not in ordered})
    return json.dumps(ordered, ensure_ascii=False, indent=2) + "\n"


def exclude_from_git(work: Path, plan: Plan) -> None:
    """作業ディレクトリが git の中なら、.llm-wiki.json を .git/info/exclude に足す(.gitignore は触らない)。"""
    top = git(work, "rev-parse", "--show-toplevel")
    if top.returncode != 0:
        plan.note(f"情報      {work} は git のリポジトリでないので、{CONFIG_NAME} の除外は設定していない")
        return
    config = work / CONFIG_NAME
    if git(work, "check-ignore", "-q", CONFIG_NAME).returncode == 0:
        plan.note(f"変更なし  {CONFIG_NAME} はすでに git の無視対象")
        return
    if git(work, "ls-files", "--error-unmatch", CONFIG_NAME).returncode == 0:
        plan.note(f"警告      {CONFIG_NAME} がすでに git で管理されている。PC 固有のパスが入るので、git rm --cached で外す")
        return
    exclude = Path(git(work, "rev-parse", "--path-format=absolute", "--git-path", "info/exclude").stdout.strip())
    entry = "/" + config.resolve().relative_to(Path(top.stdout.strip()).resolve()).as_posix()
    text = read(exclude)
    if entry in text.split("\n"):
        return
    plan.write(exclude, text.rstrip("\n") + ("\n" if text.strip() else "") + f"# LLM Wiki の setup が足した(PC ごとの vault の場所)\n{entry}\n", "git の除外")


def ensure_claude_import(work: Path, plan: Plan) -> None:
    claude = work / "CLAUDE.md"
    text = read(claude)
    if not claude.is_file():
        plan.write(claude, CLAUDE_IMPORT + "\n", "Claude Code が AGENTS.md を読み込む")
    elif not re.search(r"^\s*@(\./)?AGENTS\.md\s*$", text, re.M):
        plan.write(claude, text.rstrip("\n") + "\n\n" + CLAUDE_IMPORT + "\n", "AGENTS.md の読み込みを足す")


def enable_hooks(plan: Plan, root: Path = VAULT_ROOT) -> None:
    top = git(root, "rev-parse", "--show-toplevel")
    if top.returncode != 0 or Path(top.stdout.strip()).resolve() != root:
        plan.note(f"情報      vault({root})が git のリポジトリのルートでないので、.githooks は設定していない(git init の後に setup をもう一度実行する)")
        return
    # 全体設定(--global)の hooksPath は、vault のリポジトリ単位の設定で上書きしてよい
    current = git(root, "config", "--local", "--get", "core.hooksPath").stdout.strip()
    if current == ".githooks":
        plan.note("変更なし  vault の .githooks(core.hooksPath)")
        return
    if current:
        plan.note(f"警告      vault の core.hooksPath が {current} になっているので変えていない(.githooks の中身を手で組み込む)")
        return
    plan.note("設定      vault の .githooks(git config --local core.hooksPath .githooks)")
    if not plan.dry_run:
        git(root, "config", "--local", "core.hooksPath", ".githooks")


def generate(plan: Plan, root: Path = VAULT_ROOT) -> None:
    plan.note(f"生成      vault({root.name})の {BUNDLE_DIR}/index.md と {BUNDLE_DIR}/log.md({SCRIPTS_DIR}/wiki_update.py)")
    if not plan.dry_run:
        done = subprocess.run([sys.executable, str(root / SCRIPTS_DIR / "wiki_update.py")], capture_output=True, text=True, encoding="utf-8", errors="replace")
        if done.returncode != 0:
            raise SetupError(f"index.md と log.md を作れなかった: {done.stderr.strip()}")


def home_dir() -> Path:
    # テストでは LLM_WIKI_HOME で差し替える
    return Path(os.environ.get("LLM_WIKI_HOME") or Path.home()).expanduser().resolve()


def load_json(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        data = json.loads(read(path))
    except json.JSONDecodeError as exc:
        raise SetupError(f"{path} を JSON として読めない: {exc}") from None
    if not isinstance(data, dict):
        raise SetupError(f"{path} が {{ ... }} の形でない")
    return data


def dump_json(data: dict) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def vault_settings(root: Path) -> dict:
    settings, errors = load_settings(root)
    if errors:
        raise SetupError(f"{root / SETTINGS_FILE} に誤りがある: " + " / ".join(errors))
    return settings


def check_scopes(names: list[str], kind: str, settings: dict) -> None:
    known = settings["scopes"][kind]
    unknown = [name for name in names if name not in known]
    if unknown:
        listed = ", ".join(sorted(known)) or "(まだ無い)"
        raise SetupError(f"scope {', '.join(unknown)} が vault の {SETTINGS_FILE} の scopes.{kind} に無い(使える名前: {listed})。"
                         f"増やすときは vault の {SETTINGS_FILE} に足してコミットする")


def write_project(work: Path, vault_id: str, scope: list[str] | None, make_default: bool, plan: Plan) -> None:
    """プロジェクトで共有する .llm-wiki.project.json に、global の vault の名前と scope を書く。"""
    settings = vault_settings(VAULT_ROOT)
    if settings["role"] != "global":
        if scope is not None:
            raise SetupError("personal の vault にはプロジェクトの scope を付けない(--scope は global の vault の setup で指定する)")
        return
    path = work / PROJECT_NAME
    data = load_json(path)
    updated = dict(data)
    if not updated.get("vault") or make_default:
        updated["vault"] = vault_id
    elif updated["vault"] != vault_id:
        plan.note(f"情報      {PROJECT_NAME} の vault は「{updated['vault']}」のまま(--default で「{vault_id}」に変えられる)")
    if scope is not None:
        check_scopes(scope, "project", settings)
        updated["scope"] = scope
    updated.setdefault("scope", [])
    if updated != data or not path.is_file():
        plan.write(path, dump_json(updated), "プロジェクトの vault と scope。git で共有する")


def link(work: Path, vault_id: str, make_default: bool, copilot: bool, scope: list[str] | None, plan: Plan) -> None:
    config_path = work / CONFIG_NAME
    config = load_config(config_path)
    config["$schema"] = (VAULT_ROOT / SCRIPTS_DIR / SCHEMA_NAME).resolve().as_uri()
    vaults = config.setdefault("vaults", {})
    existing = vaults.get(vault_id)
    if isinstance(existing, dict) and existing.get("path") and Path(existing["path"]).resolve() != VAULT_ROOT:
        plan.note(f"更新      vault「{vault_id}」の場所を {existing['path']} から {posix(VAULT_ROOT)} に変える")
    vaults[vault_id] = {**(existing if isinstance(existing, dict) else {}), "path": posix(VAULT_ROOT)}
    if make_default or not config.get("default") or config["default"] not in vaults:
        config["default"] = vault_id
    elif config["default"] != vault_id:
        plan.note(f"情報      既定の vault は「{config['default']}」のまま(--default で「{vault_id}」に変えられる)")
    plan.write(config_path, dump_config(config), "vault の場所")
    exclude_from_git(work, plan)
    write_project(work, vault_id, scope, make_default, plan)

    block = render_block(config)
    agents = work / "AGENTS.md"
    plan.write(agents, upsert_block(read(agents), block), "llm-wiki の節")
    ensure_claude_import(work, plan)
    copilot_path = work / ".github" / "copilot-instructions.md"
    if copilot_path.is_file() or copilot:
        plan.write(copilot_path, upsert_block(read(copilot_path), block), "llm-wiki の節")
    else:
        plan.note(f"情報      {copilot_path} が無いので作っていない(VS Code の Copilot にも読ませるなら --copilot-instructions)")
    enable_hooks(plan)
    generate(plan)


def unlink(work: Path, vault_id: str, plan: Plan) -> None:
    config_path = work / CONFIG_NAME
    config = load_config(config_path)
    vaults = config.get("vaults", {})
    if vault_id not in vaults:
        raise SetupError(f"{config_path} に vault「{vault_id}」が無い(紐づいている名前: {', '.join(sorted(vaults)) or 'なし'})")
    del vaults[vault_id]
    if config.get("default") == vault_id:
        config.pop("default")
        if len(vaults) == 1:
            config["default"] = next(iter(vaults))
    project = work / PROJECT_NAME
    if load_json(project).get("vault") == vault_id:
        plan.delete(project, "プロジェクトの vault と scope")
    targets = [work / "AGENTS.md", work / ".github" / "copilot-instructions.md"]
    if vaults:
        plan.write(config_path, dump_config(config), "vault の場所")
        block = render_block(config)
        for path in targets:
            if path.is_file() and BLOCK_RE.search(read(path)):
                plan.write(path, upsert_block(read(path), block), "llm-wiki の節")
        return
    plan.delete(config_path, "vault の場所")
    for path in targets:
        text = read(path)
        if not BLOCK_RE.search(text):
            continue
        rest = remove_block(text)
        if rest.strip():
            plan.write(path, rest, "llm-wiki の節を外す")
        else:
            plan.delete(path, "llm-wiki の節だけだった")
            claude = work / "CLAUDE.md"
            if path.name == "AGENTS.md" and read(claude).strip() == CLAUDE_IMPORT:
                plan.delete(claude, "AGENTS.md の読み込みだけだった")


def set_my_scope(scope: list[str], plan: Plan) -> None:
    """人ごとの設定(~/.llm-wiki.json)に、担当の scope を書く。"""
    check_scopes(scope, "role", vault_settings(VAULT_ROOT))
    path = home_dir() / CONFIG_NAME
    config = load_config(path)
    config["scope"] = scope
    plan.write(path, dump_config(config), "担当の scope(人ごと)")


def shared_files(root: Path) -> list[str]:
    """personal の vault に写すファイルの、vault のルートからのパス。"""
    files = [name for name in SHARED_FILES if (root / name).is_file()]
    for folder in SHARED_DIRS:
        files += sorted(p.relative_to(root).as_posix() for p in (root / folder).rglob("*")
                        if p.is_file() and "__pycache__" not in p.parts)
    return files


def make_personal(target: Path, plan: Plan) -> None:
    """personal の vault を、この vault の規約とスクリプトから作る(あれば揃える)。~/.llm-wiki.json に登録する。"""
    target = target.expanduser().resolve()
    if target == VAULT_ROOT:
        raise SetupError("この vault 自身は personal にできない(別のフォルダを指定する)")
    creating = not is_vault(target)
    if creating and target.is_dir() and any(target.iterdir()):
        raise SetupError(f"{target} は空でなく、vault でもない(空のフォルダか、まだ無いパスを指定する)")
    if not creating and vault_settings(target)["role"] != "personal":
        raise SetupError(f"{target} は personal の vault でない({SETTINGS_FILE} の role)")
    if vault_settings(VAULT_ROOT)["role"] != "global":
        raise SetupError("personal の vault は global の vault の setup から作る(規約とスクリプトをそこから写す)")

    for rel in shared_files(VAULT_ROOT):
        plan.copy(VAULT_ROOT / rel, target / rel, "global の vault から写す")
    if creating:
        for rel in PERSONAL_SEED:
            if (VAULT_ROOT / rel).is_file():
                plan.copy(VAULT_ROOT / rel, target / rel, "global の vault から写す(この後は personal の vault で直す)")
        for rel in (f"{BUNDLE_DIR}/wiki/.gitkeep", f"{BUNDLE_DIR}/raw/.gitkeep"):
            plan.write(target / rel, "", "空のフォルダ")
        plan.write(target / SETTINGS_FILE, dump_json(PERSONAL_SETTINGS), "personal の vault の設定")
    if not plan.dry_run:
        if git(target, "rev-parse", "--is-inside-work-tree").returncode != 0:
            git(target, "init", "-q")
            plan.note(f"作成      {target} を git のリポジトリにした(リモートは付けていない)")
        commit_personal(target, creating, plan)
    enable_hooks(plan, target)
    generate(plan, target)

    path = home_dir() / CONFIG_NAME
    config = load_config(path)
    vaults = config.setdefault("vaults", {})
    vaults[PERSONAL_ID] = {**vaults.get(PERSONAL_ID, {}), "path": posix(target)}
    config.setdefault("default", PERSONAL_ID)
    plan.write(path, dump_config(config), "personal の vault の場所(人ごと)")


def script_files(root: Path) -> list[str]:
    """--update-scripts で写すファイルの、vault のルートからのパス。"""
    files = [name for name in SCRIPT_FILES if (root / name).is_file()]
    for folder in SCRIPT_DIRS:
        if (root / folder).is_dir():
            files += sorted(p.relative_to(root).as_posix() for p in (root / folder).rglob("*")
                            if p.is_file() and "__pycache__" not in p.parts)
    return files


def update_scripts(target: Path, plan: Plan) -> None:
    """この vault(テンプレート)の共通の規約・スクリプト・フックを、導入先の vault に写す。
    vault 固有の決まり・スキル・設定は写さない。コミットはしない。"""
    target = target.expanduser().resolve()
    if target == VAULT_ROOT:
        raise SetupError("写す先がこの vault 自身になっている(導入先の vault を指定する)")
    if not is_vault(target):
        raise SetupError(f"{target} は vault のリポジトリでない({SCHEMA_FILE}・{LOCAL_RULES}・{SCRIPTS_DIR}/wiki_update.py が揃っていない。"
                         "前の形の vault なら、README の「前の形の vault から移る」で先に移す)")
    if vault_settings(target)["role"] == "personal":
        raise SetupError("personal の vault は、global の vault の setup の --personal で揃える")
    files = script_files(VAULT_ROOT)
    if git(target, "rev-parse", "--is-inside-work-tree").returncode == 0:
        dirty = git(target, "status", "--porcelain", "--", *SCRIPT_FILES, *SCRIPT_DIRS).stdout.strip()
        if dirty:
            raise SetupError(f"{target} の共通の規約かスクリプトに、コミットしていない変更がある(先にコミットするか戻す):\n{dirty}")
    for rel in files:
        plan.copy(VAULT_ROOT / rel, target / rel, f"{VAULT_ROOT.name} から写す")
    ours = set(files)
    extra = sorted(rel for rel in script_files(target) if rel not in ours and rel not in SCRIPT_FILES)
    for rel in extra:
        plan.note(f"残した    {target / rel}(写す元に無い。導入先で足したものなら問題ない。要らなければ手で消す)")
    for rel in SCRIPT_RELATED:
        source, dest = VAULT_ROOT / rel, target / rel
        if source.is_file() and (not dest.is_file() or dest.read_bytes() != source.read_bytes()):
            plan.note(f"確かめる  {dest}(写す元と違う。点検の呼び方が変わっていれば手で直す)")
    if not plan.lines or all(not line.startswith(("作成", "更新")) for line in plan.lines):
        plan.note("変更なし  共通の規約・スクリプト・フックは写す元と同じ")
    else:
        plan.note(f"次に      {target} で点検({SCRIPTS_DIR}/wiki_lint.py)を通し、差分を確かめてから「schema: 」で始まるコミットにして PR で出す")


def commit_personal(target: Path, creating: bool, plan: Plan) -> None:
    git(target, "add", "-A", "--", ".")
    if git(target, "diff", "--cached", "--quiet").returncode == 0:
        return
    message = "schema: personal の vault を作った" if creating else f"schema: 規約とスクリプトを global の vault({VAULT_ROOT.name})に揃えた"
    done = git(target, "commit", "-q", "-m", message)
    if done.returncode == 0:
        plan.note(f"コミット  {target}: {message}")
    else:
        plan.note(f"警告      {target} でコミットできなかった(git の user.name と user.email を設定してから、手でコミットする): {done.stderr.strip()}")


def is_link(path: Path) -> bool:
    """シンボリックリンクか、Windows のジャンクション(os.readlink は 3.8 からジャンクションも読む)。"""
    try:
        os.readlink(path)
        return True
    except (OSError, ValueError):
        return False


def make_link(link_path: Path, target: Path) -> None:
    link_path.parent.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        os.symlink(target, link_path, target_is_directory=True)
        return
    # Windows のシンボリックリンクは開発者モードか管理者の権限が要るので、権限の要らないジャンクションにする
    try:
        import _winapi
        _winapi.CreateJunction(str(target), str(link_path))
        return
    except (ImportError, AttributeError, OSError):
        pass
    done = subprocess.run(["cmd", "/c", "mklink", "/J", str(link_path), str(target)], capture_output=True, text=True, errors="replace")
    if done.returncode != 0:
        raise SetupError(f"スキルのリンクを作れない: {link_path} → {target}: {(done.stdout + done.stderr).strip()}")


def remove_link(link_path: Path) -> None:
    # ジャンクションと Windows のディレクトリのリンクは rmdir で外す(リンク先の中身は消えない)
    if os.name == "nt":
        os.rmdir(link_path)
    else:
        os.unlink(link_path)


def skill_names(root: Path = VAULT_ROOT) -> list[str]:
    folder = root / SKILLS_DIR
    return sorted(p.name for p in folder.iterdir() if (p / "SKILL.md").is_file()) if folder.is_dir() else []


def link_skills(plan: Plan) -> None:
    """vault の plugin/skills/<名前> を、ホームフォルダのスキルの場所にリンクする(プラグインを使えないハーネス向け)。"""
    if vault_settings(VAULT_ROOT)["role"] != "global":
        plan.note("情報      personal の vault なので、スキルのリンクは張っていない(スキルは global の vault から張る)")
        return
    names = skill_names()
    if not names:
        plan.note(f"情報      {VAULT_ROOT / SKILLS_DIR} にスキルが無いので、リンクは張っていない")
        return
    for home in SKILL_HOMES:
        for name in names:
            target = VAULT_ROOT / SKILLS_DIR / name
            link_path = home_dir() / home / name
            if is_link(link_path):
                if link_path.resolve() == target.resolve():
                    plan.note(f"変更なし  スキル {link_path}")
                    continue
                previous = Path(os.readlink(link_path))
                plan.note(f"スキル    {link_path} を差し替える(前: {previous} → {target})")
                if not plan.dry_run:
                    remove_link(link_path)
            elif link_path.exists():
                plan.note(f"警告      スキル {link_path} はリンクでないフォルダなので触っていない(退けてから setup をもう一度実行する)")
                continue
            else:
                previous = None
                plan.note(f"スキル    {link_path} → {target}")
            if plan.dry_run:
                continue
            try:
                make_link(link_path, target)
            except (SetupError, OSError) as exc:
                # 張れなければ、差し替える前のリンクを戻して次へ進む
                if previous is not None:
                    try:
                        make_link(link_path, previous)
                    except (SetupError, OSError):
                        pass
                plan.note(f"警告      スキル {link_path} のリンクを張れなかった: {exc}")
    # vault から消えたスキルを指したまま残ったリンクを外す
    skills_root = (VAULT_ROOT / SKILLS_DIR).resolve()
    for home in SKILL_HOMES:
        folder = home_dir() / home
        for link_path in sorted(folder.iterdir()) if folder.is_dir() else []:
            # リンク先が無くなったものだけを外す(残っているスキルを別の名前で指すリンクは触らない)
            if (link_path.name not in names and is_link(link_path) and not link_path.exists()
                    and link_path.resolve().parent == skills_root):
                plan.note(f"スキル    {link_path} のリンクを外す(vault にもう無い)")
                if not plan.dry_run:
                    remove_link(link_path)


def unlink_skills(plan: Plan) -> None:
    """この vault を指すスキルのリンクだけを外す(ほかを指すリンクと、リンクでないフォルダは触らない)。

    前の版の置き場所(.plugin/skills/・.claude/skills/)を指すリンクも外す(プラグインに移るとき、スキルが二重にならないように)。
    """
    roots = {(VAULT_ROOT / folder).resolve() for folder in (SKILLS_DIR, *LEGACY_SKILLS_DIRS)}
    for home in SKILL_HOMES:
        folder = home_dir() / home
        if not folder.is_dir():
            continue
        for link_path in sorted(folder.iterdir()):
            if is_link(link_path) and link_path.resolve().parent in roots:
                plan.note(f"スキル    {link_path} のリンクを外す")
                if not plan.dry_run:
                    remove_link(link_path)


def outdated_personal(personal: Path, global_root: Path) -> bool:
    """personal の vault の規約とスクリプトが、global の vault のものと違うか。"""
    for rel in shared_files(global_root):
        mine = personal / rel
        if not mine.is_file() or mine.read_bytes() != (global_root / rel).read_bytes():
            return True
    return False


def find_upward(start: Path, name: str, stop: Path | None = None) -> Path | None:
    for folder in (start, *start.parents):
        if stop is not None and folder == stop:
            return None
        if (folder / name).is_file():
            return folder / name
    return None


def show(work: Path) -> dict:
    """スキルが読む、まとめた設定。プロジェクトの .llm-wiki.json が ~/.llm-wiki.json より優先する。"""
    home = home_dir()
    home_config = load_config(home / CONFIG_NAME)
    local_path = find_upward(work, CONFIG_NAME, stop=home)
    local = load_config(local_path) if local_path else {}
    project_path = find_upward(work, PROJECT_NAME)
    project = load_json(project_path) if project_path else {}

    vaults: dict[str, dict] = {}
    roots: dict[str, Path] = {}
    for name, entry in {**home_config.get("vaults", {}), **local.get("vaults", {})}.items():
        root = Path(entry.get("path", "")) if isinstance(entry, dict) else None
        info: dict = {"path": entry.get("path") if isinstance(entry, dict) else None, "found": bool(root and is_vault(root))}
        if info["found"]:
            # スキルが読む場所: 共通の規約・vault 固有の決まり・ページと根拠のバンドル
            info.update(schema=posix(root / SCHEMA_FILE), rules=posix(root / LOCAL_RULES), bundle=posix(root / BUNDLE_DIR))
            settings, errors = load_settings(root)
            info.update({key: settings[key] for key in ("role", "approval", "submit")})
            if errors:
                info["errors"] = errors
            roots[name] = root
        vaults[name] = info
    user_scope = local["scope"] if "scope" in local else home_config.get("scope", [])
    scope = list(dict.fromkeys([*project.get("scope", []), *user_scope]))
    default = project.get("vault") or local.get("default") or home_config.get("default")
    # personal の規約とスクリプトが global(既定の vault。global でなければ最初の global)より古いか
    global_names = [name for name, info in vaults.items() if info.get("role") == "global"]
    global_name = default if default in global_names else (global_names[0] if global_names else None)
    for name, info in vaults.items():
        if info.get("role") == "personal" and global_name:
            info["outdated"] = outdated_personal(roots[name], roots[global_name])
        # global の vault が、プラグインの作業用 clone(~/.llm-wiki/vaults/)でなく、手で clone した場所を指している
        if info.get("role") == "global" and name in roots:
            info["managed"] = (home / MANAGED_DIR).resolve() in roots[name].resolve().parents
    return {
        "work": posix(work),
        "files": {
            "project": posix(project_path) if project_path else None,
            "local": posix(local_path) if local_path else None,
            "home": posix(home / CONFIG_NAME) if (home / CONFIG_NAME).is_file() else None,
        },
        "default": default,
        "personal": [name for name, info in vaults.items() if info.get("role") == "personal"],
        "scope": {"project": project.get("scope", []), "role": user_scope, "effective": scope},
        "vaults": vaults,
    }


def default_id() -> str:
    """vault の名前の既定: プラグインの名前(marketplace で入れたときのスキルの名前空間と揃う)。無ければフォルダ名。"""
    path = VAULT_ROOT / PLUGIN_MANIFEST
    try:
        name = json.loads(read(path)).get("name") if path.is_file() else None
    except (json.JSONDecodeError, AttributeError):
        name = None
    return name if isinstance(name, str) and ID_RE.match(name) else slug(VAULT_ROOT.name)


def split_names(text: str | None) -> list[str] | None:
    if text is None:
        return None
    return [name.strip() for name in text.split(",") if name.strip()]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="この LLM Wiki の vault を作業ディレクトリに紐づける")
    parser.add_argument("work", nargs="?", type=Path, help="紐づける作業ディレクトリ(省略すると聞く)")
    parser.add_argument("--id", help=f"vault の名前(既定: プラグインの名前か、vault のフォルダ名「{default_id()}」)")
    parser.add_argument("--default", action="store_true", help="この vault を作業ディレクトリの既定にする(最初に紐づけた vault は自動で既定になる)")
    parser.add_argument("--scope", help="プロジェクトの scope(カンマ区切り。vault の scopes.project の名前)。.llm-wiki.project.json に書く")
    parser.add_argument("--my-scope", help="自分の担当の scope(カンマ区切り。vault の scopes.role の名前)。~/.llm-wiki.json に書く")
    parser.add_argument("--personal", type=Path, help="personal の vault の場所。無ければこの vault の規約とスクリプトから作り、あれば揃える")
    parser.add_argument("--update-scripts", type=Path, metavar="VAULT",
                        help="この vault(テンプレート)の共通の規約・スクリプト・フックを、導入先の vault に写す。vault 固有の決まり・スキル・設定は写さない")
    parser.add_argument("--copilot-instructions", action="store_true", help=".github/copilot-instructions.md が無くても作って節を書く")
    parser.add_argument("--unlink", action="store_true", help="紐づけを外す")
    skills = parser.add_mutually_exclusive_group()
    skills.add_argument("--skills", action="store_true", help="スキルのリンクを張る(プラグインを使えないハーネス向け。プラグインと一緒に使うと二重になる)")
    skills.add_argument("--remove-skills", action="store_true", help="この vault を指すスキルのリンクを外す(前の版の .claude/skills を指すものも)")
    parser.add_argument("--show", action="store_true", help="作業ディレクトリから見た設定(vault・scope・personal)を JSON で出す。何も書かない")
    parser.add_argument("--dry-run", action="store_true", help="書き込まずに、何をするかだけを見せる")
    args = parser.parse_args(argv)

    if not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8")
    if not is_vault(VAULT_ROOT):
        print(f"vault のリポジトリのルートでない({VAULT_ROOT} に {SCHEMA_FILE}・{LOCAL_RULES}・{SCRIPTS_DIR}/wiki_update.py が揃っていない)",
              file=sys.stderr)
        return 2
    if args.show:
        try:
            print(json.dumps(show((args.work or Path.cwd()).expanduser().resolve()), ensure_ascii=False, indent=2))
        except SetupError as exc:
            print(exc, file=sys.stderr)
            return 1
        return 0

    personal_only = args.work is None and (args.personal or args.my_scope is not None or args.skills or args.remove_skills
                                           or args.update_scripts)
    work = args.work
    if work is None and not personal_only:
        if not sys.stdin.isatty():
            parser.print_usage(sys.stderr)
            return 2
        answer = input("紐づける作業ディレクトリのパス: ").strip().strip('"').strip("'")
        if not answer:
            print("パスが空なので何もしない", file=sys.stderr)
            return 2
        work = Path(answer)
    vault_id = args.id or default_id()
    if work is not None:
        work = work.expanduser().resolve()
        if not work.is_dir():
            print(f"作業ディレクトリが無い: {work}", file=sys.stderr)
            return 2
        if work == VAULT_ROOT:
            print("vault 自身は紐づけられない(作業するリポジトリのフォルダを指定する)", file=sys.stderr)
            return 2
        if not ID_RE.match(vault_id or ""):
            print(f"vault の名前は英小文字・数字・- だけにする: {vault_id or '(空)'}(--id で指定する)", file=sys.stderr)
            return 2
        if vault_id == PERSONAL_ID and load_settings(VAULT_ROOT)[0]["role"] == "global":
            print(f"global の vault に「{PERSONAL_ID}」という名前は使えない(personal の vault の名前と重なる。--id で指定する)", file=sys.stderr)
            return 2

    plan = Plan(args.dry_run)
    try:
        if args.update_scripts:
            update_scripts(args.update_scripts, plan)
        if args.personal:
            make_personal(args.personal, plan)
        if args.my_scope is not None:
            set_my_scope(split_names(args.my_scope), plan)
        if work is not None:
            if args.unlink:
                unlink(work, vault_id, plan)
            else:
                link(work, vault_id, args.default, args.copilot_instructions, split_names(args.scope), plan)
        if args.remove_skills:
            unlink_skills(plan)
        elif args.skills:
            link_skills(plan)
    except SetupError as exc:
        for line in plan.lines:  # 途中まで行ったことも見せる
            print("  " + line)
        print(exc, file=sys.stderr)
        return 1
    title = "(--dry-run: 書き込んでいない)" if args.dry_run else ""
    if work is None and args.update_scripts and not (args.personal or args.my_scope is not None or args.skills or args.remove_skills):
        print(f"共通の規約・スクリプト・フックを {args.update_scripts} に写した{title}")
    elif work is None:
        print(f"人ごとの設定を書いた{title}")
    else:
        action = "外した" if args.unlink else "紐づけた"
        print(f"vault「{vault_id}」({posix(VAULT_ROOT)})を {work} から{action}{title}")
    for line in plan.lines:
        print("  " + line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
