"""Artifact tickets and one-time launch tickets live side by side (C3: the launch path stays until S3)."""
import json
import unittest

from test_artifacts import Base, init_for
from tapglass import core


class BothKinds(Base):
    def launch(self):
        pid = core.store_page(self.home, "<p>launch</p>", uid=7)
        token = core.mint(bytes(range(32)), 7, pid, self.now[0], 120)
        return self.post({"launch": token, "init_data": init_for(auth_date=self.now[0] - 4)})

    def artifact_ticket(self):
        self.store().save(self.home, 7, "costs", "<p>artifact</p>")
        self.serve()
        status, data = self.sign_in("costs", self.key("costs"))
        self.assertEqual(status, 200, data)
        return data

    def test_both_kinds_of_ticket_stay_usable(self):
        artifact = self.artifact_ticket()
        status, data = self.launch()
        self.assertEqual(status, 200, data)
        self.assertEqual(self.page(data)[2], b"<p>launch</p>")
        self.assertEqual(self.page(artifact)[2], b"<p>artifact</p>")

    def test_an_expired_artifact_ticket_does_not_break_launch_sign_in(self):
        artifact = self.artifact_ticket()
        self.now[0] += 61
        status, data = self.launch()
        self.assertEqual(status, 200, data)
        self.assertEqual(self.page(data)[2], b"<p>launch</p>")
        self.assertEqual(self.page(artifact)[0], 404)


if __name__ == "__main__":
    unittest.main()
