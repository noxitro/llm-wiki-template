"""frontmatter(YAML の部分集合)の読み書き。

読めるのは次の形だけ。どれも YAML 1.2 としてそのまま読めるもので、外れる形は YamlError にする。

    キー: 値
    キー: [a, b]
    キー: { k: v }
    キー:            キー:
      - 値             k: v
      - { k: v }
      - k: v
        k2: v

書くときは、変えていないキーを元の文字のまま残し、変えた文字列は JSON の二重引用符で書く。
"""
from __future__ import annotations

import json
import re
from contextlib import suppress
from typing import Any

FENCE = "---"
# YAML 1.2 で、引用符なしの値の先頭に置けない文字
_BAD_START = set(",[]{}#&*!|>'\"%@`")
_INT_RE = re.compile(r"^[-+]?[0-9]+$")
_FLOAT_RE = re.compile(r"^[-+]?(\.[0-9]+|[0-9]+(\.[0-9]*)?)([eE][-+]?[0-9]+)?$")
_NULLS = {"", "~", "null", "Null", "NULL"}
_TRUES = {"true", "True", "TRUE"}
_FALSES = {"false", "False", "FALSE"}
# 引用符なしで書くキー。読むときは、YAML で書けるもの(日本語や、空白の入ったもの)を、どれも受け入れる
_KEY_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$")
# JSON では素のまま書けるが、YAML では改行や使えない文字として扱われるもの
_YAML_UNSAFE = re.compile(r"[\x7f-\x9f\u2028\u2029\ufeff\ufffe\uffff]")
# これより大きい・深いものは、壊れているとみなす
MAX_HEAD = 32 * 1024
MAX_DEPTH = 8


class YamlError(ValueError):
    pass


class Plain(str):
    """引用符なしで書かれていた文字列。書き戻すときに元の書き方を保つ。"""


def quote(text: str) -> str:
    """文字列を、JSON としても YAML 1.2 としても同じに読める二重引用符で書く。"""
    out = json.dumps(str(text), ensure_ascii=False)
    return _YAML_UNSAFE.sub(lambda m: f"\\u{ord(m.group()):04x}", out)


def _resolve(raw: str) -> Any:
    """引用符なしの値を、YAML 1.2 の core schema で読む。"""
    if raw in _NULLS:
        return None
    if raw in _TRUES:
        return True
    if raw in _FALSES:
        return False
    if _INT_RE.match(raw) or _FLOAT_RE.match(raw):
        if len(raw) > 30:
            raise YamlError("数が大きすぎる")
        value = int(raw) if _INT_RE.match(raw) else float(raw)
        if value in (float("inf"), float("-inf")):
            raise YamlError("数が大きすぎる")
        return value
    return Plain(raw)


def _check_plain(raw: str, flow: bool) -> None:
    if not raw:
        return
    if raw[0] in _BAD_START:
        raise YamlError(f"引用符なしの値を {raw[0]} で始められない: {raw}")
    if raw[0] in "-?:" and (len(raw) == 1 or raw[1] in " \t"):
        raise YamlError(f"引用符なしの値として読めない: {raw}")
    if re.search(r":(\s|$)", raw):
        raise YamlError(f"引用符なしの値の中に「: 」がある: {raw}")
    if re.search(r"\s#", raw):
        raise YamlError(f"引用符なしの値の中に「 #」がある: {raw}")
    if flow and re.search(r"[,\[\]{}]", raw):
        raise YamlError(f"[ ] や {{ }} の中の、引用符なしの値に使えない文字がある: {raw}")
    if "\t" in raw or any(ord(c) < 0x20 for c in raw):
        raise YamlError("引用符なしの値に制御文字がある")


class _Flow:
    """1 行の値を読む。"""

    def __init__(self, text: str) -> None:
        self.text = text
        self.pos = 0
        self.depth = 0

    def skip(self) -> None:
        while self.pos < len(self.text) and self.text[self.pos] in " \t":
            self.pos += 1

    def peek(self) -> str:
        return self.text[self.pos] if self.pos < len(self.text) else ""

    def quoted(self) -> str:
        mark = self.text[self.pos]
        start = self.pos
        self.pos += 1
        while self.pos < len(self.text):
            ch = self.text[self.pos]
            if mark == '"' and ch == "\\":
                self.pos += 2
                continue
            if ch == mark:
                if mark == "'" and self.text[self.pos + 1:self.pos + 2] == "'":
                    self.pos += 2
                    continue
                self.pos += 1
                raw = self.text[start:self.pos]
                if mark == "'":
                    return raw[1:-1].replace("''", "'")
                try:
                    value = json.loads(_yaml_to_json_escapes(raw))
                    value.encode("utf-8")  # 片割れの符号(\ud83d だけ)は、文字として扱えない
                    return value
                except (ValueError, OverflowError) as e:
                    raise YamlError(f"二重引用符の中を読めない: {raw[:80]}") from e
            self.pos += 1
        raise YamlError("引用符が閉じていない")

    def value(self, stop: str) -> Any:
        self.skip()
        ch = self.peek()
        if ch in ("'", '"') and ch:
            return self.quoted()
        if ch in ("[", "{") and ch:
            self.depth += 1
            if self.depth > MAX_DEPTH:
                raise YamlError("入れ子が深すぎる")
            value = self.sequence() if ch == "[" else self.mapping()
            self.depth -= 1
            return value
        start = self.pos
        while self.pos < len(self.text) and self.text[self.pos] not in stop:
            self.pos += 1
        raw = self.text[start:self.pos].strip()
        _check_plain(raw, flow=True)
        return _resolve(raw)

    def sequence(self) -> list:
        self.pos += 1
        items: list = []
        while True:
            self.skip()
            if self.peek() == "]":
                self.pos += 1
                return items
            items.append(self.value(",]"))
            self.skip()
            if self.peek() == ",":
                self.pos += 1
            elif self.peek() != "]":
                raise YamlError(f"[ ] の中を読めない: {self.text}")

    def mapping(self) -> dict:
        self.pos += 1
        obj: dict = {}
        while True:
            self.skip()
            if self.peek() == "}":
                self.pos += 1
                return obj
            if self.peek() in ("'", '"') and self.peek():
                key = self.quoted()
                self.skip()
            else:
                start = self.pos
                while self.pos < len(self.text) and self.text[self.pos] not in ":,{}[]":
                    self.pos += 1
                key = self.text[start:self.pos].strip()
            if not key or self.peek() != ":" or self.text[self.pos + 1:self.pos + 2] not in (" ", "\t", ""):
                raise YamlError(f"{{ }} の中に「キー: 値」でない項目がある: {self.text}")
            self.pos += 1
            if key in obj:
                raise YamlError(f"キー {key} が 2 回ある")
            obj[key] = self.value(",}")
            self.skip()
            if self.peek() == ",":
                self.pos += 1
            elif self.peek() != "}":
                raise YamlError(f"{{ }} の中を読めない: {self.text}")

    def end(self) -> None:
        rest = self.text[self.pos:]
        if rest.strip() and not re.match(r"^\s+#", rest):
            raise YamlError(f"値の後ろに余分な文字がある: {self.text}")


_ESCAPES = {"0": "\\u0000", "a": "\\u0007", "v": "\\u000b", "e": "\\u001b", " ": " ", "N": "\\u0085", "_": "\\u00a0", "L": "\\u2028", "P": "\\u2029"}


def _yaml_to_json_escapes(raw: str) -> str:
    """YAML にだけあるエスケープ(\\x41・\\e など)を JSON の書き方に直す。ほかは json に読ませる。"""
    def repl(m: re.Match) -> str:
        code = m.group(1)
        if code[0] == "x" and len(code) == 3:
            return f"\\u00{code[1:]}"
        if code[0] == "U" and len(code) == 9:
            return json.dumps(chr(int(code[1:], 16)))[1:-1]
        return _ESCAPES.get(code, m.group(0))
    return re.sub(r"\\(x[0-9A-Fa-f]{2}|U[0-9A-Fa-f]{8}|.)", repl, raw)


def _scalar_or_flow(text: str) -> Any:
    """`キー:` の後ろの 1 行を読む。"""
    text = text.strip()
    if text[:1] in ("'", '"', "[", "{"):
        flow = _Flow(text)
        value = flow.value("")
        flow.end()
        return value
    comment = re.search(r"(^|\s)#", text)
    if comment:
        text = text[:comment.start()].rstrip()
    _check_plain(text, flow=False)
    return _resolve(text)


def _split_key(line: str) -> tuple[str, str]:
    if line[:1] in "'\"" and line[:1]:
        flow = _Flow(line)
        key = flow.quoted()
        rest = line[flow.pos:]
        if re.match(r"^\s*:(\s|$)", rest):
            return key, rest.split(":", 1)[1].strip()
    elif m := re.search(r":(?=\s|$)", line):
        key = line[:m.start()].strip()
        with suppress(YamlError):
            _check_plain(key, flow=False)
            if key:
                return key, line[m.end():].strip()
    raise YamlError(f"「キー: 値」の形でない行: {line.strip()}")


def _is_pair(text: str) -> bool:
    """一覧の `- ` の後ろが、`キー: 値` で始まるか。"""
    if text[:1] in ("[", "{"):
        return False
    try:
        return bool(_split_key(text))
    except YamlError:
        return False


def _blank(line: str) -> bool:
    return not line.strip() or line.lstrip().startswith("#")


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _parse_block(lines: list[str], depth: int = 0) -> Any:
    """`キー:` の下に字下げした塊(一覧か、キーと値)を読む。"""
    rows = [ln for ln in lines if not _blank(ln)]
    if not rows:
        return None
    if any("\t" in ln[:len(ln) - len(ln.lstrip())] for ln in rows):
        raise YamlError("字下げにタブを使えない")
    if depth > MAX_DEPTH:
        raise YamlError("入れ子が深すぎる")
    base = _indent(rows[0])
    if rows[0].lstrip().startswith("- ") or rows[0].strip() == "-":
        items: list = []
        i = 0
        while i < len(rows):
            if _indent(rows[i]) != base or not rows[i].lstrip().startswith("-"):
                raise YamlError(f"一覧の字下げがそろっていない: {rows[i].strip()}")
            first = rows[i].strip()[1:].strip()
            j = i + 1
            while j < len(rows) and _indent(rows[j]) > base:
                j += 1
            rest = rows[i + 1:j]
            if rest or _is_pair(first):
                # `- k: v` の続き。最初の行を、続きと同じ字下げにそろえて読む
                inner = _indent(rest[0]) if rest else base + 2
                items.append(_parse_mapping([" " * inner + first, *rest] if first else rest, depth + 1))
            else:
                items.append(_scalar_or_flow(first))
            i = j
        return items
    return _parse_mapping(rows, depth)


def _parse_mapping(rows: list[str], depth: int) -> dict:
    base = _indent(rows[0])
    obj: dict = {}
    i = 0
    while i < len(rows):
        if _indent(rows[i]) != base:
            raise YamlError(f"字下げがそろっていない: {rows[i].strip()}")
        key, rest = _split_key(rows[i].strip())
        if key in obj:
            raise YamlError(f"キー {key} が 2 回ある")
        j = i + 1
        while j < len(rows) and (_indent(rows[j]) > base or (not rest and _indent(rows[j]) == base and rows[j].lstrip().startswith("- "))):
            j += 1
        if rest and j > i + 1:
            raise YamlError(f"値の続きの行を読めない: {rows[i + 1].strip()}")
        obj[key] = _scalar_or_flow(rest) if rest else _parse_block(rows[i + 1:j], depth + 1)
        i = j
    return obj


def split(text: str) -> tuple[str | None, str]:
    """(frontmatter の中身, 本文)。frontmatter が無ければ (None, 全文)。"""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    if lines[0] != FENCE:
        return None, text
    for i in range(1, len(lines)):
        if lines[i] == FENCE:
            return "\n".join(lines[1:i]), "\n".join(lines[i + 1:])
    raise YamlError("frontmatter の終わりの --- が無い")


def parse_blocks(head: str) -> list[tuple[str, str, Any]]:
    """最上位のキーごとに (キー, 元の文字, 値)。"""
    lines = head.split("\n")
    out: list[tuple[str, str, Any]] = []
    seen: set[str] = set()
    i = 0
    while i < len(lines):
        if _blank(lines[i]):
            i += 1
            continue
        if lines[i][0] in " \t":
            raise YamlError(f"字下げがそろっていない: {lines[i].strip()}")
        key, rest = _split_key(lines[i].rstrip())
        if key in seen:
            raise YamlError(f"キー {key} が 2 回ある")
        seen.add(key)
        j = i + 1
        while j < len(lines) and (not lines[j].strip() or lines[j][0] in " \t#" or (not rest and lines[j].startswith("- "))):
            j += 1
        end = j
        while end > i + 1 and _blank(lines[end - 1]):
            end -= 1
        body = lines[i + 1:end]
        rest_value = rest.strip()
        if rest_value.startswith("#"):
            rest_value = ""
        if rest_value and any(not _blank(ln) for ln in body):
            raise YamlError(f"値の続きの行を読めない(1 行で書く): {key}")
        value = _scalar_or_flow(rest_value) if rest_value else _parse_block(body)
        out.append((key, "\n".join(lines[i:end]).rstrip(), value))
        i = j
    return out


def dump_flow(value: Any) -> str:
    """値を 1 行で書く。"""
    # 読んだままの引用符なしの値でも、区切りの文字を含むものは、1 行の中にそのままでは置けない
    if isinstance(value, Plain) and not re.search(r"[,\[\]{}]", value):
        return str(value)
    if isinstance(value, str):
        return quote(value)
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return json.dumps(value)
    if isinstance(value, dict):
        return "{ " + ", ".join(f"{_dump_key(k)}: {dump_flow(v)}" for k, v in value.items()) + " }" if value else "{}"
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(dump_flow(v) for v in value) + "]"
    raise TypeError(f"frontmatter に書けない値: {type(value)}")


def _dump_key(key: str) -> str:
    return key if _KEY_RE.match(key) and not isinstance(_resolve(key), (int, float, bool, type(None))) else quote(key)


def dump_entry(key: str, value: Any) -> str:
    """最上位の 1 項目を書く。{ } の並ぶ一覧だけは、差分が小さくなるように 1 行に 1 件で書く。"""
    if isinstance(value, list) and value and all(isinstance(v, dict) for v in value):
        return "\n".join([f"{_dump_key(key)}:", *(f"  - {dump_flow(v)}" for v in value)])
    return f"{_dump_key(key)}: {dump_flow(value)}"


class Doc:
    """1 つの Markdown のファイル。"""

    def __init__(self, fields: dict[str, Any] | None = None, body: str = "", raw: dict[str, str] | None = None) -> None:
        self.fields: dict[str, Any] = dict(fields or {})
        self.raw: dict[str, str] = dict(raw or {})
        self.body = body

    @classmethod
    def parse(cls, text: str) -> "Doc":
        head, body = split(text.lstrip("\ufeff"))
        if head is None:
            raise YamlError("frontmatter が無い")
        if len(head.encode("utf-8", "replace")) > MAX_HEAD:
            raise YamlError("frontmatter が大きすぎる")
        blocks = parse_blocks(head)
        return cls({k: v for k, _, v in blocks}, body.lstrip("\n"), {k: raw for k, raw, _ in blocks})

    def get(self, key: str, default: Any = None) -> Any:
        return self.fields.get(key, default)

    def set(self, key: str, value: Any) -> None:
        """値を変える。None なら消す。同じ値なら、元の書き方のまま残す。"""
        if value is None:
            self.fields.pop(key, None)
            self.raw.pop(key, None)
            return
        old = self.fields.get(key)
        if key in self.fields and old == value and isinstance(old, bool) == isinstance(value, bool):
            return
        self.fields[key] = value
        self.raw.pop(key, None)

    def render(self, order: tuple[str, ...] = ()) -> str:
        """order に挙げたキーを先に、残りは元の順で書く。"""
        keys = [k for k in order if k in self.fields] + [k for k in self.fields if k not in order]
        head = "\n".join(self.raw.get(k) or dump_entry(k, self.fields[k]) for k in keys)
        return f"{FENCE}\n{head}\n{FENCE}\n{self.body.strip(chr(10))}\n"


# ---------------------------------------------------------------------------
# 値の読み方(§11.2: 1 件だけの書き方と、思わぬ形を受け入れる)
# ---------------------------------------------------------------------------

def text_of(value: Any) -> str:
    """文字列なら前後の空白を落として返す。文字列でなければ空。"""
    return str(value).strip() if isinstance(value, str) else ""


def list_of(value: Any) -> list:
    """一覧の項目を読む。空は無いのと同じ。1 件だけ書かれていたら 1 件の一覧とみなす。"""
    if value is None or value == "" or value == [] or value == {}:
        return []
    return list(value) if isinstance(value, list) else [value]


def strings_of(value: Any) -> list[str]:
    return [str(v).strip() for v in list_of(value) if isinstance(v, (str, int, float)) and not isinstance(v, bool) and str(v).strip()]


def dicts_of(value: Any) -> list[dict]:
    return [v for v in list_of(value) if isinstance(v, dict)]
