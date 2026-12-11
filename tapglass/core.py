"""Tapglass core: launch token, signing key and page store. Pure Python, no Hermes or Telegram imports.

The contracts are in the plugin documentation; each line of them has a test.
"""
import asyncio
import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import stat
import threading
import time

log = logging.getLogger("tapglass")
TTL_S = 300
PAGE_MAX = 262144

_PAGE_RE = re.compile(r"p\.[1-9][0-9]{0,18}\.[0-9a-f]{32}\.html\Z")
_TMP_RE = re.compile(r"\.tmp\.[0-9a-f]{16}\Z")
_KEY = None
_KEY_LOCK = threading.Lock()


class PageError(Exception):
    """The page was not stored. The message never holds page text."""


def mint(key, uid, page_id, now, ttl):
    """Return a v2 launch token: base64url payload and HMAC-SHA256 mac."""
    if isinstance(uid, bool) or not isinstance(uid, int) or uid <= 0:
        raise ValueError("uid must be a positive int")
    if not isinstance(page_id, str) or not re.fullmatch(r"[0-9a-f]{32}", page_id):
        raise ValueError("page_id must be 32 lowercase hex digits")
    try:
        i, e = int(now), int(now) + int(ttl)
    except (TypeError, ValueError, OverflowError):
        raise ValueError("now and ttl must be numbers") from None
    if not 1 <= e - i <= 300:
        raise ValueError("ttl out of range")
    payload = {"u": uid, "p": page_id, "i": i, "e": e, "n": secrets.token_hex(8)}
    p = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode()).rstrip(b"=").decode("ascii")
    mac = hmac.new(key, ("v2." + p).encode("ascii"), hashlib.sha256).hexdigest()
    return "v2." + p + "." + mac


def process_key():
    """The module's 32-byte signing key, made once per process under a lock."""
    global _KEY
    with _KEY_LOCK:
        if _KEY is None:
            _KEY = secrets.token_bytes(32)
        return _KEY


def _private_dir(path):
    """Make path 0700, or accept it only if it is already a safe private directory."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        try:
            os.mkdir(path, 0o700)
            return
        except FileExistsError:
            st = os.lstat(path)
        except OSError as e:
            raise PageError(type(e).__name__) from None
    except OSError as e:
        raise PageError(type(e).__name__) from None
    if os.name == "posix":
        ok = stat.S_ISDIR(st.st_mode) and os.getuid() == st.st_uid and stat.S_IMODE(st.st_mode) & 0o077 == 0
    else:
        ok = stat.S_ISDIR(st.st_mode) and not os.path.islink(path)
    if not ok:
        raise PageError("refusing unsafe store directory")


def _unlink_quietly(path):
    try:
        os.unlink(path)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return True


def _prune(directory, keep):
    """Remove stale and excess pages (never `keep`) and stale temp files, following no link."""
    try:
        names = os.listdir(directory)
    except OSError:
        return
    cutoff_old = time.time() - 30 * 86400
    cutoff_tmp = time.time() - 3600
    kept = []
    for name in names:
        path = os.path.join(directory, name)
        try:
            st = os.lstat(path)
        except OSError:
            continue
        if not stat.S_ISREG(st.st_mode):
            continue
        if _PAGE_RE.fullmatch(name):
            if st.st_mtime < cutoff_old:
                if name != keep:
                    _unlink_quietly(path)
                continue
            kept.append((st.st_mtime, name, path))
        elif _TMP_RE.fullmatch(name):
            if st.st_mtime < cutoff_tmp:
                _unlink_quietly(path)
    kept.sort()
    excess = max(0, len(kept) - 100)
    for _, name, path in kept:
        if excess <= 0:
            break
        if name == keep:
            continue
        if _unlink_quietly(path):
            excess -= 1


def store_page(home, html, uid):
    """Store the page under <home>/tapglass/pages and return its random 32-hex page id."""
    if not isinstance(html, str):
        raise PageError("page must be text")
    try:
        data = html.encode("utf-8")
    except UnicodeEncodeError:
        raise PageError("page must be UTF-8 text")
    if not 1 <= len(data) <= PAGE_MAX:
        raise PageError("page size out of range")
    page_id = secrets.token_hex(16)
    pages = os.path.join(home, "tapglass", "pages")
    tmp = None
    try:
        _private_dir(os.path.join(home, "tapglass"))
        _private_dir(pages)
        tmp = os.path.join(pages, ".tmp." + secrets.token_hex(8))
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(tmp, flags, 0o600)
        try:
            written = 0
            while written < len(data):
                written += os.write(fd, data[written:])
            os.fsync(fd)
        finally:
            os.close(fd)
        final = os.path.join(pages, "p.%d.%s.html" % (uid, page_id))
        os.replace(tmp, final)
        _prune(pages, "p.%d.%s.html" % (uid, page_id))
    except OSError as e:
        raise PageError(type(e).__name__) from None
    finally:
        if tmp is not None:
            _unlink_quietly(tmp)
    return page_id


def latest_page(home, uid):
    """The page id of this user's newest stored page (by mtime), or None."""
    pages = os.path.join(home, "tapglass", "pages")
    pattern = re.compile(r"p\.%d\.[0-9a-f]{32}\.html\Z" % uid)
    best = None
    try:
        names = os.listdir(pages)
    except OSError:
        return None
    for name in names:
        if not pattern.fullmatch(name):
            continue
        try:
            st = os.lstat(os.path.join(pages, name))
        except OSError:
            continue
        if not stat.S_ISREG(st.st_mode):
            continue
        if best is None or (st.st_mtime, name) > best[0]:
            best = ((st.st_mtime, name), name)
    return best[1].split(".")[2] if best else None


def count_pages(home):
    """How many page files are stored, for any user."""
    pages = os.path.join(home, "tapglass", "pages")
    try:
        names = os.listdir(pages)
    except OSError:
        return 0
    n = 0
    for name in names:
        if not _PAGE_RE.fullmatch(name):
            continue
        try:
            st = os.lstat(os.path.join(pages, name))
        except OSError:
            continue
        if stat.S_ISREG(st.st_mode):
            n += 1
    return n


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
