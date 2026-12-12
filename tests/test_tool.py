"""The agent tool `tapglass_page` and the `/tapglass` command (P7-P15), with the real viewer and a stand-in bot.
Real path: P7 under a real Hermes gateway, through its tool-search bridge, runs in the `hermes` set."""
import asyncio
import contextlib
import hashlib
import hmac
import io
import json
import logging
import os
import re
import socket
import sys
import threading
import time
import types
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_adapter import Ctx, bind_error  # noqa: E402
from test_send import L  # noqa: E402
import hermes_constants  # noqa: E402
from gateway import session_context  # noqa: E402
from gateway.config import PlatformConfig  # noqa: E402

PROFILE = "Tapglass runs only in this gateway's main profile."
OK = ("Page ready. Its button is in this chat: it opens this page once, within 5 minutes. "
      "For a new button later, send /tapglass.")
OFF = "Page stored, but the viewer is not answering (%s), so no button was sent. Send /tapglass on, or see the README."
NOT_CONNECTED = "Page stored, but Telegram is not connected yet. Send /tapglass in a moment."
NONE = "No page is stored for you. Ask the agent for one."
UNKNOWN = "Delivery unknown (%s). The button may have arrived: check the chat before asking again."


class FullCtx(Ctx):
    def __init__(self, settings):
        super().__init__(settings)
        self.tools, self.commands, self.patterns = {}, {}, []

    def register_tool(self, name, toolset, schema, handler, **kwargs):
        self.tools[name] = dict(schema=schema, handler=handler, **kwargs)

    def register_command(self, name, handler, **kwargs):
        self.commands[name] = handler

    def register_redaction_patterns(self, patterns):
        self.patterns.extend(patterns)


class P(L):
    """L gives the bot loop in its own thread and a stand-in bot; its own tests are removed below."""

    def setUp(self):
        super().setUp()
        self.addCleanup(session_context.SESSION.clear)
        self.session(7)
        self.adapter_ = None

    def session(self, user, chat=None, chat_type="dm", platform="telegram"):
        session_context.SESSION.clear()
        session_context.SESSION.update(HERMES_SESSION_PLATFORM=platform, HERMES_SESSION_CHAT_TYPE=chat_type,
                                       HERMES_SESSION_CHAT_ID=str(chat or user), HERMES_SESSION_USER_ID=str(user))

    def start(self, *, adapter=True, connect=True, telegram=True):
        """What Hermes does: register, build the adapter, connect it on the gateway loop."""
        self.ctx = FullCtx(self.settings())
        from test_adapter import load_plugin
        self.plugin = load_plugin()
        self.plugin.register(self.ctx)
        self.core = sys.modules[self.plugin.__name__ + ".tapglass.core"] if self.plugin.__name__ + ".tapglass.core" \
            in sys.modules else None
        entry = self.ctx.platforms[0]
        if adapter:
            self.adapter_ = entry["adapter_factory"](PlatformConfig())
            self.addCleanup(lambda: self.on_x(self.adapter_.disconnect()))
            if connect:
                self.assertIs(self.on_x(self.adapter_.connect()), True)
        if telegram:
            self.connect_telegram()
        __import__(self.plugin.__name__ + ".tapglass.core")
        self.core = sys.modules[self.plugin.__name__ + ".tapglass.core"]

    def on_x(self, coroutine):
        return asyncio.run_coroutine_threadsafe(coroutine, self.x).result(15)

    def tool(self, html="<p>hello</p>", **extra):
        args = dict({"html": html}, **extra)
        return json.loads(self.run_(self.ctx.tools["tapglass_page"]["handler"](args)))

    def command(self, raw="", user=7, chat=None, chat_type="dm", platform="telegram"):
        source = types.SimpleNamespace(platform=types.SimpleNamespace(value=platform), chat_type=chat_type,
                                       chat_id=str(chat or user), user_id=str(user))
        return self.on_x(self.ctx.commands["tapglass"](raw, source=source, platform=platform))

    def pages(self):
        directory = os.path.join(self.home, "tapglass", "pages")
        return sorted(os.listdir(directory)) if os.path.isdir(directory) else []

    def sent_urls(self):
        return [markup.args[0][0][0].kwargs["web_app"].kwargs["url"] for _, _, _, markup in self.bot.sent]

    def token(self, url):
        prefix = "http://127.0.0.1:%d/launch?lt=" % self.port
        self.assertTrue(url.startswith(prefix), url)
        server = sys.modules[self.plugin.__name__ + ".viewer.server"]
        payload = server.verify(self.core.process_key(), url[len(prefix):], time.time())
        self.assertIsNotNone(payload, "the viewer rejects its own token")
        return url[len(prefix):], payload

    def marker(self):
        return os.path.exists(os.path.join(self.home, "tapglass", "off"))

    def test_P7_store_check_send(self):
        self.start()
        self.assertEqual(self.tool("<p>one</p>"), {"ok": True, "result": OK})
        self.assertEqual(len(self.bot.sent), 1)
        self.assertEqual(self.bot.sent[0][1], 7)
        _, payload = self.token(self.sent_urls()[0])
        self.assertEqual(payload["u"], 7)
        self.assertEqual(self.pages(), ["p.7.%s.html" % payload["p"]])
        with open(os.path.join(self.home, "tapglass", "pages", self.pages()[0])) as f:
            self.assertEqual(f.read(), "<p>one</p>")

    def test_P8_no_button_unless_our_viewer_answers(self):
        self.start(connect=False)
        key = self.core.process_key()

        def proof(secret, challenge):
            return hmac.new(secret, ("tapglass-health-v1:" + challenge).encode(), hashlib.sha256).hexdigest()

        def server(status, body):
            class H(BaseHTTPRequestHandler):
                def do_GET(self):
                    challenge = self.path.rsplit("=", 1)[1]
                    data = body(challenge).encode()
                    self.send_response(status)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)

                def log_message(self, *a):
                    pass

            httpd = ThreadingHTTPServer(("127.0.0.1", self.port), H)
            threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

            def stop():
                httpd.shutdown()
                httpd.server_close()
            return stop

        def silent():
            s = socket.socket()
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind(("127.0.0.1", self.port))
            s.listen(8)
            return s.close

        def good(secret, challenge=None):
            return lambda c: json.dumps({"ok": True, "proof": proof(secret, challenge or c)})

        cases = [("no answer", lambda: (lambda: None)),
                 ("timeout", silent),
                 ("status 500", lambda: server(500, good(key))),
                 ("bad reply", lambda: server(200, lambda c: "{}")),
                 ("another server", lambda: server(200, good(b"k" * 32))),
                 ("another server", lambda: server(200, good(key, "0" * 32)))]
        for number, (reason, occupy) in enumerate(cases, 1):
            with self.subTest(reason=reason, number=number):
                stop = occupy()
                try:
                    start = time.monotonic()
                    self.assertEqual(self.tool(), {"ok": False, "result": OFF % reason})
                    self.assertLess(time.monotonic() - start, 5)
                finally:
                    stop()
                self.assertEqual((len(self.pages()), self.bot.sent), (number, []))
        self.start(adapter=False)                               # plugin enabled without a restart: no adapter
        self.assertEqual(self.tool(), {"ok": False, "result": OFF % "not configured"})
        self.assertEqual((len(self.pages()), self.bot.sent), (len(cases) + 1, []))

    def test_P9_a_failed_send_is_reported_and_not_retried(self):
        self.start()
        attempts = []

        class NetworkError(Exception):
            pass

        async def send_message(chat_id, text, reply_markup=None):
            attempts.append(chat_id)
            raise NetworkError("boom")

        self.bot.send_message = send_message
        self.assertEqual(self.tool(), {"ok": False, "result": UNKNOWN % "NetworkError"})
        self.assertEqual(attempts, [7])

    def test_P10_the_same_page_twice_is_two_pages_and_two_buttons(self):
        self.start()
        for _ in range(2):
            self.assertIs(self.tool("<p>same</p>")["ok"], True)
        self.assertEqual((len(self.pages()), len(self.bot.sent)), (2, 2))

    def test_P11_the_command_sends_the_callers_newest_page(self):
        self.start()
        old = self.core.store_page(self.home, "<p>a</p>", uid=7)
        new = self.core.store_page(self.home, "<p>b</p>", uid=7)
        other = self.core.store_page(self.home, "<p>c</p>", uid=8)
        now = time.time()
        for uid, pid, age in ((7, old, 100), (7, new, 50), (8, other, 1)):
            path = os.path.join(self.home, "tapglass", "pages", "p.%d.%s.html" % (uid, pid))
            os.utime(path, (now - age, now - age))
        self.command("")
        self.assertEqual(len(self.bot.sent), 1)
        self.assertEqual(self.token(self.sent_urls()[0])[1]["p"], new)
        for pid in (old, new):
            os.unlink(os.path.join(self.home, "tapglass", "pages", "p.7.%s.html" % pid))
        self.assertEqual(self.command(""), NONE)
        self.assertEqual(len(self.bot.sent), 1)

    def test_P12_only_the_allowed_private_chat_in_the_main_profile(self):
        self.start()
        self.core.store_page(self.home, "<p>mine</p>", uid=7)
        before = self.pages()
        for who in (dict(user=8), dict(user=7, chat=-100, chat_type="group"), dict(user=7, platform="cli")):
            with self.subTest(who=who):
                self.session(who["user"], who.get("chat"), who.get("chat_type", "dm"), who.get("platform", "telegram"))
                self.assertIs(self.tool()["ok"], False)
                for raw in ("", "off", "on", "status"):
                    reply = self.command(raw, **who)
                    self.assertNotIn("Viewer", reply)
                    self.assertNotEqual(reply, OK)
                self.assertEqual((self.pages(), self.bot.sent, self.marker()), (before, [], False))
                self.assertIsNotNone(bind_error("127.0.0.1", self.port))          # still listening
        self.assertEqual(self.on_x(self.ctx.commands["tapglass"]("off")), "Not allowed.")      # no sender identity
        self.assertFalse(self.marker())
        self.on_x(self.adapter_.disconnect())
        hermes_constants.ROUTING_HOME = os.path.join(self.tmp, "launch")          # this process is another profile
        self.start(adapter=False)
        hermes_constants.ROUTING_HOME = None
        self.session(7)
        self.assertEqual(self.tool(), {"ok": False, "result": PROFILE})
        for raw in ("", "off", "on", "status"):
            self.assertEqual(self.command(raw), PROFILE)
        self.assertEqual((self.pages(), self.bot.sent, self.marker()), (before, [], False))

    def test_P13_off_on_status(self):
        self.start()
        self.assertEqual(self.command("off"), "Viewer off. Buttons stop working until /tapglass on.")
        self.assertTrue(self.marker())
        self.assertIsNone(bind_error("127.0.0.1", self.port))
        self.assertEqual(self.tool(), {"ok": False, "result": OFF % "viewer off"})
        self.assertEqual(self.command("status"), "Viewer off, 1 pages stored.")
        holder = socket.socket()
        self.addCleanup(holder.close)
        holder.bind(("127.0.0.1", self.port))
        holder.listen(1)
        reply = self.command("on")
        self.assertTrue(reply.startswith("Viewer could not start: ") and reply.endswith("."), reply)
        holder.close()
        self.assertEqual(self.command("on"), "Viewer on.")
        self.assertFalse(self.marker())
        self.assertIsNotNone(bind_error("127.0.0.1", self.port))
        self.assertEqual(self.command("status"), "Viewer on, 1 pages stored.")
        self.assertEqual(self.bot.sent, [])

    def test_P13_on_while_already_on_keeps_the_one_listener(self):
        self.start()
        self.assertEqual(self.command("on"), "Viewer on.")
        self.assertEqual([t.name for t in threading.enumerate()].count("tapglass-viewer"), 1)
        self.assertEqual(self.command("status"), "Viewer on, 0 pages stored.")

    def test_P8_a_slow_check_does_not_stall_the_gateway_loop(self):
        self.start(connect=False)
        self.core.store_page(self.home, "<p>a</p>", uid=7)
        listener = socket.socket()
        self.addCleanup(listener.close)
        listener.bind(("127.0.0.1", self.port))
        listener.listen(8)                                       # accepts nothing, so the check waits
        source = types.SimpleNamespace(platform=types.SimpleNamespace(value="telegram"), chat_type="dm",
                                       chat_id="7", user_id="7")
        reply = asyncio.run_coroutine_threadsafe(self.ctx.commands["tapglass"]("", source=source), self.x)
        time.sleep(0.5)                                          # the check is now in progress
        start = time.monotonic()
        self.on_x(asyncio.sleep(0))
        self.assertLess(time.monotonic() - start, 1)
        self.assertEqual(reply.result(10), OFF % "timeout")

    def test_P14_no_token_url_or_page_text_in_logs_or_replies(self):
        self.start()
        records = io.StringIO()
        handler = logging.StreamHandler(records)
        root = logging.getLogger()
        level = root.level
        root.addHandler(handler)
        root.setLevel(logging.DEBUG)
        self.addCleanup(lambda: (root.removeHandler(handler), root.setLevel(level)))
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors):
            self.assertIs(self.tool("<p>SECRET-PAGE</p>")["ok"], True)
            token, _ = self.token(self.sent_urls()[0])

            async def send_message(chat_id, text, reply_markup=None):
                raise RuntimeError(reply_markup.args[0][0][0].kwargs["web_app"].kwargs["url"])

            self.bot.send_message = send_message
            reply = self.tool("<p>SECRET-PAGE</p>")["result"]
        self.assertEqual(reply, UNKNOWN % "RuntimeError")
        seen = records.getvalue() + errors.getvalue()
        for secret in (token, "launch?lt=", "SECRET-PAGE", "Traceback"):
            self.assertNotIn(secret, seen)
        self.assertEqual(self.ctx.patterns, [r"v2\.[A-Za-z0-9_-]{20,}\.[0-9a-f]{64}"])
        self.assertTrue(re.search(self.ctx.patterns[0], "button " + token))

    def test_P15_the_tool_takes_only_html(self):
        self.start()
        self.assertEqual(list(self.ctx.tools), ["tapglass_page", "tapglass_app"])
        schema = self.ctx.tools["tapglass_page"]["schema"]
        self.assertEqual(schema["name"], "tapglass_page")
        parameters = schema["parameters"]
        self.assertEqual(list(parameters["properties"]), ["html"])
        self.assertEqual(parameters["properties"]["html"]["type"], "string")
        self.assertEqual((parameters["type"], parameters["required"], parameters["additionalProperties"]),
                         ("object", ["html"], False))
        self.assertIs(self.tool(chat_id=999)["ok"], False)
        self.assertEqual((self.pages(), self.bot.sent), ([], []))


for _name in [n for n in dir(L) if n.startswith("test_L")]:        # inherit the fixture, not the L tests
    setattr(P, _name, None)
del L


if __name__ == "__main__":
    unittest.main()
