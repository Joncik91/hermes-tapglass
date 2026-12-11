"""R1-R4, R6, R7: the release workflow, Dependabot, and what contributors are told.
Real path: R8 at S2; none before, because a release needs a pushed tag. R3 and R4 run the step's own shell text."""
import json
import os
import random
import re
import subprocess
import sys
import tempfile
import textwrap
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def block(text, key, indent):
    """The lines under `key:` at this indent, as text."""
    found = re.search(r"^%s%s:\n((?:%s[ ]+.*\n|[ ]*\n)+)" % (indent, key, indent), text, re.M)
    return found.group(1) if found else ""


class Workflow(unittest.TestCase):
    def setUp(self):
        self.text = read(".github", "workflows", "release.yml")

    def test_R1_only_a_version_tag_starts_it_and_only_the_release_job_writes(self):
        self.assertEqual(block(self.text, "on", "").split(), ["push:", "tags:", '["v*"]'])
        self.assertIn("\npermissions:\n  contents: read\n\n", self.text)
        jobs = block(self.text, "jobs", "")
        self.assertEqual(re.findall(r"^  ([\w-]+):$", jobs, re.M), ["ci", "release"])
        ci, release = block(jobs, "ci", "  "), block(jobs, "release", "  ")
        self.assertIn("uses: ./.github/workflows/ci.yml\n", ci)
        self.assertEqual(block(ci, "permissions", "    ").split(), ["contents:", "read"])
        self.assertIn("    needs: ci\n", release)
        self.assertEqual(block(release, "permissions", "    ").split(), ["contents:", "write"])
        self.assertEqual(self.text.count("contents: write"), 1)
        self.assertEqual(len(re.findall(r"^\s*permissions:", self.text, re.M)), 3)

    def test_R2_pinned_and_no_event_text(self):
        used = [u for u in re.findall(r"uses:\s*(\S+)", self.text) if not u.startswith("./")]
        self.assertGreater(len(used), 0)
        for action in used:
            self.assertRegex(action, r"^actions/checkout@[0-9a-f]{40}$")
        self.assertIn("persist-credentials: false", self.text)
        for banned in ("github.event", "github.head_ref", "github.ref_name", "secrets.", "secrets: inherit"):
            self.assertNotIn(banned, self.text)
        self.assertEqual(sorted(re.findall(r"^\s*(\w+): \$\{\{ (\S+) \}\}$", self.text, re.M)),
                         [("GH_REPO", "github.repository"), ("GH_TOKEN", "github.token")])
        self.assertEqual(self.text.count("${{"), 2)


@unittest.skipUnless(os.name == "posix", "the step is bash")
class Publish(unittest.TestCase):
    def setUp(self):
        step = re.search(r"- name: Publish release\n(?:        .*\n)*?        run: \|\n((?:          .*\n|\n)+)",
                         read(".github", "workflows", "release.yml") + "\n")
        self.assertIsNotNone(step)
        self.script = textwrap.dedent(step.group(1))
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.d = d.name
        self.repo = os.path.join(self.d, "repo")
        self.bin = os.path.join(self.d, "bin")
        self.log = os.path.join(self.d, "gh.log")
        os.mkdir(self.repo)
        os.mkdir(self.bin)
        with open(os.path.join(self.repo, "plugin.yaml"), "w") as f:
            f.write("name: tapglass\nversion: 0.1.0\n")
        git = ["git", "-C", self.repo, "-c", "user.name=t", "-c", "user.email=t.invalid"]
        for args in (["init", "-q"], ["add", "plugin.yaml"], ["commit", "-qm", "c"]):
            subprocess.run(git + args, check=True)
        self.sha = subprocess.run(git + ["rev-parse", "HEAD"], check=True, capture_output=True,
                                  text=True).stdout.strip()
        gh = os.path.join(self.bin, "gh")
        with open(gh, "w") as f:
            f.write("#!%s\nimport json, sys\nopen(%r, 'a').write(json.dumps(sys.argv[1:]) + '\\n')\n"
                    % (sys.executable, self.log))
        os.chmod(gh, 0o755)

    def run_step(self, tag):
        if os.path.exists(self.log):
            os.remove(self.log)
        env = dict(os.environ, PATH=self.bin + os.pathsep + os.environ["PATH"], GITHUB_REF_NAME=tag,
                   GH_REPO="OWNER/tapglass")
        code = subprocess.run(["bash", "-c", self.script], cwd=self.repo, env=env, capture_output=True).returncode
        calls = []
        if os.path.exists(self.log):
            with open(self.log) as f:
                calls = [json.loads(line) for line in f]
        return code, calls

    def test_R3_the_release_names_the_commit_to_install(self):
        self.assertEqual(self.run_step("v0.1.0"), (0, [[
            "release", "create", "v0.1.0", "--verify-tag", "--title", "v0.1.0", "--notes",
            "Install: hermes plugins install OWNER/tapglass --ref " + self.sha]]))

    def test_R4_any_other_tag_releases_nothing(self):
        rng = random.Random(20261212)
        tags = ["0.1.0", "v0.1.1", "v0.1", "v0.1.0-rc1", "v0.1.0;true", "V0.1.0", ""]
        for i in range(200):
            body = "".join(rng.choice("v0123456789.-;$ aV") for _ in range(rng.randint(1, 12)))
            tags.append(("v" + body) if i % 2 else body)
        for tag in tags:
            if tag == "v0.1.0":
                continue
            with self.subTest(tag=tag):
                code, calls = self.run_step(tag)
                self.assertNotEqual(code, 0)
                self.assertEqual(calls, [])


class Contributing(unittest.TestCase):
    def test_R6_dependabot_bumps_the_action_pins_weekly(self):
        text = "\n".join(l for l in read(".github", "dependabot.yml").splitlines() if l.strip()
                         and not l.lstrip().startswith("#"))
        self.assertEqual(text, 'version: 2\nupdates:\n  - package-ecosystem: "github-actions"\n'
                               '    directory: "/"\n    schedule:\n      interval: "weekly"')

    def test_R7_the_pull_request_template(self):
        text = read(".github", "pull_request_template.md")
        boxes = " ".join(re.findall(r"^- \[ \] .*(?:\n  .*)*", text, re.M))
        for needed in ("python -m pytest -q tests --ignore=tests/browser", "fails without",
                       "CHANGELOG.md", "secret", "SECURITY.md"):
            self.assertIn(needed, boxes)

    def test_R7_contributing_says_how_to_send_and_how_to_release(self):
        text = read("CONTRIBUTING.md")
        self.assertLess(text.index("\n## Pull requests\n"), text.index("\n## Releases\n"))
        releases = text.split("\n## Releases\n")[1].split("\n## ")[0]
        steps = ("plugin.yaml", "CHANGELOG.md", "merge", "git tag -a vX.Y.Z", "git push origin vX.Y.Z",
                 "release names")
        found = [releases.find(s) for s in steps]
        self.assertNotIn(-1, found, releases)
        self.assertEqual(found, sorted(found))


if __name__ == "__main__":
    unittest.main()
