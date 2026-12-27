"""Page isolation in real browsers (I1-I12 on Chromium and WebKit = I13), and what the shell tells the user.
Real path: the probe page through the real shell and listener. Run inside tests/browser/Dockerfile:
    docker run --rm --network none -v "$PWD":/src:ro -w /src/tests/browser <image> python3 -m unittest test_isolation
Every blocked row has a control in the same run: the harm works once its independent blockers are loosened."""
import datetime
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
for _p in (ROOT, os.path.join(ROOT, "viewer"), os.path.join(ROOT, "tests"), HERE):
    sys.path.insert(0, _p)

from playwright.sync_api import sync_playwright  # noqa: E402
from tapglass import store  # noqa: E402
from control_server import KEY, Viewer  # noqa: E402
from test_initdata import fields, sign_ed  # noqa: E402

ENGINES = ("chromium", "webkit")
TELEGRAM_JS = "https://telegram.org/js/telegram-web-app.js"
STATE = {}


def setUpModule():
    STATE["pw"] = sync_playwright().start()
    for engine in ENGINES:
        STATE[engine] = getattr(STATE["pw"], engine).launch()


def tearDownModule():
    for engine in ENGINES:
        STATE[engine].close()
    STATE["pw"].stop()


class Sink:
    """Counts every request that gets out."""

    def __init__(self):
        hits = self.hits = []

        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                hits.append(self.path.split("?", 1)[0])
                body = b"<p>sink</p>"
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_POST = do_GET

            def log_message(self, *a):
                pass

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = "http://127.0.0.1:%d" % self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


def probe_page(script, extra=""):
    """A stored page: one button; the script runs on a real click and writes an object into #r."""
    return ("<!doctype html><meta charset=utf-8><button id=go>go</button><pre id=r></pre>" + extra +
            "<script>document.getElementById('go').onclick=async()=>{const out={};" + script +
            "document.getElementById('r').textContent=JSON.stringify(out)};</script>")


def until(page, expression, timeout=5.0):
    """Poll with evaluate(): the shell's CSP forbids the string eval that wait_for_function needs."""
    end = time.time() + timeout
    while not page.evaluate(expression):
        if time.time() > end:
            raise AssertionError("timed out waiting for " + expression)
        page.wait_for_timeout(50)


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = os.path.join(tmp.name, "home")
        os.mkdir(self.home, 0o700)
        self.sink = Sink()
        self.addCleanup(self.sink.close)

    def viewer(self, loosen=()):
        v = Viewer(self.home, loosen)
        self.addCleanup(v.close)
        return v

    def tab(self, engine, init=True, init_script=None):
        context = STATE[engine].new_context()
        self.addCleanup(context.close)
        data = sign_ed(fields(auth_date=int(time.time()) - 5, user={"id": 7, "first_name": "T"})) if init else ""
        stub = "window.Telegram={WebApp:{initData:%s,ready:function(){},expand:function(){}}};" % json.dumps(data)
        context.route(TELEGRAM_JS, lambda route: route.fulfill(content_type="application/javascript", body=stub))
        if init_script:
            context.add_init_script(init_script)
        page = context.new_page()
        page.requests = []
        page.on("request", lambda r: page.requests.append(r.url))
        return page

    def key(self, name):
        with open(os.path.join(self.home, "tapglass", "artifacts", "a.7." + name, "artifact.json")) as f:
            return json.load(f)["key"]

    def launch_url(self, viewer, html, name="probe"):
        store.save(self.home, 7, name, html)
        return "%s/launch?a=%s&k=%s" % (viewer.origin, name, self.key(name))

    def open_probe(self, engine, html, loosen=(), click=True, init_script=None):
        viewer = self.viewer(loosen)
        page = self.tab(engine, init_script=init_script)
        page.goto(self.launch_url(viewer, html))
        inner = page.frame_locator("#app")
        if click:
            inner.locator("#go").click(timeout=5000)
        else:               # the page may navigate itself away before anything in it can be found
            until(page, "!!document.getElementById('app').getAttribute('src')")
        page.wait_for_timeout(1200)
        self.assertEqual(len(viewer.applied), len(loosen), "a loosening did not apply: the control proves nothing")
        return viewer, page, inner

    def result(self, inner):
        return json.loads(inner.locator("#r").inner_text(timeout=3000) or "{}")


# ---- (target, where, old, new)
def csp(target, old, new):
    return (target, "csp", old, new)


def attr(*tokens):
    return ("shell", "body", 'sandbox="allow-scripts"', 'sandbox="allow-scripts %s"' % " ".join(tokens))


def sandbox_header(*tokens):
    return csp("page", "sandbox allow-scripts;", "sandbox allow-scripts %s;" % " ".join(tokens))


class Isolation(Base):
    def blocked_and_control(self, html, loosen, expected_paths, click=True):
        """Real viewer: nothing reaches the sink. Loosened viewer: every expected request does."""
        for engine in ENGINES:
            with self.subTest(engine=engine, run="real"):
                del self.sink.hits[:]
                self.open_probe(engine, html, click=click)
                self.assertEqual(self.sink.hits, [])
            with self.subTest(engine=engine, run="control"):
                del self.sink.hits[:]
                self.open_probe(engine, html, loosen, click=click)
                self.assertEqual(sorted(set(self.sink.hits) & set(expected_paths)), sorted(expected_paths), self.sink.hits)

    def test_I1_no_request_from_script(self):
        script = ("const t=async(n,f)=>{try{await f();out[n]='ok'}catch(e){out[n]='rejected'}};"
                  "await t('sink',()=>fetch('%(s)s/fetch'));await t('session',()=>fetch(location.origin==='null'?"
                  "new URL('/session',location.href):'/session',{method:'POST'}));"
                  "try{navigator.sendBeacon('%(s)s/beacon','x')}catch(e){}") % {"s": self.sink.url}
        html = probe_page(script)
        for engine in ENGINES:
            with self.subTest(engine=engine):
                del self.sink.hits[:]
                _, _, inner = self.open_probe(engine, html)
                self.assertEqual(self.result(inner), {"sink": "rejected", "session": "rejected"})
                self.assertEqual(self.sink.hits, [])
        self.blocked_and_control(html, [csp("page", "connect-src 'none'", "connect-src *")], ["/fetch", "/beacon"])

    def test_I2_no_image_style_or_font_from_outside(self):
        extra = ("<style>@font-face{font-family:x;src:url('%(s)s/font')}#f{font-family:x}"
                 "#b{width:9px;height:9px;background:url('%(s)s/css')}</style><div id=f>abc</div><div id=b></div>"
                 "<img src='%(s)s/img'>") % {"s": self.sink.url}
        self.blocked_and_control(probe_page("", extra),
                                 [csp("page", "default-src 'none'", "default-src *"), csp("page", "img-src data:", "img-src *")],
                                 ["/img", "/css", "/font"])

    def test_I3_no_script_from_outside(self):
        html = probe_page("", "<script src='%s/js'></script>" % self.sink.url)
        self.blocked_and_control(html, [csp("page", "script-src 'unsafe-inline'", "script-src 'unsafe-inline' %s" % "http:")],
                                 ["/js"])

    def test_I4_no_nested_frame(self):
        html = probe_page("", "<iframe src='%s/frame'></iframe>" % self.sink.url)
        self.blocked_and_control(html, [csp("page", "frame-src 'none'", "frame-src *")], ["/frame"])

    def test_I5_no_form_post(self):
        html = probe_page("const f=document.createElement('form');f.method='post';f.action='%s/form';"
                          "document.body.appendChild(f);f.submit();" % self.sink.url)
        # a form without a target navigates the frame itself, so the shell's frame-src is a fourth blocker
        self.blocked_and_control(html, [attr("allow-forms"), sandbox_header("allow-forms"),
                                        csp("page", "form-action 'none'", "form-action *"),
                                        csp("shell", "frame-src 'self'", "frame-src *")], ["/form"])

    def test_I6_no_top_navigation(self):
        html = probe_page("try{top.location='%s/top'}catch(e){out.err=e.name}" % self.sink.url)
        loosen = [attr("allow-top-navigation"), sandbox_header("allow-top-navigation")]
        self.blocked_and_control(html, loosen, ["/top"])
        for engine in ENGINES:
            with self.subTest(engine=engine):
                viewer, page, _ = self.open_probe(engine, html)
                self.assertTrue(page.url.startswith(viewer.origin + "/launch"), page.url)

    def test_I7_no_popup(self):
        html = probe_page("let w=null;try{w=window.open('%s/popup')}catch(e){}out.win=w===null?'null':'window';" % self.sink.url)
        loosen = [attr("allow-popups"), sandbox_header("allow-popups")]
        self.blocked_and_control(html, loosen, ["/popup"])
        for engine in ENGINES:
            with self.subTest(engine=engine):
                _, _, inner = self.open_probe(engine, html)
                self.assertEqual(self.result(inner), {"win": "null"})

    def test_I8_the_frame_cannot_navigate_away(self):
        loosen = [csp("shell", "frame-src 'self'", "frame-src *")]
        with self.subTest("location"):
            self.blocked_and_control(probe_page("location.href='%s/nav';" % self.sink.url), loosen, ["/nav"])
        with self.subTest("meta refresh"):
            refresh = "<meta http-equiv=refresh content='0;url=%s/meta'>" % self.sink.url
            self.blocked_and_control(probe_page("", refresh), loosen, ["/meta"], click=False)

    def test_I9_no_access_to_the_viewer_origin(self):
        script = ("const t=(n,f)=>{try{out[n]=String(f())}catch(e){out[n]=e.name}};"
                  "t('title',()=>parent.document.title);t('cookie',()=>document.cookie);"
                  "t('storage',()=>localStorage.length);t('origin',()=>self.origin);")
        loosen = [attr("allow-same-origin"), sandbox_header("allow-same-origin")]
        for engine in ENGINES:
            with self.subTest(engine=engine, run="real"):
                _, _, inner = self.open_probe(engine, probe_page(script))
                self.assertEqual(self.result(inner), {"title": "SecurityError", "cookie": "SecurityError",
                                                      "storage": "SecurityError", "origin": "null"})
            with self.subTest(engine=engine, run="control"):
                viewer, page, inner = self.open_probe(engine, probe_page(script), loosen)
                got = self.result(inner)
                self.assertEqual((got["title"], got["origin"]), (page.title(), viewer.origin))

    def test_I10_the_page_opened_alone_has_no_origin(self):
        html = probe_page("out.origin=self.origin;")
        for engine in ENGINES:
            for run, loosen, want in (("real", [], "null"),
                                      ("control", [csp("page", "sandbox allow-scripts; ", "")], None)):
                with self.subTest(engine=engine, run=run):
                    viewer = self.viewer(loosen)
                    page = self.tab(engine)
                    store.save(self.home, 7, "alone", html)
                    viewer.cfg.tickets["alone"] = (7, "alone", self.key("alone"), time.time() + 30)
                    page.goto(viewer.origin + "/app/page?t=alone")
                    page.click("#go")
                    page.locator("#r:not(:empty)").wait_for(timeout=5000)
                    self.assertEqual(json.loads(page.inner_text("#r"))["origin"], want or viewer.origin)

    def test_I11_the_shell_ignores_messages(self):
        html = probe_page("for(let i=0;i<1000;i++){parent.postMessage([{type:'score',value:i},{type:'probe',results:{}},"
                          "'x'+i,i,null,{page:'t'+i}][i%6],'*')}")
        counter = "if(window===top){window.__n=0;addEventListener('message',()=>window.__n++)}"
        listener = ("js", "body", None, ";addEventListener('message',function(){fetch('/session',{method:'POST'})},{once:true});")
        for engine in ENGINES:
            with self.subTest(engine=engine, run="real"):
                _, page, inner = self.open_probe(engine, html, click=False, init_script=counter)
                before_requests, before_text = list(page.requests), page.inner_text("body")
                inner.locator("#go").click()
                until(page, "window.__n>=1000")
                page.wait_for_timeout(500)
                self.assertEqual(page.requests, before_requests)
                self.assertEqual(page.inner_text("body"), before_text)
            with self.subTest(engine=engine, run="control"):
                _, page, inner = self.open_probe(engine, html, [listener], click=False)
                before = len(page.requests)
                inner.locator("#go").click()
                page.wait_for_timeout(1000)
                self.assertTrue([u for u in page.requests[before:] if u.endswith("/session")])

    def test_B12_the_framed_page_never_learns_the_link(self):
        html = probe_page("out.referrer=document.referrer;")
        loosen = [("shell", "body", ' referrerpolicy="no-referrer"', ""),
                  ("shell", "header", ("Referrer-Policy", "no-referrer"), "unsafe-url")]
        for engine in ENGINES:
            with self.subTest(engine=engine, run="real"):
                _, _, inner = self.open_probe(engine, html)
                self.assertEqual(self.result(inner), {"referrer": ""})
            with self.subTest(engine=engine, run="control"):
                _, _, inner = self.open_probe(engine, html, loosen)
                self.assertIn("/launch?a=probe&k=", self.result(inner)["referrer"])


class Shell(Base):
    def said(self, engine, status=None, init=True, error="x"):
        viewer = self.viewer()
        page = self.tab(engine, init=init)
        if status is not None:
            page.route("**/session", lambda route: route.fulfill(status=status, content_type="application/json",
                                                                 body=json.dumps({"error": error})))
        page.goto(self.launch_url(viewer, "<p>hello</p>"))
        until(page, "!['','Starting'].includes(document.getElementById('s').textContent)")
        return page

    def test_I12_signed_in_shows_the_page_in_the_sandboxed_frame(self):
        for engine in ENGINES:
            with self.subTest(engine=engine):
                page = self.said(engine)
                self.assertEqual(page.inner_text("#s"), "Signed in.")
                self.assertEqual(page.frame_locator("#app").locator("p").inner_text(timeout=3000), "hello")
                self.assertRegex(page.get_attribute("#app", "src"), r"\A/app/page\?t=[A-Za-z0-9_-]{43}\Z")
                self.assertEqual(page.get_attribute("#app", "sandbox"), "allow-scripts")

    def test_B9_a_reload_shows_the_page_again(self):
        for engine in ENGINES:
            with self.subTest(engine=engine):
                page = self.said(engine)
                page.reload()
                until(page, "document.getElementById('s').textContent==='Signed in.'")
                self.assertEqual(page.frame_locator("#app").locator("p").inner_text(timeout=3000), "hello")
                self.assertEqual(page.get_attribute("#app", "sandbox"), "allow-scripts")

    def test_B10_an_old_screen_says_to_tap_again(self):
        cases = [(401, "init_expired", "This screen is too old. Close it and tap the button again."),
                 (401, "init_from_future", "Denied. Ask for a new button."),
                 (400, "bad_request", "Denied. Ask for a new button."),
                 (404, "gone", "This page is no longer stored. Ask the agent for it again.")]
        for engine in ENGINES:
            for status, error, text in cases:
                with self.subTest(engine=engine, error=error):
                    page = self.said(engine, status=status, error=error)
                    self.assertEqual(page.inner_text("#s"), text)
                    self.assertTrue(page.locator("#app").is_hidden())

    def test_X_refusals_say_what_to_do(self):
        texts = {404: "This page is no longer stored. Ask the agent for it again.",
                 403: "This device is not allowed to open the viewer.",
                 503: "Not ready. Tap the button again in a moment.",
                 401: "Denied. Ask for a new button.", 429: "Denied. Ask for a new button.",
                 500: "Denied. Ask for a new button."}
        for engine in ENGINES:
            for status, text in texts.items():
                with self.subTest(engine=engine, status=status):
                    page = self.said(engine, status=status)
                    self.assertEqual(page.inner_text("#s"), text)
                    self.assertTrue(page.locator("#app").is_hidden())
            with self.subTest(engine=engine, status="no initData"):
                page = self.said(engine, init=False)
                self.assertEqual(page.inner_text("#s"), "Open this from the Telegram button")
                self.assertEqual([u for u in page.requests if u.endswith("/session")], [])


def utc(day, hour=0, minute=30):
    return datetime.datetime(2026, 12, day, hour, minute, tzinfo=datetime.timezone.utc).timestamp()


INVALID_LINK = "This button's link is not valid. Send /tapglass menu on."
OLD_SCREEN = "This screen is too old. Close it and tap the button again."
DEAD_LINK = "This button's link is no longer valid. Send /tapglass menu on."
WRONG = "Something went wrong (%d). Close this and tap the button again."


class Menu(Base):
    """B1-B5, B7-B9 of the menu button spec: /launch?m=<menu key>. C6 is what the shell accepts.
    Real path: the real shell served by the real listener, in both engines."""

    def pages_home(self):
        for name, day in (("costs", 22), ("trip", 23), ("old", 21)):
            self.put(name, "<p>%s page</p>" % name, day)
        os.remove(os.path.join(self.folder("old"), "artifact.json"))
        return store.menu_on(self.home)

    def folder(self, name):
        return os.path.join(self.home, "tapglass", "artifacts", "a.7." + name)

    def put(self, name, html, day=20):
        store.save(self.home, 7, name, html)
        os.utime(os.path.join(self.folder(name), "v.1.html"), (utc(day), utc(day)))

    def opened(self, engine, query, loosen=(), answer=None, init=True, timezone="America/Los_Angeles"):
        """Open /launch?<query>; answer = (status, body text) or "abort" replaces /pages."""
        viewer = self.viewer(loosen)
        context = STATE[engine].new_context(timezone_id=timezone)
        self.addCleanup(context.close)
        data = sign_ed(fields(auth_date=int(time.time()) - 5, user={"id": 7, "first_name": "T"}))
        stub = "window.Telegram={WebApp:{initData:%s,ready:function(){},expand:function(){}}};" % json.dumps(data)
        context.route(TELEGRAM_JS, lambda route: route.fulfill(content_type="application/javascript", body=stub))
        page = context.new_page()
        page.requests = []
        page.on("request", lambda r: page.requests.append(r.url))
        if answer == "abort":
            page.route("**/pages", lambda route: route.abort())
        elif answer is not None:
            page.route("**/pages", lambda route: route.fulfill(status=answer[0], content_type="application/json",
                                                               body=answer[1]))
        page.goto("%s/launch?%s" % (viewer.origin, query))
        return viewer, page

    def rows(self, page):
        page.locator("#list > *").first.wait_for(timeout=5000)
        return page.evaluate("Array.from(document.getElementById('list').children).map(c=>{"
                             "const b=c.tagName==='BUTTON'?c:c.querySelector('button');"
                             "return [b?'button':'text', c.textContent.trim()]})")

    def tap(self, page, label):
        page.locator("#list button", has_text=label).click(timeout=5000)

    def shown(self, page, text):
        self.assertEqual(page.frame_locator("#app").locator("p").inner_text(timeout=5000), text)
        self.assertTrue(page.locator("#list").is_hidden())
        self.assertTrue(page.locator("#all").is_visible())

    def said(self, page, text):
        until(page, "document.getElementById('s').textContent===%s" % json.dumps(text))

    def walk(self, page):
        self.tap(page, "costs")
        self.shown(page, "costs page")
        page.locator("#all", has_text="All pages").click(timeout=5000)
        self.assertTrue(page.locator("#list").is_visible())
        self.assertTrue(page.locator("#app").is_hidden())
        self.assertTrue(page.locator("#all").is_hidden())
        self.assertEqual(page.inner_text("#s"), "")
        self.tap(page, "trip")
        self.shown(page, "trip page")

    def test_menu_B10_the_first_page_is_loaded_without_blanking_the_frame_first(self):
        # blanking an empty frame just before loading it left WebKit on about:blank in some loads
        menu = self.pages_home()
        watch = ("window.__srcs=[];const d=Object.getOwnPropertyDescriptor(HTMLIFrameElement.prototype,'src');"
                 "Object.defineProperty(HTMLIFrameElement.prototype,'src',{get:d.get,"
                 "set:function(v){window.__srcs.push(v);d.set.call(this,v)}});")
        for engine in ENGINES:
            with self.subTest(engine=engine, path="button"):
                viewer = self.viewer()
                page = self.tab(engine, init_script=watch)
                page.goto(self.launch_url(viewer, "<p>hello</p>"))
                until(page, "document.getElementById('s').textContent==='Signed in.'")
                self.assertEqual([v.split("?")[0] for v in page.evaluate("window.__srcs")], ["/app/page"])
            with self.subTest(engine=engine, path="list"):
                viewer = self.viewer()
                page = self.tab(engine, init_script=watch)
                page.goto("%s/launch?m=%s" % (viewer.origin, menu))
                self.tap(page, "costs")
                self.shown(page, "costs page")
                self.assertEqual([v.split("?")[0] for v in page.evaluate("window.__srcs")], ["/app/page"])

    def test_menu_B1_rows_damaged_first_then_newest_with_utc_dates(self):
        menu = self.pages_home()
        for engine in ENGINES:
            with self.subTest(engine=engine):
                _, page = self.opened(engine, "m=" + menu)
                self.assertEqual(self.rows(page), [["text", "old (damaged)"], ["button", "trip, 2026-12-23"],
                                                   ["button", "costs, 2026-12-22"]])
                self.assertTrue(page.locator("#app").is_hidden())
                self.assertTrue(page.locator("#all").is_hidden())
                self.assertEqual(page.inner_text("#s"), "")

    def test_menu_B2_open_a_page_go_back_open_another(self):
        menu = self.pages_home()
        for engine in ENGINES:
            with self.subTest(engine=engine):
                _, page = self.opened(engine, "m=" + menu)
                self.walk(page)
                self.assertEqual(len([u for u in page.requests if u.endswith("/pages")]), 1)

    def test_menu_B3_every_answer_has_its_text(self):
        def error(code, name="x"):
            return (code, json.dumps({"error": name}))

        cases = [((200, '{"pages":[]}'), "No pages yet. Ask the agent for one."),
                 (error(400), INVALID_LINK), (error(401, "init_expired"), OLD_SCREEN),
                 (error(401, "not_allowlisted"), "Denied. Only the allowed Telegram user can open this."),
                 (error(403), "This device is not allowed to open the viewer."), (error(404), DEAD_LINK),
                 (error(429), "Too many tries. Wait a moment, then tap the button again."),
                 (error(503), "Not ready. Tap the button again in a moment."),
                 (error(421), WRONG % 421), (error(500), WRONG % 500),
                 ("abort", "The viewer did not answer. Check the connection, then tap the button again.")]
        for engine in ENGINES:
            for answer, text in cases:
                with self.subTest(engine=engine, answer=answer):
                    _, page = self.opened(engine, "m=" + "0" * 32, answer=answer)
                    self.said(page, text)
                    self.assertEqual(page.locator("#list button").count(), 0)
                    self.assertTrue(page.locator("#app").is_hidden())

    def test_menu_B4_a_refused_page_leaves_the_list_usable(self):
        menu = self.pages_home()
        cases = [(401, "init_expired", OLD_SCREEN),
                 (404, "gone", "This page is no longer stored. Ask the agent for it again.")]
        for engine in ENGINES:
            for status, error, text in cases:
                with self.subTest(engine=engine, status=status):
                    _, page = self.opened(engine, "m=" + menu)
                    page.route("**/session", lambda route: route.fulfill(
                        status=status, content_type="application/json", body=json.dumps({"error": error})))
                    self.tap(page, "costs")
                    self.said(page, text)
                    self.assertTrue(page.locator("#list").is_visible())
                    self.assertTrue(page.locator("#app").is_hidden())
                    page.unroute("**/session")
                    self.tap(page, "trip")
                    self.shown(page, "trip page")

    def test_menu_B5_a_page_from_the_list_learns_nothing(self):
        menu = self.pages_home()
        script = ("const t=(n,f)=>{try{out[n]=String(f())}catch(e){out[n]=e.name}};"
                  "t('doc',()=>parent.document.title);t('list',()=>parent.document.getElementById('list').textContent);"
                  "t('storage',()=>parent.sessionStorage.length);t('own',()=>sessionStorage.length);"
                  "out.referrer=document.referrer;")
        self.put("probe", probe_page(script), 24)
        sandbox = [attr("allow-same-origin"), sandbox_header("allow-same-origin")]
        referrer = [("shell", "body", ' referrerpolicy="no-referrer"', ""),
                    ("shell", "header", ("Referrer-Policy", "no-referrer"), "unsafe-url")]
        for engine in ENGINES:
            for run, loosen in (("real", []), ("control", sandbox), ("referrer", referrer)):
                with self.subTest(engine=engine, run=run):
                    viewer, page = self.opened(engine, "m=" + menu, loosen)
                    self.tap(page, "probe")
                    inner = page.frame_locator("#app")
                    inner.locator("#go").click(timeout=5000)
                    inner.locator("#r:not(:empty)").wait_for(timeout=5000)
                    got = json.loads(inner.locator("#r").inner_text())
                    self.assertEqual(len(viewer.applied), len(loosen))
                    if run == "real":
                        self.assertEqual(got, {"doc": "SecurityError", "list": "SecurityError",
                                               "storage": "SecurityError", "own": "SecurityError", "referrer": ""})
                    elif run == "control":
                        self.assertIn("costs", got["list"])
                    else:
                        self.assertIn("/launch?m=", got["referrer"])

    def test_menu_B7_a_chat_link_is_as_before_and_m_wins(self):
        menu = self.pages_home()
        with open(os.path.join(self.folder("costs"), "artifact.json")) as f:
            link = "a=costs&k=" + json.load(f)["key"]
        for engine in ENGINES:
            with self.subTest(engine=engine, link="chat"):
                _, page = self.opened(engine, link)
                self.said(page, "Signed in.")
                self.assertEqual(page.frame_locator("#app").locator("p").inner_text(timeout=5000), "costs page")
                self.assertEqual(page.locator("#list button").count(), 0)
                self.assertTrue(page.locator("#all").is_hidden())
                self.assertEqual([u for u in page.requests if u.endswith("/pages")], [])
            with self.subTest(engine=engine, link="both"):
                _, page = self.opened(engine, link + "&m=" + menu)
                self.assertEqual(len(self.rows(page)), 3)
                self.assertTrue(page.locator("#app").is_hidden())
                self.assertEqual([u for u in page.requests if u.endswith("/session")], [])

    def test_menu_B7b_a_chat_link_without_an_answer_says_what_it_said_before(self):
        self.put("costs", "<p>costs page</p>")
        with open(os.path.join(self.folder("costs"), "artifact.json")) as f:
            query = "a=costs&k=" + json.load(f)["key"]
        for engine in ENGINES:
            with self.subTest(engine=engine):
                viewer = self.viewer()
                page = self.tab(engine)
                page.route("**/session", lambda route: route.abort())
                page.goto("%s/launch?%s" % (viewer.origin, query))
                self.said(page, "Denied. Ask for a new button.")

    def test_menu_B8_nothing_is_stored_in_the_browser(self):
        with open(os.path.join(ROOT, "viewer", "shell.js"), encoding="utf-8") as f:
            source = f.read()
        for word in ("localStorage", "sessionStorage", "indexedDB", "caches", "cookie"):
            self.assertNotIn(word, source)
        menu = self.pages_home()
        secrets_ = [menu, "costs", "trip"]
        for name in ("costs", "trip"):
            with open(os.path.join(self.folder(name), "artifact.json")) as f:
                secrets_.append(json.load(f)["key"])
        for engine in ENGINES:
            with self.subTest(engine=engine):
                _, page = self.opened(engine, "m=" + menu)
                self.walk(page)
                stored = page.evaluate("JSON.stringify([Object.entries(localStorage),"
                                       "Object.entries(sessionStorage),document.cookie])")
                for value in secrets_:
                    self.assertNotIn(value, stored)

    def test_menu_B9_a_malformed_list_is_refused_whole(self):
        good = {"name": "a", "key": "0" * 32, "date": 1}

        def items(*found):
            return json.dumps({"pages": list(found)})

        bodies = ["not json", "[]", json.dumps({"pages": [], "x": 1}), json.dumps({"pages": {}}),
                  items(*[good] * 101), items(dict(good, name="<b>")), items(dict(good, name="A")),
                  items(dict(good, key="0" * 31)), items(dict(good, date="1")), items(dict(good, date=-1)),
                  items(dict(good, date=1.5)), items(dict(good, date=253402300800)), items(dict(good, x=1)),
                  items({"name": "a", "key": None}), items(good, dict(good, name="A"))]
        for engine in ENGINES:
            for body in bodies:
                with self.subTest(engine=engine, body=body[:80]):
                    _, page = self.opened(engine, "m=" + "0" * 32, answer=(200, body))
                    self.said(page, WRONG % 200)
                    self.assertEqual(page.locator("#list button").count(), 0)
                    self.assertTrue(page.locator("#app").is_hidden())

    def test_menu_B10_only_the_newest_tap_is_shown(self):
        menu = self.pages_home()

        def held_taps(engine):
            _, page = self.opened(engine, "m=" + menu)
            held = {}
            page.route("**/session", lambda route: held.__setitem__(route.request.post_data_json["name"], route))
            for name in ("costs", "trip"):
                self.tap(page, name)
                for _ in range(100):
                    if name in held:
                        break
                    page.wait_for_timeout(50)
                self.assertIn(name, held)
            return page, held

        def answer(page, route, kind):
            if kind == "fails":
                route.abort()
            elif kind == "404":
                route.fulfill(status=404, content_type="application/json", body='{"error": "gone"}')
            else:
                route.continue_()
            page.wait_for_timeout(1000)

        def newest_shown(page):
            self.shown(page, "trip page")
            self.assertEqual(page.inner_text("#s"), "Signed in.")

        for engine in ENGINES:
            for late in ("404", "fails", "200"):
                with self.subTest(engine=engine, late=late):
                    page, held = held_taps(engine)
                    answer(page, held["trip"], "200")
                    newest_shown(page)
                    answer(page, held["costs"], late)
                    newest_shown(page)
            with self.subTest(engine=engine, first="older"):
                page, held = held_taps(engine)
                answer(page, held["costs"], "200")
                self.assertTrue(page.locator("#list").is_visible())
                self.assertTrue(page.locator("#app").is_hidden())
                self.assertEqual(page.inner_text("#s"), "")
                answer(page, held["trip"], "200")
                newest_shown(page)


if __name__ == "__main__":
    unittest.main()
