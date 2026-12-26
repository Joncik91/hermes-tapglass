"""Tapglass Hermes plugin: an always-on viewer for pages the agent hands over, opened from a Telegram button."""
import asyncio
import datetime
import errno
import hashlib
import hmac
import http.client
import json
import logging
import os
import re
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
_SAME = '"%s" already shows that text, as version %d.'
_CURRENT = ('"%s" is at version %d. No button was sent: saving a change sends one. If the user only wants to open '
            "the page, call again with open true. Its file, to read before changing it: %s")
_UNKNOWN_NAME = 'No page is named "%s". Stored: %s.'
_MORE_NAMES = " and %d more"
_USAGE = ("Usage: /tapglass [list|open NAME|restore NAME [N]|delete NAME|menu on|menu off|on|off|status|setup|"
          "app PORT].")
_MENU_ON = ("The Pages button is on, next to the message box. In this chat it takes the place of the command list "
            "button. Commands still work when you type them; /help lists them. To undo: /tapglass menu off.")
_MENU_OFF = "The Pages button is off. This chat has the bot's default menu button again."
_MENU_VIEWER = "Menu button not changed: the viewer is not answering (%s). Send /tapglass on, or see the README."
_MENU_NOT_CONNECTED = "Menu button not changed: Telegram is not connected yet. Send the command again in a moment."
_MENU_UNKNOWN = ("Telegram did not confirm the change (%s). Look next to the message box, and send the command again "
                 "if it is not as you want.")
_MENU_FILE = "Menu button not changed: its key file could not be written (%s)."
_RESTORE_USAGE = "Usage: /tapglass restore NAME [VERSION]."
_NO_VERSION = '"%s" has no version %s.'
_RESTORED = '"%s": version %d is back, as version %d.'
_DELETED = 'Deleted "%s" and its %d versions. Its old buttons no longer open anything.'
_DELETED_PART = ('"%s" is off the list and its old buttons no longer open anything, but some of its files could not '
                 "be removed: %s")
_NOT_DELETED = '"%s" could not be deleted (%s). Nothing changed.'
_LIST_LINE = "%s, version %d, %s"
_VERSION_LINE = "%d, %s"
_LISTED = "List sent."
_LISTED_MORE = " No button for: %s. Send /tapglass open NAME, or delete NAME for a damaged one."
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
    artifact_key = await asyncio.to_thread(store.key, _HOME, uid, name)
    url = "%s/launch?a=%s&k=%s" % (instance.origin, name, artifact_key)
    try:
        answer = await send_button(uid, url, "Open " + name)
    except Exception as e:
        log.warning("tapglass: button send failed (%s)", type(e).__name__)
        return {"ok": False, "result": _UNKNOWN % type(e).__name__}
    if answer is None:
        return {"ok": True, "result": None}
    return {"ok": False, "result": answer}


def _names_line(listing):
    """The stored names as NAMES: damaged ones first, then newest first; at most 50, then ` and %d more`."""
    ordered = sorted(listing, key=lambda item: (not item[1], -item[2], item[0]))
    entries = [name + (" (damaged)" if damaged else "") for name, damaged, _ in ordered]
    if len(entries) > 50:
        return ", ".join(entries[:50]) + _MORE_NAMES % (len(entries) - 50)
    return ", ".join(entries) if entries else "none"


def _look(store, uid, name):
    """Everything the tool needs for a name-only call, read in one thread. Returns
    (version_and_path_or_None, listing, whether the name is damaged)."""
    listing = store.artifacts(_HOME, uid)
    for listed, damaged, _ in listing:
        if listed == name:
            if damaged:
                return None, listing, True
            found = store.current(_HOME, uid, name)
            return found, listing, False
    return None, listing, False


async def _tool(args, **_):
    """The `tapglass_page` tool: store the page and send its lasting button, or with the name alone
    name the current version and its file, or with `open` send the button again."""
    from gateway import session_context

    from .tapglass import core, store

    if not _LAUNCH:
        return _reply(False, _PROFILE)
    if not isinstance(args, dict) or "name" not in args or not set(args) <= {"name", "html", "open"} \
            or not isinstance(args["name"], str) or not store.name_ok(args["name"]) \
            or ("html" in args and not isinstance(args["html"], str)) \
            or ("open" in args and type(args["open"]) is not bool):
        return _reply(False, _ARGS)
    uid, refusal = core.check_caller(_Allow(_ALLOW),
                                     session_context.get_session_env("HERMES_SESSION_PLATFORM"),
                                     session_context.get_session_env("HERMES_SESSION_CHAT_TYPE"),
                                     session_context.get_session_env("HERMES_SESSION_CHAT_ID"),
                                     session_context.get_session_env("HERMES_SESSION_USER_ID"))
    if refusal is not None:
        return _reply(False, refusal)
    name = args["name"][:40]
    if "html" not in args:
        try:
            found, listing, damaged = await asyncio.to_thread(_look, store, uid, name)
        except core.PageError as e:
            if "refusing unsafe store directory" in str(e):
                return _reply(False, str(e))
            found, damaged = None, True
        if found is None:
            if damaged:
                return _reply(False, store.DAMAGED % (name, name))
            return _reply(False, _UNKNOWN_NAME % (name, _names_line(listing)))
        if args.get("open"):
            sent = await _deliver(uid, name)
            if sent["ok"]:
                sent["result"] = _SENT % name
            return _reply(**sent)
        n, path = found
        return _reply(True, _CURRENT % (name, n, path))
    try:
        n, same = await asyncio.to_thread(store.put, _HOME, uid, name, args["html"])
    except store.StoreLimit as e:
        return _reply(False, str(e))
    except core.PageError as e:
        return _reply(False, "Page not stored: %s." % e)
    sent = await _deliver(uid, name)
    if sent["ok"]:
        if same:
            sent["result"] = _SAME % (name, n)
        else:
            path = await asyncio.to_thread(store.version_path, _HOME, uid, name, n)
            sent["result"] = _SAVED % (name, n, path)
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
        answer = await send_button(uid, url, _APP_BUTTON % port)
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


def _date_text(when):
    """A version's date as the store shows it: UTC, like 2026-12-22."""
    return datetime.datetime.fromtimestamp(when, datetime.timezone.utc).strftime("%Y-%m-%d")


def _rows_for(home, uid, origin, names):
    """(lines, rows) for the list message: one LIST_LINE and one (url, name) per artifact, read in a thread."""
    from .tapglass import store

    lines, rows = [], []
    for name in names:
        n, path = store.current(home, uid, name)
        artifact_key = store.key(home, uid, name)
        when = os.lstat(path).st_mtime
        lines.append(_LIST_LINE % (name, n, _date_text(when)))
        rows.append(("%s/launch?a=%s&k=%s" % (origin, name, artifact_key), name))
    return "\n".join(lines), rows


async def _list_reply(uid):
    """/tapglass list: one message with a line and a button per artifact, at most 10, newest first."""
    from .tapglass import store
    from .viewer import adapter

    listing = await asyncio.to_thread(store.artifacts, _HOME, uid)
    if not listing:
        return _NONE
    good = sorted(((name, date) for name, damaged, date in listing if not damaged),
                  key=lambda item: (-item[1], item[0]))
    if not good:
        return (_LISTED_MORE % _names_line(listing))[1:]
    names = [name for name, _ in good[:10]]
    sent_names = set(names)
    missing = [item for item in listing if item[0] not in sent_names]
    reason = await _viewer_reason()
    if reason is not None:
        return _OFF % reason
    instance = adapter.latest()
    text, rows = await asyncio.to_thread(_rows_for, _HOME, uid, instance.origin, names)
    try:
        answer = await send_buttons(uid, text, rows)
    except Exception as e:
        log.warning("tapglass: list send failed (%s)", type(e).__name__)
        return _UNKNOWN % type(e).__name__
    if answer is not None:
        return answer
    if not missing:
        return _LISTED
    return _LISTED + _LISTED_MORE % _names_line(missing)


async def _versions_reply(uid, name):
    """/tapglass restore NAME: the readable versions, at most 10 lines, then ` and %d more`."""
    from .tapglass import store

    entries, current = await asyncio.to_thread(store.versions, _HOME, uid, name)
    lines = []
    for n, when in entries[:10]:
        line = _VERSION_LINE % (n, _date_text(when))
        if n == current:
            line += " (current)"
        lines.append(line)
    reply = "\n".join(lines)
    if len(entries) > 10:
        reply += _MORE_NAMES % (len(entries) - 10)
    return reply


async def _restore_reply(uid, name, given):
    """/tapglass restore NAME N: version N's text back as a new version. Only replies."""
    from .tapglass import core, store

    if len(given) > 19 or re.fullmatch(r"[1-9][0-9]*", given) is None:
        return _NO_VERSION % (name, given[:40])
    n = int(given)
    try:
        m, same = await asyncio.to_thread(store.restore, _HOME, uid, name, n)
    except core.PageError as e:
        if str(e) == "no version":
            return _NO_VERSION % (name, given[:40])
        return str(e)
    if same:
        return _SAME % (name, m)
    return _RESTORED % (name, n, m)


async def _subcommand(uid, verb, rest):
    """/tapglass list, open NAME, restore NAME [N], delete NAME, checked in the written order."""
    from .tapglass import core, store

    if verb == "restore":
        if not 1 <= len(rest) <= 2 or (len(rest) == 2 and re.fullmatch(r"[1-9][0-9]*", rest[1]) is None):
            return _RESTORE_USAGE
    elif verb == "list":
        if rest:
            return _USAGE
        return await _list_reply(uid)
    elif len(rest) != 1:
        return _USAGE
    name = rest[0].lower()
    listing = await asyncio.to_thread(store.artifacts, _HOME, uid)
    if not store.name_ok(name) or not any(stored == name for stored, _, _ in listing):
        return _UNKNOWN_NAME % (name[:40], _names_line(listing))
    if verb == "delete":
        try:
            versions, leftover = await asyncio.to_thread(store.delete, _HOME, uid, name)
        except core.PageError:
            listing = await asyncio.to_thread(store.artifacts, _HOME, uid)
            return _UNKNOWN_NAME % (name[:40], _names_line(listing))
        except OSError as e:
            return _NOT_DELETED % (name, type(e).__name__)
        if leftover is not None:
            return _DELETED_PART % (name, leftover)
        return _DELETED % (name, versions)
    if any(stored == name and damaged for stored, damaged, _ in listing):
        return store.DAMAGED % (name, name)
    if verb == "open":
        sent = await _deliver(uid, name)
        return _SENT % name if sent["ok"] else sent["result"]
    if len(rest) == 1:
        return await _versions_reply(uid, name)
    return await _restore_reply(uid, name, rest[1])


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
    if parts and parts[0] in ("list", "open", "restore", "delete"):
        return await _subcommand(uid, parts[0], parts[1:])
    if parts and parts[0] == "menu":
        if parts[1:] == ["on"]:
            return await _menu_reply(uid, True)
        if parts[1:] == ["off"]:
            return await _menu_reply(uid, False)
        return _USAGE
    if arg == "":
        good = [(name, date) for name, damaged, date in
                (await asyncio.to_thread(store.artifacts, _HOME, uid)) if not damaged]
        if not good:
            return _NONE
        newest = sorted(good, key=lambda item: (-item[1], item[0]))[0][0]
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
    ctx.register_redaction_patterns([r"launch\?a=[a-z0-9-]{1,40}&k=[0-9a-f]{32}", r"launch\?m=[0-9a-f]{32}"])
    ctx.register_tool(
        name="tapglass_page", toolset="tapglass", handler=_tool, is_async=True,
        schema={"name": "tapglass_page",
                "description": "Store ONE self-contained static HTML page (inline CSS and JS, no network, at most "
                               "256 KiB) under a name and send a button to this private chat that opens it any time. "
                               "The page is an artifact: a dashboard, a tracker or anything else the user asked for. "
                               "Two pages under the same name are versions of one artifact, so for a new page pick "
                               "a name that is not in use. To change an existing one, call with the name alone: "
                               "it sends no button and names the file of the current version to read before "
                               "changing it; saving the change then sends the button. To reopen a page, give the "
                               "name and open true. The tool cannot save what the user types.",
                "parameters": {"type": "object",
                               "properties": {"name": {"type": "string",
                                                       "description": "The artifact's name: 1 to 40 characters of "
                                                                      "a-z, 0-9 and -, not in use for a new page."},
                                               "html": {"type": "string",
                                                        "description": "The complete self-contained HTML page."},
                                               "open": {"type": "boolean",
                                                        "description": "Send the stored page's button again "
                                                                      "without saving anything."}},
                               "required": ["name"], "additionalProperties": False}})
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
    ctx.register_command("tapglass", handler=_command,
                         args_hint="[list|open NAME|restore NAME [N]|delete NAME|menu on|menu off|on|off|status|"
                                    "setup|app PORT]")


async def _send_and_schedule(bot, chat_id, url, text):
    """Send the button on the bot's loop."""
    import telegram

    from .tapglass import core

    await bot.send_message(chat_id=chat_id, text=text,
                           reply_markup=core._markup(telegram, url, text))


async def send_button(chat_id, url, text):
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

    coro = _send_and_schedule(bot, chat_id, url, text)
    if caller_loop is bot_loop:
        await coro
    else:
        await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(coro, bot_loop))
    return None


async def _send_rows(bot, chat_id, text, rows):
    """Send one message with a row of buttons per entry of rows, on the bot's loop."""
    import telegram

    from .tapglass import core

    await bot.send_message(chat_id=chat_id, text=text,
                           reply_markup=core._markup(telegram, None, text, rows=rows))


async def send_buttons(chat_id, text, rows):
    """Send the list message on the bot's own event loop; rows is a list of (url, label), one button a row.
    None when sent, else the text to answer with."""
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

    coro = _send_rows(bot, chat_id, text, rows)
    if caller_loop is bot_loop:
        await coro
    else:
        await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(coro, bot_loop))
    return None


async def _set_menu(bot, chat_id, button):
    """Set the chat's menu button on the bot's loop."""
    await bot.set_chat_menu_button(chat_id=chat_id, menu_button=button)


async def _call_menu(bot, bot_loop, uid, button):
    """Set the menu button on the bot's own event loop. None when done, else the text to answer with."""
    try:
        caller_loop = asyncio.get_running_loop()
    except RuntimeError:
        caller_loop = None

    coro = _set_menu(bot, uid, button)
    try:
        if caller_loop is bot_loop:
            await coro
        else:
            await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(coro, bot_loop))
    except Exception as e:
        log.warning("tapglass: menu set failed (%s)", type(e).__name__)
        return _MENU_UNKNOWN % type(e).__name__
    return None


async def _menu_reply(uid, on):
    """/tapglass menu on|off: the Pages web-app button, or the bot's default one back. Only replies."""
    from .tapglass import core, store
    from .viewer import adapter

    if on:
        reason = await _viewer_reason()
        if reason is not None:
            return _MENU_VIEWER % reason
    bound = _bound
    if bound is None:
        return _MENU_NOT_CONNECTED
    bot, bot_loop = bound
    if not bot_loop.is_running():
        return _MENU_NOT_CONNECTED
    button = None
    try:
        import telegram
        if on:
            web_app = getattr(telegram, "MenuButtonWebApp", None)
            info = getattr(telegram, "WebAppInfo", None)
            if web_app is None or info is None:
                return _MENU_UNKNOWN % "ImportError"
        else:
            default = getattr(telegram, "MenuButtonDefault", None)
            if default is None:
                return _MENU_UNKNOWN % "ImportError"
    except ImportError as e:
        return _MENU_UNKNOWN % type(e).__name__
    if on:
        instance = adapter.latest()
        try:
            key = await asyncio.to_thread(store.menu_on, _HOME)
        except core.PageError as e:
            detail = str(e)
            return _MENU_FILE % (detail if detail.isidentifier() else "PageError")
        except OSError as e:
            return _MENU_FILE % type(e).__name__
        except Exception as e:
            return _MENU_FILE % type(e).__name__
        try:
            button = web_app("Pages", info("%s/launch?m=%s" % (instance.origin, key)))
        except Exception as e:
            return _MENU_UNKNOWN % type(e).__name__
    else:
        try:
            button = default()
        except Exception as e:
            return _MENU_UNKNOWN % type(e).__name__
    answer = await _call_menu(bot, bot_loop, uid, button)
    if answer is not None:
        return answer
    return _MENU_ON if on else _MENU_OFF
