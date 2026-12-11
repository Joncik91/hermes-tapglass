"""Tailscale discovery, parse part (C1-C5). Real path: the parse functions run on tests/fixtures/tailscale/*.json,
scrubbed copies of what `tailscale status --json --peers=false` and `tailscale serve status --json` printed
on a real host (Tailscale 1.104.6, 11 Dec 2026)."""
import copy
import json
import os
import random
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "viewer"))
from tapglass import tsdiscover as T  # noqa: E402
import server as S  # noqa: E402

FIX = os.path.join(ROOT, "tests", "fixtures", "tailscale")
HOST = "machine.example.ts.net"
P = 8795

NOT_RUNNING = "Tailscale is not running"
CERTS_OFF = "HTTPS certificates are off in your tailnet"
UNREADABLE = "Tailscale status could not be read"


def fixture(name):
    with open(os.path.join(FIX, name), "rb") as f:
        return json.load(f)


def raw(obj):
    return json.dumps(obj).encode()


def status_with(**changes):
    d = fixture("status.json")
    for key, value in changes.items():
        if key == "self":
            d["Self"].update(value)
        else:
            d[key] = value
    return d


def drop(d, *path):
    for key in path[:-1]:
        d = d[key]
    del d[path[-1]]


def serve_map(*entries, funnel=(), host=HOST, proxy="http://127.0.0.1:%d" % P, mount="/", https=True):
    """A top-level serve config: one TCP and one Web entry for every port in entries."""
    d = {"TCP": {}, "Web": {}}
    for p in entries:
        d["TCP"][str(p)] = {"HTTPS": https}
        d["Web"]["%s:%d" % (host, p)] = {"Handlers": {mount: {"Proxy": proxy}}}
    if funnel:
        d["AllowFunnel"] = {"%s:%d" % (HOST, p): True for p in funnel}
    return d


class StatusFixture(unittest.TestCase):
    def test_C1_real_capture(self):
        st = T.parse_status(open(os.path.join(FIX, "status.json"), "rb").read())
        self.assertEqual(st.dns, HOST)
        self.assertEqual(st.login, "owner@github")
        self.assertIsNone(st.problem)


class ServeFixture(unittest.TestCase):
    def test_C2_real_capture_origin(self):
        data = open(os.path.join(FIX, "serve.json"), "rb").read()
        sv = T.parse_serve(data, HOST, P)
        self.assertTrue(sv.mapped)
        self.assertEqual(sv.https_port, 8443)
        self.assertEqual(T.origin_for(HOST, sv.https_port), "https://machine.example.ts.net:8443")
        plain = serve_map(443)
        sv = T.parse_serve(raw(plain), HOST, P)
        self.assertEqual(sv.https_port, 443)
        self.assertEqual(T.origin_for(HOST, sv.https_port), "https://machine.example.ts.net")


class StatusVariants(unittest.TestCase):
    def parse(self, d):
        return T.parse_status(d if isinstance(d, bytes) else raw(d))

    def test_C3_dns_lowercased_and_dot_stripped(self):
        st = self.parse(status_with(self={"DNSName": "Machine.Example.TS.net."}, CertDomains=["machine.example.ts.net"]))
        self.assertIsNone(st.problem)
        self.assertEqual(st.dns, HOST)

    def test_C3_not_running(self):
        for state in ("Stopped", "NeedsLogin"):
            self.assertEqual(self.parse(status_with(BackendState=state)).problem, NOT_RUNNING)

    def test_C3_certificates_off(self):
        d = status_with()
        drop(d, "CertDomains")
        self.assertEqual(self.parse(d).problem, CERTS_OFF)
        self.assertEqual(self.parse(status_with(CertDomains=[])).problem, CERTS_OFF)
        self.assertEqual(self.parse(status_with(CertDomains=["other.example.org"])).problem, CERTS_OFF)

    def test_C3_login_is_none_not_a_failure(self):
        tagged = self.parse(status_with(self={"Tags": ["tag:x"]}))
        self.assertIsNone(tagged.problem)
        self.assertEqual(tagged.dns, HOST)
        self.assertIsNone(tagged.login)
        d = status_with()
        d["User"]["1"]["LoginName"] = "a b"
        spaced = self.parse(d)
        self.assertIsNone(spaced.problem)
        self.assertIsNone(spaced.login)
        d = status_with()
        d["User"] = {}
        nouser = self.parse(d)
        self.assertIsNone(nouser.problem)
        self.assertIsNone(nouser.login)

    def test_C3_unreadable_bytes(self):
        for blob in (b"not json", b"[]", b"{}", b""):
            self.assertEqual(self.parse(blob).problem, UNREADABLE, blob)

    def test_C3_bad_dns_names(self):
        long_name = ("a" * 63 + ".") * 4 + "com"
        self.assertGreater(len(long_name), 253)
        for bad in ("5", "a..b", "a_b.c", long_name):
            st = self.parse(status_with(self={"DNSName": bad + "."}, CertDomains=[bad]))
            self.assertEqual(st.problem, UNREADABLE, bad)

    def test_C3_never_raises_on_wrong_types(self):
        for d in (status_with(Self="x"), status_with(Self=None), status_with(self={"DNSName": 5}),
                  status_with(CertDomains="x"), status_with(User=[]), status_with(self={"UserID": "x"})):
            st = self.parse(d)
            self.assertTrue(st.problem is None or isinstance(st.problem, str), d)
            self.assertTrue(st.problem is not None or isinstance(st.dns, str), d)


class ServeVariants(unittest.TestCase):
    def mapped(self, blob):
        return T.parse_serve(blob, HOST, P).mapped

    def test_C4_empty_configs_are_not_mapped(self):
        for blob in (raw({}), raw(None), b""):
            self.assertFalse(self.mapped(blob), blob)

    def test_C4_proxy_forms_are_mapped(self):
        for form in ("http://127.0.0.1:%d", "http://localhost:%d", "127.0.0.1:%d", "localhost:%d", "%d"):
            for tail in ("", "/"):
                self.assertTrue(self.mapped(raw(serve_map(8443, proxy=(form % P) + tail))), form + tail)

    def test_C4_not_mapped_cases(self):
        cases = {
            "mount /x only": serve_map(8443, mount="/x"),
            "path below": serve_map(8443, proxy="http://127.0.0.1:%d/sub" % P),
            "https false": serve_map(8443, https=False),
            "other host": serve_map(8443, host="other.example.org"),
            "wrong port": serve_map(8443, proxy="http://127.0.0.1:%d" % (P + 1)),
        }
        missing = serve_map(8443)
        missing["TCP"]["8443"] = {}
        cases["https missing"] = missing
        cases["foreground only"] = {"Foreground": {"s1": serve_map(8443)}}
        for label, d in cases.items():
            self.assertFalse(self.mapped(raw(d)), label)

    def test_C4_lowest_port_wins_443_first(self):
        for ports, want in (((8443, 443), 443), ((80, 443), 443), ((10000, 8443), 8443)):
            sv = T.parse_serve(raw(serve_map(*ports)), HOST, P)
            self.assertEqual(sv.https_port, want, ports)

    def test_C4_funnel_anywhere_is_seen(self):
        top = serve_map(8443, funnel=(8443,))
        self.assertTrue(T.parse_serve(raw(top), HOST, P).funnel)
        inner = serve_map(8443)
        inner["Foreground"] = {"s1": {"AllowFunnel": {"%s:8443" % HOST: True}}}
        self.assertTrue(T.parse_serve(raw(inner), HOST, P).funnel)
        self.assertFalse(T.parse_serve(raw(serve_map(8443)), HOST, P).funnel)


class UsedPorts(unittest.TestCase):
    def used(self, d):
        return T.parse_serve(raw(d), HOST, P).used

    def test_C5_pick_https_port(self):
        fg = {"TCP": {"443": {"HTTPS": True}}, "Foreground": {"s1": {"TCP": {"8443": {"HTTPS": True}}}}}
        cases = (({}, set(), 443),
                 ({"TCP": {"443": {}}}, {443}, 8443),
                 ({"TCP": {"443": {}, "8443": {}}}, {443, 8443}, 10000),
                 ({"TCP": {"443": {}, "8443": {}, "10000": {}}}, {443, 8443, 10000}, None),
                 (fg, {443, 8443}, 10000))
        for d, used, want in cases:
            self.assertEqual(set(self.used(d)), used, d)
            self.assertEqual(T.pick_https_port(self.used(d)), want, d)


# ---- the generated input space (seed 20261213, 500 configs) -------------------------------------------------

FORMS = ("http://127.0.0.1:%d", "http://localhost:%d", "127.0.0.1:%d", "localhost:%d", "%d")
JUNK = (None, 5, [], {}, "", "x", True, 1.5, "http://127.0.0.1:", ":%d", "http://[::1]:%d", "ftp://127.0.0.1:%d")


def gen_config(rnd):
    def maybe(v, other):
        return v if rnd.random() < 0.9 else other

    def ports():
        n = rnd.randint(0, 3)
        return [rnd.choice([443, 8443, 10000, P, 80, rnd.randint(1, 65535), 0, 70000]) for _ in range(n)]

    def block():
        b = {}
        chosen = ports()
        if rnd.random() < 0.9:
            tcp = {}
            for p in chosen:
                key = str(p) if rnd.random() < 0.95 else rnd.choice(["x", "", "-1", "0x1bb", " 443"])
                tcp[key] = rnd.choice([{"HTTPS": True}] * 6 + [{"HTTPS": False}, {}, {"HTTPS": "yes"}, None, 5])
            b["TCP"] = maybe(tcp, rnd.choice([None, 5, [], "x"]))
        if rnd.random() < 0.9:
            web = {}
            for p in chosen + ports()[:1]:
                host = rnd.choice([HOST] * 5 + ["other.example.org"])
                mounts = {}
                for _ in range(rnd.randint(1, 2)):
                    proxy = rnd.choice(FORMS) % rnd.choice([P] * 5 + [P + 1]) + rnd.choice(["", "", "/", "/sub"])
                    if rnd.random() < 0.15:
                        proxy = rnd.choice(JUNK)
                        proxy = proxy % P if isinstance(proxy, str) and "%d" in proxy else proxy
                    mounts[rnd.choice(["/"] * 3 + ["/x"])] = maybe({"Proxy": proxy}, rnd.choice([None, 5, []]))
                web["%s:%d" % (host, p)] = maybe({"Handlers": maybe(mounts, rnd.choice([None, 5, []]))}, rnd.choice([None, 5]))
            b["Web"] = maybe(web, rnd.choice([None, 5, [], "x"]))
        if rnd.random() < 0.3:
            b["AllowFunnel"] = maybe({"%s:%d" % (HOST, p): rnd.choice([True, False, "yes"]) for p in ports()}, rnd.choice([None, 5]))
        return b

    d = block()
    if rnd.random() < 0.4:
        d["Foreground"] = maybe({"s%d" % i: block() for i in range(rnd.randint(0, 2))}, rnd.choice([None, 5, [], "x"]))
    return maybe(d, rnd.choice([None, 5, [], "x", True]))


def is_dict(x):
    return isinstance(x, dict)


def proxy_is_mine(proxy):
    if not isinstance(proxy, str):
        return False
    return proxy.rstrip("/") in [f % P for f in FORMS]


def oracle(cfg):
    """(mapped, https_port, used) by the rules of the spec, written independently of the implementation."""
    used = set()
    blocks = [cfg] if is_dict(cfg) else []
    if is_dict(cfg) and is_dict(cfg.get("Foreground")):
        blocks += [b for b in cfg["Foreground"].values() if is_dict(b)]
    for b in blocks:
        if is_dict(b.get("TCP")):
            for key in b["TCP"]:
                if isinstance(key, str) and key.isdecimal() and key.isascii() and 1 <= int(key) <= 65535:
                    used.add(int(key))
    mapped = []
    if is_dict(cfg) and is_dict(cfg.get("TCP")) and is_dict(cfg.get("Web")):
        for key, entry in cfg["TCP"].items():
            if not (isinstance(key, str) and key.isdecimal() and key.isascii() and 1 <= int(key) <= 65535):
                continue
            if not (is_dict(entry) and entry.get("HTTPS") is True):
                continue
            web = cfg["Web"].get("%s:%s" % (HOST, int(key)))
            handlers = web.get("Handlers") if is_dict(web) else None
            root = handlers.get("/") if is_dict(handlers) else None
            if is_dict(root) and proxy_is_mine(root.get("Proxy")):
                mapped.append(int(key))
    if not mapped:
        return False, None, used
    return True, (443 if 443 in mapped else min(mapped)), used


class GeneratedServeConfigs(unittest.TestCase):
    def test_C4_C5_generated_configs(self):
        rnd = random.Random(20261213)
        seen_mapped = seen_unmapped = 0
        for i in range(500):
            cfg = gen_config(rnd)
            sv = T.parse_serve(json.dumps(cfg).encode(), HOST, P)
            mapped, port, used = oracle(cfg)
            self.assertEqual(sv.mapped, mapped, (i, cfg))
            self.assertEqual(set(sv.used), used, (i, cfg))
            if mapped:
                seen_mapped += 1
                self.assertEqual(sv.https_port, port, (i, cfg))
                origin = T.origin_for(HOST, sv.https_port)
                self.assertEqual(origin, "https://" + HOST + ("" if port == 443 else ":" + str(port)))
                S.check_origin(origin)
                self.assertLessEqual(origin[len("https://"):].count(":"), 1)
            else:
                seen_unmapped += 1
        self.assertGreater(seen_mapped, 20)
        self.assertGreater(seen_unmapped, 20)

    def test_C4_pick_never_returns_a_used_port(self):
        rnd = random.Random(20261213)
        for _ in range(200):
            used = {rnd.choice([443, 8443, 10000, 80]) for _ in range(rnd.randint(0, 4))}
            got = T.pick_https_port(used)
            self.assertTrue(got is None or got not in used)
            self.assertEqual(got is None, {443, 8443, 10000} <= used)


if __name__ == "__main__":
    unittest.main()
