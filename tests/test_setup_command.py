"""`/tapglass setup` (C19-C23, and the setup half of C27).
Real path: the Hermes gateway dispatching the command is checked in the VM setup test (outside this suite); here the
plugin is registered, its adapter built and its command handler called the same way, against a fake `tailscale`."""
import asyncio
import os
import random
import re
import shutil
import socket
import sys
import threading
import time
import types
import unittest
import unittest.mock as mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tests"))
from test_adapter import Base as AdapterBase, bind_error, free_port, load_plugin, Ctx, PlatformConfig  # noqa: E402
from test_discover import Fake  # noqa: E402
from test_setup import HOST, ORIGIN, LOGIN, POSIX, put, serve_config, viewer_threads  # noqa: E402

SERVE = {"linux": "1. As an administrator (root), run:\ntailscale serve --bg --https=%d %d",
         "darwin": "1. Run (as an administrator if it is refused):\ntailscale serve --bg --https=%d %d",
         "win32": "1. In an Administrator terminal, run:\ntailscale serve --bg --https=%d %d"}
RUNNER = "As the user that runs Hermes, run:\n"
ALLOW_LINE = "hermes config set plugins.entries.tapglass.settings.allow %d\n"
PORT_LINE = "hermes config set plugins.entries.tapglass.settings.port %d\n"
RESTART = "hermes gateway restart"
AGAIN = "Then send /tapglass setup again."
OFF_TEXT = "Tapglass setup. The viewer is off. Send /tapglass on to turn it on."


def blocked(step):
    return "Tapglass setup.\n1. %s. See docs/TROUBLESHOOTING.md.\n2. %s" % (step, AGAIN)


def mapping(entries):
    """A serve config: {https_port: local_port}."""
    return {"TCP": {str(h): {"HTTPS": True} for h in entries},
            "Web": {"%s:%d" % (HOST, h): {"Handlers": {"/": {"Proxy": "http://127.0.0.1:%d" % p}}}
                    for h, p in entries.items()}}


class FullCtx(Ctx):
    def __init__(self, settings):
        super().__init__(settings)
        self.commands = {}

    def register_command(self, name, handler, **kwargs):
        self.commands[name] = handler


if POSIX:
    class Harness(AdapterBase):
        def setUp(self):
            super().setUp()
            while not (self.port <= 65000 and all(bind_error("127.0.0.1", self.port + i) is None for i in range(3))):
                self.port = free_port()
            self.fake = Fake(self)
            put(self.fake, "serve.json", mapping({443: 3000}))

        def start(self, os_name="linux", **change):
            settings = {"allow": 7, "port": self.port, "tailscale": self.fake.W}
            settings.update(change)
            settings = {k: v for k, v in settings.items() if v is not None}
            self.plugin = load_plugin()
            self.ctx = FullCtx(settings)
            self.plugin.register(self.ctx)
            self.plugin._OS = os_name
            self.tsd = sys.modules[self.plugin.__name__ + ".tapglass.tsdiscover"]
            adapter = self.ctx.platforms[0]["adapter_factory"](PlatformConfig())
            self.addCleanup(lambda: self.run_(adapter.disconnect()))
            self.ctx.sealed = True
            self.adapter_ = adapter
            return adapter

        def say(self, user=7, raw="setup", chat=None, chat_type="dm", platform="telegram"):
            source = types.SimpleNamespace(platform=types.SimpleNamespace(value=platform), chat_type=chat_type,
                                           chat_id=str(chat or user), user_id=str(user))
            return self.ctx.commands["tapglass"](raw, source=source, platform=platform)

        def reply(self, *a, **k):
            return self.run_(self.say(*a, **k))

        def hold(self, *ports):
            for port in ports:
                s = socket.socket()
                self.addCleanup(s.close)
                s.bind(("127.0.0.1", port))
                s.listen(1)

        def tree(self):
            return sorted(os.path.join(d, f) for d, _, files in os.walk(self.home) for f in files)

    class Setup(Harness):
        def test_C19_unpaired_gets_the_serve_line_and_the_pairing_lines(self):
            self.start(allow=None)
            self.assertEqual(self.reply(424242),
                             "Tapglass setup. Your Telegram id is 424242.\n"
                             + SERVE["linux"] % (8443, self.port) + "\n2. " + RUNNER + ALLOW_LINE % 424242 + RESTART
                             + "\n3. " + AGAIN)
            self.assertIsNone(bind_error("127.0.0.1", self.port))

        def test_C19_unpaired_with_serve_already_mapped_gets_only_the_pairing_lines(self):
            put(self.fake, "serve.json", mapping({443: 3000, 8443: self.port}))
            self.start(allow=None)
            self.assertEqual(self.reply(424242),
                             "Tapglass setup. Your Telegram id is 424242.\n1. " + RUNNER + ALLOW_LINE % 424242
                             + RESTART + "\n2. " + AGAIN)
            self.assertIsNone(bind_error("127.0.0.1", self.port))

        def test_C20_the_old_refusals_hold_and_tailscale_is_not_run(self):
            for allow, cases in ((None, [(dict(user=424242, chat=-100, chat_type="group"),
                                          "Tapglass launch works only in a private chat."),
                                         (dict(user=424242, platform="discord"),
                                          "Tapglass launch works only from a Telegram private chat.")]),
                                 (7, [(dict(user=8), "Not allowed.")])):
                self.start(allow=allow)
                before = self.tree()
                for who, text in cases:
                    self.assertEqual(self.reply(**who), text)
                self.assertEqual((self.fake.calls(), self.tree()), ([], before))

        def test_C21_ready_starts_one_listener_and_says_so_twice(self):
            put(self.fake, "serve.json", serve_config(self.port))
            self.start()
            text = "Ready. The viewer is on at %s. Login check: %s." % (ORIGIN, LOGIN)
            self.assertEqual(self.reply(), text)
            self.assertEqual(self.reply(), text)
            self.assertEqual(viewer_threads(), ["tapglass-viewer"])

        def test_C21_ready_says_when_the_login_check_is_off(self):
            put(self.fake, "serve.json", serve_config(self.port))
            self.start(ts_login="none")
            self.assertEqual(self.reply(), "Ready. The viewer is on at %s. Login check: off." % ORIGIN)

        def test_C21_funnel_is_named_and_nothing_is_bound(self):
            put(self.fake, "serve.json", serve_config(self.port, funnel=True))
            self.start()
            self.assertEqual(self.reply(), blocked("Funnel is on for this address"))
            self.assertIsNone(bind_error("127.0.0.1", self.port))

        def test_C21_funnel_blocks_an_unpaired_user_too(self):
            put(self.fake, "serve.json", serve_config(self.port, funnel=True))
            self.start(allow=None)
            self.assertEqual(self.reply(424242),
                             "Tapglass setup. Your Telegram id is 424242.\n1. Funnel is on for this address. "
                             "See docs/TROUBLESHOOTING.md.\n2. " + AGAIN)

        def test_C21_an_invalid_tailscale_setting_is_named_and_nothing_runs(self):
            put(self.fake, "serve.json", serve_config(self.port))
            self.start(tailscale=5)
            self.assertEqual(self.reply(), blocked("the viewer could not start (config tailscale)"))
            self.assertEqual(self.fake.calls(), [])
            self.assertIsNone(bind_error("127.0.0.1", self.port))

        def test_U8_an_invalid_port_setting_is_named_and_nothing_runs(self):
            put(self.fake, "serve.json", serve_config(8787))
            for bad in (80, 70000, "eighty", "", True):
                with self.subTest(bad=bad):
                    self.start(port=bad)
                    self.assertEqual(self.reply(), blocked("the viewer could not start (config port)"))
            self.start(port="eighty", allow=None)
            self.assertEqual(self.reply(424242),
                             "Tapglass setup. Your Telegram id is 424242.\n1. the viewer could not start "
                             "(config port). See docs/TROUBLESHOOTING.md.\n2. " + AGAIN)
            self.assertEqual(self.fake.calls(), [])

        def test_C21_the_off_marker_is_respected(self):
            put(self.fake, "serve.json", serve_config(self.port))
            adapter = self.start()
            os.makedirs(os.path.join(self.home, "tapglass"), 0o700, exist_ok=True)
            marker = os.path.join(self.home, "tapglass", "off")
            open(marker, "w").close()
            self.assertEqual(self.reply(), OFF_TEXT)
            self.assertIsNone(bind_error("127.0.0.1", self.port))
            self.assertTrue(os.path.exists(marker))
            self.assertIsNone(adapter.setup_step)

        def test_C21_off_marker_with_a_held_port_still_gives_the_port_line(self):
            put(self.fake, "serve.json", mapping({8443: self.port + 2}))
            self.hold(self.port, self.port + 1)
            self.start()
            os.makedirs(os.path.join(self.home, "tapglass"), 0o700, exist_ok=True)
            open(os.path.join(self.home, "tapglass", "off"), "w").close()
            self.assertEqual(self.reply(),
                             "Tapglass setup.\n1. " + RUNNER + PORT_LINE % (self.port + 2) + RESTART
                             + "\n2. " + AGAIN)
            self.assertIsNone(bind_error("127.0.0.1", self.port + 2))

        def test_C21_a_viewer_that_cannot_start_is_named(self):
            put(self.fake, "serve.json", serve_config(self.port))
            self.start(origin=5)
            self.assertEqual(self.reply(), blocked("the viewer could not start (config origin)"))

        def test_C22_held_ports_give_the_next_free_one_on_every_system(self):
            self.hold(self.port, self.port + 1)
            for os_name in ("linux", "darwin", "win32"):
                with self.subTest(os_name=os_name):
                    self.start(os_name)
                    self.assertEqual(self.reply(),
                                     "Tapglass setup.\n" + SERVE[os_name] % (8443, self.port + 2) + "\n2. " + RUNNER
                                     + PORT_LINE % (self.port + 2) + RESTART + "\n3. " + AGAIN)
                    self.assertIsNone(bind_error("127.0.0.1", self.port + 2))

        def test_C22_a_stale_mapping_is_left_alone(self):
            put(self.fake, "serve.json", mapping({443: 3000, 8443: self.port}))
            self.hold(self.port, self.port + 1)
            self.start()
            self.assertEqual(self.reply(),
                             "Tapglass setup.\n" + SERVE["linux"] % (10000, self.port + 2) + "\n2. " + RUNNER
                             + PORT_LINE % (self.port + 2) + RESTART + "\n3. " + AGAIN)

        def test_C22_no_free_https_port(self):
            put(self.fake, "serve.json", mapping({443: 3000, 8443: 3001, 10000: 3002}))
            self.start()
            self.assertEqual(self.reply(), blocked("no free Serve HTTPS port (443, 8443 and 10000 are used)"))
            self.assertIsNone(bind_error("127.0.0.1", self.port))

        def test_C22_no_free_local_port(self):
            while True:
                port = free_port()
                if port <= 65515 and all(bind_error("127.0.0.1", port + i) is None for i in range(21)):
                    break
            self.port = port
            self.hold(*range(port, port + 21))
            self.start()
            self.assertEqual(self.reply(), blocked("no free local port from %d to %d" % (port, port + 20)))

        def test_C23_generated_cases_print_only_the_allowed_command_lines(self):
            rng = random.Random(20261214)
            good = []
            for name in ("plain", "with space", "with (brackets)", "back\\slash"):
                directory = os.path.join(self.tmp, name)
                os.mkdir(directory)
                good.append(shutil.copy(self.fake.W, os.path.join(directory, "tailscale")))
            bad = ["relative/tailscale", "", 5, ["/usr/bin/tailscale"], "/x\x00y", "/a\nb"]
            serve_line = dict.fromkeys(("linux", "darwin", "win32"),
                                       r"tailscale serve --bg --https=(443|8443|10000) [0-9]{4,5}")
            hermes_line = (r"hermes (config set plugins\.entries\.tapglass\.settings\.(allow|port) [0-9]+"
                           r"|gateway restart)")
            seen = {"serve": 0, "hermes": 0}
            for number in range(200):
                sender = rng.randint(1, 2 ** 40)
                os_name = rng.choice(["linux", "darwin", "win32"])
                setting = rng.choice(good if rng.random() < 0.8 else bad)
                port = rng.randint(65515, 65535) if rng.random() < 0.2 else rng.randint(1024, 65535)
                allow = None if rng.random() < 0.5 else sender
                holder = socket.socket()
                if rng.random() < 0.4:
                    try:
                        holder.bind(("127.0.0.1", port))
                        holder.listen(1)
                    except OSError:
                        pass
                with self.subTest(number=number, os_name=os_name, setting=setting, port=port, allow=allow):
                    self.start(os_name, tailscale=setting, port=port, allow=allow)
                    text = self.reply(sender)
                    self.run_(self.adapter_.disconnect())
                    head = None
                    for line in text.split("\n"):
                        if re.match(r"\d+\. ", line):
                            head = ("serve" if "run:" in line and "Hermes" not in line else
                                    "hermes" if "Hermes" in line else None)
                        elif head == "serve":
                            self.assertRegex(line, r"\A%s\Z" % serve_line[os_name])
                            self.assertLessEqual(int(line.rsplit(" ", 1)[1]), 65535)
                            seen["serve"] += 1
                        elif head == "hermes":
                            self.assertRegex(line, r"\A%s\Z" % hermes_line)
                            if ".port " in line:
                                self.assertLessEqual(int(line.rsplit(" ", 1)[1]), 65535)
                            seen["hermes"] += 1
                holder.close()
            self.assertGreater(seen["serve"], 40)
            self.assertGreater(seen["hermes"], 40)

        def _timed(self):
            lates = []

            async def sleeper():
                while True:
                    before = time.monotonic()
                    await asyncio.sleep(0.1)
                    lates.append(time.monotonic() - before - 0.1)

            async def both():
                task = asyncio.create_task(sleeper())
                before = time.monotonic()
                try:
                    text = await self.say()
                finally:
                    task.cancel()
                return text, time.monotonic() - before

            text, took = self.run_(both())
            return text, took, max(lates, default=0.0)

        def test_C27_a_hanging_tailscale_does_not_block_the_chat(self):
            put(self.fake, "mode", "hang")
            self.start()
            text, took, late = self._timed()
            self.assertEqual(text, blocked("Tailscale did not answer"))
            self.assertLess(took, 6.0)
            self.assertLess(late, 0.5)

        def test_C27_the_command_has_its_own_time_bound(self):
            self.start()
            release = threading.Event()
            self.addCleanup(release.set)
            self.tsd.discover = lambda *a, **k: release.wait(20)
            text, took, late = self._timed()
            self.assertEqual(text, blocked("Tailscale did not answer"))
            self.assertLess(took, 9.0)
            self.assertLess(late, 0.5)


if __name__ == "__main__":
    unittest.main()
