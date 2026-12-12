"""The 0.2.0 docs (C28-C30).
Real path: none, because text; the VM setup test runs INSTALL's `## Install` block."""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

INSTALL_LINES = "hermes plugins install Joncik91/hermes-tapglass --yes-deps --enable\nhermes gateway restart"


def read(path):
    with open(os.path.join(ROOT, path), encoding="utf-8") as f:
        return f.read()


def flat(text):
    return " ".join(text.split())


def section(text, heading):
    start = text.index("\n## " + heading + "\n") + 1
    end = text.find("\n## ", start + 1)
    return text[start:] if end < 0 else text[start:end]


def sh_blocks(text):
    return [b.strip() for b in re.findall(r"```sh\n(.*?)```", text, re.S)]


def rows(text):
    return [line for line in text.splitlines() if line.startswith("|")]


class SetupDocs(unittest.TestCase):
    def test_C28_version_changelog_and_readme(self):
        self.assertIn("\nversion: 0.3.0\n", read("plugin.yaml"))
        changelog = read("CHANGELOG.md")
        first = re.search(r"^## .*$", changelog, re.M).group(0)
        self.assertEqual(first, "## 0.3.0 (unreleased)")
        self.assertIn("\n## 0.1.0 (unreleased)\n", changelog)
        entry = changelog.split("## 0.2.0 (2026-12-12)", 1)[1].split("\n## ", 1)[0]
        bullets = flat(" ".join(re.findall(r"^- (?:.*(?:\n  .*)*)", entry, re.M))).lower()
        for words in ("/tapglass setup", "from tailscale", "ts_login none", "`tailscale`", "funnel", "free port"):
            with self.subTest(words):
                self.assertIn(words, bullets.replace("`ts_login none`", "ts_login none"))
        readme = read("README.md")
        self.assertIn("0.2.0", readme)
        self.assertLessEqual(len(readme.splitlines()), 70)
        quick = readme.split("## Quick start", 1)[1].split("\n## ", 1)[0]
        self.assertEqual(sh_blocks(quick)[0], INSTALL_LINES)
        self.assertEqual(sh_blocks(section(read("docs/INSTALL.md"), "Install"))[0], INSTALL_LINES)
        self.assertIn("then send `/tapglass setup` to your bot", flat(quick).lower())

    def test_catalog_dependency_is_bounded_and_readme_says_what_runs(self):
        self.assertIn('\n  - "cryptography>=42,<60"\n', read("plugin.yaml"))
        readme = flat(read("README.md"))
        for words in ("`tailscale status`", "`serve status`", "your bot", "telegram.org"):
            with self.subTest(words):
                self.assertIn(words, readme)

    def test_C29_install_page(self):
        page = read("docs/INSTALL.md")
        self.assertEqual(re.findall(r"^## (.*)$", page, re.M),
                         ["Requirements", "Install", "Configure", "Check that it works", "Manual setup"])
        configure = section(page, "Configure")
        self.assertEqual(re.findall(r"^(\d+)\. ", configure, re.M), ["1", "2", "3"])
        for words in ("/tapglass setup", "Ready", "sudo tailscale serve --bg --https=PORT LOCALPORT",
                      "Tapglass never asks you to run anything else as administrator."):
            with self.subTest(words):
                self.assertIn(words, flat(configure))
        manual = section(page, "Manual setup")
        rest = page.replace(manual, "")
        for words in ("lower case", "/whoami"):
            with self.subTest(words):
                self.assertIn(words, flat(manual))
                self.assertNotIn(words, flat(rest))
        for line in ("sudo tailscale serve --bg 8787", "tailscale serve --bg 8787", "tailscale serve status",
                     "sudo tailscale serve --bg --https=8443 8787",
                     "hermes config set plugins.entries.tapglass.settings.origin https://MACHINE.TAILNET.ts.net",
                     "hermes config set plugins.entries.tapglass.settings.allow 123456789",
                     "hermes config set plugins.entries.tapglass.settings.ts_login YOUR-TAILSCALE-LOGIN"):
            with self.subTest(line):
                self.assertIn(line, manual)

    def test_the_plugin_code_never_says_sudo(self):
        """Hermes' plugin scanner blocks a community install for that word anywhere in code."""
        checked = []
        for folder, dirs, files in os.walk(ROOT):
            dirs[:] = [d for d in dirs if d not in ("tests", "docs", ".git", "__pycache__")]
            for name in files:
                if name.endswith((".py", ".js", ".html", ".yaml")):
                    path = os.path.relpath(os.path.join(folder, name), ROOT)
                    checked.append(name)
                    with self.subTest(path):
                        self.assertNotIn("sudo", read(path).lower())
        self.assertIn("tsdiscover.py", checked)
        configure = flat(section(read("docs/INSTALL.md"), "Configure"))
        # Step 1 quotes the reply, which has no sudo; the sudo form comes with who needs it.
        step1 = configure.split(" 2. ", 1)[0]
        self.assertIn("`tailscale serve --bg --https=PORT LOCALPORT`", step1)
        self.assertNotIn("sudo tailscale", step1.split("On Linux", 1)[0])
        self.assertIn("On Linux, and on macOS if it is refused, put `sudo` in front: "
                      "`sudo tailscale serve --bg --https=PORT LOCALPORT`.", configure)

    def test_C30_security_says_what_is_run(self):
        page = read("SECURITY.md")
        runs = flat(section(page, "What Tapglass runs"))
        for words in ("status --json --peers=false", "serve status --json", "never through a shell", "2 seconds",
                      "256 KiB", "It never changes Tailscale", "Funnel",
                      "Tapglass does not check that this file is Tailscale: anyone who can change your settings or "
                      "that file can make it run another program as the Hermes user.",
                      "A program it starts that leaves its process group, or any program it starts on Windows, is not "
                      "stopped."):
            with self.subTest(words):
                self.assertIn(words, runs.replace("`", ""))
        privileges = flat(section(page, "Privileges"))
        self.assertIn("by a person", privileges)
        self.assertIn("never by the plugin", privileges)
        self.assertNotIn("has been tested on a real phone", flat(page))

    def test_C30_config_page(self):
        page = read("docs/CONFIG.md")
        by_key = {}
        for row in rows(page):
            cells = [c.strip() for c in row.strip("|").split("|")]
            by_key[cells[0].strip("`")] = cells
        self.assertEqual(by_key["origin"][1], "no")
        self.assertIn("found from Tailscale when unset", by_key["origin"][2])
        self.assertEqual(by_key["ts_login"][1], "no")
        self.assertIn("found when unset; `none` turns the check off", by_key["ts_login"][2])
        self.assertEqual(by_key["tailscale"][1], "no")
        self.assertIn("full path, when Tailscale is not in a standard place", by_key["tailscale"][2])
        text = flat(page)
        for words in ("letters, digits, space", "._/\\:()+-", "INSTALL.md#manual-setup"):
            with self.subTest(words):
                self.assertIn(words, text)

    def test_C30_troubleshooting_has_a_row_per_setup_message(self):
        table = rows(read("docs/TROUBLESHOOTING.md"))
        for words in ("Tailscale was not found", "Tailscale is not running", "Tailscale did not answer",
                      "Tailscale status could not be read", "HTTPS certificates are off in your tailnet",
                      "is used by another program", "Tailscale Serve does not point at port",
                      "Funnel is on for this address", "no free Serve HTTPS port", "no free local port",
                      "the viewer could not start", "setup needed", "config tailscale"):
            with self.subTest(words):
                self.assertTrue([r for r in table if words in r.split("|")[1]], "no row for " + words)
        # Setup replies carry the bare message; only `/tapglass status` writes `Missing:`.
        for row in table:
            with self.subTest(row=row[:60]):
                self.assertNotIn("Missing:", row.split("|")[1])
        self.assertTrue([r for r in table if "viewer is not answering (setup needed)" in r.split("|")[1]])
        fallback = [r for r in table if "config tailscale" in r.split("|")[1]][0]
        self.assertIn("INSTALL.md#manual-setup", fallback)


if __name__ == "__main__":
    unittest.main()
