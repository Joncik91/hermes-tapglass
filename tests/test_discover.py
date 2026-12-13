"""Tailscale discovery: the parse part (C1-C5) and running the program (C6-C11). Real path: the parse functions run on tests/fixtures/tailscale/*.json,
scrubbed copies of what `tailscale status --json --peers=false` and `tailscale serve status --json` printed
on a real host (Tailscale 1.104.6, 11 Dec 2026)."""
import ast
import json
import os
import random
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "viewer"))
sys.path.insert(0, os.path.join(ROOT, "tests"))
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

    def test_B1_funnel_on_any_mapping_that_reaches_the_port(self):
        twice = serve_map(443, 8443, funnel=(8443,))
        path = serve_map(443)
        path["TCP"]["10000"] = {"HTTPS": True}
        path["Web"]["%s:10000" % HOST] = {"Handlers": {"/x": {"Proxy": "http://127.0.0.1:%d" % P}}}
        path["AllowFunnel"] = {"%s:10000" % HOST: True}
        front = serve_map(443)
        front["Foreground"] = {"s1": {"Web": serve_map(8443)["Web"],
                                      "AllowFunnel": {"%s:8443" % HOST: True}}}
        other = serve_map(443)
        other["TCP"]["8443"] = {"HTTPS": True}
        other["Web"]["%s:8443" % HOST] = {"Handlers": {"/": {"Proxy": "http://127.0.0.1:%d" % (P + 1)}}}
        other["AllowFunnel"] = {"%s:8443" % HOST: True}
        below = serve_map(443)
        below["TCP"]["10000"] = {"HTTPS": True}
        below["Web"]["%s:10000" % HOST] = {"Handlers": {"/": {"Proxy": "http://127.0.0.1:%d/sub" % P}}}
        below["AllowFunnel"] = {"%s:10000" % HOST: True}
        for label, config, want in (("two roots", twice, True), ("path", path, True), ("path below", below, True),
                                    ("foreground", front, True), ("another port", other, False)):
            with self.subTest(label):
                sv = T.parse_serve(raw(config), HOST, P)
                self.assertEqual((sv.mapped, sv.https_port, sv.funnel), (True, 443, want))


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


def funnel_reference(cfg):
    """The spec's rule: some Web key with a handler that targets the port has Funnel allowed in some block."""
    blocks = [cfg]
    if is_dict(cfg.get("Foreground")):
        blocks += [b for b in cfg["Foreground"].values() if is_dict(b)]

    def targets(proxy):
        if not isinstance(proxy, str):
            return False
        value = proxy.rstrip("/")
        return any(value == f % P or value.startswith(f % P + "/") for f in FORMS)

    reaching = set()
    for block in blocks:
        web = block.get("Web")
        for key, entry in (web.items() if is_dict(web) else ()):
            handlers = entry.get("Handlers") if is_dict(entry) else None
            for handler in (handlers.values() if is_dict(handlers) else ()):
                if is_dict(handler) and targets(handler.get("Proxy")):
                    reaching.add(key)
    return any(is_dict(b.get("AllowFunnel")) and b["AllowFunnel"].get(key) is True
               for b in blocks for key in reaching)


class GeneratedServeConfigs(unittest.TestCase):
    def test_B2_generated_funnel_answers_follow_the_reference_rule(self):
        rnd = random.Random(20261213)
        seen = {True: 0, False: 0}
        for i in range(5000):
            cfg = gen_config(rnd)
            sv = T.parse_serve(json.dumps(cfg).encode(), HOST, P)
            mapped, port, used = oracle(cfg)
            self.assertEqual((sv.mapped, set(sv.used)), (mapped, used), (i, cfg))
            if mapped:
                want = funnel_reference(cfg)
                self.assertEqual((sv.https_port, sv.funnel), (port, want), (i, cfg))
                seen[want] += 1
        self.assertGreaterEqual(min(seen.values()), 5, seen)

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


class ServedPorts(unittest.TestCase):
    def test_E10_the_listed_ports_follow_the_mapped_rule(self):
        self.assertTrue(hasattr(T, "served_ports"), "served_ports does not exist")
        U = 3000

        def ports(obj):
            return T.served_ports(obj if isinstance(obj, bytes) else raw(obj), HOST)

        def one(**kw):
            kw.setdefault("proxy", "http://127.0.0.1:%d" % U)
            return serve_map(443, **kw)

        def handler(value):
            d = one()
            d["Web"][HOST + ":443"]["Handlers"] = {"/": value}
            return d

        plain = one()
        plain["TCP"] = {"443": {}}
        nothing = {"empty": {}, "path": one(mount="/x"), "insecure": one(proxy="https+insecure://127.0.0.1:%d" % U),
                   "lan": one(proxy="http://192.168.1.5:%d" % U), "v6": one(proxy="http://[::1]:%d" % U),
                   "text": handler({"Text": "hi"}), "files": handler({"Path": "/srv/www"}),
                   "foreground": {"Foreground": {"abc": one()}},
                   "tcp": {"TCP": {"2222": {"TCPForward": "127.0.0.1:22"}}}, "other host": one(host="other.example.org"),
                   "not https": plain, "not json": b"not json", "list": b"[]", "number": b"5"}
        for name, config in nothing.items():
            with self.subTest(name):
                self.assertEqual(ports(config), [])
        self.assertEqual(ports(one(proxy="http://127.0.0.1:%d" % P)), [P])
        several = serve_map(443, 8443, proxy="http://127.0.0.1:3000")
        other = serve_map(10000, proxy="http://127.0.0.1:4000")
        several["TCP"].update(other["TCP"])
        several["Web"].update(other["Web"])
        self.assertEqual(ports(several), [3000, 4000])
        for form in ("localhost:3000/", "3000", "http://localhost:3000"):
            with self.subTest(form):
                self.assertEqual(ports(one(proxy=form)), [3000])
        self.assertEqual(ports(one(funnel=(443,))), [3000])
        rnd = random.Random(20261215)
        full = empty = 0
        for i in range(2000):
            text = raw(gen_config(rnd))
            candidates = {int(x) for x in re.findall(rb"[0-9]+", text)} | {P, P + 1}
            want = sorted(n for n in candidates if 1 <= n <= 65535 and T.parse_serve(text, HOST, n).mapped)
            self.assertEqual(T.served_ports(text, HOST), want, (i, text))
            full += bool(want)
            empty += not want
        self.assertGreaterEqual(min(full, empty), 50, (full, empty))


# ---- running the program (C6-C11) ---------------------------------------------------------------------------

FAKE = os.path.join(ROOT, "tests", "fake_tailscale.py")
NOT_FOUND = "Tailscale was not found"
NO_ANSWER = "Tailscale did not answer"
POSIX = os.name == "posix"
LINUX = sys.platform.startswith("linux")


def alive(pid):
    """True while the process exists and is not a zombie (a killed orphan that nobody has reaped yet)."""
    try:
        with open("/proc/%d/stat" % pid, encoding="utf-8") as f:
            return f.read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


class Fake:
    """A fake `tailscale` for one test: wrapper W (a path with a space and parentheses), and its state directory."""

    def __init__(self, test, mode="ok"):
        self.dir = tempfile.mkdtemp(prefix="tsfake-")
        test.addCleanup(shutil.rmtree, self.dir, True)
        self.state = os.path.join(self.dir, "state")
        os.mkdir(self.state)
        for name in ("status.json", "serve.json"):
            shutil.copy(os.path.join(FIX, name), self.state)
        with open(os.path.join(self.state, "foreign"), "w", encoding="utf-8") as f:
            f.write("FOREIGN")
        self.W = os.path.join(self.dir, "fake dir (x)", "tailscale")
        os.mkdir(os.path.dirname(self.W))
        with open(self.W, "w", encoding="utf-8") as f:
            f.write('#!/bin/sh\nexec "%s" "%s" "%s" "$0" "$@"\n' % (sys.executable, FAKE, self.state))
        os.chmod(self.W, 0o755)
        self.mode(mode)

    def mode(self, name):
        with open(os.path.join(self.state, "mode"), "w", encoding="utf-8") as f:
            f.write(name)

    def calls(self):
        path = os.path.join(self.state, "calls.jsonl")
        if not os.path.exists(path):
            return []
        with open(path, encoding="utf-8") as f:
            return [json.loads(line) for line in f]

    def gpid(self):
        with open(os.path.join(self.state, "gpid"), encoding="utf-8") as f:
            return int(f.read())


class Base(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.dict(T.CANDIDATES, {sys.platform: ()})   # a test never finds a real tailscale
        patch.start()
        self.addCleanup(patch.stop)


class CandidateLists(unittest.TestCase):
    def test_C8_the_real_candidate_lists(self):
        self.assertEqual(T.CANDIDATES["linux"], ("/usr/bin/tailscale", "/usr/sbin/tailscale", "/usr/local/bin/tailscale"))
        self.assertEqual(T.CANDIDATES["darwin"], ("/usr/local/bin/tailscale", "/opt/homebrew/bin/tailscale",
                                                  "/Applications/Tailscale.app/Contents/MacOS/Tailscale"))
        self.assertEqual(T.CANDIDATES["win32"], ("C:\\Program Files\\Tailscale\\tailscale.exe",))


if POSIX:
    class RunTheProgram(Base):
        def test_C6_argv_is_a_list_of_the_two_fixed_commands(self):
            fk = Fake(self)
            real, seen = subprocess.Popen, []

            def spy(*a, **k):
                fd = k.get("stdout")
                seen.append((a, dict(k), isinstance(fd, int) and stat.S_ISREG(os.fstat(fd).st_mode)))
                return real(*a, **k)

            with mock.patch.object(subprocess, "Popen", spy):
                res = T.discover(fk.W, P)
            calls = fk.calls()
            self.assertEqual([c["argv"] for c in calls], [[fk.W, "status", "--json", "--peers=false"],
                                                          [fk.W, "serve", "status", "--json"]])
            self.assertEqual([c["stdin"] for c in calls], ["", ""])
            self.assertEqual(len(seen), 2)
            for (a, k, regular), which in zip(seen, ("status", "serve")):
                self.assertIsInstance(a[0], list)
                self.assertEqual(a[0], [fk.W, *T._ARGS[which]])
                self.assertTrue(all(isinstance(x, str) for x in a[0]))
                self.assertIn(k.get("shell", False), (False,))
                self.assertIs(k["stdin"], subprocess.DEVNULL)
                self.assertTrue(regular, "stdout must be a regular file's descriptor")
                self.assertIsNot(k["stdout"], subprocess.PIPE)
                self.assertNotIn("cwd", k)
            self.assertEqual(res.origin, "https://machine.example.ts.net:8443")
            self.assertEqual(res.login, "owner@github")
            self.assertIsNone(res.step)

        def test_C6_run_returns_the_bytes(self):
            fk = Fake(self)
            got = T.run(fk.W, "status")
            self.assertIsNone(got.problem)
            with open(os.path.join(FIX, "status.json"), "rb") as f:
                self.assertEqual(got.data, f.read())

        def test_C7_no_path_search(self):
            fk = Fake(self)
            with tempfile.TemporaryDirectory() as d:
                shutil.copy(fk.W, os.path.join(d, "tailscale"))
                os.chmod(os.path.join(d, "tailscale"), 0o755)
                env = {"PATH": d + os.pathsep + os.environ.get("PATH", "")}
                with mock.patch.dict(os.environ, env):
                    self.assertIsNone(T.find_binary(None))
                    res = T.discover(None, P)
            self.assertEqual(fk.calls(), [])
            self.assertEqual(res.step, NOT_FOUND)
            self.assertIsNone(res.origin)

        def test_C8_binary_rules(self):
            with tempfile.TemporaryDirectory() as d:
                d = os.path.realpath(d)
                sub = os.path.join(d, "adir")
                os.mkdir(sub)
                plain = os.path.join(d, "plain")
                first = os.path.join(d, "first")
                second = os.path.join(d, "second")
                for path, mode in ((plain, 0o644), (first, 0o755), (second, 0o755)):
                    with open(path, "w", encoding="utf-8") as f:
                        f.write("#!/bin/sh\n")
                    os.chmod(path, mode)
                candidates = (os.path.join(d, "missing"), sub, plain, first, second)
                with mock.patch.dict(T.CANDIDATES, {sys.platform: candidates}):
                    self.assertEqual(T.find_binary(None), first)
                    self.assertIsNone(T.find_binary(os.path.join(d, "gone")))
                    self.assertEqual(T.find_binary(second), second)
                    self.assertIsNone(T.find_binary(plain))
                    self.assertIsNone(T.find_binary("tailscale"))
                    cwd = os.getcwd()
                    os.chdir(d)
                    try:
                        shutil.copy(first, os.path.join(d, "tailscale"))
                        os.chmod(os.path.join(d, "tailscale"), 0o755)
                        self.assertIsNone(T.find_binary("tailscale"))
                    finally:
                        os.chdir(cwd)

    


if POSIX:
    class RunLimits(Base):
        def run_mode(self, mode):
            fk = Fake(self, mode)
            td = tempfile.mkdtemp(prefix="tsrun-")
            self.addCleanup(shutil.rmtree, td, True)
            fds = len(os.listdir("/proc/self/fd")) if LINUX else None
            started = time.monotonic()
            with mock.patch.object(tempfile, "tempdir", td):
                got = T.run(fk.W, "status")
            elapsed = time.monotonic() - started
            self.assertLess(elapsed, 5.0, mode)
            self.assertEqual(os.listdir(td), [], "the temp dir is removed: " + mode)
            if LINUX:
                self.assertEqual(len(os.listdir("/proc/self/fd")), fds, "no descriptor left open: " + mode)
                self.assertFalse(os.path.exists("/proc/%d" % fk.calls()[0]["pid"]), "the child is reaped: " + mode)
            return fk, got

        def test_C9_hang(self):
            _, got = self.run_mode("hang")
            self.assertEqual(got.problem, NO_ANSWER)
            self.assertIsNone(got.data)

        def test_C9_huge_is_refused_although_valid_json(self):
            _, got = self.run_mode("huge")
            self.assertEqual(got.problem, UNREADABLE)
            self.assertIsNone(got.data)

        def test_C9_a_temp_dir_that_is_briefly_held_is_still_removed(self):
            # Windows: a program can still hold the output file for a moment after it is stopped.
            real, tries = shutil.rmtree, []

            def held_once(path, *args, **kwargs):
                tries.append(path)
                if len(tries) > 1:
                    real(path, *args, **kwargs)

            with mock.patch.object(T.shutil, "rmtree", held_once):
                self.run_mode("fail")

        def test_C9_fail_and_garbage(self):
            for mode in ("fail", "garbage"):
                _, got = self.run_mode(mode)
                self.assertEqual(got.problem, UNREADABLE, mode)
                self.assertIsNone(got.data, mode)

        def test_C9_a_file_that_cannot_be_executed_is_a_step_not_an_exception(self):
            td = tempfile.mkdtemp(prefix="tsrun-")
            self.addCleanup(shutil.rmtree, td, True)
            broken = os.path.join(td, "tailscale")
            with open(broken, "w", encoding="utf-8") as f:
                f.write("this is not a program\n")
            os.chmod(broken, 0o755)
            work = tempfile.mkdtemp(prefix="tsrun-")
            self.addCleanup(shutil.rmtree, work, True)
            fds = len(os.listdir("/proc/self/fd")) if LINUX else None
            with mock.patch.object(tempfile, "tempdir", work):
                got = T.run(broken, "status")
                res = T.discover(broken, P)
            self.assertEqual(got, T.Ran(None, UNREADABLE))
            self.assertEqual(res.step, UNREADABLE)
            self.assertIsNone(res.origin)
            self.assertEqual(os.listdir(work), [])
            if LINUX:
                self.assertEqual(len(os.listdir("/proc/self/fd")), fds)

        def test_C9_discover_reports_a_status_that_did_not_answer_as_such(self):
            fk = Fake(self, "hang")
            work = tempfile.mkdtemp(prefix="tsrun-")
            self.addCleanup(shutil.rmtree, work, True)
            with mock.patch.object(tempfile, "tempdir", work):
                res = T.discover(fk.W, P)
            self.assertEqual(res.step, NO_ANSWER)
            self.assertIsNone(res.origin)
            self.assertEqual(len(fk.calls()), 1, "serve is not run after a status that did not answer")

        def test_C9_deeply_nested_json_within_the_size_cap_is_a_step_not_a_crash(self):
            td = tempfile.mkdtemp(prefix="tsrun-")
            self.addCleanup(shutil.rmtree, td, True)
            deep = os.path.join(td, "tailscale")
            with open(deep, "w", encoding="utf-8") as f:
                f.write('#!/bin/sh\nexec "%s" -c "import sys; sys.stdout.write(%s)"\n'
                        % (sys.executable, repr("[" * 20000 + "]" * 20000)))
            os.chmod(deep, 0o755)
            work = tempfile.mkdtemp(prefix="tsrun-")
            self.addCleanup(shutil.rmtree, work, True)
            with mock.patch.object(tempfile, "tempdir", work):
                got = T.run(deep, "status")
                res = T.discover(deep, P)
            self.assertEqual(got, T.Ran(None, UNREADABLE))
            self.assertEqual(res.step, UNREADABLE)
            self.assertEqual(os.listdir(work), [])

        def test_C9_the_parsers_do_not_crash_on_deeply_nested_json(self):
            deep = ("[" * 20000 + "]" * 20000).encode()
            self.assertIsNotNone(T.parse_status(deep).problem)
            self.assertFalse(T.parse_serve(deep, HOST, P).mapped)

        def test_C9_an_unusable_temp_location_is_a_step_not_an_exception(self):
            fk = Fake(self)
            gone = os.path.join(tempfile.mkdtemp(prefix="tsrun-"), "missing", "deeper")
            self.addCleanup(shutil.rmtree, os.path.dirname(os.path.dirname(gone)), True)
            with mock.patch.object(tempfile, "tempdir", gone):
                got = T.run(fk.W, "status")
                res = T.discover(fk.W, P)
            self.assertEqual(got, T.Ran(None, UNREADABLE))
            self.assertEqual(res.step, UNREADABLE)
            self.assertEqual(fk.calls(), [], "the program is not started without a place for its output")

        def test_C9_fork_grandchild_in_the_group_is_killed_after_the_child_exited(self):
            fk, got = self.run_mode("fork")
            self.assertEqual(got.problem, UNREADABLE)
            gpid = fk.gpid()
            self.addCleanup(lambda: alive(gpid) and os.kill(gpid, 9))
            self.assertFalse(alive(gpid), "the same-group grandchild is gone")

        def test_C9_escape_is_not_waited_for(self):
            fk, got = self.run_mode("escape")
            self.assertEqual(got.problem, NO_ANSWER)
            gpid = fk.gpid()
            self.addCleanup(lambda: alive(gpid) and os.kill(gpid, 9))


if LINUX:
    class RunSwap(Base):
        def test_C11_the_output_path_can_be_swapped_but_the_open_file_is_read(self):
            for mode in ("swap-fifo", "swap-link"):
                fk = Fake(self, mode)
                td = tempfile.mkdtemp(prefix="tsrun-")
                self.addCleanup(shutil.rmtree, td, True)
                box = {}

                def call():
                    with mock.patch.object(tempfile, "tempdir", td):
                        box["got"] = T.run(fk.W, "status")

                started = time.monotonic()
                t = threading.Thread(target=call, daemon=True)
                t.start()
                t.join(5.0)
                self.assertFalse(t.is_alive(), mode + ": run did not return in 5.0 s")
                self.assertLess(time.monotonic() - started, 5.0)
                got = box["got"]
                self.assertIsNone(got.problem, mode)
                self.assertEqual(T.parse_status(got.data).dns, HOST, mode)
                with open(os.path.join(fk.state, "foreign"), encoding="utf-8") as f:
                    self.assertEqual(f.read(), "FOREIGN")
                self.assertEqual(os.listdir(td), [], mode)


if sys.platform == "win32":
    class RunLimitsWindows(unittest.TestCase):
        def run_script(self, body):
            d = tempfile.mkdtemp(prefix="tswin-")
            self.addCleanup(shutil.rmtree, d, True)
            with open(os.path.join(d, "status"), "w", encoding="utf-8") as f:
                f.write(body)
            cwd = os.getcwd()
            os.chdir(d)
            self.addCleanup(os.chdir, cwd)
            with open(os.path.join(FIX, "status.json"), encoding="utf-8") as f:
                self.fixture = f.read()
            td = tempfile.mkdtemp(prefix="tsrun-")
            self.addCleanup(shutil.rmtree, td, True)
            started = time.monotonic()
            with mock.patch.object(tempfile, "tempdir", td):
                got = T.run(sys.executable, "status")
            self.assertLess(time.monotonic() - started, 5.0)
            self.assertEqual(os.listdir(td), [])
            return got

        def test_C9_hang(self):
            self.assertEqual(self.run_script("import time\ntime.sleep(30)\n").problem, NO_ANSWER)

        def test_C9_huge(self):
            got = self.run_script("import sys\nsys.stdout.write(' ' * (300 * 1024))\n")
            self.assertEqual(got.problem, UNREADABLE)

        def test_C9_fail(self):
            self.assertEqual(self.run_script("import sys\nsys.exit(1)\n").problem, UNREADABLE)


class SourceShape(unittest.TestCase):
    def test_C10_only_one_popen_and_no_other_way_to_start_a_program(self):
        banned_os = ("system", "popen")
        banned_sub = {"run", "call", "check_call", "check_output", "PIPE"}
        popens = []
        importers = []
        for base, dirs, files in os.walk(ROOT):
            dirs[:] = [d for d in dirs if d not in ("tests", ".git", "__pycache__")]
            for name in files:
                if not name.endswith(".py"):
                    continue
                path = os.path.relpath(os.path.join(base, name), ROOT).replace(os.sep, "/")
                with open(os.path.join(base, name), encoding="utf-8") as f:
                    tree = ast.parse(f.read())
                for node in ast.walk(tree):
                    if isinstance(node, ast.Import) and any(a.name.split(".")[0] in ("subprocess", "pty") for a in node.names):
                        importers.append(path)
                    if isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] in ("subprocess", "pty", "asyncio.subprocess"):
                        importers.append(path)
                    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
                        owner, attr = node.value.id, node.attr
                        self.assertFalse(owner == "os" and (attr in banned_os or attr.startswith(("exec", "spawn", "posix_spawn"))), (path, attr))
                        self.assertFalse(owner == "pty" and attr == "spawn", path)
                        self.assertFalse(owner == "subprocess" and attr in banned_sub, (path, attr))
                        self.assertFalse(owner == "asyncio" and attr.startswith("create_subprocess"), (path, attr))
                    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "Popen":
                        popens.append((path, node))
        self.assertEqual(set(importers), {"tapglass/tsdiscover.py"})
        self.assertEqual([p for p, _ in popens], ["tapglass/tsdiscover.py"])
        for kw in popens[0][1].keywords:
            if kw.arg == "shell":
                self.assertIsInstance(kw.value, ast.Constant)
                self.assertIs(kw.value.value, False)
        self.assertEqual(T._ARGS, {"status": ("status", "--json", "--peers=false"), "serve": ("serve", "status", "--json")})
        with open(os.path.join(ROOT, "tapglass", "tsdiscover.py"), encoding="utf-8") as f:
            tree = ast.parse(f.read())
        for node in ast.walk(tree):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                ([node.module or ""] if isinstance(node, ast.ImportFrom) and not node.level else [])
            for name in names:
                self.assertIn(name.split(".")[0], sys.stdlib_module_names, name)


if __name__ == "__main__":
    unittest.main()
