"""The list request of the viewer (menu button spec, M1b: A5-A12, A14).
Real path: TapglassAdapter.connect() serves this same listener; here the listener is started as the older
session tests start it and asked over HTTP, with initData signed by the test key pair.
Input space: the JSON body of /pages. Generation: seed 20261226, 300 bodies. Oracle: the order of C6."""
import contextlib
import functools
import http.client
import io
import json
import logging
import os
import random
import socket
import sys
import threading
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "viewer"))
sys.path.insert(0, os.path.join(ROOT, "tests"))
from tapglass import store  # noqa: E402
import server as S  # noqa: E402
from test_initdata import BOT_ID, PUB, fields, sign_ed  # noqa: E402
from test_session import KEY, NOW, Base, init_for  # noqa: E402

GONE = b'{"error": "gone"}'
DATES = {"costs": 1797897600.5, "trip": 1797984000.25}


def flip(key):
    return ("0" if key[0] != "0" else "1") + key[1:]


class View(Base):
    def start(self, bot_id_reader=lambda: BOT_ID, ts_login=None):
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        sock.listen(128)
        self.port = sock.getsockname()[1]
        self.reads = []

        def read_pages(uid, menu_key):
            self.reads.append(uid)
            return store.pages(self.home, uid, menu_key)

        self.cfg = S.Config(key=KEY, read_artifact=functools.partial(store.read, self.home), allow=7,
                            read_pages=read_pages, bot_id_reader=bot_id_reader, public_key_hex=PUB,
                            origin="http://127.0.0.1:%d" % self.port, ts_login=ts_login, clock=lambda: self.now[0])
        srv = S.build_server(self.cfg, sock)
        threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)

    def ask(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            sent = {} if body is None else {"Content-Type": "application/json"}
            sent.update(headers or {})
            conn.request(method, path, body=None if body is None else json.dumps(body), headers=sent)
            r = conn.getresponse()
            return r.status, {k.lower(): v for k, v in r.getheaders()}, r.read()
        finally:
            conn.close()

    def pages(self, menu, init=None, headers=None):
        body = {"menu": menu, "init_data": init_for() if init is None else init}
        status, _, data = self.ask("POST", "/pages", body, headers)
        return status, json.loads(data)

    def dated(self, name, uid=7):
        self.store("<p>%s</p>" % name, uid=uid, name=name)
        date = DATES.get(name, 1797800000)
        os.utime(self.entry(name, uid=uid), (date, date))

    def three(self):
        for name in ("costs", "trip", "old"):
            self.dated(name)
        self.dated("other", uid=8)
        os.remove(os.path.join(self.artifacts, "a.7.old", "artifact.json"))
        return store.menu_on(self.home)


class Listing(View):
    def test_A5_the_list_of_the_signed_user_only(self):
        menu = self.three()
        status, headers, data = self.ask("POST", "/pages", {"menu": menu, "init_data": init_for()})
        self.assertEqual((status, headers["cache-control"]), (200, "no-store"))
        got = json.loads(data)
        self.assertEqual(got, {"pages": [
            {"name": "old", "key": None, "date": 0},
            {"name": "trip", "key": store.key(self.home, 7, "trip"), "date": 1797984000},
            {"name": "costs", "key": store.key(self.home, 7, "costs"), "date": 1797897600}]})
        self.assertEqual([type(p["date"]) for p in got["pages"]], [int, int, int])

    @unittest.skipUnless(os.name == "posix", "POSIX modes")
    def test_A19_an_unsafe_folder_is_gone_not_a_short_list(self):
        menu = self.three()
        tap = os.path.join(self.home, "tapglass")
        os.chmod(tap, 0o750)
        status, _, data = self.ask("POST", "/pages", {"menu": menu, "init_data": init_for()})
        self.assertEqual((status, data), (404, GONE))
        os.chmod(tap, 0o700)
        status, got = self.pages(menu)
        self.assertEqual(status, 200)
        self.assertEqual(got, {"pages": [
            {"name": "old", "key": None, "date": 0},
            {"name": "trip", "key": store.key(self.home, 7, "trip"), "date": 1797984000},
            {"name": "costs", "key": store.key(self.home, 7, "costs"), "date": 1797897600}]})

    def test_A6_a_listed_page_opens_through_the_unchanged_routes(self):
        menu = self.three()
        for item in self.pages(menu)[1]["pages"][1:]:
            status, body = self.session({"name": item["name"], "key": item["key"]})
            self.assertEqual(status, 200)
            self.assertEqual(self.page(body["page"])[2], ("<p>%s</p>" % item["name"]).encode())

    def test_A12_no_page_and_a_hundred_pages(self):
        menu = store.menu_on(self.home)
        self.assertEqual(self.pages(menu), (200, {"pages": []}))
        names = ["n%039d" % i for i in range(100)]
        for name in names:
            store.put(self.home, 7, name, "<p>x</p>")
        status, body = self.pages(menu)
        self.assertEqual(status, 200)
        self.assertEqual(sorted(p["name"] for p in body["pages"]), names)


class Refused(View):
    def test_A7_a_bad_sign_in_is_refused_before_any_page_is_read(self):
        menu = self.three()
        wrong_bot = sign_ed(fields(auth_date=NOW - 5, user={"id": 7, "first_name": "T"}), bot_id=BOT_ID + 1)
        for init, error in ((init_for(auth_date=NOW - 301), "init_expired"),
                            (init_for(auth_date=NOW + 31), "init_from_future"),
                            (init_for(8), "not_allowlisted"),
                            (wrong_bot, "init_bad_signature")):
            with self.subTest(error):
                self.assertEqual(self.pages(menu, init), (401, {"error": error}))
                self.assertEqual(self.pages(flip(menu), init), (401, {"error": error}))
        self.assertEqual(self.reads, [])

    def test_A8_a_wrong_key_and_a_missing_or_broken_file_look_the_same(self):
        menu = self.three()
        path = os.path.join(self.home, "tapglass", "menu.json")

        def answer(key):
            status, _, data = self.ask("POST", "/pages", {"menu": key, "init_data": init_for()})
            return status, data

        self.assertEqual(answer(flip(menu)), (404, GONE))
        self.assertEqual(answer(store.key(self.home, 7, "trip")), (404, GONE))
        os.remove(path)
        self.assertEqual(answer(menu), (404, GONE))
        good = b'{"v":1,"key":"%s"}' % menu.encode()
        outside = os.path.join(self.tmp, "outside")
        with open(outside, "wb") as f:
            f.write(good)
        shapes = {"empty": b"", "not json": b"{v:1", "over 1 KiB": good + b" " * 1100,
                  "v 2": b'{"v":2,"key":"%s"}' % menu.encode(),
                  "upper": b'{"v":1,"key":"%s"}' % menu.upper().encode(), "link": None}
        for self.now[0], (label, data) in zip(range(NOW, NOW + 100, 11), shapes.items()):
            with self.subTest(label):
                if data is None:
                    os.symlink(outside, path)
                else:
                    with open(path, "wb") as f:
                        f.write(data)
                status, _, got = self.ask("POST", "/pages", {
                    "menu": menu, "init_data": init_for(auth_date=self.now[0] - 5)})
                self.assertEqual((status, got), (404, GONE))
                os.remove(path)

    def test_A9_the_menu_key_opens_no_page(self):
        menu = self.three()
        self.assertEqual(self.session({"name": "costs", "key": menu}), (404, {"error": "gone"}))

    def test_A10_a_wrong_shape_is_refused(self):
        menu = self.three()
        good = {"menu": menu, "init_data": init_for()}
        bodies = [{"menu": menu}, {"init_data": init_for()}, dict(good, x="y"), dict(good, menu=1),
                  dict(good, init_data=None), dict(good, menu=menu[:-1]), dict(good, menu=menu + "a"),
                  dict(good, menu="A" * 32)]
        for body in bodies:
            with self.subTest(sorted(body)):
                status, _, data = self.ask("POST", "/pages", body)
                self.assertEqual((status, json.loads(data)), (400, {"error": "bad_request"}))
        self.assertEqual(self.reads, [])

    def test_A10_generated_bodies_follow_the_order_of_C6(self):
        menu = self.three()
        page_key = store.key(self.home, 7, "trip")
        rng = random.Random(20261226)

        def hexes():
            return "".join(rng.choice("0123456789abcdefABCDEF") for _ in range(rng.randrange(0, 41)))

        seen = set()
        for i in range(300):
            self.now[0] = NOW + 11 * (i + 1)
            sign = rng.choice(["good", "good", "old", "other"])
            init = {"good": init_for(auth_date=self.now[0] - 5),
                    "old": init_for(auth_date=self.now[0] - 301),
                    "other": sign_ed(fields(auth_date=self.now[0] - 5, user={"id": 7, "first_name": "T"}),
                                     bot_id=BOT_ID + 1)}[sign]
            body = {}
            if rng.random() < 0.95:
                body["menu"] = rng.choice([menu, menu, menu, page_key, flip(menu), hexes(), 7, None, [menu]])
            if rng.random() < 0.95:
                body["init_data"] = init if rng.random() < 0.95 else 7
            if rng.random() < 0.05:
                body["extra"] = "x"
            key = body.get("menu")
            shaped = (set(body) == {"menu", "init_data"} and isinstance(body["init_data"], str)
                      and isinstance(key, str) and len(key) == 32 and set(key) <= set("0123456789abcdef"))
            want = 400 if not shaped else 401 if sign != "good" else 404 if key != menu else 200
            seen.add(want)
            self.assertEqual(self.ask("POST", "/pages", body)[0], want, "case %d" % i)
        self.assertEqual(seen, {200, 400, 401, 404})


class Gates(View):
    def test_A11_host_login_shared_rate_bot_and_method(self):
        menu = self.three()
        link = {"name": "trip", "key": store.key(self.home, 7, "trip")}
        self.assertEqual(self.pages(menu, headers={"Host": "evil.example"}), (421, {"error": "misdirected"}))
        self.assertEqual(self.ask("GET", "/pages")[0], 404)
        for i in range(20):
            status = self.pages(menu)[0] if i % 2 else self.session(link)[0]
            self.assertEqual(status, 200)
        self.assertEqual(self.pages(menu), (429, {"error": "rate"}))
        self.assertEqual(self.session(link), (429, {"error": "rate"}))

        def no_bot():
            raise RuntimeError("no application")

        self.start(bot_id_reader=no_bot)
        self.assertEqual(self.pages(menu), (503, {"error": "not_ready"}))
        self.start(ts_login="me@example.com")
        self.assertEqual(self.pages(menu), (403, {"error": "identity"}))
        self.assertEqual(self.pages(menu, headers={"Tailscale-User-Login": "me@example.com"})[0], 200)

    def test_A14_no_key_reaches_a_log_or_stderr(self):
        menu = self.three()
        page_key = store.key(self.home, 7, "trip")
        out = io.StringIO()
        handler = logging.StreamHandler(out)
        root = logging.getLogger()
        self.addCleanup(root.setLevel, root.level)
        root.setLevel(logging.DEBUG)
        root.addHandler(handler)
        self.addCleanup(root.removeHandler, handler)

        def broken():
            raise ValueError("made to fail")

        with contextlib.redirect_stderr(out), contextlib.redirect_stdout(out):
            launch = "/launch?m=" + menu
            statuses = [self.ask("GET", launch)[0], self.ask("HEAD", launch)[0], self.ask("PUT", launch)[0],
                        self.ask("GET", launch, headers={"Host": "evil.example"})[0],
                        self.pages(menu)[0], self.pages(menu, "user=x")[0]]
            self.start(bot_id_reader=broken)
            with self.assertRaises((http.client.HTTPException, OSError)):
                self.ask("POST", "/pages", {"menu": menu, "init_data": init_for()})
        self.assertEqual(statuses, [200, 404, 405, 421, 200, 401])
        for secret in (menu, page_key, "?m="):
            self.assertNotIn(secret, out.getvalue())


if __name__ == "__main__":
    unittest.main()
