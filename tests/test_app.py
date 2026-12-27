"""The agent tool `tapglass_app`: a lasting Telegram button for a web app this machine serves over Tailscale
(checks A1, A3-A13), and the
command `/tapglass app PORT` (D1-D8, called as Hermes' gateway calls it)
and `/tapglass app` with no port (E1-E9, E11; E10 is in test_discover). Real path: the handler called as Hermes calls it (session set) against the fake `tailscale`,
with the captured `tests/fixtures/tailscale` files (A13); `hermes plugins validate` runs in the CI `hermes` job."""
import asyncio
import collections
import contextlib
import importlib.util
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
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tests"))
from test_send import L  # noqa: E402
from test_adapter import Ctx, load_plugin  # noqa: E402
from test_discover import Fake  # noqa: E402
from test_setup import put, serve_config  # noqa: E402
from test_setup_command import mapping  # noqa: E402
import hermes_constants  # noqa: E402
from gateway import session_context  # noqa: E402
from gateway.config import PlatformConfig  # noqa: E402

POSIX = os.name == "posix"
HOST = "machine.example.ts.net"

APP_OK = ("App button sent. It stays in this chat: tapping it opens the app for as long as the app runs and "
          "Tailscale Serve shares it.")
APP_ARGS = "Give exactly one argument: port, the local port (1 to 65535) your app listens on. Never a URL or host."
APP_SELF = "No button: port %d is the Tapglass viewer. Use tapglass_page for a page."
APP_OFF = "No button: Tapglass is off. Send /tapglass on first."
APP_SERVE = "No button: Tailscale Serve does not point at port %d.\n%s\nThen ask again."
APP_NO_HTTPS = ("No button: Tailscale Serve does not point at port %d, and 443, 8443 and 10000 are used. Share it on "
                "another HTTPS port with tailscale serve, then ask again.")
APP_FUNNEL = ("No button: Funnel is on for this address. Tapglass sends buttons only for apps private to your "
              "tailnet.")
APP_STEP = "No button: %s. See docs/TROUBLESHOOTING.md."
APP_USAGE = "Usage: /tapglass app PORT, the local port (1 to 65535) your app listens on."
USAGE = "Usage: /tapglass [list|open NAME|restore NAME [N]|delete NAME|menu on|menu off|on|off|status|setup|app PORT]."
ARGS_HINT = "[list|open NAME|restore NAME [N]|delete NAME|menu on|menu off|on|off|status|setup|app PORT]"
SENTENCE = ("Call it as soon as the app listens, before reading code or docs: it checks everything itself and its "
            "reply says what is missing.")
APP_NOT_CONNECTED = "No button: Telegram is not connected yet. Ask again in a moment."
BUTTON = "Open app on port %d"
UNKNOWN = "Delivery unknown (%s). The button may have arrived: check the chat before asking again."
PROFILE = "Tapglass runs only in this gateway's main profile."
APP_NONE = ("No button: Tailscale Serve shares no app on this machine. Only a local port shared at / counts, never "
            "the Tapglass viewer. To see what one port needs, send /tapglass app PORT.")
APP_LINE = "Port %d: %s"
APP_MORE = "No button for ports %s: at most 5 at a time. Send /tapglass app PORT for each."
READS = (["status", "--json", "--peers=false"], ["serve", "status", "--json"])
Listed = collections.namedtuple("Listed", "ports step")
RUN = {
    "linux": "As an administrator (root), run:\ntailscale serve --bg --https=%d %d",
    "darwin": "Run (as an administrator if it is refused):\ntailscale serve --bg --https=%d %d",
    "win32": "In an Administrator terminal, run:\ntailscale serve --bg --https=%d %d",
}


class AppCtx(Ctx):
    def __init__(self, settings):
        super().__init__(settings)
        self.tools, self.commands, self.command_kwargs = {}, {}, {}

    def register_tool(self, name, toolset, schema, handler, **kwargs):
        self.tools[name] = dict(toolset=toolset, schema=schema, handler=handler, **kwargs)

    def register_command(self, name, handler, **kwargs):
        self.commands[name] = handler
        self.command_kwargs[name] = kwargs


if POSIX:
    class App(L):
        def setUp(self):
            super().setUp()
            self.addCleanup(session_context.SESSION.clear)
            self.session(7)
            self.fake = Fake(self)
            self.U = 3001 if self.port == 3000 else 3000
            self.serve(mapping({443: self.U}))

        def serve(self, config):
            put(self.fake, "serve.json", config)

        def session(self, user, chat=None, chat_type="dm", platform="telegram"):
            session_context.SESSION.clear()
            session_context.SESSION.update(HERMES_SESSION_PLATFORM=platform, HERMES_SESSION_CHAT_TYPE=chat_type,
                                           HERMES_SESSION_CHAT_ID=str(chat or user),
                                           HERMES_SESSION_USER_ID=str(user))

        def start(self, *, connect=True, **change):
            """Register, build the adapter, connect it on the gateway loop. The set origin and `ts_login: none`
            mean the viewer itself never runs `tailscale`, so every recorded call is the tool's."""
            settings = dict({"tailscale": self.fake.W, "ts_login": "none"}, **change)
            self.ctx = AppCtx(self.settings(**settings))
            self.plugin = load_plugin()
            self.plugin.register(self.ctx)
            self.adapter_ = self.ctx.platforms[0]["adapter_factory"](PlatformConfig())
            self.addCleanup(lambda: self.on_x(self.adapter_.disconnect()))
            if connect:
                self.assertIs(self.on_x(self.adapter_.connect()), True)
            self.connect_telegram()

        def on_x(self, coroutine):
            return asyncio.run_coroutine_threadsafe(coroutine, self.x).result(15)

        def app(self, args):
            self.assertIn("tapglass_app", self.ctx.tools, "the tool is not registered")
            return json.loads(self.run_(self.ctx.tools["tapglass_app"]["handler"](args)))

        def command(self, raw, user=7, chat=None, chat_type="dm", platform="telegram", source=True):
            """The handler as the gateway calls it: all four keywords, on the gateway loop, no session env."""
            caller = types.SimpleNamespace(platform=types.SimpleNamespace(value=platform), chat_type=chat_type,
                                           chat_id=str(chat or user), user_id=str(user)) if source else None
            saved = dict(session_context.SESSION)
            session_context.SESSION.clear()
            try:
                return self.on_x(self.ctx.commands["tapglass"](raw, source=caller, session_id="", session_key="",
                                                               platform=platform))
            finally:
                session_context.SESSION.update(saved)

        def buttons(self):
            """(chat, message text, button label, url) per message sent."""
            out = []
            for _, chat_id, text, markup in self.bot.sent:
                button = markup.args[0][0][0]
                out.append((chat_id, text, button.args[0], button.kwargs["web_app"].kwargs["url"]))
            return out

        def assert_sent(self, args, url):
            before = len(self.bot.sent)
            self.assertEqual(self.app(args), {"ok": True, "result": APP_OK})
            text = BUTTON % args["port"]
            self.assertEqual(self.buttons()[before:], [(7, text, text, url)])

        def assert_refused(self, args, result, tailscale=None):
            sent, calls = len(self.bot.sent), len(self.fake.calls())
            self.assertEqual(self.app(args), {"ok": False, "result": result})
            self.assertEqual(len(self.bot.sent), sent, "a button was sent")
            if tailscale is False:
                self.assertEqual(len(self.fake.calls()), calls, "tailscale was run")

        def test_A1_a_shared_port_gets_one_button(self):
            self.start()
            self.assert_sent({"port": self.U}, "https://%s/" % HOST)
            self.serve(mapping({8443: self.U}))
            self.assert_sent({"port": self.U}, "https://%s:8443/" % HOST)
            self.serve(mapping({8443: self.U, 443: self.U}))
            self.assert_sent({"port": self.U}, "https://%s/" % HOST)
            self.on_x(self.adapter_.disconnect())                    # built, not listening, no off marker
            self.assert_sent({"port": self.U}, "https://%s/" % HOST)

        def test_A3_an_unshared_port_gets_the_serve_line(self):
            self.start()
            other = self.U + 7
            self.serve(mapping({443: other}))
            for system, line in RUN.items():
                with self.subTest(system=system):
                    self.plugin._OS = system
                    self.assert_refused({"port": self.U}, APP_SERVE % (self.U, line % (8443, self.U)))
            self.plugin._OS = "linux"
            foreground = mapping({443: other})
            foreground["Foreground"] = {"abc": mapping({8443: self.U})}
            subpath = mapping({443: other, 8443: self.U})
            key = "%s:8443" % HOST
            subpath["Web"][key]["Handlers"] = {"/x": subpath["Web"][key]["Handlers"]["/"]}
            for name, config in (("foreground", foreground), ("path", subpath)):
                with self.subTest(config=name):
                    self.serve(config)
                    self.assert_refused({"port": self.U},
                                        APP_SERVE % (self.U, RUN["linux"] % (10000, self.U)))
            tails = [c["argv"][1:] for c in self.fake.calls()]
            self.assertTrue(tails)
            for tail in tails:
                self.assertIn(tail, (["status", "--json", "--peers=false"], ["serve", "status", "--json"]))

        def test_A4_no_free_https_port(self):
            self.start()
            self.serve(mapping({443: self.U + 1, 8443: self.U + 2, 10000: self.U + 3}))
            self.assert_refused({"port": self.U}, APP_NO_HTTPS % self.U)

        def test_A5_funnel_on_the_app_refuses_and_elsewhere_does_not(self):
            self.start()
            self.serve(serve_config(self.U, funnel=True))
            self.assert_refused({"port": self.U}, APP_FUNNEL)
            config = mapping({8443: self.U, 10000: self.U + 1})
            config["AllowFunnel"] = {"%s:10000" % HOST: True}
            self.serve(config)
            self.assert_sent({"port": self.U}, "https://%s:8443/" % HOST)

        def test_A6_a_discovery_problem_refuses(self):
            self.start()
            for mode, step in (("fail", "Tailscale status could not be read"),
                               ("hang", "Tailscale did not answer")):
                with self.subTest(mode=mode):
                    self.fake.mode(mode)
                    began = time.monotonic()
                    self.assert_refused({"port": self.U}, APP_STEP % step)
                    self.assertLess(time.monotonic() - began, 10)
            self.fake.mode("ok")
            put(self.fake, "status.json", {"BackendState": "Stopped", "Self": {}})
            self.assert_refused({"port": self.U}, APP_STEP % "Tailscale is not running")
            self.on_x(self.adapter_.disconnect())
            self.start(connect=False, tailscale="relative/path")
            self.assert_refused({"port": self.U}, APP_STEP % "config tailscale", tailscale=False)

        def test_A7_only_one_integer_port_is_accepted(self):
            self.start()
            self.plugin._OS = "linux"  # the expected advice below is the Linux one, on every system
            U, P = self.U, self.port
            bad = [{"port": True}, {"port": "3000"}, {"port": 3000.0}, {"port": 0}, {"port": 65536}, {"port": -1},
                   {"port": None}, {}, {"port": U, "host": "x"}, {"url": "https://example.org"}, [U]]
            for args in bad:
                with self.subTest(args=args):
                    self.assert_refused(args, APP_ARGS, tailscale=False)
            rng = random.Random(20261212)

            def value():
                pick = rng.random()
                if pick < 0.1:
                    return U
                if pick < 0.2:
                    return P
                return rng.choice([lambda: rng.randint(-5, 70000), lambda: rng.random() < 0.5,
                                   lambda: float(rng.randint(1, 65535)), lambda: str(rng.randint(1, 65535)),
                                   lambda: None, lambda: [U]])()

            seen = set()
            for number in range(200):
                if rng.random() < 0.2:
                    args = {"port": value()}
                elif rng.random() < 0.2:
                    args = rng.choice([None, 7, "3000", [U], True, 1.5])
                else:
                    keys = rng.sample(["port", "url", "host", "html"], rng.randint(0, 3))
                    args = {key: value() for key in keys}
                n = args.get("port") if isinstance(args, dict) and set(args) == {"port"} else None
                valid = type(n) is int and 1 <= n <= 65535
                with self.subTest(number=number, args=args):
                    if not valid:
                        seen.add("args")
                        self.assert_refused(args, APP_ARGS, tailscale=False)
                    elif n == P:
                        seen.add("self")
                        self.assert_refused(args, APP_SELF % P, tailscale=False)
                    elif n == U:
                        seen.add("sent")
                        self.assert_sent(args, "https://%s/" % HOST)
                    else:
                        seen.add("serve")
                        self.assert_refused(args, APP_SERVE % (n, RUN["linux"] % (8443, n)))
            self.assertEqual(seen, {"args", "self", "sent", "serve"})

        def test_A8_the_viewer_port_is_refused(self):
            self.start()
            self.serve(mapping({443: self.port}))
            self.assert_refused({"port": self.port}, APP_SELF % self.port, tailscale=False)

        def test_A9_off_refuses_until_on(self):
            self.start()
            self.command("off")
            self.assert_refused({"port": self.U}, APP_OFF, tailscale=False)
            self.assertEqual(self.command("on"), "Viewer on.")
            self.assert_sent({"port": self.U}, "https://%s/" % HOST)

        def test_A10_the_same_callers_as_a_page(self):
            self.start()
            for who, result in (
                    (dict(user=8), "Not allowed."),
                    (dict(user=7, chat=-100, chat_type="group"), "Tapglass launch works only in a private chat."),
                    (dict(user=7, platform="cli"), "Tapglass launch works only from a Telegram private chat.")):
                with self.subTest(who=who):
                    self.session(**who)
                    self.assert_refused({"port": self.U}, result, tailscale=False)
            self.session(7)
            self.on_x(self.adapter_.disconnect())
            self.start(allow=None, connect=False)
            self.assert_refused({"port": self.U}, "Not allowed.", tailscale=False)
            self.addCleanup(setattr, hermes_constants, "ROUTING_HOME", None)
            hermes_constants.ROUTING_HOME = os.path.join(self.tmp, "main")
            self.start(connect=False)
            self.assert_refused({"port": self.U}, PROFILE, tailscale=False)

        def test_A11_the_tool_is_declared_and_takes_only_a_port(self):
            self.start(connect=False)
            self.assertEqual(list(self.ctx.tools), ["tapglass_page", "tapglass_app"])
            tool = self.ctx.tools["tapglass_app"]
            self.assertEqual((tool["toolset"], tool["is_async"], tool["schema"]["name"]),
                             ("tapglass", True, "tapglass_app"))
            parameters = json.loads(json.dumps(tool["schema"]["parameters"]))
            parameters["properties"].get("port", {}).pop("description", None)
            self.assertEqual(parameters, {"type": "object",
                                          "properties": {"port": {"type": "integer", "minimum": 1,
                                                                  "maximum": 65535}},
                                          "required": ["port"], "additionalProperties": False})
            with open(os.path.join(ROOT, "plugin.yaml"), encoding="utf-8") as f:
                self.assertIn("\nprovides_tools:\n  - tapglass_page\n  - tapglass_app\n", f.read())

        def test_A12_the_tailnet_name_is_in_no_reply_or_log(self):
            self.start()
            records, lock = [], threading.Lock()

            class Keep(logging.Handler):
                def emit(self, record):
                    with lock:
                        records.append(logging.Formatter().format(record))

            keep, root = Keep(logging.DEBUG), logging.getLogger()
            level, send, bound = root.level, self.bot.send_message, self.plugin._bound
            root.addHandler(keep)
            root.setLevel(logging.DEBUG)
            self.addCleanup(root.setLevel, level)
            self.addCleanup(root.removeHandler, keep)

            async def raising(chat_id, text, reply_markup=None):
                raise RuntimeError(reply_markup.args[0][0][0].kwargs["web_app"].kwargs["url"])

            err, replies = io.StringIO(), []
            with contextlib.redirect_stderr(err):
                replies.append(self.app({"port": self.U}))
                self.bot.send_message = raising
                replies.append(self.app({"port": self.U}))
                self.bot.send_message = send
                self.plugin._bound = None
                replies.append(self.app({"port": self.U}))
            self.plugin._bound = bound
            self.assertEqual(replies, [{"ok": True, "result": APP_OK},
                                       {"ok": False, "result": UNKNOWN % "RuntimeError"},
                                       {"ok": False, "result": APP_NOT_CONNECTED}])
            written = json.dumps(replies) + "\n".join(records) + err.getvalue()
            for secret in (HOST, "ts.net", "Traceback"):
                self.assertNotIn(secret, written)

        def test_A13_the_captured_tailscale_output_maps_to_its_https_port(self):
            self.fake = Fake(self)                                   # the fixtures, unmodified
            self.start()
            self.assert_sent({"port": 49374}, "https://machine.example.ts.net:10000/")

        def test_B3_funnel_on_a_second_mapping_refuses_the_tool_and_setup(self):
            self.start()

            def twice(port):
                config = mapping({443: port, 8443: port})
                config["AllowFunnel"] = {"%s:8443" % HOST: True}
                return config

            self.serve(twice(self.U))
            self.assert_refused({"port": self.U}, APP_FUNNEL)
            self.serve(twice(self.port))
            self.assertEqual(self.command("setup"),
                             "Tapglass setup.\n1. Funnel is on for this address. See docs/TROUBLESHOOTING.md.\n"
                             "2. Then send /tapglass setup again.")

        def command_sends(self, raw, port, url):
            before = len(self.bot.sent)
            self.assertEqual(self.command(raw), APP_OK)
            self.assertEqual(self.buttons()[before:], [(7, BUTTON % port, BUTTON % port, url)])

        def command_refused(self, raw, result, tailscale=None, **who):
            sent, calls = len(self.bot.sent), len(self.fake.calls())
            self.assertEqual(self.command(raw, **who), result)
            self.assertEqual(len(self.bot.sent), sent, "a button was sent")
            if tailscale is False:
                self.assertEqual(len(self.fake.calls()), calls, "tailscale was run")

        def test_D1_the_command_sends_the_app_button(self):
            self.start()
            raw = "app %d" % self.U
            self.command_sends(raw, self.U, "https://%s/" % HOST)
            self.serve(mapping({8443: self.U}))
            self.command_sends(raw, self.U, "https://%s:8443/" % HOST)
            self.on_x(self.adapter_.disconnect())
            self.fake = Fake(self)                                   # the captured fixtures, unmodified
            self.start()
            self.command_sends("app 49374", 49374, "https://machine.example.ts.net:10000/")
            tails = [c["argv"][1:] for c in self.fake.calls()]
            self.assertTrue(tails)
            for tail in tails:
                self.assertIn(tail, (["status", "--json", "--peers=false"], ["serve", "status", "--json"]))

        def test_D2_the_command_refuses_with_the_same_texts_as_the_tool(self):
            self.start()
            self.plugin._OS = "linux"
            U, P = self.U, self.port
            funnel_two = mapping({443: U, 8443: U})
            funnel_two["AllowFunnel"] = {"%s:8443" % HOST: True}

            def both(port, result, tailscale=None):
                self.command_refused("app %d" % port, result, tailscale=tailscale)
                self.assert_refused({"port": port}, result, tailscale=tailscale)

            for name, config, result in (
                    ("a", mapping({443: U + 7}), APP_SERVE % (U, RUN["linux"] % (8443, U))),
                    ("b", mapping({443: U + 1, 8443: U + 2, 10000: U + 3}), APP_NO_HTTPS % U),
                    ("c", serve_config(U, funnel=True), APP_FUNNEL),
                    ("d", funnel_two, APP_FUNNEL)):
                with self.subTest(name):
                    self.serve(config)
                    both(U, result)
            self.serve(mapping({443: U}))
            with self.subTest("e"):
                self.fake.mode("fail")
                both(U, APP_STEP % "Tailscale status could not be read")
            with self.subTest("f"):
                self.fake.mode("hang")
                began = time.monotonic()
                self.command_refused("app %d" % U, APP_STEP % "Tailscale did not answer")
                self.assertLess(time.monotonic() - began, 10)
                self.assert_refused({"port": U}, APP_STEP % "Tailscale did not answer")
            self.fake.mode("ok")
            with self.subTest("h"):
                self.serve(mapping({443: P}))
                both(P, APP_SELF % P, tailscale=False)
            self.serve(mapping({443: U}))
            with self.subTest("i"):
                self.command("off")
                both(U, APP_OFF, tailscale=False)
                self.assertEqual(self.command("on"), "Viewer on.")
                self.command_sends("app %d" % U, U, "https://%s/" % HOST)
                self.assert_sent({"port": U}, "https://%s/" % HOST)
            with self.subTest("j"):
                send = self.bot.send_message

                async def raising(chat_id, text, reply_markup=None):
                    raise RuntimeError(reply_markup.args[0][0][0].kwargs["web_app"].kwargs["url"])

                self.bot.send_message = raising
                both(U, UNKNOWN % "RuntimeError")
                self.bot.send_message = send
            with self.subTest("k"):
                bound, self.plugin._bound = self.plugin._bound, None
                both(U, APP_NOT_CONNECTED)
                self.plugin._bound = bound
            with self.subTest("g"):
                self.on_x(self.adapter_.disconnect())
                self.start(connect=False, tailscale="relative/path")
                both(U, APP_STEP % "config tailscale", tailscale=False)

        def test_D3_E9_the_checks_and_the_send_exist_once(self):
            text = read("__init__.py")
            names = dict.fromkeys(("_APP_OK", "_APP_SELF", "_APP_OFF", "_APP_SERVE", "_APP_NO_HTTPS",
                                   "_APP_FUNNEL", "_APP_NOT_CONNECTED", "_APP_BUTTON", "_APP_ARGS", "_APP_USAGE",
                                   "_APP_NONE", "_APP_LINE", "_APP_MORE"), 2)
            names["_APP_OFF"] = 3
            names["_APP_STEP"] = 7
            found = {name: len(re.findall(r"(?<![A-Za-z0-9_])%s(?![A-Za-z0-9_])" % name, text)) for name in names}
            self.assertEqual(found, names)
            self.assertEqual((text.count("tsdiscover.discover,"), text.count("core.check_caller(")), (3, 4))
            self.assertEqual([text.count(part) for part in ("_app_button(", "send_button(", "tsdiscover.served,")],
                             [4, 3, 1])

        def test_D4_only_one_plain_port_is_accepted(self):
            self.start()
            self.plugin._OS = "linux"
            U, P = self.U, self.port
            wide = "".join(chr(0xFF10 + int(d)) for d in "3000")
            bad = ["app abc", "app 0", "app 65536", "app -1", "app +3000", "app 3000.0", "app 0x10",
                   "app 1e3", "app 999999", "app 3000 4000", "app https://example.org", "app %s:3000" % HOST,
                   "app " + wide, "app " + "9" * 5000]
            for raw in bad:
                with self.subTest(raw=raw[:40]):
                    self.command_refused(raw, APP_USAGE, tailscale=False)
            self.command_refused("app3000", USAGE, tailscale=False)
            for raw in ("app 0%d" % U, "app\t%d " % U):
                with self.subTest(raw=raw):
                    self.command_sends(raw, U, "https://%s/" % HOST)
            rng = random.Random(20261214)

            def token():
                pick = rng.random()
                n = U if pick < 0.1 else P if pick < 0.2 else rng.randint(-5, 70000)
                return rng.choice([
                    lambda: str(n), lambda: "0" * rng.randint(1, 2) + str(n),
                    lambda: rng.choice("+-") + str(n), lambda: "%d.0" % n,
                    lambda: "".join(chr(0xFF10 + int(c)) if c.isdigit() else c for c in str(n)),
                    lambda: "0x%x" % n, lambda: "https://example.org", lambda: "host:%d" % n,
                    lambda: "".join(rng.choice("abcdefghijklmnopqrstuvwxyz") for _ in range(rng.randint(1, 8)))])()

            def gap():
                return "".join(rng.choice(" \t\n") for _ in range(rng.randint(1, 2)))

            seen = set()
            for number in range(300):
                raw = "app" + gap() + gap().join(token() for _ in range(rng.randint(0, 3)))
                tokens = raw.split()[1:]
                valid = len(tokens) == 1 and re.fullmatch(r"[0-9]{1,5}", tokens[0]) is not None \
                    and 1 <= int(tokens[0]) <= 65535
                n = int(tokens[0]) if valid else None
                with self.subTest(number=number, raw=raw):
                    if not tokens:                                   # no port: the list, here one app
                        seen.add("listed")
                        self.command_sends(raw, U, "https://%s/" % HOST)
                    elif not valid:
                        seen.add("usage")
                        self.command_refused(raw, APP_USAGE, tailscale=False)
                    elif n == P:
                        seen.add("self")
                        self.command_refused(raw, APP_SELF % P, tailscale=False)
                    elif n == U:
                        seen.add("sent")
                        self.command_sends(raw, U, "https://%s/" % HOST)
                    else:
                        seen.add("serve")
                        self.command_refused(raw, APP_SERVE % (n, RUN["linux"] % (8443, n)))
            self.assertEqual(seen, {"listed", "usage", "self", "sent", "serve"})

        def test_D5_the_command_takes_the_same_callers_as_setup_refuses(self):
            self.start()
            raw = "app %d" % self.U
            self.assertEqual(self.command(raw), APP_OK)             # guard: user 7 in private
            private = "Tapglass launch works only in a private chat."
            telegram = "Tapglass launch works only from a Telegram private chat."
            for who, result in ((dict(user=8), "Not allowed."),
                                (dict(user=7, chat=-100, chat_type="group"), private),
                                (dict(user=7, platform="discord"), telegram),
                                (dict(source=False), "Not allowed.")):
                with self.subTest(who=who):
                    self.command_refused(raw, result, tailscale=False, **who)
            self.on_x(self.adapter_.disconnect())
            self.start(allow=None, connect=False)
            self.command_refused(raw, "Not allowed.", tailscale=False, user=424242)
            self.addCleanup(setattr, hermes_constants, "ROUTING_HOME", None)
            hermes_constants.ROUTING_HOME = os.path.join(self.tmp, "main")
            self.start(connect=False)
            self.command_refused(raw, PROFILE, tailscale=False)

        def test_D6_the_usage_line_and_hint_name_app(self):
            self.start(connect=False)
            self.assertEqual(self.command("bogus"), USAGE)
            self.assertEqual(self.ctx.command_kwargs["tapglass"]["args_hint"], ARGS_HINT)

        def test_D7_the_tool_description_says_to_call_it_first(self):
            self.start(connect=False)
            schema = self.ctx.tools["tapglass_app"]["schema"]
            for phrase in (SENTENCE, "never a URL or host", "The button stays in the chat."):
                with self.subTest(phrase=phrase):
                    self.assertIn(phrase, schema["description"])
            self.assertEqual(schema["parameters"],
                             {"type": "object", "additionalProperties": False, "required": ["port"],
                              "properties": {"port": {"type": "integer", "minimum": 1, "maximum": 65535}}})

        def listed(self, raw, reply, sent, calls=None, **who):
            """Send `raw`; the reply, the (local port, URL) buttons in order, and the Tailscale reads."""
            before, ran = len(self.bot.sent), len(self.fake.calls())
            self.assertEqual(self.command(raw, **who), reply)
            self.assertEqual(self.buttons()[before:], [(7, BUTTON % p, BUTTON % p, url) for p, url in sent])
            tails = [c["argv"][1:] for c in self.fake.calls()[ran:]]
            for tail in tails:
                self.assertIn(tail, READS)
            if calls is not None:
                self.assertEqual(len(tails), calls)

        def url(self, https=443):
            return "https://%s%s/" % (HOST, "" if https == 443 else ":%d" % https)

        def test_E1_one_app_gets_its_button_with_no_port(self):
            self.start()
            U = self.U
            for raw in ("app", "app ", "app\t"):
                with self.subTest(raw=raw):
                    self.listed(raw, APP_OK, [(U, self.url())], calls=4)
            self.serve(mapping({443: U, 8443: U}))
            self.listed("app", APP_OK, [(U, self.url())], calls=4)
            self.assertEqual(len(self.bot.sent), 4, "one button per command")

        def test_E2_several_apps_come_lowest_port_first(self):
            self.start()
            U = self.U
            self.assertNotIn(self.port, (U, U + 1, U + 2))
            self.serve(mapping({10000: U, 443: U + 2, 8443: U + 1}))
            reply = "\n".join(APP_LINE % (p, APP_OK) for p in (U, U + 1, U + 2))
            self.listed("app", reply, [(U, self.url(10000)), (U + 1, self.url(8443)), (U + 2, self.url())], calls=8)
            self.on_x(self.adapter_.disconnect())
            self.fake = Fake(self)                                   # the captured fixtures, unmodified
            self.start()
            self.assertNotIn(self.port, (8795, 49374))
            reply = APP_LINE % (8795, APP_OK) + "\n" + APP_LINE % (49374, APP_OK)
            self.listed("app", reply, [(8795, "https://machine.example.ts.net:8443/"),
                                       (49374, "https://machine.example.ts.net:10000/")])

        def test_E3_what_is_not_an_app_is_not_listed(self):
            self.start()
            U = self.U
            key = "%s:443" % HOST

            def proxy(value):
                config = mapping({443: U})
                config["Web"][key]["Handlers"] = {"/": {"Proxy": value}}
                return config

            def handlers(value):
                config = mapping({443: U})
                config["Web"][key]["Handlers"] = value
                return config

            other = mapping({443: U})
            other["Web"] = {"other.example.org:443": other["Web"][key]}
            plain = mapping({443: U})
            plain["TCP"] = {"443": {}}
            configs = {"empty": {}, "viewer": mapping({443: self.port}),
                       "path": handlers({"/x": {"Proxy": "http://127.0.0.1:%d" % U}}),
                       "insecure": proxy("https+insecure://127.0.0.1:%d" % U),
                       "lan": proxy("http://192.168.1.5:%d" % U), "v6": proxy("http://[::1]:%d" % U),
                       "text": handlers({"/": {"Text": "hi"}}), "files": handlers({"/": {"Path": "/srv/www"}}),
                       "foreground": {"Foreground": {"abc": mapping({8443: U})}},
                       "tcp": {"TCP": {"2222": {"TCPForward": "127.0.0.1:22"}}},
                       "other host": other, "not https": plain}
            for name, config in configs.items():
                with self.subTest(name):
                    self.serve(config)
                    self.listed("app", APP_NONE, [], calls=2)
            self.assertEqual(self.bot.sent, [], "a button was sent")

        def test_E4_the_viewer_is_left_out(self):
            self.start()
            self.serve(mapping({443: self.port, 8443: self.U}))
            self.listed("app", APP_OK, [(self.U, self.url(8443))], calls=4)
            self.assertEqual([b[2] for b in self.buttons()], [BUTTON % self.U])

        def test_E5_every_listed_port_passes_the_port_checks(self):
            self.start()
            self.plugin._OS = "linux"
            U = self.U
            self.assertNotIn(self.port, (U, U + 1, U + 9))
            funnel = mapping({443: U, 8443: U + 1})
            funnel["AllowFunnel"] = {"%s:8443" % HOST: True}
            self.serve(funnel)
            self.listed("app", APP_LINE % (U, APP_OK) + "\n" + APP_LINE % (U + 1, APP_FUNNEL), [(U, self.url())])
            self.serve(serve_config(U, funnel=True))
            self.listed("app", APP_FUNNEL, [])
            self.serve(mapping({443: U}))
            tsd = sys.modules[self.plugin.__name__ + ".tapglass.tsdiscover"]
            with mock.patch.object(tsd, "served", lambda setting: Listed([U, U + 9], None), create=True):
                gone = APP_SERVE % (U + 9, RUN["linux"] % (8443, U + 9))
                self.listed("app", APP_LINE % (U, APP_OK) + "\n" + APP_LINE % (U + 9, gone), [(U, self.url())])
            self.serve(mapping({443: U, 8443: U + 1}))
            send = self.bot.send_message

            async def raising(chat_id, text, reply_markup=None):
                raise RuntimeError(reply_markup.args[0][0][0].kwargs["web_app"].kwargs["url"])

            self.bot.send_message = raising
            lost = UNKNOWN % "RuntimeError"
            self.listed("app", APP_LINE % (U, lost) + "\n" + APP_LINE % (U + 1, lost), [])
            self.bot.send_message = send
            bound, self.plugin._bound = self.plugin._bound, None
            self.listed("app", APP_LINE % (U, APP_NOT_CONNECTED) + "\n" + APP_LINE % (U + 1, APP_NOT_CONNECTED), [])
            self.plugin._bound = bound

        def test_E6_at_most_five_buttons(self):
            self.start()
            P = self.port
            self.assertTrue(10 < P < 65000)
            ports = [p for p in range(20001, 20020) if p != P][:7]
            https = [443, 8443, 10000, 4431, 4432, 4433, 4434]
            order = [2, 5, 0, 3, 1, 6, 4]                             # shuffled: neither order follows the other

            def check(local, extra=None):
                shares = {https[i]: local[i] for i in order if i < len(local)}
                if extra is not None:
                    shares[4435] = extra
                self.serve(mapping(shares))
                first = local[:5]
                reply = "\n".join(APP_LINE % (p, APP_OK) for p in first)
                if local[5:]:
                    reply += "\n" + APP_MORE % ", ".join(str(p) for p in local[5:])
                self.listed("app", reply, [(p, self.url(https[local.index(p)])) for p in first], calls=12)

            with self.subTest("seven"):
                check(ports)
            with self.subTest("five"):
                check(ports[:5])
            with self.subTest("six and the viewer"):
                check([P - 2, P - 1, P + 1, P + 2, P + 3, P + 4], extra=P)

        def test_E7_off_and_tailscale_problems_send_nothing(self):
            self.start()
            U = self.U
            self.command("off")
            self.listed("app", APP_OFF, [], calls=0)
            self.assertEqual(self.command("on"), "Viewer on.")
            self.listed("app", APP_OK, [(U, self.url())])
            for mode, step in (("fail", "Tailscale status could not be read"), ("hang", "Tailscale did not answer"),
                               ("garbage", "Tailscale status could not be read")):
                with self.subTest(mode=mode):
                    self.fake.mode(mode)
                    began = time.monotonic()
                    self.listed("app", APP_STEP % step, [])
                    self.assertLess(time.monotonic() - began, 10)
            self.fake.mode("ok")
            put(self.fake, "status.json", {"BackendState": "Stopped", "Self": {}})
            self.listed("app", APP_STEP % "Tailscale is not running", [])
            self.on_x(self.adapter_.disconnect())
            self.start(connect=False, tailscale="relative/path")
            self.listed("app", APP_STEP % "config tailscale", [], calls=0)

        def test_E8_the_list_takes_the_same_callers(self):
            self.start()
            self.assertEqual(self.command("app"), APP_OK)            # guard: user 7 in private
            for who, result in ((dict(user=8), "Not allowed."),
                                (dict(user=7, chat=-100, chat_type="group"),
                                 "Tapglass launch works only in a private chat."),
                                (dict(user=7, platform="discord"),
                                 "Tapglass launch works only from a Telegram private chat."),
                                (dict(source=False), "Not allowed.")):
                with self.subTest(who=who):
                    self.listed("app", result, [], calls=0, **who)
            self.on_x(self.adapter_.disconnect())
            self.start(allow=None, connect=False)
            self.listed("app", "Not allowed.", [], calls=0, user=424242)
            self.addCleanup(setattr, hermes_constants, "ROUTING_HOME", None)
            hermes_constants.ROUTING_HOME = os.path.join(self.tmp, "main")
            self.start(connect=False)
            self.listed("app", PROFILE, [], calls=0)

    for _name in [n for n in dir(L) if n.startswith("test_L")]:      # inherit the fixture, not the L tests
        setattr(App, _name, None)
del L


def read(path):
    with open(os.path.join(ROOT, path), encoding="utf-8") as f:
        return f.read()


def flat(text):
    return " ".join(text.split())


def section(text, heading):
    parts = text.split("\n## " + heading + "\n", 1)
    return parts[1].split("\n## ", 1)[0] if len(parts) == 2 else ""


class AppDocs(unittest.TestCase):
    def test_B4_the_docs_say_what_an_app_button_is_and_is_not(self):
        for path, heading, phrases in (
                ("docs/USAGE.md", "Apps", ("`tapglass_app`", "Open app on port", "stays in the chat",
                                           "any device your tailnet admits", "without Telegram", "`/tapglass off`",
                                           "127.0.0.1", "tailscale serve --https=PORT off")),
                ("SECURITY.md", "Apps", ("not sandboxed", "initData", "any device your tailnet admits",
                                         "cannot take back", "cookies", "Funnel",
                                         "the viewer also needs the page's link")),
                ("SECURITY.md", "Tested", ("`tapglass_app`",))):
            body = flat(section(read(path), heading))
            for phrase in phrases:
                with self.subTest(path=path, phrase=phrase):
                    self.assertIn(phrase, body)
        readme = read("README.md")
        self.assertIn("`tapglass_app`", readme)
        self.assertLessEqual(len(readme.splitlines()), 70)
        rows = [line for line in read("docs/TROUBLESHOOTING.md").splitlines() if line.startswith("|")]
        firsts = [line.split("|")[1] for line in rows]
        for words in ("is the Tapglass viewer", "Tapglass is off"):
            with self.subTest(words):
                self.assertTrue(any(words in cell for cell in firsts), words)
        self.assertIn("`tapglass_app`", rows[-1])

    def test_B5_the_version_and_changelog_name_the_new_tool(self):
        plugin = read("plugin.yaml")
        self.assertIn("\nversion: 0.5.0\n", plugin)
        self.assertIn("tapglass_app", re.search(r"^description: (.*)$", plugin, re.M).group(1))
        changelog = read("CHANGELOG.md")
        self.assertEqual(re.search(r"^## .*$", changelog, re.M).group(0), "## 0.5.0 (unreleased)")
        for heading in ("\n## 0.3.0 (2026-12-13)\n", "\n## 0.2.0 (2026-12-12)\n", "\n## 0.1.0 (unreleased)\n"):
            self.assertIn(heading, changelog)
        entry = section(changelog, "0.3.0 (2026-12-13)")
        bullets = flat(" ".join(re.findall(r"^- (?:.*(?:\n  .*)*)", entry, re.M)))
        for words in ("`tapglass_app`", "not removed", "funnel"):
            with self.subTest(words):
                self.assertIn(words, bullets.replace("Funnel", "funnel"))

    def test_D8_the_docs_and_changelog_name_the_command(self):
        usage = read("docs/USAGE.md")
        firsts = [line.split("|")[1].strip() for line in usage.splitlines() if line.startswith("|")]
        self.assertIn("`/tapglass app PORT`", firsts)
        apps = flat(section(usage, "Apps"))
        for phrase in ("`/tapglass app 3000`", "same checks"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, apps)
        changelog = read("CHANGELOG.md")
        self.assertEqual(re.search(r"^## .*$", changelog, re.M).group(0), "## 0.5.0 (unreleased)")
        entry = section(changelog, "0.3.0 (2026-12-13)")
        bullets = flat(" ".join(re.findall(r"^- (?:.*(?:\n  .*)*)", entry, re.M)))
        self.assertIn("`/tapglass app PORT`", bullets)

    def test_E11_the_docs_and_changelog_name_the_list(self):
        usage = read("docs/USAGE.md")
        firsts = [line.split("|")[1].strip() for line in usage.splitlines() if line.startswith("|")]
        self.assertIn("`/tapglass app`", firsts)
        apps = flat(section(usage, "Apps"))
        for phrase in ("`/tapglass app` with no port", "one button per app", "at most 5", "shares nothing new",
                       "counts as an app"):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, apps)
        changelog = read("CHANGELOG.md")
        self.assertEqual(re.search(r"^## .*$", changelog, re.M).group(0), "## 0.5.0 (unreleased)")
        entry = section(changelog, "0.3.0 (2026-12-13)")
        bullets = flat(" ".join(re.findall(r"^- (?:.*(?:\n  .*)*)", entry, re.M)))
        self.assertIn("`/tapglass app` with no port", bullets)


class AsAPlainModule(unittest.TestCase):
    def test_E12_the_plugin_file_loads_without_a_parent_package(self):
        """pytest imports the repo's root __init__.py as a plain module: no import of our own at the top."""
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "__init__.py")
        spec = importlib.util.spec_from_file_location("tapglass_plain_module", path, submodule_search_locations=None)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertTrue(callable(module.register))


if __name__ == "__main__":
    unittest.main()
