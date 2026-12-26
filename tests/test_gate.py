"""Host gate, health, limits and identity checks (H1-H7, P14 handler errors). Real path, run in T5: H1, H5 via its listener."""
import contextlib
import functools
import hashlib
import hmac
import http.client
import io
import json
import os
import select
import socket
import sys
import threading
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "viewer"))
sys.path.insert(0, os.path.join(ROOT, "tests"))
import server as S  # noqa: E402
from tapglass import store  # noqa: E402
from test_initdata import BOT_ID, PUB  # noqa: E402
from test_session import KEY, Base, init_for  # noqa: E402

ORIGIN = "https://pages.example"
AUTH = "pages.example"


class Gate(Base):
    def setUp(self):
        self.ts_login, self.origin = None, None
        super().setUp()

    def start(self, ts_login=None, origin=None, sndbuf=None):
        sock = socket.socket()
        if sndbuf:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, sndbuf)
        sock.bind(("127.0.0.1", 0))
        sock.listen(128)
        self.port = sock.getsockname()[1]
        self.cfg = S.Config(key=KEY, read_artifact=functools.partial(store.read, self.home), allow=7,
                            read_pages=functools.partial(store.pages, self.home),
                            bot_id_reader=lambda: BOT_ID,
                            public_key_hex=PUB, origin=origin or "http://127.0.0.1:%d" % self.port, ts_login=ts_login,
                            clock=lambda: self.now[0])
        self.srv = S.build_server(self.cfg, sock)
        threading.Thread(target=self.srv.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def raw(self, method, path, headers, body=None):
        """Send exactly these header lines (repeats allowed)."""
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            data = b"" if body is None else json.dumps(body).encode()
            if body is not None:
                conn.putheader("Content-Type", "application/json")
                conn.putheader("Content-Length", str(len(data)))
            for k, v in headers:
                conn.putheader(k, v)
            conn.endheaders(data or None)
            r = conn.getresponse()
            return r.status, r.read()
        finally:
            conn.close()

    def routes(self, headers):
        """(route, status, body) for every route, each with a fresh link and ticket where one is needed."""
        link = self.store()
        out = []
        for path in ("/launch", "/shell.js", "/healthz?c=" + "a" * 32):
            out.append((path,) + self.raw("GET", path, headers))
        status, body = self.raw("POST", "/session", headers, dict(link, init_data=init_for()))
        out.append(("/session", status, body))
        ticket = json.loads(body).get("page", "none")
        out.append(("/app/page",) + self.raw("GET", "/app/page?t=" + ticket, headers))
        return out


class H(Gate):
    def test_H1_only_the_two_host_shapes_pass(self):
        self.start(origin=ORIGIN)
        loop = "127.0.0.1:%d" % self.port
        local = "localhost:%d" % self.port
        good = {"origin": [("Host", AUTH)], "serve": [("Host", loop), ("X-Forwarded-Host", AUTH)],
                "serve_localhost": [("Host", local), ("X-Forwarded-Host", AUTH)]}
        bad = {"evil": [("Host", "evil.test:%d" % self.port)],
               "evil_forwarded": [("Host", "evil.test"), ("X-Forwarded-Host", AUTH)],
               "two_forwarded": [("Host", loop), ("X-Forwarded-Host", AUTH), ("X-Forwarded-Host", AUTH)],
               "two_host": [("Host", AUTH), ("Host", AUTH)],
               "loopback_alone": [("Host", loop)],
               "forwarded_other": [("Host", loop), ("X-Forwarded-Host", "evil.test")],
               "no_host": []}
        for name, headers in good.items():
            for path, status, body in self.routes(headers):
                with self.subTest(name=name, path=path):
                    self.assertEqual(status, 200, body)
        for name, headers in bad.items():
            for path, status, body in self.routes(headers):
                with self.subTest(name=name, path=path):
                    self.assertEqual(status, 421, body)

    def test_H2_health_proves_the_key(self):
        c = "0123456789abcdef" * 2
        status, _, body = self.request("GET", "/healthz?c=" + c)
        proof = hmac.new(KEY, ("tapglass-health-v1:" + c).encode(), hashlib.sha256).hexdigest()
        self.assertEqual((status, json.loads(body)), (200, {"ok": True, "proof": proof}))
        for path in ("/healthz", "/healthz?c=" + "a" * 31, "/healthz?c=v2." + "a" * 32, "/healthz?c=" + "A" * 32,
                     "/healthz?c=" + c + "&c=" + c):
            with self.subTest(path):
                status, _, body = self.request("GET", path)
                self.assertEqual((status, json.loads(body)), (400, {"error": "bad_challenge"}))

    def test_H3_at_most_32_connections_are_served(self):
        before = threading.active_count()
        socks = []
        self.addCleanup(lambda: [s.close() for s in socks])
        for _ in range(40):
            socks.append(socket.create_connection(("127.0.0.1", self.port), timeout=5))
            time.sleep(0.01)
        time.sleep(1)
        closed, _, _ = select.select(socks, [], [], 0)
        self.assertEqual(sorted(socks.index(s) for s in closed), list(range(32, 40)))
        self.assertLessEqual(threading.active_count() - before, 33)      # 32 handlers and the reaper
        time.sleep(5)
        self.assertEqual(self.request("GET", "/healthz?c=" + "a" * 32)[0], 200)

    def test_H4_twenty_sign_ins_in_ten_seconds(self):
        link = self.store()
        real = S.initdata.check_ed25519
        checked = []

        def count(*args):
            checked.append(1)
            return real(*args)

        with mock.patch.object(S.initdata, "check_ed25519", count):
            for n in range(20):
                self.assertEqual(self.session(link)[0], 200, n)
            self.assertEqual(self.session(link), (429, {"error": "rate"}))
            self.assertEqual(len(checked), 20)
            self.now[0] += 9
            self.assertEqual(self.session(link)[0], 429)
            self.now[0] += 1
            self.assertEqual(self.session(link, init=init_for(auth_date=self.now[0] - 5))[0], 200)
            self.now[0] += 10
            for n in range(20):
                self.assertEqual(self.session(link, init="user=x")[0], 401, n)
            self.assertEqual(self.session(link)[0], 429)

    def test_H5_identity_header_is_required_when_a_login_is_set(self):
        self.start(ts_login="owner-login")
        host = [("Host", "127.0.0.1:%d" % self.port)]
        one = ("Tailscale-User-Login", "owner-login")
        for path, status, body in self.routes(host + [one]):
            with self.subTest(name="match", path=path):
                self.assertEqual(status, 200, body)
        for name, extra in (("none", []), ("another", [("Tailscale-User-Login", "other-login")]), ("two", [one, one])):
            for path, status, body in self.routes(host + extra):
                with self.subTest(name=name, path=path):
                    if path.startswith("/healthz"):
                        self.assertEqual(status, 200, body)
                    else:
                        self.assertEqual(status, 403, body)
                        self.assertEqual(json.loads(body), {"error": "identity"})

    def test_H6_no_login_set_refuses_nobody(self):
        host = [("Host", "127.0.0.1:%d" % self.port)]
        for path, status, body in self.routes(host + [("Tailscale-User-Login", "anyone-login")]):
            with self.subTest(path):
                self.assertEqual(status, 200, body)

    def test_H7_every_connection_ends_by_its_deadline(self):
        self.srv_big()
        big = self.store("a" * 262144, name="big")
        status, body = self.session(big)
        self.assertEqual(status, 200)
        drips, opened = [], []
        self.addCleanup(lambda: [s.close() for s in drips])
        for _ in range(31):
            s = socket.create_connection(("127.0.0.1", self.port), timeout=5)
            s.sendall(b"GET /healthz HTTP/1.0\r\nX: ")
            drips.append(s)
            opened.append(time.monotonic())
            time.sleep(0.02)
        reader = socket.socket()
        self.addCleanup(reader.close)
        reader.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
        reader.connect(("127.0.0.1", self.port))
        last = time.monotonic()
        reader.sendall(("GET /app/page?t=%s HTTP/1.0\r\nHost: 127.0.0.1:%d\r\n\r\n" % (body["page"], self.port)).encode())
        ended = {}
        tick = last
        while len(ended) < 31 and time.monotonic() - last < 11:
            live = [s for s in drips if s not in ended]
            ready, _, _ = select.select(live, [], [], 0.1)
            for s in ready:
                try:
                    data = s.recv(1)
                except OSError:
                    data = b""
                if not data:
                    ended[s] = time.monotonic()
            if time.monotonic() - tick >= 1:
                tick = time.monotonic()
                for s in drips:
                    if s not in ended:
                        with contextlib.suppress(OSError):
                            s.send(b"a")
        self.assertEqual(len(ended), 31)
        self.assertLessEqual(max(ended[s] - opened[drips.index(s)] for s in ended), 10.5)
        while True:
            try:
                status = self.request("GET", "/healthz?c=" + "a" * 32)[0]
                break
            except (OSError, http.client.HTTPException):
                self.assertLess(time.monotonic() - last, 11)
                time.sleep(0.1)
        self.assertEqual(status, 200)
        self.assertLessEqual(time.monotonic() - last, 11)

    def test_M1_other_methods_pass_the_same_gates(self):
        self.start(ts_login="owner-login")
        host = ("Host", "127.0.0.1:%d" % self.port)
        login = ("Tailscale-User-Login", "owner-login")
        for method in ("PUT", "DELETE", "PATCH", "OPTIONS", "TRACE"):
            with self.subTest(method):
                got = [self.raw(method, "/session", headers) for headers in
                       ([("Host", "evil.test"), login], [host], [host, login])]
                self.assertEqual([status for status, _ in got], [421, 403, 405])
                self.assertEqual(json.loads(got[2][1]), {"error": "method"})

    def srv_big(self):
        self.start(sndbuf=4096)

    def test_P14_a_failing_handler_prints_only_the_exception_class(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            try:
                raise ValueError("secret-ticket-value")
            except ValueError:
                self.srv.handle_error(None, ("127.0.0.1", 1))
        self.assertIn("ValueError", err.getvalue())
        self.assertNotIn("secret-ticket-value", err.getvalue())
        self.assertNotIn("Traceback", err.getvalue())


if __name__ == "__main__":
    unittest.main()
