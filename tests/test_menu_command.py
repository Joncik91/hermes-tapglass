"""`/tapglass menu on|off` (E1-E14 of the menu button spec): the key file, the Telegram call, the replies.
Real path: the command handler, called as Hermes calls it, with the bot stand-in on its own loop."""
import asyncio
import contextlib
import io
import json
import logging
import os
import random
import re
import sys
import threading
import time
import types
import unittest
import unittest.mock as mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_tool  # noqa: E402  (first: it puts the stand-in Hermes modules on the path)
from test_initdata import BOT_ID, fields, sign_ed  # noqa: E402

PROFILE, SENT, NEW_PATTERN = test_tool.PROFILE, test_tool.SENT, test_tool.NEW_PATTERN
MENU_PATTERN = r"launch\?m=[0-9a-f]{32}"
MENU_ON = ("The Pages button is on, next to the message box. In this chat it takes the place of the command list "
           "button. Commands still work when you type them; /help lists them. To undo: /tapglass menu off.")
MENU_OFF = "The Pages button is off. This chat has the bot's default menu button again."
MENU_VIEWER = "Menu button not changed: the viewer is not answering (%s). Send /tapglass on, or see the README."
MENU_NOT_CONNECTED = "Menu button not changed: Telegram is not connected yet. Send the command again in a moment."
MENU_UNKNOWN = ("Telegram did not confirm the change (%s). Look next to the message box, and send the command again "
                "if it is not as you want.")
MENU_FILE = "Menu button not changed: its key file could not be written (%s)."
USAGE = "Usage: /tapglass [list|open NAME|restore NAME [N]|delete NAME|menu on|menu off|on|off|status|setup|app PORT]."
NEW_CLASSES = ("MenuButtonWebApp", "MenuButtonDefault")


class NetworkError(Exception):
    pass


def classes(module):
    for name in NEW_CLASSES:
        def init(self, *args, **kwargs):
            self.args, self.kwargs = args, kwargs
        setattr(module, name, type(name, (), {"__init__": init}))


class M(test_tool.P):
    def setUp(self):
        super().setUp()
        classes(sys.modules["telegram"])
        self.menu_calls = []       # (chat_id, button), every call made
        self.applied = []          # what Telegram has applied, in order: None (default) or the link
        self.modes = []            # one mode per coming call: works, held, before, after
        self.held = []             # asyncio events of held calls, in arrival order

        async def set_chat_menu_button(chat_id=None, menu_button=None):
            self.bot._own_loop()
            self.menu_calls.append((chat_id, menu_button))
            link = self.link_of(menu_button)
            mode = self.modes.pop(0) if self.modes else "works"
            if mode == "before":
                raise NetworkError("no answer for %s" % link)
            if mode == "held":
                event = asyncio.Event()
                self.held.append(event)
                await event.wait()
            self.applied.append(link)
            if mode == "after":
                raise NetworkError("no answer for %s" % link)
            return True

        self.bot.set_chat_menu_button = set_chat_menu_button

    # ---- helpers
    def link_of(self, button):
        if type(button).__name__ == "MenuButtonDefault":
            return None
        self.assertEqual(type(button).__name__, "MenuButtonWebApp")
        label = button.kwargs["text"] if "text" in button.kwargs else button.args[0]
        app = button.kwargs["web_app"] if "web_app" in button.kwargs else button.args[-1]
        self.assertEqual(label, "Pages")
        return app.kwargs["url"] if "url" in app.kwargs else app.args[0]

    def menu_file(self):
        return os.path.join(self.home, "tapglass", "menu.json")

    def stored_bytes(self):
        if not os.path.isfile(self.menu_file()):
            return None
        with open(self.menu_file(), "rb") as f:
            return f.read()

    def stored_key(self):
        return json.loads(self.stored_bytes())["key"]

    def url(self):
        return "http://127.0.0.1:%d/launch?m=%s" % (self.port, self.stored_key())

    def pages_status(self, url):
        match = re.fullmatch(r"http://127\.0\.0\.1:%d/launch\?m=([0-9a-f]{32})" % self.port, url)
        self.assertIsNotNone(match, url)
        self.bot.id = BOT_ID
        init = sign_ed(fields(auth_date=int(time.time()) - 5, user={"id": 7, "first_name": "T"}))
        status, _ = self.request("POST", "/pages", {"menu": match.group(1), "init_data": init})
        return status

    def on(self):
        self.assertEqual(self.command("menu on"), MENU_ON)

    def off(self):
        self.assertEqual(self.command("menu off"), MENU_OFF)

    def launch(self, raw):
        """Send a command that is expected to be held at Telegram; returns its future."""
        source = types.SimpleNamespace(platform=types.SimpleNamespace(value="telegram"), chat_type="dm",
                                       chat_id="7", user_id="7")
        before = len(self.held)
        future = asyncio.run_coroutine_threadsafe(
            self.ctx.commands["tapglass"](raw, source=source, platform="telegram"), self.x)
        end = time.time() + 5
        while len(self.held) == before:
            self.assertFalse(future.done(), "the command ended without a Telegram call")
            self.assertLess(time.time(), end, "no Telegram call")
            time.sleep(0.005)
        return future

    def release(self, future, event):
        self.x.call_soon_threadsafe(event.set)
        return future.result(15)

    def bound(self):
        return self.plugin._bound

    @contextlib.contextmanager
    def disconnected(self):
        saved = self.plugin._bound
        self.plugin._bound = None
        try:
            yield
        finally:
            self.plugin._bound = saved

    # ---- checks
    def test_menu_E1_on_sets_the_button_for_this_chat_only(self):
        self.start()
        self.on()
        self.assertEqual([(chat, self.link_of(b)) for chat, b in self.menu_calls], [(7, self.url())])
        self.assertEqual(self.bot.sent, [])

    def test_menu_E2_the_link_key_opens_the_list(self):
        self.start()
        self.on()
        self.assertEqual(self.pages_status(self.applied[-1]), 200)

    def test_menu_E3_on_again_and_after_a_restart_gives_the_same_link(self):
        self.start()
        self.on()
        stored = self.stored_bytes()
        self.on()
        self.on_x(self.adapter_.disconnect())
        self.start()
        self.on()
        self.assertEqual(len(self.applied), 3)
        self.assertEqual(len(set(self.applied)), 1)
        self.assertEqual(self.stored_bytes(), stored)

    def test_menu_E4_off_gives_the_default_button_and_keeps_the_key(self):
        self.start()
        self.on()
        url, stored = self.applied[-1], self.stored_bytes()
        self.off()
        self.assertEqual([chat for chat, _ in self.menu_calls], [7, 7])
        self.assertIsNone(self.applied[-1])
        self.assertEqual(self.stored_bytes(), stored)
        self.assertEqual(self.pages_status(url), 200)

    def test_menu_E5_with_the_viewer_off_on_does_nothing_and_off_works(self):
        self.start()
        self.command("off")
        self.assertEqual(self.command("menu on"), MENU_VIEWER % "viewer off")
        self.assertEqual((self.menu_calls, self.stored_bytes()), ([], None))
        self.off()
        self.assertEqual([(chat, self.link_of(b)) for chat, b in self.menu_calls], [(7, None)])
        self.assertIsNone(self.stored_bytes())

    def test_menu_E6_without_telegram_both_say_so(self):
        self.start(telegram=False)
        for raw in ("menu on", "menu off"):
            with self.subTest(raw=raw):
                self.assertEqual(self.command(raw), MENU_NOT_CONNECTED)
        self.assertEqual((self.menu_calls, self.stored_bytes()), ([], None))

    def test_menu_E7_a_failed_call_gives_the_class_name_and_leaks_nothing(self):
        self.start()
        err, log = io.StringIO(), io.StringIO()
        handler = logging.StreamHandler(log)
        root = logging.getLogger()
        root.addHandler(handler)
        self.addCleanup(root.removeHandler, handler)
        level = root.level
        root.setLevel(logging.DEBUG)
        self.addCleanup(root.setLevel, level)
        with contextlib.redirect_stderr(err):
            self.modes = ["before", "before"]
            replies = [self.command("menu on"), self.command("menu off")]
        self.assertEqual(replies, [MENU_UNKNOWN % "NetworkError"] * 2)
        found = "\n".join(replies + [err.getvalue(), log.getvalue()])
        self.assertNotIn(self.stored_key(), found)
        self.assertNotIn("launch?m=", found)

    def test_menu_E8_no_button_when_the_key_cannot_be_written(self):
        self.start()
        store = self.store()
        with mock.patch.object(store, "_write_private", side_effect=PermissionError(13, "no")):
            self.assertEqual(self.command("menu on"), MENU_FILE % "PermissionError")
        os.makedirs(self.menu_file())
        self.assertEqual(self.command("menu on"), MENU_FILE % "PageError")
        self.assertEqual(self.menu_calls, [])

    def test_menu_E9_only_the_allowed_private_chat_may_use_it(self):
        self.start()
        cases = [dict(user=8), dict(chat=-100, chat_type="group"), dict(platform="cli")]
        for raw in ("menu on", "menu off"):
            for case in cases:
                with self.subTest(raw=raw, case=case):
                    self.assertEqual(self.command(raw, **case), self.command("list", **case))
            with self.subTest(raw=raw, case="other profile"):
                with mock.patch.object(self.plugin, "_LAUNCH", False):
                    self.assertEqual(self.command(raw), PROFILE)
        self.assertEqual((self.menu_calls, self.stored_bytes()), ([], None))
        self.on()                                                   # control: the allowed chat is served

    def test_menu_E10_only_exactly_on_or_off(self):
        self.start()
        for raw in ("menu", "menu ON", "menu on now", "menu x"):
            with self.subTest(raw=raw):
                self.assertEqual(self.command(raw), USAGE)
        self.assertEqual((self.menu_calls, self.stored_bytes()), ([], None))

    def test_menu_E10_generated_lines(self):
        self.start()
        rng = random.Random(20261227)
        for case in range(200):
            words = [rng.choice(("on", "off", "ON", "Off", "x", "menu", "1")) for _ in range(rng.randrange(4))]
            raw = "menu" + "".join(rng.choice((" ", "  ", "\t")) + w for w in words)
            before = (len(self.menu_calls), self.stored_bytes())
            reply = self.command(raw)
            expected = {("on",): MENU_ON, ("off",): MENU_OFF}.get(tuple(words), USAGE)
            with self.subTest(case=case, raw=raw):
                self.assertEqual(reply, expected)
                self.assertEqual(len(self.menu_calls) - before[0], int(expected != USAGE))
                self.assertTrue(expected == MENU_ON or self.stored_bytes() == before[1], "the key file changed")

    def test_menu_E11_both_links_are_redacted(self):
        self.start()
        self.on()
        self.assertEqual(self.ctx.patterns, [NEW_PATTERN, MENU_PATTERN])
        self.assertIsNotNone(re.search(MENU_PATTERN, self.applied[-1]))

    def test_menu_E12_viewer_off_on_and_a_restart_leave_the_button(self):
        self.start()
        self.on()
        self.command("off")
        self.command("on")
        self.on_x(self.adapter_.disconnect())
        self.start()
        self.assertEqual(len(self.menu_calls), 1)

    def test_menu_E13_a_late_on_after_off_leaves_a_live_button(self):
        self.start()
        self.modes = ["held"]
        future = self.launch("menu on")
        self.off()
        self.assertEqual(self.release(future, self.held[0]), MENU_ON)
        self.assertEqual(self.pages_status(self.applied[-1]), 200)

    def test_menu_E13_a_late_on_while_disconnected_leaves_a_live_button(self):
        self.start()
        self.modes = ["held"]
        future = self.launch("menu on")
        with self.disconnected():
            self.assertEqual(self.command("menu off"), MENU_NOT_CONNECTED)
        self.release(future, self.held[0])
        self.assertEqual(self.pages_status(self.applied[-1]), 200)

    def test_menu_E13_generated_sequences_never_leave_a_dead_link(self):
        rng = random.Random(20261228)
        ran = 0
        for case in range(200):
            steps = [(rng.choice(("on", "off")), rng.choice(("works", "held", "before", "after", "gone")))
                     for _ in range(rng.randrange(2, 9))]
            delays = [rng.randrange(0, len(steps)) for _ in steps]
            run = M("setUp")
            try:
                run.setUp()
                with self.subTest(case=case, steps=steps):
                    run.sequence(steps, delays)
                    ran += 1
            finally:
                run.doCleanups()
        self.assertEqual(ran, 200)

    def sequence(self, steps, delays):
        self.start()
        waiting, stored = [], None                    # waiting: [release before step, future, event]
        for i, (word, mode) in enumerate(steps):
            for item in [w for w in waiting if w[0] <= i]:
                self.release(item[1], item[2])
                waiting.remove(item)
            if mode == "gone":
                with self.disconnected():
                    self.assertEqual(self.command("menu " + word), MENU_NOT_CONNECTED)
            elif mode == "held":
                self.modes = [mode]
                future = self.launch("menu " + word)
                waiting.append([i + 1 + delays[i], future, self.held[-1]])
            else:
                self.modes = [mode]
                want = (MENU_ON if word == "on" else MENU_OFF) if mode == "works" else MENU_UNKNOWN % "NetworkError"
                self.assertEqual(self.command("menu " + word), want)
            if stored is not None:
                self.assertEqual(self.stored_bytes(), stored)
            stored = self.stored_bytes()
        for _, future, event in waiting:
            self.release(future, event)
        for url in sorted({u for u in self.applied if u is not None}):
            self.assertEqual(self.pages_status(url), 200)

    def test_menu_E14_an_old_telegram_library_keeps_the_rest_working(self):
        module = sys.modules["telegram"]
        for name in NEW_CLASSES:
            delattr(module, name)
        self.start()
        self.store().save(self.home, 7, "costs", "<p>x</p>")
        self.assertEqual(self.command("open costs"), SENT % "costs")
        for raw in ("menu on", "menu off"):
            with self.subTest(raw=raw):
                self.assertEqual(self.command(raw), MENU_UNKNOWN % "ImportError")
        self.assertEqual((len(self.bot.sent), self.menu_calls, self.stored_bytes()), (1, [], None))


for _name in [n for n in dir(test_tool.P) if n.startswith("test_")]:
    setattr(M, _name, None)


if __name__ == "__main__":
    unittest.main()
