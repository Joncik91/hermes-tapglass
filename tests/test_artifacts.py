"""The artifact store and reading it through the viewer (A1-A15).

Real path: A7 goes through TapglassAdapter.connect() (what the gateway calls), then HTTP to its port."""
import asyncio
import functools
import http.client
import json
import os
import random
import re
import socket
import stat
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "viewer"))
sys.path.insert(0, os.path.join(ROOT, "tests"))
sys.path.insert(0, os.path.join(ROOT, "tests", "hermes_stub"))
import hermes_constants  # noqa: E402
import server as S  # noqa: E402
from tapglass import core  # noqa: E402
from test_adapter import Ctx, free_port, load_plugin  # noqa: E402
from test_initdata import BOT_ID, PUB, fields, sign_ed  # noqa: E402

NOW = 1_800_000_000
POSIX = os.name == "posix"
CSP_PAGE = ("sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
            "img-src data:; connect-src 'none'; form-action 'none'; base-uri 'none'; frame-src 'none'; "
            "frame-ancestors 'self' https://web.telegram.org https://telegram.org")
GONE = (404, b'{"error": "gone"}')


def mode(path):
    return stat.S_IMODE(os.lstat(path).st_mode)


def init_for(uid=7, auth_date=NOW - 5):
    return sign_ed(fields(auth_date=auth_date, user={"id": uid, "first_name": "T"}))


def valid_name(name):
    """C1's name rule, written as a loop: the oracle must not share the code's regex."""
    if type(name) is not str or not 1 <= len(name) <= 40:
        return False
    for i, c in enumerate(name):
        if c in "abcdefghijklmnopqrstuvwxyz0123456789":
            continue
        if c != "-" or i == 0 or i == len(name) - 1:
            return False
    return True


class Died(BaseException):
    """The process dying: not an error any handler may swallow."""


class Base(unittest.TestCase):
    def setUp(self):
        self.addCleanup(os.umask, os.umask(0o022))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.home = self.new_home("home")
        self.now = [NOW]
        self.reads = []

    def store(self):
        try:
            from tapglass import store
        except ImportError:
            self.fail("tapglass.store is missing")
        return store

    def new_home(self, label):
        home = os.path.join(self.tmp, label)
        os.mkdir(home, 0o700)
        return home

    def artifacts(self, home=None):
        return os.path.join(home or self.home, "tapglass", "artifacts")

    def folder(self, name, uid=7, home=None):
        return os.path.join(self.artifacts(home), "a.%d.%s" % (uid, name))

    def meta(self, name, uid=7, home=None):
        with open(os.path.join(self.folder(name, uid, home), "artifact.json"), "rb") as f:
            return json.loads(f.read())

    def key(self, name, uid=7):
        return self.meta(name, uid)["key"]

    def content(self, path):
        with open(path, "rb") as f:
            return f.read()

    def write(self, path, data):
        with open(path, "wb") as f:
            f.write(data)
        os.chmod(path, 0o600)

    def snapshot(self, top):
        """Every entry below top with its type, mode and content; links are not followed."""
        found = {}
        for directory, dirs, names in os.walk(top):
            for n in dirs + names:
                path = os.path.join(directory, n)
                st = os.lstat(path)
                if stat.S_ISLNK(st.st_mode):
                    value = os.readlink(path)
                elif stat.S_ISREG(st.st_mode):
                    value = self.content(path)
                else:
                    value = None
                found[os.path.relpath(path, top)] = (stat.S_IFMT(st.st_mode), stat.S_IMODE(st.st_mode), value)
        return found

    # ---- the viewer
    def serve(self):
        reader = functools.partial(self.store().read, self.home)

        def counted(*args):
            self.reads.append(args)
            return reader(*args)

        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        sock.listen(128)
        self.port = sock.getsockname()[1]
        cfg = S.Config(key=bytes(range(32)), allow=7, bot_id_reader=lambda: BOT_ID,
                       public_key_hex=PUB, origin="http://127.0.0.1:%d" % self.port, ts_login=None,
                       clock=lambda: self.now[0], read_artifact=counted,
                       read_pages=functools.partial(self.store().pages, self.home))
        srv = S.build_server(cfg, sock)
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

    def post(self, body):
        """POST /session, outside the rate window of the requests before it."""
        self.now[0] += 1
        status, _, data = self.request("POST", "/session", body)
        return status, data

    def sign_in(self, name, key, init=None):
        if init is None:
            init = init_for(auth_date=self.now[0] - 4)
        return self.post({"name": name, "key": key, "init_data": init})

    def page(self, data):
        return self.request("GET", "/app/page?t=" + json.loads(data)["page"])


class Store(Base):
    def test_A1_first_save_makes_private_folders_and_two_files(self):
        store = self.store()
        for umask in (0o022, 0o000):
            with self.subTest(umask=oct(umask)):
                os.umask(umask)
                home = self.new_home("h%o" % umask)
                self.assertEqual(store.save(home, 7, "costs", "<p>héllo</p>"), 1)
                folder = self.folder("costs", home=home)
                self.assertEqual(os.listdir(self.artifacts(home)), ["a.7.costs"])
                self.assertEqual(sorted(os.listdir(folder)), ["artifact.json", "v.1.html"])
                self.assertEqual(self.content(os.path.join(folder, "v.1.html")), "<p>héllo</p>".encode())
                private = [(p, 0o700) for p in (os.path.join(home, "tapglass"), self.artifacts(home), folder)]
                private += [(os.path.join(folder, n), 0o600) for n in ("artifact.json", "v.1.html")]
                for path, wanted in private if POSIX else ():
                    self.assertEqual(mode(path), wanted, path)
                meta = self.meta("costs", home=home)
                self.assertEqual(sorted(meta), ["key", "v"])
                self.assertEqual(meta["v"], 1)
                self.assertRegex(meta["key"], r"\A[0-9a-f]{32}\Z")

    def test_A2_second_save_adds_a_version_and_keeps_the_key(self):
        store = self.store()
        store.save(self.home, 7, "costs", "<p>one</p>")
        key = self.key("costs")
        self.assertEqual(store.save(self.home, 7, "costs", "<p>two</p>"), 2)
        folder = self.folder("costs")
        self.assertEqual(sorted(os.listdir(folder)), ["artifact.json", "v.1.html", "v.2.html"])
        self.assertEqual(self.content(os.path.join(folder, "v.1.html")), b"<p>one</p>")
        self.assertEqual(self.content(os.path.join(folder, "v.2.html")), b"<p>two</p>")
        self.assertEqual(self.key("costs"), key)
        store.save(self.home, 7, "other", "<p>x</p>")
        self.assertNotEqual(self.key("other"), key)

    def test_A3_only_a_name_of_the_contract_is_saved(self):
        store = self.store()
        bad = ["", "-a", "a-", "A", "a b", "../x", "a/b", "a.b", "é", "a\n", "a" * 41, None, 5]
        for name in bad:
            with self.subTest(name=name):
                with self.assertRaises(core.PageError):
                    store.save(self.home, 7, name, "<p>x</p>")
                self.assertEqual(self.snapshot(self.home), {})
        for name in ("a", "7", "con", "b" * 40):
            with self.subTest(name=name):
                self.assertEqual(store.save(self.home, 7, name, "<p>x</p>"), 1)
        # generated input space: seed 20261222, 500 strings
        rng = random.Random(20261222)
        noise = ["a", "z", "A", "0", "9", "-", ".", "/", "\\", " ", "\n", "é"]
        names = []
        for n in range(500):
            if n % 5 == 0:
                length = rng.randint(1, 40)
                name = "".join(rng.choice("az09-") for _ in range(length)).strip("-") or "a"
            else:
                name = "".join(rng.choice(noise) for _ in range(rng.randint(0, 45)))
                if n % 5 == 1:
                    name = name[:rng.randint(0, 4)]
            names.append(name)
        home = self.new_home("generated")
        saved = set()
        for name in names:
            if valid_name(name):
                store.save(home, 7, name, "<p>x</p>")
                saved.add("a.7." + name)
            else:
                with self.assertRaises(core.PageError, msg=repr(name)):
                    store.save(home, 7, name, "<p>x</p>")
        self.assertGreater(len(saved), 50)
        self.assertEqual(set(os.listdir(self.artifacts(home))), saved)
        self.assertEqual(os.listdir(home), ["tapglass"])
        self.assertEqual(os.listdir(os.path.join(home, "tapglass")), ["artifacts"])
        self.assertEqual(sorted(os.listdir(self.tmp)), ["generated", "home"])

    def test_A4_bad_text_is_refused_and_nothing_is_written(self):
        store = self.store()
        for label, html in (("bytes", b"<p>x</p>"), ("none", None), ("surrogate", "a\ud800b"), ("empty", ""),
                            ("big", "a" * 262145), ("big-utf8", "é" * 131073)):
            with self.subTest(label):
                with self.assertRaises(core.PageError) as caught:
                    store.save(self.home, 7, "costs", html)
                self.assertNotIn("aaaa", str(caught.exception))
                self.assertNotIn("éééé", str(caught.exception))
                self.assertEqual(self.snapshot(self.home), {})
        self.assertEqual(store.save(self.home, 7, "costs", "a" * 262144), 1)

    def test_A5_an_unsafe_folder_is_refused_for_save_and_read(self):
        store = self.store()
        for which in ("tapglass", "artifacts", "folder"):
            for kind in ("symlink", "file", "group-readable", "foreign"):
                if not POSIX and kind in ("group-readable", "foreign"):
                    continue                # permissions and owners are checked on POSIX only
                with self.subTest(which=which, kind=kind):
                    home = self.new_home("%s-%s" % (which, kind))
                    store.save(home, 7, "costs", "<p>x</p>")
                    key = self.meta("costs", home=home)["key"]
                    target = {"tapglass": os.path.join(home, "tapglass"), "artifacts": self.artifacts(home),
                              "folder": self.folder("costs", home=home)}[which]
                    self.assertEqual(store.read(home, 7, "costs", key), b"<p>x</p>")
                    owner = None
                    if kind == "symlink":
                        os.rename(target, home + ".aside")
                        os.symlink(home + ".aside", target)
                    elif kind == "file":
                        os.rename(target, home + ".aside")
                        self.write(target, b"")
                    elif kind == "group-readable":
                        os.chmod(target, 0o750)
                    else:
                        owner = os.lstat(target).st_ino
                    before = self.snapshot(home)
                    with self.foreign(owner):
                        with self.assertRaises(core.PageError):
                            store.save(home, 7, "costs", "<p>new</p>")
                        with self.assertRaises(core.PageError):
                            store.read(home, 7, "costs", key)
                    self.assertEqual(self.snapshot(home), before)

    def foreign(self, inode):
        """Make the one folder with this inode look like another user's; None changes nothing."""
        def wrap(real):
            def call(*args, **kwargs):
                st = real(*args, **kwargs)
                if inode is not None and st.st_ino == inode:
                    values = list(st)
                    values[4] = st.st_uid + 1
                    return os.stat_result(values)
                return st
            return call

        return mock.patch.multiple(os, lstat=wrap(os.lstat), stat=wrap(os.stat), fstat=wrap(os.fstat))

    def test_A6_dying_before_the_rename_leaves_the_old_state(self):
        store = self.store()
        real_rename, real_replace = os.rename, os.replace

        def dies_at(final, real):
            def call(src, dst, *args, **kwargs):
                if os.path.basename(os.fspath(dst)) == final:
                    raise Died()
                return real(src, dst, *args, **kwargs)
            return call

        def killed_save(final, html):
            with mock.patch.multiple(os, rename=dies_at(final, real_rename), replace=dies_at(final, real_replace)):
                with self.assertRaises(Died):
                    store.save(self.home, 7, "costs", html)

        killed_save("a.7.costs", "<p>lost</p>")
        self.assertFalse(os.path.lexists(self.folder("costs")))
        self.assertEqual(store.save(self.home, 7, "costs", "<p>one</p>"), 1)
        key = self.key("costs")
        killed_save("v.2.html", "<p>lost</p>")
        self.assertEqual(store.read(self.home, 7, "costs", key), b"<p>one</p>")
        self.assertEqual(store.save(self.home, 7, "costs", "<p>two</p>"), 2)
        self.assertEqual(store.read(self.home, 7, "costs", key), b"<p>two</p>")

    def test_A14_unknown_files_are_ignored_and_kept(self):
        store = self.store()
        store.save(self.home, 7, "costs", "<p>one</p>")
        key = self.key("costs")
        unknown = ["data.json", "v.01.html", "v.09.html", "v.x.html"]
        for name in unknown:
            self.write(os.path.join(self.folder("costs"), name), b"UNKNOWN")
        self.assertEqual(store.read(self.home, 7, "costs", key), b"<p>one</p>")
        self.assertEqual(store.save(self.home, 7, "costs", "<p>two</p>"), 2)
        self.assertEqual(store.read(self.home, 7, "costs", key), b"<p>two</p>")
        for name in unknown:
            self.assertEqual(self.content(os.path.join(self.folder("costs"), name)), b"UNKNOWN", name)

    def test_A15_two_writers_of_one_new_name_lose_nothing(self):
        store = self.store()
        self.addCleanup(sys.setswitchinterval, sys.getswitchinterval())
        sys.setswitchinterval(1e-6)
        start = threading.Barrier(2)
        numbers, errors = {}, []

        def run(who):
            try:
                start.wait()
                for n in range(20):
                    text = "<p>%s %d</p>" % (who, n)
                    numbers[text] = store.save(self.home, 7, "shared", text)
            except BaseException as e:  # a failure in a thread must fail the test
                errors.append(e)

        threads = [threading.Thread(target=run, args=(who,)) for who in ("x", "y")]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        self.assertEqual(sorted(numbers.values()), list(range(1, 41)))
        folder = self.folder("shared")
        self.assertEqual(sorted(os.listdir(folder)),
                         sorted(["artifact.json"] + ["v.%d.html" % n for n in range(31, 41)]))
        for text, n in numbers.items():
            if n < 31:
                continue
            self.assertEqual(self.content(os.path.join(folder, "v.%d.html" % n)), text.encode())


class Keep(Base):
    """S4: what a save removes, and S2a: the folder rule on the button path."""

    def versions(self, name):
        return sorted(int(n.split(".")[1]) for n in os.listdir(self.folder(name)) if n.startswith("v."))

    def fill(self, store, count, name="costs"):
        for n in range(1, count + 1):
            self.assertEqual(store.save(self.home, 7, name, "<p>%d</p>" % n), n)

    def test_E1_the_eleventh_version_removes_the_oldest(self):
        store = self.store()
        self.fill(store, 10)
        info = os.path.join(self.folder("costs"), "artifact.json")
        before = (self.content(info), os.stat(info).st_mtime_ns)
        self.assertEqual(self.versions("costs"), list(range(1, 11)))
        self.assertEqual(store.save(self.home, 7, "costs", "<p>11</p>"), 11)
        self.assertEqual(self.versions("costs"), list(range(2, 12)))
        self.assertEqual(store.read(self.home, 7, "costs", self.key("costs")), b"<p>11</p>")
        self.assertEqual((self.content(info), os.stat(info).st_mtime_ns), before)

    def test_E2_a_failed_removal_does_not_fail_the_save(self):
        store = self.store()
        self.fill(store, 10)
        real_unlink, real_remove, failed = os.unlink, os.remove, []

        def fails_once(real):
            def call(path, *args, **kwargs):
                if os.path.basename(os.fspath(path)) == "v.1.html" and not failed:
                    failed.append(path)
                    raise PermissionError(13, "no")
                return real(path, *args, **kwargs)
            return call

        with mock.patch.multiple(os, unlink=fails_once(real_unlink), remove=fails_once(real_remove)):
            self.assertEqual(store.save(self.home, 7, "costs", "<p>11</p>"), 11)
        self.assertEqual(len(failed), 1)
        self.assertEqual(self.versions("costs"), list(range(1, 12)))
        self.assertEqual(store.save(self.home, 7, "costs", "<p>12</p>"), 12)
        self.assertEqual(self.versions("costs"), list(range(3, 13)))

    def test_E7_age_removes_nothing(self):
        store = self.store()
        store.save(self.home, 7, "old", "<p>old</p>")
        key = self.key("old")
        then = time.time() - 400 * 86400
        for path in (os.path.join(self.folder("old"), "v.1.html"), os.path.join(self.folder("old"), "artifact.json"),
                     self.folder("old")):
            os.utime(path, (then, then))
        for n in range(15):
            store.save(self.home, 7, "other", "<p>%d</p>" % n)
            store.save(self.home, 7, "new-%d" % n, "<p>x</p>")
        self.assertEqual(store.read(self.home, 7, "old", key), b"<p>old</p>")

    def test_E8_only_temp_entries_older_than_an_hour_go(self):
        store = self.store()
        store.save(self.home, 7, "costs", "<p>one</p>")
        outside = os.path.join(self.tmp, "outside-dir")
        os.mkdir(outside, 0o700)
        self.write(os.path.join(outside, "keep"), b"KEEP")
        old, young = time.time() - 7200, time.time() - 600
        folder = self.folder("costs")
        gone, kept = [], []

        def age(path, when, into):
            can = os.utime in os.supports_follow_symlinks
            if os.path.islink(path) and not can:
                return                              # Windows cannot set a link's own time
            how = {"follow_symlinks": False} if can else {}
            os.utime(path, (when, when), **how)
            into.append(path)

        for letter, when, into in (("a", old, gone), ("b", young, kept)):
            made = os.path.join(self.artifacts(), ".tmp." + letter * 16)
            os.mkdir(made, 0o700)
            self.write(os.path.join(made, "v.1.html"), b"x")
            age(made, when, into)
            written = os.path.join(folder, ".tmp." + letter * 16)
            self.write(written, b"x")
            age(written, when, into)
        link_dir = os.path.join(self.artifacts(), ".tmp." + "c" * 16)
        os.symlink(outside, link_dir)
        age(link_dir, old, gone)
        link_file = os.path.join(folder, ".tmp." + "d" * 16)
        os.symlink(os.path.join(outside, "keep"), link_file)
        age(link_file, old, gone)
        notes = os.path.join(folder, "notes.txt")
        self.write(notes, b"n")
        age(notes, old, kept)
        self.assertEqual(store.save(self.home, 7, "costs", "<p>two</p>"), 2)
        self.assertEqual([p for p in gone if os.path.lexists(p)], [])
        self.assertEqual([p for p in kept if not os.path.lexists(p)], [])
        self.assertEqual(os.listdir(outside), ["keep"])
        self.assertEqual(self.content(os.path.join(outside, "keep")), b"KEEP")

    @unittest.skipUnless(POSIX, "folder permissions are checked on POSIX only")
    def test_S2a_the_button_path_refuses_an_unsafe_folder(self):
        store = self.store()
        for label, broken in (("open-artifact", lambda h: self.folder("costs", home=h)),
                              ("open-artifacts", self.artifacts),
                              ("open-tapglass", lambda h: os.path.join(h, "tapglass"))):
            with self.subTest(label):
                home = self.new_home(label)
                store.save(home, 7, "costs", "<p>one</p>")
                os.chmod(broken(home), 0o777)
                for call in (lambda: store.key(home, 7, "costs"), lambda: store.version_path(home, 7, "costs", 1)):
                    with self.assertRaises(core.PageError) as caught:
                        call()
                    if label == "open-artifact":
                        self.assertEqual(str(caught.exception),
                                         '"costs" is damaged: send /tapglass delete costs')


class Viewer(Base):
    def test_A7_the_newest_version_opens_once_through_the_adapter(self):
        store = self.store()
        store.save(self.home, 7, "costs", "<p>one</p>")
        store.save(self.home, 7, "costs", "<p>two héllo</p>")
        hermes_constants.HOME, hermes_constants.ROUTING_HOME = self.home, None
        self.port = free_port()
        plugin = load_plugin()
        ctx = Ctx({"origin": "http://127.0.0.1:%d" % self.port, "allow": 7, "port": self.port,
                   "test_mode": True, "test_public_key_hex": PUB})
        plugin.register(ctx)
        adapter = ctx.platforms[0]["adapter_factory"](None)
        loop = asyncio.new_event_loop()
        self.addCleanup(loop.close)
        self.addCleanup(lambda: loop.run_until_complete(adapter.disconnect()))
        for factory in ctx.handlers:
            factory(types.SimpleNamespace(bot=types.SimpleNamespace(id=BOT_ID)), None)
        self.assertIs(loop.run_until_complete(adapter.connect()), True)
        status, _, data = self.request("POST", "/session", {"name": "costs", "key": self.key("costs"),
                                                            "init_data": init_for(auth_date=int(time.time()) - 5)})
        self.assertEqual(status, 200, data)
        self.assertEqual(set(json.loads(data)), {"page"})
        status, headers, body = self.page(data)
        self.assertEqual((status, body), (200, "<p>two héllo</p>".encode()))
        self.assertEqual({k: headers.get(k) for k in ("content-type", "cache-control", "x-content-type-options",
                                                      "referrer-policy", "content-security-policy")},
                         {"content-type": "text/html; charset=utf-8", "cache-control": "no-store",
                          "x-content-type-options": "nosniff", "referrer-policy": "no-referrer",
                          "content-security-policy": CSP_PAGE})
        self.assertEqual(self.page(data)[0], 404)

    def test_A8_the_same_link_signs_in_again_and_again(self):
        self.store().save(self.home, 7, "costs", "<p>one</p>")
        self.serve()
        key = self.key("costs")
        for turn in range(3):
            self.now[0] += 400
            status, data = self.sign_in("costs", key)
            self.assertEqual(status, 200, (turn, data))
            self.assertEqual(self.page(data)[2], b"<p>one</p>")

    def test_A9_a_bad_sign_in_is_refused(self):
        self.store().save(self.home, 7, "costs", "<p>one</p>")
        self.serve()
        key = self.key("costs")

        def answer(init):
            status, data = self.sign_in("costs", key, init)
            return status, json.loads(data)["error"]

        self.assertEqual(answer(init_for(auth_date=self.now[0] + 1 - 301)), (401, "init_expired"))
        self.assertEqual(answer(init_for(auth_date=self.now[0] + 1 + 31)), (401, "init_from_future"))
        self.assertEqual(answer(init_for(8, auth_date=self.now[0] - 4)), (401, "not_allowlisted"))
        good = init_for(auth_date=self.now[0] - 4)
        status, error = answer(good.replace("AAFAKE", "BBFAKE"))
        self.assertEqual(status, 401)
        self.assertRegex(error, r"\Ainit_[a-z_]+\Z")

    def refused_links(self):
        store = self.store()
        store.save(self.home, 7, "costs", "<p>one</p>")
        store.save(self.home, 7, "other", "<p>two</p>")
        store.save(self.home, 8, "theirs", "<p>eight</p>")
        return [("costs", "0" * 32), ("costs", self.key("other")), ("missing", self.key("costs")),
                ("theirs", self.key("theirs", uid=8))]

    def test_A10_every_link_that_is_not_his_gets_the_same_answer(self):
        links = self.refused_links()
        self.serve()
        for name, key in links:
            with self.subTest(name=name):
                self.assertEqual(self.sign_in(name, key), GONE)

    def test_A11_the_store_is_not_read_before_the_sign_in_is_checked(self):
        links = self.refused_links()
        self.serve()
        for name, key in links:
            with self.subTest(name=name):
                for init in ("user=x", init_for(auth_date=NOW - 900), init_for(8, auth_date=self.now[0] - 4)):
                    status, _ = self.sign_in(name, key, init)
                    self.assertEqual(status, 401)
        self.assertEqual(self.reads, [])

    def test_A12_a_body_of_another_shape_is_a_bad_request(self):
        self.store().save(self.home, 7, "costs", "<p>one</p>")
        self.serve()
        key = self.key("costs")
        good = {"name": "costs", "key": key, "init_data": init_for()}
        bodies = [dict(good, x="1")]
        bodies += [{k: v for k, v in good.items() if k != drop} for drop in ("name", "key", "init_data")]
        bodies += [dict(good, key=k) for k in (key[:31], key + "0", "AB" * 16, 5, None)]
        bodies += [dict(good, name=n) for n in ("", "-a", "a-", "A", "a b", "../x", "a.b", "a\n", "a" * 41, 5, None)]
        bodies += [dict(good, init_data=5)]
        for body in bodies:
            with self.subTest(body={k: v for k, v in body.items() if k != "init_data"}):
                self.assertEqual(self.post(body), (400, b'{"error": "bad_request"}'))
        self.assertEqual(self.reads, [])

    def test_A13_a_damaged_artifact_is_never_opened_or_written(self):
        store = self.store()
        self.serve()
        outside = os.path.join(self.tmp, "outside")
        self.write(outside, b"<p>TOPSECRET</p>")

        def replace(path, make):
            os.unlink(path)
            make(path)

        def page(make):
            return lambda folder, meta: replace(os.path.join(folder, "v.2.html"), make)

        def info(data):
            return lambda folder, meta: replace(os.path.join(folder, "artifact.json"), lambda p: self.write(p, data(meta)))

        def linked_info(folder, meta):
            copy = os.path.join(self.tmp, "json-" + meta["key"])
            self.write(copy, json.dumps(meta).encode())
            replace(os.path.join(folder, "artifact.json"), lambda p: os.symlink(copy, p))

        damage = {
            "page-link": page(lambda p: os.symlink(outside, p)),
            "page-folder": page(lambda p: os.mkdir(p, 0o700)),
            "page-empty": page(lambda p: self.write(p, b"")),
            "page-big": page(lambda p: self.write(p, b"a" * 262145)),
            "json-text": info(lambda meta: b"not json"),
            "json-big": info(lambda meta: json.dumps(meta).encode() + b" " * 1100),
            "json-v2": info(lambda meta: json.dumps({"v": 2, "key": meta["key"]}).encode()),
            "json-key": info(lambda meta: json.dumps({"v": 1, "key": meta["key"].upper().replace("0", "A")}).encode()),
            "json-link": linked_info,
        }
        for label, break_it in damage.items():
            with self.subTest(label):
                store.save(self.home, 7, label, "<p>good</p>")
                store.save(self.home, 7, label, "<p>newer</p>")
                meta = self.meta(label)
                break_it(self.folder(label), meta)
                before = self.snapshot(self.folder(label))
                self.assertEqual(self.sign_in(label, meta["key"]), GONE)
                with self.assertRaises(core.PageError) as caught:
                    store.save(self.home, 7, label, "<p>again</p>")
                self.assertEqual(str(caught.exception), '"%s" is damaged: send /tapglass delete %s' % (label, label))
                self.assertEqual(self.snapshot(self.folder(label)), before)
                self.assertEqual(self.content(outside), b"<p>TOPSECRET</p>")


if __name__ == "__main__":
    unittest.main()
