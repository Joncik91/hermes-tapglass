"""Adapter and listener checks (B1-B8, B10's launch test, B11), loaded as a plugin package like Hermes loads it.
Real path: B1, B9 and B10 run under a real Hermes gateway in the setup test (outside this suite)."""
import asyncio
import errno
import http.client
import importlib.util
import itertools
import json
import logging
import os
import socket
import sys
import tempfile
import threading
import time
import types
import unittest
import unittest.mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tests", "hermes_stub"))
sys.path.insert(0, os.path.join(ROOT, "viewer"))
sys.path.insert(0, os.path.join(ROOT, "tests"))
import hermes_constants  # noqa: E402
from gateway.config import PlatformConfig  # noqa: E402
from test_initdata import BOT_ID, PUB, fields, sign_ed  # noqa: E402

_names = itertools.count()


def load_plugin():
    """A fresh copy of the plugin package, so module state never carries over."""
    # unique also when this file is imported twice (as tests.test_adapter and as test_adapter)
    name = "tapglass_plugin_%s_%d" % (__name__.replace(".", "_"), next(_names))
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, "__init__.py"), submodule_search_locations=[ROOT])
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    # no test may find a real tailscale on this machine
    importlib.import_module(name + ".tapglass.tsdiscover").CANDIDATES = {}
    return module


class Ctx:
    def __init__(self, settings):
        self.settings, self.platforms, self.handlers, self.sealed = settings, [], [], False

    def get_config(self, key, default=None):
        if self.sealed:
            raise AssertionError("settings read after the constructor: " + key)
        return self.settings.get(key, default)

    def register_platform(self, **kwargs):
        self.platforms.append(kwargs)

    def register_telegram_handler(self, factory):
        self.handlers.append(factory)

    def register_tool(self, *a, **k):
        pass

    def register_command(self, *a, **k):
        pass

    def register_redaction_patterns(self, patterns):
        pass


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def bind_error(host, port, family=socket.AF_INET):
    with socket.socket(family) as s:
        try:
            s.bind((host, port))
        except OSError as e:
            return e.errno
    return None


def get(port, path):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request("GET", path)
        r = conn.getresponse()
        return r.status, r.read()
    finally:
        conn.close()


def our_threads():
    return sorted(t.name for t in threading.enumerate() if t.name.startswith("tapglass"))


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.home = os.path.join(self.tmp, "home")
        os.mkdir(self.home, 0o700)
        hermes_constants.HOME, hermes_constants.ROUTING_HOME = self.home, None
        self.port = free_port()
        self.loop = asyncio.new_event_loop()
        self.addCleanup(self.loop.close)

    def settings(self, **change):
        s = {"origin": "http://127.0.0.1:%d" % self.port, "allow": 7, "port": self.port,
             "test_mode": True, "test_public_key_hex": PUB}
        s.update(change)
        return {k: v for k, v in s.items() if v is not None}

    def build(self, **change):
        plugin = load_plugin()
        ctx = Ctx(self.settings(**change))
        plugin.register(ctx)
        entry = ctx.platforms[0]
        return ctx, entry, PlatformConfig()

    def adapter(self, **change):
        ctx, entry, config = self.build(**change)
        adapter = entry["adapter_factory"](config)
        self.addCleanup(lambda: self.run_(adapter.disconnect()))
        return ctx, adapter

    def run_(self, coroutine):
        return self.loop.run_until_complete(coroutine)

    def healthy(self):
        status, body = get(self.port, "/healthz?c=" + "a" * 32)
        return status == 200 and json.loads(body)["ok"] is True


class B(Base):
    def test_B1_one_loopback_listener(self):
        _, adapter = self.adapter()
        self.assertIs(self.run_(adapter.connect()), True)
        self.assertTrue(adapter.connected)
        self.assertTrue(self.healthy())
        if sys.platform != "darwin":    # macOS has no 127.0.0.2 loopback address unless an alias is added
            self.assertIsNone(bind_error("127.0.0.2", self.port))      # a wildcard bind would take this too
        self.assertIsNone(bind_error("::1", self.port, socket.AF_INET6))

    def test_B2_the_port_cannot_be_shared(self):
        _, adapter = self.adapter()
        self.assertIs(self.run_(adapter.connect()), True)
        # Windows lets a wildcard bind sit beside a specific one; connections to 127.0.0.1 still reach ours.
        for host in ("127.0.0.1",) if sys.platform == "win32" else ("127.0.0.1", "0.0.0.0"):
            with self.subTest(host):
                self.assertEqual(bind_error(host, self.port), errno.EADDRINUSE)
        self.run_(adapter.disconnect())
        self.assertIsNone(bind_error("127.0.0.1", self.port))

    def test_B3_disconnect_twice(self):
        _, adapter = self.adapter()
        self.run_(adapter.connect())
        self.assertTrue(our_threads())
        start = time.monotonic()
        self.run_(adapter.disconnect())
        self.assertIsNone(bind_error("127.0.0.1", self.port))
        self.assertLess(time.monotonic() - start, 2)
        self.assertEqual(our_threads(), [])
        self.assertFalse(adapter.connected)
        self.run_(adapter.disconnect())

    def test_B4_a_held_port_is_retried_by_the_gateway(self):
        _, adapter = self.adapter()
        holder = socket.socket()
        self.addCleanup(holder.close)
        holder.bind(("127.0.0.1", self.port))
        holder.listen(1)
        line = "tapglass: viewer port %d is in use" % self.port
        for _ in range(3):
            with self.assertLogs("tapglass", logging.WARNING) as logs:
                self.assertIs(self.run_(adapter.connect()), False)
            self.assertEqual([r.getMessage() for r in logs.records], [line])
            self.assertEqual(our_threads(), [])
            self.assertIsNone(adapter.fatal)
        holder.close()
        self.assertIs(self.run_(adapter.connect()), True)
        self.assertTrue(self.healthy())

    def test_B5_every_invalid_setting_stops_the_viewer(self):
        bad = {"origin": [None, "http://pages.example", "https://pages.example/x", "pages.example"],
               "allow": [None, 0, "abc", "1,2", True],
               "port": [80, 70000, "x"],
               "ts_login": ["a b", "ab"],
               "test_public_key_hex": ["zz", None]}
        cases = [(key, value, {key: value}) for key, values in bad.items() for value in values]
        cases.append(("test_public_key_hex", "without test_mode", {"test_mode": None, "origin": "https://pages.example"}))
        for key, value, change in cases:
            with self.subTest(key=key, value=value):
                _, adapter = self.adapter(**change)
                with self.assertLogs("tapglass", logging.WARNING) as logs:
                    self.assertIs(self.run_(adapter.connect()), False)
                self.assertEqual([r.getMessage() for r in logs.records], ["tapglass: config " + key])
                self.assertEqual(our_threads(), [])
                self.assertIsNone(bind_error("127.0.0.1", self.port))
        for change in ({}, {"allow": "7", "port": str(self.port), "ts_login": "owner-login"},
                       {"origin": "https://pages.example", "test_mode": None, "test_public_key_hex": None}):
            with self.subTest(valid=change):
                _, adapter = self.adapter(**change)
                self.assertIs(self.run_(adapter.connect()), True)
                self.run_(adapter.disconnect())

    def test_B6_off_marker_binds_nothing(self):
        os.mkdir(os.path.join(self.home, "tapglass"), 0o700)
        with open(os.path.join(self.home, "tapglass", "off"), "w"):
            pass
        _, adapter = self.adapter()
        with self.assertLogs("tapglass", logging.INFO) as logs:
            self.assertIs(self.run_(adapter.connect()), True)
        self.assertIn("tapglass: viewer off", [r.getMessage() for r in logs.records])
        self.assertEqual(our_threads(), [])
        self.assertIsNone(bind_error("127.0.0.1", self.port))

    def test_B7_register_opens_nothing(self):
        ctx, entry, _ = self.build()
        self.assertEqual([p["name"] for p in ctx.platforms], ["tapglass"])
        self.assertIs(entry["allow_update_command"], False)
        self.assertIs(entry["check_fn"](), True)
        self.assertEqual(our_threads(), [])
        self.assertIsNone(bind_error("127.0.0.1", self.port))

    def test_B8_reconnect_right_after_traffic(self):
        _, adapter = self.adapter()
        self.run_(adapter.connect())
        for _ in range(20):
            self.assertTrue(self.healthy())
        self.run_(adapter.disconnect())
        self.assertIs(self.run_(adapter.connect()), True)
        self.assertTrue(self.healthy())

    def test_B9_hermes_config_object_reaches_the_base_adapter(self):
        _, entry, config = self.build()
        adapter = entry["adapter_factory"](config)
        self.assertIs(adapter.config, config)
        self.assertEqual(adapter.platform, "tapglass")

    def test_B10_another_profile_binds_nothing(self):
        _, entry, config = self.build()
        self.assertIs(entry["is_connected"](config), True)
        hermes_constants.ROUTING_HOME = os.path.join(self.tmp, "launch")
        _, entry, config = self.build()
        hermes_constants.ROUTING_HOME = None                        # the flag is taken once, at register()
        self.assertIs(entry["is_connected"](config), False)
        adapter = entry["adapter_factory"](config)
        self.assertIs(self.run_(adapter.connect()), False)
        self.assertEqual(our_threads(), [])
        self.assertIsNone(bind_error("127.0.0.1", self.port))
        _, entry, config = self.build(origin=None)
        self.assertIs(entry["is_connected"](config), False)

    def test_B12_the_listener_says_it_is_up(self):
        _, adapter = self.adapter()
        with self.assertLogs("tapglass", logging.INFO) as logs:
            self.assertIs(self.run_(adapter.connect()), True)
        self.assertIn("tapglass: viewer listening on 127.0.0.1:%d" % self.port, [r.getMessage() for r in logs.records])

    def test_B13_another_bind_error_is_not_called_a_busy_port(self):
        _, adapter = self.adapter()
        failure = OSError(errno.EACCES, "Permission denied")
        with unittest.mock.patch.object(socket.socket, "bind", side_effect=failure):
            with self.assertLogs("tapglass", logging.WARNING) as logs:
                self.assertIs(self.run_(adapter.connect()), False)
        self.assertEqual([r.getMessage() for r in logs.records],
                         ["tapglass: viewer port %d cannot be opened (EACCES)" % self.port])
        self.assertIsNone(adapter.fatal)
        self.assertEqual(our_threads(), [])
        self.assertIs(self.run_(adapter.connect()), True)

    def test_B11_home_and_settings_are_taken_at_construction(self):
        ctx, adapter = self.adapter()
        plugin_core = [m for n, m in sys.modules.items() if n.endswith(".tapglass.core")][-1]
        ctx.sealed = True                                           # no request thread may read a setting
        hermes_constants.HOME = os.path.join(self.tmp, "other")     # request threads would see this one
        os.mkdir(hermes_constants.HOME, 0o700)
        for factory in ctx.handlers:
            factory(types.SimpleNamespace(bot=types.SimpleNamespace(id=BOT_ID)), None)
        self.assertIs(self.run_(adapter.connect()), True)
        store = importlib.import_module(plugin_core.__name__.rsplit(".", 1)[0] + ".store")
        store.save(self.home, 7, "page", "<p>from A</p>")
        artifact_key = store.key(self.home, 7, "page")
        init = sign_ed(fields(auth_date=int(time.time()) - 5, user={"id": 7, "first_name": "T"}))
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request("POST", "/session", body=json.dumps({"name": "page", "key": artifact_key, "init_data": init}),
                         headers={"Content-Type": "application/json"})
            r = conn.getresponse()
            body = json.loads(r.read())
            self.assertEqual(r.status, 200, body)
        finally:
            conn.close()
        self.assertEqual(get(self.port, "/app/page?t=" + body["page"]), (200, b"<p>from A</p>"))
        self.assertEqual(os.listdir(hermes_constants.HOME), [])


if __name__ == "__main__":
    unittest.main()
