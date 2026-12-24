"""Two writers on one artifact at once (review finding on S5): nothing stored is lost, no error escapes."""
import os
import sys
import threading
import unittest
import unittest.mock as mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_commands  # noqa: E402


class Race(test_commands.test_tool.P):
    add, data, versions = test_commands.C.add, test_commands.C.data, test_commands.C.versions

    def while_in(self, hook, other, raw):
        """Run `other` on its own thread right after the first call of store.<hook> made inside the command's
        own store.restore or store.delete (not by the listing read before it)."""
        store = self.store()
        real, done, threads = getattr(store, hook), [], []
        verb = raw.split()[0]
        operation, inside = getattr(store, verb), []

        def armed(*args, **kwargs):
            inside.append(True)
            return operation(*args, **kwargs)

        def run():
            try:
                other(store)
            except Exception as e:     # the loser of a race may be refused
                done.append(e)

        def wrapped(*args, **kwargs):
            value = real(*args, **kwargs)
            if inside and not threads:
                threads.append(threading.Thread(target=run))
                threads[0].start()
                threads[0].join(1)     # a writer that waits for the lock finishes later
            return value

        with mock.patch.object(store, verb, armed), mock.patch.object(store, hook, wrapped):
            reply = self.command(raw)
        self.assertEqual(len(threads), 1)
        threads[0].join(5)
        self.assertFalse(threads[0].is_alive())
        return reply

    def texts(self):
        return [self.data("costs", n) for n in self.versions("costs")]

    def test_restore_beside_a_save_keeps_both(self):
        self.start()
        self.add("costs", 3)
        self.while_in("_current", lambda s: s.save(self.home, 7, "costs", "<p>racer</p>"), "restore costs 1")
        self.assertEqual(self.versions("costs"), [1, 2, 3, 4, 5])
        self.assertEqual(sorted(self.texts()[3:]), [b"<p>costs 1</p>", b"<p>racer</p>"])

    def test_two_restores_keep_both(self):
        self.start()
        self.add("costs", 3)
        self.while_in("_current", lambda s: s.restore(self.home, 7, "costs", 2), "restore costs 1")
        self.assertEqual(self.versions("costs"), [1, 2, 3, 4, 5])
        self.assertEqual(sorted(self.texts()[3:]), [b"<p>costs 1</p>", b"<p>costs 2</p>"])

    def test_two_deletes_both_answer(self):
        self.start()
        self.add("costs", 2)
        reply = self.while_in("_locate", lambda s: s.delete(self.home, 7, "costs"), "delete costs")
        self.assertIn(reply, (test_commands.DELETED % ("costs", 2),
                              test_commands.UNKNOWN_NAME % ("costs", "none")))
        self.assertEqual(os.listdir(self.artifacts()), [])

    def test_restore_beside_a_delete_does_not_bring_the_page_back(self):
        self.start()
        self.add("costs", 3)
        reply = self.while_in("_current", lambda s: s.delete(self.home, 7, "costs"), "restore costs 1")
        self.assertIsInstance(reply, str)
        self.assertEqual(os.listdir(self.artifacts()), [])

    def test_a_link_that_cannot_be_removed_is_reported(self):
        self.start()
        self.add("costs")
        outside = os.path.join(self.tmp, "outside")
        os.rename(self.folder("costs"), outside)
        os.symlink(outside, self.folder("costs"))

        def refused(*args, **kwargs):
            raise PermissionError(13, "no")

        with mock.patch.multiple(os, unlink=refused, remove=refused):
            reply = self.command("delete costs")
        left = os.listdir(self.artifacts())
        self.assertEqual(len(left), 1)
        self.assertEqual(reply, test_commands.DELETED_PART % ("costs", os.path.join(self.artifacts(), left[0])))


for _name in [n for n in dir(test_commands.test_tool.P) if n.startswith("test_")]:
    setattr(Race, _name, None)


if __name__ == "__main__":
    unittest.main()
