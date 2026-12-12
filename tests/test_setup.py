"""Setup automation, the adapter's part (C12-C18): discovery at connect, settings, port probe, is_connected.
Real path: the Hermes gateway calling connect() is checked in the VM setup test (outside this suite); here the
adapter is built and connected the same way, against a fake `tailscale` program."""
import asyncio
import errno
import http.client
import json
import logging
import os
import shutil
import socket
import sys
import tempfile
import unittest
import unittest.mock as mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tests"))
from test_adapter import Base as AdapterBase, bind_error, free_port, load_plugin, our_threads, Ctx, PlatformConfig  # noqa: E402
import hermes_constants  # noqa: E402
from test_discover import Fake  # noqa: E402

HOST = "machine.example.ts.net"
ORIGIN = "https://machine.example.ts.net:8443"
LOGIN = "owner@github"
POSIX = os.name == "posix"


def serve_config(port, funnel=False):
    cfg = {"TCP": {"8443": {"HTTPS": True}},
           "Web": {HOST + ":8443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:%d" % port}}}}}
    if funnel:
        cfg["AllowFunnel"] = {HOST + ":8443": True}
    return cfg


def put(fake, name, value):
    with open(os.path.join(fake.state, name), "w", encoding="utf-8") as f:
        f.write(value if isinstance(value, str) else json.dumps(value))


def edit_status(fake, **change):
    with open(os.path.join(fake.state, "status.json"), encoding="utf-8") as f:
        status = json.load(f)
    for key, value in change.items():
        status[key] = value
    put(fake, "status.json", status)


def request(port, path, host, login=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    headers = {"Host": host}
    if login is not None:
        headers["Tailscale-User-Login"] = login
    try:
        conn.request("GET", path, headers=headers)
        response = conn.getresponse()
        response.read()
        return response.status
    finally:
        conn.close()


def messages(logs, level):
    return [r.getMessage() for r in logs.records if r.levelno == level]


def viewer_threads():
    """The listener threads only (the server has its own helper threads)."""
    return [name for name in our_threads() if name == "tapglass-viewer"]


if POSIX:
    class Discovering(AdapterBase):
        def setUp(self):
            super().setUp()
            self.fake = Fake(self)
            put(self.fake, "serve.json", serve_config(self.port))
            self.candidates = ()

        def discovering(self, **change):
            """An adapter with `allow` and `port` only, plus the given settings; settings sealed afterwards."""
            settings = {"allow": 7, "port": self.port, "tailscale": self.fake.W}
            settings.update(change)
            settings = {k: v for k, v in settings.items() if v is not None}
            plugin = load_plugin()
            ctx = Ctx(settings)
            plugin.register(ctx)
            tsd = sys.modules[plugin.__name__ + ".tapglass.tsdiscover"]
            tsd.CANDIDATES = {sys.platform: self.candidates}
            entry = ctx.platforms[0]
            adapter = entry["adapter_factory"](PlatformConfig())
            self.addCleanup(lambda: self.run_(adapter.disconnect()))
            ctx.sealed = True
            return ctx, entry, adapter

        def test_C12_a_discovered_origin_and_login_are_used(self):
            _, _, adapter = self.discovering()
            self.assertIs(self.run_(adapter.connect()), True)
            self.assertEqual(adapter.origin, ORIGIN)
            authority = HOST + ":8443"
            self.assertEqual(request(self.port, "/healthz?c=" + "a" * 32, authority), 200)
            self.assertEqual(request(self.port, "/launch", authority), 403)
            self.assertEqual(request(self.port, "/launch", authority, LOGIN), 200)

        def test_C13_set_values_win_and_tailscale_is_not_run(self):
            _, _, adapter = self.discovering(origin="https://pages.example", ts_login="me@github")
            self.assertIs(self.run_(adapter.connect()), True)
            self.assertEqual(adapter.origin, "https://pages.example")
            self.assertEqual(self.fake.calls(), [])
            self.assertEqual(request(self.port, "/launch", "pages.example"), 403)
            self.assertEqual(request(self.port, "/launch", "pages.example", "me@github"), 200)

        def test_C13_login_none_with_a_set_origin_runs_nothing(self):
            _, _, adapter = self.discovering(origin="https://pages.example", ts_login="none")
            self.assertIs(self.run_(adapter.connect()), True)
            self.assertEqual(self.fake.calls(), [])
            self.assertEqual(request(self.port, "/launch", "pages.example"), 200)

        def test_C13_login_none_still_discovers_the_origin(self):
            _, _, adapter = self.discovering(ts_login="none")
            self.assertIs(self.run_(adapter.connect()), True)
            self.assertEqual(adapter.origin, ORIGIN)
            self.assertEqual([c["argv"][1] for c in self.fake.calls()], ["status", "serve"])
            self.assertEqual(request(self.port, "/launch", HOST + ":8443"), 200)

        def test_C13_a_tagged_node_has_no_identity_check_and_says_so(self):
            edit_status(self.fake, Self={"DNSName": HOST + ".", "UserID": 1, "Tags": ["tag:x"]})
            _, _, adapter = self.discovering(origin="https://pages.example")
            with self.assertLogs("tapglass", logging.INFO) as logs:
                self.assertIs(self.run_(adapter.connect()), True)
            self.assertIn("tapglass: login check off (no login in Tailscale status)", messages(logs, logging.INFO))
            self.assertEqual(request(self.port, "/launch", "pages.example"), 200)

        def test_C13_an_unreadable_login_is_logged_with_its_step(self):
            edit_status(self.fake, BackendState="Stopped")
            _, _, adapter = self.discovering(origin="https://pages.example")
            with self.assertLogs("tapglass", logging.INFO) as logs:
                self.assertIs(self.run_(adapter.connect()), True)
            self.assertIn("tapglass: login check off (Tailscale is not running)", messages(logs, logging.INFO))
            self.assertEqual(request(self.port, "/launch", "pages.example"), 200)

        def refused(self, adapter, step):
            with self.assertLogs("tapglass", logging.INFO) as logs:
                self.assertIs(self.run_(adapter.connect()), False)
            self.assertEqual(messages(logs, logging.WARNING), ["tapglass: config origin"], step)
            self.assertEqual(messages(logs, logging.INFO), ["tapglass: setup: " + step])
            self.assertEqual(adapter.setup_step, step)
            self.assertEqual(our_threads(), [])
            self.assertIsNone(bind_error("127.0.0.1", self.port))

        def test_C14_tailscale_not_found(self):
            _, _, adapter = self.discovering(tailscale=os.path.join(self.tmp, "missing"))
            self.refused(adapter, "Tailscale was not found")
            self.assertIsNone(adapter.origin)

        def test_C14_tailscale_stopped(self):
            edit_status(self.fake, BackendState="Stopped")
            _, _, adapter = self.discovering()
            self.refused(adapter, "Tailscale is not running")
            self.assertIsNone(adapter.origin)

        def test_C14_certificates_off(self):
            edit_status(self.fake, CertDomains=[])
            _, _, adapter = self.discovering()
            self.refused(adapter, "HTTPS certificates are off in your tailnet")
            self.assertIsNone(adapter.origin)

        def test_C14_port_not_mapped(self):
            put(self.fake, "serve.json", {})
            _, _, adapter = self.discovering()
            self.refused(adapter, "Tailscale Serve does not point at port %d" % self.port)
            self.assertIsNone(adapter.origin)

        def test_C14_funnel_is_refused_and_the_next_connect_heals(self):
            put(self.fake, "serve.json", serve_config(self.port, funnel=True))
            _, _, adapter = self.discovering()
            self.refused(adapter, "Funnel is on for this address")
            put(self.fake, "serve.json", serve_config(self.port))
            self.assertIs(self.run_(adapter.connect()), True)
            self.assertEqual(adapter.origin, ORIGIN)
            self.assertIsNone(adapter.setup_step)
            self.assertEqual(request(self.port, "/healthz?c=" + "a" * 32, HOST + ":8443"), 200)

        def test_C14_without_any_setting_a_missing_tailscale_heals_once_installed(self):
            _, _, adapter = self.discovering(tailscale=None)
            self.refused(adapter, "Tailscale was not found")
            tsd = sys.modules[type(adapter).__module__.rsplit(".", 2)[0] + ".tapglass.tsdiscover"]
            tsd.CANDIDATES = {sys.platform: (self.fake.W,)}
            self.assertIs(self.run_(adapter.connect()), True)
            self.assertEqual(adapter.origin, ORIGIN)

        def test_C17_the_address_is_discovered_again_after_a_disconnect(self):
            _, _, adapter = self.discovering()
            self.assertIs(self.run_(adapter.connect()), True)
            self.run_(adapter.disconnect())
            moved = serve_config(self.port)
            moved["TCP"] = {"443": {"HTTPS": True}}
            moved["Web"] = {HOST + ":443": moved["Web"][HOST + ":8443"]}
            put(self.fake, "serve.json", moved)
            self.assertIs(self.run_(adapter.connect()), True)
            self.assertEqual(adapter.origin, "https://machine.example.ts.net")
            self.assertEqual(request(self.port, "/healthz?c=" + "a" * 32, HOST), 200)

        def test_C14_funnel_turned_on_later_is_refused_at_the_next_connect(self):
            _, _, adapter = self.discovering()
            self.assertIs(self.run_(adapter.connect()), True)
            self.run_(adapter.disconnect())
            put(self.fake, "serve.json", serve_config(self.port, funnel=True))
            self.refused(adapter, "Funnel is on for this address")

        def test_C13_a_login_that_is_no_longer_known_is_not_kept(self):
            _, _, adapter = self.discovering()
            self.assertIs(self.run_(adapter.connect()), True)
            self.run_(adapter.disconnect())
            edit_status(self.fake, Self={"DNSName": HOST + ".", "UserID": 1, "Tags": ["tag:x"]})
            self.assertIs(self.run_(adapter.connect()), True)
            self.assertEqual(request(self.port, "/launch", HOST + ":8443"), 200)

        def test_C14_C15_a_later_port_failure_carries_no_old_setup_reason(self):
            put(self.fake, "serve.json", serve_config(self.port, funnel=True))
            _, _, adapter = self.discovering()
            self.assertIsNone(adapter.authority)
            self.refused(adapter, "Funnel is on for this address")
            self.assertIsNone(adapter.origin)
            self.assertIsNone(adapter.authority)
            put(self.fake, "serve.json", serve_config(self.port))
            holder = socket.socket()
            self.addCleanup(holder.close)
            holder.bind(("127.0.0.1", self.port))
            holder.listen(1)
            self.assertIs(self.run_(adapter.connect()), False)
            self.assertIsNone(adapter.setup_step)
            self.assertEqual(adapter.fail_reason, "port in use")

        def test_C14_a_refused_reconnect_forgets_the_discovered_address(self):
            _, _, adapter = self.discovering()
            self.assertIs(self.run_(adapter.connect()), True)
            self.run_(adapter.disconnect())
            put(self.fake, "serve.json", serve_config(self.port, funnel=True))
            self.refused(adapter, "Funnel is on for this address")
            self.assertIsNone(adapter.origin)
            self.assertIsNone(adapter.authority)

        def test_C18_an_older_setting_error_is_reported_before_the_tailscale_one(self):
            _, _, adapter = self.discovering(tailscale="relative", port=80)
            with self.assertLogs("tapglass", logging.WARNING) as logs:
                self.assertIs(self.run_(adapter.connect()), False)
            self.assertEqual(messages(logs, logging.WARNING), ["tapglass: config port"])

        def test_C15_a_busy_port_names_a_free_one_and_does_not_take_it(self):
            while True:
                port = free_port()
                if port <= 65000 and bind_error("127.0.0.1", port + 1) is None and bind_error("127.0.0.1", port + 2) is None:
                    break
            self.port = port
            put(self.fake, "serve.json", serve_config(port))
            for held in (port, port + 1):
                holder = socket.socket()
                self.addCleanup(holder.close)
                holder.bind(("127.0.0.1", held))
                holder.listen(1)
            _, _, adapter = self.discovering()
            with self.assertLogs("tapglass", logging.WARNING) as logs:
                self.assertIs(self.run_(adapter.connect()), False)
            self.assertEqual(messages(logs, logging.WARNING), ["tapglass: viewer port %d is in use" % port])
            self.assertEqual(adapter.free_port, port + 2)
            self.assertEqual(our_threads(), [])
            self.assertIsNone(bind_error("127.0.0.1", port + 2))

        def test_C15_the_probe_stops_at_65535(self):
            self.port = 65534
            put(self.fake, "serve.json", serve_config(65534))
            for held in (65534, 65535):
                holder = socket.socket()
                self.addCleanup(holder.close)
                try:
                    holder.bind(("127.0.0.1", held))
                    holder.listen(1)
                except OSError as e:
                    self.assertEqual(e.errno, errno.EADDRINUSE)
            _, _, adapter = self.discovering()
            real_bind, tried = socket.socket.bind, []

            def recording(sock, address):
                tried.append(address[1])
                return real_bind(sock, address)

            with mock.patch.object(socket.socket, "bind", recording):
                self.assertIs(self.run_(adapter.connect()), False)
            self.assertIsNone(getattr(adapter, "free_port", "no such attribute"))
            self.assertLessEqual(max(tried), 65535)

        def test_C16_is_connected(self):
            def connected(**change):
                ctx, entry, _ = self.discovering(**change)
                ctx.sealed = False
                return entry["is_connected"](PlatformConfig())

            self.assertIs(connected(tailscale=None), False)
            self.assertIs(connected(), True)
            self.assertIs(connected(tailscale=os.path.join(self.tmp, "missing")), True)
            self.assertIs(connected(tailscale=5), True)
            self.candidates = (self.fake.W,)
            self.assertIs(connected(tailscale=None), True)
            self.candidates = ()
            hermes_constants.ROUTING_HOME = os.path.join(self.tmp, "launch")
            self.addCleanup(setattr, hermes_constants, "ROUTING_HOME", None)
            self.assertIs(connected(), False)

        def test_C17_two_connects_at_once_give_one_listener(self):
            put(self.fake, "delay", "1")
            _, _, adapter = self.discovering()

            async def both():
                return await asyncio.gather(adapter.connect(), adapter.connect())

            self.assertEqual(self.run_(both()), [True, True])
            self.assertEqual(len(viewer_threads()), 1)
            seen = len(self.fake.calls())
            self.assertEqual(seen, 2)
            self.assertIs(self.run_(adapter.connect()), True)
            self.assertEqual(len(self.fake.calls()), seen)
            self.assertEqual(len(viewer_threads()), 1)

        def test_C18_an_invalid_tailscale_setting_is_a_config_error_and_runs_nothing(self):
            candidate, five = Fake(self), Fake(self)
            shutil.copy(five.W, os.path.join(self.tmp, "5"))
            os.chmod(os.path.join(self.tmp, "5"), 0o755)
            self.addCleanup(os.chdir, os.getcwd())
            os.chdir(self.tmp)
            self.candidates = (candidate.W,)
            values = ["tailscale", "/a\0b", "/" + "a" * 4096, 5, "/x/$(id)", "/x;y"]
            for value in values:
                for explicit in ({}, {"origin": "https://pages.example", "ts_login": "me@github"}):
                    with self.subTest(value=repr(value)[:40], explicit=bool(explicit)):
                        _, _, adapter = self.discovering(tailscale=value, **explicit)
                        with self.assertLogs("tapglass", logging.INFO) as logs:
                            self.assertIs(self.run_(adapter.connect()), False)
                        self.assertEqual(messages(logs, logging.WARNING), ["tapglass: config tailscale"])
                        self.assertEqual(adapter.fail_reason, "config tailscale")
                        self.assertIsNone(adapter.setup_step)
                        self.assertEqual(candidate.calls() + five.calls(), [])
                        self.assertEqual(our_threads(), [])
                        self.assertIsNone(bind_error("127.0.0.1", self.port))


if __name__ == "__main__":
    unittest.main()
