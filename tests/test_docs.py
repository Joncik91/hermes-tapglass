"""The README stays a landing page; the docs pages it points at exist and agree with it."""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(path):
    with open(os.path.join(ROOT, path), encoding="utf-8") as f:
        return f.read()


def sh_blocks(text):
    return re.findall(r"```sh\n(.*?)```", text, re.S)


class Docs(unittest.TestCase):
    def test_D1_every_relative_link_resolves(self):
        pages = ["README.md", "SECURITY.md", "CONTRIBUTING.md"] + ["docs/" + n for n in sorted(os.listdir(os.path.join(ROOT, "docs")))]
        for page in pages:
            base = os.path.dirname(os.path.join(ROOT, page))
            for target in re.findall(r"\]\(([^)#\s]+)(?:#[^)]*)?\)", read(page)):
                if re.match(r"^[a-z]+:", target):
                    continue
                with self.subTest(page=page, target=target):
                    self.assertTrue(os.path.exists(os.path.normpath(os.path.join(base, target))))

    def test_D2_readme_is_short_and_links_every_docs_page(self):
        readme = read("README.md")
        self.assertLessEqual(len(readme.splitlines()), 70)
        for name in os.listdir(os.path.join(ROOT, "docs")):
            with self.subTest(name):
                self.assertIn("docs/" + name, readme)

    def test_D3_readme_install_command_is_the_install_page_command(self):
        quick = sh_blocks(read("README.md").split("## Quick start", 1)[1])[0].strip()
        page = read("docs/INSTALL.md").split("\n## Install\n", 1)[1]
        self.assertEqual(sh_blocks(page)[0].strip(), quick)

    def test_D4_the_pages_the_setup_test_reads_have_their_headings(self):
        for path, headings in (("docs/INSTALL.md", ("Install", "Configure")), ("docs/MAINTENANCE.md", ("Update", "Uninstall"))):
            for heading in headings:
                with self.subTest(path=path, heading=heading):
                    self.assertIn("\n## " + heading + "\n", read(path))


def flat(text):
    return " ".join(text.split())


def section(text, heading):
    parts = text.split("\n## " + heading + "\n", 1)
    return parts[1].split("\n## ", 1)[0] if len(parts) == 2 else ""


def table(text):
    return [[c.strip() for c in line.strip().strip("|").split("|")] for line in text.splitlines()
            if line.startswith("|")]


class Artifacts(unittest.TestCase):
    def test_R1_usage_has_the_commands_the_limits_and_when_to_use_a_page(self):
        page = read("docs/USAGE.md")
        firsts = [row[0] for row in table(section(page, "Use"))]
        for command in ("`/tapglass list`", "`/tapglass open NAME`", "`/tapglass restore NAME [N]`",
                        "`/tapglass delete NAME`"):
            with self.subTest(command):
                self.assertIn(command, firsts)
        limits = {row[0]: row[1] for row in table(section(page, "Limits and retention"))}
        self.assertIn("100", limits["stored pages"])
        self.assertIn("10 versions", limits["stored pages"])
        self.assertIn("no time limit", limits["stored pages"])
        self.assertIn("keeps working", limits["button"])
        kinds = table(section(page, "Text, page or app?"))
        self.assertTrue(any("keep" in row[0] and "`tapglass_page`" in row[1] for row in kinds), kinds)
        self.assertFalse(any("something you keep using" in row[0] for row in kinds), kinds)

    def test_R2_no_page_says_a_button_or_a_page_runs_out(self):
        pages = ["README.md", "SECURITY.md"] + ["docs/" + n for n in sorted(os.listdir(os.path.join(ROOT, "docs")))]
        for path in pages:
            text = flat(read(path)).lower()
            for words in ("works once", "5 minutes", "newest 100", "at most 30 days", "signs in once",
                          "button expired", "launch token", "button token"):
                with self.subTest(path=path, words=words):
                    self.assertNotIn(words, text)

    def test_R3_security_says_what_a_lasting_link_costs(self):
        page = flat(read("SECURITY.md"))
        for words in ("The link has no expiry", "delete the page", "`/tapglass off`", "replayed", "300 seconds",
                      "take its port", "every button still in the chat", "`artifact.json`"):
            with self.subTest(words):
                self.assertIn(words, page)

    def test_R4_maintenance_says_what_happens_to_the_old_and_the_new_store(self):
        body = flat(section(read("docs/MAINTENANCE.md"), "Uninstall"))
        for words in ("`tapglass/artifacts`", "kept", "`tapglass/pages`", "rm -r ~/.hermes/tapglass/pages"):
            with self.subTest(words):
                self.assertIn(words, flat(read("docs/MAINTENANCE.md")) if "pages" in words else body)

    def test_R5_the_release_is_0_4_0_and_says_what_is_not_carried_over(self):
        self.assertIn("\nversion: 0.5.0\n", read("plugin.yaml"))
        entry = flat(section(read("CHANGELOG.md"), "0.4.0 (2026-12-25)"))
        for words in ("not carried over", "old buttons", "`/tapglass list`", "`/tapglass delete NAME`"):
            with self.subTest(words):
                self.assertIn(words, entry)
        self.assertIn("0.5.0", read("README.md"))


class MenuButtonDocs(unittest.TestCase):
    """Spec M4, D1 to D5. V5 failed on the owner's phone (27 Dec 2026), so no page says typing / shows commands."""

    def test_M4_D1_usage_names_both_commands_and_what_the_button_replaces(self):
        usage = read("docs/USAGE.md")
        firsts = [line.split("|")[1].strip() for line in usage.splitlines() if line.startswith("|")]
        self.assertIn("`/tapglass menu on`", firsts)
        self.assertIn("`/tapglass menu off`", firsts)
        body = flat(usage)
        for words in ("takes the place of the command list button", "when you type them", "`/help`"):
            with self.subTest(words):
                self.assertIn(words, body)
        self.assertNotIn("typing `/` shows", body.lower())

    def test_M4_D2_security_says_what_the_menu_link_is_worth(self):
        body = flat(section(read("SECURITY.md"), "The menu button"))
        for words in ("no expiry", "every page", "does not remove the link", "`tapglass/menu.json`",
                      "`/tapglass menu on`", "`/tapglass off`", "300 seconds", "replayed", "port",
                      "the agent", "one bot setting", "only in that chat", "bot token", "not read"):
            with self.subTest(words):
                self.assertIn(words, body)

    def test_M4_D3_uninstall_turns_the_button_off_first(self):
        body = section(read("docs/MAINTENANCE.md"), "Uninstall")
        self.assertIn("/tapglass menu off", body)
        self.assertLess(body.index("/tapglass menu off"), body.index("hermes plugins remove tapglass"))
        for words in ("install it again", "`tapglass/menu.json`"):
            with self.subTest(words):
                self.assertIn(words, flat(body))

    def test_M4_G1_uninstall_does_not_call_the_menu_link_dead(self):
        body = flat(section(read("docs/MAINTENANCE.md"), "Uninstall"))
        self.assertNotIn("worthless once the button is off", body)
        self.assertIn("removes the button, not the link", body)
        self.assertNotIn("worthless once", flat(read("SECURITY.md") + read("docs/USAGE.md") + read("CHANGELOG.md")))

    def test_M4_D4_troubleshooting_covers_a_dead_button(self):
        body = flat(read("docs/TROUBLESHOOTING.md"))
        for words in ("`/tapglass menu on`", "Serve address", "allowed user", "the bot", "button opens nothing"):
            with self.subTest(words):
                self.assertIn(words, body)

    def test_M4_D5_version_description_and_changelog(self):
        plugin = read("plugin.yaml")
        self.assertIn("\nversion: 0.5.0\n", plugin)
        self.assertIn("menu button", re.search(r"^description: (.*)$", plugin, re.M).group(1))
        entry = flat(section(read("CHANGELOG.md"), "0.5.0 (unreleased)"))
        for words in ("`/tapglass menu on`", "`/tapglass menu off`", "command list button"):
            with self.subTest(words):
                self.assertIn(words, entry)


class Truth(unittest.TestCase):
    """Review findings on S7: statements the product contradicts."""

    def test_off_is_described_as_the_code_behaves(self):
        body = flat(section(read("docs/USAGE.md"), "Turn it off"))
        self.assertNotIn("restart the gateway", body)
        self.assertNotIn("every button", body)
        for words in ("page button", "`/tapglass on`", "after restarts", "app button", "cannot take back"):
            with self.subTest(words):
                self.assertIn(words, body)
        entry = flat(section(read("CHANGELOG.md"), "0.4.0 (2026-12-25)"))
        self.assertNotIn("for all buttons", entry)

    def test_the_button_is_named_after_the_page(self):
        for path in ("docs/USAGE.md", "docs/INSTALL.md", "README.md"):
            with self.subTest(path):
                self.assertNotIn("**Open page**", read(path))
        self.assertIn("**Open NAME**", read("docs/USAGE.md"))

    def test_no_one_use_check_is_claimed_to_exist(self):
        self.assertNotIn("Today the one-use", flat(read("SECURITY.md")))

    def test_restore_and_list_are_described_as_they_work(self):
        rows = {row[0]: row[1] for row in table(section(read("docs/USAGE.md"), "Use"))}
        self.assertIn("new version", rows["`/tapglass restore NAME [N]`"])
        self.assertIn("at most 10", rows["`/tapglass list`"])


if __name__ == "__main__":
    unittest.main()
