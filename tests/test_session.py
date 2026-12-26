"""Sign-in and artifact page checks (S1, S2, S4-S8, S10-S12, D2, D6).
Real path: none, because this slice only removes code; the real path is that of S1 and S2, whose tests must stay green."""
import functools
import http.client
import json
import os
import socket
import sys
import tempfile
import threading
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "viewer"))
sys.path.insert(0, os.path.join(ROOT, "tests"))
from tapglass import store  # noqa: E402
import server as S  # noqa: E402
from test_initdata import BOT_ID, PUB, fields, sign_ed  # noqa: E402

NOW = 1_800_000_000
KEY = bytes(range(32))
POSIX = os.name == "posix"
CSP_PAGE = ("sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
            "img-src data:; connect-src 'none'; form-action 'none'; base-uri 'none'; frame-src 'none'; "
            "frame-ancestors 'self' https://web.telegram.org https://telegram.org")


def init_for(uid=7, auth_date=NOW - 5):
    return sign_ed(fields(auth_date=auth_date, user={"id": uid, "first_name": "T"}))


class Base(unittest.TestCase):
    def setUp(self):
        self.addCleanup(os.umask, os.umask(0o022))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.home = os.path.join(self.tmp, "home")
        os.mkdir(self.home, 0o700)
        self.artifacts = os.path.join(self.home, "tapglass", "artifacts")
        self.now = [NOW]
        self.start()

    def start(self, key=KEY, public_key_hex=PUB, bot_id_reader=lambda: BOT_ID):
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        sock.listen(128)
        self.port = sock.getsockname()[1]
        self.cfg = S.Config(key=key, read_artifact=functools.partial(store.read, self.home), allow=7,
                            read_pages=functools.partial(store.pages, self.home),
                            bot_id_reader=bot_id_reader, public_key_hex=public_key_hex,
                            origin="http://127.0.0.1:%d" % self.port, ts_login=None, clock=lambda: self.now[0])
        srv = S.build_server(self.cfg, sock)
        threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)

    def request(self, method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            headers = {} if body is None else {"Content-Type": "application/json"}
            conn.request(method, path, body=None if body is None else json.dumps(body), headers=headers)
            r = conn.getresponse()
            return r.status, {k.lower(): v for k, v in r.getheaders()}, r.read()
        finally:
            conn.close()

    def session(self, link, init=None):
        body = dict(link, init_data=init_for() if init is None else init)
        status, _, data = self.request("POST", "/session", body)
        return status, json.loads(data)

    def store(self, html="<p>page</p>", uid=7, name="page"):
        """Save an artifact and return its link: the name and key the button carries."""
        store.save(self.home, uid, name, html)
        return {"name": name, "key": store.key(self.home, uid, name)}

    def entry(self, name="page", uid=7, version=1):
        return os.path.join(self.artifacts, "a.%d.%s" % (uid, name), "v.%d.html" % version)

    def page(self, ticket):
        return self.request("GET", "/app/page?t=" + ticket)


class Session(Base):
    def test_S1_page_is_served_once_with_its_headers(self):
        link = self.store("<p>héllo</p>")
        status, body = self.session(link)
        self.assertEqual(status, 200)
        self.assertEqual(set(body), {"page"})
        status, headers, data = self.page(body["page"])
        self.assertEqual((status, data), (200, "<p>héllo</p>".encode()))
        self.assertEqual({k: headers.get(k) for k in ("content-type", "cache-control", "x-content-type-options",
                                                      "referrer-policy", "content-security-policy")},
                         {"content-type": "text/html; charset=utf-8", "cache-control": "no-store",
                          "x-content-type-options": "nosniff", "referrer-policy": "no-referrer",
                          "content-security-policy": CSP_PAGE})
        self.assertEqual(self.page(body["page"])[0], 404)

    def test_S2_another_users_page_is_not_reachable(self):
        link = self.store(uid=8)
        self.assertEqual(self.session(link), (404, {"error": "gone"}))
        self.assertEqual(self.session(link, init=init_for(8)), (401, {"error": "not_allowlisted"}))

    def test_S4_only_a_plain_sized_file_is_a_page(self):
        good = self.store("<p>good</p>", name="good")
        outside = os.path.join(self.tmp, "outside")
        with open(outside, "w") as f:
            f.write("<p>secret</p>")
        links = {kind: self.store(name=kind) for kind in ("symlink", "dir", "empty", "big")}
        for kind in links:
            os.unlink(self.entry(kind))
        os.symlink(outside, self.entry("symlink"))
        os.mkdir(self.entry("dir"))
        with open(self.entry("empty"), "wb"):
            pass
        with open(self.entry("big"), "wb") as f:
            f.write(b"a" * 262145)
        for kind, link in links.items():
            with self.subTest(kind):
                self.assertEqual(self.session(link), (404, {"error": "gone"}))
        status, body = self.session(good)
        self.assertEqual(status, 200)
        self.assertEqual(self.page(body["page"])[2], b"<p>good</p>")

    def test_S5_refused_sign_ins(self):
        link = self.store()
        self.assertEqual(self.session(link, init=init_for(8)), (401, {"error": "not_allowlisted"}))
        status, body = self.session(link, init="user=x")
        self.assertEqual(status, 401)
        self.assertRegex(body["error"], r"\Ainit_[a-z_]+\Z")
        self.assertEqual(self.session(link, init=init_for(auth_date=NOW - 301)), (401, {"error": "init_expired"}))
        self.assertEqual(self.session(link, init=init_for(auth_date=NOW + 31)), (401, {"error": "init_from_future"}))
        with open(os.path.join(ROOT, "viewer", "telegram_public_keys.json")) as f:
            production = json.load(f)["production"]
        self.start(public_key_hex=production)
        status, body = self.session(link)
        self.assertEqual(status, 401)
        self.assertRegex(body["error"], r"\Ainit_[a-z_]+\Z")

    def test_S6_removed_page_is_gone_even_with_a_ticket(self):
        link = self.store()
        _, body = self.session(link)
        os.unlink(self.entry())
        status, _, data = self.page(body["page"])
        self.assertEqual((status, json.loads(data)), (404, {"error": "gone"}))

    def test_S7_tickets_are_random_and_single_use(self):
        link = self.store()
        real = S.secrets.token_urlsafe
        made = []

        def record(*args):
            made.append((args, real(*args)))
            return made[-1][1]

        with mock.patch.object(S.secrets, "token_urlsafe", record):
            _, body = self.session(link)
            ticket = body["page"]
            self.assertEqual(made, [((32,), ticket)])
            probes = ["x%d" % n + "A" * 40 for n in range(1000)]
            probes += [ticket[:-1] + ("A" if ticket[-1] != "A" else "B"), "", ticket + "&t=" + ticket]
            for probe in probes:
                self.assertEqual(self.page(probe)[0], 404, probe)
            self.assertEqual(self.page(ticket)[0], 200)
            self.assertEqual(self.page(ticket)[0], 404)
            seen = {ticket}
            for n in range(200):
                if n % 20 == 0:
                    self.now[0] += 10
                status, body = self.session(link, init=init_for(auth_date=self.now[0] - 5))
                self.assertEqual(status, 200)
                seen.add(body["page"])
                self.assertEqual(self.page(body["page"])[0], 200)
            self.assertEqual(len(seen), 201)

    def test_S8_ticket_limit_keeps_the_link_usable(self):
        link = self.store()
        first = None
        for n in range(64):
            if n % 20 == 0:
                self.now[0] += 10
            status, body = self.session(link, init=init_for(auth_date=self.now[0] - 5))
            self.assertEqual(status, 200)
            first = first or body["page"]
        self.now[0] += 10
        init = init_for(auth_date=self.now[0] - 5)
        self.assertEqual(self.session(link, init=init), (503, {"error": "busy"}))
        self.assertIn("ticket_cap", self.cfg.audit)
        self.assertEqual(self.page(first)[0], 200)
        self.assertEqual(self.session(link, init=init)[0], 200)

    def test_S10_demo_routes_are_gone(self):
        for method, path, body in (("GET", "/app/game", None), ("POST", "/api/score", {"value": 1}),
                                   ("GET", "/shell_validate.js", None)):
            with self.subTest(path):
                self.assertEqual(self.request(method, path, body)[0], 404)

    def test_S11_bot_not_ready_yet(self):
        ready = [False]

        def bot_id():
            if not ready[0]:
                raise RuntimeError("bot not initialised")
            return BOT_ID

        self.start(bot_id_reader=bot_id)
        link = self.store()
        self.assertEqual(self.session(link), (503, {"error": "not_ready"}))
        self.assertIn("bot_id", self.cfg.audit)
        ready[0] = True
        self.assertEqual(self.session(link)[0], 200)

    def test_S12_store_swapped_under_the_viewer(self):
        link = self.store("<p>mine</p>")
        secret = os.path.join(self.tmp, "secret")
        with open(secret, "w") as f:
            f.write("TOPSECRET")
        # the swap and the mode change are POSIX attacks
        for attack in (("swap", "open_dir") if POSIX else ()):
            with self.subTest(attack):
                real = os.open
                swapped = []

                def swap(path, *args, **kwargs):
                    if os.fspath(path) == self.entry() and not swapped:
                        os.unlink(self.entry())
                        os.symlink(secret, self.entry())
                        swapped.append(True)
                    return real(path, *args, **kwargs)

                body = dict(link, init_data=init_for())
                if attack == "swap":
                    with mock.patch.object(os, "open", swap):
                        status, _, data = self.request("POST", "/session", body)
                    self.assertEqual(swapped, [True])
                else:
                    link = self.store("<p>again</p>", name="again")
                    os.chmod(self.artifacts, 0o777)
                    status, _, data = self.request("POST", "/session", dict(link, init_data=init_for()))
                self.assertEqual((status, json.loads(data)), (404, {"error": "gone"}))
                self.assertNotIn(b"TOPSECRET", data)

    def test_D2_a_launch_token_body_is_a_bad_request(self):
        self.store()
        status, _, data = self.request("POST", "/session", {"launch": "v2.abc.def", "init_data": init_for()})
        self.assertEqual((status, json.loads(data)), (400, {"error": "bad_request"}))

    def test_D6_without_a_sign_in_no_page_is_served(self):
        link = self.store("<p>PRIVATE-PAGE</p>")
        status, body = self.session(link)
        self.assertEqual(status, 200)
        key = link["key"]
        answers = [self.request("GET", path) for path in (
            "/app/page", "/app/page?t=" + "A" * 43, "/app/page?t=" + key, "/app/page?a=page&k=" + key,
            "/launch?a=page&k=" + key)]
        for status, _, data in answers:
            self.assertNotIn(b"PRIVATE-PAGE", data)
        self.assertEqual([status for status, _, _ in answers], [404, 404, 404, 404, 200])


if __name__ == "__main__":
    unittest.main()
