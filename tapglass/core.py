"""Tapglass core: signing key and shared helpers. Pure Python, no Hermes or Telegram imports.

The contracts are in the plugin documentation; each line of them has a test.
"""
import os
import secrets
import stat
import threading

PAGE_MAX = 262144
_KEY = None
_KEY_LOCK = threading.Lock()


class PageError(Exception):
    """The page was not stored. The message never holds page text."""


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


def _markup(bot_module, url, text, rows=None):
    """One keyboard: a row per entry of rows, one button a row; rows defaults to the single (url, text) button."""
    if rows is None:
        rows = [(url, text)]
    return bot_module.InlineKeyboardMarkup(
        [[bot_module.InlineKeyboardButton(label, web_app=bot_module.WebAppInfo(url=row_url))]
         for row_url, label in rows])
