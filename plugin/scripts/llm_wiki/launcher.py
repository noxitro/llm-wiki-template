"""AI を通さずに wiki を開く入口を、この PC に置く。

    ~/.llm-wiki/open.pyw       動かない入口。プラグインの場所は更新で変わるので、開くたびに探す(原本は `launcher/open.pyw`)
    ~/.llm-wiki/launcher.json  その手がかり。プラグインが動いた場所と、使う Python
    「LLM Wiki」               open.pyw を指すアイコン。人が頼んだときだけ置く。Windows はスタートメニューとデスクトップ、macOS は ~/Applications、Linux はアプリの一覧
"""
from __future__ import annotations

import ctypes
import os
import plistlib
import re
import shlex
import shutil
import struct
import subprocess
import sys
import uuid
from contextlib import suppress
from pathlib import Path

from .common import PLUGIN_ROOT, WikiError, home, patiently, read_json, write_json

NAME = "LLM Wiki"
SOURCE = PLUGIN_ROOT / "launcher" / "open.pyw"
WINDOWS, MAC = os.name == "nt", sys.platform == "darwin"
APP_ID = "local.llm-wiki.open"


def folder() -> Path:
    return home() / ".llm-wiki"


def opener() -> Path:
    return folder() / "open.pyw"


def command() -> str:
    """端末で動かすときの 1 行。`~` は、PowerShell が開かずに渡すことがあるので使わない。"""
    return f'{"python" if WINDOWS else "python3"} "{opener()}"'


def _number(path: Path) -> int:
    try:
        found = re.search(r"^OPENER = (\d+)", path.read_text(encoding="utf-8"), re.MULTILINE)
    except (OSError, UnicodeDecodeError):
        return 0
    return int(found[1]) if found else 0


# ---------------------------------------------------------------------------
# 手がかりを残す
# ---------------------------------------------------------------------------

def _python() -> str:
    """アイコンが指す Python。venv の中でも、もとの Python にする(venv は、プロジェクトと一緒に消える)。リンクは、たどらない(版の入らないパスのほうが、更新の後も使える)。"""
    exe = Path(getattr(sys, "_base_executable", None) or sys.executable)
    windowless = exe.with_name("pythonw.exe")
    return str(windowless if WINDOWS and os.path.lexists(windowless) else exe)


def remember() -> None:
    """入口を置いてあれば、手がかりを今のものにする。プラグインのどのコマンドからも呼ぶので、変わったときだけ書き、失敗しても、本来の仕事は止めない。"""
    with suppress(OSError, ValueError, TypeError, WikiError, subprocess.SubprocessError):
        if not opener().exists():
            return
        path = folder() / "launcher.json"
        try:
            old = read_json(path)
        except WikiError:
            old = None
        old = old if isinstance(old, dict) else {}
        seen, root = old.get("roots"), str(PLUGIN_ROOT)
        roots = [r for r in seen if isinstance(r, str)] if isinstance(seen, list) else []
        # 使える間は変えない(2 つのハーネスが別の Python で動かしても、交互に書き換え合わない)
        python = old.get("python") if isinstance(old.get("python"), str) and os.path.lexists(old["python"]) else _python()
        search = old["path"] if isinstance(old.get("path"), str) else ""  # Finder から開くと PATH が最小限で、git が見つからない
        if MAC and not (search and shutil.which("git", path=search)):
            search = os.environ.get("PATH", "")
        new = {"roots": roots if root in roots else [root, *filter(os.path.isdir, roots)][:5], "python": python, "path": search}
        if new != old:
            write_json(path, new)
        if _number(SOURCE) > _number(opener()):
            _copy(SOURCE, opener())
        if old.get("python") not in (None, python):  # Python を入れ直すと、前のアイコンは何も開けなくなる
            for place in placed():
                _make(place, Path(python))


def _copy(source: Path, target: Path) -> None:
    fresh = target.with_name(f"{target.name}.{os.getpid()}.tmp")
    shutil.copyfile(source, fresh)
    patiently(lambda: os.replace(fresh, target))


def prepare() -> None:
    """アイコンの無い入口(open.pyw)を置く。"""
    folder().mkdir(parents=True, exist_ok=True)
    if _number(SOURCE) > _number(opener()):
        _copy(SOURCE, opener())
    remember()


# ---------------------------------------------------------------------------
# アイコン
# ---------------------------------------------------------------------------

def places() -> list[tuple[Path, str]]:
    """アイコンを置く場所と、人に伝えるときの呼び名。"""
    apart = home() if os.environ.get("LLM_WIKI_HOME") else None  # 試すときに、本物のデスクトップには置かない
    if WINDOWS:
        found = [("A77F5D77-2E2B-44C3-A6A2-ABA601054A51", "Programs", "スタートメニュー"), ("B4BFCC3A-DB2C-424C-B029-7FE99A87C641", "Desktop", "デスクトップ")]
        return [((apart / name if apart else _known_folder(guid)) / f"{NAME}.lnk", called) for guid, name, called in found]
    if MAC:
        return [(home() / "Applications" / f"{NAME}.app", "ホームの「アプリケーション」")]
    data = home() / ".local" / "share" if apart or not os.environ.get("XDG_DATA_HOME") else Path(os.environ["XDG_DATA_HOME"])
    return [(data / "applications" / "llm-wiki.desktop", "アプリの一覧")]


def _ours(path: Path) -> bool:
    """同じ名前の、別のものには触らない。"""
    if MAC:
        with suppress(OSError, ValueError, plistlib.InvalidFileException):
            return plistlib.loads((path / "Contents" / "Info.plist").read_bytes()).get("CFBundleIdentifier") == APP_ID
        return False
    with suppress(OSError):
        raw = path.read_bytes()
        return "open.pyw".encode("utf-16-le") in raw or b"open.pyw" in raw
    return False


def placed() -> list[Path]:
    return [path for path, _ in places() if _ours(path)]


def put() -> None:
    """アイコンを置く。置いてあれば、作り直す。"""
    taken = [str(path) for path, _ in places() if path.exists() and not _ours(path)]
    if taken:
        raise WikiError(f"同じ名前の別のものがあるので、置かない: {'、'.join(taken)}。名前を変えるか、消してもらう")
    prepare()
    python = Path(read_json(folder() / "launcher.json")["python"])
    try:
        for path, _ in places():
            path.parent.mkdir(parents=True, exist_ok=True)
            _make(path, python)
    except (ValueError, subprocess.SubprocessError) as e:
        raise WikiError(f"アイコンを作れなかった: {e}。端末で `{command()}` を動かせば、開ける") from e


def remove() -> list[Path]:
    found = placed()
    for path in found:
        shutil.rmtree(path) if path.is_dir() else path.unlink()
    return found


def _make(path: Path, python: Path) -> None:
    if WINDOWS:
        icon = folder() / "icon.ico"
        _copy(PLUGIN_ROOT / "launcher" / "icon.ico", icon)  # プラグインの中を指すと、更新で消える
        path.write_bytes(_link(python, opener(), icon))
    elif MAC:
        _app(path, python, opener())
    else:
        icon = folder() / "icon.svg"
        _copy(PLUGIN_ROOT / "browse" / "icon.svg", icon)
        path.write_text(_desktop(python, opener(), icon), encoding="utf-8")


def _known_folder(guid: str) -> Path:
    """デスクトップは、OneDrive などに移してあることがあるので、Windows に聞く。"""
    shell32, ole32, found = ctypes.WinDLL("shell32"), ctypes.WinDLL("ole32"), ctypes.c_wchar_p()
    shell32.SHGetKnownFolderPath.argtypes = [ctypes.c_char_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_wchar_p)]
    # 0x4000: 実際にあるかを確かめない。つながっていない共有フォルダや、外した OneDrive を指していると、確かめる方は失敗する
    if shell32.SHGetKnownFolderPath(uuid.UUID(guid).bytes_le, 0x4000, None, ctypes.byref(found)):
        raise WikiError(f"スタートメニューかデスクトップの場所が、Windows から返ってこない。端末で `{command()}` を動かせば、開ける")
    path = Path(found.value)
    ole32.CoTaskMemFree(found)
    return path


def _ids(path: str) -> bytes:
    """パスの、エクスプローラーの中での番号。取れなければ空(パスだけでも動く)。"""
    shell32, ole32, found = ctypes.WinDLL("shell32"), ctypes.WinDLL("ole32"), ctypes.c_void_p()
    shell32.SHParseDisplayName.argtypes = [ctypes.c_wchar_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p), ctypes.c_ulong, ctypes.c_void_p]
    shell32.SHParseDisplayName.restype = ctypes.c_long
    shell32.ILGetSize.argtypes, shell32.ILGetSize.restype = [ctypes.c_void_p], ctypes.c_uint
    ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    ole32.CoInitializeEx(None, 2)
    if shell32.SHParseDisplayName(path, None, ctypes.byref(found), 0, None):
        return b""
    try:
        return ctypes.string_at(found, shell32.ILGetSize(found))
    finally:
        ole32.CoTaskMemFree(found)


def _link(python: Path, script: Path, icon: Path) -> bytes:
    """.lnk の中身(公開の仕様 MS-SHLLINK)。.pyw や .cmd を直接置くと、関連付けが無い PC では開かず、黒い窓も出る。"""
    def counted(text: str) -> bytes:
        raw = text.encode("utf-16-le")
        return struct.pack("<H", len(raw) // 2) + raw
    target, ids = str(python), _ids(str(python))
    wide = target.encode("utf-16-le")
    if len(wide) > 518:
        raise ValueError("Python のパスが長すぎる(259 文字まで)")
    # 文字は Unicode / リンク先の詳細なし / 環境変数の形のパスあり / それを先に使う / 説明 / 作業フォルダ / 引数 / アイコン / 番号
    flags = 0x80 | 0x100 | 0x200 | 0x2000000 | 0x4 | 0x10 | 0x20 | 0x40 | (0x1 if ids else 0)
    header = struct.pack("<I16sII24xIiIHHII", 0x4C, uuid.UUID("00021401-0000-0000-C000-000000000046").bytes_le, flags, 0x20, 0, 0, 1, 0, 0, 0, 0)
    texts = [counted("チームの wiki をブラウザで開く"), counted(str(script.parent)), counted(f'"{script}"'), counted(str(icon))]
    block = struct.pack("<II", 0x314, 0xA0000001) + target.encode("mbcs", "replace")[:259].ljust(260, b"\0") + wide.ljust(520, b"\0")
    return b"".join([header, struct.pack("<H", len(ids)) + ids if ids else b"", *texts, block, bytes(4)])


def _script(python: Path, script: Path) -> str:
    line = f"{shlex.quote(str(python))} {shlex.quote(str(script))} > /dev/null 2>&1 &"
    return 'do shell script "' + line.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _app(app: Path, python: Path, script: Path) -> None:
    """macOS の標準の道具で、小さなアプリを作る。Terminal の窓も出ない。"""
    def tool(*args: str) -> None:
        subprocess.run(args, check=True, capture_output=True, timeout=60)
    if app.exists():
        shutil.rmtree(app)
    tool("/usr/bin/osacompile", "-o", str(app), "-e", _script(python, script))
    info = app / "Contents" / "Info.plist"
    data = {**plistlib.loads(info.read_bytes()), "CFBundleIdentifier": APP_ID, "CFBundleName": NAME, "LSUIElement": True}  # Dock に出さない
    info.write_bytes(plistlib.dumps(data))
    tool("/usr/bin/codesign", "--force", "--sign", "-", str(app))  # 中身を変えると、できたときの署名が合わなくなる


def _exec(arg: str) -> str:
    """Desktop Entry の Exec の引数。引用の規則、文字列の規則、% の規則の順に掛ける。"""
    return '"' + re.sub(r'(["`$\\])', r"\\\1", arg).replace("\\", "\\\\").replace("%", "%%") + '"'


def _desktop(python: Path, script: Path, icon: Path) -> str:
    return (f"[Desktop Entry]\nType=Application\nVersion=1.0\nName={NAME}\nComment=Browse the team wiki\nComment[ja]=チームの wiki をブラウザで開く\n"
            f"Exec={_exec(str(python))} {_exec(str(script))}\nIcon={icon}\nTerminal=false\nCategories=Development;Documentation;\nStartupNotify=false\n")


def hint() -> str:
    """次から、AI を使わずに開く方法。"""
    where: list[str] = []
    with suppress(OSError, WikiError):  # 開くことはできているので、ここで失敗にしない
        where = [called for path, called in places() if _ours(path)]
    if where:
        return f"次からは、{'か'.join(where)}の「{NAME}」で開ける(AI を使わない)"
    return f"次からは、端末で `{command()}` を動かしても開ける(AI を使わない)。ダブルクリックで開くアイコンも、wiki-setup スキルの `launcher` で置ける"
