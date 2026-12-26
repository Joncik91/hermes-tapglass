"""The menu key file and the page list in the store (menu button spec, M1a: A1-A4, A13, A15, A16).
Real path: the two store functions on a real folder on disk, in a new process for A2.
Input space: the content of menu.json, every listed shape (A3, A15)."""
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from tapglass import core, store  # noqa: E402

POSIX = os.name == "posix"
HEX32 = re.compile(r"[0-9a-f]{32}\Z")


def mode(path):
    return stat.S_IMODE(os.lstat(path).st_mode)


def raw(key):
    return ('{"v":1,"key":"%s"}' % key).encode("ascii")


def read(path):
    with open(path, "rb") as fh:
        return fh.read()


def write(path, data):
    with open(path, "wb") as fh:
        fh.write(data)
    os.chmod(path, 0o600)


class Home(unittest.TestCase):
    def setUp(self):
        self.addCleanup(os.umask, os.umask(0o022))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.count = 0

    def home(self):
        self.count += 1
        h = os.path.join(self.tmp, "home%d" % self.count)
        os.mkdir(h, 0o700)
        return h

    def menu(self, home):
        return os.path.join(home, "tapglass", "menu.json")

    def page(self, home, name, date, uid=7):
        store.put(home, uid, name, "<p>%s</p>" % name)
        folder = os.path.join(home, "tapglass", "artifacts", "a.%d.%s" % (uid, name))
        os.utime(os.path.join(folder, "v.1.html"), (date, date))
        return folder

    def three(self, home):
        """costs (22 Dec), trip (23 Dec), a damaged old; another user's page."""
        self.page(home, "costs", 1797897600.5)
        self.page(home, "trip", 1797984000.25)
        os.remove(os.path.join(self.page(home, "old", 1797800000), "artifact.json"))
        self.page(home, "other", 1798000000, uid=8)

    def expected(self, home):
        return [{"name": "old", "key": None, "date": 0},
                {"name": "trip", "key": store.key(home, 7, "trip"), "date": 1797984000},
                {"name": "costs", "key": store.key(home, 7, "costs"), "date": 1797897600}]


class Key(Home):
    def test_A1_first_call_makes_the_file_and_the_second_returns_the_same_key(self):
        os.umask(0o000)
        home = self.home()
        first = store.menu_on(home)
        new_file = mode(self.menu(home))
        second = store.menu_on(home)
        self.assertEqual(new_file, 0o600 if POSIX else new_file)
        self.assertEqual(second, first)
        self.assertRegex(first, HEX32)
        self.assertEqual(read(self.menu(home)), raw(first))
        want = (0o600, 0o700) if POSIX else (mode(self.menu(home)), mode(os.path.dirname(self.menu(home))))
        self.assertEqual((mode(self.menu(home)), mode(os.path.dirname(self.menu(home)))), want)
        self.assertNotEqual(store.menu_on(self.home()), first)

    def test_A2_the_key_is_on_disk_and_a_deleted_file_gives_a_new_one(self):
        home = self.home()
        first = store.menu_on(home)
        before = read(self.menu(home))
        code = ("import sys; sys.path.insert(0, sys.argv[1]); from tapglass import store; "
                "print(store.menu_on(sys.argv[2]))")
        other = subprocess.run([sys.executable, "-B", "-c", code, ROOT, home],
                               capture_output=True, text=True, check=True).stdout.strip()
        self.assertEqual(other, first)
        self.assertEqual(read(self.menu(home)), before)
        os.remove(self.menu(home))
        self.assertNotEqual(store.menu_on(home), first)

    def test_A3_a_broken_file_counts_as_absent_and_is_replaced(self):
        old = "0123456789abcdef0123456789abcdef"
        upper = old.upper()
        shapes = {"empty": b"", "not json": b"{v:1", "over 1 KiB": raw(old) + b" " * 1100,
                  "v 2": b'{"v":2,"key":"%s"}' % old.encode(), "upper-case key": raw(upper),
                  "extra key": b'{"v":1,"key":"%s","x":1}' % old.encode(), "a list": b"[1]",
                  "true for 1": b'{"v":true,"key":"%s"}' % old.encode(), "link": None}
        for label, data in shapes.items():
            with self.subTest(label):
                home = self.home()
                os.mkdir(os.path.join(home, "tapglass"), 0o700)
                target = os.path.join(self.tmp, "outside-%d" % self.count)
                write(target, raw(old))
                if data is None:
                    os.symlink(target, self.menu(home))
                else:
                    write(self.menu(home), data)
                with self.assertRaises(core.PageError):
                    store.pages(home, 7, upper if label == "upper-case key" else old)
                new = store.menu_on(home)
                self.assertNotIn(new, (old, upper))
                self.assertFalse(os.path.islink(self.menu(home)))
                self.assertEqual(read(self.menu(home)), raw(new))
                self.assertEqual(read(target), raw(old))

    @unittest.skipUnless(POSIX, "POSIX modes and links")
    def test_A4_an_unsafe_folder_or_a_folder_for_the_file_is_refused(self):
        kept = raw("0123456789abcdef0123456789abcdef")

        def linked(home):
            real = os.path.join(self.tmp, "real-%d" % self.count)
            os.mkdir(real, 0o700)
            write(os.path.join(real, "menu.json"), kept)
            os.symlink(real, os.path.join(home, "tapglass"))

        def open_to_group(home):
            os.mkdir(os.path.join(home, "tapglass"), 0o700)
            write(self.menu(home), kept)
            os.chmod(os.path.join(home, "tapglass"), 0o750)

        def folder(home):
            os.mkdir(os.path.join(home, "tapglass"), 0o700)
            os.mkdir(self.menu(home), 0o700)
            write(os.path.join(self.menu(home), "inside"), kept)

        for build, holds in ((linked, self.menu), (open_to_group, self.menu),
                             (folder, lambda h: os.path.join(self.menu(h), "inside"))):
            with self.subTest(build.__name__):
                home = self.home()
                build(home)
                with self.assertRaises(core.PageError):
                    store.menu_on(home)
                self.assertEqual(read(holds(home)), kept)
                self.assertEqual(os.listdir(os.path.join(home, "tapglass")), ["menu.json"])

    @unittest.skipUnless(POSIX, "POSIX modes")
    def test_A15_a_wide_mode_keeps_the_key_and_menu_on_makes_it_private(self):
        for wide in (0o644, 0o666):
            with self.subTest(oct(wide)):
                home = self.home()
                self.page(home, "trip", 1797984000)
                key = store.menu_on(home)
                os.chmod(self.menu(home), wide)
                self.assertEqual([p["name"] for p in store.pages(home, 7, key)], ["trip"])
                self.assertEqual(mode(self.menu(home)), wide)
                self.assertEqual(store.menu_on(home), key)
                self.assertEqual(read(self.menu(home)), raw(key))
                self.assertEqual(mode(self.menu(home)), 0o600)


class Cleanup(Home):
    @unittest.skipUnless(POSIX, "POSIX modes and links")
    def test_A17_an_unsafe_folder_refuses_the_list(self):
        def wide(m):
            def change(tap):
                os.chmod(tap, m)
                return lambda: os.chmod(tap, 0o700)
            return change

        def linked(tap):
            real = os.path.join(self.tmp, "moved-%d" % self.count)
            os.rename(tap, real)
            os.symlink(real, tap)

            def back():
                os.remove(tap)
                os.rename(real, tap)
            return back

        for label, change in (("0750", wide(0o750)), ("0701", wide(0o701)), ("link", linked)):
            with self.subTest(label):
                home = self.home()
                self.three(home)
                menu = store.menu_on(home)
                tap = os.path.join(home, "tapglass")
                kept = read(self.menu(home))
                back = change(tap)
                modes = (mode(os.path.realpath(tap)), mode(self.menu(home)))
                with mock.patch.object(store, "artifacts", wraps=store.artifacts) as listing:
                    with self.assertRaisesRegex(core.PageError, "refusing unsafe store directory"):
                        store.pages(home, 7, menu)
                self.assertEqual(listing.call_count, 0)
                self.assertEqual((mode(os.path.realpath(tap)), mode(self.menu(home))), modes)
                self.assertEqual(read(self.menu(home)), kept)
                back()
                self.assertEqual(store.pages(home, 7, menu), self.expected(home))

    @unittest.skipUnless(POSIX, "POSIX modes and links")
    def test_A18_menu_on_does_not_follow_a_link_to_narrow_the_mode(self):
        home = self.home()
        store.menu_on(home)
        outside = os.path.join(self.tmp, "outside")
        other = raw("0123456789abcdef0123456789abcdef")
        write(outside, other)
        os.chmod(outside, 0o644)
        lookup = store._menu_key

        def then_swap(path):
            found = lookup(path)
            os.remove(path)
            os.symlink(outside, path)
            return found

        with mock.patch.object(store, "_menu_key", then_swap):
            with self.assertRaises(core.PageError):
                store.menu_on(home)
        self.assertEqual(mode(outside), 0o644)
        self.assertEqual(read(outside), other)
        self.assertTrue(os.path.islink(self.menu(home)))


class Listing(Home):
    def test_A13_a_page_deleted_after_the_listing_is_left_out(self):
        home = self.home()
        self.three(home)
        menu = store.menu_on(home)
        want = [p for p in self.expected(home) if p["name"] != "trip"]
        listing = store.artifacts

        def then_delete(h, uid):
            found = listing(h, uid)
            store.delete(h, uid, "trip")
            return found

        with mock.patch.object(store, "artifacts", then_delete):
            self.assertEqual(store.pages(home, 7, menu), want)

    def test_A16_the_right_key_lists_and_a_wrong_key_reads_no_page(self):
        home = self.home()
        self.three(home)
        menu = store.menu_on(home)
        got = store.pages(home, 7, menu)
        self.assertEqual(got, self.expected(home))
        self.assertEqual([type(p["date"]) for p in got], [int, int, int])
        refused = AssertionError("a page was read")
        wrong = ("0" if menu[0] != "0" else "1") + menu[1:]
        for bad in (wrong, "", "é" * 32, None):
            with self.subTest(bad=bad), mock.patch.object(store, "artifacts", side_effect=refused), \
                    mock.patch.object(store, "key", side_effect=refused):
                with self.assertRaises(core.PageError):
                    store.pages(home, 7, bad)


if __name__ == "__main__":
    unittest.main()
