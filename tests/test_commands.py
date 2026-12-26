"""`/tapglass list`, `open`, `restore`, `delete` (G1-G15, L1-L3, L9) and the unsafe-parent reply (G16).
Real path: the command handler called with a SessionSource-shaped object, as Hermes calls it."""
import datetime
import os
import random
import re
import shutil
import sys
import time
import unittest
import unittest.mock as mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_tool  # noqa: E402  (first: it puts the stand-in Hermes modules on the path)
import hermes_constants  # noqa: E402
from test_initdata import BOT_ID, fields, sign_ed  # noqa: E402

PROFILE, SENT, NONE, DAMAGED = test_tool.PROFILE, test_tool.SENT, test_tool.NONE, test_tool.DAMAGED
OFF, NOT_CONNECTED, UNKNOWN = test_tool.OFF, test_tool.NOT_CONNECTED, test_tool.UNKNOWN
REFUSED = "refusing unsafe store directory"
CURRENT = ('"%s" is at version %d. No button was sent: saving a change sends one. If the user only wants to open '
           'the page, call again with open true. Its file, to read before changing it: %s')
UNKNOWN_NAME = 'No page is named "%s". Stored: %s.'
RESTORED = '"%s": version %d is back, as version %d.'
SAME = '"%s" already shows that text, as version %d.'
RESTORE_USAGE = "Usage: /tapglass restore NAME [VERSION]."
NO_VERSION = '"%s" has no version %s.'
DELETED = 'Deleted "%s" and its %d versions. Its old buttons no longer open anything.'
DELETED_PART = ('"%s" is off the list and its old buttons no longer open anything, but some of its files could not be '
                "removed: %s")
NOT_DELETED = '"%s" could not be deleted (%s). Nothing changed.'
LISTED = "List sent."
LISTED_MORE = " No button for: %s. Send /tapglass open NAME, or delete NAME for a damaged one."
USAGE = "Usage: /tapglass [list|open NAME|restore NAME [N]|delete NAME|menu on|menu off|on|off|status|setup|app PORT]."


def names_line(names):
    head = ", ".join(names[:50]) if names else "none"
    return head + (" and %d more" % (len(names) - 50) if len(names) > 50 else "")


def epoch(day):
    """23:30 UTC on the given day of December 2026: already the next day east of Greenwich."""
    return datetime.datetime(2026, 12, day, 23, 30, tzinfo=datetime.timezone.utc).timestamp()


class Died(BaseException):
    """The process dying: not an error any handler may swallow."""


class C(test_tool.P):
    def setUp(self):
        super().setUp()
        old = os.environ.get("TZ")

        def back():
            if old is None:
                os.environ.pop("TZ", None)
            else:
                os.environ["TZ"] = old
            if hasattr(time, "tzset"):
                time.tzset()

        self.addCleanup(back)
        os.environ["TZ"] = "Europe/Warsaw"
        if hasattr(time, "tzset"):          # not on Windows
            time.tzset()

    # ---- helpers
    def add(self, name, texts=1, uid=7):
        store = self.store()
        for n in range(1, texts + 1):
            store.save(self.home, uid, name, "<p>%s %d</p>" % (name, n))

    def put(self, name, n, data):
        with open(self.path(name, n), "wb") as f:
            f.write(data)
        os.chmod(self.path(name, n), 0o600)

    def data(self, name, n):
        with open(self.path(name, n), "rb") as f:
            return f.read()

    def versions(self, name):
        return sorted(int(f[2:-5]) for f in os.listdir(self.folder(name)) if re.fullmatch(r"v\.[1-9][0-9]*\.html", f))

    def date(self, name, n, day):
        os.utime(self.path(name, n), (epoch(day), epoch(day)))

    def damage(self, name):
        for n in self.versions(name):
            with open(self.path(name, n), "w"):
                pass

    def snapshot(self):
        found = {}
        top = os.path.join(self.home, "tapglass")
        for directory, dirs, names in os.walk(top):
            for n in dirs + names:
                path = os.path.join(directory, n)
                if os.path.islink(path):
                    value = ("link", os.readlink(path))
                elif os.path.isfile(path):
                    with open(path, "rb") as f:
                        value = ("file", f.read())
                else:
                    value = ("dir", None)
                found[os.path.relpath(path, top)] = value
        return found

    def sign_status(self, url):
        name, key = self.link(url)
        self.bot.id = BOT_ID
        init = sign_ed(fields(auth_date=int(time.time()) - 5, user={"id": 7, "first_name": "T"}))
        status, _ = self.request("POST", "/session", {"name": name, "key": key, "init_data": init})
        return status

    def button_of(self, name):
        """A fresh button of the name, as /tapglass open sends it."""
        self.assertEqual(self.command("open " + name), SENT % name)
        return self.sent_urls()[-1]

    def messages(self):
        """(chat, text, [(label, url) of each row]) of every message sent; one button a row."""
        found = []
        for _, chat, text, markup in self.bot.sent:
            rows = []
            for row in markup.args[0]:
                self.assertEqual(len(row), 1)
                button = row[0]
                label = button.kwargs.get("text", button.args[0] if button.args else None)
                rows.append((label, button.kwargs["web_app"].kwargs["url"]))
            found.append((chat, text, rows))
        return found

    # ---- open, unknown names, usage
    def test_G1_open_sends_the_button_and_lowers_the_name(self):
        self.start()
        self.add("costs")
        for raw in ("open costs", "open Costs", "open \t COSTS  "):
            with self.subTest(raw=raw):
                self.assertEqual(self.command(raw), SENT % "costs")
        self.assertEqual({b[2] for b in self.sent_buttons()}, {"Open costs"})
        self.assertEqual(len(self.bot.sent), 3)
        self.assertEqual(self.open_link(self.sent_urls()[0]), b"<p>costs 1</p>")

    def test_G2_an_unknown_name_lists_the_stored_ones(self):
        self.start()
        self.add("costs")
        self.add("trip")
        self.age("costs", 1, 100)
        before = self.snapshot()
        for verb in ("open", "restore", "delete"):
            for given, shown in (("cost", "cost"), ("Nope", "nope"), ("../x", "../x"), ("A" * 60, "a" * 40)):
                with self.subTest(verb=verb, given=given):
                    self.assertEqual(self.command("%s %s" % (verb, given)), UNKNOWN_NAME % (shown, "trip, costs"))
        self.assertEqual((self.snapshot(), self.bot.sent), (before, []))

    def test_G9_the_wrong_number_of_words_is_usage(self):
        self.start()
        self.add("costs")
        before = self.snapshot()
        for raw in ("open", "delete", "open costs trip", "delete costs trip", "list costs", "DELETE costs",
                    "Delete costs", "delete costs now please"):
            with self.subTest(raw=raw):
                self.assertEqual(self.command(raw), USAGE)
        self.assertEqual(self.command("delete *"), UNKNOWN_NAME % ("*", "costs"))
        self.assertEqual(self.command("delete cost"), UNKNOWN_NAME % ("cost", "costs"))
        self.assertEqual((self.snapshot(), self.bot.sent), (before, []))

    def test_G13_an_unknown_verb_is_usage_and_the_hint_matches(self):
        self.start()
        self.assertEqual(self.command("bogus"), USAGE)
        self.assertEqual(self.ctx.commands and USAGE[len("Usage: /tapglass "):-1],
                         "[list|open NAME|restore NAME [N]|delete NAME|menu on|menu off|on|off|status|setup|app PORT]")

    # ---- restore
    def test_G3_restore_alone_lists_the_versions_by_number(self):
        self.start()
        self.add("costs", 5)
        os.unlink(self.path("costs", 1))
        for n, day in ((5, 22), (4, 20), (3, 21), (2, 19)):
            self.date("costs", n, day)
        before = self.snapshot()
        self.assertEqual(self.command("restore costs"),
                         "5, 2026-12-22 (current)\n4, 2026-12-20\n3, 2026-12-21\n2, 2026-12-19")
        self.assertEqual((self.snapshot(), self.bot.sent), (before, []))
        for n in (1, 6, 7, 8, 9, 10, 11, 12):
            self.put("costs", n, b"<p>extra %d</p>" % n)
        for n in range(1, 13):
            self.date("costs", n, 10)
        want = "\n".join(["12, 2026-12-10 (current)"] + ["%d, 2026-12-10" % n for n in range(11, 2, -1)])
        self.assertEqual(self.command("restore Costs"), want + " and 2 more")

    def test_G4_restore_saves_the_old_text_as_a_new_version(self):
        self.start()
        self.add("costs", 5)
        os.unlink(self.path("costs", 1))
        url = self.button_of("costs")
        third = self.data("costs", 3)
        sent = len(self.bot.sent)
        self.assertEqual(self.command("restore costs 3"), RESTORED % ("costs", 3, 6))
        self.assertEqual(self.versions("costs"), [2, 3, 4, 5, 6])
        self.assertEqual((self.data("costs", 6), self.data("costs", 3)), (third, third))
        self.assertEqual(len(self.bot.sent), sent)
        self.assertEqual(self.open_link(url), third)

    def test_G5_restoring_the_oldest_of_ten_keeps_its_text(self):
        self.start()
        self.add("costs", 11)
        self.assertEqual(self.versions("costs"), list(range(2, 12)))
        oldest = self.data("costs", 2)
        self.assertEqual(self.command("restore costs 2"), RESTORED % ("costs", 2, 12))
        self.assertEqual(self.versions("costs"), list(range(3, 13)))
        self.assertEqual(self.data("costs", 12), oldest)

    def test_G6_a_bad_version_is_refused_and_a_linked_one_is_not_followed(self):
        self.start()
        self.add("costs", 5)
        os.unlink(self.path("costs", 1))
        outside = os.path.join(self.tmp, "outside")
        with open(outside, "w") as f:
            f.write("TOPSECRET")
        os.unlink(self.path("costs", 3))
        os.symlink(outside, self.path("costs", 3))
        for n, day in ((5, 22), (4, 20), (2, 19)):
            self.date("costs", n, day)
        before = self.snapshot()
        for given in ("0", "03", "x", "3 4", "-1"):
            with self.subTest(given=given):
                self.assertEqual(self.command("restore costs " + given), RESTORE_USAGE)
        self.assertEqual(self.command("restore"), RESTORE_USAGE)
        for given in ("9", "3", "1" + "0" * 19, "7" * 5000):
            with self.subTest(given=given[:40]):
                self.assertEqual(self.command("restore costs " + given), NO_VERSION % ("costs", given[:40]))
        self.assertEqual(self.command("restore costs"),
                         "5, 2026-12-22 (current)\n4, 2026-12-20\n2, 2026-12-19")
        self.assertEqual((self.snapshot(), self.bot.sent), (before, []))

    def test_G14_restoring_the_current_text_writes_nothing(self):
        self.start()
        self.add("costs", 4)
        self.put("costs", 5, self.data("costs", 4))
        before = self.snapshot()
        for n in (4, 5):
            with self.subTest(n=n):
                self.assertEqual(self.command("restore costs %d" % n), SAME % ("costs", 5))
        self.assertEqual(self.snapshot(), before)

    # ---- delete
    def test_G7_delete_removes_the_whole_folder(self):
        self.start()
        self.add("costs", 3)
        self.add("trip")
        with open(os.path.join(self.folder("costs"), "notes.txt"), "w") as f:
            f.write("unknown")
        url = self.button_of("costs")
        trip = {k: v for k, v in self.snapshot().items() if "a.7.trip" in k}
        self.assertEqual(self.command("delete Costs"), DELETED % ("costs", 3))
        self.assertEqual(os.listdir(self.artifacts()), ["a.7.trip"])
        self.assertEqual({k: v for k, v in self.snapshot().items() if "a.7.trip" in k}, trip)
        self.assertEqual(self.sign_status(url), 404)

    def test_G8_a_name_made_again_has_a_new_key(self):
        self.start()
        self.add("costs")
        old = self.button_of("costs")
        self.assertEqual(self.command("delete costs"), DELETED % ("costs", 1))
        self.add("costs")
        new = self.button_of("costs")
        self.assertEqual(self.sign_status(old), 404)
        self.assertEqual(self.sign_status(new), 200)

    def test_G10_a_crash_after_the_rename_leaves_a_leftover_the_next_save_removes(self):
        self.start()
        self.add("costs")

        def die(*args, **kwargs):
            raise Died()

        with mock.patch.multiple(os, unlink=die, remove=die, rmdir=die), mock.patch.object(shutil, "rmtree", die):
            with self.assertRaises(Died):
                self.command("delete costs")
        left = os.listdir(self.artifacts())
        self.assertEqual(len(left), 1)
        self.assertRegex(left[0], r"\A\.tmp\.[0-9a-f]{16}\Z")
        self.assertEqual(self.command("open costs"), UNKNOWN_NAME % ("costs", "none"))
        when = time.time() - 7200
        os.utime(os.path.join(self.artifacts(), left[0]), (when, when))
        self.add("trip")
        self.add("trip", 2)
        self.assertEqual(os.listdir(self.artifacts()), ["a.7.trip"])

    def test_G11_a_damaged_artifact_is_refused_and_can_only_be_deleted(self):
        self.start()
        outside = os.path.join(self.tmp, "outside")
        os.mkdir(outside, 0o700)
        with open(os.path.join(outside, "v.1.html"), "w") as f:
            f.write("TOPSECRET")

        def replace(path, make):
            if os.path.isdir(path) and not os.path.islink(path):
                shutil.rmtree(path)
            else:
                os.unlink(path)
            make(path)

        def text(value):
            def make(path):
                with open(path, "w") as f:
                    f.write(value)
                os.chmod(path, 0o600)
            return make

        page = os.path.join(outside, "v.1.html")
        damage = {
            "page-link": (lambda n: replace(self.path(n, 2), lambda p: os.symlink(page, p)), 2),
            "page-folder": (lambda n: replace(self.path(n, 2), lambda p: os.mkdir(p, 0o700)), 2),
            "page-empty": (lambda n: replace(self.path(n, 2), text("")), 2),
            "page-big": (lambda n: replace(self.path(n, 2), text("a" * 262145)), 2),
            "json-text": (lambda n: replace(os.path.join(self.folder(n), "artifact.json"), text("not json")), 2),
            "folder-open": (lambda n: os.chmod(self.folder(n), 0o755), 2),
            "folder-link": (lambda n: replace(self.folder(n), lambda p: os.symlink(outside, p)), 0),
            "folder-file": (lambda n: replace(self.folder(n), text("x")), 0),
        }
        if os.name != "posix":
            del damage["folder-open"]           # folder permissions are checked on POSIX only
        for name, (break_it, count) in damage.items():
            with self.subTest(name):
                self.add(name, 2)
                break_it(name)
                before = self.snapshot()
                for raw in ("open %s", "restore %s", "restore %s 1"):
                    self.assertEqual(self.command(raw % name), DAMAGED % (name, name), raw)
                self.assertEqual(self.tool("<p>new</p>", name=name),
                                 {"ok": False, "result": "Page not stored: %s." % (DAMAGED % (name, name))})
                self.assertEqual((self.snapshot(), self.bot.sent), (before, []))
                self.assertEqual(self.command("delete " + name), DELETED % (name, count))
                self.assertFalse(os.path.lexists(self.folder(name)))
                self.assertEqual(os.listdir(self.artifacts()), [])
                self.assertEqual(os.listdir(outside), ["v.1.html"])
                with open(page) as f:
                    self.assertEqual(f.read(), "TOPSECRET")

    def test_G15_files_that_cannot_be_removed_and_a_rename_that_fails(self):
        self.start()
        self.add("costs", 2)
        url = self.button_of("costs")
        sent = len(self.bot.sent)

        def refused(*args, **kwargs):
            raise PermissionError(13, "no")

        def rmtree(path, ignore_errors=False, *args, **kwargs):
            if not ignore_errors:
                raise PermissionError(13, "no")

        def stuck():
            return (mock.patch.multiple(os, unlink=refused, remove=refused, rmdir=refused),
                    mock.patch.object(shutil, "rmtree", rmtree))

        before = self.snapshot()
        with mock.patch.multiple(os, rename=refused, replace=refused):
            self.assertEqual(self.command("delete costs"), NOT_DELETED % ("costs", "PermissionError"))
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.sign_status(url), 200)
        first, second = stuck()
        with first, second:
            reply = self.command("delete costs")
        left = os.listdir(self.artifacts())
        self.assertEqual(len(left), 1)
        self.assertRegex(left[0], r"\A\.tmp\.[0-9a-f]{16}\Z")
        where = os.path.join(self.artifacts(), left[0])
        self.assertEqual(reply, DELETED_PART % ("costs", where))
        self.assertEqual(self.sign_status(url), 404)
        self.assertEqual(self.command("list"), NONE)
        self.assertEqual(len(self.bot.sent), sent)
        self.assertEqual(self.command("status").split(",")[1].split()[0], "0")
        self.add("costs")
        when = time.time() - 7200
        os.utime(where, (when, when))
        first, second = stuck()
        with first, second:
            self.assertEqual(self.store().save(self.home, 7, "costs", "<p>later</p>"), 2)
        self.assertTrue(os.path.isdir(where))

    # ---- who may
    def test_G12_the_new_commands_refuse_as_the_bare_command_does(self):
        self.start()
        self.add("costs", 2)
        before = self.snapshot()
        raws = ("list", "open costs", "restore costs 1", "delete costs")
        for who in (dict(user=8), dict(user=7, chat=-100, chat_type="group"), dict(user=7, platform="cli")):
            with self.subTest(who=who):
                refusal = self.command("", **who)
                for raw in raws:
                    self.assertEqual(self.command(raw, **who), refusal, raw)
        self.assertEqual((self.snapshot(), self.bot.sent), (before, []))
        self.on_x(self.adapter_.disconnect())
        hermes_constants.ROUTING_HOME = os.path.join(self.tmp, "launch")
        self.start(adapter=False)
        hermes_constants.ROUTING_HOME = None
        for raw in raws:
            self.assertEqual(self.command(raw), PROFILE)
        self.assertEqual((self.snapshot(), self.bot.sent), (before, []))

    # ---- list
    def line(self, name, version):
        return "%s, version %d, 2026-12-%02d" % (name, version, self.days[name])

    def dated(self, name, version, day):
        self.add(name, version)
        self.date(name, version, day)
        self.days = getattr(self, "days", {})
        self.days[name] = day

    def test_L1_one_message_with_a_line_and_a_button_per_artifact(self):
        self.start()
        self.dated("costs", 3, 22)
        self.dated("alpha", 1, 20)
        self.dated("zeta", 2, 21)
        self.assertEqual(self.command("list"), LISTED)
        order = ["costs", "zeta", "alpha"]
        (chat, text, rows), = self.messages()
        self.assertEqual(chat, 7)
        self.assertEqual(text, "\n".join([self.line("costs", 3), self.line("zeta", 2), self.line("alpha", 1)]))
        self.assertEqual([label for label, _ in rows], order)
        self.assertEqual([self.link(url) for _, url in rows], [(n, self.key(n)) for n in order])
        self.dated("trip", 1, 23)
        self.damage("trip")
        self.bot.sent.clear()
        self.assertEqual(self.command("list"), LISTED + LISTED_MORE % "trip (damaged)")
        (_, again, rows), = self.messages()
        self.assertEqual((again, [label for label, _ in rows]), (text, order))
        for name in order:
            self.damage(name)
        self.bot.sent.clear()
        reply = self.command("list")
        self.assertEqual(reply, (LISTED_MORE % "alpha (damaged), costs (damaged), trip (damaged), "
                                               "zeta (damaged)")[1:])
        self.assertEqual(self.bot.sent, [])

    def test_L2_ten_buttons_at_most_and_the_rest_named(self):
        self.start()
        names = ["p%02d" % n for n in range(12)]
        for n, name in enumerate(names):
            self.dated(name, 1, 10 + n)
        newest = names[::-1]
        self.assertEqual(self.command("list"), LISTED + LISTED_MORE % "p01, p00")
        (_, text, rows), = self.messages()
        self.assertEqual(text, "\n".join(self.line(n, 1) for n in newest[:10]))
        self.assertEqual([label for label, _ in rows], newest[:10])
        for name in ("p11", "p05", "p00"):
            self.damage(name)
        self.bot.sent.clear()
        good = [n for n in newest if n not in ("p11", "p05", "p00")]
        self.assertEqual(self.command("list"),
                         LISTED + LISTED_MORE % "p00 (damaged), p05 (damaged), p11 (damaged)")
        (_, text, rows), = self.messages()
        self.assertEqual(text, "\n".join(self.line(n, 1) for n in good))
        self.assertEqual([label for label, _ in rows], good)

    def test_L3_list_fails_as_the_bare_command_does(self):
        self.start()
        self.assertEqual((self.command("list"), self.command("")), (NONE, NONE))
        self.add("costs")
        self.assertEqual(self.command("off").split(".")[0], "Viewer off")
        self.assertEqual((self.command("list"), self.command("")), (OFF % "viewer off",) * 2)
        self.assertEqual(self.command("on"), "Viewer on.")

        class NetworkError(Exception):
            pass

        async def send_message(chat_id, text, reply_markup=None):
            raise NetworkError("boom")

        real, self.bot.send_message = self.bot.send_message, send_message
        self.assertEqual((self.command("list"), self.command("")), (UNKNOWN % "NetworkError",) * 2)
        self.bot.send_message = real
        self.assertEqual(self.bot.sent, [])

    def test_L3_list_without_telegram(self):
        self.start(telegram=False)
        self.add("costs")
        self.assertEqual((self.command("list"), self.command("")), (NOT_CONNECTED,) * 2)

    def test_L9_a_hundred_long_names_stay_within_one_message(self):
        self.start()
        names = ["%s-%03d" % ("n" * 36, n) for n in range(100)]
        for name in names:
            self.add(name)
            self.date(name, 1, 15)
        marked = ["%s (damaged)" % n for n in names]
        for case in ("good", "damaged", "half"):
            with self.subTest(case=case):
                if case == "damaged":
                    for name in names:
                        self.damage(name)
                if case == "half":
                    for name in names[50:]:
                        self.put(name, 1, b"<p>x</p>")
                        self.date(name, 1, 15)
                self.bot.sent.clear()
                reply = self.command("list")
                unknown = self.command("open cost")
                if case == "good":
                    lines, more = 10, LISTED + LISTED_MORE % names_line(names[10:])
                    everything = names
                elif case == "damaged":
                    lines, more = 0, (LISTED_MORE % names_line(marked))[1:]
                    everything = marked
                else:
                    lines, more = 10, LISTED + LISTED_MORE % names_line(marked[:50] + names[60:])
                    everything = marked[:50] + names[50:]
                self.assertEqual(reply, more)
                self.assertEqual(unknown, UNKNOWN_NAME % ("cost", names_line(everything)))
                sent = self.messages()
                self.assertEqual(len(sent), 1 if lines else 0)
                for _, text, rows in sent:
                    self.assertEqual((len(text.split("\n")), len(rows)), (lines, lines))
                    self.assertLessEqual(len(text), 4096)
                self.assertLessEqual(max(len(reply), len(unknown)), 4096)

    # ---- S5a
    def test_G16_an_unsafe_parent_folder_is_not_called_a_damaged_page(self):
        self.start()
        self.add("costs")
        top = os.path.join(self.home, "tapglass")
        for broken in (top, self.artifacts()):
            for how in ("open-mode", "link") if os.name == "posix" else ("link",):
                with self.subTest(broken=os.path.basename(broken), how=how):
                    moved = broken + ".moved"
                    if how == "link":
                        os.rename(broken, moved)
                        os.symlink(moved, broken)
                    else:
                        os.chmod(broken, 0o755)
                    before = self.snapshot()
                    self.assertEqual(self.call({"name": "costs"}), {"ok": False, "result": REFUSED})
                    self.assertEqual(self.call({"name": "costs", "open": True}), {"ok": False, "result": REFUSED})
                    self.assertEqual((self.snapshot(), self.bot.sent), (before, []))
                    if how == "link":
                        os.unlink(broken)
                        os.rename(moved, broken)
                    else:
                        os.chmod(broken, 0o700)
        self.assertEqual(self.call({"name": "costs"}),
                         {"ok": True, "result": CURRENT % ("costs", 1, self.path("costs", 1))})

    # ---- generated input
    def expected(self, parts, stored, damaged):
        """What the written rules say a command line does: (kind, ...)."""
        def unknown(name):
            listed = ["%s (damaged)" % n for n in sorted(damaged)] + self.newest(stored - damaged)
            return ("text", UNKNOWN_NAME % (name[:40], ", ".join(listed)))

        if not parts:
            return ("newest",)
        verb, rest = parts[0], parts[1:]
        if verb not in ("list", "open", "restore", "delete"):
            return ("text", USAGE)
        if verb == "list":
            return ("list",) if not rest else ("text", USAGE)
        if verb == "restore":
            if not 1 <= len(rest) <= 2 or (len(rest) == 2 and not re.fullmatch(r"[1-9][0-9]*", rest[1])):
                return ("text", RESTORE_USAGE)
        elif len(rest) != 1:
            return ("text", USAGE)
        name = rest[0].lower()
        if name not in stored:
            return unknown(name)
        if verb == "delete":
            return ("delete", name)
        if name in damaged:
            return ("text", DAMAGED % (name, name))
        if verb == "open":
            return ("open", name)
        if len(rest) == 1:
            return ("versions", name)
        if rest[1] not in [str(n) for n in self.versions(name)]:
            return ("text", NO_VERSION % (name, rest[1][:40]))
        return ("restore", name, int(rest[1]))

    def newest(self, names):
        return sorted(names, key=lambda n: (-os.stat(self.path(n, max(self.versions(n)))).st_mtime, n))

    def test_generated_lines_follow_the_written_rules_and_only_delete_removes(self):
        self.start()
        stored, damaged = {"costs", "trip", "broken"}, {"broken"}

        def make(name):
            self.add(name, 3 if name == "costs" else 1)
            if name in damaged:
                self.damage(name)

        for name in sorted(stored):
            make(name)
        rng = random.Random(20261223)
        verbs = ["list", "open", "restore", "delete", "bogus", "DELETE", "List", "Open"]
        words = ["costs", "Costs", "COSTS", "trip", "broken", "nope", "cost", "*", "..", "0", "1", "2", "3", "03",
                 "9", "x", "-1"]
        kinds = set()
        for i in range(400):
            parts = [rng.choice(verbs)] + [rng.choice(words) for _ in range(rng.choice((0, 1, 1, 2, 2, 3)))]
            if rng.random() < 0.03:
                parts = []
            if parts[:1] == ["restore"] and len(parts) == 3 and rng.random() < 0.7:     # reach real restores
                parts[1:] = [rng.choice(("costs", "Costs", "trip")), rng.choice("123")]
            raw = "".join(p + rng.choice((" ", "  ", "\t")) for p in parts)
            want = self.expected(parts, stored, damaged)
            kinds.add(want[0])
            with self.subTest(i=i, raw=raw):
                before = self.snapshot()
                count = len(self.versions(want[1])) if want[0] == "delete" else 0
                if want[0] == "restore":
                    top = max(self.versions(want[1]))
                    same = self.data(want[1], want[2]) == self.data(want[1], top)
                reply = self.command(raw)
                if want[0] == "text":
                    self.assertEqual(reply, want[1])
                    self.assertEqual(self.snapshot(), before)
                elif want[0] == "newest":
                    self.assertEqual(reply, SENT % self.newest(stored - damaged)[0])
                elif want[0] == "open":
                    self.assertEqual(reply, SENT % want[1])
                    self.assertEqual(self.snapshot(), before)
                elif want[0] == "list":
                    self.assertEqual(reply, LISTED + LISTED_MORE % "broken (damaged)")
                elif want[0] == "versions":
                    self.assertTrue(reply.startswith("%d, " % max(self.versions(want[1]))), reply)
                    self.assertEqual(self.snapshot(), before)
                elif want[0] == "restore":
                    self.assertEqual(reply, SAME % (want[1], top) if same
                                     else RESTORED % (want[1], want[2], top + 1))
                else:
                    self.assertEqual(reply, DELETED % (want[1], count))
                    self.assertFalse(os.path.lexists(self.folder(want[1])))
                    make(want[1])
                self.assertEqual(sorted(os.listdir(self.artifacts())), sorted("a.7." + n for n in stored))
        self.assertEqual(kinds, {"text", "newest", "open", "list", "versions", "restore", "delete"})


for _name in [n for n in dir(test_tool.P) if n.startswith("test_")]:
    setattr(C, _name, None)


if __name__ == "__main__":
    unittest.main()
