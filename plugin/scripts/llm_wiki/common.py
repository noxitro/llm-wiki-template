"""どの部品からも使う、定数・設定・時刻・小さな道具。"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
# Windows で、窓の無い所(閲覧のサーバーなど)からプログラムを呼ぶたびに、黒い窓が開くのを防ぐ
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
RULES_DIR = PLUGIN_ROOT / "rules"
CONFIG_FILE = PLUGIN_ROOT / "wiki.config.json"
PAGE_REPO_DIR = PLUGIN_ROOT / "page-repo"

# ページのリポジトリの中の場所。wiki/ が OKF のバンドルのルート
BUNDLE = "wiki"
RAW = "raw"
COMMON = "common"
INDEX = "index.md"
HOME_PAGE = f"{BUNDLE}/{INDEX}"
# `rules` ブランチに置く、その wiki だけの決まり(custom.py)。確定の条件と、方針のフォルダ
WIKI_CONFIG = "wiki.config.json"
POLICY_DIR = "rules"
RESERVED = ("index.md", "log.md")

EVIDENCE_TYPE = "Evidence"
EVIDENCE_KINDS = ("command", "file", "doc")
STATUSES = ("draft", "stable", "deprecated")
CONFIDENCES = ("◎", "○")

# この wiki が足しているキー(OKF §4.1 の「独自のキーは x-<作り手>-<名前>」)
X = "x-llm-wiki-"
X_USER = X + "user"
X_WITH = X + "with"
X_READ = X + "read"
X_EVIDENCE = X + "evidence"
X_CREATED = X + "created"
X_CONFIDENCE = X + "confidence"
X_KEYWORDS = X + "keywords"
X_VALID_DAYS = X + "valid-days"
X_SEEN = X + "seen"
X_SEEN_BY_PERSON = X + "seen-by-person"
X_UNUSED = X + "unused"
X_KIND = X + "kind"
X_FROM = X + "from"
X_RECHECK_WHEN = X + "recheck-when"
X_SESSION = X + "session"
X_AUTO = X + "auto"
X_CLOSED = X + "closed"
X_QUESTION = X + "question"

# これより大きいページは、中身を読まない(点検と検索が 1 件のために止まらないように)
MAX_PAGE_BYTES = 64 * 1024
MAX_LINE = 4000
# 時計のずれとして許す、未来の日時
CLOCK_SKEW = timedelta(hours=1)

# 終わりは \Z で見る($ は、最後の改行の前でも当たる)
SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*\Z")
ACTOR_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._:-]*\Z")
USER_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9_-]{0,98}[A-Za-z0-9_])?\Z")
# Windows で作れないファイル名
WINDOWS_RESERVED = {"con", "prn", "aux", "nul", *(f"{n}{i}" for n in ("com", "lpt") for i in range(1, 10))}


class WikiError(Exception):
    """人か AI に、そのまま見せてよい失敗。"""

    def __init__(self, message: str, state: str = "error") -> None:
        super().__init__(message)
        self.state = state


@contextmanager
def plain_failures() -> Iterator[None]:
    """空き容量やメモリの不足など、この PC の側の失敗を、次にすることと一緒に伝える。"""
    try:
        yield
    except OSError as e:
        raise WikiError(f"この PC の側で失敗した({type(e).__name__}: {one_line(e.strerror or '')})。空き容量・メモリ・ファイルの権限を確かめて、もう一度動かす。"
                        "書いている途中だったなら、`status` で番号を見て、`save --id <番号>` から続ける") from e


# ---------------------------------------------------------------------------
# 設定
# ---------------------------------------------------------------------------

# 数の設定と、いちばん小さい値
_LEAST = {"min_verifications": 1, "valid_days": 1, "max_pages_per_save": 1, "max_page_lines": 1, "max_contradictions": 0, "max_evidence_chars": 1, "max_name_length": 1, "max_tags": 1,
          "max_keywords": 0, "search_results": 1, "search_other_scopes": 0, "max_reviews": 1, "candidate_days": 1, "push_attempts": 1, "fetch_interval_seconds": 0, "maintain_items": 1, "maintain_samples": 0,
          "maintain_recheck_days": 0}


# 確かめた記録を、だれの分から数えるか。other は書いた人とは別の人だけ、self は書いた人も(書いたときとは別の作業で確かめたときだけ)
CONFIRM_BY = ("other", "self")
_TYPE_RE = re.compile(r"[A-Z][A-Za-z0-9]{0,39}\Z")
TYPE_ABOUT_MAX, HEADING_MAX, HEADINGS_MAX = 200, 40, 10


def _type_problem(name: object, value: object) -> bool:
    """ページの種類が、名前・説明・必ず書く見出しの形になっていないか。説明と見出しは決まりの本文に並ぶので、短い 1 行に限る。"""
    if not isinstance(name, str) or not _TYPE_RE.match(name) or not isinstance(value, dict) or value.keys() != {"about", "headings"}:
        return True
    heads = value["headings"]
    short_lines = isinstance(heads, list) and all(isinstance(h, str) and 0 < len(h) <= HEADING_MAX and h.isprintable() and h == h.strip() and not re.search(r"[#`*\[\]]", h) for h in heads)
    about = value["about"]
    return not short_lines or len(heads) > HEADINGS_MAX or len(set(heads)) != len(heads) or not (isinstance(about, str) and 0 < len(about) <= TYPE_ABOUT_MAX and about.isprintable())


def config_problems(config: dict) -> list[str]:
    """設定の、使えない値。"""
    wrong = [f"`{key}` は {least} 以上の整数" for key, least in _LEAST.items() if type(config.get(key)) is not int or config[key] < least]
    near, types = config.get("similar_threshold"), config.get("types")
    if type(near) not in (int, float) or not 0 <= near <= 1:
        wrong.append("`similar_threshold` は 0〜1 の数")
    if config.get("confirm_by") not in CONFIRM_BY:
        wrong.append(f"`confirm_by` は {' か '.join(CONFIRM_BY)}")
    if not isinstance(types, dict) or not types or any(_type_problem(k, v) for k, v in types.items()):
        wrong.append(f"`types` は、種類の名前(英大文字で始まる英数字)と、説明 `about`({TYPE_ABOUT_MAX} 文字まで)・必ず書く見出し `headings`(1 つ {HEADING_MAX} 文字、{HEADINGS_MAX} 個まで)の組")
    return wrong


def load_config() -> dict:
    """プラグインの設定(上限・日数・type の一覧)。使えない値は、使う所で落ちる前に、どれのことかを伝える。"""
    config = read_json(CONFIG_FILE)
    config = config if isinstance(config, dict) else {}
    wrong = config_problems(config)
    if wrong:
        raise WikiError(f"プラグインの設定({CONFIG_FILE.name})に、使えない値がある: {'、'.join(wrong)}。人に伝える")
    return config


def _mark(*names: str) -> str:
    """セッションの番号(環境変数)から作る印。番号そのものは残さない。番号の無いハーネスでは空。"""
    number = next((v for k in names if (v := os.environ.get(k))), "")
    return hashlib.sha256(number.encode("utf-8", "replace")).hexdigest()[:8] if number else ""


def agent_mark() -> str:
    """いま動いている AI を見分ける印。下書きの続きを、同じ AI がしているかを見る。"""
    return _mark("CLAUDE_CODE_SESSION_ID", "COPILOT_AGENT_SESSION_ID")


def work_mark() -> str:
    """いまの作業(会話)を見分ける印。ページに残し、書いたときとは別の作業で確かめたかを見る。

    Copilot の番号は、同じ会話の中でも、サブエージェントごとに違う。使うと、書いた直後の確かめ直しが別の作業に見えるので、分からないことにする。
    """
    return _mark("CLAUDE_CODE_SESSION_ID")


def in_claude_code() -> bool:
    """Claude Code のツールから動いているか。Claude Code の中で Copilot を動かすと、両方の番号が見えるので、そのときは Copilot とみなす。"""
    return bool(os.environ.get("CLAUDE_CODE_SESSION_ID")) and not os.environ.get("COPILOT_AGENT_SESSION_ID")


def unattended() -> bool:
    """人が見ていない実行だと、環境から分かるか。分からない道具では False(AI の申告 `save --unattended` で補う)。

    Claude Code の `-p` は ATTENDED を 0 に、GitHub Actions は CI を true にする。人がいる Claude Code では ATTENDED が 1 になるので、そのときは、CI という環境変数があっても、人がいるとみなす。ATTENDED は公式の一覧に載っていないので、無いときは決めつけない。
    """
    told = os.environ.get("CLAUDE_CODE_SESSION_ATTENDED")
    return told == "0" or told != "1" and os.environ.get("CI", "").lower() in ("true", "1")


def plugin_version() -> str:
    """このプラグインの版。読めなければ空(書くのも、画面を出すのも止めない)。"""
    try:
        data = read_json(PLUGIN_ROOT / "plugin.json")
    except WikiError:
        data = None
    return str(data.get("version") or "") if isinstance(data, dict) else ""


# 残しておくフォルダの許可。Windows では、親(利用者のフォルダの中)と同じにする。絞ると、許可が付くのは、利用者の名前でなく持ち主になる。管理者として動かした回が作ると、持ち主は管理者のグループなので、ふだんの回が入れない
PRIVATE = 0o777 if os.name == "nt" else 0o700


def home() -> Path:
    override = os.environ.get("LLM_WIKI_HOME")
    return Path(override) if override else Path(os.path.expanduser("~"))


def is_home(folder: Path) -> bool:
    """人ごとの設定がある、ホームのフォルダか。LLM_WIKI_HOME で置き場所を替えていても、本物のホームも含める(試しているときに、本物の設定を、プロジェクトの設定として読み書きしないように)。"""
    for place in (home(), Path(os.path.expanduser("~"))):
        try:
            if os.path.samefile(folder, place):
                return True
        except OSError:  # どちらかが、まだ無いか、見られない
            if folder.resolve() == place.resolve():
                return True
    return False


def read_json(path: Path) -> Any:
    """無ければ None。読めなければ WikiError。"""
    for left in range(24, -1, -1):
        try:
            return json.loads(path.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError, RecursionError) as e:  # RecursionError は、深すぎる入れ子
            if not isinstance(e, PermissionError) or not left:
                raise WikiError(f"{path} を読めない: {e}") from e
            time.sleep(0.02)  # Windows では、ほかのプロセスが置き換えている一瞬だけ、読めない
    raise AssertionError


def patiently(action: Callable[[], Any]) -> None:
    """Windows では、ほかのプロセスが開いている間、置き換えも削除もできない。少し待ってやり直す。"""
    for attempt in range(40):
        try:
            action()
            return
        except PermissionError:
            if attempt == 39:
                raise
            time.sleep(0.02 if attempt < 10 else 0.2)


def remove_file(path: Path) -> None:
    patiently(lambda: path.unlink(missing_ok=True))


def write_text(path: Path, text: str) -> None:
    """別名に書いてから置き換える。途中で落ちても、半分だけのファイルが残らない。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())  # 置き換えた直後に電源が落ちると、空のファイルが残ることがある。まだ出していない書き込みは、ここにしか無い
        patiently(lambda: os.replace(tmp, path))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def write_json(path: Path, data: Any) -> None:
    """日本語も `\\u3042` の形で書く(消すファイルの名前など、UTF-8 にできない文字があっても残せる)。"""
    write_text(path, json.dumps(data, indent=2) + "\n")


# ---------------------------------------------------------------------------
# 時刻
# ---------------------------------------------------------------------------

def now() -> datetime:
    override = os.environ.get("LLM_WIKI_NOW")
    if override:
        parsed = parse_time(override)
        if parsed:
            return parsed
    return datetime.now(timezone.utc).replace(microsecond=0)


def format_time(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


_TIME_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})[Tt](\d{2}:\d{2}:\d{2})(\.\d+)?([Zz]|[+-]\d{2}:\d{2})$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def parse_time(value: Any, date_ok: bool = True) -> datetime | None:
    """RFC 3339 の日時。日付だけの値は、UTC の 0 時と読む(OKF §5)。時差が無い・秒が無いものは読めないとみなす。

    date_ok を False にするのは、この wiki が書く形(時刻まで要る)かを点検するときだけ。
    """
    if not isinstance(value, str):
        return None
    text = value.strip()
    try:
        if date_ok and _DATE_RE.match(text):
            return datetime.fromisoformat(text).replace(tzinfo=timezone.utc)
        m = _TIME_RE.match(text)
        if not m:
            return None
        offset = "+00:00" if m.group(4) in "Zz" else m.group(4)
        fraction = (m.group(3) or "")[:7]
        fraction = fraction.ljust(7, "0") if fraction else ""
        return datetime.fromisoformat(f"{m.group(1)}T{m.group(2)}{fraction}{offset}").astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return None


def days(count: float) -> timedelta:
    return timedelta(days=count)


# ---------------------------------------------------------------------------
# ページのパス
# ---------------------------------------------------------------------------

_MSYS_RE = re.compile(r"^[A-Za-z]:/(?:[^:*?\"<>|]*/)?(?:Git|msys64|usr)/(?=.)")


def unmangle(text: str) -> str:
    """Git Bash が `/raw/…` や `/MD` を `C:/Program Files/Git/raw/…` に変えて渡した引数を、元に戻す。"""
    return _MSYS_RE.sub("/", text) if os.environ.get("MSYSTEM") else text


def page_path(name: str) -> str:
    """`common/build/foo`・`/common/build/foo.md`・`wiki/common/build/foo.md` を、リポジトリのパスにそろえる。"""
    text = unmangle(name.strip()).replace("\\", "/").lstrip("/")
    if text.startswith(BUNDLE + "/"):
        text = text[len(BUNDLE) + 1:]
    if text.endswith(".md"):
        text = text[:-3]
    return f"{BUNDLE}/{text}.md"


def short(path: str) -> str:
    """リポジトリのパスを、見せるときの短い名前にする(`common/build/foo`)。"""
    text = path[len(BUNDLE) + 1:] if path.startswith(BUNDLE + "/") else path
    return text[:-3] if text.endswith(".md") else text


def one_line(text: str) -> str:
    """ページから来た文字を、囲みの外に出すときの形。改行や見えない文字で、別の行や見出しに化けないようにする。"""
    return " ".join("".join(c if c.isprintable() else " " for c in text).split())


def visible(path: str) -> str:
    """表示できない文字を、`\\n` や `\\u200b` の形で見せたパス。"""
    return "".join(c if c.isprintable() else c.encode("unicode_escape", "surrogatepass").decode("ascii") for c in path)


NOT_READ = "中身を取り寄せられなかった"


def some_of(paths: Iterable[str]) -> str:
    """ファイルの名前を並べる。多ければ、初めの 5 つと、残りの数。"""
    shown = [visible(short(p)) for p in paths]
    return "、".join(shown[:5]) + (f" ほか {len(shown) - 5} 件" if len(shown) > 5 else "")


# 画面を書き換える制御文字(タブと改行は除く)、文字の向きを変える文字、目に見えない tag 文字。人に見える文章と、AI が読む文章を食い違わせる。
# 絵文字や人名の漢字に使う、ほかの見えない文字(U+200D・U+FE0F・U+E0100〜)は、ここに入れない
HIDDEN_RE = re.compile("(?![\t\n])[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069\U000e0000-\U000e007f]")


def reveal(text: str) -> str:
    """HIDDEN_RE の文字を、`\\x1b` の形で見せる。"""
    return HIDDEN_RE.sub(lambda m: visible(m.group()), text)


def one_plain_line(text: str) -> bool:
    """欄に打たれた 1 行として扱えるか(全角の空白は通す)。"""
    return not HIDDEN_RE.search(text) and not re.search("[\t\n\u2028\u2029]", text)


def resource_of(path: str) -> str:
    """リポジトリのパスを、バンドルのルートからのパスにする(`/common/build/foo.md`)。"""
    return path[len(BUNDLE):]


def path_of_resource(resource: str) -> str:
    return BUNDLE + resource


def is_evidence(path: str) -> bool:
    return path.startswith(f"{BUNDLE}/{RAW}/")


def scope_of(path: str) -> str:
    parts = path.split("/")
    return parts[1] if len(parts) > 2 else ""


def name_problem(name: str, max_length: int) -> str | None:
    """フォルダかファイルの名前(拡張子なし)の、だめな所。"""
    if not SLUG_RE.match(name):
        return f"名前「{name}」に使えるのは、英小文字・数字・ハイフンだけ"
    if name in WINDOWS_RESERVED:
        return f"名前「{name}」は Windows で作れない"
    if len(name) > max_length:
        return f"名前「{name}」が長すぎる({max_length} 文字まで)"
    return None
