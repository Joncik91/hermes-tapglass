"""Tapglass Hermes plugin. Uses only documented plugin surfaces: register_telegram_handler (to obtain the live PTB Bot),
register_command (/tapglass) and register_tool (tapglass_launch). No Hermes core change.
The tool with `html` stores one page under the Hermes home (core.store_page); it never sends anything."""
import json
import logging

from . import core

log = logging.getLogger("tapglass")
_state = {"bot": None, "tg": None, "cfg": None, "tasks": set()}


def _cfg():
    if _state["cfg"] is None:
        from agent.secret_scope import get_secret
        _state["cfg"] = core.load_config({n: get_secret(n, "") or "" for n in core.ENV_NAMES})
    return _state["cfg"]


def _wire(application, adapter):
    import telegram
    _state["bot"], _state["tg"] = application.bot, telegram
    log.info("tapglass: telegram bot captured")


async def _command(raw_args, *, source=None, platform="", **_):
    if source is None:
        return "Not allowed."                       # fail closed: no transport identity
    try:
        cfg = _cfg()
    except core.ConfigError as e:
        return "Tapglass is not configured: %s" % e
    return await core.send_launch(_state["bot"], _state["tg"], cfg, platform=getattr(source.platform, "value", source.platform),
                                  chat_type=source.chat_type, chat_id=source.chat_id, user_id=source.user_id, tasks=_state["tasks"])


async def _tool(args, **_):
    from gateway.session_context import get_session_env as env       # destination comes from the session, never from args
    args = args or {}
    if set(args) - {"html"}:
        return json.dumps({"ok": False, "error": "unknown argument: the tool takes only html"})
    try:
        cfg = _cfg()
    except core.ConfigError as e:
        return json.dumps({"ok": False, "error": "not configured: %s" % e})
    session = dict(platform=env("HERMES_SESSION_PLATFORM"), chat_type=env("HERMES_SESSION_CHAT_TYPE"),
                   chat_id=env("HERMES_SESSION_CHAT_ID"), user_id=env("HERMES_SESSION_USER_ID"))
    if "html" in args:
        refusal = core.check_caller(cfg, **session)[1]                # the caller check comes before any write
        if refusal:
            return json.dumps({"ok": False, "result": refusal})
        from hermes_constants import get_hermes_home
        try:
            n = core.store_page(str(get_hermes_home()), args["html"])
        except core.PageError as e:
            return json.dumps({"ok": False, "error": "page not stored: %s" % e})
        except OSError as e:
            log.warning("tapglass: page not stored (%s)", type(e).__name__)
            return json.dumps({"ok": False, "error": "page not stored (%s)" % type(e).__name__})
        return json.dumps({"ok": True, "result": "Page stored (%d bytes). It shows in the next window started within 60 minutes; "
                           "a window already running keeps what it shows. After the window is started, send /tapglass." % n})
    text = await core.send_launch(_state["bot"], _state["tg"], cfg, tasks=_state["tasks"], **session)
    return json.dumps({"ok": text.startswith("Launch button sent"), "result": text})


_SCHEMA = {"name": "tapglass_launch",
           "description": "Send the user a private Telegram button that opens their Tapglass window, or hand over one page for it. "
           "With no arguments: send the button to the chat that asked (allowed users only). With html: store ONE "
           "self-contained static HTML page (inline CSS and JS only, no network, no external files, at most 256 KiB). "
           "It replaces any page stored before and is shown in the next window the owner starts by hand within "
           "60 minutes. No live data, no stored state, no windows on demand.",
           "parameters": {"type": "object", "properties": {"html": {"type": "string", "description":
                          "The whole page: one self-contained static HTML document, at most 256 KiB as UTF-8."}},
                          "additionalProperties": False}}


# python-telegram-bot logs full request parameters (including the button URL) at DEBUG: have Hermes' own redactor mask launch tokens.
_TOKEN_PATTERN = r"v1\.[A-Za-z0-9_-]{20,}\.[0-9a-f]{64}"


def register(ctx):
    ctx.register_redaction_patterns([_TOKEN_PATTERN])
    ctx.register_telegram_handler(_wire)
    ctx.register_command("tapglass", handler=_command, description="Send the Tapglass app launch button")
    ctx.register_tool(name="tapglass_launch", toolset="tapglass", schema=_SCHEMA, handler=_tool, is_async=True,
                      description="Send the Tapglass launch button to this private chat, or hand over one static HTML page")
