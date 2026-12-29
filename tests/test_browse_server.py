"""閲覧のサーバーの守り。断る条件は、本物のソケットを使わずに 1 つずつ確かめる。"""
from __future__ import annotations

import io
import json
import os
import socket
import subprocess
import sys
import threading
import time
import unittest
from http.client import HTTPConnection
from unittest import mock
from urllib.parse import quote

import helpers  # noqa: F401  (部品を読める場所に加える)
from llm_wiki.browse import server
from llm_wiki.common import WikiError


class _Wire:
    """送られてくるバイト列と、返したバイト列だけを持つ、偽の接続。"""

    def __init__(self, data: bytes) -> None:
        self.incoming, self.sent = io.BytesIO(data), bytearray()

    def makefile(self, mode: str, buffering: int = -1) -> io.BytesIO:
        return io.BytesIO()

    def recv(self, size: int) -> bytes:
        return self.incoming.read(size)

    def sendall(self, data: bytes) -> None:
        self.sent += data

    def settimeout(self, seconds: float) -> None:
        pass


def answer(name: str, args: dict[str, list[str]]) -> object:
    if name == "boom":
        raise RuntimeError("C:/secret/place")
    if name == "lost":
        raise WikiError("ありません", state="not_found")
    return {"name": name, "args": args}


class Served(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = server.Server(0, server.load_assets(), answer)
        cls.host = cls.server.authority
        cls.known = {server.TOKEN_HEADER: cls.server.token}

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.server_close()

    def raw(self, data: bytes) -> tuple[int, dict[str, str], bytes]:
        """(番号、ヘッダー、本文)。何も返さずに切ったら、番号は 0。"""
        wire = _Wire(data)
        server.Handler(wire, ("127.0.0.1", 1), self.server)
        if not wire.sent:
            return 0, {}, b""
        head, _, body = bytes(wire.sent).partition(b"\r\n\r\n")
        first, *lines = head.decode("latin-1").split("\r\n")
        return int(first.split()[1]), dict(line.split(": ", 1) for line in lines), body

    def request(self, line: str = "GET / HTTP/1.1", heads: dict[str, str] | None = None, host: str | None = "") -> bytes:
        lines = [line, *([] if host is None else [f"Host: {host or self.host}"]), *(f"{k}: {v}" for k, v in (heads or {}).items())]
        return ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1")

    def status(self, *args: object, **kwargs: object) -> int:
        return self.raw(self.request(*args, **kwargs))[0]


class OpeningTest(Served):
    """画面のファイルには秘密が無いので、よそから開くのは通す。中に埋め込むのと、読み取るのは通さない。"""

    def fetch(self, site: str, mode: str, dest: str) -> dict[str, str]:
        return {"Sec-Fetch-Site": site, "Sec-Fetch-Mode": mode, "Sec-Fetch-Dest": dest}

    def test_open_from_anywhere(self) -> None:
        for site in ("none", "cross-site", "same-site", "same-origin"):
            for path in ("/", "/team/page/common/build/foo", "/team/search?q=[a]|{b}^\\"):
                with self.subTest(site=site, path=path):
                    self.assertEqual(self.status(f"GET {path} HTTP/1.1", self.fetch(site, "navigate", "document")), 200)

    def test_no_embedding(self) -> None:
        for site in ("cross-site", "same-site"):  # same-site は、127.0.0.1 の別のポートのアプリ
            for path, mode, dest in (("/", "navigate", "iframe"), ("/app/main.js", "no-cors", "script"), ("/app/app.css", "no-cors", "style"), ("/api/start", "cors", "empty"), ("/api/start", "navigate", "document")):
                with self.subTest(site=site, path=path, dest=dest):
                    self.assertEqual(self.status(f"GET {path} HTTP/1.1", {**self.fetch(site, mode, dest), **self.known}), 403)

    def test_only_the_settings_can_be_framed(self) -> None:
        """Copilot の canvas の中に出す、ただ 1 つの画面。"""
        frame = self.fetch("cross-site", "navigate", "iframe")
        status, heads, _ = self.raw(self.request(f"GET {server.PANEL} HTTP/1.1", frame))
        self.assertEqual((status, heads.get("X-Frame-Options")), (200, None))
        self.assertNotIn("frame-ancestors", heads["Content-Security-Policy"])
        self.assertIn("default-src 'none'", heads["Content-Security-Policy"])
        for path in ("/", "/app/main.js", "/app/none.html", "/api/settings"):
            self.assertEqual(self.status(f"GET {path} HTTP/1.1", {**frame, **self.known}), 403, path)

    def test_own_files(self) -> None:
        for name, kind in (("main.js", "text/javascript"), ("app.css", "text/css"), ("icon.svg", "image/svg+xml")):
            status, heads, body = self.raw(self.request(f"GET /app/{name} HTTP/1.1", self.fetch("same-origin", "cors", "script")))
            self.assertEqual((status, heads["Content-Type"].partition(";")[0], heads["Content-Length"]), (200, kind, str(len(body))))
        self.assertEqual(self.status("GET /app/main.js HTTP/1.1"), 200, "Sec-Fetch の無い、古いブラウザ")

    def test_guards_on_every_answer(self) -> None:
        for line, heads in (("GET / HTTP/1.1", {}), ("GET /app/none.js HTTP/1.1", {}), ("GET /api/start HTTP/1.1", {}), ("GET /api/boom HTTP/1.1", self.known), ("OPTIONS / HTTP/1.1", {})):
            got = self.raw(self.request(line, heads))[1]
            for name, value in server.HEADERS:
                self.assertEqual(got.get(name), value, (line, name))
            self.assertNotIn("Server", got)
            self.assertNotIn("Access-Control-Allow-Origin", got)
        policy = dict(server.HEADERS)["Content-Security-Policy"]
        self.assertIn("default-src 'none'", policy)
        self.assertNotIn("unsafe", policy)

    def test_old_service_worker_is_removed(self) -> None:
        status, _, body = self.raw(self.request("GET /sw.js HTTP/1.1", {"Service-Worker": "script", **self.fetch("same-origin", "same-origin", "serviceworker")}))
        self.assertEqual(status, 200)
        self.assertIn(b"unregister", body)


class RefusalTest(Served):
    def test_host_must_be_exact(self) -> None:
        port = self.server.server_port
        for host in (f"evil.test:{port}", f"localhost:{port}", f"0.0.0.0:{port}", f"[::1]:{port}", "127.0.0.1", "127.0.0.1:1", f"{self.host}.evil.test", None):
            with self.subTest(host=host):
                self.assertEqual(self.status(host=host), 421)
        self.assertEqual(self.status(heads={"Host": "evil.test"}), 421, "2 つある")
        self.assertEqual(self.raw(f"GET / HTTP/1.1\r\nHost: {self.host}\r\n x\r\n\r\n".encode())[0], 421, "折り返してある")

    def test_target(self) -> None:
        self.assertEqual(self.raw(self.request("GET //evil.test/ HTTP/1.1"))[2], self.server.assets["/app/index.html"][0], "よそへは飛ばさず、画面を返す")
        for target, want in (("http://evil.test/", 400), ("/..\\..\\con", 400), ("/a{b", 400), ("/app/main.js#x", 400), ("/a\x00b", 400), ("/日本".encode().decode("latin-1"), 400),
                             ("/app/../server.json", 404), ("/app/%2e%2e/server.json", 404), ("/app/main.js%00", 404), ("/app/main.js::$DATA", 404), ("/.git/config", 404), ("/favicon.ico", 404)):
            with self.subTest(target=target):
                self.assertEqual(self.status(f"GET {target} HTTP/1.1"), want)

    def test_method_version_body(self) -> None:
        for line in ("HEAD / HTTP/1.1", "PUT / HTTP/1.1", "OPTIONS /api/start HTTP/1.1", "FOO<script> / HTTP/1.1"):
            self.assertEqual(self.status(line), 405, line)
        self.assertEqual(self.raw(b"GET /\r\n\r\n")[0], 400, "HTTP/0.9")
        self.assertEqual(self.status("GET / HTTP/2.0"), 505)
        self.assertEqual(self.status(heads={"Content-Length": "5"}), 413)
        self.assertEqual(self.status(heads={"Transfer-Encoding": "chunked"}), 413)
        self.assertEqual(self.raw(self.request() + self.request("GET /app/main.js HTTP/1.1"))[0], 0, "後ろに、別の要求が続いている")

    def test_size(self) -> None:
        self.assertEqual(self.status(heads={"Cookie": "a" * 40000}), 200, "ほかのアプリの Cookie も、全部付いてくる")
        self.assertEqual(self.status(heads={"X": "a" * server.MAX_HEAD}), 0)
        self.assertEqual(self.status(heads={f"X{i}": "1" for i in range(101)}), 431)

    def test_api_needs_token(self) -> None:
        self.assertEqual(self.status("GET /api/start HTTP/1.1"), 401)
        for wrong in ("x", "\xe9", self.server.token[:-1], self.server.secret):
            self.assertEqual(self.status("GET /api/start HTTP/1.1", {server.TOKEN_HEADER: wrong}), 401)
        for origin in ("http://evil.test", "null", f"https://{self.host}"):
            self.assertEqual(self.status("GET /api/start HTTP/1.1", {**self.known, "Origin": origin}), 403, origin)
        status, _, body = self.raw(self.request("GET /api/team/find?q=%E9%8D%B5&w=a&w=b HTTP/1.1", self.known))
        self.assertEqual((status, json.loads(body)), (200, {"name": "team/find", "args": {"q": ["鍵"], "w": ["a", "b"]}}))

    def test_failure_does_not_tell(self) -> None:
        status, _, body = self.raw(self.request("GET /api/boom HTTP/1.1", self.known))
        self.assertEqual(status, 500)
        self.assertNotIn("secret", body.decode())
        self.assertEqual(self.raw(self.request("GET /api/lost HTTP/1.1", self.known))[0], 404)
        self.assertEqual(self.status("GET /api/start?" + "&".join(["a=1"] * 101) + " HTTP/1.1", self.known), 400)


class TicketTest(Served):
    def post(self, path: str, ticket: str = "", **heads: str) -> int:
        return self.status(f"POST {path} HTTP/1.1", {**({server.TICKET_HEADER: ticket} if ticket else {}), "Content-Length": "0", **heads})

    def test_once(self) -> None:
        ticket, origin = server.make_ticket(self.server.secret, "open"), {"Origin": self.server.origin}
        self.assertEqual(self.post("/api/session", ticket), 401, "Origin が無い")
        self.assertEqual(self.post("/api/session", ticket, Origin="http://evil.test"), 403)
        status, _, body = self.raw(self.request("POST /api/session HTTP/1.1", {server.TICKET_HEADER: ticket, **origin}))
        self.assertEqual((status, json.loads(body)), (200, {"token": self.server.token}))
        self.assertEqual(self.post("/api/session", ticket, **origin), 401, "2 回目")

    def test_wrong_tickets(self) -> None:
        origin = {"Origin": self.server.origin}
        good = server.make_ticket(self.server.secret, "open")
        until, nonce, sign = good.split(".")
        with mock.patch.object(server.time, "time", return_value=time.time() - 120):
            old = server.make_ticket(self.server.secret, "open")
        for name, ticket in {"別の秘密": server.make_ticket("x", "open"), "止める切符": server.make_ticket(self.server.secret, "stop"), "期限切れ": old, "期限を延ばした": f"{int(until) + 600}.{nonce}.{sign}", "形が違う": "x"}.items():
            with self.subTest(name):
                self.assertEqual(self.post("/api/session", ticket, **origin), 401)

    def test_stop(self) -> None:
        with mock.patch.object(self.server, "end") as end:
            self.assertEqual(self.post("/api/stop"), 401)
            self.assertEqual(self.post("/api/stop", server.make_ticket(self.server.secret, "open")), 401)
            self.assertEqual(self.post("/api/stop", **self.known), 401, "Origin の無い要求は、画面からではない")
            end.assert_not_called()
            self.assertEqual(self.post("/api/stop", server.make_ticket(self.server.secret, "stop")), 200)
            end.assert_called_once()

    def test_settings_are_changed_only_from_the_page(self) -> None:
        seen = []
        with mock.patch.object(self.server, "change", lambda asked: seen.append(asked) or {"ok": 1}):
            asked = {server.CHANGE_HEADER: quote(json.dumps({"set": {"write": "提案"}})), "Content-Length": "0"}
            line, mine = "POST /api/settings HTTP/1.1", {"Origin": self.server.origin}
            for heads in ({}, self.known, mine, {**self.known, "Origin": "http://evil.test"}, {**mine, server.TICKET_HEADER: server.make_ticket(self.server.secret, "open")}):
                self.assertIn(self.status(line, {**asked, **heads}), (401, 403))
            self.assertEqual(seen, [])
            self.assertEqual(self.status(line, {**asked, **self.known, **mine}), 200)
            self.assertEqual(seen, [{"set": {"write": "提案"}}])
            for bad in ("", "x", "[1]", "%FF"):
                self.assertEqual(self.status(line, {**asked, **self.known, **mine, server.CHANGE_HEADER: bad}), 400, bad)
        with mock.patch.object(self.server, "change", side_effect=WikiError("変わっている", state="conflict")):
            self.assertEqual(self.status(line, {**asked, **self.known, **mine}), 409)

    def test_the_wiki_is_opened_only_from_the_page(self) -> None:
        line, mine = "POST /api/open HTTP/1.1", {"Origin": self.server.origin, "Content-Length": "0"}
        with mock.patch.object(self.server, "open", return_value={}) as opened:
            for heads in ({}, self.known, mine, {**self.known, "Origin": "http://evil.test"}, {**mine, server.TICKET_HEADER: server.make_ticket(self.server.secret, "open")}):
                self.assertIn(self.status(line, heads), (401, 403))
            opened.assert_not_called()
            self.assertEqual(self.status(line, {**self.known, **mine}), 200)
            opened.assert_called_once_with()
        with mock.patch.object(self.server, "open", side_effect=WikiError("開けない")):
            self.assertEqual(self.status(line, {**self.known, **mine}), 400)

    def test_ping_proves_who(self) -> None:
        nonce = "a" * 22
        status, _, body = self.raw(self.request(f"GET /api/ping?n={nonce} HTTP/1.1"))
        self.assertEqual((status, body.split()[0].decode()), (200, server.sign(self.server.secret, "ping", nonce)))
        self.assertEqual(self.status("GET /api/ping?n=a%0Ab HTTP/1.1"), 400)


class SocketTest(unittest.TestCase):
    """本物の接続でしか分からないこと。"""

    def setUp(self) -> None:
        self.server = server.Server(0, server.load_assets(), answer)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def ask(self, method: str, path: str, **heads: str) -> tuple[int, bytes]:
        link = HTTPConnection(server.HOST, self.server.server_port, timeout=10)
        try:
            link.request(method, path, headers={k.replace("_", "-"): v for k, v in heads.items()})
            reply = link.getresponse()
            return reply.status, reply.read()
        finally:
            link.close()

    def test_flow(self) -> None:
        ticket = server.make_ticket(self.server.secret, "open")
        status, body = self.ask("POST", "/api/session", Origin=self.server.origin, X_Llm_Wiki_Ticket=ticket)
        self.assertEqual(status, 200)
        token = json.loads(body)["token"]
        got: list[int] = []
        threads = [threading.Thread(target=lambda: got.append(self.ask("GET", "/api/start", X_Llm_Wiki=token)[0])) for _ in range(16)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(got, [200] * 16)
        self.assertEqual(self.ask("POST", "/api/stop", X_Llm_Wiki_Ticket=server.make_ticket(self.server.secret, "stop"))[0], 200)
        self.thread.join(5)
        self.assertFalse(self.thread.is_alive())

    def test_silent_connections_do_not_block(self) -> None:
        """何も送らない接続を、上限より多く開かれても、時間が来れば、また使える。"""
        with mock.patch.object(server, "HEAD_SECONDS", 0.3):
            held = [socket.create_connection((server.HOST, self.server.server_port)) for _ in range(server.MAX_CONNECTIONS + 4)]
            self.addCleanup(lambda: [s.close() for s in held])
            end = time.monotonic() + 8
            while time.monotonic() < end:
                try:
                    if self.ask("GET", "/")[0] == 200:
                        return
                except OSError:
                    time.sleep(0.05)
        self.fail("使えないまま")

    def test_idle_ends(self) -> None:
        self.server.idle = 0.05
        self.thread.join(5)
        self.assertFalse(self.thread.is_alive())

    @unittest.skipUnless(os.name == "nt", "Windows だけ、SO_REUSEADDR で横取りできる")
    def test_port_cannot_be_taken(self) -> None:
        code = f"import socket; s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1); s.bind(('127.0.0.1', {self.server.server_port}))"
        self.assertNotEqual(subprocess.run([sys.executable, "-c", code], capture_output=True).returncode, 0)


if __name__ == "__main__":
    unittest.main()
