"""`/tapglass status`, the tool's reason and the whole-flow command allow-list (C24-C26, status half of C27).
Real path: the Hermes gateway dispatching these is checked in the VM setup test (outside this suite); here the plugin
is registered, its adapter built and its handlers called the same way, against a fake `tailscale`."""
import asyncio
import json
import os
import sys
import threading
import time
import unittest
import unittest.mock as mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tests"))
from test_adapter import bind_error, free_port, load_plugin, PlatformConfig  # noqa: E402
from test_setup import ORIGIN, POSIX, put, serve_config  # noqa: E402
from test_setup_command import FullCtx, mapping  # noqa: E402
import test_setup_command  # noqa: E402  (a module import, so its tests are not collected twice)
from gateway import session_context  # noqa: E402

UNPAIRED = "Viewer off. Missing: allow is not set. Send /tapglass setup."
OFF = "Page stored, but the viewer is not answering (%s), so no button was sent. Send /tapglass on, or see the README."
USAGE = "Usage: /tapglass [list|open NAME|restore NAME [N]|delete NAME|menu on|menu off|on|off|status|setup|app PORT]."
NOT_MAPPED = "Tailscale Serve does not point at port %d"


def status(state, n, step=None):
    text = "Viewer %s, %d pages stored." % (state, n)
    return text if step is None else text + "\nMissing: %s. Send /tapglass setup." % step


class ToolCtx(FullCtx):
    def __init__(self, settings):
        super().__init__(settings)
        self.tools = {}

    def register_tool(self, name, toolset, schema, handler, **kwargs):
        self.tools[name] = handler


if POSIX:
    class Status(test_setup_command.Harness):
        def start(self, **change):
            settings = {"allow": 7, "port": self.port, "tailscale": self.fake.W}
            settings.update(change)
            settings = {k: v for k, v in settings.items() if v is not None}
            self.plugin = load_plugin()
            self.ctx = ToolCtx(settings)
            self.plugin.register(self.ctx)
            self.plugin._OS = "linux"
            self.tsd = sys.modules[self.plugin.__name__ + ".tapglass.tsdiscover"]
            adapter = self.ctx.platforms[0]["adapter_factory"](PlatformConfig())
            self.addCleanup(lambda: self.run_(adapter.disconnect()))
            self.ctx.sealed = True
            self.adapter_ = adapter
            return adapter

        def status(self, **who):
            return self.reply(raw="status", **who)

        def tool(self):
            session_context.SESSION.clear()
            session_context.SESSION.update(HERMES_SESSION_PLATFORM="telegram", HERMES_SESSION_CHAT_TYPE="dm",
                                           HERMES_SESSION_CHAT_ID="7", HERMES_SESSION_USER_ID="7")
            self.addCleanup(session_context.SESSION.clear)
            return json.loads(self.run_(self.ctx.tools["tapglass_page"]({"name": "x", "html": "<p>x</p>"})))

        def marker(self):
            os.makedirs(os.path.join(self.home, "tapglass"), 0o700, exist_ok=True)
            open(os.path.join(self.home, "tapglass", "off"), "w").close()

        def test_C24_unpaired_is_told_that_allow_is_missing(self):
            self.start(allow=None)
            self.assertEqual(self.status(user=424242), UNPAIRED)
            self.assertEqual(self.status(user=424242, chat=-100, chat_type="group"),
                             "Tapglass launch works only in a private chat.")

        def test_C24_not_mapped_and_not_listening(self):
            self.start()
            self.assertEqual(self.status(), status("off", 0, NOT_MAPPED % self.port))

        def test_C24_a_mapping_removed_while_listening_is_noticed(self):
            put(self.fake, "serve.json", serve_config(self.port))
            adapter = self.start()
            self.assertIs(self.run_(adapter.connect()), True)
            self.assertEqual(self.status(), status("on", 0))
            put(self.fake, "serve.json", mapping({443: 3000}))
            self.assertEqual(self.status(), status("on", 0, NOT_MAPPED % self.port))

        def test_C24_an_explicit_origin_listening_runs_nothing(self):
            adapter = self.start(origin="https://pages.example", ts_login="none")
            self.assertIs(self.run_(adapter.connect()), True)
            self.assertEqual(self.status(), status("on", 0))
            self.assertEqual(self.fake.calls(), [])

        def test_C24_a_port_used_by_another_program_is_named_first(self):
            self.hold(self.port)
            for serve in (serve_config(self.port), mapping({443: 3000})):
                put(self.fake, "serve.json", serve)
                self.start()
                self.assertEqual(self.status(),
                                 status("off", 0, "port %d is used by another program" % self.port))

        def test_C24_a_tailscale_problem_comes_before_a_used_port(self):
            self.hold(self.port)
            with open(os.path.join(self.fake.state, "status.json"), encoding="utf-8") as f:
                data = json.load(f)
            data["BackendState"] = "Stopped"
            put(self.fake, "status.json", data)
            self.start()
            self.assertEqual(self.status(), status("off", 0, "Tailscale is not running"))
            self.start(tailscale=os.path.join(self.tmp, "no-such-tailscale"))
            self.assertEqual(self.status(), status("off", 0, "Tailscale was not found"))

        def test_C24_funnel_is_named(self):
            put(self.fake, "serve.json", serve_config(self.port, funnel=True))
            self.start()
            self.assertEqual(self.status(), status("off", 0, "Funnel is on for this address"))

        def test_C24_with_no_free_local_port_the_used_port_is_still_the_answer(self):
            while True:
                port = free_port()
                if port <= 65515 and all(bind_error("127.0.0.1", port + i) is None for i in range(21)):
                    break
            self.port = port
            self.hold(*range(port, port + 21))
            put(self.fake, "serve.json", serve_config(port))
            self.start()
            self.assertEqual(self.status(), status("off", 0, "port %d is used by another program" % port))

        def test_C24_an_invalid_tailscale_setting_runs_nothing(self):
            self.start(tailscale=5)
            self.assertEqual(self.status(),
                             status("off", 0, "the viewer could not start (config tailscale)"))
            self.assertEqual(self.fake.calls(), [])

        def test_U8_an_invalid_port_setting_runs_nothing(self):
            self.start(port="eighty")
            self.assertEqual(self.status(), status("off", 0, "the viewer could not start (config port)"))
            self.assertEqual(self.fake.calls(), [])

        def test_C24_switched_off_and_not_listening_runs_no_discovery(self):
            self.start()
            self.marker()
            self.assertEqual(self.status(), status("off", 0))
            self.assertEqual(self.fake.calls(), [])

        def test_C24_a_stopped_tailscale_is_named(self):
            with open(os.path.join(self.fake.state, "status.json"), encoding="utf-8") as f:
                data = json.load(f)
            data["BackendState"] = "Stopped"
            put(self.fake, "status.json", data)
            self.start()
            self.assertEqual(self.status(), status("off", 0, "Tailscale is not running"))

        def test_C25_a_failed_setup_step_is_the_reason_for_the_tool_and_bare_command(self):
            put(self.fake, "serve.json", serve_config(self.port, funnel=True))
            adapter = self.start()
            self.assertIs(self.run_(adapter.connect()), False)
            self.assertIsNotNone(adapter.setup_step)
            sent = []

            async def record(*a, **k):
                sent.append(a)

            with mock.patch.object(self.plugin, "send_button", record):
                self.assertEqual(self.tool(), {"ok": False, "result": OFF % "setup needed"})
                self.assertEqual(self.reply(raw=""), OFF % "setup needed")
            self.assertEqual(sent, [])

        def test_C25_the_usage_line_names_setup(self):
            self.start()
            self.assertEqual(self.reply(raw="bogus"), USAGE)

        def test_C26_only_the_two_read_commands_are_ever_run(self):
            put(self.fake, "serve.json", mapping({443: 3000}))
            self.start()
            for raw in ("setup", "status", "on", "off", "on", ""):
                self.reply(raw=raw)
            self.tool()
            put(self.fake, "serve.json", serve_config(self.port))
            self.start()
            for raw in ("setup", "status", "off", "status", "setup", "on", "status"):
                self.reply(raw=raw)
            self.start(allow=None)
            self.reply(424242, raw="setup")
            self.reply(424242, raw="status")
            tails = [c["argv"][1:] for c in self.fake.calls()]
            self.assertGreater(len(tails), 10)
            for tail in tails:
                self.assertIn(tail, (["status", "--json", "--peers=false"], ["serve", "status", "--json"]))
                self.assertFalse(set(tail) & {"funnel", "reset", "--bg", "set", "up", "down", "logout"})

        def _timed_status(self):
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
                    text = await self.say(raw="status")
                finally:
                    task.cancel()
                return text, time.monotonic() - before

            text, took = self.run_(both())
            return text, took, max(lates, default=0.0)

        def test_C27_status_with_a_hanging_tailscale_does_not_block_the_chat(self):
            put(self.fake, "mode", "hang")
            self.start()
            text, took, late = self._timed_status()
            self.assertEqual(text, status("off", 0, "Tailscale did not answer"))
            self.assertLess(took, 6.0)
            self.assertLess(late, 0.5)

        def test_C27_status_has_its_own_time_bound(self):
            self.start()
            release = threading.Event()
            self.addCleanup(release.set)
            self.tsd.discover = lambda *a, **k: release.wait(20)
            text, took, late = self._timed_status()
            self.assertEqual(text, status("off", 0, "Tailscale did not answer"))
            self.assertLess(took, 9.0)
            self.assertLess(late, 0.5)


if __name__ == "__main__":
    unittest.main()
