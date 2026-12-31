"""ページの中身の扱い: 状態の決め方、本文の整形、脚注、リンク。"""
from __future__ import annotations

import posixpath
import re
from datetime import datetime, timedelta
from typing import Any, Callable
from urllib.parse import quote as url_quote, unquote

from .common import (BUNDLE, COMMON, MAX_LINE, RAW, RESERVED, SLUG_RE, STATUSES, X_AUTO, X_CLOSED, X_CONFIDENCE, X_CREATED, X_EVIDENCE, X_KEYWORDS, X_QUESTION, X_READ, X_RECHECK_WHEN, X_SEEN, X_SEEN_BY_PERSON, X_SESSION, X_UNUSED, X_USER, X_VALID_DAYS, X_WITH, days, format_time,
                     one_line, parse_time, resource_of)
from .frontmatter import Doc, YamlError, dicts_of, list_of, split, strings_of, text_of

PAGE_ORDER = ("type", "title", "description", "tags", "status", "stale_after", "superseded_by", X_CLOSED, "generated", "verified", "sources",
              X_CREATED, X_CONFIDENCE, X_KEYWORDS, X_VALID_DAYS, X_RECHECK_WHEN, X_UNUSED, X_SEEN, X_SEEN_BY_PERSON, X_QUESTION)
EVIDENCE_RESOURCE_RE = re.compile(r"^/raw/\d{4}/\d{2}/\d{2}/[a-z0-9]+(?:-[a-z0-9]+)*\.md$")
PAGE_RESOURCE_RE = re.compile(r"^/(?!raw/)[a-z0-9-]+(?:/[a-z0-9-]+)+\.md$")
# どれも、行や括弧をまたいで探し続けない形にする(長いページ 1 件で、全員の検索と点検を待たせない)
CONTRADICTION_RE = re.compile(r"^[^\S\n]*>[^\S\n]*⚠️?[^\S\n]*矛盾", re.MULTILINE)
LINK_RE = re.compile(r"(!?)\[((?:[^\[\]\\]|\\.|\[[^\[\]]*\]){0,1000})\]\((<[^>]*>|[^()\s]*(?:\([^()\s]*\)[^()\s]*)*)((?:\s+(?:\"[^\"]*\"|'[^']*'))?)\)")
REFERENCE_LINK_RE = re.compile(r"\[(?!\^)[^\]\[]+\]\[(?!\^)[^\]\[]*\]|^ {0,3}\[(?!\^)[^\]\[]+\]:\s", re.MULTILINE)
# 参照形のリンク(`[表示][名前]` と、`[名前]: 行き先` の行)。書くときは使わせない。ほかの道具が書いたページを読むために要る
_DEFINITION_RE = re.compile(r"^ {0,3}\[(?!\^)((?:[^\[\]\\]|\\.){1,999})\]:[ \t]*(<[^<>]*>|[^\s<]\S*)(?:[ \t]+(?:\"[^\"]*\"|'[^']*'|\([^()]*\)))?[ \t]*$")
_REFERENCE_RE = re.compile(r"(?<!\\)(!?)\[(?!\^)((?:[^\[\]\\]|\\.|\[[^\[\]]*\]){1,1000})\](?:\[(?!\^)((?:[^\[\]\\]|\\.){0,999})\]|(?!\[(?!\^)|\())")
_BREAK_RE = re.compile(r"^ {0,3}(?:#{1,6}(?:\s|$)|\[\^[^\]]+\]:|(?:[-*_][ \t]*){3,}$|=+[ \t]*$|<!--.*-->|-->)")  # この次の行からは、新しい段落になる
# 定義の行の、行き先より前と、行き先。引用の中と、行き先を次の行に書いたものも含む(ページを移すとき、行き先だけを直すのに使う)。後ろに続いてよいのは題名だけで、ほかの語が続けば、定義に見えるだけの文
_ONLY_TITLE = r"(?=(?:[ \t]+(?:\"[^\"]*\"|'[^']*'|\([^()]*\)))?[ \t]*$)"
_DESTINATION_RE = re.compile(r"^([ \t>]*\[(?!\^)(?:[^\[\]\\]|\\.){1,999}\]:[ \t]*)(?:(<[^<>]*>|[^\s<]\S*)" + _ONLY_TITLE + "|$)")
_NEXT_LINE_RE = re.compile(r"^([ \t>]*)(<[^<>]*>|[^\s<>]\S*)" + _ONLY_TITLE)
_CHECKBOX_RE = re.compile(r"^\s*(?:>\s*)*(?:[-*+]|\d{1,9}[.)])\s+\[[xX]\](?=\s)")
WIKILINK_RE = re.compile(r"\[\[[^\]\[]+\]\]")
FOOTNOTE_REF_RE = re.compile(r"\[\^([^\]\s]+)\]")
FOOTNOTE_DEF_RE = re.compile(r"^ {0,3}\[\^([^\]\s]+)\]:.*$")
FENCE_RE = re.compile(r"^\s*(?:>\s*)*(`{3,}|~{3,})(.*)$")
# 始まりの囲みは、箇条書きの印と同じ行にも書ける(`- ```text`)
FENCE_START_RE = re.compile(r"^\s*(?:(?:>|[-*+]\s|\d{1,9}[.)]\s)\s*)*(`{3,}|~{3,})(.*)$")
SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
# wiki/index.md にある、scope の行(`* [render](render/) - 描画まわり`)と、閉じた scope の行の終わりに付ける印
_SCOPE_RE = re.compile(r"^\s*[*+-]\s+\[([^\]]+)\]\(([^)]*)\)(?:\s*[-–—:]\s*(.*))?$")
SHUT = "**使わない**"
_SHUT_RE = re.compile(rf"\s*{re.escape(SHUT)}\((\d{{4}}-\d{{2}}-\d{{2}}(?:T[\d:]+Z)?) (\S+): (.*)\)\s*$")


# ---------------------------------------------------------------------------
# コードの外だけを扱う
# ---------------------------------------------------------------------------

def _scan_code(text: str) -> tuple[list[tuple[bool, str]], bool]:
    """行ごとに (コードブロックの中か, 行) と、最後まで閉じなかったか。"""
    out: list[tuple[bool, str]] = []
    fence = ""
    for line in text.split("\n"):
        m = (FENCE_RE if fence else FENCE_START_RE).match(line)
        if fence:
            out.append((True, line))
            if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence) and not m.group(2).strip():
                fence = ""
        elif m and not (m.group(1)[0] == "`" and "`" in m.group(2)):
            fence = m.group(1)
            out.append((True, line))
        else:
            out.append((False, line))
    return out, bool(fence)


def mark_code(text: str) -> list[tuple[bool, str]]:
    """行ごとに (コードブロックの中か, 行)。囲みの行も中とみなす。"""
    return _scan_code(text)[0]


def sections(body: str) -> dict[str, bool]:
    """`## ` の見出しと、その下に中身があるか。"""
    out: dict[str, bool] = {}
    current = ""
    for in_code, line in mark_code(body):
        m = None if in_code else re.match(r"^## +(.+?)(?: +#+)? *$", line)
        if m:
            current = m.group(1)
            out.setdefault(current, False)
        elif not in_code and re.match(r"^# ", line):
            current = ""
        elif current and line.strip() and (in_code or not FOOTNOTE_DEF_RE.match(line) and not re.match(r"^#{3,6} ", line)):
            out[current] = True
    return out


def fence_open(text: str) -> bool:
    """コードブロックが閉じないまま終わっているか。"""
    return _scan_code(text)[1]


_INLINE_CODE_RE = re.compile(r"(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)")


def mask_code(line: str) -> str:
    """行の中のコードを、同じ長さの印に替える。リンクの文字の中にコードがあっても、コードの中の `[a](b)` は拾わずに、元の行と同じ位置でリンクを探せる。"""
    return _INLINE_CODE_RE.sub(lambda m: "\0" * len(m.group(0)), line)


def map_prose(text: str, fn: Callable[[str], str]) -> str:
    """コード(ブロックと行の中の両方)を除いた部分にだけ fn をかける。"""
    out = []
    for in_code, line in mark_code(text):
        if in_code or len(line) > MAX_LINE:
            out.append(line)
            continue
        parts, pos = [], 0
        for m in _INLINE_CODE_RE.finditer(line):
            parts += [fn(line[pos:m.start()]), m.group(0)]
            pos = m.end()
        out.append("".join([*parts, fn(line[pos:])]))
    return "\n".join(out)


def prose(text: str) -> str:
    """コードを空白にした本文(点検用。行の数は変わらない)。"""
    out = []
    for in_code, line in mark_code(text):
        out.append("" if in_code or len(line) > MAX_LINE else _INLINE_CODE_RE.sub("", line))
    return "\n".join(out)


# ---------------------------------------------------------------------------
# 本文の形をそろえる
# ---------------------------------------------------------------------------

# 太字・斜体・取り消し線・引用符の印。始まりと終わりが同じ形なので、開いているものを覚えて見分ける
_MARK = r"\*+|_+|~~+|\"+|'+"
# 文を分けるために見る所。名前の無い枝は、印として数えないもの(行内コード、打ち消し、`snake_case` の _、`it's` の ')
_TOKEN_RE = re.compile(r"(?<!`)(?P<code>`+)(?!`).+?(?<!`)(?P=code)(?!`)|\\[*_~\"']|(?<=[^\W_])_+(?=[^\W_])|(?<=[A-Za-z0-9])'(?=[A-Za-z])"
                       r"|(?P<mark>" + _MARK + r")|(?P<open>[「『（(【\[])|(?P<close>[」』）)】\]])|(?P<end>[。！？])")
# 「。」の後ろにあれば、前の文に付けるもの(脚注は、間に空白があっても)。すぐ後ろに文字がある _ は、次の文の名前(`_WIN32`、`__main__`)とみなす
_AFTER_RE = re.compile(r"\s*\[\^[^\]\s]+\]|[」』）)】\]”’。！？]+|(?!_+[^\W_])(?P<mark>" + _MARK + ")")
# 行の頭に来ると、箇条書き・見出し・引用・コード・HTML・脚注の定義・区切り線に化けるもの
_BLOCK_RE = re.compile(r"\s*(?:(?:[-+*]|\d{1,9}[.)]|#{1,6})(?:\s|$)|[><]|`{3}|~{3}|\[\^|[-=]+\s*$|(?:[-*_]\s*){3,}$)")


def _split_sentences(line: str, marks: set[str]) -> list[str]:
    """1 行を「。」の後で分ける。括弧と行内コードの中では分けない。marks は、段落の中で開いたままの印(書き換える)。"""
    def close(mark: str) -> bool:
        both = {"*", "**"} if mark == "***" and mark not in marks else {mark}
        closing = both <= marks
        if closing:
            marks.difference_update(both)
        return closing

    pieces, depth, start, i = [], 0, 0, 0
    while m := _TOKEN_RE.search(line, i):
        i = m.end()
        if m["mark"]:
            if not (line[:m.start()][-1:].strip() and close(m["mark"])) and line[i:i + 1].strip():
                marks.add(m["mark"])
        elif m["open"]:
            depth += 1
        elif m["close"]:
            depth = max(0, depth - 1)
        elif m["end"] and not depth:
            while after := _AFTER_RE.match(line, i):
                if after["mark"] and not close(after["mark"]) and line[after.end():after.end() + 1].strip():
                    break  # 次の文を開く印(`。**注意**: …`)
                i = after.end()
            if line[i:].strip() and not _BLOCK_RE.match(line, i):
                pieces.append(line[start:i])
                start = i
    pieces.append(line[start:])
    return pieces


def one_sentence_per_line(text: str) -> str:
    """文ごとに行を分ける。2 人が別の文を直したときに、差分がぶつからないようにするため。"""
    out: list[str] = []
    marks: set[str] = set()
    for in_code, line in mark_code(text):
        m = re.match(r"^(\s{0,3}(?:>\s?)*)((?:\s*(?:[-*+]|\d+[.)])\s+)?)(.*)$", line)
        lead, bullet, rest = m.groups() if m else ("", "", line)
        if in_code or len(line) > MAX_LINE or not rest.strip() or rest.lstrip().startswith("#") or FOOTNOTE_DEF_RE.match(line):
            marks.clear()
            out.append(line)
            continue
        if bullet:
            marks.clear()
        pieces = _split_sentences(rest, marks)
        # 字下げしたコードと、表は分けない。閉じ方の合わない ``` で始まる行も、分けると、そこからコードブロックが始まる
        if len(pieces) == 1 or re.match(r"\s{4}", line) or "|" in _INLINE_CODE_RE.sub("", rest) or rest.lstrip().startswith("```"):
            out.append(line)
            continue
        out.append(lead + bullet + pieces[0].rstrip())
        out += [lead + " " * len(bullet) + p.strip() for p in pieces[1:]]
    return "\n".join(out)


def clean_text(text: str, title: str) -> str:
    """下書きや保存済みの本文から、スクリプトが付ける部分(見出しと脚注の定義)を外す。"""
    lines = mark_code(text.replace("\r\n", "\n").replace("\r", "\n"))
    body = "\n".join(line if in_code else "" if FOOTNOTE_DEF_RE.match(line) else line.rstrip() for in_code, line in lines).strip("\n")
    first, _, rest = body.partition("\n")
    if first.strip() == f"# {title}".strip():
        body = rest
    # 定義を外した跡の空行をまとめる(コードの中は触らない)
    out: list[str] = []
    for in_code, line in mark_code(body):
        if not in_code and not line and (not out or not out[-1]):
            continue
        out.append(line)
    return "\n".join(out).strip("\n")


def cited_ids(text: str) -> list[str]:
    """本文が引用している根拠の名前(脚注の定義の行は数えない)。"""
    return list(dict.fromkeys(i for line in prose(text).split("\n") if not FOOTNOTE_DEF_RE.match(line) for i in FOOTNOTE_REF_RE.findall(line)))


def build_body(title: str, text: str, sources: list[dict]) -> str:
    """見出しと、使われている脚注の定義を付けた、ファイルに書く本文。"""
    labels = {text_of(s.get("id")): text_of(s.get("title")) or text_of(s.get("resource")) for s in sources}
    notes = [f"[^{i}]: {_plain_line(labels[i])}" for i in cited_ids(text) if i in labels]
    return "\n\n".join(p for p in (f"# {title}", text.strip("\n"), "\n".join(notes)) if p)


def _plain_line(text: str) -> str:
    return re.sub(r"([\\`*_\[\]<>])", r"\\\1", " ".join(text.split()))


# ---------------------------------------------------------------------------
# リンク
# ---------------------------------------------------------------------------

def resolve(source: str, target: str) -> str | None:
    """リンクの先を、リポジトリのパスにする。外(URL)なら None、バンドルの外なら空文字。"""
    target = target.strip()
    if target.startswith("<") and target.endswith(">"):
        target = target[1:-1]
    if not target or target.startswith("#") or SCHEME_RE.match(target) or target.startswith("//"):
        return None
    path = unquote(re.split(r"[#?]", target, maxsplit=1)[0])
    base = BUNDLE if path.startswith("/") else posixpath.dirname(source)
    joined = posixpath.normpath(posixpath.join(base, path.lstrip("/"))).replace("\\", "/")
    return joined if joined == BUNDLE or joined.startswith(BUNDLE + "/") else ""


def page_at(source: str, value: str) -> str:
    """frontmatter の、ページを指す項目(`superseded_by`)の先。`/` で始まればルートから、ほかはそのファイルの場所から見る(OKF §6)。ページを指していなければ空。"""
    path = (resolve(source, value) if value.strip() else "") or ""
    parts = path.split("/")
    return path if path.endswith(".md") and parts[1] != RAW and parts[-1] not in RESERVED else ""


def source_at(source: str, value: str) -> str:
    """`sources` の `resource` を、`/raw/…` の形にする。外の URL や、場所でない説明は、書かれたまま。"""
    value = value.strip()
    if not value or re.search(r"\s", value):  # 場所なら、空白は %20 と書く
        return value
    path = resolve(source, value) or ""
    return resource_of(path) if path and (value.startswith(("/", "./", "../")) or path.endswith(".md")) else value


def root_sources(doc: Doc, source: str) -> Doc:
    """`sources` の場所を、`/` で始まる形にそろえる(書き戻す前と、ページを移す前に使う)。"""
    entries = list_of(doc.get("sources"))
    fixed = [{**e, "resource": source_at(source, text_of(e.get("resource")))} if isinstance(e, dict) and text_of(e.get("resource")) else e for e in entries]
    if fixed != entries:
        doc.set("sources", fixed)
    return doc


def inline_references(text: str) -> str:
    """参照形のリンクを、その場に行き先を書く形に直した本文。行の数は変わらない。読むときにだけ使う(行をまたぐ参照などは直らないので、ファイルには書かない)。"""
    if "]:" not in text:
        return text
    lines, targets = _mark_comments(mark_code(text)), {}
    out: list[str] = []
    inside = False  # 段落の途中か。定義は、段落に割り込めない
    for in_code, line in lines:
        m = None if in_code or inside or len(line) > MAX_LINE else _DEFINITION_RE.match(line)
        inside = not (m or in_code or not line.strip() or _BREAK_RE.match(line))
        if m:
            target = m[2] if m[2].startswith("<") or not re.search(r"[()]", m[2]) else f"<{m[2]}>"
            targets.setdefault(_label(m[1]), target)
        out.append("" if m else line)
    if not targets:
        return text
    for i, (in_code, _) in enumerate(lines):
        if in_code or len(out[i]) > MAX_LINE:
            continue
        start = box.end() if (box := _CHECKBOX_RE.match(out[i])) else 0
        for m in reversed(list(_REFERENCE_RE.finditer(mask_code(out[i]), start))):
            shown = out[i][m.start(2):m.end(2)]
            if target := targets.get(_label(m[3] or shown)):
                out[i] = f"{out[i][:m.start()]}{m[1]}[{shown}]({target}){out[i][m.end():]}"
    return "\n".join(out)


def _mark_comments(lines: list[tuple[bool, str]]) -> list[tuple[bool, str]]:
    """行の頭から始まる HTML のコメントの行も、コードと同じ印にする(前の版の文章を囲んで残してあることがある)。"""
    out, inside = [], False
    for in_code, line in lines:
        inside = inside or not in_code and bool(re.match(r" {0,3}<!--", line))
        out.append((in_code or inside, line))
        inside = inside and "-->" not in line
    return out


def _label(name: str) -> str:
    return " ".join(name.split()).casefold()


def links_in(text: str) -> list[str]:
    """本文のリンクの先(画像を含む)。コードの中は見ない。"""
    return [m.group(3) for m in LINK_RE.finditer(prose(text))]


def relative_link(source: str, target: str) -> str:
    """source のページから target のページへの、相対リンク。"""
    return url_quote(posixpath.relpath(target, posixpath.dirname(source)), safe="/")


def rewrite_links(text: str, source: str, exists: Callable[[str], bool], old_source: str | None = None,
                  follow: Callable[[str], str] | None = None) -> str:
    """バンドルの中へのリンクを、source からの相対の形にそろえる。

    old_source: 本文が前に置かれていた場所(ページを移すとき)。follow: 廃止のページを、代わりのページに読み替える。
    """
    def one(target: str) -> str:
        path = resolve(old_source or source, target)
        if not path:
            return target
        if not path.endswith(".md") and exists(path + ".md"):
            path += ".md"
        if follow and exists(path):
            path = follow(path)
        raw = target.strip("<>")
        return relative_link(source, path) + raw[len(re.split(r"[#?]", raw, maxsplit=1)[0]):]

    out, waiting = [], False  # waiting: 前の行が `[名前]:` だけで、この行が行き先
    for in_code, line in mark_code(text):
        if not in_code and len(line) <= MAX_LINE:
            for m in reversed(list(LINK_RE.finditer(mask_code(line)))):
                if "\0" not in m.group(3):
                    line = line[:m.start(3)] + one(line[m.start(3):m.end(3)]) + line[m.end(3):]
            m = (_NEXT_LINE_RE if waiting else _DESTINATION_RE).match(line) if old_source else None
            waiting = bool(m and not m[2])
            if m and m[2] and (path := resolve(old_source, m[2])) and (exists(path) or exists(path + ".md")):
                line = m[1] + one(m[2]) + line[m.end(2):]
        else:
            waiting = False
        out.append(line)
    return "\n".join(out)


def rivals(body: str, source: str) -> list[str]:
    """`⚠️ 矛盾` の行が、食い違う相手として指しているページ。"""
    out, inside = [], False
    for line in prose(inline_references(body)).split("\n"):
        inside = bool(CONTRADICTION_RE.match(line)) or inside and line.lstrip().startswith(">")
        out += [path for path in (resolve(source, target) for target in links_in(line) if inside) if path]
    return list(dict.fromkeys(out))


def _unlinked(text: str) -> tuple[str, dict[int, tuple[str, str]]]:
    """ほかのページへのリンクを、表示の文字だけにした本文と、外したリンク(本文の何文字目か → 先と表示の文字)。画像・外へのリンク・説明の付いたリンクは、そのまま残す。

    リンクを外すと、文の分け方が変わることがある。それで食い違わないように、本文は分け直し、位置は空白を除いて数える。
    """
    out, links, at = [], {}, 0
    for in_code, line in mark_code(text):
        plain, pos = "", 0
        for m in () if in_code or len(line) > MAX_LINE else LINK_RE.finditer(mask_code(line)):
            image, _, target, note = m.groups()
            label = line[m.start(2):m.end(2)]
            if image or not label.strip() or note or "\0" in target or resolve(f"{BUNDLE}/x.md", target) is None:
                continue
            plain += line[pos:m.start()]
            links[at + len("".join(plain.split()))] = target, label
            plain += label
            pos = m.end()
        plain += line[pos:]
        out.append(plain)
        at += len("".join(plain.split()))
    return one_sentence_per_line("\n".join(out)), links


def only_links_fixed(old: str, new: str, source: str, home: Callable[[str], str | None]) -> bool:
    """2 つの本文の違いが、行き先の無くなったリンクを、直したか外しただけか。

    home: リンクの先を読むと着くページ(廃止なら移った先、無ければ None)。次のことは、文章を変えたのと同じに扱う:
    生きているリンクの行き先を替える・外す、新しく張る、リンクになる文字を変える、`#` と `?` の後ろを書き替える(消すのはよい)。
    """
    (before, was), (after, now) = _unlinked(old), _unlinked(new)
    if before != after or cited_ids(old) != cited_ids(new) or now.keys() - was.keys():
        return False
    for spot, (target, label) in was.items():
        if now.get(spot) == (target, label):
            continue
        path = resolve(source, target)
        alive = home(path) if path else None
        if spot not in now:
            if alive:
                return False
            continue
        fixed, shown = now[spot]
        same_place = _tail(fixed) == _tail(target)
        if shown != label or not (same_place or not _tail(fixed) and alive != path) or alive and resolve(source, fixed) != alive:
            return False
    return True


def _tail(target: str) -> str:
    """リンクの先の、`#` か `?` から後ろ。"""
    return target[len(re.split(r"[#?]", target, maxsplit=1)[0]):]


# ---------------------------------------------------------------------------
# 状態(下書き・確定・要再確認)
# ---------------------------------------------------------------------------

def generated_of(doc: Doc) -> tuple[datetime | None, str]:
    """今の文章が書かれた日時と、最後に書いた人。"""
    info = doc.get("generated")
    info = info if isinstance(info, dict) else {}
    return parse_time(info.get("at")), one_line(text_of(info.get(X_USER)))


def authors_of(doc: Doc) -> set[str]:
    """今の文章にかかわった全員(小文字)。この人たちの確認を数えるかは、wiki の設定(confirm_by)で決まる。"""
    info = doc.get("generated")
    info = info if isinstance(info, dict) else {}
    return {name.lower() for name in [text_of(info.get(X_USER)), *strings_of(info.get(X_WITH))] if name}


# どの作業で確かめたのかが分からない記録を、書いたときとは別の作業とみなすまでの間
ANOTHER_WORK = timedelta(hours=24)


def own_check_counts(doc: Doc, at: datetime, session: str, config: dict) -> bool:
    """書いた人が、この日時に、この作業で確かめたことを数えるか。書いたときと同じ作業の中では、書いた時に見たものを見直しただけになる。"""
    written, _ = generated_of(doc)
    if config["confirm_by"] != "self" or not written:
        return False
    info = doc.get("generated")
    wrote_in = text_of(info.get(X_SESSION)) if isinstance(info, dict) else ""
    return at >= written and session != wrote_in if session and wrote_in else at - written >= ANOTHER_WORK


def _checks(doc: Doc, config: dict) -> list[tuple[str, datetime, bool]]:
    """今の文章を確かめた記録のうち、数えられるもの。(人(小文字), 日時, 自動の見直しか)。"""
    written, author = generated_of(doc)
    if not written or not author:
        return []
    authors, out = authors_of(doc), []
    for event in dicts_of(doc.get("verified")):
        at, user = parse_time(event.get("at")), text_of(event.get(X_USER)).lower()
        if not at or not user or not text_of(event.get("by")) or user in authors and not own_check_counts(doc, at, text_of(event.get(X_SESSION)), config):
            continue
        # どの版を確かめたかが書いてあれば、それで決める(PC の時計がずれていても取り違えない)
        if (parse_time(event.get(X_READ)) == written) if event.get(X_READ) else (at >= written):
            out.append((user, at, bool(event.get(X_AUTO))))
    return out


def confirmed(doc: Doc, config: dict) -> dict[str, datetime]:
    """今の文章を確かめた人(小文字)のうち、確定の人数に数える人と、その日時(人ごとに最新の 1 件)。自動の見直しの記録は、数えない。"""
    latest: dict[str, datetime] = {}
    for user, at, auto in _checks(doc, config):
        if not auto:
            latest[user] = max(at, latest.get(user, at))
    return latest


def checked_by(doc: Doc, config: dict) -> list[str]:
    """今の文章を確かめた記録のうち、数えられるもの(自動の見直しの分も)。見比べられるように、1 件を「人 日時」にする。"""
    return [f"{user} {format_time(at)}" for user, at, _ in _checks(doc, config)]


def counted(doc: Doc, config: dict, auto: bool = False) -> list[datetime]:
    """確かめた記録のうち、数えるものの日時。新しい順。auto なら(期限を数えるとき)、いちばん新しい自動の見直しの記録も、1 人分として入れる。"""
    newest = [max(times)] if auto and (times := [at for _, at, by_auto in _checks(doc, config) if by_auto]) else []
    return sorted([*confirmed(doc, config).values(), *newest], reverse=True)


def valid_days(doc: Doc, config: dict) -> int:
    value = doc.get(X_VALID_DAYS)
    return min(value, config["valid_days"]) if isinstance(value, int) and not isinstance(value, bool) and value > 0 else config["valid_days"]


def auto_until(doc: Doc, config: dict) -> str:
    """自動の見直しの記録を、いつまで 1 人分として数えるか。無ければ空。

    その間に同じ記録を重ねても、期限は延びない(自動の分は、いくつあっても 1 人分)。足さず、候補にも出さない(within で見る)。
    """
    times = [at for _, at, auto in _checks(doc, config) if auto]
    if times and not own_limit(doc, config):
        limit = parse_time(doc.get("stale_after"))
        if limit is None or max(times) < limit:  # ほかの道具や人が早めた期限が来たら、確かめ直せる
            return format_time(limit) if limit else ""
    try:
        return format_time(max(times) + days(valid_days(doc, config))) if times else ""
    except OverflowError:
        return ""


def within(until: str, now: datetime) -> bool:
    """auto_until の期限内か。"""
    return bool(until) and not is_stale(until, now)


def odd_status(doc: Doc) -> str:
    """OKF に無い `status` の値。無ければ空。"""
    value = doc.get("status")
    text = "" if value is None or value == [] or value == {} else one_line(str(value))
    return "" if text in STATUSES else text


def own_limit(doc: Doc, config: dict) -> bool:
    """ファイルの `stale_after` が無いか、この道具が、どれかの確かめた記録から決めたものか。ほかの道具や人が書いた期限なら False。"""
    value = doc.get("stale_after")
    if value is None or value in ("", [], {}):
        return True
    limit = parse_time(value, date_ok=False)
    try:
        # 確定の条件は、後から変えられる。だれの記録から決めたものでもよい
        return limit is not None and any(at.replace(microsecond=0) + days(valid_days(doc, config)) == limit for _, at, _ in _checks(doc, {**config, "confirm_by": "self"}))
    except OverflowError:
        return False


def _limit(doc: Doc, config: dict, computed: str) -> Any:
    """記録から決まる期限と、ファイルに書いてある期限の、早い方。日時として読めない値は、期限内とみなさない(OKF §5.5)ので、そのまま返す。"""
    value = doc.get("stale_after")
    if own_limit(doc, config):
        return computed
    limit = parse_time(value)
    return computed if limit and limit >= parse_time(computed) else value


def expected_status(doc: Doc, config: dict) -> tuple[str, Any]:
    """記録から決まる (status, stale_after)。OKF に無い status は、確かめた記録があっても、確定とみなさない。"""
    if text_of(doc.get("status")) == "deprecated":
        return "deprecated", None
    if odd := odd_status(doc):
        return odd, None
    needed = config["min_verifications"]
    if len(counted(doc, config)) >= needed:  # 確定かどうかは、自動の見直しの記録を除いて決める。期限だけは、それも数える
        try:
            return "stable", _limit(doc, config, format_time(counted(doc, config, auto=True)[needed - 1] + days(valid_days(doc, config))))
        except OverflowError:  # 日付として表せない先の記録は、確かめたことにしない
            pass
    return "draft", None


def is_page_text(text: str) -> bool:
    """ページとして書かれた文か。frontmatter か type の無い .md(README.md など)は、読み飛ばす(OKF §3.2)。壊れていて読めないだけのものは、ページのつもりとみなす。"""
    try:
        return split(text.lstrip("\ufeff"))[0] is not None and bool(list_of(Doc.parse(text).get("type")))
    except (YamlError, RecursionError):
        return True


def standing(doc: Doc, config: dict) -> dict:
    """重なったページのどちらを残すかを、比べるのに要る項目(search.py の meta_of と同じ名前)。"""
    status, stale_after = state_of(doc, config)
    return {"status": status, "stale_after": stale_after, "checks": len(counted(doc, config)), "created": one_line(text_of(doc.get(X_CREATED)))}


def is_recorded(doc: Doc) -> bool:
    """だれがいつ何を根拠に書いたかが残っているか。残っていないページは、点検を通らずに入ったもの。"""
    return all(generated_of(doc)) and bool(dicts_of(doc.get("sources")))


def settle(doc: Doc, config: dict) -> None:
    """status と stale_after を、記録から決め直す。"""
    status, stale_after = expected_status(doc, config)
    doc.set("status", status)
    if not odd_status(doc):  # 知らない status なら、期限も決められない。後で status を直したときのために、書いてあるまま残す
        doc.set("stale_after", stale_after)


def is_stale(value: Any, now: datetime) -> bool:
    """stale_after を過ぎているか。読めない値は、期限内とみなさない(OKF §5.5)。"""
    if value is None or value == "":
        return False
    limit = parse_time(value)
    return limit is None or now >= limit


def is_closed(status: str, superseded_by: str) -> bool:
    """「使わない」ページか。まとめ先の無い廃止のことで、本文も記録も残っている。"""
    return status == "deprecated" and not superseded_by


def closed(doc: Doc) -> bool:
    return is_closed(text_of(doc.get("status")), text_of(doc.get("superseded_by")))


def reopened(doc: Doc, config: dict) -> Doc:
    """「使わない」をやめたページ(写し)。状態は、残っている記録から決め直す。"""
    out = Doc(doc.fields, doc.body, doc.raw)
    info = doc.get(X_CLOSED)
    was = info.get("was") if isinstance(info, dict) else None
    was = was if isinstance(was, dict) else {}
    out.set(X_CLOSED, None)
    out.set("status", was.get("status") or "draft")
    out.set("stale_after", was.get("stale_after"))
    settle(out, config)
    return out


def closed_of(doc: Doc) -> dict[str, str]:
    """「使わない」にした日時・人・理由(search.py の項目と同じ名前)。"""
    info = doc.get(X_CLOSED)
    info = info if isinstance(info, dict) else {}
    at = parse_time(info.get("at"))
    return {"closed_at": format_time(at) if at else "", "closed_user": one_line(text_of(info.get(X_USER))), "closed_why": one_line(text_of(info.get("why")))}


def question_of(doc: Doc) -> dict:
    """人への質問。無ければ空。"""
    info = doc.get(X_QUESTION)
    return info if isinstance(info, dict) and one_line(text_of(info.get("text"))) else {}


def label(status: str, stale: bool, closed: bool = False) -> str:
    """人と AI に見せる、状態の呼び名。closed は、「使わない」ページか(is_closed)。"""
    if closed:
        return "使わない"
    if status == "stable":
        return "要再確認" if stale else "確定"
    return {"draft": "下書き", "deprecated": "廃止"}.get(status, "未点検")


def state_of(doc: Doc, config: dict) -> tuple[str, str]:
    """見せるための (状態, 期限)。ファイルの status は信用せず、記録から決める。"""
    status, stale_after = expected_status(doc, config)
    return (status if status == "deprecated" or status in STATUSES and is_recorded(doc) else "unchecked"), "" if stale_after is None else format_time(at) if (at := parse_time(stale_after)) else one_line(str(stale_after))[:40].strip() or repr(stale_after)[:40]


# ---------------------------------------------------------------------------
# 根拠と sources
# ---------------------------------------------------------------------------

def source_ids(doc: Doc) -> list[str]:
    return [text_of(s.get("id")) for s in dicts_of(doc.get("sources")) if text_of(s.get("id"))]


def used_ids(doc: Doc) -> list[str]:
    """本文か、確かめた記録が指している根拠の id。"""
    events = [i for event in dicts_of(doc.get("verified")) for i in strings_of(event.get(X_EVIDENCE))]
    return list(dict.fromkeys([*cited_ids(doc.body), *events]))


def stem_of(path: str) -> str:
    """根拠の id は、いつもファイルの名前(拡張子なし)。"""
    return path.rsplit("/", 1)[-1][:-3]


def successor(path: str, read: Callable[[str], Doc | None], limit: int = 10) -> str:
    """廃止のページなら、`superseded_by` を辿った先。辿れなければ path のまま。"""
    current, seen = path, {path}
    for _ in range(limit):
        doc = read(current)
        if doc is None or text_of(doc.get("status")) != "deprecated":
            return current
        target = text_of(doc.get("superseded_by"))
        if not target:  # まとめ先が、その後で「使わない」になった。文章はそこにある
            return current
        current = page_at(current, target)
        if not current:
            return path
        if current in seen:
            return path
        seen.add(current)
    return path


def source_entry(path: str, title: str) -> dict:
    return {"id": stem_of(path), "resource": resource_of(path), "title": title}


# ---------------------------------------------------------------------------
# scope の一覧(wiki/index.md)
# ---------------------------------------------------------------------------

def _scope_row(line: str) -> tuple[str, str, dict[str, str] | None] | None:
    """scope の行を、(名前, 説明, 閉じた印)に分ける。"""
    m = _SCOPE_RE.match(line)
    name = next((n for n in (m[1].strip("/"), m[2].strip("/")) if SLUG_RE.match(n)), "") if m else ""
    if not name:
        return None
    text = m[3] or ""
    shut = _SHUT_RE.search(text) if name != COMMON else None
    return name, one_line(text[:shut.start()] if shut else text), {"closed_at": shut[1], "closed_user": shut[2], "closed_why": one_line(shut[3])} if shut else None


def scope_rows(index: str) -> dict[str, tuple[str, dict[str, str] | None]]:
    """scope の名前 → (説明, 閉じた日・人・理由。閉じていなければ None)。"""
    out: dict[str, tuple[str, dict[str, str] | None]] = {}
    for line in index.split("\n"):
        if row := _scope_row(line):
            out.setdefault(row[0], row[1:])
    return out


def closed_scopes(index: str) -> dict[str, dict[str, str]]:
    """閉じた scope と、その日・人・理由。"""
    return {name: shut for name, (_, shut) in scope_rows(index).items() if shut}


def mark_scope(index: str, name: str, shut: dict[str, str] | None) -> str:
    """scope の行の、閉じた印を付け替える(None なら外す)。行が無ければ足す。"""
    lines, end = index.rstrip("\n").split("\n"), f"{SHUT}({shut['closed_at']} {shut['closed_user']}: {shut['closed_why']})" if shut else ""
    at = next((i for i, line in enumerate(lines) if (row := _scope_row(line)) and row[0] == name), None)
    if at is None:
        return "\n".join([*lines, f"* [{name}]({name}/) - {end}" if end else f"* [{name}]({name}/)", ""])
    line = _SHUT_RE.sub("", lines[at]).rstrip()
    lines[at] = f"{line}{' ' if _SCOPE_RE.match(line)[3] is not None else ' - '}{end}" if end else re.sub(r"\s+-$", "", line)
    return "\n".join([*lines, ""])


def as_closed(meta: dict, shut: dict[str, str] | None) -> dict:
    """閉じた scope(shut)にあるページの項目を、「使わない」ページと同じに読む。ほかのページへの案内は、そのまま。"""
    return meta if shut is None or meta["status"] == "deprecated" else {**meta, "status": "deprecated", "stale_after": "", "superseded_by": "", **shut}
