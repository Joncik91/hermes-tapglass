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


if __name__ == "__main__":
    unittest.main()
