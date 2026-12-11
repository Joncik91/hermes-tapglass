"""Tapglass launch logic. Pure Python, no Hermes imports, no Telegram SDK imports at module level.

Security contract (each line has a test):
- destination = the calling session's own private chat, never an argument; chat id must equal the caller's user id (private chat)
- caller must be in the allowlist (integer Telegram user ids); everything else is refused with a generic text
- the launch token is HMAC-signed, single-use at the server, <= 300 s; it is only ever placed in the button URL
- the token, the secret and the URL never appear in return values, exceptions or log lines
- the launch message is deleted after the token lifetime (fallback: edit its keyboard away)
- a handed-over page goes only to <Hermes home>/tapglass-handover/page.html (no path from the caller), 1..PAGE_MAX UTF-8
  bytes, mode 0600, put in place by rename; only its byte count is logged
"""
import asyncio
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import stat
import time
from base64 import urlsafe_b64encode

log = logging.getLogger("tapglass")
APP_ID = "game"
ENV_NAMES = ("TAPGLASS_ORIGIN", "TAPGLASS_ALLOW", "TAPGLASS_SECRET_FILE")
TTL_S = 300
PAGE_MAX = 262144                 # same value in creds/p2m.py and plugin/live/app_server.py (no shared import)
HANDOVER_DIR = "tapglass-handover"
_ORIGIN = re.compile(r"(https://[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?(:[0-9]{1,5})?|http://127\.0\.0\.1:[0-9]{1,5})")


class ConfigError(Exception):
    pass


class PageError(Exception):
    """The page was not stored. The message never holds page text."""


class Cfg:
    def __init__(self, origin, secret, allow):
        self.origin, self.secret, self.allow = origin, secret, frozenset(allow)


def load_config(env=None):
    """TAPGLASS_ORIGIN, TAPGLASS_ALLOW (comma separated integer user ids), TAPGLASS_SECRET_FILE (0600, regular, >= 32 bytes)."""
    env = os.environ if env is None else env
    origin = env.get("TAPGLASS_ORIGIN", "")
    if not _ORIGIN.fullmatch(origin):
        raise ConfigError("TAPGLASS_ORIGIN must be https://host[:port] (or http://127.0.0.1:port)")
    try:
        allow = {int(x) for x in env.get("TAPGLASS_ALLOW", "").split(",") if x.strip()}
    except ValueError:
        raise ConfigError("TAPGLASS_ALLOW must be comma separated integers")
    if not allow or any(a <= 0 for a in allow):
        raise ConfigError("TAPGLASS_ALLOW must list at least one positive (private) user id")
    p = env.get("TAPGLASS_SECRET_FILE", "")
    try:
        fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)       # never follow a symlink; validate the OPENED file, not the path
    except OSError:
        raise ConfigError("TAPGLASS_SECRET_FILE is missing or is a symlink")
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_mode & 0o077 or st.st_uid != os.getuid():
            raise ConfigError("TAPGLASS_SECRET_FILE must be a regular file owned by this user with mode 0600")
        secret = os.read(fd, 4096).strip()
    finally:
        os.close(fd)
    if len(secret) < 32:
        raise ConfigError("TAPGLASS_SECRET_FILE must hold at least 32 bytes")
    return Cfg(origin, secret, allow)


def mint_launch_token(secret, user_id, app_id, now, ttl):
    """Same wire format as miniapp/server.py (a cross-test proves the server accepts it)."""
    if not isinstance(ttl, int) or not 1 <= ttl <= TTL_S:
        raise ValueError("ttl out of range")
    p = urlsafe_b64encode(json.dumps({"u": user_id, "a": app_id, "e": int(now) + ttl, "n": secrets.token_hex(8)},
                                     separators=(",", ":")).encode()).decode().rstrip("=")
    return "v1.%s.%s" % (p, hmac.new(secret, ("v1." + p).encode(), hashlib.sha256).hexdigest())


def _int(v):
    try:
        n = int(str(v))
        return n if str(n) == str(v).strip() else None
    except (TypeError, ValueError):
        return None


def check_caller(cfg, platform, chat_type, chat_id, user_id):
    """Returns (user_id, None) if allowed, else (None, generic refusal)."""
    if str(platform).lower() != "telegram":
        return None, "Tapglass launch works only from a Telegram private chat."
    cid, uid = _int(chat_id), _int(user_id)
    if str(chat_type).lower() not in ("dm", "private") or cid is None or uid is None or cid <= 0 or cid != uid:
        return None, "Tapglass launch works only in a private chat."
    if uid not in cfg.allow:
        return None, "Not allowed."
    return uid, None


def _markup(bot_module, url, text):
    return bot_module.InlineKeyboardMarkup([[bot_module.InlineKeyboardButton(text, web_app=bot_module.WebAppInfo(url=url))]])


async def _expire(bot, chat_id, message_id, ttl):
    """Remove the launch button once its token has expired: delete the message (verifiable, definitive); if that fails,
    edit the message to drop its keyboard (reply_markup omitted; whether Telegram then clears it is NOT verified offline)."""
    try:
        await asyncio.sleep(ttl + 2)
        try:
            await bot.delete_message(chat_id=chat_id, message_id=message_id)
        except Exception as e:
            log.info("tapglass: delete failed (%s), editing keyboard away", type(e).__name__)
            await bot.edit_message_reply_markup(chat_id=chat_id, message_id=message_id, reply_markup=None)
    except asyncio.CancelledError:
        raise
    except Exception as e:
        log.warning("tapglass: could not remove expired launch button (%s); its token has expired", type(e).__name__)


async def send_launch(bot, tg, cfg, *, platform, chat_type, chat_id, user_id, now=time.time, ttl=TTL_S, tasks=None):
    """Send the launch button to the caller's own private chat. Returns user-safe text only."""
    uid, refusal = check_caller(cfg, platform, chat_type, chat_id, user_id)
    if refusal:
        return refusal
    if bot is None:
        return "Telegram is not connected yet; try again in a moment."
    token = mint_launch_token(cfg.secret, uid, APP_ID, now(), ttl)
    url = "%s/launch?lt=%s" % (cfg.origin, token)
    try:
        msg = await bot.send_message(chat_id=uid, text="Tapglass app ready. Tap to open (single use, expires in %d min)." % (ttl // 60),
                                     reply_markup=_markup(tg, url, "Open app"))
    except Exception as e:
        name = type(e).__name__
        errors = getattr(tg, "error", None)
        network, bad_request = getattr(errors, "NetworkError", None), getattr(errors, "BadRequest", None)
        if (isinstance(network, type) and isinstance(e, network)
                and not (isinstance(bad_request, type) and isinstance(e, bad_request))):
            log.warning("tapglass: send outcome unknown (%s)", name)    # Telegram may have it: never resend
            return ("Delivery unknown (%s). The button may have arrived: check the chat before asking again. "
                    "A button that arrived works once and expires in %d minutes." % (name, ttl // 60))
        log.warning("tapglass: send failed (%s)", name)
        return "Could not send the launch button (%s)." % name
    task = asyncio.get_running_loop().create_task(_expire(bot, uid, msg.message_id, ttl))
    if tasks is not None:
        tasks.add(task)
        task.add_done_callback(tasks.discard)
    return "Launch button sent. It works once for %d minutes." % (ttl // 60)


def store_page(home, html):
    """Hand over ONE page for the next window (handover file v1): write the UTF-8 bytes of `html` to
    <home>/tapglass-handover/page.html, mode 0600, by rename, so a reader never sees a mix. The dir is made 0700 when
    absent; when present it must be a real directory owned by this user. Returns the byte count; raises PageError."""
    if not isinstance(html, str):
        raise PageError("the page must be text")
    try:
        data = html.encode("utf-8")
    except UnicodeEncodeError:
        raise PageError("the page is not valid UTF-8 text")
    if not 1 <= len(data) <= PAGE_MAX:
        raise PageError("the page must be 1 to %d bytes" % PAGE_MAX)
    path = os.path.join(home, HANDOVER_DIR)
    try:
        os.mkdir(path, 0o700)
    except FileExistsError:
        pass
    except OSError as e:
        raise PageError("cannot make the handover folder (%s)" % type(e).__name__)
    try:
        dfd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)   # never follow a symlink
    except OSError:
        raise PageError("the handover folder is not a plain folder")
    try:
        st = os.fstat(dfd)
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid():
            raise PageError("the handover folder is not owned by this user")
        tmp = ".page.%s.tmp" % secrets.token_hex(8)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=dfd)
        try:
            try:
                os.fchmod(fd, 0o600)                                   # whatever the umask
                view = memoryview(data)
                while view:
                    view = view[os.write(fd, view):]
                os.fsync(fd)
            finally:
                os.close(fd)
            os.replace(tmp, "page.html", src_dir_fd=dfd, dst_dir_fd=dfd)
        except BaseException:
            try:
                os.unlink(tmp, dir_fd=dfd)
            except OSError:
                pass
            raise
    finally:
        os.close(dfd)
    log.info("tapglass: page stored (%d bytes)", len(data))
    return len(data)
