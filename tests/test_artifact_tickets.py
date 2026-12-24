"""A ticket lives 60 s (C3), and an expired one does not break the next sign-in."""
import unittest

from test_artifacts import Base


class Tickets(Base):
    def artifact_ticket(self):
        status, data = self.sign_in("costs", self.key("costs"))
        self.assertEqual(status, 200, data)
        return data

    def test_an_expired_ticket_does_not_break_a_new_sign_in(self):
        self.store().save(self.home, 7, "costs", "<p>artifact</p>")
        self.serve()
        first, second = self.artifact_ticket(), self.artifact_ticket()
        self.now[0] += 61
        self.assertEqual(self.page(first)[0], 404)
        fresh = self.artifact_ticket()
        self.assertEqual(self.page(fresh)[2], b"<p>artifact</p>")
        self.assertEqual(self.page(second)[0], 404)


if __name__ == "__main__":
    unittest.main()
