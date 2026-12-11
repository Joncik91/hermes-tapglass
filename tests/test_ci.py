"""C1: what the CI workflow may and may not do (read as text, so no YAML library is needed)."""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
with open(os.path.join(ROOT, ".github", "workflows", "ci.yml"), encoding="utf-8") as f:
    CI = f.read()


class Workflow(unittest.TestCase):
    def test_C1_read_only_token_on_push_and_pull_request_only(self):
        self.assertIn("\npermissions:\n  contents: read\n\n", CI)
        self.assertEqual(len(re.findall(r"^\s*permissions:", CI, re.M)), 1)
        triggers = re.search(r"^on:\n((?:  .*\n)+)", CI, re.M).group(1)
        self.assertEqual(re.findall(r"^  (\w+):", triggers, re.M), ["push", "pull_request", "workflow_call"])
        self.assertIn('  push:\n    branches: ["**"]\n', CI)
        self.assertNotIn("pull_request_target", CI)

    def test_C1_every_action_is_pinned_to_a_commit(self):
        used = re.findall(r"uses:\s*(\S+)", CI)
        self.assertGreater(len(used), 0)
        for action in used:
            self.assertRegex(action, r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}$")
        self.assertEqual(CI.count("persist-credentials: false"), CI.count("actions/checkout@"))

    def test_C1_no_event_text_and_no_secret(self):
        for banned in ("github.event", "github.head_ref", "secrets."):
            self.assertNotIn(banned, CI)

    def test_C1_no_download_is_piped_into_a_shell(self):
        self.assertIsNone(re.search(r"(curl|wget)[^\n]*\|\s*(sudo\s+)?(ba)?sh\b", CI))


if __name__ == "__main__":
    unittest.main()
