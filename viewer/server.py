"""Tapglass page viewer server: ONE LOOPBACK-ONLY listener = one origin.

  GET /launch (shell page), GET /shell.js, POST /session, GET /app/page?t=TICKET
  /session: the shell POSTs a signed launch token (v2 HMAC) plus Telegram initData; it gets a one-use,
  60 s page ticket. /app/page serves the stored page once for that ticket, with a sandbox CSP
  (no allow-same-origin) that forbids all network access.

Nothing here opens a port: build_server takes an ALREADY listening socket. Identity = validated
Telegram initData (initdata.py) + a signed, short-lived launch token + one explicit allowlisted
Telegram user id. The page is re-read from the store on every request, never cached, and the store
is checked on every read (private dirs, plain regular file, sane size).
"""
import hashlib
import hmac
import json
import os
import re
import secrets
import socket
import stat
import threading
from base64 import urlsafe_b64decode, urlsafe_b64encode
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

import initdata

HERE = os.path.dirname(os.path.abspath(__file__))
LIMITS = {
    "body_bytes_session": 9216, "socket_timeout_s": 5,
    "launch_ttl_cap_s": 300, "launch_skew_s": 30,
    "ticket_ttl_s": 60, "max_tickets": 64, "page_max": 262144, "audit_max": 200,
}
CSP_APP = ("sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; "
           "connect-src 'none'; form-action 'none'; base-uri 'none'; frame-src 'none'; "
           "frame-ancestors 'self' https://web.telegram.org https://telegram.org")
_ORIGIN = re.compile(r"(https://[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?(:[0-9]{1,5})?|http://127\.0\.0\.1:[0-9]{1,5})")
_HEXDIGITS = set("0123456789abcdef")


def check_origin(o):
    """Only plain scheme://host[:port] is accepted; anything else (quotes, CR/LF, paths, userinfo, ';') is refused."""
    if not isinstance(o, str) or not _ORIGIN.fullmatch(o):
        raise ValueError("invalid origin")
    return o


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _is_hex(v, n):
    return isinstance(v, str) and len(v) == n and set(v) <= _HEXDIGITS


class ReadError(Exception):
    """A page could not be read. The reason is short ("store", "page_file") or None when simply absent."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def verify(key, token, now):
    """Return the launch token's payload dict, or None. Never raises."""
    try:
        if not isinstance(key, bytes) or len(key) != 32 or not isinstance(token, str):
            return None
        try:
            ver, p, sig = token.split(".")
        except ValueError:
            return None
        if ver != "v2" or not p or not sig:
            return None
        try:
            mac = hmac.new(key, ("v2." + p).encode("ascii"), hashlib.sha256).hexdigest()
        except (UnicodeEncodeError, UnicodeDecodeError, ValueError):
            return None
        if not hmac.compare_digest(mac.encode("ascii"), sig.encode("utf-8", "strict")):
            return None
        try:
            d = json.loads(urlsafe_b64decode(p + "=" * (-len(p) % 4)))
        except Exception:
            return None
        if not isinstance(d, dict) or set(d) != {"u", "p", "i", "e", "n"}:
            return None
        u, i, e = d["u"], d["i"], d["e"]
        if not (_is_int(u) and u > 0 and _is_hex(d["p"], 32) and _is_int(i) and _is_int(e)
                and 1 <= e - i <= LIMITS["launch_ttl_cap_s"] and _is_hex(d["n"], 16)):
            return None
        if e < now or i > now + LIMITS["launch_skew_s"]:
            return None
        return d
    except Exception:
        return None


def page_reader(home):
    """Return read_page(uid, page_id) -> bytes. On failure it raises ReadError("store"|"page_file"|None)."""
    tap = os.path.join(home, "tapglass")
    pages = os.path.join(tap, "pages")

    def _check_dir(path):
        try:
            st = os.lstat(path)
        except OSError:
            raise ReadError(None) from None
        if os.name == "posix":
            ok = stat.S_ISDIR(st.st_mode) and os.getuid() == st.st_uid and stat.S_IMODE(st.st_mode) & 0o077 == 0
        else:
            ok = stat.S_ISDIR(st.st_mode) and not os.path.islink(path)
        if not ok:
            raise ReadError("store")

    def read_page(uid, page_id):
        path = os.path.join(pages, "p.%d.%s.html" % (uid, page_id))
        for d in (tap, pages):
            _check_dir(d)
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) \
            | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_BINARY", 0)
        if os.name != "posix" and os.path.islink(path):
            raise ReadError("page_file")
        try:
            fd = os.open(path, flags)
        except FileNotFoundError:
            raise ReadError(None) from None
        except OSError:
            raise ReadError("page_file") from None
        try:
            st = os.fstat(fd)
            if os.name == "posix":
                ok = stat.S_ISREG(st.st_mode) and st.st_uid == os.getuid()
            else:
                ok = stat.S_ISREG(st.st_mode)
            if not ok or not 1 <= st.st_size <= LIMITS["page_max"]:
                raise ReadError("page_file")
            chunks = []
            while True:
                b = os.read(fd, 65536)
                if not b:
                    break
                chunks.append(b)
                if sum(len(c) for c in chunks) > LIMITS["page_max"]:
                    raise ReadError("page_file")
            return b"".join(chunks)
        except ReadError:
            raise
        except OSError:
            raise ReadError("page_file") from None
        finally:
            try:
                os.close(fd)
            except OSError:
                pass

    return read_page


class Config:
    def __init__(self, key, read_page, allow, bot_id_reader, public_key_hex, origin, ts_login, clock):
        if not isinstance(key, bytes) or len(key) != 32:
            raise ValueError("key must be 32 bytes")
        if not callable(read_page):
            raise ValueError("read_page")
        if not _is_int(allow) or allow <= 0:
            raise ValueError("allow must be one positive Telegram user id")
        if not callable(bot_id_reader) or not callable(clock):
            raise ValueError("bot_id_reader and clock must be callables")
        if not isinstance(public_key_hex, str) or not public_key_hex:
            raise ValueError("ed25519 mode needs the public key")
        self.key, self.read_page, self.allow = key, read_page, allow
        self.bot_id_reader, self.public_key_hex, self.ts_login = bot_id_reader, public_key_hex, ts_login
        self.origin = check_origin(origin)
        self.clock = clock
        self.audit = []                              # short reason strings, bounded
        self.lock = threading.Lock()
        self.used = {}                               # launch nonce -> expiry
        self.tickets = {}                            # ticket -> (uid, page_id, expiry)

    def note(self, reason):
        with self.lock:
            self.audit.append(reason)
            del self.audit[:-LIMITS["audit_max"]]

    def __repr__(self):                              # never print secrets
        return "Config(origin=%s, allow=%d)" % (self.origin, self.allow)


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, cfg, sock):
        self.cfg = cfg
        addr = sock.getsockname()
        super().__init__(addr, Handler, bind_and_activate=False)
        self.server_address = addr
        self.socket.close()                     # the placeholder socket made by socketserver
        self.socket = sock


def build_server(cfg, sock):
    """Serve cfg on an ALREADY listening socket. Never binds or listens itself."""
    return _Server(cfg, sock)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "tapglass"
    sys_version = ""

    def setup(self):
        self.timeout = LIMITS["socket_timeout_s"]
        super().setup()

    def log_message(self, *a):
        pass

    # ---- helpers
    def _send(self, status, body=b"", ctype="application/json", extra=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, status, obj, extra=None):
        self._send(status, json.dumps(obj).encode(), extra=extra)

    def _host_ok(self):
        if self.headers.get("Host") == self.server.cfg.origin.split("://", 1)[1]:
            return True
        # tailscale serve over a unix socket sends Host: localhost and the real
        # host in X-Forwarded-Host; accept only that exact pair.
        if getattr(self.server, "address_family", None) == socket.AF_UNIX:
            auth = self.server.cfg.origin.split("://", 1)[1]
            return (self.headers.get_all("Host") == ["localhost"]
                    and self.headers.get_all("X-Forwarded-Host") == [auth])
        return False

    def _body(self, limit):
        if "chunked" in (self.headers.get("Transfer-Encoding") or "").lower():
            self.close_connection = True
            self._json(400, {"error": "bad_request"}); return None
        cl = self.headers.get("Content-Length")
        if cl is None or not cl.isdigit():
            self.close_connection = True
            self._json(411, {"error": "length_required"}); return None
        n = int(cl)
        if n > limit:
            self.close_connection = True
            self._json(413, {"error": "too_large"}); return None
        if (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != "application/json":
            self.close_connection = True
            self._json(415, {"error": "json_only"}); return None
        data = self.rfile.read(n)
        try:
            obj = json.loads(data.decode("utf-8"))
        except ValueError:
            self._json(400, {"error": "bad_json"}); return None
        if not isinstance(obj, dict):
            self._json(400, {"error": "bad_json"}); return None
        return obj

    # ---- routing
    def _route(self):
        if not self._host_ok():
            self.close_connection = True
            self._json(421, {"error": "misdirected"}); return
        path = self.path.split("?", 1)[0]
        if self.command == "GET" and path == "/launch":
            csp = ("default-src 'none'; script-src 'self' https://telegram.org; style-src 'unsafe-inline'; connect-src 'self'; "
                   "frame-src 'self'; frame-ancestors 'self' https://web.telegram.org https://telegram.org; base-uri 'none'; form-action 'none'")
            self._send(200, _asset("shell.html"), "text/html; charset=utf-8", {"Content-Security-Policy": csp}); return
        if self.command == "GET" and path == "/shell.js":
            self._send(200, _asset("shell.js"), "application/javascript; charset=utf-8"); return
        if self.command == "POST" and path == "/session":
            self._session(); return
        if self.command == "GET" and path == "/app/page":
            self._page(); return
        self._json(404, {"error": "not_found"})

    do_GET = do_POST = do_HEAD = _route

    def do_PUT(self): self._json(405, {"error": "method"})
    do_DELETE = do_PATCH = do_OPTIONS = do_PUT
    do_TRACE = do_PUT

    # ---- endpoints
    def _page(self):
        cfg = self.server.cfg
        ts = parse_qs(self.path.split("?", 1)[1] if "?" in self.path else "", keep_blank_values=True).get("t", [])
        with cfg.lock:
            hit = cfg.tickets.pop(ts[0], None) if len(ts) == 1 else None
            now = cfg.clock()
            ok = hit is not None and now < hit[2]
        if not ok:
            cfg.note("page_ticket")
            self._json(404, {"error": "not_found"}); return
        uid, pid, _ = hit
        try:
            body = cfg.read_page(uid, pid)
        except Exception as e:
            reason = getattr(e, "reason", None)
            if reason:
                cfg.note(reason)
            self._json(404, {"error": "gone"}); return
        self._send(200, body, "text/html; charset=utf-8", {"Content-Security-Policy": CSP_APP})

    def _session(self):
        cfg = self.server.cfg
        obj = self._body(LIMITS["body_bytes_session"])
        if obj is None:
            return
        if set(obj) != {"launch", "init_data"} or not isinstance(obj["launch"], str) or not isinstance(obj["init_data"], str):
            self._json(400, {"error": "bad_request"}); return
        now = cfg.clock()
        lt = verify(cfg.key, obj["launch"], now)
        if lt is None:
            cfg.note("bad_launch")
            return self._json(401, {"error": "bad_launch"})
        try:
            bot_id = cfg.bot_id_reader()
        except RuntimeError:
            cfg.note("bot_id")
            return self._json(503, {"error": "not_ready"})
        ok, v = initdata.check_ed25519(obj["init_data"], bot_id, cfg.public_key_hex, cfg.clock())
        if not ok:
            cfg.note("init_" + v)
            return self._json(401, {"error": "init_" + v})
        if v != lt["u"]:
            cfg.note("user_mismatch")
            return self._json(401, {"error": "user_mismatch"})
        if v != cfg.allow:
            cfg.note("not_allowlisted")
            return self._json(401, {"error": "not_allowlisted"})
        with cfg.lock:
            now = cfg.clock()
            for n in [n for n, e in cfg.used.items() if e < now]:
                del cfg.used[n]
            for t in [t for t, s in cfg.tickets.items() if now >= s[2]]:
                del cfg.tickets[t]
            if lt["e"] < now:
                outcome = ("bad_launch", 401, {"error": "bad_launch"})
            elif lt["n"] in cfg.used:
                outcome = ("launch_reused", 401, {"error": "launch_reused"})
            elif len(cfg.tickets) >= LIMITS["max_tickets"]:
                outcome = ("ticket_cap", 503, {"error": "busy"})
            else:
                outcome = None
                cfg.used[lt["n"]] = lt["e"]
                ticket = secrets.token_urlsafe(32)
                cfg.tickets[ticket] = (v, lt["p"], now + LIMITS["ticket_ttl_s"])
        if outcome is not None:
            cfg.note(outcome[0])
            return self._json(outcome[1], outcome[2])
        try:
            page = cfg.read_page(v, lt["p"])
        except Exception as e:
            reason = getattr(e, "reason", None)
            if reason:
                cfg.note(reason)
            return self._json(404, {"error": "gone"})
        self._json(200, {"page": ticket})


def _asset(name):
    with open(os.path.join(HERE, name), "rb") as f:
        return f.read()
