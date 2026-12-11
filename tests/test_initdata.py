import base64, hashlib, hmac, json, os, sys, time, unittest
from urllib.parse import urlencode
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "miniapp"))
import initdata as I  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402
from cryptography.hazmat.primitives import serialization  # noqa: E402

BOT_ID = 123456789
TOKEN = str(BOT_ID) + ":" + "Fk" * 17 + "x"          # synthetic, assembled at run time
NOW = 1_800_000_000
USER = {"id": 777, "first_name": "T", "language_code": "en"}


def fields(auth_date=NOW - 10, user=USER, extra=None):
    f = {"auth_date": str(auth_date), "query_id": "AAFAKE", "user": json.dumps(user, separators=(",", ":"))}
    if extra: f.update(extra)
    return f


def sign_hmac(f, token=TOKEN):
    dcs = "\n".join("%s=%s" % (k, f[k]) for k in sorted(f))
    sk = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    return urlencode(dict(f, hash=hmac.new(sk, dcs.encode(), hashlib.sha256).hexdigest()))


KEY = Ed25519PrivateKey.generate()
PUB = KEY.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()


def sign_ed(f, bot_id=BOT_ID, key=KEY):
    dcs = "%d:WebAppData\n" % bot_id + "\n".join("%s=%s" % (k, f[k]) for k in sorted(f))
    sig = base64.urlsafe_b64encode(key.sign(dcs.encode())).decode().rstrip("=")
    return urlencode(dict(f, signature=sig))


class Hmac(unittest.TestCase):
    def ok(self, s, **kw):
        return I.validate_hmac(s, TOKEN, NOW, **kw)

    def test_valid(self):
        r = self.ok(sign_hmac(fields()))
        self.assertEqual(r["user_id"], 777)

    def test_tampered_field_rejected(self):
        s = sign_hmac(fields()).replace("AAFAKE", "BBFAKE")
        with self.assertRaises(I.Rejected) as c: self.ok(s)
        self.assertEqual(c.exception.reason, "bad_signature")

    def test_wrong_token_rejected(self):
        with self.assertRaises(I.Rejected): I.validate_hmac(sign_hmac(fields(), "999:OTHER"), TOKEN, NOW)

    def test_user_swap_rejected(self):
        s = sign_hmac(fields())
        evil = s.replace("%22id%22%3A777", "%22id%22%3A1")
        self.assertNotEqual(s, evil)
        with self.assertRaises(I.Rejected): self.ok(evil)

    def test_expired(self):
        with self.assertRaises(I.Rejected) as c: self.ok(sign_hmac(fields(auth_date=NOW - 301)))
        self.assertEqual(c.exception.reason, "expired")
        self.ok(sign_hmac(fields(auth_date=NOW - 300)))   # boundary: exactly max_age accepted

    def test_future_rejected_beyond_skew(self):
        with self.assertRaises(I.Rejected) as c: self.ok(sign_hmac(fields(auth_date=NOW + 31)))
        self.assertEqual(c.exception.reason, "from_future")
        self.ok(sign_hmac(fields(auth_date=NOW + 30)))

    def test_auth_date_must_be_plain_decimal(self):
        for bad in ("abc", "", "-5", "1e9", " 1800000000", "0x10", "١٨٠٠٠٠٠٠٠٠", "1800000000.5"):
            with self.assertRaises(I.Rejected, msg=repr(bad)): self.ok(sign_hmac(fields(auth_date=bad)))

    def test_missing_auth_date_or_user(self):
        f = fields(); del f["auth_date"]
        with self.assertRaises(I.Rejected): self.ok(sign_hmac(f))
        f = fields(); del f["user"]
        with self.assertRaises(I.Rejected): self.ok(sign_hmac(f))

    def test_user_must_have_plain_integer_id(self):
        for u in ({"id": "777"}, {"id": True}, {"id": 1.5}, {"id": -1}, {"id": 0}, {"name": "x"}, [1], "x", None):
            with self.assertRaises(I.Rejected, msg=repr(u)): self.ok(sign_hmac(fields(user=u)))

    def test_user_not_json(self):
        f = fields(); f["user"] = "{not json"
        with self.assertRaises(I.Rejected): self.ok(sign_hmac(f))

    def test_missing_hash_and_garbage(self):
        for s in ("", "a", "hash=", "auth_date=1&user=%7B%7D", "%%%", "hash=zz&auth_date=1"):
            with self.assertRaises(I.Rejected, msg=repr(s)): self.ok(s)

    def test_duplicate_keys_rejected(self):
        s = sign_hmac(fields()) + "&auth_date=%d" % (NOW - 1)
        with self.assertRaises(I.Rejected) as c: self.ok(s)
        self.assertEqual(c.exception.reason, "duplicate_key")

    def test_oversize_rejected_before_crypto(self):
        with self.assertRaises(I.Rejected) as c: self.ok("a=" + "x" * (I.LIMITS["max_init_data_bytes"] + 1))
        self.assertEqual(c.exception.reason, "too_large")

    def test_non_string_and_bytes_inputs(self):
        for v in (None, 5, b"x", ["a"], {"a": 1}):
            with self.assertRaises(I.Rejected): I.validate_hmac(v, TOKEN, NOW)

    def test_empty_token_or_bad_now_fail_closed(self):
        s = sign_hmac(fields())
        for tok in ("", None, 5):
            with self.assertRaises(I.Rejected): I.validate_hmac(s, tok, NOW)
        for now in (None, "x", float("nan"), float("inf"), True):
            with self.assertRaises(I.Rejected): I.validate_hmac(s, TOKEN, now)

    def test_max_age_bounded(self):
        for bad in (0, -1, 10**9, None, float("nan")):
            with self.assertRaises(I.Rejected, msg=repr(bad)): I.validate_hmac(sign_hmac(fields()), TOKEN, NOW, max_age=bad)

    def test_signature_field_is_not_a_bypass_in_hmac_mode(self):
        s = sign_hmac(fields()) + "&signature=AAAA"
        with self.assertRaises(I.Rejected): self.ok(s)


class Ed(unittest.TestCase):
    def ok(self, s, **kw):
        return I.validate_ed25519(s, BOT_ID, PUB, NOW, **kw)

    def test_valid(self):
        self.assertEqual(self.ok(sign_ed(fields()))["user_id"], 777)

    def test_valid_when_hash_param_also_present(self):   # real initData carries both hash and signature
        s = sign_ed(fields()) + "&hash=" + "ab" * 32
        self.assertEqual(self.ok(s)["user_id"], 777)

    def test_tampered(self):
        with self.assertRaises(I.Rejected) as c: self.ok(sign_ed(fields()).replace("AAFAKE", "BBFAKE"))
        self.assertEqual(c.exception.reason, "bad_signature")

    def test_wrong_bot_id_rejected(self):
        with self.assertRaises(I.Rejected): I.validate_ed25519(sign_ed(fields()), BOT_ID + 1, PUB, NOW)

    def test_wrong_key_rejected(self):
        other = Ed25519PrivateKey.generate().public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()
        with self.assertRaises(I.Rejected): I.validate_ed25519(sign_ed(fields()), BOT_ID, other, NOW)

    def test_bad_pubkey_inputs_fail_closed(self):
        s = sign_ed(fields())
        for k in ("", "zz", "ab" * 31, "ab" * 33, None, 5):
            with self.assertRaises(I.Rejected, msg=repr(k)): I.validate_ed25519(s, BOT_ID, k, NOW)

    def test_bot_id_must_be_positive_int(self):
        s = sign_ed(fields())
        for b in (0, -1, "123456789", True, None, 1.5):
            with self.assertRaises(I.Rejected, msg=repr(b)): I.validate_ed25519(s, b, PUB, NOW)

    def test_expired_and_future(self):
        with self.assertRaises(I.Rejected): self.ok(sign_ed(fields(auth_date=NOW - 301)))
        with self.assertRaises(I.Rejected): self.ok(sign_ed(fields(auth_date=NOW + 31)))

    def test_bad_signature_encoding(self):
        for sig in ("", "!!!", "A" * 5, "A" * 200, "AAAA" * 16):
            s = urlencode(dict(fields(), signature=sig))
            with self.assertRaises(I.Rejected, msg=sig): self.ok(s)

    def test_missing_signature(self):
        with self.assertRaises(I.Rejected): self.ok(urlencode(fields()))

    def test_replayed_to_other_algorithm_rejected(self):
        with self.assertRaises(I.Rejected): I.validate_hmac(sign_ed(fields()), TOKEN, NOW)
        with self.assertRaises(I.Rejected): self.ok(sign_hmac(fields()))


class Authorize(unittest.TestCase):
    def test_allowlist(self):
        self.assertTrue(I.authorize(777, {777}))
        self.assertFalse(I.authorize(778, {777}))
        self.assertFalse(I.authorize(777, set()))
        self.assertFalse(I.authorize(777, None))
        self.assertFalse(I.authorize("777", {777}))
        self.assertFalse(I.authorize(True, {1}))


class Check(unittest.TestCase):
    def test_never_raises(self):
        for v in (None, 5, "", "x" * 20000, sign_hmac(fields())[:-3]):
            ok, reason = I.check_hmac(v, TOKEN, NOW)
            self.assertFalse(ok); self.assertIsInstance(reason, str)
        ok, _ = I.check_hmac(sign_hmac(fields()), TOKEN, NOW)
        self.assertTrue(ok)

    def test_limits_are_explicit(self):
        self.assertEqual(set(I.LIMITS), {"max_init_data_bytes", "max_age_s", "max_age_cap_s", "future_skew_s", "max_fields"})


if __name__ == "__main__":
    unittest.main()
