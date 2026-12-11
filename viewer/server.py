"""Tapglass Mini App proof server (M1): ONE LOOPBACK-ONLY listener = one origin.

  /launch (shell page), /shell.js, /shell_validate.js, POST /session, POST /api/score
  /app/game : the generated app, or (when cfg.page is set) the page handed over for this window, served only
              against a one-use ticket from /session that lives 60 s. Its response carries `Content-Security-Policy: sandbox allow-scripts; ...`
              (no allow-same-origin), so the browser gives it an opaque origin even if opened directly; it is also
              framed with an iframe sandbox="allow-scripts". CSP forbids all network from it. The session token
              lives only in the shell's JS memory.

Nothing here opens a public port: build_servers refuses any non-loopback host. Exposure (e.g. a tailnet-only
HTTPS front) is a separate step needing owner approval. Fixed asset table: no filesystem path comes from a request.
Identity = validated Telegram initData (miniapp/initdata.py) + a signed, short-lived launch token minted by the bot
side + an explicit allowlist of Telegram user ids. This proves an identity for THIS app only: it is not a way to
log into an existing app (a CRM etc.); that needs its own verified authentication integration.
"""
import hashlib
import hmac
import json
import os
import re
import secrets
import socket
import time
from base64 import urlsafe_b64decode, urlsafe_b64encode
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

import initdata

HERE = os.path.dirname(os.path.abspath(__file__))
LIMITS = {
    "body_bytes_session": 9216, "body_bytes_score": 256, "socket_timeout_s": 5,
    "session_ttl_s": 1800, "session_idle_s": 600, "max_sessions": 20, "launch_ttl_cap_s": 300, "audit_max": 200,
    "score_rate_per_s": 5, "max_scores_per_session": 100, "score_max": 1_000_000,
}
PAGE_TICKET_TTL_S = 60                         # a page ticket opens the handed-over page once, within this time
LOOPBACK = ("127.0.0.1", "localhost")
APP_ID = "game"
CSP_APP = ("sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; "
           "connect-src 'none'; form-action 'none'; base-uri 'none'; frame-src 'none'; "
           "frame-ancestors 'self' https://web.telegram.org https://telegram.org")
_ORIGIN = re.compile(r"(https://[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?(:[0-9]{1,5})?|http://127\.0\.0\.1:[0-9]{1,5})")


def check_origin(o):
    """Only plain scheme://host[:port] is accepted; anything else (quotes, CR/LF, paths, userinfo, ';') is refused."""
    if not isinstance(o, str) or not _ORIGIN.fullmatch(o):
        raise ValueError("invalid origin")
    return o


def _asset(name):
    with open(os.path.join(HERE, name), "rb") as f:
        return f.read()


def mint_launch_token(secret, user_id, app_id, now, ttl):
    if not isinstance(ttl, int) or not 1 <= ttl <= LIMITS["launch_ttl_cap_s"]:
        raise ValueError("launch ttl out of range")
    p = urlsafe_b64encode(json.dumps({"u": user_id, "a": app_id, "e": int(now) + ttl, "n": secrets.token_hex(8)}, separators=(",", ":")).encode()).decode().rstrip("=")
    return "v1.%s.%s" % (p, hmac.new(secret, ("v1." + p).encode(), hashlib.sha256).hexdigest())


def verify_launch_token(secret, token, now):
    try:
        ver, p, sig = token.split(".")
        if ver != "v1" or not hmac.compare_digest(hmac.new(secret, ("v1." + p).encode(), hashlib.sha256).hexdigest().encode(), sig.encode()):
            return None
        d = json.loads(urlsafe_b64decode(p + "=" * (-len(p) % 4)))
        if not isinstance(d, dict) or not isinstance(d.get("u"), int) or isinstance(d["u"], bool) or d.get("a") != APP_ID \
                or not isinstance(d.get("e"), int) or d["e"] < now or not isinstance(d.get("n"), str) or not 8 <= len(d["n"]) <= 32:
            return None
        return d
    except Exception:
        return None


class Config:
    def __init__(self, bot_id, mode, public_key_hex, bot_token, allowlist, launch_secret, now, origin):
        if mode not in ("ed25519", "hmac"):
            raise ValueError("mode")
        if mode == "hmac" and not bot_token:
            raise ValueError("hmac mode needs the bot token")
        if mode == "ed25519" and not public_key_hex:
            raise ValueError("ed25519 mode needs the public key")
        if not isinstance(launch_secret, bytes) or len(launch_secret) < 32:
            raise ValueError("launch secret must be >= 32 bytes")
        if not isinstance(allowlist, (set, frozenset)) or not allowlist or not all(isinstance(x, int) and not isinstance(x, bool) and x > 0 for x in allowlist):
            raise ValueError("allowlist must be a non-empty set of positive integer user ids")
        self.bot_id, self.mode, self.public_key_hex, self._bot_token = bot_id, mode, public_key_hex, bot_token
        self.allowlist, self._launch_secret, self.now = frozenset(allowlist), launch_secret, now
        self.origin = check_origin(origin)
        self.audit, self.sessions, self.lock = [], {}, __import__("threading").Lock()
        self.denied_total, self.consumed = 0, {}      # consumed: launch nonce -> expiry (bounded by the launch ttl cap)
        self.page, self.page_tickets = None, {}       # page: bytes handed over for this window; tickets: ticket -> expiry

    def note(self, reason):
        with self.lock:
            self.denied_total += 1
            self.audit.append(reason)
            del self.audit[:-LIMITS["audit_max"]]

    def __repr__(self):                         # never print secrets
        return "Config(mode=%s, bot_id=%s, allowlist=%d ids)" % (self.mode, self.bot_id, len(self.allowlist))

    def validate_init(self, init_data):
        now = self.now()
        if self.mode == "ed25519":
            return initdata.check_ed25519(init_data, self.bot_id, self.public_key_hex, now)
        return initdata.check_hmac(init_data, self._bot_token, now)

    def verify_launch(self, token):
        return verify_launch_token(self._launch_secret, token, self.now()) if isinstance(token, str) else None


def build_server(cfg, port=0, host="127.0.0.1"):
    if host not in LOOPBACK:
        raise ValueError("refusing to bind a non-loopback address: %r" % (host,))
    srv = ThreadingHTTPServer((host, port), type("H", (Handler,), {"cfg": cfg}))
    srv.daemon_threads = True
    return srv


class Handler(BaseHTTPRequestHandler):
    cfg = None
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
        if self.headers.get("Host") == self.cfg.origin.split("://", 1)[1]:
            return True
        # tailscale serve over a unix socket sends Host: localhost and the real
        # host in X-Forwarded-Host; accept only that exact pair.
        if self.server.address_family == socket.AF_UNIX:
            auth = self.cfg.origin.split("://", 1)[1]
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
        path = self.path.split("?", 1)[0]          # routes match the path only; the query (?lt=...) is read by the page's JS
        if self.command == "GET" and path == "/app/game":
            self._app(); return
        if self.command == "GET" and path == "/launch":
            csp = ("default-src 'none'; script-src 'self' https://telegram.org; style-src 'unsafe-inline'; connect-src 'self'; "
                   "frame-src 'self'; frame-ancestors 'self' https://web.telegram.org https://telegram.org; base-uri 'none'; form-action 'none'")
            self._send(200, _asset("shell.html"), "text/html; charset=utf-8", {"Content-Security-Policy": csp}); return
        if self.command == "GET" and path in ("/shell.js", "/shell_validate.js"):
            self._send(200, _asset(path[1:]), "application/javascript; charset=utf-8"); return
        if self.command == "POST" and path == "/session":
            self._session(); return
        if self.command == "POST" and path == "/api/score":
            self._score(); return
        self._json(404, {"error": "not_found"})

    do_GET = do_POST = do_HEAD = _route

    def do_PUT(self): self._json(405, {"error": "method"})
    do_DELETE = do_PATCH = do_OPTIONS = do_PUT

    def do_TRACE(self): self._json(405, {"error": "method"})

    # ---- endpoints
    def _purge(self, now):
        for t in [t for t, s in self.cfg.sessions.items() if now >= s["exp"] or now - s["seen"] > LIMITS["session_idle_s"]]:
            del self.cfg.sessions[t]

    def _app(self):
        page = self.cfg.page
        if page is None:
            self._send(200, _asset("game.html"), "text/html; charset=utf-8", {"Content-Security-Policy": CSP_APP}); return
        ts = parse_qs(self.path.split("?", 1)[1] if "?" in self.path else "", keep_blank_values=True).get("t", [])
        with self.cfg.lock:
            exp = self.cfg.page_tickets.pop(ts[0], None) if len(ts) == 1 else None
            ok = exp is not None and self.cfg.now() < exp
        if not ok:
            self.cfg.note("page_ticket")
            self._json(404, {"error": "not_found"}); return
        self._send(200, page, "text/html; charset=utf-8", {"Content-Security-Policy": CSP_APP})

    def _deny(self, reason):
        self.cfg.note(reason)
        self._json(401, {"error": "denied"})

    def _session(self):
        obj = self._body(LIMITS["body_bytes_session"])
        if obj is None:
            return
        if set(obj) != {"launch", "init_data"} or not isinstance(obj["launch"], str) or not isinstance(obj["init_data"], str):
            self._json(400, {"error": "bad_request"}); return
        lt = self.cfg.verify_launch(obj["launch"])
        if lt is None:
            return self._deny("bad_launch")
        ok, v = self.cfg.validate_init(obj["init_data"])
        if not ok:
            return self._deny("init_" + v)
        if v != lt["u"]:
            return self._deny("user_mismatch")
        if not initdata.authorize(v, self.cfg.allowlist):
            return self._deny("not_allowlisted")
        with self.cfg.lock:
            now = self.cfg.now()
            self._purge(now)
            if len(self.cfg.sessions) >= LIMITS["max_sessions"]:
                self.cfg.audit.append("session_cap")
                del self.cfg.audit[:-LIMITS["audit_max"]]
                self._json(503, {"error": "busy"}); return
            for n, e in [(n, e) for n, e in self.cfg.consumed.items() if e < now]:
                del self.cfg.consumed[n]
            if lt["n"] in self.cfg.consumed:
                self.cfg.denied_total += 1
                self.cfg.audit.append("launch_reused")
                del self.cfg.audit[:-LIMITS["audit_max"]]
                self._json(401, {"error": "denied"}); return
            self.cfg.consumed[lt["n"]] = lt["e"]
            tok = secrets.token_urlsafe(32)
            self.cfg.sessions[tok] = {"uid": v, "exp": now + LIMITS["session_ttl_s"], "seen": now, "stamps": [], "n": 0, "best": 0}
            reply = {"session": tok, "expires_in": LIMITS["session_ttl_s"]}
            if self.cfg.page is not None:
                for t in [t for t, e in self.cfg.page_tickets.items() if now >= e]:
                    del self.cfg.page_tickets[t]
                reply["page"] = secrets.token_urlsafe(32)
                self.cfg.page_tickets[reply["page"]] = now + PAGE_TICKET_TTL_S
        self._json(200, reply)

    def _score(self):
        auth = self.headers.get("Authorization") or ""
        tok = auth[7:] if auth.startswith("Bearer ") else ""
        with self.cfg.lock:
            now = self.cfg.now()
            self._purge(now)
            s = self.cfg.sessions.get(tok)
            if s is None:
                self.cfg.denied_total += 1
                self.cfg.audit.append("no_session")
                del self.cfg.audit[:-LIMITS["audit_max"]]
                self._json(401, {"error": "denied"}); return
            s["seen"] = now
        obj = self._body(LIMITS["body_bytes_score"])
        if obj is None:
            return
        v = obj.get("value")
        if set(obj) != {"value"} or not isinstance(v, int) or isinstance(v, bool) or not 0 <= v <= LIMITS["score_max"]:
            self._json(400, {"error": "bad_value"}); return
        with self.cfg.lock:
            s["stamps"] = [t for t in s["stamps"] if now - t < 1]
            if len(s["stamps"]) >= LIMITS["score_rate_per_s"] or s["n"] >= LIMITS["max_scores_per_session"]:
                self._json(429, {"error": "rate"}); return
            s["stamps"].append(now); s["n"] += 1
            s["best"] = max(s["best"], v)
            best = s["best"]
        self._json(200, {"best": best})


def verify(key, token, now):
    raise NotImplementedError


def page_reader(home):
    raise NotImplementedError
