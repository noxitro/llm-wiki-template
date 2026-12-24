#!/usr/bin/env python3
"""LLM Wiki の、ふだん使う入口。AI がスキルから動かす。使い方は `python wiki.py --help`。"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from llm_wiki import draft, report, save, search  # noqa: E402
from llm_wiki.common import WikiError, plain_failures, unmangle  # noqa: E402
from llm_wiki.output import emit, setup_streams  # noqa: E402
from llm_wiki.session import Session  # noqa: E402


def read_file(name: str) -> bytes:
    # Git Bash が正しく変えた後のパスのことも、変えてしまったパスのこともある
    names = (name, unmangle(name))
    if any(re.match(r"[\\/](?:[\\/]|\?\?)", n) for n in names):  # `\\server\…` と、同じ所を指せる `\??\…`
        raise WikiError("ネットワークの場所にあるファイルは読まない", state="errors")
    path = next((p for p in map(Path, names) if p.is_file()), None)
    if path is None:
        raise WikiError(f"下書きのファイルが無い: {name}", state="errors")
    if path.stat().st_size > 1_000_000:
        raise WikiError(f"下書きのファイルが大きすぎる: {name}", state="errors")
    return path.read_bytes()


def read_stdin(optional: bool = False) -> bytes:
    if sys.stdin is None or sys.stdin.isatty():
        if optional:
            return b""
        raise WikiError("標準入力か --file で渡す", state="errors")
    return sys.stdin.buffer.read()


def stdin_lines() -> list[str]:
    lines = [ln.strip() for ln in draft.decode(read_stdin()).split("\n") if ln.strip()]
    # Windows PowerShell 5.1 は、既定では、ASCII に無い字を 1 字ずつ `?` に替えて渡す
    if all(map(str.isascii, lines)) and any(re.search(r"\?{3}|^[? ]+$", ln) for ln in lines):
        raise WikiError(f"{draft.GARBLED}。`?` だけの語を探すつもりだったなら、除いて渡す(記号だけでは探せない)", state="errors")
    return lines


def open_session(command: str) -> Session:
    # 探す・読むは待たせない(少し前に取り込んでいれば、それを使う)。ほかは、いつも最新から始める。
    # 審査は手元の分だけを読む(送り直しの知らせが、審査役にだけ出て、書いた AI に届かなくなるため)
    return Session(latest=command not in ("search", "show", "guide", "status", "packet"), local=command == "packet")


def run(session: Session, args: argparse.Namespace) -> str:
    if args.command == "search":
        words = report.clean_words(stdin_lines() if args.words == ["-"] else args.words)
        with session.index() as index:
            hits, total = search.find(index, words, session.scope, session.config, session.now, args.top)
        return report.with_heading(session, search.render(hits, total, words) + report.forgotten(session), listed=bool(hits))
    if args.command == "show":
        return report.show(session, stdin_lines() if args.pages == ["-"] else args.pages)
    if args.command == "guide":
        return report.guide(session, args.name)
    if args.command == "status":
        return report.status(session)
    if args.command == "save":
        if args.review and args.file:  # 黙って無視すると、直しも公開したつもりになる
            raise WikiError("--review と下書きは、一緒に渡せない。公開するのは、審査に通った文章だけ。直しがあれば、--review を付けずに `save --id` で渡し、もう一度審査を受ける", state="errors")
        text = None if args.review else draft.decode(read_file(args.file) if args.file else read_stdin(optional=bool(args.id)))
        reply = save.receive(session, text, args.id, args.by, args.maintain, args.review, args.reviewer)
        # 同じコマンドをもう一度動かすと、別の下書きになったり、もう一度出したりするので、続きは番号で読む
        args.again = f"save --id {reply.draft.id}" if reply.draft else ""
        return reply.render()
    if args.command == "packet":
        return save.packet(session, args.id)
    if args.command == "discard":
        return save.discard(session, args.id)
    if args.command == "submit":
        return save.submit(session).render()
    if args.command == "lint":
        return report.lint(session)
    if args.command == "maintain":
        return report.maintain(session, args.top)
    if args.command == "list":
        return report.listing(session, args.scope, args.state, args.type, args.user)
    return report.history(session, args.page or "", args.count)


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(description="LLM Wiki を探す・読む・書く")
    subs = top.add_subparsers(dest="command", required=True, metavar="コマンド")

    def add(name: str, text: str) -> argparse.ArgumentParser:
        sub = subs.add_parser(name, help=text, description=text)
        sub.add_argument("--part", type=int, default=1, help="長い出力の何番目を読むか")
        return sub

    p = add("search", "ページを探す")
    p.add_argument("words", nargs="+", help="探す語。`-` なら標準入力から 1 行に 1 つ読む")
    p.add_argument("--top", type=int)
    p = add("show", "ページか根拠を読む")
    p.add_argument("pages", nargs="+", help="common/build/foo の形。`-` なら標準入力から読む")
    p = add("guide", "決まりと、今の wiki の様子を読む")
    p.add_argument("name", choices=sorted(report.GUIDES))
    add("status", "設定と、出していない書き込みを見る")
    p = add("save", "下書きを渡して、点検・公開する")
    p.add_argument("--file", default="", help="下書きを置いたファイル(省くと標準入力から読む)")
    p.add_argument("--id", default="", help="前に渡した下書きの番号。標準入力が空なら、受け取ってある分でやり直す")
    p.add_argument("--by", default="", help="書いている AI。<ハーネス>/<モデル>")
    p.add_argument("--maintain", action="store_true", help="見直しの作業として書く")
    p.add_argument("--review", default="", help="審査に合格したときの合い言葉")
    p.add_argument("--reviewer", default="", help="審査した AI。<ハーネス>/<モデル>")
    p = add("packet", "審査する中身を読む")
    p.add_argument("id")
    p = add("discard", "書きかけの下書きを消す")
    p.add_argument("id")
    add("submit", "ためた書き込みを出す")
    add("lint", "全体を機械で点検する")
    p = add("maintain", "見直した方がよいページを挙げる")
    p.add_argument("--top", type=int)
    p = add("list", "ページの一覧")
    p.add_argument("--scope", default="")
    p.add_argument("--state", default="", choices=["", *report.STATE_NAMES])
    p.add_argument("--type", default="")
    p.add_argument("--user", default="")
    p = add("history", "だれが何を書いたかの履歴")
    p.add_argument("page", nargs="?")
    p.add_argument("--count", type=int, default=20)
    return top


def keep_words(argv: list[str]) -> list[str]:
    """`search -lfoo` の `-lfoo` のような探す語を、オプションと取り違えない。"""
    if argv[:1] != ["search"] or "--" in argv:
        return argv
    options, words, rest = [], [], iter(argv[1:])
    for arg in rest:
        if re.match(r"--(?:top|part)(?:=|$)", arg):
            options += [arg, *([] if "=" in arg else [v for v in [next(rest, None)] if v is not None])]
        else:
            (options if arg in ("-h", "--help") else words).append(arg)
    return ["search", *options, "--", *words]


def main(argv: list[str] | None = None) -> int:
    setup_streams()
    args = parser().parse_args(keep_words(sys.argv[1:] if argv is None else argv))
    args.again = ""
    session = None
    try:
        with plain_failures():
            session = open_session(args.command)
            text = run(session, args)
        emit(text, args.part, args.again, session.notes)
        return 0
    except WikiError as e:
        # 途中で止まっても、ほかの書き込みがどうなったかは伝える(もう一度は出ない)
        emit("\n".join([f"state: {e.state}", "", str(e), *(["", "人に頼まれた作業でなければ、何も言わずに元の作業を続ける"] if e.state == "git_error" else [])]),
             notes=session.notes if session else [])
        # 設定が無い・直して渡し直す・もう済んでいる、は失敗ではない
        return 0 if e.state in ("not_set_up", "errors", "conflict", "stopped", "outdated", "busy", "published", "pending", "queued") else 1


if __name__ == "__main__":
    sys.exit(main())
