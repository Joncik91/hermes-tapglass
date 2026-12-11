"""Tapglass core: launch token, signing key and page store. Pure Python, no Hermes or Telegram imports.

The contracts are in the plugin documentation; each line of them has a test.
"""
import asyncio
import logging

log = logging.getLogger("tapglass")
TTL_S = 300
PAGE_MAX = 262144


class PageError(Exception):
    """The page was not stored. The message never holds page text."""


def mint(key, uid, page_id, now, ttl):
    raise NotImplementedError


def process_key():
    raise NotImplementedError


def store_page(home, html, uid):
    raise NotImplementedError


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
