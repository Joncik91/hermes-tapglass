"""Static checks on the viewer's shell page (stdlib only; the behaviour runs in tests/browser/).
Real path, run in T4's browser checks: the shell as served by the listener."""
import os
import re
import unittest

VIEWER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "viewer")


def read(name):
    with open(os.path.join(VIEWER, name), encoding="utf-8") as f:
        return f.read()


class Shell(unittest.TestCase):
    def test_I12_frame_and_scripts_are_exactly_these(self):
        html = read("shell.html")
        self.assertEqual(re.findall(r"<iframe\b[^>]*>", html),
                         ['<iframe id="app" title="page" sandbox="allow-scripts" referrerpolicy="no-referrer" hidden>'])
        self.assertEqual(re.findall(r"<script\b[^>]*>", html),
                         ['<script src="https://telegram.org/js/telegram-web-app.js">', '<script src="/shell.js">'])

    def test_a_page_without_colours_is_readable(self):
        # Pages default to black text, so the frame behind them is white, not the shell's dark colour.
        self.assertRegex(read("shell.html"), r"\niframe\{[^}]*background:#fff\}")

    def test_I11_no_listener_and_no_html_interpretation(self):
        js = read("shell.js")
        found = re.findall(r"""addEventListener|onmessage|innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\b""", js)
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
