"""AI が渡す下書きを読む。置くファイルも、ここで決める。

YAML ではなく、1 行に 1 項目の生の文字で書く(引用符もエスケープも要らない)。

    ===== k3f9a1c2 draft あ
    ===== k3f9a1c2 evidence link-error
    title: bar.lib 無しでリンクした出力
    kind: command
    ---
    (本文)
    ===== k3f9a1c2 page common/build/sdk-link-lnk2019
    type: Trap
    title: ...
    ---
    **要点**: ...[^link-error]
    ===== k3f9a1c2 end

区切りの行は、毎回変わる合い言葉(ここでは k3f9a1c2)を持つ。根拠に写したログや文書の中に区切りに似た行があっても、
合い言葉までは一致しないので、本文のまま扱える。最後の end が無ければ、途中で切れている。
"""
from __future__ import annotations

import os
import re
import secrets
import time
from contextlib import suppress
from pathlib import Path

from .common import SLUG_RE, WikiError, home, in_claude_code, page_path, patiently

MARK_RE = re.compile(r"^={5}[ \t]+([a-z0-9]{8})[ \t]+draft[ \t]+(\S+)[ \t]*$")
# new_mark が出す形。見本の合い言葉はだれでも読めるので、わざとこの形から外してある
ISSUED_RE = re.compile(r"[0-9a-f]{8}")
SAMPLE_MARK = "k3f9a1c2"
ENCODING_CHECK = "あ"
GARBLED = "日本語が化けて届いた。PowerShell なら、コマンドの先頭に `$OutputEncoding = [Text.UTF8Encoding]::new($false);` を付けて渡し直す"
KEYS = {
    "evidence": ("title", "kind", "from", "url"),
    "page": ("base", "why", "type", "title", "description", "tags", "keywords", "confidence", "valid_days", "recheck_when", "different_from"),
    "verify": ("base", "evidence"),
    "move": ("base", "to"),
    "retire": ("base", "to", "to_base"),
    "seen": ("base",),
    "close": ("base", "why"),
    "reopen": ("base",),
    "question": ("base", "text"),
}
REQUIRED = {"evidence": ("title", "kind"), "page": (), "verify": ("base", "evidence"), "move": ("base", "to"), "retire": ("base", "to"), "seen": ("base",), "close": ("base", "why"), "reopen": ("base",), "question": ("base", "text")}
NEW_PAGE_REQUIRED = ("type", "title", "description", "confidence")
WITH_BODY = ("evidence", "page")
KIND_LIST = "|".join(KEYS)
# AI が下書きを置くフォルダ(ホームから)。スキルの allowed-tools は、ここにだけ、確認なしで書かせる
INBOX = ".llm-wiki/inbox"
# そこに置かせるファイルの名前(後ろの分は、ハーネスが、書いている途中で止まったときに残すもの)
PLACED_RE = re.compile(r"wiki-[0-9a-f]{8}\.txt(\.tmp\.[0-9a-f.]+)?")
# 渡されずに残った下書きを、消すまでの秒数
LEFT_SECONDS = 86400


def new_mark() -> str:
    """下書きの合い言葉。"""
    return secrets.token_hex(4)


def place_for(name: str) -> str:
    """下書きを置くファイル。標準入力で渡すハーネスでは空。name は、初めて渡すときは合い言葉、続きと直しは下書きの番号(not_passed で、渡し忘れが分かる)。

    Claude Code は、標準入力(ヒアドキュメント)の中身によっては(JSON やコードの、波かっこの中の引用符。全角の空白など)、許可してあるコマンドでも断る。ファイルを書くツールなら、写したまま渡せる。
    Copilot は、標準入力の JSON やコードを断らない。作業フォルダの外に書くと、確認が出る。
    """
    if not in_claude_code():
        return ""
    box = home() / INBOX
    try:
        # Windows では、親と同じ許可のままにする。絞ると、管理者として動かした回が作ったフォルダに、ふだんの回が入れない
        box.mkdir(mode=0o777 if os.name == "nt" else 0o700, parents=True, exist_ok=True)
        rows = list(box.iterdir())
    except OSError:
        return ""
    for left in rows:
        with suppress(OSError):  # ほかのセッションが、先に消すことがある
            # 人が置いたものは消さない(ほかの所から移したファイルは、置いた直後でも日付が古い)
            if PLACED_RE.fullmatch(left.name) and time.time() - left.stat().st_mtime > LEFT_SECONDS:
                left.unlink()
    return (box / f"wiki-{name}.txt").as_posix()


def stamp(file: Path) -> list[int]:
    """置いたファイルの印。書き直すと、同じ中身でも変わる。中身を読む前に取る(後に取ると、その間に書き直された、まだ読んでいないものの印になる)。"""
    now = file.stat()
    return [now.st_mtime_ns, now.st_size]


def not_passed(data: dict) -> str:
    """この下書き(data)の続きか直しが、置いたままで、まだ渡されていなければ、そのファイル。渡した後に残っているものと、要らなくなって空にしたものは、消す。"""
    file = home() / INBOX / f"wiki-{data['id']}.txt"
    try:
        now = stamp(file)
        if now not in data.get("passed", []) and decode(file.read_bytes()).strip():
            return file.as_posix()
    except (OSError, WikiError):  # 在るのに読めないなら、直しが入っているかもしれないので、無いことにしない
        return file.as_posix() if os.path.exists(file) else ""
    clear(file, now)
    return ""


def clear(file: Path, was: list[int]) -> None:
    """受け取った下書きを、置いた所から消す(根拠の写しを残さない。同じものを 2 回受け取ることも無くなる)。受け取ったとき(印が was)から書き直されたものと、INBOX の外に置かれたものは、消さない。"""
    def remove() -> None:
        if stamp(file) == was:  # やり直すたびに見る(ほかのプログラムが閉じるのを待つ間に、次の直しが書かれることがある)
            file.unlink()
    with suppress(OSError):
        if os.path.samefile(file.parent, home() / INBOX):
            patiently(remove)


class Section:
    """下書きの 1 区切り。body が None なら、項目だけを差し替える。"""

    def __init__(self, kind: str, name: str, head: dict[str, str] | None = None, body: str | None = None) -> None:
        self.kind = kind
        self.name = name
        self.head = head or {}
        self.body = body

    @property
    def key(self) -> tuple[str, str]:
        return self.kind, self.name

    def list(self, key: str) -> list[str]:
        return split_list(self.head.get(key, ""))

    def as_dict(self) -> dict:
        return {"kind": self.kind, "name": self.name, "head": self.head, "body": self.body}

    @classmethod
    def from_dict(cls, data: dict) -> "Section":
        return cls(data["kind"], data["name"], dict(data["head"]), data["body"])


class Parsed:
    def __init__(self) -> None:
        self.sections: list[Section] = []
        self.removed: list[tuple[str, str]] = []
        self.problems: list[str] = []
        self.more = False


def split_list(text: str) -> list[str]:
    """`a, b、c` を分ける。`[a, b]` と書かれていても読む。"""
    text = text.strip()
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1]
    return list(dict.fromkeys(p for p in (part.strip().strip("\"'").strip() for part in re.split(r"[,、，]", text)) if p))


def decode(data: bytes) -> str:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as e:
        raise WikiError("下書きを UTF-8 として読めない。文字コードを UTF-8 にして渡す", state="errors") from e
    return text.replace("\r\n", "\n").replace("\r", "\n")


def parse(text: str) -> Parsed:
    out = Parsed()
    lines = text.strip("\n").split("\n")
    m = MARK_RE.match(lines[0])
    if not m:
        # 区切りに似ていない 1 行目は、下書きでない別のファイルかもしれないので、中身を見せない
        got = f": {lines[0].strip()[:60]}" if lines[0].startswith("=") else ""
        out.problems.append(f"下書きの 1 行目は `===== <8 文字> draft {ENCODING_CHECK}` にする(8 文字は `guide ingest` が出す){got}")
        return out
    mark = m.group(1)
    if not ISSUED_RE.fullmatch(mark):  # 貼った文書の側が、同じ合い言葉の区切りを持てる
        out.problems.append(f"合い言葉 {mark} は、見本か、自分で作ったもの。`guide ingest` か `save` が出した合い言葉に、全部の区切りを替えて渡し直す")
        return out
    if m.group(2) != ENCODING_CHECK:
        out.problems.append(GARBLED)
        return out
    section_re = re.compile(rf"^={{5}}[ \t]+{mark}[ \t]+(?:(remove)[ \t]+)?({KIND_LIST})[ \t]+(\S.*?)[ \t]*$")
    end_re = re.compile(rf"^={{5}}[ \t]+{mark}[ \t]+(end|more)[ \t]*$")
    current: Section | None = None
    in_head, body, ended = False, [], ""

    def problem(number: int, message: str) -> None:
        out.problems.append(f"{number} 行目: {message}")

    def close() -> None:
        if current is not None and not in_head and current.kind in WITH_BODY:
            current.body = "\n".join(body).strip("\n")
            if not current.body.strip():
                out.problems.append(f"{current.kind} {current.name}: 本文が空")

    for number, line in enumerate(lines[1:], 2):
        if ended:
            if line.strip():
                problem(number, "end の後ろに文字がある")
                break
            continue
        m, e = section_re.match(line), end_re.match(line)
        if m or e:
            close()
            current, body, in_head = None, [], False
            if e:
                ended = e.group(1)
                continue
            remove, kind, name = m.groups()
            name = name if kind == "evidence" else page_path(name)
            if remove:
                out.removed.append((kind, name))
                continue
            if kind == "evidence" and not SLUG_RE.match(name):
                problem(number, f"根拠の名前「{name}」に使えるのは、英小文字・数字・ハイフンだけ")
            current, in_head = Section(kind, name), True
            if current.key in {s.key for s in out.sections}:
                problem(number, f"{kind} {m.group(3)} が 2 回ある")
            out.sections.append(current)
        elif line.startswith("=") and mark in line:
            problem(number, f"区切りの行を読めない(`===== {mark} page common/build/foo` の形で書く): {line.strip()[:80]}")
        elif current is None:
            if line.strip():
                problem(number, f"区切りの行の前に文字がある: {line.strip()[:60]}")
        elif not in_head:
            body.append(line)
        elif line.strip() == "---":
            if current.kind in WITH_BODY:
                in_head = False
            else:
                problem(number, f"{current.kind} に本文は書けない")
        elif line.strip():
            key, colon, value = line.partition(":")
            key = key.strip()
            if not colon or not re.match(r"^[a-z_]+$", key):
                problem(number, f"「項目: 値」の形でない(本文の前には `---` だけの行を置く): {line.strip()[:60]}")
            elif key not in KEYS[current.kind]:
                problem(number, f"{current.kind} に {key} という項目は無い(使えるのは {', '.join(KEYS[current.kind])})")
            elif key in current.head:
                problem(number, f"{key} が 2 回ある。複数あるときは、1 行にカンマで並べる")
            else:
                current.head[key] = value.strip()
    if not ended:
        close()
        out.problems.append(f"最後の `===== {mark} end` が無い。下書きが途中で切れて届いた")
    elif not out.sections and not out.removed:
        out.problems.append("下書きに区切りが 1 つも無い")
    out.more = ended == "more"
    return out


def merge(old: list[Section], new: Parsed) -> list[Section]:
    """送り直した区切りだけを置き換える。page と evidence は、前の分か新しい分に本文が無ければ、書いてある項目だけを差し替える。"""
    replaced = {s.key: s for s in new.sections}
    out = []
    for section in old:
        fresh = replaced.pop(section.key, None)
        if section.key in new.removed:  # 取り消してから渡し直したなら、前の分は使わない
            out += [fresh] if fresh else []
        elif fresh is None:
            out.append(section)
        elif section.kind in WITH_BODY and None in (section.body, fresh.body):
            out.append(Section(section.kind, section.name, {**section.head, **fresh.head}, section.body if fresh.body is None else fresh.body))
        else:
            out.append(fresh)
    return out + list(replaced.values())


def missing(section: Section) -> list[str]:
    """足りない項目(全部がそろってから確かめる)。"""
    where = f"{section.kind} {section.name}"
    out = [f"{where}: {key} が無い" for key in REQUIRED[section.kind] if not section.head.get(key)]
    if section.kind == "evidence" and section.body is None:
        out.append(f"{where}: 本文が無い(項目の後に `---` だけの行を置き、その次から書く)")
    return out
