"""Sign-in and page-by-id checks (V1-V3, S1-S12). Real path, run in T5: S1 via its listener, token from core.mint."""
import base64
import hashlib
import hmac
import http.client
import json
import os
import random
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "viewer"))
sys.path.insert(0, os.path.join(ROOT, "tests"))
from tapglass import core  # noqa: E402
import server as S  # noqa: E402
from test_initdata import BOT_ID, PUB, fields, sign_ed  # noqa: E402

NOW = 1_800_000_000
KEY = bytes(range(32))
POSIX = os.name == "posix"
CSP_PAGE = ("sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
            "img-src data:; connect-src 'none'; form-action 'none'; base-uri 'none'; frame-src 'none'; "
            "frame-ancestors 'self' https://web.telegram.org https://telegram.org")


def b64(raw):
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def reference_token(payload, key=KEY, version="v2"):
    p = b64(json.dumps(payload, separators=(",", ":")).encode())
    return "%s.%s.%s" % (version, p, hmac.new(key, (version + "." + p).encode(), hashlib.sha256).hexdigest())


def good_payload(**kw):
    d = {"u": 7, "p": "ab" * 16, "i": NOW, "e": NOW + 120, "n": "0123456789abcdef"}
    d.update(kw)
    return d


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
        self.pages = os.path.join(self.home, "tapglass", "pages")
        self.now = [NOW]
        self.start()

    def start(self, key=KEY, public_key_hex=PUB, bot_id_reader=lambda: BOT_ID):
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        sock.listen(128)
        self.port = sock.getsockname()[1]
        self.cfg = S.Config(key=key, read_page=S.page_reader(self.home), allow=7, bot_id_reader=bot_id_reader,
                            public_key_hex=public_key_hex, origin="http://127.0.0.1:%d" % self.port, ts_login=None,
                            clock=lambda: self.now[0])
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

    def session(self, token, init=None):
        status, _, body = self.request("POST", "/session", {"launch": token, "init_data": init_for() if init is None else init})
        return status, json.loads(body)

    def store(self, html="<p>page</p>", uid=7):
        return core.store_page(self.home, html, uid=uid)

    def token(self, page_id="cd" * 16, uid=7):
        return core.mint(KEY, uid, page_id, self.now[0], 120)

    def entry(self, page_id, uid=7):
        return os.path.join(self.pages, "p.%d.%s.html" % (uid, page_id))

    def page(self, ticket):
        return self.request("GET", "/app/page?t=" + ticket)


class Token(Base):
    def test_V1_reference_and_minted_tokens_verify(self):
        payload = good_payload()
        self.assertEqual(S.verify(KEY, reference_token(payload), NOW), payload)
        minted = S.verify(KEY, core.mint(KEY, 7, "ab" * 16, NOW, 300), NOW)
        self.assertEqual((minted["u"], minted["p"], minted["i"], minted["e"]), (7, "ab" * 16, NOW, NOW + 300))

    def test_V2_every_token_rule(self):
        def valid(d):
            def is_int(v):
                return type(v) is int

            def is_hex(v, n):
                return type(v) is str and len(v) == n and all(c in "0123456789abcdef" for c in v)

            return (set(d) == {"u", "p", "i", "e", "n"} and is_int(d["u"]) and d["u"] > 0 and is_hex(d["p"], 32)
                    and is_int(d["i"]) and is_int(d["e"]) and 1 <= d["e"] - d["i"] <= 300 and is_hex(d["n"], 16)
                    and d["e"] >= NOW and d["i"] <= NOW + 30)

        pool = {
            "u": [True, False, 0, -1, "7", 7.0, None, 7, 8],
            "p": ["x" * 32, "AB" * 16, "ab" * 15, "ab" * 17, "", None, 5, "cd" * 16],
            "i": [NOW + 31, NOW + 30, NOW - 100, NOW - 301, "1", 1.5, True, None, NOW],
            "e": [NOW - 1, NOW, NOW + 1, NOW + 300, NOW + 301, NOW + 400, "1", NOW + 0.5, None],
            "n": ["0" * 15, "0" * 17, "ABCDEF0123456789", "g" * 16, 5, None, "f" * 16],
        }
        rng = random.Random(20261211)
        accepted = rejected = 0
        for _ in range(400):
            d = good_payload()
            for _ in range(rng.choice((1, 2))):
                kind = rng.choice(("set", "set", "set", "drop", "add"))
                name = rng.choice(sorted(pool))
                if kind == "set":
                    d[name] = rng.choice(pool[name])
                elif kind == "drop":
                    d.pop(name, None)
                else:
                    d["x"] = 1
            got = S.verify(KEY, reference_token(d), NOW)
            self.assertEqual(got, d if valid(d) else None, d)
            accepted, rejected = accepted + (got is not None), rejected + (got is None)
        self.assertGreater(accepted, 20)
        self.assertGreater(rejected, 200)
        ok = reference_token(good_payload())
        bad = [good_payload(i=NOW - 10, e=NOW - 10), good_payload(e=NOW + 301), good_payload(i=NOW - 50, e=NOW - 1),
               good_payload(i=NOW + 31), good_payload(u=True), good_payload(u=0), good_payload(u=-7)]
        named = [reference_token(d) for d in bad] + [
            ok[:-1] + ("0" if ok[-1] != "0" else "1"), reference_token(good_payload(), key=b"k" * 32),
            reference_token(good_payload(), version="v1"), "v2." + ok.split(".")[1], ok + ".x", "", "v2..", "é.é.é"]
        for token in named:
            with self.subTest(token=token[:60]):
                self.assertIsNone(S.verify(KEY, token, NOW))
                status, body = self.session(token)
                self.assertEqual((status, body), (401, {"error": "bad_launch"}))

    def test_V3_token_of_another_process_is_refused(self):
        code = ("import sys; sys.path.insert(0, sys.argv[1]); from tapglass import core; "
                "print(core.mint(core.process_key(), 7, 'ab' * 16, %d, 120))" % NOW)
        token = subprocess.run([sys.executable, "-c", code, ROOT], capture_output=True, text=True, check=True).stdout.strip()
        self.start(key=core.process_key())
        self.assertTrue(token.startswith("v2."))
        self.assertEqual(self.session(token), (401, {"error": "bad_launch"}))


class Session(Base):
    def test_S1_page_is_served_once_with_its_headers(self):
        pid = self.store("<p>héllo</p>")
        status, body = self.session(self.token(pid))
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
        pid = self.store(uid=8)
        self.assertEqual(self.session(self.token(pid)), (404, {"error": "gone"}))
        self.assertEqual(self.session(self.token(pid), init=init_for(8)), (401, {"error": "user_mismatch"}))

    def test_S3_missing_page_is_gone_and_uses_up_the_link(self):
        self.store()
        token = self.token("ee" * 16)
        self.assertEqual(self.session(token), (404, {"error": "gone"}))
        self.assertEqual(self.session(token), (401, {"error": "launch_reused"}))

    def test_S4_only_a_plain_sized_file_is_a_page(self):
        good = self.store("<p>good</p>")
        outside = os.path.join(self.tmp, "outside")
        with open(outside, "w") as f:
            f.write("<p>secret</p>")
        kinds = {"symlink": "1" * 32, "dir": "2" * 32, "empty": "3" * 32, "big": "4" * 32}
        os.symlink(outside, self.entry(kinds["symlink"]))
        os.mkdir(self.entry(kinds["dir"]))
        with open(self.entry(kinds["empty"]), "wb"):
            pass
        with open(self.entry(kinds["big"]), "wb") as f:
            f.write(b"a" * 262145)
        for kind, pid in kinds.items():
            with self.subTest(kind):
                del self.cfg.audit[:]
                self.assertEqual(self.session(self.token(pid)), (404, {"error": "gone"}))
                self.assertIn("page_file", self.cfg.audit)
        status, body = self.session(self.token(good))
        self.assertEqual(status, 200)
        self.assertEqual(self.page(body["page"])[2], b"<p>good</p>")

    def test_S5_refused_sign_ins(self):
        pid = self.store()
        used = self.token(pid)
        self.assertEqual(self.session(used)[0], 200)
        self.assertEqual(self.session(used), (401, {"error": "launch_reused"}))
        self.assertEqual(self.session(self.token(pid, uid=8), init=init_for(8)), (401, {"error": "not_allowlisted"}))
        status, body = self.session(self.token(pid), init="user=x")
        self.assertEqual(status, 401)
        self.assertRegex(body["error"], r"\Ainit_[a-z_]+\Z")
        self.assertEqual(self.session(self.token(pid), init=init_for(auth_date=NOW - 301)), (401, {"error": "init_expired"}))
        self.assertEqual(self.session(self.token(pid), init=init_for(auth_date=NOW + 31)), (401, {"error": "init_from_future"}))
        with open(os.path.join(ROOT, "viewer", "telegram_public_keys.json")) as f:
            production = json.load(f)["production"]
        self.start(public_key_hex=production)
        status, body = self.session(self.token(pid))
        self.assertEqual(status, 401)
        self.assertRegex(body["error"], r"\Ainit_[a-z_]+\Z")

    def test_S6_removed_page_is_gone_even_with_a_ticket(self):
        pid = self.store()
        _, body = self.session(self.token(pid))
        os.unlink(self.entry(pid))
        status, _, data = self.page(body["page"])
        self.assertEqual((status, json.loads(data)), (404, {"error": "gone"}))

    def test_S7_tickets_are_random_and_single_use(self):
        pid = self.store()
        real = S.secrets.token_urlsafe
        made = []

        def record(*args):
            made.append((args, real(*args)))
            return made[-1][1]

        with mock.patch.object(S.secrets, "token_urlsafe", record):
            _, body = self.session(self.token(pid))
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
                status, body = self.session(self.token(pid), init=init_for(auth_date=self.now[0] - 5))
                self.assertEqual(status, 200)
                seen.add(body["page"])
                self.assertEqual(self.page(body["page"])[0], 200)
            self.assertEqual(len(seen), 201)

    def test_S8_ticket_limit_keeps_the_link_usable(self):
        pid = self.store()
        first = None
        for n in range(64):
            if n % 20 == 0:
                self.now[0] += 10
            status, body = self.session(self.token(pid), init=init_for(auth_date=self.now[0] - 5))
            self.assertEqual(status, 200)
            first = first or body["page"]
        self.now[0] += 10
        token = self.token(pid)
        init = init_for(auth_date=self.now[0] - 5)
        self.assertEqual(self.session(token, init=init), (503, {"error": "busy"}))
        self.assertIn("ticket_cap", self.cfg.audit)
        self.assertEqual(self.page(first)[0], 200)
        self.assertEqual(self.session(token, init=init)[0], 200)

    def test_S9_one_link_two_sign_ins_at_once(self):
        pid = self.store()
        for run in range(20):
            if run % 10 == 0:
                self.now[0] += 10
            token, init = self.token(pid), init_for(auth_date=self.now[0] - 5)
            gate = threading.Barrier(2)
            results = []

            def go():
                gate.wait()
                results.append(self.session(token, init=init))

            threads = [threading.Thread(target=go) for _ in range(2)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            self.assertEqual(sorted(r[0] for r in results), [200, 401], run)
            self.assertIn((401, {"error": "launch_reused"}), results)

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
        pid = self.store()
        token = self.token(pid)
        self.assertEqual(self.session(token), (503, {"error": "not_ready"}))
        self.assertIn("bot_id", self.cfg.audit)
        ready[0] = True
        self.assertEqual(self.session(token)[0], 200)

    def test_S12_store_swapped_under_the_viewer(self):
        pid = self.store("<p>mine</p>")
        secret = os.path.join(self.tmp, "secret")
        with open(secret, "w") as f:
            f.write("TOPSECRET")
        # the swap and the mode change are POSIX attacks
        for attack in (("swap", "open_dir") if POSIX else ()):
            with self.subTest(attack):
                del self.cfg.audit[:]
                real = os.open
                swapped = []

                def swap(path, *args, **kwargs):
                    if os.fspath(path) == self.entry(pid) and not swapped:
                        os.unlink(self.entry(pid))
                        os.symlink(secret, self.entry(pid))
                        swapped.append(True)
                    return real(path, *args, **kwargs)

                if attack == "swap":
                    with mock.patch.object(os, "open", swap):
                        status, _, data = self.request("POST", "/session", {"launch": self.token(pid), "init_data": init_for()})
                    self.assertEqual(swapped, [True])
                else:
                    os.unlink(self.entry(pid))
                    pid = self.store("<p>again</p>")
                    os.chmod(self.pages, 0o777)
                    status, _, data = self.request("POST", "/session", {"launch": self.token(pid), "init_data": init_for()})
                    self.assertIn("store", self.cfg.audit)
                self.assertEqual((status, json.loads(data)), (404, {"error": "gone"}))
                self.assertNotIn(b"TOPSECRET", data)

    def test_R1_link_cannot_be_reused_when_it_expires_mid_request(self):
        late = [False]

        def bot_id():
            if late[0]:
                self.now[0] = NOW + 121          # past the link's expiry, after the token was checked
            return BOT_ID

        self.start(bot_id_reader=bot_id)
        pid = self.store()
        token = self.token(pid)                  # expires at NOW + 120
        self.assertEqual(self.session(token)[0], 200)
        late[0] = True
        status, body = self.session(token)
        self.assertEqual(status, 401, body)
        self.assertNotIn("page", body)


if __name__ == "__main__":
    unittest.main()
