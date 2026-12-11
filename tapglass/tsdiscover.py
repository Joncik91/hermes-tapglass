"""Tailscale discovery: pure parsing of `tailscale status --json --peers=false` and
`tailscale serve status --json` output. Standard library only, never raises: bad
input becomes a problem string or a "not mapped" answer."""
import json
import re
from collections import namedtuple

STEP_NOT_RUNNING = "Tailscale is not running"
STEP_CERTS_OFF = "HTTPS certificates are off in your tailnet"
STEP_UNREADABLE = "Tailscale status could not be read"

Status = namedtuple("Status", "dns login problem")
Served = namedtuple("Served", "mapped https_port funnel used")

_DNS_RE = re.compile(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+")
_LOGIN_RE = re.compile(r"[A-Za-z0-9._%+@-]{3,254}")
_PROXY_FORMS = ("http://127.0.0.1:%d", "http://localhost:%d", "127.0.0.1:%d", "localhost:%d", "%d")


def _is_dict(x):
    return isinstance(x, dict)


def _load(data):
    try:
        obj = json.loads(data)
    except (ValueError, TypeError):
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
    key = "%s:%d" % (dns, https_port)
    funnel = any(
        _is_dict(b.get("AllowFunnel")) and b["AllowFunnel"].get(key) is True
        for b in _blocks(cfg)
    )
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
