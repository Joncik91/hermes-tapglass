"""Tapglass Hermes plugin: an always-on viewer for pages the agent hands over, opened from a Telegram button."""
import asyncio
import errno
import hashlib
import hmac
import http.client
import json
import logging
import os
import secrets
import socket
import sys
import time

log = logging.getLogger("tapglass")

_OS = sys.platform

_PROFILE = "Tapglass runs only in this gateway's main profile."
_SAVED = ('Saved as "%s", version %d. The button in this chat opens it any time and always shows the newest version. '
          "Its file, to read before changing it: %s")
_ARGS = ("Give name (1 to 40 characters: a-z, 0-9 and -, for example trip-plan) and html, the complete self-contained "
         "HTML page.")
_SENT = 'Button sent for "%s". It keeps working.'
_OFF = ("Page stored, but the viewer is not answering (%s), so no button was sent. "
        "Send /tapglass on, or see the README.")
_NOT_CONNECTED = "Page stored, but Telegram is not connected yet. Send /tapglass in a moment."
_NONE = "No page is stored for you. Ask the agent for one."
_UNKNOWN = "Delivery unknown (%s). The button may have arrived: check the chat before asking again."
_USAGE = "Usage: /tapglass [on|off|status|setup|app PORT]."
_APP_USAGE = "Usage: /tapglass app PORT, the local port (1 to 65535) your app listens on."
_STATUS_UNPAIRED = "Viewer off. Missing: allow is not set. Send /tapglass setup."
_APP_OK = ("App button sent. It stays in this chat: tapping it opens the app for as long as the app runs and "
           "Tailscale Serve shares it.")
_APP_ARGS = "Give exactly one argument: port, the local port (1 to 65535) your app listens on. Never a URL or host."
_APP_SELF = "No button: port %d is the Tapglass viewer. Use tapglass_page for a page."
_APP_OFF = "No button: Tapglass is off. Send /tapglass on first."
_APP_SERVE = "No button: Tailscale Serve does not point at port %d.\n%s\nThen ask again."
_APP_NO_HTTPS = ("No button: Tailscale Serve does not point at port %d, and 443, 8443 and 10000 are used. Share it on "
                 "another HTTPS port with tailscale serve, then ask again.")
_APP_FUNNEL = ("No button: Funnel is on for this address. Tapglass sends buttons only for apps private to your "
               "tailnet.")
_APP_STEP = "No button: %s. See docs/TROUBLESHOOTING.md."
_APP_NOT_CONNECTED = "No button: Telegram is not connected yet. Ask again in a moment."
_APP_BUTTON = "Open app on port %d"
_APP_NONE = ("No button: Tailscale Serve shares no app on this machine. Only a local port shared at / counts, "
             "never the Tapglass viewer. To see what one port needs, send /tapglass app PORT.")
_APP_LINE = "Port %d: %s"
_APP_MORE = "No button for ports %s: at most 5 at a time. Send /tapglass app PORT for each."

_SERVE_RUN = {
    "linux": "As an administrator (root), run:\ntailscale serve --bg --https=%d %d",
    "darwin": "Run (as an administrator if it is refused):\ntailscale serve --bg --https=%d %d",
    "win32": "In an Administrator terminal, run:\ntailscale serve --bg --https=%d %d",
}
_HERMES_HEAD = "As the user that runs Hermes, run:"
_HERMES_ALLOW = "hermes config set plugins.entries.tapglass.settings.allow %d"
_HERMES_PORT = "hermes config set plugins.entries.tapglass.settings.port %d"
_HERMES_RESTART = "hermes gateway restart"
_SETUP_AGAIN = "Then send /tapglass setup again."
_SETUP_OFF = "Tapglass setup. The viewer is off. Send /tapglass on to turn it on."
_TROUBLE = "See docs/TROUBLESHOOTING.md."
_NO_SERVE_PORT = "no free Serve HTTPS port (443, 8443 and 10000 are used)"

_bound = None  # (bot, loop) once the Telegram handler has run on the gateway loop
_tasks = set()  # strong references to running expire tasks, until they end
_LAUNCH = False  # this process is the launch profile, captured once at register()
_HOME = None     # the Hermes home path, captured once at register()
_ALLOW = None    # the single allowed Telegram user id, captured once at register()
_TS = None       # the tailscale setting, captured once at register()
_TS_OK = True    # whether the tailscale setting is valid, captured once at register()
_PORT_OK = True  # whether the port setting, when set, is valid, captured once at register()
_PORT = 8787     # the local port setting, captured once at register()


class _Allow:
    """The caller check wants an object with an `allow` container of ids."""

    def __init__(self, ids):
        self.allow = (ids,) if ids is not None else ()


def bind(application):
    """Remember the bot together with the loop it belongs to; called from the telegram handler on the gateway loop."""
    global _bound
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    _bound = (application.bot, loop)


def _reply(ok, result):
    return json.dumps({"ok": ok, "result": result})


def _probe(adapter):
    """Ask our viewer for a fresh proof that it is the one we configured. None if it answers rightly, else a reason."""
    from .tapglass import core

    nonce = secrets.token_hex(16)
    try:
        conn = http.client.HTTPConnection("127.0.0.1", adapter.port, timeout=3.0)
        try:
            conn.request("GET", "/healthz?c=" + nonce, headers={"Host": adapter.authority})
            response = conn.getresponse()
            if response.status != 200:
                return "status %d" % response.status
            body = response.read(4096)
        finally:
            conn.close()
    except TimeoutError:
        return "timeout"
    except OSError:
        return "no answer"
    except Exception:
        return "bad reply"
    try:
        proof = json.loads(body.decode("utf-8"))["proof"]
    except Exception:
        return "bad reply"
    expected = hmac.new(core.process_key(), ("tapglass-health-v1:" + nonce).encode("ascii"),
                        hashlib.sha256).hexdigest()
    if not isinstance(proof, str) or not hmac.compare_digest(proof.encode("utf-8"), expected.encode("ascii")):
        return "another server"
    return None


async def _probe_checked(adapter):
    """Run the probe off the event loop, bounded to 3 s; a stall becomes `timeout`."""
    try:
        return await asyncio.wait_for(asyncio.to_thread(_probe, adapter), 3.0)
    except asyncio.TimeoutError:
        return "timeout"


async def _viewer_reason():
    """Why the viewer is not usable now, or None. Reads nothing fresh from Hermes; the probe runs in a thread."""
    from .viewer import adapter

    instance = adapter.latest()
    if instance is None or instance.port is None:
        return "not configured"
    if os.path.isfile(os.path.join(_HOME, "tapglass", "off")):
        return "viewer off"
    if instance.setup_step:
        return "setup needed"
    return await _probe_checked(instance)


async def _deliver(uid, name):
    """Check the viewer, then send the artifact's lasting button. Returns the tool's JSON-ready dict,
    with the result left None when the button was sent."""
    from .tapglass import core, store
    from .viewer import adapter

    reason = await _viewer_reason()
    if reason is not None:
        return {"ok": False, "result": _OFF % reason}
    instance = adapter.latest()
    artifact_key = store.key(_HOME, uid, name)
    url = "%s/launch?a=%s&k=%s" % (instance.origin, name, artifact_key)
    try:
        answer = await send_button(uid, url, "Open " + name, ttl=None)
    except Exception as e:
        log.warning("tapglass: button send failed (%s)", type(e).__name__)
        return {"ok": False, "result": _UNKNOWN % type(e).__name__}
    if answer is None:
        return {"ok": True, "result": None}
    return {"ok": False, "result": answer}


async def _tool(args, **_):
    """The `tapglass_page` tool: store the page, check the viewer, send its lasting button."""
    from gateway import session_context

    from .tapglass import core, store

    if not _LAUNCH:
        return _reply(False, _PROFILE)
    if not isinstance(args, dict) or set(args) != {"name", "html"} \
            or not isinstance(args["name"], str) or not isinstance(args["html"], str) \
            or not store.name_ok(args["name"]):
        return _reply(False, _ARGS)
    uid, refusal = core.check_caller(_Allow(_ALLOW),
                                     session_context.get_session_env("HERMES_SESSION_PLATFORM"),
                                     session_context.get_session_env("HERMES_SESSION_CHAT_TYPE"),
                                     session_context.get_session_env("HERMES_SESSION_CHAT_ID"),
                                     session_context.get_session_env("HERMES_SESSION_USER_ID"))
    if refusal is not None:
        return _reply(False, refusal)
    try:
        version = store.save(_HOME, uid, args["name"], args["html"])
    except core.PageError as e:
        return _reply(False, "Page not stored: %s." % e)
    sent = await _deliver(uid, args["name"])
    if sent["ok"]:
        sent["result"] = _SAVED % (args["name"], version,
                                   store.version_path(_HOME, uid, args["name"], version))
    return _reply(**sent)


def _viewer_port():
    """The local port the viewer runs on: the running instance's port when set, else the configured port."""
    from .viewer import adapter

    instance = adapter.latest()
    return instance.port if instance is not None and instance.port is not None else _PORT


async def _app_button(uid, port):
    """Check Serve shares the local port, then send the lasting button. Returns the tool's JSON-ready dict."""
    from .tapglass import tsdiscover

    if os.path.isfile(os.path.join(_HOME, "tapglass", "off")):
        return {"ok": False, "result": _APP_OFF}
    viewer_port = _viewer_port()
    if port == viewer_port:
        return {"ok": False, "result": _APP_SELF % viewer_port}
    if not _TS_OK:
        return {"ok": False, "result": _APP_STEP % "config tailscale"}
    try:
        result = await asyncio.wait_for(asyncio.to_thread(tsdiscover.discover, _TS, port), 8)
    except asyncio.TimeoutError:
        return {"ok": False, "result": _APP_STEP % tsdiscover.STEP_NO_ANSWER}
    if result.step == tsdiscover.step_serve_missing(port):
        https_port = tsdiscover.pick_https_port(result.used)
        if https_port is None:
            return {"ok": False, "result": _APP_NO_HTTPS % port}
        serve = _SERVE_RUN.get(_OS, _SERVE_RUN["linux"])
        return {"ok": False, "result": _APP_SERVE % (port, serve % (https_port, port))}
    if result.step is not None:
        return {"ok": False, "result": _APP_STEP % result.step}
    if result.funnel:
        return {"ok": False, "result": _APP_FUNNEL}
    url = result.origin + "/"
    try:
        answer = await send_button(uid, url, _APP_BUTTON % port, ttl=None)
    except Exception as e:
        log.warning("tapglass: app button send failed (%s)", type(e).__name__)
        return {"ok": False, "result": _UNKNOWN % type(e).__name__}
    if answer is not None:
        return {"ok": False, "result": _APP_NOT_CONNECTED}
    return {"ok": True, "result": _APP_OK}


async def _app(args, **_):
    """The `tapglass_app` tool: check Serve shares the local port, then send a lasting button for it."""
    from gateway import session_context

    from .tapglass import core

    if not _LAUNCH:
        return _reply(False, _PROFILE)
    if not isinstance(args, dict) or set(args) != {"port"} or type(args["port"]) is not int \
            or not 1 <= args["port"] <= 65535:
        return _reply(False, _APP_ARGS)
    uid, refusal = core.check_caller(_Allow(_ALLOW),
                                     session_context.get_session_env("HERMES_SESSION_PLATFORM"),
                                     session_context.get_session_env("HERMES_SESSION_CHAT_TYPE"),
                                     session_context.get_session_env("HERMES_SESSION_CHAT_ID"),
                                     session_context.get_session_env("HERMES_SESSION_USER_ID"))
    if refusal is not None:
        return _reply(False, refusal)
    return _reply(**await _app_button(uid, args["port"]))


async def _app_list(uid):
    """/tapglass app with no port: one button per app already shared on this machine, at most 5."""
    if os.path.isfile(os.path.join(_HOME, "tapglass", "off")):
        return _APP_OFF
    if not _TS_OK:
        return _APP_STEP % "config tailscale"
    from .tapglass import tsdiscover
    try:
        found = await asyncio.wait_for(asyncio.to_thread(tsdiscover.served, _TS), 8)
    except asyncio.TimeoutError:
        return _APP_STEP % tsdiscover.STEP_NO_ANSWER
    if found.step is not None:
        return _APP_STEP % found.step
    ports = [p for p in found.ports if p != _viewer_port()]
    if not ports:
        return _APP_NONE

    async def button(port):
        return (await _app_button(uid, port))["result"]

    if len(ports) == 1:
        return await button(ports[0])
    lines = []
    for port in ports[:5]:
        lines.append(_APP_LINE % (port, await button(port)))
    reply = "\n".join(lines)
    if len(ports) > 5:
        reply += "\n" + _APP_MORE % ", ".join(str(p) for p in ports[5:])
    return reply


def _write_off_marker():
    from .tapglass import core

    tap = os.path.join(_HOME, "tapglass")
    core._private_dir(tap)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(os.path.join(tap, "off"), flags, 0o600)
    except FileExistsError:
        return
    os.close(fd)


def _remove_off_marker():
    from .tapglass import core

    core._unlink_quietly(os.path.join(_HOME, "tapglass", "off"))


def _blocked(step):
    """The reply when one problem blocks everything: the step, then the try-again line."""
    return "1. %s. %s\n2. %s" % (step, _TROUBLE, _SETUP_AGAIN)


def _port_setting(value):
    """The local port as the adapter validates it: 8787 when unset, None when set but invalid."""
    if value is None:
        return 8787
    is_int = isinstance(value, int) and not isinstance(value, bool)
    if (is_int or (isinstance(value, str) and value.isascii() and value.isdecimal())) \
            and 1024 <= int(value) <= 65535:
        return int(value)
    return None


def _effective_port(adapter, port):
    """The port the viewer can really bind: P, or the suggested free port when P is held by another program."""
    from .viewer import adapter as adapter_module

    if adapter is not None and adapter.listening:
        return port
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        adapter_module._set_sock_options(sock)
        sock.bind(("127.0.0.1", port))
    except OSError as e:
        sock.close()
        if e.errno == errno.EADDRINUSE:
            return adapter_module._free_port(port)
        return port
    sock.close()
    return port


async def _setup(uid):
    """/tapglass setup: discover the setup state and answer with the needed numbered blocks."""
    from .tapglass import tsdiscover
    from .viewer import adapter

    unpaired = _ALLOW is None
    head = "Tapglass setup." + (" Your Telegram id is %d." % uid if unpaired else "")
    instance = adapter.latest()
    if not _TS_OK:
        return head + "\n" + _blocked("the viewer could not start (config tailscale)")
    if not _PORT_OK:
        return head + "\n" + _blocked("the viewer could not start (config port)")
    port = instance.port if instance is not None and instance.port is not None else _PORT
    effective = _effective_port(instance, port)
    if effective is None:
        return head + "\n" + _blocked("no free local port from %d to %d" % (port, min(port + 20, 65535)))
    try:
        result = await asyncio.wait_for(asyncio.to_thread(tsdiscover.discover, _TS, effective), 8)
    except asyncio.TimeoutError:
        return head + "\n" + _blocked(tsdiscover.STEP_NO_ANSWER)

    lines = [head]
    n = 0
    if result.step is not None and result.step != tsdiscover.step_serve_missing(effective):
        return head + "\n" + _blocked(result.step)
    if result.funnel:
        return head + "\n" + _blocked(tsdiscover.STEP_FUNNEL)
    if result.step is None and effective == port and not unpaired \
            and os.path.isfile(os.path.join(_HOME, "tapglass", "off")):
        return _SETUP_OFF
    if result.step is not None:
        https_port = tsdiscover.pick_https_port(result.used)
        if https_port is None:
            return head + "\n" + _blocked(_NO_SERVE_PORT)
        n += 1
        serve = _SERVE_RUN.get(_OS, _SERVE_RUN["linux"])
        lines.append("%d. %s" % (n, serve % (https_port, effective)))
    hermes = []
    if unpaired:
        hermes.append(_HERMES_ALLOW % uid)
    if effective != port:
        hermes.append(_HERMES_PORT % effective)
    if hermes:
        hermes.append(_HERMES_RESTART)
        n += 1
        lines.append("%d. %s" % (n, _HERMES_HEAD))
        lines.extend(hermes)
    if n:
        lines.append("%d. %s" % (n + 1, _SETUP_AGAIN))
        return "\n".join(lines)

    started = instance is not None and await instance.connect()
    if started and instance.listening and instance.origin:
        if instance._login_none:
            check = "off"
        elif instance._ts_login is not None:
            check = instance._ts_login
        elif result.login:
            check = result.login
        else:
            check = "off"
        return "Ready. The viewer is on at %s. Login check: %s." % (instance.origin, check)
    step = instance.setup_step if instance is not None else None
    if not step:
        reason = (instance.fail_reason if instance is not None else None) or "viewer off"
        step = "the viewer could not start (%s)" % reason
    return head + "\n" + _blocked(step)


async def _command(raw_args, *, source=None, **_):
    """/tapglass, /tapglass on|off|status."""
    from .tapglass import core, store, tsdiscover
    from .viewer import adapter

    if not _LAUNCH:
        return _PROFILE
    if source is None:
        return "Not allowed."
    arg = (raw_args or "").strip()
    # with `allow` unset, /tapglass setup may still run from the user's own private chat: it pairs them
    uid, refusal = core.check_caller(_Allow(_ALLOW), source.platform.value, source.chat_type,
                                     source.chat_id, source.user_id)
    if refusal is not None and arg == "setup" and _ALLOW is None and refusal == "Not allowed.":
        uid, refusal = core.check_caller(_Allow(core._int(source.user_id)), source.platform.value,
                                         source.chat_type, source.chat_id, source.user_id)
    if refusal is not None:
        if arg == "status" and _ALLOW is None and refusal == "Not allowed.":
            return _STATUS_UNPAIRED
        return refusal
    parts = arg.split()
    if parts and parts[0] == "app":
        if len(parts) == 1:
            return await _app_list(uid)
        if len(parts) == 2 and parts[1].isascii() and parts[1].isdecimal() and len(parts[1]) <= 5 \
                and 1 <= int(parts[1]) <= 65535:
            return (await _app_button(uid, int(parts[1])))["result"]
        return _APP_USAGE
    if arg == "":
        good = [(name, date) for name, damaged, date in
                (await asyncio.to_thread(store.artifacts, _HOME, uid)) if not damaged]
        if not good:
            return _NONE
        newest = max(good, key=lambda item: (item[1], item[0]))[0]
        sent = await _deliver(uid, newest)
        return _SENT % newest if sent["ok"] else sent["result"]
    if arg == "off":
        _write_off_marker()
        instance = adapter.latest()
        if instance is not None:
            await instance.disconnect()
        return "Viewer off. Buttons stop working until /tapglass on."
    if arg == "on":
        _remove_off_marker()
        instance = adapter.latest()
        if instance is None:
            return "Viewer could not start: not configured."
        if instance.listening:
            return "Viewer on."
        started = await instance.connect()
        if started and instance.listening:
            return "Viewer on."
        return "Viewer could not start: %s." % (instance.fail_reason or "viewer off")
    if arg == "status":
        instance = adapter.latest()
        n = await asyncio.to_thread(store.count, _HOME, uid)
        listening = instance is not None and instance.listening
        marked = os.path.isfile(os.path.join(_HOME, "tapglass", "off"))
        port = instance.port if instance is not None and instance.port is not None else _PORT
        step = None
        effective = port
        if not _TS_OK:
            step = "the viewer could not start (config tailscale)"
        elif not _PORT_OK:
            step = "the viewer could not start (config port)"
        else:
            if not listening and not marked:
                effective = _effective_port(instance, port)
                if effective != port:
                    step = "port %d is used by another program" % port
                effective = port
            if (((instance is not None and instance.origin is not None
                  and instance._origin is None) or (not listening and not marked))):
                try:
                    result = await asyncio.wait_for(asyncio.to_thread(tsdiscover.discover, _TS, effective), 8)
                except asyncio.TimeoutError:
                    step = tsdiscover.STEP_NO_ANSWER
                else:
                    found = tsdiscover.STEP_FUNNEL if result.funnel else result.step
                    early = {tsdiscover.STEP_NOT_FOUND, tsdiscover.STEP_NOT_RUNNING, tsdiscover.STEP_NO_ANSWER,
                             tsdiscover.STEP_UNREADABLE, tsdiscover.STEP_CERTS_OFF}
                    if found is not None and (step is None or found in early):
                        step = found
        if step is None:
            return "Viewer %s, %d pages stored." % ("on" if listening else "off", n)
        return "Viewer %s, %d pages stored.\nMissing: %s. Send /tapglass setup." % (
            "on" if listening else "off", n, step)
    if arg == "setup":
        return await _setup(uid)
    return _USAGE


def register(ctx):
    """Register everything on the main thread; the tool and command read only what is captured here."""
    from .viewer import adapter

    global _LAUNCH, _HOME, _ALLOW, _TS, _TS_OK, _PORT, _PORT_OK
    adapter.register(ctx)
    _LAUNCH = adapter.launch_flag()
    _HOME = adapter.hermes_home()
    _TS = ctx.get_config("tailscale")
    _TS_OK = adapter.valid_tailscale(_TS)
    _PORT = _port_setting(ctx.get_config("port"))
    _PORT_OK = _PORT is not None
    _ALLOW = adapter.parse_allow(ctx.get_config("allow"))
    ctx.register_redaction_patterns([r"v2\.[A-Za-z0-9_-]{20,}\.[0-9a-f]{64}",
                                     r"launch\?a=[a-z0-9-]{1,40}&k=[0-9a-f]{32}"])
    ctx.register_tool(
        name="tapglass_page", toolset="tapglass", handler=_tool, is_async=True,
        schema={"name": "tapglass_page",
                "description": "Store ONE self-contained static HTML page (inline CSS and JS, no network, at most "
                               "256 KiB) under a name and send a button to this private chat that opens it any time. "
                               "The page is an artifact: a dashboard, a tracker or anything else the user asked for. "
                               "Two pages under the same name are versions of one artifact, so for a new page pick "
                               "a name that is not in use. The tool cannot save what the user types.",
                "parameters": {"type": "object",
                               "properties": {"name": {"type": "string",
                                                       "description": "The artifact's name: 1 to 40 characters of "
                                                                      "a-z, 0-9 and -, not in use for a new page."},
                                              "html": {"type": "string",
                                                       "description": "The complete self-contained HTML page."}},
                               "required": ["name", "html"], "additionalProperties": False}})
    ctx.register_tool(
        name="tapglass_app", toolset="tapglass", handler=_app, is_async=True,
        schema={"name": "tapglass_app",
                "description": "Send the user a Telegram button that opens a web app already running on THIS "
                               "machine, through its Tailscale Serve HTTPS address. Call it as soon as the app "
                               "listens, before reading code or docs: it checks everything itself and its reply "
                               "says what is missing. Give only the local port, "
                               "never a URL or host. The port must be shared with `tailscale serve` (the reply "
                               "gives the line if not) and must not use Funnel. The button stays in the chat.",
                "parameters": {"type": "object",
                               "properties": {"port": {"type": "integer", "minimum": 1, "maximum": 65535}},
                               "required": ["port"], "additionalProperties": False}})
    ctx.register_command("tapglass", handler=_command, args_hint="[on|off|status|setup|app PORT]")


async def _send_and_schedule(bot, chat_id, url, text, ttl):
    """Send the button on the bot's loop and schedule its removal there, keeping the task alive until it ends."""
    import telegram

    from .tapglass import core

    message = await bot.send_message(chat_id=chat_id, text=text,
                                     reply_markup=core._markup(telegram, url, text))
    if ttl is None:
        return
    task = asyncio.get_running_loop().create_task(core._expire(bot, chat_id, message.message_id, ttl))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def send_button(chat_id, url, text, ttl=300):
    """Send the viewer button on the bot's own event loop. None when sent, else the text to answer with."""
    bound = _bound
    if bound is None:
        return _NOT_CONNECTED
    bot, bot_loop = bound
    if not bot_loop.is_running():
        return _NOT_CONNECTED

    try:
        caller_loop = asyncio.get_running_loop()
    except RuntimeError:
        caller_loop = None

    coro = _send_and_schedule(bot, chat_id, url, text, ttl)
    if caller_loop is bot_loop:
        await coro
    else:
        await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(coro, bot_loop))
    return None
