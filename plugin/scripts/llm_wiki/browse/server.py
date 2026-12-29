"""閲覧のサーバー。この PC の中(127.0.0.1)だけで待つ。ページと根拠は読むだけで、何かを変えるのは /api/settings だけ(settings.handle に並べたこと: 人ごとの設定、wiki の登録と外すこと・最初の中身・scope・決まりの公開、書き直された履歴に合わせること、プロジェクトのファイル、アイコン)。

守る相手は、同じブラウザで開いている、よそのサイトと、この PC のほかの利用者。要求は、どの URL でも、Handler._refusal を通ってから中へ入る。
守れないのは、Linux と macOS で、ブラウザを起動するコマンドの引数を、ほかの利用者が見て、ブラウザより先に切符を使ったとき(ファイルで渡すと、隠しフォルダを読めない形で入れたブラウザで開けなくなる)。
"""
from __future__ import annotations

import hashlib
import hmac
import io
import json
import os
import re
import secrets
import socket
import string
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from socketserver import TCPServer, ThreadingMixIn
from typing import Callable
from urllib.parse import parse_qsl, unquote

from ..common import PLUGIN_ROOT, WikiError

HOST = "127.0.0.1"
# 要求の行とヘッダーの合計。ブラウザは、127.0.0.1 の別のポートのアプリが置いた Cookie も全部付けるので、小さくすると開けない PC が出る
MAX_HEAD = 64 * 1024
HEAD_SECONDS = 10  # 要求を受け取り終わるまで。少しずつ送られても延びない
SEND_SECONDS = 30
MAX_CONNECTIONS = 32
# これだけ使われなければ、自分で終わる
IDLE_SECONDS = 12 * 60 * 60
KEEP_SECONDS = 2
TICKET_SECONDS = 60
TOKEN_HEADER = "X-Llm-Wiki"
TICKET_HEADER = "X-Llm-Wiki-Ticket"
CHANGE_HEADER = "X-Llm-Wiki-Change"  # 変えたい設定。本文は読まない作りなので、ヘッダーで受け取る(符号にした JSON)
# ほかのアプリの枠の中にも出せる、ただ 1 つの画面(Copilot の canvas)。枠の中では、開くコマンドが渡した切符が無ければ、何も見せず、何も変えられない
PANEL = "/app/settings.html"

# 要求の URL に使える字。ブラウザは、場所の `[` `]` `|` と、`?` の後ろの見える ASCII を、符号にせずに送る
_PATH_CHARS = frozenset(string.ascii_letters + string.digits + "._~!$&'()*+,;=:@%/|[]-")
_QUERY_CHARS = frozenset(map(chr, range(ord("!"), ord("~") + 1))) - {"#"}
_TICKET_RE = re.compile(r"([0-9]{10,12})\.([A-Za-z0-9_-]{22})\.([0-9a-f]{64})\Z")
_NONCE_RE = re.compile(r"[A-Za-z0-9_-]{22}\Z")

HEADERS = (
    ("Content-Security-Policy", "; ".join((
        "default-src 'none'", "script-src 'self'", "style-src 'self'", "img-src 'self'", "connect-src 'self'", "base-uri 'none'", "form-action 'none'", "frame-ancestors 'none'",
        "require-trusted-types-for 'script'", "trusted-types llm-wiki"))),  # llm-wiki は、図の計算をする Worker を作るときだけに使う名前
    ("X-Content-Type-Options", "nosniff"),
    ("X-Frame-Options", "DENY"),
    ("Referrer-Policy", "no-referrer"),
    ("Cross-Origin-Opener-Policy", "same-origin"),
    ("Cross-Origin-Embedder-Policy", "require-corp"),
    ("Cross-Origin-Resource-Policy", "same-origin"),
    ("Origin-Agent-Cluster", "?1"),
    ("Permissions-Policy", "camera=(), display-capture=(), geolocation=(), microphone=(), payment=(), usb=(), serial=(), hid=(), bluetooth=(), midi=()"),
    ("Cache-Control", "no-store"),
)
# mimetypes は、Windows ではレジストリを読むので使わない(.js が text/plain になっている PC がある)
PANEL_HEADERS = tuple((k, v.replace(" frame-ancestors 'none';", "")) for k, v in HEADERS if k != "X-Frame-Options")
KINDS = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".svg": "image/svg+xml"}
JSON = "application/json; charset=utf-8"
# 同じポートを前に使ったアプリが残した Service Worker は、画面を横取りする。その更新の確認に、登録を消すものを返す(この画面は Service Worker を使わない)
_SWEEP = b"""addEventListener("install", () => skipWaiting());
addEventListener("activate", e => e.waitUntil(registration.unregister().then(() => clients.matchAll({type: "window"})).then(all => Promise.all(all.map(c => c.navigate(c.url))))));
"""

# 名前と引数を受け取り、JSON にできる値か、できあがった JSON を返す
Answer = Callable[[str, dict[str, list[str]]], object]


# ---------------------------------------------------------------------------
# 秘密
# ---------------------------------------------------------------------------

def sign(secret: str, *parts: str) -> str:
    return hmac.new(secret.encode(), "\n".join(parts).encode(), hashlib.sha256).hexdigest()


def same(given: str, right: str) -> bool:
    # ヘッダーは latin-1 で読まれる。ASCII に無い字の混ざった文字列を、そのまま compare_digest に渡すと例外になる
    return hmac.compare_digest(given.encode("latin-1", "replace"), right.encode())


def make_ticket(secret: str, use: str, seconds: int = TICKET_SECONDS) -> str:
    """1 回だけ使える切符。秘密を知っていれば、サーバーに聞かずに作れる。use は、開く(open)か止める(stop)。"""
    until, nonce = str(int(time.time()) + seconds), secrets.token_urlsafe(16)
    return f"{until}.{nonce}.{sign(secret, use, until, nonce)}"


# ---------------------------------------------------------------------------
# 画面のファイル
# ---------------------------------------------------------------------------

def _nothing_to_change(asked: dict) -> object:
    raise WikiError("ここでは変えられない", state="not_found")


def _nothing_to_open() -> object:
    raise WikiError("ここからは開けない", state="not_found")


def load_assets(folder: Path = PLUGIN_ROOT / "browse") -> dict[str, tuple[bytes, str]]:
    """画面のファイルを、起動のときに全部読む。後から読むと、プラグインの更新の後で、新しい版と混ざる。URL からファイルの場所を作らずに済む。"""
    return {f"/app/{p.relative_to(folder).as_posix()}": (p.read_bytes(), KINDS[p.suffix]) for p in sorted(folder.rglob("*")) if p.suffix in KINDS}


# ---------------------------------------------------------------------------
# サーバー
# ---------------------------------------------------------------------------

class Server(ThreadingMixIn, HTTPServer):
    daemon_threads = True
    # Windows の SO_REUSEADDR は、ほかのプロセスが使っているポートでも開けてしまう(横取りすることも、されることもある)
    allow_reuse_address = os.name != "nt"
    allow_reuse_port = False
    request_queue_size = 64

    def __init__(self, port: int, assets: dict[str, tuple[bytes, str]], answer: Answer, idle: float = IDLE_SECONDS) -> None:
        self.assets = assets
        self.answer = answer
        self.change: Callable[[dict], object] = _nothing_to_change
        self.open: Callable[[], object] = _nothing_to_open  # 読む画面を、ブラウザで開く(枠の中の画面は、鍵を持つ窓を自分では開けない)
        self.secret = secrets.token_urlsafe(32)  # 起動するたびに作る。開くコマンドには、本人だけが読めるファイルで渡す
        self.token = secrets.token_urlsafe(32)   # 画面が要求に付ける。どのファイルにも書かない
        self.idle = idle
        self.opened = 0                          # 画面が、切符を使って開いた回数
        self.failing: Callable[[], bool] = lambda: False  # wiki を読めないか、最新を取り込めない
        self.keep: Callable[[], None] = lambda: None      # KEEP_SECONDS ごとに呼ぶ
        self._kept = time.monotonic()
        self._used: dict[str, int] = {}
        self._guard = threading.Lock()
        self._slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
        self._quiet = 0.0
        self._ticked = time.monotonic()
        super().__init__((HOST, port), Handler)
        self.authority = f"{HOST}:{self.server_address[1]}"
        self.origin = f"http://{self.authority}"

    def server_bind(self) -> None:
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        TCPServer.server_bind(self)  # HTTPServer の方は、名前を引きに行って待たされることがある
        self.server_name, self.server_port = self.server_address[:2]

    def process_request(self, request: socket.socket, client_address: object) -> None:
        if not self._slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._slots.release()
            raise

    def process_request_thread(self, request: socket.socket, client_address: object) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()

    def handle_error(self, request: object, client_address: object) -> None:
        """既定では標準エラーに書く。途中で閉じられた接続のことなので、残さない。"""

    def used(self) -> None:
        self._quiet = 0.0

    def service_actions(self) -> None:
        """serve_forever が、見回るたびに呼ぶ。眠っていた時間は数えない(PC を起こした直後に終わらないように)。"""
        now = time.monotonic()
        self._quiet, self._ticked = self._quiet + min(now - self._ticked, 5.0), now
        if now - self._kept > KEEP_SECONDS:
            self._kept = now
            self.keep()
        if self._quiet > self.idle:
            self._quiet = 0.0
            self.end()

    def end(self) -> None:
        """serve_forever と同じスレッドから shutdown を呼ぶと、互いに待って止まる。"""
        threading.Thread(target=self.shutdown, daemon=True).start()

    def redeem(self, ticket: str, use: str) -> bool:
        m = _TICKET_RE.match(ticket)
        if not m or not same(m[3], sign(self.secret, use, m[1], m[2])):
            return False
        with self._guard:
            now = time.time()
            self._used = {nonce: until for nonce, until in self._used.items() if until > now}
            if int(m[1]) <= now or m[2] in self._used:
                return False
            self._used[m[2]] = int(m[1])
        return True


class Handler(BaseHTTPRequestHandler):
    """1 本の接続で、1 回だけ答える。続きの要求も、本文も読まない(本文を次の要求と取り違えないため)。"""

    server: Server

    def handle(self) -> None:
        head = self._receive()
        if head:
            self.rfile.close()
            self.rfile = io.BytesIO(head)
            self.handle_one_request()

    def _receive(self) -> bytes:
        data, until = bytearray(), time.monotonic() + HEAD_SECONDS
        try:
            while b"\r\n\r\n" not in data:
                left = until - time.monotonic()
                if left <= 0 or len(data) > MAX_HEAD:
                    return b""
                self.connection.settimeout(left)
                chunk = self.connection.recv(8192)
                if not chunk:
                    return b""
                data += chunk
            self.connection.settimeout(SEND_SECONDS)
        except OSError:
            return b""
        head, _, rest = bytes(data).partition(b"\r\n\r\n")
        return b"" if rest or len(head) > MAX_HEAD else head + b"\r\n\r\n"

    # -- 断る

    def parse_request(self) -> bool:
        if not super().parse_request():
            return False
        status = self._refusal()
        if status:
            self._send(status)
        return not status

    def _refusal(self) -> int:
        """断るなら、その番号。通してよければ 0。"""
        if self.request_version not in ("HTTP/1.0", "HTTP/1.1"):
            return 400  # HTTP/0.9 には Host が無い
        heads = self.headers
        # よそのサイトの名前で 127.0.0.1 に来させる手口は、ここでしか止まらない(Origin も Sec-Fetch-* も付かない)
        if heads.get_all("Host") != [self.server.authority]:
            return 421
        if heads.get_all("Transfer-Encoding") or any(v.strip() != "0" for v in heads.get_all("Content-Length", [])):
            return 413
        if self.command not in ("GET", "POST"):
            return 405
        path, _, query = self.path.partition("?")
        if not path.startswith("/") or path.startswith("//") or not _PATH_CHARS.issuperset(path) or not _QUERY_CHARS.issuperset(query):
            return 400
        if any(v != self.server.origin for v in heads.get_all("Origin", [])):
            return 403
        api = path.startswith("/api/")
        # 画面そのものには秘密が無いので、ほかのアプリやブックマークから開くのは通す(枠の中に開くのは通さない)
        opening = not api and heads.get("Sec-Fetch-Mode") == "navigate" and heads.get("Sec-Fetch-Dest") in (("document", "iframe") if path == PANEL else ("document",))
        if heads.get("Sec-Fetch-Site", "same-origin") != "same-origin" and not opening:
            return 403
        known = same(heads.get(TOKEN_HEADER, ""), self.server.token)
        if self.command == "POST":
            return 0 if self._may_post(path, known) else 401
        return 401 if api and path != "/api/ping" and not known else 0

    def _may_post(self, path: str, known: bool) -> bool:
        ticket = self.headers.get(TICKET_HEADER, "")
        mine = self.headers.get("Origin") is not None  # 違う値なら、もう断ってある
        if path == "/api/session":
            return mine and self.server.redeem(ticket, "open")
        if path in ("/api/settings", "/api/open"):
            return mine and known
        return path == "/api/stop" and (mine and known or self.server.redeem(ticket, "stop"))

    # -- 答える

    def do_POST(self) -> None:
        if self.path == "/api/stop":
            self._json({})
            self.server.end()
            return
        self.server.used()
        if self.path == "/api/settings":
            self._answer(lambda: self.server.change(self._asked()))
            return
        if self.path == "/api/open":
            self._answer(self.server.open)
            return
        self.server.opened += 1
        self._json({"token": self.server.token})

    def do_GET(self) -> None:
        path, _, query = self.path.partition("?")
        if self.headers.get("Service-Worker") == "script":
            self._send(200, _SWEEP, KINDS[".js"])
        elif path == "/api/ping":  # 状態のファイルにあるポートで答えたのが、本当に自分かを、秘密を送らずに確かめるためのもの。使った数には入れない
            nonce = query.removeprefix("n=")
            self._send(*((200, f"{sign(self.server.secret, 'ping', nonce)} {self.server.opened} {int(self.server.failing())}".encode()) if _NONCE_RE.match(nonce) else (400,)))
        elif path in self.server.assets:
            self._send(200, *self.server.assets[path])
        elif path.startswith("/api/"):
            self.server.used()
            self._api(path, query)
        elif path.startswith(("/app/", "/.")) or path == "/favicon.ico":
            self._send(404)
        else:
            self._send(200, *self.server.assets["/app/index.html"])

    def _asked(self) -> dict:
        asked = json.loads(unquote(self.headers.get(CHANGE_HEADER, ""), errors="strict"))
        if not isinstance(asked, dict):
            raise ValueError("組ではない")
        return asked

    def _api(self, path: str, query: str) -> None:
        def answer() -> object:
            args: dict[str, list[str]] = {}
            for name, value in parse_qsl(query, keep_blank_values=True, max_num_fields=100):
                args.setdefault(name, []).append(value)
            return self.server.answer(unquote(path[len("/api/"):]), args)
        self._answer(answer)

    def _answer(self, answer: Callable[[], object]) -> None:
        try:
            self._json(answer())
        except WikiError as e:
            self._json({"message": str(e), "state": e.state}, {"not_found": 404, "conflict": 409}.get(e.state, 400))
        except (ConnectionError, TimeoutError):  # 画面が、先に閉じた
            raise
        except Exception as e:  # noqa: BLE001 中で起きたことの詳しい中身は、画面に返さずに、記録に残す
            if sys.stderr:
                traceback.print_exc()
            self._json({"message": "サーバーの中で失敗しました"}, 400 if isinstance(e, ValueError) else 500)

    def _json(self, value: object, status: int = 200) -> None:
        body = value if isinstance(value, bytes) else json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8", "replace")
        self._send(status, body, JSON)

    def _send(self, status: int, body: bytes = b"", kind: str = "text/plain; charset=utf-8") -> None:
        self.request_version = "HTTP/1.0"  # 0.9 のままだと、ヘッダーが付かない
        self.send_response_only(status)    # send_response は、Python の版も教える
        for name, value in (*(PANEL_HEADERS if getattr(self, "path", "") == PANEL and status == 200 else HEADERS), ("Content-Type", kind), ("Content-Length", str(len(body))), ("Connection", "close")):
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def send_error(self, code: int, message: str | None = None, explain: str | None = None) -> None:
        """既定の画面は、受け取った字を写した HTML で、守りのヘッダーも付かない。"""
        self._send(int(code))

    def log_message(self, format: str, *args: object) -> None:
        """窓の無い起動では sys.stderr が無いことがあり、既定のままだと、答える前に例外で止まる。"""
