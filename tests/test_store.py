"""Key, store folder and portability checks (K3, R2, P6) and D1: the one-time path is gone.
Real path: none, because this slice only removes code; the real path is that of S1 and S2, whose tests must stay green."""
import ast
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

    def everything(self, top):
        """Every file below top, links not followed."""
        return sorted(os.path.relpath(os.path.join(d, n), top) for d, _, names in os.walk(top) for n in names)


class Token(unittest.TestCase):
    def test_K3_key_is_stable_in_a_process_and_new_in_another(self):
        first = core.process_key()
        self.assertEqual(len(first), 32)
        self.assertEqual(core.process_key(), first)
        code = "import sys; sys.path.insert(0, sys.argv[1]); from tapglass import core; print(core.process_key().hex())"
        other = subprocess.run([sys.executable, "-c", code, ROOT], capture_output=True, text=True, check=True).stdout.strip()
        self.assertEqual(len(other), 64)
        self.assertNotEqual(other, first.hex())


class Store(Home):
    def test_R2_directory_made_by_another_writer_meanwhile(self):
        real = os.mkdir

        def raced(mode_of_other):
            def mkdir(path, mode=0o777, *a, **k):
                if os.path.basename(path) not in ("tapglass", "artifacts"):
                    return real(path, mode, *a, **k)
                real(path, 0o700)
                os.chmod(path, mode_of_other)
                raise FileExistsError(path)
            return mkdir

        home = self.home("private")
        with mock.patch.object(os, "mkdir", raced(0o700)):
            self.assertEqual(store.save(home, 7, "page", "<p>x</p>"), 1)
        self.assertEqual(len(self.everything(home)), 2)
        home = self.home("open")
        if POSIX:
            with mock.patch.object(os, "mkdir", raced(0o777)):
                with self.assertRaises(core.PageError):
                    store.save(home, 7, "page", "<p>x</p>")
        self.assertEqual(self.everything(home), [])


class Removed(unittest.TestCase):
    def test_D1_no_name_of_the_one_time_path_is_left(self):
        names = ("mint", "store_page", "latest_page", "count_pages", "_prune", "_expire", "TTL_S", "page_reader",
                 "launch_reused", "bad_launch")
        patterns = [(n, re.compile(r"(?<![A-Za-z0-9_])%s(?![A-Za-z0-9_])" % n)) for n in names]
        patterns.append(("lt=", re.compile(r"(?<![A-Za-z0-9_])lt=")))
        files = [os.path.join(ROOT, "__init__.py")]
        for folder in ("tapglass", "viewer"):
            for top, _, inside in os.walk(os.path.join(ROOT, folder)):
                files += [os.path.join(top, n) for n in inside if n.endswith((".py", ".js", ".html"))]
        self.assertGreater(len(files), 6)
        found = []
        for path in files:
            with open(path, encoding="utf-8") as f:
                text = f.read()
            found += [(os.path.relpath(path, ROOT), n) for n, pattern in patterns if pattern.search(text)]
        self.assertEqual(sorted(found), [])


class Portable(unittest.TestCase):
    def test_P6_posix_only_calls_are_guarded(self):
        for module in ("core.py", "store.py"):
            with self.subTest(module):
                self.check_guarded(module)

    def check_guarded(self, module):
        with open(os.path.join(ROOT, "tapglass", module), encoding="utf-8") as f:
            source = f.read()
        self.assertIsNone(re.search(r"dir_fd|fchmod", source))
        if module == "store.py":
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
