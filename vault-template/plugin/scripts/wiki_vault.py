#!/usr/bin/env python3
"""LLM Wiki のプラグインが使う、手元の作業用 clone と一時 worktree の管理。

使う人は vault を手で clone しない。このスクリプトが、ホームフォルダの `.llm-wiki/` に vault の
作業用 clone を持ち、書き込みのたびに一時 worktree を切る。

    ~/.llm-wiki/vaults/<id>/                 作業用 clone。作業ツリーは読むためだけ(detached)。ここでコミットしない
    ~/.llm-wiki/worktrees/<id>/<名前>/        書き込み用の一時 worktree(detached)。書き終えたら外す
    refs/heads/wiki/pending                   まだ出していないコミット(ingest / verify / lint)を貯めるブランチ

ブランチはどの worktree にも取り出さず、比較つきの更新(git update-ref <新> <旧>)で進めるので、
同時に動く 2 つのセッションが同じブランチを取り合うことはない。

    python wiki_vault.py sync                  clone(無ければ作る)・fetch・未提出の取り込み直し・読む位置の更新・残骸の片付け
    python wiki_vault.py begin                 書き込み用の一時 worktree を作る(personal の vault ならその場所を返す)
    python wiki_vault.py end <worktree>        コミットを wiki/pending に入れて worktree を外す
    python wiki_vault.py submit-prepare        提出用の worktree を作り、wiki/pending を既定ブランチの最新に載せ直す
    python wiki_vault.py submit-done <worktree>  push した後に、載せ直した結果を wiki/pending に入れて worktree を外す
    python wiki_vault.py discard <worktree>    人が承認した残骸の worktree を消す(コミットしていない変更も消える)

出力は JSON。プラグインのキャッシュ(版が古いことがある)から呼ばれたときは、clone を用意したあと、
clone の中の同じスクリプトに処理を渡す。標準ライブラリだけで動く(Python 3.10 以上)。
終了コード: 0 = 成功 / 1 = 失敗 / 2 = 使い方の誤り
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import secrets
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path

CONFIG_NAME = ".llm-wiki.json"
# vault のリポジトリの形(wiki_lint.py と同じ。このスクリプトはプラグインのキャッシュからも動くので、ここにも書く)
PLUGIN_DIR = "plugin"
BUNDLE_DIR = "vault"
SETTINGS_FILE = f"{BUNDLE_DIR}/llm-wiki.vault.json"
PENDING = "refs/heads/wiki/pending"
PERSONAL_ID = "personal"
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
# これより新しい worktree は、別のセッションが使っているかもしれないので片付けない
STALE = dt.timedelta(hours=24)
NETWORK_TIMEOUT = 300
LOCAL_TIMEOUT = 120
# プラグインのフォルダ(plugin/)。キャッシュの中か、clone の中
PLUGIN_ROOT = Path(__file__).resolve().parents[1]
PLUGIN_PARTS = (".claude-plugin", "skills", "scripts")


class VaultError(Exception):
    def __init__(self, message: str, **extra) -> None:
        super().__init__(message)
        self.extra = extra


# ---- 場所と設定 ----

def home_dir() -> Path:
    # テストでは LLM_WIKI_HOME で差し替える(setup.py と同じ)
    return Path(os.environ.get("LLM_WIKI_HOME") or Path.home()).expanduser().resolve()


def base_dir() -> Path:
    return home_dir() / ".llm-wiki"


def posix(path: Path) -> str:
    return path.resolve().as_posix()


def read_json(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        raise VaultError(f"{path} を JSON として読めない: {exc}") from None
    if not isinstance(data, dict):
        raise VaultError(f"{path} が {{ ... }} の形でない")
    return data


def plugin_meta(root: Path = PLUGIN_ROOT) -> tuple[str, str]:
    """プラグインの名前(= vault の名前)と、vault のリポジトリの URL。"""
    data = read_json(root / ".claude-plugin" / "plugin.json")
    name = data.get("name", "")
    repo = data.get("repository", "")
    if isinstance(repo, dict):
        repo = repo.get("url", "")
    if not isinstance(name, str) or not ID_RE.match(name) or name == PERSONAL_ID:
        raise VaultError(f"{root / '.claude-plugin' / 'plugin.json'} の name が vault の名前になっていない: {name!r}")
    return name, repo if isinstance(repo, str) else ""


def load_config() -> dict:
    config = read_json(home_dir() / CONFIG_NAME)
    if not isinstance(config.get("vaults", {}), dict):
        raise VaultError(f"{home_dir() / CONFIG_NAME} の vaults が {{ 名前: {{ path }} }} の形でない")
    return config


def save_config(config: dict) -> None:
    path = home_dir() / CONFIG_NAME
    path.parent.mkdir(parents=True, exist_ok=True)
    # 同時に動く sync が途中まで書いたファイルを読まないよう、別の名前に書いてから置き換える
    temp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    temp.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for attempt in range(5):
        try:
            os.replace(temp, path)
            return
        except PermissionError:  # Windows で、ほかのプロセスが読んでいる瞬間
            if attempt == 4:
                temp.unlink(missing_ok=True)
                raise
            time.sleep(0.2)


# ---- git ----

def git(cwd: Path, *args: str, network: bool = False, hooks: bool = True) -> subprocess.CompletedProcess:
    # 資格情報の入力待ちで止まらないようにする(エージェントのシェルには答える人がいない)
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never", "GIT_ASKPASS": os.environ.get("GIT_ASKPASS", "")}
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        env.pop(name, None)
    # 内部の worktree 作りや載せ直しでは、index.md を作り直すフックを走らせない(遅いだけで要らない)
    nohooks = [] if hooks else ["-c", "core.hooksPath=" + os.devnull]
    command = ["git", "-c", "core.quotepath=false", *nohooks, "-C", str(cwd), *args]
    try:
        return subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env,
                              stdin=subprocess.DEVNULL, timeout=NETWORK_TIMEOUT if network else LOCAL_TIMEOUT)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(command, 124, "", f"git {' '.join(args)} が時間内に終わらなかった")


def out(done: subprocess.CompletedProcess) -> str:
    return done.stdout.strip()


def err(done: subprocess.CompletedProcess) -> str:
    return (done.stderr or done.stdout).strip()


class Vault:
    def __init__(self, vault_id: str, url: str) -> None:
        self.id = vault_id
        self.url = url
        self.path = base_dir() / "vaults" / vault_id
        self.worktrees = base_dir() / "worktrees" / vault_id

    def git(self, *args: str, network: bool = False, hooks: bool = True) -> subprocess.CompletedProcess:
        return git(self.path, *args, network=network, hooks=hooks)

    def exists(self) -> bool:
        return (self.path / ".git").exists()

    def rev(self, ref: str) -> str | None:
        done = self.git("rev-parse", "--verify", "-q", ref + "^{commit}")
        return out(done) if done.returncode == 0 and out(done) else None

    def default_branch(self) -> str:
        done = self.git("symbolic-ref", "--short", "refs/remotes/origin/HEAD")
        if done.returncode != 0:
            self.git("remote", "set-head", "origin", "--auto", network=True)
            done = self.git("symbolic-ref", "--short", "refs/remotes/origin/HEAD")
        if done.returncode != 0 or not out(done).startswith("origin/"):
            raise VaultError(f"{self.path} の origin の既定ブランチが分からない(git remote set-head origin --auto を試す)")
        return out(done)[len("origin/"):]

    def origin(self) -> str:
        ref = f"refs/remotes/origin/{self.default_branch()}"
        if not self.rev(ref):
            # リモートの既定ブランチの名前が変わった(fetch --prune で前の名前が消えた)。取り直す
            self.git("remote", "set-head", "origin", "--auto", network=True)
            ref = f"refs/remotes/origin/{self.default_branch()}"
            if not self.rev(ref):
                raise VaultError(f"{self.path} のリモートの既定ブランチ({ref})が無い(git -C {self.path} remote set-head origin --auto を試す)")
        return ref

    def git_dir(self) -> Path:
        return git_dir(self.path)

    def count(self, a: str, b: str) -> int:
        done = self.git("rev-list", "--count", f"{a}..{b}")
        if done.returncode != 0 or not out(done).isdigit():
            raise VaultError(f"{a}..{b} のコミットを数えられない: {err(done)}")
        return int(out(done))

    def is_ancestor(self, a: str, b: str) -> bool:
        return self.git("merge-base", "--is-ancestor", a, b).returncode == 0

    def set_pending(self, new: str | None, old: str | None) -> bool:
        """wiki/pending を比較つきで更新する(old から動いていれば失敗する)。new が None なら消す。"""
        if new is None:
            return self.git("update-ref", "-d", PENDING, old or "").returncode == 0
        # 旧の値が空なら「まだ無いこと」を確かめる
        return self.git("update-ref", "-m", "llm-wiki", PENDING, new, old or "").returncode == 0


def resolve_vault(vault_id: str | None) -> Vault | Path:
    """対象の vault。clone を管理しない vault(personal など、url の無いもの)はその場所を返す。"""
    own_id, own_url = plugin_meta()
    vault_id = vault_id or own_id
    entry = load_config().get("vaults", {}).get(vault_id, {})
    entry = entry if isinstance(entry, dict) else {}
    url = entry.get("url") or (own_url if vault_id == own_id else "")
    if url and vault_id != PERSONAL_ID:
        return Vault(vault_id, url)
    if vault_id == own_id:
        raise VaultError(f"vault「{vault_id}」のリポジトリの URL が分からない(プラグインの plugin.json の repository か、"
                         f"{home_dir() / CONFIG_NAME} の vaults.{vault_id}.url に書く)")
    if not entry.get("path"):
        raise VaultError(f"vault「{vault_id}」が {home_dir() / CONFIG_NAME} に無い(/wiki-setup で登録する)")
    return Path(entry["path"])


# ---- clone と読む位置 ----

def ensure_clone(vault: Vault) -> list[str]:
    notes: list[str] = []
    if not vault.exists():
        if vault.path.exists() and any(vault.path.iterdir()):
            raise VaultError(f"{vault.path} が空でなく、git の clone でもない(中身を確かめて退ける)")
        vault.path.parent.mkdir(parents=True, exist_ok=True)
        longpaths = ["-c", "core.longpaths=true"] if os.name == "nt" else []  # 最初の checkout から長いパスを通す
        done = git(vault.path.parent, "clone", *longpaths, "--no-checkout", vault.url, vault.path.name, network=True)
        if done.returncode != 0:
            shutil.rmtree(vault.path, ignore_errors=True)
            raise VaultError(f"vault「{vault.id}」を clone できない({vault.url}): {err(done)}。"
                             "非公開のリポジトリなら、git の資格情報を用意する(gh auth login のあと gh auth setup-git)")
        notes.append(f"{vault.path} に clone した")
    if not read_mark_path(vault).is_file():
        # clone の直後か、最初の checkout の前に止まった(シェルのタイムアウトなど)。読む位置を取り出し直す
        done = vault.git("checkout", "-q", "-f", "--detach", vault.origin())
        if done.returncode != 0:
            raise VaultError(f"{vault.path} に vault を取り出せない: {err(done)}")
        # 手元の既定ブランチは使わない(読む位置は detached。間違えてコミットしないように消す)
        local = vault.default_branch()
        if vault.rev(f"refs/heads/{local}"):
            vault.git("branch", "-q", "-D", local)
        write_read_mark(vault)
    # フックは worktree ごとの .githooks を使う。Windows の長いパスも通す
    if (vault.path / ".githooks").is_dir() and out(vault.git("config", "--local", "--get", "core.hooksPath")) != ".githooks":
        vault.git("config", "--local", "core.hooksPath", ".githooks")
    if os.name == "nt" and out(vault.git("config", "--local", "--get", "core.longpaths")) != "true":
        vault.git("config", "--local", "core.longpaths", "true")
    return notes


def git_dir(cwd: Path) -> Path:
    done = git(cwd, "rev-parse", "--path-format=absolute", "--git-dir")
    if done.returncode != 0 or not out(done):
        raise VaultError(f"{cwd} の git の場所が分からない: {err(done)}")
    return Path(out(done))


def read_mark_path(vault: Vault) -> Path:
    return vault.git_dir() / "llm-wiki-read"


def write_read_mark(vault: Vault) -> None:
    head = vault.rev("HEAD")
    if head:
        read_mark_path(vault).write_text(head + "\n", encoding="utf-8")


def dirty(cwd: Path) -> list[str]:
    return [line for line in out(git(cwd, "status", "--porcelain")).splitlines() if line.strip()]


def advance_read(vault: Vault) -> dict:
    """読む位置(wiki/pending があればその先端、無ければ origin の既定ブランチ)に作業ツリーを合わせる。"""
    target = vault.rev(PENDING) or vault.rev(vault.origin())
    head = vault.rev("HEAD")
    result: dict = {"head": target}
    if not target or head == target:
        return result
    changed = dirty(vault.path)
    if changed:
        result.update(head=head, dirty=changed)
        return result
    mark = read_mark_path(vault)
    last = mark.read_text(encoding="utf-8").strip() if mark.is_file() else head
    if head and head != last and not vault.is_ancestor(head, target):
        # 読む用の作業ツリーで直接コミットされた(規約の古い手順で書いたなど)。消さずにブランチへ退ける
        name = "wiki/rescue-" + dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        vault.git("branch", name, head)
        result["rescued"] = name
    done = vault.git("checkout", "-q", "--detach", target)
    if done.returncode != 0:
        result.update(head=head, checkout_error=err(done))
        return result
    write_read_mark(vault)
    return result


# ---- 一時 worktree ----

def meta_path(worktree: Path) -> Path:
    return git_dir(worktree) / "llm-wiki.json"


def read_meta(worktree: Path) -> dict:
    """worktree を作ったときの記録。無いか読めなければ {}。"""
    try:
        data = json.loads(meta_path(worktree).read_text(encoding="utf-8"))
    except (OSError, ValueError, VaultError):
        return {}
    return data if isinstance(data, dict) and data.get("base") else {}


def write_meta(worktree: Path, meta: dict) -> None:
    meta_path(worktree).write_text(json.dumps(meta) + "\n", encoding="utf-8")


def make_worktree(vault: Vault, commit: str, kind: str, base_from: str) -> Path:
    vault.worktrees.mkdir(parents=True, exist_ok=True)
    name = f"{dt.datetime.now().strftime('%Y%m%d-%H%M%S')}-{kind}-{secrets.token_hex(3)}"
    path = vault.worktrees / name
    done = vault.git("worktree", "add", "-q", "--detach", str(path), commit, hooks=False)
    if done.returncode != 0:
        raise VaultError(f"一時 worktree を作れない({path}): {err(done)}")
    write_meta(path, {"vault": vault.id, "kind": kind, "base": commit, "from": base_from,
                      "created": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")})
    return path


def _force_writable(func, path, _exc) -> None:
    os.chmod(path, stat.S_IWRITE)
    func(path)


def remove_tree(path: Path) -> None:
    try:
        shutil.rmtree(path, onerror=_force_writable)
    except OSError:
        pass  # Windows でファイルが掴まれている。次の sync が片付ける


def remove_worktree(vault: Vault, path: Path, force: bool = False) -> bool:
    """worktree を外す。Windows でファイルが掴まれていて消せなくても、次の sync が片付けるので失敗にしない。"""
    done = vault.git("worktree", "remove", *(["--force"] if force else []), str(path))
    if done.returncode != 0 and force:
        remove_tree(path)
    vault.git("worktree", "prune")
    return not path.exists()


def find_worktree(path_text: str) -> tuple[Vault, Path]:
    path = Path(path_text).expanduser().resolve()
    root = (base_dir() / "worktrees").resolve()
    if root not in path.parents or len(path.relative_to(root).parts) != 2:
        raise VaultError(f"{path} は {root} の下の一時 worktree でない")
    vault_id = path.parent.name
    if not path.is_dir() or not read_meta(path):
        raise VaultError(f"{path} は wiki_vault.py が作った worktree でない(もう外したか、別のフォルダ)")
    target = resolve_vault(vault_id)
    if not isinstance(target, Vault):
        raise VaultError(f"vault「{vault_id}」は clone を管理していない")
    return target, path


def rebase_state(worktree: Path) -> bool:
    gitdir = git_dir(worktree)
    return (gitdir / "rebase-merge").exists() or (gitdir / "rebase-apply").exists()


def conflicted(worktree: Path) -> list[str]:
    return out(git(worktree, "diff", "--name-only", "--diff-filter=U")).splitlines()


def lint_args(vault: Vault, submit: bool = False) -> list[str]:
    args = ["--base", f"origin/{vault.default_branch()}"]
    repos = vault.path / "wiki-lint.repos.json"  # git で管理しないので worktree には無い。clone のものを使う
    if repos.is_file():
        args += ["--repos", posix(repos)]
    if submit:
        args += ["--head", "HEAD", "--require-history", "--content-only"]
    return args


def store(vault: Vault, worktree: Path) -> dict:
    """worktree の HEAD を wiki/pending に入れる。ほかのセッションが先に進めていたら、その上に載せ直してやり直す。"""
    meta = read_meta(worktree)
    base = meta["base"]
    head = out(git(worktree, "rev-parse", "HEAD"))
    if meta.get("prev_base") and not vault.is_ancestor(base, head) and vault.is_ancestor(meta["prev_base"], head):
        # 載せ直しが競合して、git rebase --abort で元に戻された。元の位置から比べ直す
        base, meta["base"], meta["from"] = meta["prev_base"], meta["prev_base"], meta["prev_from"]
        write_meta(worktree, meta)
    if head == base:
        return {"stored": 0}
    if not vault.is_ancestor(base, head):
        raise VaultError(f"{worktree} の履歴が書き換えられている(作ったときの {base[:7]} を含まない)。人に確かめる", path=posix(worktree))
    for _ in range(10):
        expected = base if meta["from"] == "pending" else None
        current = vault.rev(PENDING)
        if current == expected:
            if vault.set_pending(head, current):
                return {"stored": vault.count(base, head)}
            continue
        # ほかのセッションが wiki/pending を進めた(または提出されて片付いた)。その上に載せ直す
        onto = current or vault.rev(vault.origin())
        done = git(worktree, "rebase", "-q", "--onto", onto, base, hooks=False)
        # 載せ直した先を記録する(競合を解いてから end をやり直したときも、ここから比べる)。abort されたときのために元も残す
        meta["prev_base"], meta["prev_from"] = base, meta["from"]
        base, meta["base"], meta["from"] = onto, onto, "pending" if current else "origin"
        write_meta(worktree, meta)
        if done.returncode != 0:
            raise VaultError("ほかのセッションの書き込みと競合した。worktree は rebase の途中のまま残した。"
                             "規約の「競合の解決」で直して git -c core.editor=true rebase --continue のあと、もう一度 end する",
                             state="conflict", path=posix(worktree), files=conflicted(worktree))
        head = out(git(worktree, "rev-parse", "HEAD"))
    raise VaultError("wiki/pending を更新できない(ほかのセッションが続けて書いている)。少し待ってからやり直す", path=posix(worktree))


# ---- 未提出のコミットの手入れ ----

def tend_pending(vault: Vault) -> dict:
    """提出済み(マージ済み)なら wiki/pending を消し、既定ブランチが進んでいれば載せ直す(競合したらやめる)。"""
    origin = vault.rev(vault.origin())
    pending = vault.rev(PENDING)
    if not pending or not origin:
        return {"pending": 0}
    if vault.is_ancestor(pending, origin):
        # 提出したコミットが既定ブランチに入った(merge コミットでマージされた)
        vault.set_pending(None, pending)
        return {"pending": 0, "merged": True}
    result: dict = {}
    if not vault.is_ancestor(origin, pending):
        path = make_worktree(vault, pending, "rebase", "pending")
        try:
            done = git(path, "rebase", "-q", origin, hooks=False)
            if done.returncode != 0:
                git(path, "rebase", "--abort", hooks=False)
                result.update(behind=vault.count(pending, origin), conflict=True)
            elif not vault.set_pending(out(git(path, "rev-parse", "HEAD")), pending):
                result["behind"] = vault.count(pending, origin)  # その間にほかのセッションが書いた。次の sync で載せ直す
        finally:
            remove_worktree(vault, path, force=True)
    pending = vault.rev(PENDING)
    if not pending:  # ほかのセッションの sync が、マージ済みとして同時に消した
        return {"pending": 0, "merged": True}
    result["pending"] = vault.count(origin, pending)
    changed = out(vault.git("diff", "--name-only", f"{origin}...{pending}", "--", f"{BUNDLE_DIR}/wiki")).splitlines()
    result["changed_pages"] = len([name for name in changed if name.endswith(".md")])
    return result


def leftovers(vault: Vault) -> tuple[list[dict], list[str]]:
    """前に作った worktree の残り。きれいで中身が wiki/pending か既定ブランチに入っているものは片付ける。"""
    vault.git("worktree", "prune")
    found: list[dict] = []
    removed: list[str] = []
    if not vault.worktrees.is_dir():
        return found, removed
    now = dt.datetime.now(dt.timezone.utc)
    targets = [ref for ref in (vault.rev(PENDING), vault.rev(vault.origin())) if ref]
    for path in sorted(p for p in vault.worktrees.iterdir() if p.is_dir()):
        meta = read_meta(path) if (path / ".git").exists() else {}
        try:
            created = dt.datetime.fromisoformat(meta["created"])
        except (KeyError, TypeError, ValueError):
            created = dt.datetime.fromtimestamp(path.stat().st_mtime, dt.timezone.utc)
        if now - created < STALE:
            continue  # ほかのセッションが使っているかもしれない(作っている途中で、記録がまだ無いものも)
        if not meta:
            remove_tree(path)  # 外したが消し切れなかったフォルダ
            vault.git("worktree", "prune")
            if not path.exists():
                removed.append(posix(path))
            continue
        entry = {"path": posix(path), "kind": meta.get("kind"), "created": meta.get("created")}
        head = out(git(path, "rev-parse", "HEAD"))
        if rebase_state(path):
            entry["state"] = "rebasing"
        elif dirty(path):
            entry["state"] = "dirty"
        elif meta.get("kind") != "rebase" and not any(saved(vault, head, ref) for ref in targets):
            entry["state"] = "unsaved-commits"
        else:
            if remove_worktree(vault, path):
                removed.append(posix(path))
            continue
        found.append(entry)
    return found, removed


def saved(vault: Vault, head: str, ref: str) -> bool:
    """head のコミットが、ref にすべて入っているか(載せ直されて別のコミットになったものも、中身で比べる)。"""
    if vault.is_ancestor(head, ref):
        return True
    done = vault.git("cherry", ref, head)
    return done.returncode == 0 and not any(line.startswith("+") for line in out(done).splitlines())


def same_text(a: Path, b: Path) -> bool:
    # 改行の違い(core.autocrlf)は比べない
    return a.read_bytes().replace(b"\r\n", b"\n") == b.read_bytes().replace(b"\r\n", b"\n")


def plugin_outdated(source: Path, vault: Vault) -> bool:
    """呼び出し元のプラグイン(キャッシュ)が、clone の読む位置の plugin/ と違うか。"""
    mine = vault.path / PLUGIN_DIR
    for part in PLUGIN_PARTS:
        files = {p.relative_to(source).as_posix() for p in (source / part).rglob("*") if p.is_file() and "__pycache__" not in p.parts}
        theirs = {p.relative_to(mine).as_posix() for p in (mine / part).rglob("*") if p.is_file() and "__pycache__" not in p.parts}
        if files != theirs or any(not same_text(source / rel, mine / rel) for rel in files):
            return True
    return False


def register(vault: Vault) -> None:
    """~/.llm-wiki.json に、この PC での場所と URL を登録する(どの作業フォルダからも引けるように)。"""
    config = load_config()
    vaults = config.setdefault("vaults", {})
    entry = vaults.get(vault.id) if isinstance(vaults.get(vault.id), dict) else {}
    updated = {**entry, "path": posix(vault.path), "url": entry.get("url") or vault.url}
    if updated != entry or not config.get("default"):
        vaults[vault.id] = updated
        config.setdefault("default", vault.id)
        save_config(config)


# ---- コマンド ----

def sync_one(vault_id: str, args) -> dict:
    target = resolve_vault(vault_id)
    if not isinstance(target, Vault):
        return {"id": vault_id, "path": posix(target), "bundle": posix(target / BUNDLE_DIR), "role": "personal"}
    notes = ensure_clone(target)
    entry: dict = {"id": vault_id, "path": posix(target.path), "bundle": posix(target.path / BUNDLE_DIR), "url": target.url, "notes": notes}
    if args.no_fetch:
        entry["fetched"] = False
    else:
        done = target.git("fetch", "-q", "--prune", "origin", network=True)
        entry["fetched"] = done.returncode == 0
        if done.returncode != 0:
            entry["fetch_error"] = err(done)  # 読むことは続ける(手元にある分で)
    target.origin()  # 既定ブランチの名前が変わっていれば、ここで取り直す
    entry["default_branch"] = target.default_branch()
    entry.update(tend_pending(target))
    entry["read"] = advance_read(target)
    entry["leftovers"], entry["removed"] = leftovers(target)
    if args.from_plugin and vault_id == plugin_meta()[0]:
        entry["plugin_outdated"] = plugin_outdated(Path(args.from_plugin), target)
    settings = read_json(target.path / SETTINGS_FILE)
    limit = settings.get("max_changed_pages")
    if isinstance(limit, int) and entry.get("changed_pages", 0) >= limit * 0.8:
        entry["submit_soon"] = True
    register(target)
    return entry


def cmd_sync(args) -> dict:
    ids = [args.vault] if args.vault else [plugin_meta()[0]]
    if not args.vault:  # ほかに登録された global の vault(別のプラグイン)も新しくする
        ids += [name for name, entry in load_config().get("vaults", {}).items()
                if isinstance(entry, dict) and entry.get("url") and name not in ids]
    results = []
    for vault_id in ids:
        try:
            results.append(sync_one(vault_id, args))
        except VaultError as exc:  # 1 つの vault が壊れていても、ほかの vault は使えるようにする
            results.append({"id": vault_id, "error": str(exc), **exc.extra})
        except OSError as exc:
            results.append({"id": vault_id, "error": f"ファイルを扱えない: {exc}"})
    return {"vaults": results}


def cmd_begin(args) -> dict:
    target = resolve_vault(args.vault)
    if not isinstance(target, Vault):
        return {"mode": "direct", "vault": args.vault, "path": posix(target), "bundle": posix(target / BUNDLE_DIR), "lint": []}
    ensure_clone(target)
    pending = target.rev(PENDING)
    base = pending or target.rev(target.origin())
    if not base:
        raise VaultError(f"{target.path} に読める既定ブランチが無い(sync を先に実行する)")
    path = make_worktree(target, base, "write", "pending" if pending else "origin")
    return {"mode": "worktree", "vault": target.id, "path": posix(path), "bundle": posix(path / BUNDLE_DIR), "lint": lint_args(target)}


def cmd_end(args) -> dict:
    vault, path = find_worktree(args.worktree)
    if rebase_state(path):
        raise VaultError(f"{path} は rebase の途中(競合を解いて git -c core.editor=true rebase --continue するか、"
                         "git rebase --abort してから、もう一度 end する)", path=posix(path))
    changed = dirty(path)
    if changed:
        raise VaultError(f"{path} にコミットしていない変更がある(コミットするか戻してから end する)", path=posix(path), dirty=changed)
    result = store(vault, path)
    result["removed"] = remove_worktree(vault, path)
    result["read"] = advance_read(vault)
    result["pending"] = vault.count(vault.origin(), PENDING) if vault.rev(PENDING) else 0
    return result


def cmd_submit_prepare(args) -> dict:
    target = resolve_vault(args.vault)
    if not isinstance(target, Vault):
        raise VaultError(f"vault「{args.vault}」は personal なので出さない")
    ensure_clone(target)
    done = target.git("fetch", "-q", "--prune", "origin", network=True)
    if done.returncode != 0:
        raise VaultError(f"fetch できないので出せない: {err(done)}")
    tend_pending(target)
    pending = target.rev(PENDING)
    origin = target.origin()
    if not pending or target.count(origin, pending) == 0:
        return {"state": "nothing", "vault": target.id}
    path = make_worktree(target, pending, "submit", "pending")
    rebased = git(path, "rebase", "-q", origin, hooks=False)
    subjects = out(git(path, "log", "--format=%s", f"{origin}..HEAD")).splitlines()
    now = dt.datetime.now()
    return {
        "state": "ready" if rebased.returncode == 0 else "conflict",
        "vault": target.id,
        "path": posix(path),
        "files": conflicted(path) if rebased.returncode != 0 else [],
        "commits": subjects,
        "default_branch": target.default_branch(),
        "branch": f"wiki/{now.strftime('%Y-%m-%d-%H%M')}",
        "lint": lint_args(target, submit=True),
    }


def cmd_submit_done(args) -> dict:
    vault, path = find_worktree(args.worktree)
    if rebase_state(path) or dirty(path):
        raise VaultError(f"{path} は rebase の途中か、コミットしていない変更がある", path=posix(path))
    meta = read_meta(path)
    head = out(git(path, "rev-parse", "HEAD"))
    for _ in range(10):
        current = vault.rev(PENDING)
        if current == meta["base"] or current is None:
            if vault.set_pending(head, current):
                break
            continue
        # 提出の間にほかのセッションが書いた分を、提出したものの上に載せ直す
        done = git(path, "rebase", "-q", "--onto", head, meta["base"], current, hooks=False)
        if done.returncode != 0:
            git(path, "rebase", "--abort", hooks=False)
            raise VaultError("提出の間に書かれたコミットを載せ直せない。worktree を残したので、人に伝える", path=posix(path))
        rebuilt = out(git(path, "rev-parse", "HEAD"))
        if vault.set_pending(rebuilt, current):
            break
        git(path, "checkout", "-q", "--detach", head)
    else:
        raise VaultError("wiki/pending を更新できない。少し待ってからやり直す", path=posix(path))
    return {"removed": remove_worktree(vault, path, force=True), "read": advance_read(vault)}


def cmd_discard(args) -> dict:
    vault, path = find_worktree(args.worktree)
    if rebase_state(path):
        git(path, "rebase", "--abort", hooks=False)
    return {"removed": remove_worktree(vault, path, force=True)}


def delegate(argv: list[str]) -> int | None:
    """キャッシュのプラグインから呼ばれたら、clone を用意して clone の中の同じスクリプトに渡す(規約と版を揃える)。"""
    try:
        own_id, own_url = plugin_meta()
        target = resolve_vault(own_id)
    except VaultError:
        return None
    if not isinstance(target, Vault) or PLUGIN_ROOT == (target.path / PLUGIN_DIR).resolve():
        return None
    ensure_clone(target)
    script = target.path / PLUGIN_DIR / "scripts" / "wiki_vault.py"
    if not script.is_file():
        return None
    done = subprocess.run([sys.executable, str(script), *argv, "--from-plugin", str(PLUGIN_ROOT)],
                          capture_output=True, text=True, encoding="utf-8", errors="replace",
                          env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    try:
        json.loads(done.stdout)
    except ValueError:
        # clone の中のスクリプトが落ちた(壊れた版が既定ブランチに入ったなど)。プラグインの版で続ける
        sys.stderr.write(f"clone の中の {script} が失敗したので、プラグインの版で続ける:\n{done.stderr}")
        return None
    sys.stdout.write(done.stdout)
    sys.stderr.write(done.stderr)
    return done.returncode


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(description="LLM Wiki の作業用 clone と一時 worktree を管理する")
    parser.add_argument("--from-plugin", help=argparse.SUPPRESS)
    sub = parser.add_subparsers(dest="command", required=True)
    sync = sub.add_parser("sync", help="clone・fetch・未提出の載せ直し・読む位置の更新・残骸の片付け")
    sync.add_argument("--vault")
    sync.add_argument("--no-fetch", action="store_true", help="fetch しない(手元にある分で読む)")
    begin = sub.add_parser("begin", help="書き込み用の一時 worktree を作る")
    begin.add_argument("--vault")
    end = sub.add_parser("end", help="コミットを wiki/pending に入れて worktree を外す")
    end.add_argument("worktree")
    prepare = sub.add_parser("submit-prepare", help="提出用の worktree を作り、既定ブランチの最新に載せ直す")
    prepare.add_argument("--vault")
    done = sub.add_parser("submit-done", help="push の後に、載せ直した結果を wiki/pending に入れて worktree を外す")
    done.add_argument("worktree")
    discard = sub.add_parser("discard", help="人が承認した残骸の worktree を消す")
    discard.add_argument("worktree")
    for p in (sync, begin, end, prepare, done, discard):
        p.add_argument("--from-plugin", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    if not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        if not args.from_plugin:
            code = delegate(argv)
            if code is not None:
                return code
        handler = {"sync": cmd_sync, "begin": cmd_begin, "end": cmd_end, "submit-prepare": cmd_submit_prepare,
                   "submit-done": cmd_submit_done, "discard": cmd_discard}[args.command]
        print(json.dumps(handler(args), ensure_ascii=False, indent=2))
        return 0
    except VaultError as exc:
        print(json.dumps({"error": str(exc), **exc.extra}, ensure_ascii=False, indent=2))
        return 1
    except OSError as exc:  # Windows でファイルが掴まれているなど
        print(json.dumps({"error": f"ファイルを扱えない: {exc}"}, ensure_ascii=False, indent=2))
        return 1


if __name__ == "__main__":
    sys.exit(main())
