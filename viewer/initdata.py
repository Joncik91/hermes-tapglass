"""Telegram Mini App initData validation. Fail closed: anything unexpected is a rejection.

Algorithms follow https://core.telegram.org/bots/webapps#validating-data-received-via-the-mini-app
(read raw 2026-11-28). They are implemented from that text; agreement with Telegram's REAL signatures is
not proven offline: the first real initData from a phone is the first true test vector (slice M2).

validate_hmac    : hash   = HMAC_SHA256(key=HMAC_SHA256(key="WebAppData", msg=bot_token), msg=data_check_string)
validate_ed25519 : signature (base64url, 64 bytes) over  "<bot_id>:WebAppData\\n" + data_check_string,
                   verified with Telegram's public key. The web server then needs only the bot id and a PUBLIC key,
                   never the bot token. The public key is passed in by the caller (no key is hard-coded here).
data_check_string = "key=value" lines of all received fields except hash (and, for Ed25519, signature),
sorted by key, joined by "\\n".
"""
import base64
import hashlib
import hmac
import math
import re
from urllib.parse import parse_qsl

LIMITS = {
    "max_init_data_bytes": 8192,   # whole initData string
    "max_age_s": 300,              # default accepted age of auth_date
    "max_age_cap_s": 3600,         # a caller may not ask for more than this
    "future_skew_s": 30,           # auth_date may be at most this far ahead of "now"
    "max_fields": 20,
}
_AUTH_DATE = re.compile(r"[0-9]{1,12}")
_HASH = re.compile(r"[0-9a-f]{64}")
_SIG = re.compile(r"[A-Za-z0-9_-]{86}")          # 64 bytes, unpadded base64url


class Rejected(Exception):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def _is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _parse(init_data):
    if not isinstance(init_data, str):
        raise Rejected("not_a_string")
    if len(init_data.encode("utf-8", "strict")) > LIMITS["max_init_data_bytes"]:
        raise Rejected("too_large")
    try:
        pairs = parse_qsl(init_data, keep_blank_values=True, strict_parsing=True,
                          encoding="utf-8", errors="strict", max_num_fields=LIMITS["max_fields"])
    except ValueError:
        raise Rejected("malformed")
    if not pairs:
        raise Rejected("malformed")
    out = {}
    for k, v in pairs:
        if k in out:
            raise Rejected("duplicate_key")
        out[k] = v
    return out


def _check_now_and_age(now, max_age):
    if isinstance(now, bool) or not isinstance(now, (int, float)) or not math.isfinite(now):
        raise Rejected("bad_now")
    if not _is_int(max_age) or not 1 <= max_age <= LIMITS["max_age_cap_s"]:
        raise Rejected("bad_max_age")


def _finish(f, now, max_age):
    ad = f.get("auth_date")
    if ad is None or not _AUTH_DATE.fullmatch(ad):
        raise Rejected("bad_auth_date")
    auth_date = int(ad)
    if auth_date > now + LIMITS["future_skew_s"]:
        raise Rejected("from_future")
    if now - auth_date > max_age:
        raise Rejected("expired")
    import json
    try:
        user = json.loads(f.get("user", ""))
    except ValueError:
        raise Rejected("bad_user")
    uid = user.get("id") if isinstance(user, dict) else None
    if not _is_int(uid) or uid <= 0 or uid >= 2 ** 63:
        raise Rejected("bad_user")
    return {"user_id": uid, "auth_date": auth_date, "fields": f}


def _dcs(f, drop):
    return "\n".join("%s=%s" % (k, f[k]) for k in sorted(f) if k not in drop)


def validate_hmac(init_data, bot_token, now, max_age=LIMITS["max_age_s"]):
    _check_now_and_age(now, max_age)
    if not isinstance(bot_token, str) or not bot_token:
        raise Rejected("bad_token")
    f = _parse(init_data)
    h = f.get("hash")
    if h is None or not _HASH.fullmatch(h):
        raise Rejected("bad_hash")
    secret = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
    want = hmac.new(secret, _dcs(f, {"hash"}).encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(want.encode(), h.encode()):
        raise Rejected("bad_signature")
    return _finish(f, now, max_age)


def validate_ed25519(init_data, bot_id, public_key_hex, now, max_age=LIMITS["max_age_s"]):
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    _check_now_and_age(now, max_age)
    if not _is_int(bot_id) or bot_id <= 0:
        raise Rejected("bad_bot_id")
    if not isinstance(public_key_hex, str) or not re.fullmatch(r"[0-9a-f]{64}", public_key_hex):
        raise Rejected("bad_public_key")
    f = _parse(init_data)
    sig = f.get("signature")
    if sig is None or not _SIG.fullmatch(sig):
        raise Rejected("bad_signature_field")
    raw = base64.urlsafe_b64decode(sig + "==")
    msg = ("%d:WebAppData\n" % bot_id + _dcs(f, {"hash", "signature"})).encode("utf-8")
    try:
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(public_key_hex)).verify(raw, msg)
    except (InvalidSignature, ValueError):
        raise Rejected("bad_signature")
    return _finish(f, now, max_age)


def authorize(user_id, allowlist):
    """Identity is not permission: only an explicit allowlist of integer Telegram user ids passes."""
    return _is_int(user_id) and isinstance(allowlist, (set, frozenset)) and user_id in allowlist


def _wrap(fn, *a, **kw):
    try:
        return True, fn(*a, **kw)["user_id"]
    except Rejected as r:
        return False, r.reason
    except Exception:           # fail closed, never leak details
        return False, "internal_error"


def check_hmac(*a, **kw):
    return _wrap(validate_hmac, *a, **kw)


def check_ed25519(*a, **kw):
    return _wrap(validate_ed25519, *a, **kw)
