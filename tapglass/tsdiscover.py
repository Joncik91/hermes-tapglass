"""Tailscale discovery: pure parsing of `tailscale status --json --peers=false` and
`tailscale serve status --json` output. Standard library only, never raises: bad
input becomes a problem string or a "not mapped" answer."""
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from collections import namedtuple

STEP_NOT_RUNNING = "Tailscale is not running"
STEP_CERTS_OFF = "HTTPS certificates are off in your tailnet"
STEP_UNREADABLE = "Tailscale status could not be read"
STEP_NOT_FOUND = "Tailscale was not found"
STEP_NO_ANSWER = "Tailscale did not answer"
STEP_FUNNEL = "Funnel is on for this address"

Status = namedtuple("Status", "dns login problem")
Served = namedtuple("Served", "mapped https_port funnel used")
Listed = namedtuple("Listed", "ports step")
_Listen = namedtuple("_Listen", "status serve step")

_DNS_RE = re.compile(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+")
_LOGIN_RE = re.compile(r"[A-Za-z0-9._%+@-]{3,254}")
_PROXY_FORMS = ("http://127.0.0.1:%d", "http://localhost:%d", "127.0.0.1:%d", "localhost:%d", "%d")


def _is_dict(x):
    return isinstance(x, dict)


def _load(data):
    try:
        obj = json.loads(data)
    except (ValueError, TypeError, RecursionError):
        return None
    return obj if _is_dict(obj) else None


def _port_key(key):
    """int for a decimal ASCII string 1-65535, else None."""
    if not (isinstance(key, str) and key.isascii() and key.isdecimal()):
        return None
    p = int(key)
    return p if 1 <= p <= 65535 else None


def _clean_name(name):
    if not isinstance(name, str):
        return None
    name = name.lower()
    if name.endswith("."):
        name = name[:-1]
    if not (1 <= len(name) <= 253) or not _DNS_RE.fullmatch(name):
        return None
    return name


def parse_status(data):
    """Parse status JSON into Status(dns, login, problem); problem is a STEP text or None."""
    d = _load(data)
    if not d or not _is_dict(d.get("Self")):
        return Status(None, None, STEP_UNREADABLE)
    if d.get("BackendState") != "Running":
        return Status(None, None, STEP_NOT_RUNNING)
    dns = _clean_name(d["Self"].get("DNSName"))
    if dns is None:
        return Status(None, None, STEP_UNREADABLE)
    certs = d.get("CertDomains")
    if not isinstance(certs, list) or dns not in [_clean_name(c) for c in certs]:
        return Status(None, None, STEP_CERTS_OFF)
    login = None
    tags = d["Self"].get("Tags")
    if not tags:
        user = d.get("User")
        uid = d["Self"].get("UserID")
        if _is_dict(user) and isinstance(uid, (str, int)):
            name = user.get(str(uid))
            if _is_dict(name):
                cand = name.get("LoginName")
                if isinstance(cand, str) and _LOGIN_RE.fullmatch(cand):
                    login = cand
    return Status(dns, login, None)


def _blocks(cfg):
    """Top-level config plus every dict-shaped Foreground block."""
    blocks = [cfg]
    fg = cfg.get("Foreground")
    if _is_dict(fg):
        blocks += [b for b in fg.values() if _is_dict(b)]
    return blocks


def _used_ports(cfg):
    used = set()
    for b in _blocks(cfg):
        tcp = b.get("TCP")
        if not _is_dict(tcp):
            continue
        for key in tcp:
            p = _port_key(key)
            if p is not None:
                used.add(p)
    return used


def _mapped_ports(cfg, dns, port):
    """Ports mapped at the TOP level only, by the strict rules."""
    tcp = cfg.get("TCP")
    web = cfg.get("Web")
    if not _is_dict(tcp) or not _is_dict(web):
        return []
    targets = {form % port for form in _PROXY_FORMS}
    mapped = []
    for key, entry in tcp.items():
        p = _port_key(key)
        if p is None or not _is_dict(entry) or entry.get("HTTPS") is not True:
            continue
        w = web.get("%s:%d" % (dns, p))
        if not _is_dict(w):
            continue
        handlers = w.get("Handlers")
        root = handlers.get("/") if _is_dict(handlers) else None
        if not _is_dict(root):
            continue
        proxy = root.get("Proxy")
        if isinstance(proxy, str) and proxy.rstrip("/") in targets:
            mapped.append(p)
    return mapped


def _proxy_targets(proxy, port):
    """True for a Proxy string that is one of the port's forms, with or without a path."""
    if not isinstance(proxy, str):
        return False
    value = proxy.rstrip("/")
    return any(value == form % port or value.startswith((form % port) + "/") for form in _PROXY_FORMS)


def _reaching_keys(cfg, port):
    """Web keys (host:port) of any block whose Handlers hold a Proxy that targets port."""
    keys = set()
    for b in _blocks(cfg):
        web = b.get("Web")
        if not _is_dict(web):
            continue
        for key, entry in web.items():
            handlers = entry.get("Handlers") if _is_dict(entry) else None
            if not _is_dict(handlers):
                continue
            if any(_is_dict(h) and _proxy_targets(h.get("Proxy"), port) for h in handlers.values()):
                keys.add(key)
    return keys


def _funnel_allowed(cfg, key):
    """True when some block allows Funnel for the key."""
    return any(_is_dict(b.get("AllowFunnel")) and b["AllowFunnel"].get(key) is True for b in _blocks(cfg))


def parse_serve(data, dns, port):
    """Parse serve JSON into Served(mapped, https_port, funnel, used)."""
    cfg = _load(data)
    if cfg is None:
        return Served(False, None, False, frozenset())
    used = frozenset(_used_ports(cfg))
    mapped = _mapped_ports(cfg, dns, port)
    if not mapped:
        return Served(False, None, False, used)
    https_port = 443 if 443 in mapped else min(mapped)
    funnel = any(_funnel_allowed(cfg, key) for key in _reaching_keys(cfg, port))
    return Served(True, https_port, funnel, used)


def origin_for(dns, https_port):
    """The https origin for a host and port."""
    return "https://" + dns if https_port == 443 else "https://%s:%d" % (dns, https_port)


def pick_https_port(used):
    """First free candidate among 443, 8443, 10000."""
    for p in (443, 8443, 10000):
        if p not in used:
            return p
    return None


def step_serve_missing(port):
    return "Tailscale Serve does not point at port %d" % port


CANDIDATES = {
    "linux": ("/usr/bin/tailscale", "/usr/sbin/tailscale", "/usr/local/bin/tailscale"),
    "darwin": ("/usr/local/bin/tailscale", "/opt/homebrew/bin/tailscale",
               "/Applications/Tailscale.app/Contents/MacOS/Tailscale"),
    "win32": ("C:\\Program Files\\Tailscale\\tailscale.exe",),
}

_ARGS = {"status": ("status", "--json", "--peers=false"), "serve": ("serve", "status", "--json")}

Ran = namedtuple("Ran", "data problem")
Result = namedtuple("Result", "origin login https_port funnel used step")

_CAP = 262144
_DEADLINE = 2.0
_POLL = 0.05
_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_BINARY = getattr(os, "O_BINARY", 0)


def _executable(path):
    """True for a regular file we are allowed to execute."""
    try:
        if not stat.S_ISREG(os.stat(path).st_mode):
            return False
    except OSError:
        return False
    return os.name == "nt" or os.access(path, os.X_OK)


def find_binary(setting):
    """An absolute path to a tailscale binary: a given setting is used alone, never a fallback;
    otherwise the first valid candidate."""
    if setting is not None:
        if not os.path.isabs(setting) or not _executable(setting):
            return None
        return setting
    for path in CANDIDATES.get(sys.platform, ()):
        if _executable(path):
            return path
    return None


def _drain(fd):
    """The output read through the descriptor, capped; None when it exceeds CAP."""
    total = bytearray()
    os.lseek(fd, 0, 0)
    while True:
        chunk = os.read(fd, 65536)
        if not chunk:
            break
        total += chunk
        if len(total) > _CAP:
            return None
    return bytes(total)


def _reap_group(pid):
    """Wait, briefly, until a killed process group is fully gone, so no member can still write."""
    end = time.monotonic() + 0.25
    while time.monotonic() < end:
        try:
            os.killpg(pid, 0)
        except ProcessLookupError:
            return
        except PermissionError:
            return
        time.sleep(0.005)


def run(binary, which):
    """Run one tailscale command to a private temp file; Ran(data, None) or Ran(None, STEP)."""
    deadline = time.monotonic() + _DEADLINE
    try:
        d = tempfile.mkdtemp(prefix="tapglass-ts-")
    except OSError:
        return Ran(None, STEP_UNREADABLE)
    try:
        fd = os.open(os.path.join(d, "out"), os.O_RDWR | os.O_CREAT | os.O_EXCL | _NOFOLLOW | _BINARY, 0o600)
    except OSError:
        shutil.rmtree(d, True)
        return Ran(None, STEP_UNREADABLE)
    try:
        argv = [binary, *_ARGS[which]]
        kw = {}
        if os.name == "nt":
            kw["creationflags"] = subprocess.CREATE_NO_WINDOW
        child = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=fd, stderr=subprocess.DEVNULL,
                                 close_fds=True, start_new_session=(os.name != "nt"), shell=False, **kw)
        over = False
        while True:
            if os.fstat(fd).st_size > _CAP:
                over = True
            if child.poll() is not None or over or time.monotonic() >= deadline:
                break
            time.sleep(_POLL)
        running = child.poll() is None
        if os.name != "nt":
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            _reap_group(child.pid)
        elif running:
            child.kill()
        try:
            child.wait(timeout=1)
        except subprocess.TimeoutExpired:
            pass
        if over or os.fstat(fd).st_size > _CAP:
            return Ran(None, STEP_UNREADABLE)
        if running:
            return Ran(None, STEP_NO_ANSWER)
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return Ran(None, STEP_UNREADABLE)
        data = _drain(fd)
        if data is None:
            return Ran(None, STEP_UNREADABLE)
        if child.returncode != 0 or not data or _load(data) is None:
            return Ran(None, STEP_UNREADABLE)
        return Ran(data, None)
    except OSError:
        return Ran(None, STEP_UNREADABLE)
    finally:
        os.close(fd)
        for _ in range(20):  # Windows: a program just stopped may still hold the file
            shutil.rmtree(d, ignore_errors=True)
            if not os.path.exists(d):
                break
            time.sleep(0.05)


def _listen(setting):
    """Find tailscale, run status and serve status; their parsed status and serve output, or the step."""
    binary = find_binary(setting)
    if binary is None:
        return _Listen(None, None, STEP_NOT_FOUND)
    st_run = run(binary, "status")
    if st_run.problem is not None:
        return _Listen(None, None, st_run.problem)
    st = parse_status(st_run.data)
    if st.problem is not None:
        return _Listen(None, None, st.problem)
    got = run(binary, "serve")
    if got.problem is not None:
        return _Listen(None, None, got.problem)
    return _Listen(st, got.data, None)


def served_ports(data, dns):
    """The local ports shared at / on an HTTPS port, sorted, each once; the same rule as parse_serve's mapped."""
    cfg = _load(data)
    if cfg is None:
        return []
    web = cfg.get("Web")
    if not _is_dict(web):
        return []
    keep = set()
    for entry in web.values():
        handlers = entry.get("Handlers") if _is_dict(entry) else None
        root = handlers.get("/") if _is_dict(handlers) else None
        proxy = root.get("Proxy") if _is_dict(root) else None
        if not isinstance(proxy, str):
            continue
        tail = proxy.rstrip("/")
        candidate = _port_key(tail.rpartition(":")[2])
        if candidate is not None and _mapped_ports(cfg, dns, candidate):
            keep.add(candidate)
    return sorted(keep)


def served(setting):
    """The local ports shared at /, or the step that blocks the listing; the same two reads as discover."""
    got = _listen(setting)
    if got.step is not None:
        return Listed([], got.step)
    return Listed(served_ports(got.serve, got.status.dns), None)


def discover(setting, port):
    """Find tailscale, run status and serve, and map the port to an origin. Never raises."""
    got = _listen(setting)
    if got.step is not None:
        return Result(None, None, None, False, frozenset(), got.step)
    st = got.status
    sv = parse_serve(got.serve, st.dns, port)
    if not sv.mapped:
        return Result(None, st.login, None, False, sv.used, step_serve_missing(port))
    return Result(origin_for(st.dns, sv.https_port), st.login, sv.https_port, sv.funnel, sv.used, None)
