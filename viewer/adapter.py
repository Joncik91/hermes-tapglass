"""The platform adapter: its connect() binds the viewer's one loopback listener, disconnect() closes it."""
import asyncio
import functools
import json
import errno
import logging
import os
import re
import socket
import threading
import time
import urllib.parse

from gateway.config import Platform
from gateway.platforms.base import BasePlatformAdapter, SendResult
from hermes_constants import get_hermes_home, get_routing_process_hermes_home

from ..tapglass import core, store, tsdiscover
from . import server as _server

log = logging.getLogger("tapglass")

_HERE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(_HERE, "telegram_public_keys.json"), "r", encoding="utf-8") as _f:
    _PROD_PUBLIC_KEY_HEX = json.load(_f)["production"]

_TS_LOGIN = re.compile(r"[A-Za-z0-9._%+@-]{3,254}\Z")
_TS_PATH = re.compile(r"[A-Za-z0-9 ._/\\:()+-]+\Z")
_DIGITS = re.compile(r"[0-9]+\Z")
_HEX64 = re.compile(r"[0-9a-fA-F]{64}\Z")

_LAUNCH = False      # this process is the launch profile (taken once, at register())
_APPLICATION = None  # the Telegram application, stored by the telegram handler
_LATEST = None       # the latest adapter instance built by the factory


def parse_allow(value):
    """The single allowed Telegram user id as a positive int, or None. Shared with the plugin's register()."""
    if _is_int(value) and value > 0:
        return value
    if isinstance(value, str) and _DIGITS.fullmatch(value) and int(value) > 0:
        return int(value)
    return None


def launch_flag():
    """Whether this process is the launch profile, as taken at register()."""
    return _LAUNCH


def hermes_home():
    """The Hermes home directory path."""
    return str(get_hermes_home())


def latest():
    """The latest adapter instance built by the factory, or None."""
    return _LATEST


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def valid_tailscale(value):
    """True for None or a valid tailscale binary path setting. Shared with the plugin's register()."""
    if value is None:
        return True
    return (isinstance(value, str) and len(value) <= 4096 and os.path.isabs(value)
            and _TS_PATH.fullmatch(value) is not None)


def _is_true(v):
    return v is True or v == "true"


def _bot_id():
    """The bot id, read from the application on every request."""
    app = _APPLICATION
    if app is None:
        raise RuntimeError("tapglass: no Telegram application yet")
    return app.bot.id


def register(ctx):
    """Register the platform: no socket, no thread, no tool, no command."""
    global _LAUNCH, _APPLICATION
    _LAUNCH = get_hermes_home().resolve() == get_routing_process_hermes_home().resolve()
    _APPLICATION = None

    def wire(application, adapter):
        global _APPLICATION
        _APPLICATION = application
        from .. import bind
        bind(application)

    ctx.register_telegram_handler(wire)

    def adapter_factory(config):
        global _LATEST
        _LATEST = TapglassAdapter(config, ctx, _LAUNCH)
        return _LATEST

    def is_connected(config):
        return _LAUNCH and (ctx.get_config("origin") is not None
                            or ctx.get_config("tailscale") is not None
                            or tsdiscover.find_binary(None) is not None)

    ctx.register_platform(name="tapglass", label="Tapglass", adapter_factory=adapter_factory,
                          check_fn=lambda: True, is_connected=is_connected,
                          allow_update_command=False)


class TapglassAdapter(BasePlatformAdapter):
    """Reads every setting once, at construction; serves the viewer on 127.0.0.1 only."""

    def __init__(self, config, ctx, launch):
        super().__init__(config, Platform("tapglass"))
        self._launch = launch
        self._home = get_hermes_home()
        self.home = str(self._home)
        self.origin = None
        self.authority = None
        self.port = None
        self.fail_reason = None
        self.setup_step = None
        self.free_port = None
        self._server = None
        self._thread = None
        self._bad = None
        self._cfg = None
        self._lock = asyncio.Lock()

        tailscale = ctx.get_config("tailscale")
        origin = ctx.get_config("origin")
        allow = ctx.get_config("allow")
        port = ctx.get_config("port")
        ts_login = ctx.get_config("ts_login")
        test_mode = _is_true(ctx.get_config("test_mode"))
        test_key = ctx.get_config("test_public_key_hex")

        if origin is None:
            self._origin = None
        elif not isinstance(origin, str):
            self._bad = "origin"
            return
        else:
            try:
                origin = _server.check_origin(origin)
            except ValueError:
                self._bad = "origin"
                return
            if not test_mode and origin.startswith("http://127.0.0.1:"):
                self._bad = "origin"
                return
            self._origin = origin
        allow_id = parse_allow(allow)
        if allow_id is None:
            self._bad = "allow"
            return
        if port is None:
            port_num = 8787
        elif _is_int(port):
            port_num = port
        elif isinstance(port, str) and _DIGITS.fullmatch(port):
            port_num = int(port)
        else:
            port_num = None
        if port_num is None or not 1024 <= port_num <= 65535:
            self._bad = "port"
            return
        if ts_login is not None and not (isinstance(ts_login, str) and _TS_LOGIN.fullmatch(ts_login)):
            self._bad = "ts_login"
            return
        if ts_login == "none":
            self._ts_login = None       # "none": no identity check, no login discovery
            self._login_none = True
        else:
            self._ts_login = ts_login   # None means: discovered on each connect
            self._login_none = False
        if test_mode:
            if not (isinstance(test_key, str) and _HEX64.fullmatch(test_key)):
                self._bad = "test_public_key_hex"
                return
            public_key_hex = test_key
        else:
            if test_key is not None:
                self._bad = "test_public_key_hex"
                return
            public_key_hex = _PROD_PUBLIC_KEY_HEX

        if not valid_tailscale(tailscale):
            self._bad = "tailscale"
            return
        self._tailscale = tailscale

        self._allow = allow_id
        self._public_key_hex = public_key_hex
        self._port = port_num
        self.port = port_num
        if self._origin is not None:
            self.origin = self._origin
            self.authority = urllib.parse.urlsplit(self._origin).netloc

    @property
    def listening(self):
        """Whether the viewer's listener is up right now."""
        return self._server is not None and self._thread is not None and self._thread.is_alive()

    async def connect(self, *, is_reconnect=False):
        async with self._lock:
            if self.listening:
                return True
            if not self._launch:
                return False
            if self._bad is not None:
                self.fail_reason = "config " + self._bad
                log.warning("tapglass: config %s", self._bad)
                return False
            if os.path.isfile(os.path.join(str(self._home), "tapglass", "off")):
                log.info("tapglass: viewer off")
                return True

            self.setup_step = None
            self.free_port = None
            if self._origin is None:
                self.origin = None
                self.authority = None

            result = None
            if self._origin is None or (self._ts_login is None and not self._login_none):
                result = await asyncio.to_thread(tsdiscover.discover, self._tailscale, self._port)
            if self._origin is None:
                if result.origin is None:
                    self.setup_step = result.step
                    self.fail_reason = "config origin"
                    log.warning("tapglass: config origin")
                    log.info("tapglass: setup: %s", result.step)
                    return False
                if result.funnel:
                    self.setup_step = tsdiscover.STEP_FUNNEL
                    self.fail_reason = "config origin"
                    log.warning("tapglass: config origin")
                    log.info("tapglass: setup: %s", tsdiscover.STEP_FUNNEL)
                    return False
                origin = result.origin
            else:
                origin = self._origin
            if self._login_none:
                ts_login = None
            elif self._ts_login is not None:
                ts_login = self._ts_login
            elif result is not None and result.login is not None:
                ts_login = result.login
            else:
                ts_login = None
                step = result.step if result is not None and result.step is not None else "no login in Tailscale status"
                log.info("tapglass: login check off (%s)", step)

            cfg = _server.Config(
                key=core.process_key(),
                read_artifact=functools.partial(store.read, str(self._home)),
                read_pages=functools.partial(store.pages, str(self._home)),
                allow=self._allow,
                bot_id_reader=_bot_id,
                public_key_hex=self._public_key_hex,
                origin=origin,
                ts_login=ts_login,
                clock=time.time,
            )

            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                _set_sock_options(sock)
                sock.bind(("127.0.0.1", self._port))
                sock.listen(128)
            except OSError as e:
                sock.close()
                if e.errno == errno.EADDRINUSE:
                    self.fail_reason = "port in use"
                    log.warning("tapglass: viewer port %d is in use", self._port)
                    self.free_port = _free_port(self._port)
                else:
                    name = errno.errorcode.get(e.errno, "OSError")
                    self.fail_reason = "cannot open port (%s)" % name
                    log.warning("tapglass: viewer port %d cannot be opened (%s)",
                                self._port, name)
                return False
            srv = _server.build_server(cfg, sock)
            thread = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.1},
                                      name="tapglass-viewer", daemon=True)
            self._server, self._thread, self._cfg = srv, thread, cfg
            self.origin = origin
            self.authority = urllib.parse.urlsplit(origin).netloc
            self.setup_step = None
            thread.start()
            self.fail_reason = None
            self._mark_connected()
            log.info("tapglass: viewer listening on 127.0.0.1:%d", self._port)
            return True

    async def disconnect(self):
        srv, thread = self._server, self._thread
        if srv is None:
            return
        self._server, self._thread = None, None
        await asyncio.to_thread(_stop_server, srv, thread)
        self._mark_disconnected()

    async def send(self, chat_id, content, reply_to=None, metadata=None):
        return SendResult(success=False, error="tapglass sends no messages")

    async def get_chat_info(self, chat_id):
        return {"name": str(chat_id), "type": "dm"}


def _set_sock_options(sock):
    if os.name == "nt":
        exclusive = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
        if exclusive is not None:
            sock.setsockopt(socket.SOL_SOCKET, exclusive, 1)
    else:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)


def _free_port(port):
    """The first free port after `port`, by bind-and-close; None when there is none."""
    for cand in range(port + 1, min(port + 20, 65535) + 1):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            _set_sock_options(sock)
            sock.bind(("127.0.0.1", cand))
        except OSError:
            sock.close()
            continue
        sock.close()
        return cand
    return None


def _stop_server(srv, thread):
    try:
        srv.shutdown()
    except Exception:
        pass
    try:
        srv.server_close()
    except Exception:
        pass
    thread.join(timeout=5)
