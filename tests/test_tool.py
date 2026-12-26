"""The agent tool `tapglass_page` and the `/tapglass` command (P7-P15), with the real viewer and a stand-in bot.
Real path: P7 under a real Hermes gateway, through its tool-search bridge, runs in the `hermes` set."""
import asyncio
import contextlib
import hashlib
import hmac
import http.client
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
import unittest.mock as mock
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_adapter import Ctx, bind_error  # noqa: E402
from test_send import L  # noqa: E402
from test_initdata import BOT_ID, fields, sign_ed  # noqa: E402
import hermes_constants  # noqa: E402
from gateway import session_context  # noqa: E402
from gateway.config import PlatformConfig  # noqa: E402

PROFILE = "Tapglass runs only in this gateway's main profile."
SAVED = ('Saved as "%s", version %d. The button in this chat opens it any time and always shows the newest version. '
         "Its file, to read before changing it: %s")
SENT = 'Button sent for "%s". It keeps working.'
ARGS = ("Give name (1 to 40 characters: a-z, 0-9 and -, for example trip-plan) and html, the complete self-contained "
        "HTML page.")
DAMAGED = '"%s" is damaged: send /tapglass delete %s'
NEW_PATTERN = r"launch\?a=[a-z0-9-]{1,40}&k=[0-9a-f]{32}"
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

    def tool(self, html="<p>hello</p>", name="costs", **extra):
        return self.call(dict({"name": name, "html": html}, **extra))

    def call(self, args):
        return json.loads(self.run_(self.ctx.tools["tapglass_page"]["handler"](args)))

    def command(self, raw="", user=7, chat=None, chat_type="dm", platform="telegram"):
        source = types.SimpleNamespace(platform=types.SimpleNamespace(value=platform), chat_type=chat_type,
                                       chat_id=str(chat or user), user_id=str(user))
        return self.on_x(self.ctx.commands["tapglass"](raw, source=source, platform=platform))

    def artifacts(self):
        return os.path.join(self.home, "tapglass", "artifacts")

    def folder(self, name, uid=7):
        return os.path.join(self.artifacts(), "a.%d.%s" % (uid, name))

    def path(self, name, n, uid=7):
        return os.path.join(self.folder(name, uid), "v.%d.html" % n)

    def stored(self):
        """Every stored version file, as (artifact folder, file name)."""
        if not os.path.isdir(self.artifacts()):
            return []
        return sorted((d, f) for d in os.listdir(self.artifacts()) for f in os.listdir(os.path.join(self.artifacts(), d))
                      if f.startswith("v."))

    def key(self, name, uid=7):
        with open(os.path.join(self.folder(name, uid), "artifact.json"), "rb") as f:
            return json.loads(f.read())["key"]

    def text(self, path):
        with open(path, encoding="utf-8") as f:
            return f.read()

    def store(self):
        try:
            __import__(self.plugin.__name__ + ".tapglass.store")
        except ImportError:
            self.fail("tapglass.store is missing")
        return sys.modules[self.plugin.__name__ + ".tapglass.store"]

    def age(self, name, n, seconds, uid=7):
        when = time.time() - seconds
        os.utime(self.path(name, n, uid), (when, when))

    def sent_buttons(self):
        """(chat, message text, button label, url) of every button sent."""
        found = []
        for _, chat, text, markup in self.bot.sent:
            button = markup.args[0][0][0]
            label = button.kwargs.get("text", button.args[0] if button.args else None)
            found.append((chat, text, label, button.kwargs["web_app"].kwargs["url"]))
        return found

    def sent_urls(self):
        return [url for _, _, _, url in self.sent_buttons()]

    def link(self, url):
        """The (name, key) of a button link, which must have exactly C2's shape."""
        pattern = r"http://127\.0\.0\.1:%d/launch\?a=([a-z0-9-]{1,40})&k=([0-9a-f]{32})" % self.port
        match = re.fullmatch(pattern, url)
        self.assertIsNotNone(match, url)
        return match.group(1), match.group(2)

    def request(self, method, path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            headers = {} if body is None else {"Content-Type": "application/json"}
            conn.request(method, path, body=None if body is None else json.dumps(body), headers=headers)
            r = conn.getresponse()
            return r.status, r.read()
        finally:
            conn.close()

    def open_link(self, url):
        """What the shell does with the link: sign in, then fetch the page."""
        name, key = self.link(url)
        self.bot.id = BOT_ID
        init = sign_ed(fields(auth_date=int(time.time()) - 5, user={"id": 7, "first_name": "T"}))
        status, data = self.request("POST", "/session", {"name": name, "key": key, "init_data": init})
        self.assertEqual(status, 200, data)
        status, body = self.request("GET", "/app/page?t=" + json.loads(data)["page"])
        self.assertEqual(status, 200, body)
        return body

    def marker(self):
        return os.path.exists(os.path.join(self.home, "tapglass", "off"))

    def test_B1_store_check_send(self):
        self.start()
        self.assertEqual(self.tool("<p>one</p>"),
                         {"ok": True, "result": SAVED % ("costs", 1, self.path("costs", 1))})
        self.assertEqual(self.text(self.path("costs", 1)), "<p>one</p>")
        self.assertEqual(self.sent_buttons(),
                         [(7, "Open costs", "Open costs",
                           "http://127.0.0.1:%d/launch?a=costs&k=%s" % (self.port, self.key("costs")))])
        self.assertEqual(self.open_link(self.sent_urls()[0]), b"<p>one</p>")

    def test_B2_the_button_is_never_removed(self):
        self.start()

        async def pending():
            await asyncio.sleep(0.2)
            return [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]

        before = self.on_x(pending())
        self.assertIs(self.tool()["ok"], True)
        new = [t for t in self.on_x(pending()) if t not in before]
        self.assertEqual((len(self.bot.sent), new, self.bot.deleted), (1, [], []))

    def test_B3_the_link_works_after_a_restart(self):
        self.start()
        self.assertIs(self.tool("<p>kept</p>")["ok"], True)
        url = self.sent_urls()[0]
        self.on_x(self.adapter_.disconnect())
        bot = self.bot
        self.start()
        self.assertIs(self.bot, bot)
        self.assertEqual(self.open_link(url), b"<p>kept</p>")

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
                    self.assertEqual(self.tool("<p>%d</p>" % number), {"ok": False, "result": OFF % reason})
                    self.assertLess(time.monotonic() - start, 5)
                finally:
                    stop()
                self.assertEqual((len(self.stored()), self.bot.sent), (number, []))
        self.start(adapter=False)                               # plugin enabled without a restart: no adapter
        self.assertEqual(self.tool("<p>last</p>"), {"ok": False, "result": OFF % "not configured"})
        self.assertEqual((len(self.stored()), self.bot.sent), (len(cases) + 1, []))

    def test_B5_a_failed_send_is_reported_and_not_retried(self):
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
        self.assertEqual(self.text(self.path("costs", 1)), "<p>hello</p>")

    def test_P10_two_texts_under_one_name_are_one_artifact_with_two_versions(self):
        self.start()
        for n in (1, 2):
            self.assertEqual(self.tool("<p>%d</p>" % n),
                             {"ok": True, "result": SAVED % ("costs", n, self.path("costs", n))})
        self.assertEqual(self.stored(), [("a.7.costs", "v.1.html"), ("a.7.costs", "v.2.html")])
        self.assertEqual(len(self.bot.sent), 2)
        self.assertEqual(self.sent_urls()[0], self.sent_urls()[1])

    def test_B6_the_command_sends_the_callers_newest_artifact(self):
        self.start()
        store = self.store()
        self.assertEqual(self.command(""), NONE)
        for uid, name, seconds in ((7, "old", 300), (7, "costs", 200), (7, "broken", 100), (8, "theirs", 1)):
            store.save(self.home, uid, name, "<p>%s</p>" % name)
            self.age(name, 1, seconds, uid)
        with open(self.path("broken", 1), "w"):
            pass                                                  # an empty current version: damaged
        self.age("broken", 1, 100)
        self.assertEqual(self.command(""), SENT % "costs")
        self.assertEqual([b[:3] for b in self.sent_buttons()], [(7, "Open costs", "Open costs")])
        self.assertEqual(self.link(self.sent_urls()[0]), ("costs", self.key("costs")))
        for name in ("old", "costs"):
            os.unlink(self.path(name, 1))
        self.assertEqual(self.command(""), NONE)                  # only damaged ones are left
        self.assertEqual(len(self.bot.sent), 1)

    def test_B7_only_the_allowed_private_chat_in_the_main_profile(self):
        self.start()
        self.store().save(self.home, 7, "mine", "<p>mine</p>")
        before = self.stored()
        for who in (dict(user=8), dict(user=7, chat=-100, chat_type="group"), dict(user=7, platform="cli")):
            with self.subTest(who=who):
                self.session(who["user"], who.get("chat"), who.get("chat_type", "dm"), who.get("platform", "telegram"))
                refused = self.tool()
                self.assertIs(refused["ok"], False)
                self.assertNotIn(refused["result"], (ARGS, PROFILE))
                self.assertNotIn("Give ", refused["result"])
                for raw in ("", "off", "on", "status"):
                    reply = self.command(raw, **who)
                    self.assertNotIn("Viewer", reply)
                    self.assertNotIn("sent", reply.lower())
                self.assertEqual((self.stored(), self.bot.sent, self.marker()), (before, [], False))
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
        self.assertEqual((self.stored(), self.bot.sent, self.marker()), (before, [], False))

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
        self.store().save(self.home, 7, "a", "<p>a</p>")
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

    def test_B8_no_key_url_or_page_text_in_logs_or_replies(self):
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
            url = self.sent_urls()[0]
            _, key = self.link(url)
            self.assertEqual(self.open_link(url), b"<p>SECRET-PAGE</p>")

            async def send_message(chat_id, text, reply_markup=None):
                raise RuntimeError(reply_markup.args[0][0][0].kwargs["web_app"].kwargs["url"])

            self.bot.send_message = send_message
            reply = self.tool("<p>SECRET-PAGE 2</p>")["result"]
            command = self.command("")
        self.assertEqual((reply, command), (UNKNOWN % "RuntimeError",) * 2)
        seen = records.getvalue() + errors.getvalue()
        for secret in (key, "launch?a=", "SECRET-PAGE", "Traceback"):
            self.assertNotIn(secret, seen)
        self.assertEqual(self.ctx.patterns, [NEW_PATTERN, r"launch\?m=[0-9a-f]{32}"])
        self.assertTrue(re.search(self.ctx.patterns[0], "button " + url))

    def test_B4_the_tool_takes_only_name_and_html(self):
        self.start()
        for args in ({"html": "<p>x</p>"}, {"name": "costs", "html": "<p>x</p>", "chat_id": 999},
                     {"name": "My Page", "html": "<p>x</p>"}, {"name": "costs", "html": 5},
                     {"name": 5, "html": "<p>x</p>"}):
            with self.subTest(args=args):
                self.assertEqual(self.call(args), {"ok": False, "result": ARGS})
        self.assertEqual((self.stored(), self.bot.sent), ([], []))
        self.assertEqual(self.tool(""), {"ok": False, "result": "Page not stored: page size out of range."})
        self.assertEqual((self.stored(), self.bot.sent), ([], []))
        self.assertIs(self.tool()["ok"], True)
        with open(self.path("costs", 1), "w"):
            pass                                                  # damaged: never written over
        self.assertEqual(self.tool("<p>new</p>"),
                         {"ok": False, "result": "Page not stored: %s." % (DAMAGED % ("costs", "costs"))})
        self.assertEqual((self.stored(), len(self.bot.sent)), ([("a.7.costs", "v.1.html")], 1))

    def test_B11_the_tool_schema(self):
        self.start()
        self.assertEqual(list(self.ctx.tools), ["tapglass_page", "tapglass_app"])
        schema = self.ctx.tools["tapglass_page"]["schema"]
        self.assertEqual(schema["name"], "tapglass_page")
        parameters = schema["parameters"]
        self.assertEqual(sorted(parameters["properties"]), ["html", "name", "open"])
        self.assertEqual([parameters["properties"][p]["type"] for p in ("name", "html", "open")],
                         ["string", "string", "boolean"])
        for words in ("name alone", "sends no button", "open true"):
            self.assertIn(words, schema["description"])
        for gone in ("it sends the button again", "Call with the name alone to reopen",
                     "Leave it out to send the button"):
            self.assertNotIn(gone, json.dumps(schema))
        self.assertEqual((parameters["type"], sorted(parameters["required"]), parameters["additionalProperties"]),
                         ("object", ["name"], False))
        self.assertIn("name alone", schema["description"])
        for words in ("artifact", "dashboard", "tracker", "same name", "cannot save what the user types",
                      "for a new page pick a name that is not in use"):
            self.assertIn(words, schema["description"])

    def test_B13_status_counts_the_callers_artifacts(self):
        self.start()
        store = self.store()
        for name, versions in (("costs", 3), ("trip", 2)):
            for n in range(versions):
                store.save(self.home, 7, name, "<p>%d</p>" % n)
        with open(self.path("trip", 2), "w"):
            pass                                                  # damaged, still counted
        os.mkdir(os.path.join(self.artifacts(), "a.7.Other"), 0o700)    # a name the store never makes
        store.save(self.home, 8, "theirs", "<p>8</p>")
        self.old_pages(range(7))
        self.assertEqual(self.command("status"), "Viewer on, 2 pages stored.")

    def old_pages(self, numbers):
        """Page files as 0.3.0 wrote them; returns name -> bytes of everything in pages/."""
        pages = os.path.join(self.home, "tapglass", "pages")
        for folder in (os.path.dirname(pages), pages):
            if not os.path.isdir(folder):
                os.mkdir(folder, 0o700)
        for n in numbers:
            with open(os.path.join(pages, "p.7.%032x.html" % n), "w") as f:
                f.write("<p>old %d</p>" % n)
        return self.pages_now()

    def pages_now(self):
        pages = os.path.join(self.home, "tapglass", "pages")
        found = {}
        for name in os.listdir(pages):
            with open(os.path.join(pages, name), "rb") as f:
                found[name] = f.read()
        return found

    def test_D3_the_old_page_files_are_left_alone(self):
        self.start()
        before = self.old_pages(range(3))
        month_and_more = time.time() - 40 * 86400
        os.utime(os.path.join(self.home, "tapglass", "pages", "p.7.%032x.html" % 0), (month_and_more,) * 2)
        self.assertIs(self.tool("<p>new</p>")["ok"], True)
        self.assertEqual(self.open_link(self.sent_urls()[0]), b"<p>new</p>")
        self.assertEqual(self.command("status"), "Viewer on, 1 pages stored.")
        self.assertEqual(self.pages_now(), before)
        self.assertEqual(len(before), 3)

    FULL = ("Not saved: 100 pages are stored, the limit. The user can remove one with /tapglass delete NAME.")
    CURRENT = ('"%s" is at version %d. No button was sent: saving a change sends one. If the user only wants to open '
               'the page, call again with open true. Its file, to read before changing it: %s')
    SENT = 'Button sent for "%s". It keeps working.'
    ARGS = ("Give name (1 to 40 characters: a-z, 0-9 and -, for example trip-plan) and html, the complete "
            "self-contained HTML page.")

    def three_versions(self):
        self.start()
        store = self.store()
        for n in range(1, 4):
            store.save(self.home, 7, "costs", "<p>%d</p>" % n)
        return self.stored()

    def mark_off(self):
        with open(os.path.join(self.home, "tapglass", "off"), "w"):
            pass

    def test_E3_the_hundred_and_first_name_is_refused(self):
        self.start()
        store = self.store()
        for n in range(99):
            store.save(self.home, 7, "p%d" % n, "<p>%d</p>" % n)
        with open(self.path("p0", 1), "w"):
            pass                                                  # damaged, still counted
        store.save(self.home, 8, "theirs", "<p>8</p>")
        self.assertIs(self.tool(name="p99")["ok"], True)          # another user's page does not count
        self.bot.sent.clear()
        before = self.stored()
        self.assertEqual(self.tool(name="one-more"), {"ok": False, "result": self.FULL})
        self.assertEqual((self.stored(), self.bot.sent), (before, []))
        self.assertIs(self.tool("<p>new text</p>", name="p5")["ok"], True)
        self.assertTrue(os.path.exists(self.path("p5", 2)))
        self.assertEqual(len(os.listdir(self.artifacts())), 101)
        self.assertEqual(store.save(self.home, 8, "more", "<p>8</p>"), 1)

    def test_E4_the_same_text_writes_no_version(self):
        self.start()
        self.assertIs(self.tool("<p>same</p>")["ok"], True)
        before = self.stored()
        self.assertEqual(self.tool("<p>same</p>"),
                         {"ok": True, "result": '"costs" already shows that text, as version 1.'})
        self.assertEqual((self.stored(), len(self.bot.sent)), (before, 2))

    def test_E5_the_name_alone_only_names_the_file(self):
        before = self.three_versions()
        current = {"ok": True, "result": self.CURRENT % ("costs", 3, self.path("costs", 3))}
        self.assertEqual(self.call({"name": "costs"}), current)
        self.assertEqual(self.call({"name": "costs", "open": False}), current)
        self.assertEqual((self.stored(), self.bot.sent), (before, []))
        with open(self.path("costs", 3), "w"):
            pass
        self.assertEqual(self.call({"name": "costs"}),
                         {"ok": False, "result": DAMAGED % ("costs", "costs")})
        self.assertEqual(self.bot.sent, [])

    def test_T2_one_button_for_one_change(self):
        self.three_versions()
        looked = self.call({"name": "costs"})
        named = looked["result"].rsplit(": ", 1)[1]
        changed = self.text(named).replace("3", "changed")
        self.assertEqual(self.call({"name": "costs", "html": changed}),
                         {"ok": True, "result": SAVED % ("costs", 4, self.path("costs", 4))})
        self.assertEqual([b[:3] for b in self.sent_buttons()], [(7, "Open costs", "Open costs")])
        self.assertEqual(self.open_link(self.sent_urls()[0]), b"<p>changed</p>")

    def test_T3_open_true_sends_one_button(self):
        before = self.three_versions()
        self.assertEqual(self.call({"name": "costs", "open": True}), {"ok": True, "result": self.SENT % "costs"})
        self.assertEqual(self.stored(), before)
        self.assertEqual([b[:3] for b in self.sent_buttons()], [(7, "Open costs", "Open costs")])
        self.assertEqual(self.open_link(self.sent_urls()[0]), b"<p>3</p>")

    def test_T4_a_save_sends_one_button_whatever_open_says(self):
        self.three_versions()
        for n, flag, count in ((4, True, 1), (5, False, 2)):
            with self.subTest(open=flag):
                self.assertEqual(self.call({"name": "costs", "html": "<p>new %d</p>" % n, "open": flag}),
                                 {"ok": True, "result": SAVED % ("costs", n, self.path("costs", n))})
                self.assertEqual(self.text(self.path("costs", n)), "<p>new %d</p>" % n)
                self.assertEqual(len(self.bot.sent), count)

    def test_T5_open_must_be_a_boolean(self):
        before = self.three_versions()
        self.assertIs(self.call({"name": "costs", "open": False})["ok"], True)
        refused = [{"open": True}]
        refused += [{"name": "costs", "open": bad} for bad in ("yes", 1, None)]
        refused += [{"name": "costs", "html": "<p>x</p>", "open": "yes"}]
        for args in refused:
            with self.subTest(args=args):
                self.assertEqual(self.call(args), {"ok": False, "result": self.ARGS})
        self.assertEqual((self.stored(), self.bot.sent), (before, []))

    def test_T6_with_the_viewer_off_the_file_is_still_named(self):
        self.three_versions()
        self.mark_off()
        self.assertEqual(self.call({"name": "costs"}),
                         {"ok": True, "result": self.CURRENT % ("costs", 3, self.path("costs", 3))})
        self.assertEqual(self.call({"name": "costs", "open": True}),
                         {"ok": False, "result": "Page stored, but the viewer is not answering (viewer off), so no "
                                                 "button was sent. Send /tapglass on, or see the README."})
        self.assertEqual(self.bot.sent, [])

    def test_T7_open_true_still_looks_the_page_up(self):
        self.three_versions()
        self.assertEqual(self.call({"name": "cost", "open": True}),
                         {"ok": False, "result": 'No page is named "cost". Stored: costs.'})
        with open(self.path("costs", 3), "w"):
            pass
        self.assertEqual(self.call({"name": "costs", "open": True}),
                         {"ok": False, "result": DAMAGED % ("costs", "costs")})
        self.assertEqual(self.bot.sent, [])

    def test_E6_an_unknown_name_lists_the_stored_ones(self):
        self.start()
        self.assertEqual(self.call({"name": "cost"}),
                         {"ok": False, "result": 'No page is named "cost". Stored: none.'})
        store = self.store()
        store.save(self.home, 7, "costs", "<p>c</p>")
        store.save(self.home, 7, "trip", "<p>t</p>")
        self.age("costs", 1, 100)
        self.assertEqual(self.call({"name": "cost"}),
                         {"ok": False, "result": 'No page is named "cost". Stored: trip, costs.'})
        self.assertEqual(self.bot.sent, [])

    def test_E10_a_long_list_of_names_is_cut(self):
        self.start()
        store = self.store()
        names = ["%s-%03d" % ("n" * 36, n) for n in range(100)]
        for name in names:
            store.save(self.home, 7, name, "<p>x</p>")
        head = 'No page is named "cost". Stored: '
        for damaged in (False, True):
            with self.subTest(damaged=damaged):
                if damaged:
                    for name in names:
                        with open(self.path(name, 1), "w"):
                            pass
                reply = self.call({"name": "cost"})
                self.assertIs(reply["ok"], False)
                text = reply["result"]
                self.assertTrue(text.startswith(head) and text.endswith(" and 50 more."), text)
                listed = text[len(head):-len(" and 50 more.")].split(", ")
                self.assertEqual(len(listed), 50)
                self.assertEqual(sum(entry.endswith(" (damaged)") for entry in listed), 50 if damaged else 0)
                self.assertLessEqual(len(text), 4096)
        self.assertEqual(self.bot.sent, [])

    def test_S2a_the_command_reads_the_key_off_the_gateway_loop(self):
        self.start()
        store = self.store()
        store.save(self.home, 7, "costs", "<p>c</p>")
        real, threads = store.key, []

        def key(*args):
            threads.append(threading.get_ident())
            return real(*args)

        store.key = key
        self.addCleanup(setattr, store, "key", real)

        async def ident():
            return threading.get_ident()

        self.assertEqual(self.command(""), SENT % "costs")
        self.assertEqual(len(threads), 1)
        self.assertNotEqual(threads[0], self.on_x(ident()))

for _name in [n for n in dir(L) if n.startswith("test_L")]:        # inherit the fixture, not the L tests
    setattr(P, _name, None)
del L


if __name__ == "__main__":
    unittest.main()
