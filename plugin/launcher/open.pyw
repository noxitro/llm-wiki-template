"""LLM Wiki をブラウザで開く。AI は使わない。

~/.llm-wiki/ に写して使う、動かない入口。プラグインの置き場所は更新で変わるので、開くたびに探す。
プラグインの部品は使わず、これ 1 つで動く(部品の場所が分からないときに動くものなので)。
引数は、そのまま `wiki.py browse` に渡す(`--stop` で、裏のサーバーを止める)。
"""
import html
import json
import os
import re
import runpy
import sys
import traceback
import webbrowser
from pathlib import Path

# 中身を変えたら上げる。手元の写しは、番号が大きいものにだけ置き換わる(ハーネスごとに違う版が入っていても、互いに書き戻さない)
OPENER = 1

NAME = "llm-wiki"
HERE = Path(__file__).resolve().parent
HOME = Path(os.path.expanduser("~"))
CLAUDE = Path(os.environ.get("CLAUDE_CODE_PLUGIN_CACHE_DIR") or Path(os.environ.get("CLAUDE_CONFIG_DIR") or HOME / ".claude") / "plugins")
COPILOT = Path(os.environ.get("COPILOT_HOME") or HOME / ".copilot")


def load(path):
    text = Path(path).read_text(encoding="utf-8-sig")
    return json.loads(re.sub(r"(?m)^\s*//.*$", "", text))  # Copilot の config.json は、先頭に // の行がある


def version(root):
    """閲覧できるプラグインの版。同じ名前の別のプラグインや、閲覧が入る前の版なら None。"""
    manifest = load(root / ".claude-plugin" / "plugin.json")
    if manifest["name"] != NAME or not (root / "scripts" / "llm_wiki" / "browse" / "__init__.py").is_file():
        return None
    return tuple(int(n) for n in re.findall(r"\d+", str(manifest.get("version", "")))[:3])


# どこを探すか。(確かさ, フォルダ) を返す。ハーネスの記録は公開された形ではないので、形が変わったら、その 1 つだけを諦める
def from_claude_folder():
    """手元のフォルダを marketplace にしているとき。Claude Code は、写しではなく、元のフォルダから読む。"""
    for market, known in load(CLAUDE / "known_marketplaces.json").items():
        if known["source"]["source"] == "directory" and f"{NAME}@{market}" in load(CLAUDE / "installed_plugins.json")["plugins"]:
            top = Path(known["source"]["path"])
            for item in load(top / ".claude-plugin" / "marketplace.json")["plugins"]:
                if item["name"] == NAME:
                    yield 4, top / item["source"]


def from_claude():
    for key, entries in load(CLAUDE / "installed_plugins.json")["plugins"].items():
        if key.partition("@")[0] == NAME:
            yield from ((3, e["installPath"]) for e in entries)


def from_copilot():
    """デスクトップの app も、同じ場所を使う。"""
    yield from ((3, e["cache_path"]) for e in load(COPILOT / "config.json")["installedPlugins"] if e["name"] == NAME and e.get("enabled", True))


def from_seen():
    """wiki.py が動いた所と、その隣の版(Claude Code は cache/<marketplace>/<プラグイン>/<版>/ に置く)。"""
    for seen in load(HERE / "launcher.json")["roots"]:
        yield 2, seen
        yield from ((2, p) for p in Path(seen).parent.glob("*"))


def from_leftovers():
    yield from ((1, p) for p in CLAUDE.glob(f"cache/*/{NAME}/*"))
    yield from ((1, p) for p in CLAUDE.glob(f"marketplaces/{NAME}/plugin"))
    yield from ((1, p) for p in COPILOT.glob(f"installed-plugins/*/{NAME}*"))


BROKEN = (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError)


def find():
    best = None
    for source in (from_claude_folder, from_claude, from_copilot, from_seen, from_leftovers):
        try:
            found = []
            for item in source():
                found.append(item)
        except BROKEN:
            pass  # 途中まで見つけた分は使う
        for sure, path in found:
            try:
                root = Path(path)
                number = version(root)
                if number is None:
                    continue
                rank = 0 if (root / ".orphaned_at").exists() else sure, number
            except BROKEN:
                continue
            if best is None or rank > best[0]:
                best = rank, root
    return best and best[1]


def tell(title, text):
    """窓が無いので、エラーもブラウザの 1 ページで見せる。"""
    page = HERE / "open-error.html"
    page.write_text(f"<!doctype html><html lang=ja><meta charset=utf-8><title>{html.escape(title)}</title>"
                    f"<body style='font:16px/1.8 system-ui;max-width:44em;margin:3em auto;padding:0 1em'><h1>{html.escape(title)}</h1>"
                    f"<pre style='white-space:pre-wrap'>{html.escape(text)}</pre>", encoding="utf-8")
    webbrowser.open(page.as_uri())


def main():
    # 引数を付けて動かすのは、人か AI がコマンドとして呼んだとき。返事を、そのまま出す
    clicked = sys.stdout is None or not (sys.argv[1:] or sys.stdout.isatty())
    if clicked:
        # ダブルクリックでは出力先が無い(pythonw では None で、標準の http.server は、書こうとして落ちる)
        log = os.open(HERE / "open.log", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)  # 開くための切符が書かれることがある
        sys.stdout = sys.stderr = open(log, "w", encoding="utf-8", errors="replace", buffering=1)
    os.chdir(HERE)  # プラグインの中にいると、Windows では Copilot が更新できなくなる
    if HERE != (HOME / ".llm-wiki").resolve():  # ~/.llm-wiki を、ほかの場所へのリンクにしている人がいる
        os.environ.setdefault("LLM_WIKI_HOME", str(HERE.parent))
    try:
        path = load(HERE / "launcher.json")["path"]
        if sys.platform == "darwin" and path:  # Finder から開くと PATH が最小限で、Homebrew の git が見つからない
            os.environ["PATH"] = path
    except BROKEN:
        pass
    if sys.version_info < (3, 10):
        tell("Python が古くて開けません", f"Python 3.10 以上が要ります(今は {sys.version.split()[0]}: {sys.executable})。")
        return 1
    root = find()
    if root is None:
        tell("LLM Wiki のプラグインが見つかりません",
             "Claude Code か GitHub Copilot に、プラグイン llm-wiki(1.1.0 以上)を入れてください。\n"
             "入れてあるのにこの画面が出るときは、AI に「wiki をブラウザで開いて」と一度頼むと、場所を覚え直します。")
        return 1
    print("使うプラグイン:", root)
    entry = root / "scripts" / "wiki.py"
    sys.argv = [str(entry), "browse", *(["--clicked"] if clicked else []), *sys.argv[1:]]
    try:
        runpy.run_path(str(entry), run_name="__main__")
        return 0
    except SystemExit as e:
        if e.code in (None, 0):
            return 0
        if isinstance(e.code, str):
            print(e.code)
    except BaseException:
        traceback.print_exc()
    if clicked:
        text = (HERE / "open.log").read_text(encoding="utf-8", errors="replace")[-4000:]
        tell("wiki を開けませんでした", re.sub(r"(?m)^(state|使うプラグイン): .*\n+", "", text).strip())
    return 1


if __name__ == "__main__":
    sys.exit(main())
