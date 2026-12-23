"""Token, key and page store checks (K1, K3, P1-P6). Real path, run in T5: P1 via its listener; macOS, Windows in C3."""
import ast
import base64
import hashlib
import hmac
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from tapglass import core  # noqa: E402

KEY = bytes(range(32))
PID = "0123456789abcdef0123456789abcdef"
POSIX = os.name == "posix"


def mode(path):
    return stat.S_IMODE(os.lstat(path).st_mode)


class Home(unittest.TestCase):
    def setUp(self):
        self.addCleanup(os.umask, os.umask(0o022))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name

    def home(self, name="home"):
        h = os.path.join(self.tmp, name)
        os.mkdir(h, 0o700)
        return h

    def pages(self, home):
        return os.path.join(home, "tapglass", "pages")

    def mkpages(self, home):
        os.mkdir(os.path.join(home, "tapglass"), 0o700)
        os.mkdir(self.pages(home), 0o700)
        return self.pages(home)

    def put(self, directory, name, age=0.0, data=b"<p>x</p>"):
        path = os.path.join(directory, name)
        with open(path, "wb") as f:
            f.write(data)
        os.chmod(path, 0o600)
        t = time.time() - age
        os.utime(path, (t, t))
        return path

    def everything(self, top):
        """Every file below top, links not followed."""
        return sorted(os.path.relpath(os.path.join(d, n), top) for d, _, names in os.walk(top) for n in names)


class Token(unittest.TestCase):
    def test_K1_token_is_v2_with_exact_payload_and_mac(self):
        token = core.mint(KEY, 7, PID, 1000.9, 300)
        version, payload, mac = token.split(".")
        self.assertEqual(version, "v2")
        self.assertEqual(mac, hmac.new(KEY, ("v2." + payload).encode(), hashlib.sha256).hexdigest())
        self.assertNotIn("=", payload)
        raw = base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))
        self.assertNotIn(b" ", raw)
        data = json.loads(raw)
        self.assertEqual(sorted(data), ["e", "i", "n", "p", "u"])
        self.assertEqual((data["u"], data["p"], data["i"], data["e"]), (7, PID, 1000, 1300))
        self.assertRegex(data["n"], r"\A[0-9a-f]{16}\Z")
        self.assertNotEqual(core.mint(KEY, 7, PID, 1000.9, 300), token)

    def test_K3_key_is_stable_in_a_process_and_new_in_another(self):
        first = core.process_key()
        self.assertEqual(len(first), 32)
        self.assertEqual(core.process_key(), first)
        code = "import sys; sys.path.insert(0, sys.argv[1]); from tapglass import core; print(core.process_key().hex())"
        other = subprocess.run([sys.executable, "-c", code, ROOT], capture_output=True, text=True, check=True).stdout.strip()
        self.assertEqual(len(other), 64)
        self.assertNotEqual(other, first.hex())


class Store(Home):
    def test_P1_first_page_makes_private_dirs_and_file(self):
        for umask in (0o022, 0o000):
            with self.subTest(umask=oct(umask)):
                os.umask(umask)
                home = self.home("h%o" % umask)
                pid = core.store_page(home, "<p>héllo</p>", uid=7)
                self.assertRegex(pid, r"\A[0-9a-f]{32}\Z")
                path = os.path.join(self.pages(home), "p.7.%s.html" % pid)
                with open(path, "rb") as f:
                    self.assertEqual(f.read(), "<p>héllo</p>".encode())
                self.assertEqual(os.listdir(self.pages(home)), ["p.7.%s.html" % pid])
                if POSIX:
                    self.assertEqual(mode(os.path.join(home, "tapglass")), 0o700)
                    self.assertEqual(mode(self.pages(home)), 0o700)
                    self.assertEqual(mode(path), 0o600)

    def test_P2_unsafe_store_dirs_are_refused_and_left_alone(self):
        def refused(home):
            before = self.everything(self.tmp)
            with self.assertRaises(core.PageError):
                core.store_page(home, "<p>x</p>", uid=7)
            self.assertEqual(self.everything(self.tmp), before)

        # modes and ownership are POSIX rules; Windows keeps the link and file cases
        kinds = ("symlink", "file") + ((0o750, 0o707, 0o770, "foreign") if POSIX else ())
        for which in ("tapglass", "pages"):
            for kind in kinds:
                with self.subTest(which=which, kind=kind):
                    home = self.home("%s-%s" % (which, kind))
                    parent = home
                    if which == "pages":
                        parent = os.path.join(home, "tapglass")
                        os.mkdir(parent, 0o700)
                    target = os.path.join(parent, which)
                    if kind == "symlink":
                        elsewhere = self.home("else-%s" % which)
                        os.symlink(elsewhere, target)
                        refused(home)
                        self.assertEqual(os.listdir(elsewhere), [])
                    elif kind == "file":
                        open(target, "w").close()
                        refused(home)
                    elif kind == "foreign":
                        os.mkdir(target, 0o700)
                        with mock.patch.object(os, "getuid", return_value=os.getuid() + 1):
                            refused(home)
                    else:
                        os.mkdir(target)
                        os.chmod(target, kind)
                        refused(home)
                        self.assertEqual(mode(target), kind)

    def test_P3_bad_pages_are_refused_and_nothing_is_written(self):
        home = self.home()
        for label, html in (("bytes", b"<p>x</p>"), ("none", None), ("surrogate", "a\ud800b"), ("empty", ""),
                            ("big", "a" * 262145), ("big-utf8", "é" * 131073)):
            with self.subTest(label):
                with self.assertRaises(core.PageError) as caught:
                    core.store_page(home, html, uid=7)
                self.assertNotIn("aaaa", str(caught.exception))
                self.assertEqual(self.everything(home), [])
        self.assertRegex(core.store_page(home, "a" * 262144, uid=7), r"\A[0-9a-f]{32}\Z")

    def test_P4_prune_keeps_newest_hundred_and_touches_nothing_else(self):
        day = 86400
        home = self.home()
        d = self.mkpages(home)
        recent = [self.put(d, "p.7.%032x.html" % n, age=10 + n) for n in range(99)]
        old = self.put(d, "p.8.%032x.html" % 500, age=31 * day)
        stale_tmp = self.put(d, ".tmp." + "a" * 16, age=2 * 3600)
        fresh_tmp = self.put(d, ".tmp." + "b" * 16, age=600)
        other = self.put(d, "notes.txt", age=40 * day)
        os.mkdir(os.path.join(d, "p.7.%032x.html" % 600))
        os.utime(os.path.join(d, "p.7.%032x.html" % 600), (0, 0))
        outside = self.put(self.tmp, "outside", age=40 * day)
        link = os.path.join(d, "p.7.%032x.html" % 700)
        os.symlink(outside, link)
        if os.utime in os.supports_follow_symlinks:
            os.utime(link, (0, 0), follow_symlinks=False)
        pid = core.store_page(home, "<p>new</p>", uid=7)
        new = os.path.join(d, "p.7.%s.html" % pid)
        self.assertTrue(all(os.path.exists(p) for p in recent + [new, fresh_tmp, other, outside]))
        self.assertFalse(os.path.exists(old))
        self.assertFalse(os.path.exists(stale_tmp))
        self.assertTrue(os.path.isdir(os.path.join(d, "p.7.%032x.html" % 600)))
        self.assertTrue(os.path.islink(link))
        # more than a hundred: the count limit takes the oldest
        home = self.home("many")
        d = self.mkpages(home)
        many = [self.put(d, "p.7.%032x.html" % n, age=10 + n) for n in range(120)]
        pid = core.store_page(home, "<p>new</p>", uid=7)
        left = set(os.listdir(d))
        self.assertEqual(left, {os.path.basename(p) for p in many[:99]} | {"p.7.%s.html" % pid})
        # a clock that jumped: the page just written is never the one removed
        home = self.home("skew")
        d = self.mkpages(home)
        for n in range(100):
            self.put(d, "p.7.%032x.html" % n, age=-3600 - n)
        pid = core.store_page(home, "<p>new</p>", uid=7)
        self.assertIn("p.7.%s.html" % pid, os.listdir(d))
        self.assertEqual(len(os.listdir(d)), 100)

    def test_P5_two_writers_keep_their_last_pages(self):
        home = self.home()
        d = self.mkpages(home)
        for n in range(90):
            self.put(d, "p.9.%032x.html" % n, age=100 + n)
        ids = {1: [], 2: []}
        errors = []

        def run(uid):
            try:
                for _ in range(60):
                    ids[uid].append(core.store_page(home, "<p>x</p>", uid=uid))
            except BaseException as e:  # a failure in a thread must fail the test
                errors.append(e)

        threads = [threading.Thread(target=run, args=(uid,)) for uid in (1, 2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        self.assertEqual(len(set(ids[1] + ids[2])), 120)
        left = os.listdir(d)
        self.assertLessEqual(len(left), 100)
        for uid in (1, 2):
            self.assertIn("p.%d.%s.html" % (uid, ids[uid][-1]), left)

    def test_R1_temp_file_name_is_one_the_prune_recognises(self):
        home = self.home()
        seen = []
        real = os.replace

        def spy(src, dst, *a, **k):
            seen.append(os.path.basename(src))
            return real(src, dst, *a, **k)

        with mock.patch.object(os, "replace", spy):
            core.store_page(home, "<p>x</p>", uid=7)
        self.assertEqual(len(seen), 1)
        self.assertRegex(seen[0], r"\A\.tmp\.[0-9a-f]{16}\Z")

    def test_R2_directory_made_by_another_writer_meanwhile(self):
        real = os.mkdir

        def raced(mode_of_other):
            def mkdir(path, mode=0o777, *a, **k):
                real(path, 0o700)
                os.chmod(path, mode_of_other)
                raise FileExistsError(path)
            return mkdir

        home = self.home("private")
        with mock.patch.object(os, "mkdir", raced(0o700)):
            pid = core.store_page(home, "<p>x</p>", uid=7)
        self.assertEqual(os.listdir(self.pages(home)), ["p.7.%s.html" % pid])
        home = self.home("open")
        with mock.patch.object(os, "mkdir", raced(0o777 if POSIX else 0o700)):
            if POSIX:
                with self.assertRaises(core.PageError):
                    core.store_page(home, "<p>x</p>", uid=7)
        self.assertEqual(self.everything(home), [])


class Portable(unittest.TestCase):
    def test_P6_posix_only_calls_are_guarded(self):
        for module in ("core.py", "store.py"):
            with self.subTest(module):
                self.check_guarded(module)

    def check_guarded(self, module):
        with open(os.path.join(ROOT, "tapglass", module), encoding="utf-8") as f:
            source = f.read()
        self.assertIsNone(re.search(r"dir_fd|fchmod", source))
        self.assertIn("O_NOFOLLOW", source)
        self.assertIn("getuid", source)
        unguarded = []

        def walk(node, guarded):
            if isinstance(node, (ast.If, ast.IfExp, ast.BoolOp)):
                test = node if isinstance(node, ast.BoolOp) else node.test
                text = ast.get_source_segment(source, test) or ""
                guarded = guarded or "os.name" in text or "hasattr(os" in text
            if (isinstance(node, ast.Attribute) and node.attr in ("getuid", "O_NOFOLLOW")) and not guarded:
                unguarded.append(node.lineno)
            for child in ast.iter_child_nodes(node):
                walk(child, guarded)

        walk(ast.parse(source), False)
        self.assertEqual(unguarded, [])


if __name__ == "__main__":
    unittest.main()
