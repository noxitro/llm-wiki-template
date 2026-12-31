#!/usr/bin/env python3
"""LLM Wiki の、ふだん使う入口。AI がスキルから動かす。使い方は `python wiki.py --help`。"""
from __future__ import annotations

import argparse
import re
import sys
import threading
from contextlib import suppress
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent))

from llm_wiki import draft, launcher, report, save, search, setup  # noqa: E402
from llm_wiki.common import WikiError, page_path, plain_failures, short, unmangle  # noqa: E402
from llm_wiki.output import emit, setup_streams  # noqa: E402
from llm_wiki.session import Session  # noqa: E402


def find_file(name: str) -> Path:
    # Git Bash が正しく変えた後のパスのことも、変えてしまったパスのこともある
    names = (name, unmangle(name))
    if any(re.match(r"[\\/](?:[\\/]|\?\?)", n) for n in names):  # `\\server\…` と、同じ所を指せる `\??\…`
        raise WikiError("ネットワークの場所にあるファイルは読まない", state="errors")
    path = next((p for p in map(Path, names) if p.is_file()), None)
    if path is None:
        raise WikiError(f"下書きのファイルが無い: {name}(受け取ったものは消す。前に渡していたなら、その返事か `status` に出る番号で、`save --id` を動かす)", state="errors")
    if path.stat().st_size > 1_000_000:
        raise WikiError(f"下書きのファイルが大きすぎる: {name}", state="errors")
    return path


def read_stdin(optional: bool = False) -> bytes:
    if sys.stdin is None or sys.stdin.isatty():
        if optional:
            return b""
        raise WikiError("標準入力か --file で渡す", state="errors")
    return sys.stdin.buffer.read()


def anything_given(wait: float = 2) -> bool:
    """標準入力に、何か渡されているか。開いたままで何も来ない標準入力のために、いつまでも待たない。"""
    if sys.stdin is None or sys.stdin.isatty():
        return False
    stream, found = getattr(sys.stdin.buffer, "raw", sys.stdin.buffer), []  # 緩衝の付いた方で待つと、待ったまま終わるときに Python が落ちる

    def look() -> None:
        with suppress(OSError):
            while data := stream.read(65536):
                if data.strip():
                    found.append(data)
                    return
    reader = threading.Thread(target=look, daemon=True)
    reader.start()
    reader.join(wait)
    return bool(found)


def stdin_lines() -> list[str]:
    lines = [ln.strip() for ln in draft.decode(read_stdin()).split("\n") if ln.strip()]
    # Windows PowerShell 5.1 は、既定では、ASCII に無い字を 1 字ずつ `?` に替えて渡す
    if all(map(str.isascii, lines)) and any(re.search(r"\?{3}|^[? ]+$", ln) for ln in lines):
        raise WikiError(f"{draft.GARBLED}。`?` だけの語を探すつもりだったなら、除いて渡す(記号だけでは探せない)", state="errors")
    return lines


# 読んだ結果を返すコマンド
READS = ("search", "show", "list", "maintain", "lint", "history")


# AI が自分から使うことのあるコマンド。使わないと決めたフォルダでは、`--asked` が無ければ止まる
UNASKED = ("search", "show", "guide", "save")


def open_session(args: argparse.Namespace) -> Session:
    command, part = args.command, args.part
    # 探す・読むは待たせない(少し前に取り込んでいれば、それを使う)。ほかは、いつも最新から始める。
    # 審査は手元の分だけを読む(送り直しの知らせと、人に聞くことが残っているという知らせが、審査役にだけ出て、書いた AI に届かなくなるため)
    # 続きの部も手元の分だけを読み、初めの部と同じものを見せる(間にほかの人が書くと、行がずれて、どの部にも出ない行ができる)
    return Session(latest=command not in ("search", "show", "guide", "status", "packet"), local=command == "packet" or command == "show" and args.quiet or command in READS and part > 1,
                   url=setup.named_wiki(setup.load_person(), args.wiki) if args.wiki else "", asked=args.asked or command not in UNASKED)


def browse(args: argparse.Namespace) -> str:
    """人がブラウザで読むための画面。動かし続けるサーバーは裏に残し、このコマンドは、すぐに戻る。"""
    from llm_wiki.browse import process, server, wikis  # ほかのコマンドでは要らないので、ここで読む
    if args.serve:
        process.serve(args.serve)
        return ""
    if args.stop:
        return "閲覧のサーバーを止めた" if process.stop() else "閲覧のサーバーは動いていない"
    if reason := process.elsewhere():
        if args.clicked:
            raise WikiError(reason)
        return reason
    try:
        session = Session(local=True, url=setup.named_wiki(setup.load_person(), args.wiki) if args.wiki else "")
    except WikiError as e:
        if e.state != "not_set_up":
            raise
        return "まだ使う wiki を決めていないので、設定の画面を出す。人が画面で決めれば、読めるようになる\n" + process.show(server.PANEL, browser=not args.no_open, project=setup.project_root(Path.cwd()))
    place = f"/{wikis.place_of(session).id}/"
    text = process.show(place + (f"page/{quote(short(page_path(args.page)))}" if args.page else ""), browser=not args.no_open)
    launcher.prepare()
    return text if args.clicked else f"{text}\n{launcher.hint()}"


def settings_page(args: argparse.Namespace) -> str:
    """人ごとの設定を変える画面。"""
    from llm_wiki.browse import process, server
    if reason := process.elsewhere():
        if args.panel:
            raise WikiError(reason)
        return f"{reason}。設定は、`wiki_admin.py settings` でも変えられる"
    here = setup.project_root(Path(args.folder or Path.cwd()))
    if args.panel:
        return process.panel(here)
    text = process.show(server.PANEL, browser=not args.no_open, project=here)
    with suppress(OSError, WikiError):  # 画面からアイコンを置けるように、支度だけしておく。できなくても、画面は使える
        launcher.prepare()
    return text


def run(session: Session, args: argparse.Namespace) -> str:
    if args.command in READS:
        session.require_readable(published=args.command in ("maintain", "lint"))
    if args.command == "search":
        words = report.clean_words(stdin_lines() if args.words == ["-"] else args.words)
        tags = [t.lower() for t in report.clean_words(args.tag)]
        with session.index() as index:
            hits, total = search.find(index, words, session.scope, session.config, session.now, args.top, tags)
            close = search.close_tags(index, tags) if tags and not hits else []
        return report.with_heading(session, search.render(hits, total, words, not (session.absent or session.hidden_pages), bool(tags), close) + report.forgotten(session), listed=bool(hits))
    if args.command == "show":
        return report.show(session, stdin_lines() if args.pages == ["-"] else args.pages)
    if args.command == "guide":
        return report.guide(session, args.name, args.asked)
    if args.command == "status":
        return report.status(session)
    if args.command == "save":
        if args.review and (args.file or anything_given()):  # 黙って無視すると、直しも公開したつもりになる
            raise WikiError("--review と下書きは、一緒に渡せない。公開するのは、審査に通った文章だけ。直しがあれば、--review を付けずに `save --id` で渡し、もう一度審査を受ける", state="errors")
        file = find_file(args.file) if args.file else None
        placed = draft.stamp(file) if file else None
        text = "" if args.review else draft.decode(file.read_bytes() if file else read_stdin(optional=bool(args.id)))
        reply = save.receive(session, text, args.id, args.by, args.maintain, args.review, args.reviewer, args.asked, args.pick, args.later, args.answered, args.unattended, placed, args.part)
        if file and not reply.unread:
            draft.clear(file, placed)
        # 同じコマンドをもう一度動かすと、別の下書きになったり、もう一度出したりするので、続きは番号で読む。読めなかったときだけは、番号では、前に受け取った分の返事になる
        args.again = f"save --id {reply.draft.id}" if reply.draft and not reply.unread else ""
        args.shown = reply.shown
        return reply.render()
    if args.command == "packet":
        text, args.again = save.packet(session, args.id, args.part, args.read)
        return text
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
        sub.add_argument("--wiki", default="", help="登録した wiki が 2 つ以上あるときに、このフォルダの設定と違う方を使う(URL かリポジトリの名前)")
        sub.add_argument("--asked", action="store_true", help="人に頼まれて使う(使わないと決めたフォルダや、頼んだときだけ書く設定でも動かす)")
        return sub

    p = add("search", "ページを探す")
    p.add_argument("words", nargs="*", help="探す語。`-` なら標準入力から 1 行に 1 つ読む。`--tag` だけなら、省ける")
    p.add_argument("--tag", action="append", default=[], metavar="タグ", help="このタグか、同じ名前のフォルダのページだけにする(2 つ以上付けると、全部に当てはまるもの)。語が無ければ、そのページの全部を出す")
    p.add_argument("--top", type=int)
    p = add("show", "ページか根拠を読む")
    p.add_argument("pages", nargs="+", help="common/build/foo の形。`-` なら標準入力から読む")
    p.add_argument("--quiet", action="store_true", help="手元の分だけを読み、ほかの書き込みのことも、人に聞くことも知らせない(審査するとき)")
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
    p.add_argument("--pick", nargs="*", metavar="パス", help="人が選んだ新しいページ。選ばれなかった分は取り消す")
    p.add_argument("--later", nargs="?", const="", metavar="迷った所", help="人が答えられないので、答えをもらうまで、公開せずに残す。中身に迷った所を、1 行で添える")
    p.add_argument("--answered", action="store_true", help="迷った所の答えをもらった。`--id` の下書きを、直した区切りと一緒に進める")
    p.add_argument("--unattended", action="store_true", help="人が見ていない実行で書いている(履歴に残る。Claude Code の `-p` と GitHub Actions では、付けなくても分かる)")
    p = add("packet", "審査する中身を読む")
    p.add_argument("id")
    p.add_argument("--read", default="", metavar="印", help="どの束の続きか。前の部の終わりに、続きを読むコマンドと一緒に出る")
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
    p = add("settings", "人が設定する画面を開く(使い始める・wiki を足す・書き方・使う所・プロジェクト)")
    p.add_argument("--no-open", action="store_true", help="ブラウザを開かず、URL だけを出す")
    p.add_argument("--folder", default="", help="「プロジェクトで使う」に入れておくフォルダ(省くと、今いる所)")
    p.add_argument("--panel", action="store_true", help=argparse.SUPPRESS)
    p = add("browse", "人がブラウザで読むための画面を開く")
    p.add_argument("page", nargs="?", default="", help="最初に開くページ(省くと、入口)")
    p.add_argument("--no-open", action="store_true", help="ブラウザを開かず、URL だけを出す")
    p.add_argument("--stop", action="store_true", help="裏で動いているサーバーを止める")
    p.add_argument("--serve", default="", help=argparse.SUPPRESS)
    p.add_argument("--clicked", action="store_true", help=argparse.SUPPRESS)  # アイコンから開いた。返事を読む人がいないので、開けなければ、いつも失敗として終わる
    return top


def keep_words(argv: list[str]) -> list[str]:
    """`search -lfoo` の `-lfoo` のような探す語を、オプションと取り違えない。"""
    if argv[:1] != ["search"] or "--" in argv:
        return argv
    options, words, rest = [], [], iter(argv[1:])
    for arg in rest:
        if arg == "--asked":
            options.append(arg)
        elif re.match(r"--(?:top|part|wiki|tag)(?:=|$)", arg):
            options += [arg, *([] if "=" in arg else [v for v in [next(rest, None)] if v is not None])]
        else:
            (options if arg in ("-h", "--help") else words).append(arg)
    return ["search", *options, "--", *words]


def main(argv: list[str] | None = None) -> int:
    setup_streams()
    args = parser().parse_args(keep_words(sys.argv[1:] if argv is None else argv))
    args.again, args.shown = "", lambda: None
    session = None
    launcher.remember()
    try:
        with plain_failures():
            if args.command == "settings":
                text = settings_page(args)
            elif args.command == "browse":
                text = browse(args)
            else:
                session = open_session(args)
                # 使わないと決めたフォルダでは、頼まれた印が無いと、続きのコマンドも、審査する AI のコマンドも止まる
                session.picked = (f" --wiki {args.wiki}" if args.wiki else "") + (" --asked" if args.asked and session.rule.get("off") else "")
                if session.picked:
                    session.notes.append(f"この後に動かすコマンドにも、`{session.picked.strip()}` を付ける")
                text = run(session, args)
        if emit(text, args.part, args.again, session.notes if session else [], session.told if session else []):
            args.shown()
        return 0
    except WikiError as e:
        # 途中で止まっても、ほかの書き込みがどうなったかは伝える(もう一度は出ない)
        emit("\n".join([f"state: {e.state}", "", str(e), *(["", "人に頼まれた作業でなければ、何も言わずに元の作業を続ける"] if e.state == "git_error" else [])]),
             notes=session.notes if session else [])
        # 設定が無い・直して渡し直す・もう済んでいる、は失敗ではない
        return 0 if not getattr(args, "clicked", False) and e.state in ("not_set_up", "errors", "conflict", "stopped", "rewritten", "busy", "published", "pending", "queued", "off") else 1


if __name__ == "__main__":
    sys.exit(main())
