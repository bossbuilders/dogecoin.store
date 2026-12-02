"""Standard-library Dogecoin message-signature verification for CI.

Compatible with:
  - OG Wallet / DogeKey static/js/dogekey/signing.js (signDogeMessage)
  - Dogecoin Core `signmessage` / `verifymessage`
  - BossOS utils/doge_action_auth.py DOGE-ACTION:v1 message format

Verification only. No private keys are handled here.
"""
import base64
import hashlib
import json

# --- secp256k1 -------------------------------------------------------------
P = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEFFFFFC2F
N = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
G = (0x79BE667EF9DCBBAC55A06295CE870B07029BFCDB2DCE28D959F2815B16F81798,
     0x483ADA7726A3C4655DA4FBFC0E1108A8FD17B448A68554199C47D08FFB10D4B8)


def _add(a, b):
    if a is None:
        return b
    if b is None:
        return a
    if a[0] == b[0] and (a[1] + b[1]) % P == 0:
        return None
    if a == b:
        lam = 3 * a[0] * a[0] * pow(2 * a[1], -1, P) % P
    else:
        lam = (b[1] - a[1]) * pow(b[0] - a[0], -1, P) % P
    x = (lam * lam - a[0] - b[0]) % P
    return (x, (lam * (a[0] - x) - a[1]) % P)


def _mul(k, pt):
    out = None
    while k:
        if k & 1:
            out = _add(out, pt)
        pt = _add(pt, pt)
        k >>= 1
    return out


def _recover(h, r, s, recid):
    if not (0 < r < N and 0 < s < N):
        return None
    x = r + (recid >> 1) * N
    if x >= P:
        return None
    y = pow((x * x * x + 7) % P, (P + 1) // 4, P)
    if (y * y - (x * x * x + 7)) % P:
        return None
    if (y & 1) != (recid & 1):
        y = P - y
    R = (x, y)
    e = int.from_bytes(h, "big") % N
    rinv = pow(r, -1, N)
    return _add(_mul(s * rinv % N, R), _mul((-e * rinv) % N, G))


# --- hashing / encoding ----------------------------------------------------
def _ripemd160_pure(msg):
    # Fallback for OpenSSL builds without ripemd160.
    def rol(x, n):
        return ((x << n) | (x >> (32 - n))) & 0xFFFFFFFF
    r1 = [0,1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,7,4,13,1,10,6,15,3,12,0,9,5,2,14,11,8,
          3,10,14,4,9,15,8,1,2,7,0,6,13,11,5,12,1,9,11,10,0,8,12,4,13,3,7,15,14,5,6,2,
          4,0,5,9,7,12,2,10,14,1,3,8,11,6,15,13]
    r2 = [5,14,7,0,9,2,11,4,13,6,15,8,1,10,3,12,6,11,3,7,0,13,5,10,14,15,8,12,4,9,1,2,
          15,5,1,3,7,14,6,9,11,8,12,2,10,0,4,13,8,6,4,1,3,11,15,0,5,12,2,13,9,7,10,14,
          12,15,10,4,1,5,8,7,6,2,13,14,0,3,9,11]
    s1 = [11,14,15,12,5,8,7,9,11,13,14,15,6,7,9,8,7,6,8,13,11,9,7,15,7,12,15,9,11,7,13,12,
          11,13,6,7,14,9,13,15,14,8,13,6,5,12,7,5,11,12,14,15,14,15,9,8,9,14,5,6,8,6,5,12,
          9,15,5,11,6,8,13,12,5,12,13,14,11,8,5,6]
    s2 = [8,9,9,11,13,15,15,5,7,7,8,11,14,14,12,6,9,13,15,7,12,8,9,11,7,7,12,7,6,15,13,11,
          9,7,15,11,8,6,6,14,12,13,5,14,13,13,7,5,15,5,8,11,14,14,6,14,6,9,12,9,12,5,15,8,
          8,5,12,9,12,5,14,6,8,13,6,5,15,13,11,11]
    K1 = [0x00000000, 0x5A827999, 0x6ED9EBA1, 0x8F1BBCDC, 0xA953FD4E]
    K2 = [0x50A28BE6, 0x5C4DD124, 0x6D703EF3, 0x7A6D76E9, 0x00000000]

    def f(j, x, y, z):
        if j < 16:
            return x ^ y ^ z
        if j < 32:
            return (x & y) | (~x & z)
        if j < 48:
            return (x | ~y) ^ z
        if j < 64:
            return (x & z) | (y & ~z)
        return x ^ (y | ~z)

    m = bytearray(msg)
    ml = len(m) * 8
    m.append(0x80)
    while len(m) % 64 != 56:
        m.append(0)
    m += ml.to_bytes(8, "little")
    h = [0x67452301, 0xEFCDAB89, 0x98BADCFE, 0x10325476, 0xC3D2E1F0]
    for i in range(0, len(m), 64):
        X = [int.from_bytes(m[i + 4 * j:i + 4 * j + 4], "little") for j in range(16)]
        al, bl, cl, dl, el = h
        ar, br, cr, dr, er = h
        for j in range(80):
            t = (rol((al + (f(j, bl, cl, dl) & 0xFFFFFFFF) + X[r1[j]] + K1[j // 16]) & 0xFFFFFFFF, s1[j]) + el) & 0xFFFFFFFF
            al, el, dl, cl, bl = el, dl, rol(cl, 10), bl, t
            t = (rol((ar + (f(79 - j, br, cr, dr) & 0xFFFFFFFF) + X[r2[j]] + K2[j // 16]) & 0xFFFFFFFF, s2[j]) + er) & 0xFFFFFFFF
            ar, er, dr, cr, br = er, dr, rol(cr, 10), br, t
        t = (h[1] + cl + dr) & 0xFFFFFFFF
        h[1] = (h[2] + dl + er) & 0xFFFFFFFF
        h[2] = (h[3] + el + ar) & 0xFFFFFFFF
        h[3] = (h[4] + al + br) & 0xFFFFFFFF
        h[4] = (h[0] + bl + cr) & 0xFFFFFFFF
        h[0] = t
    return b"".join(x.to_bytes(4, "little") for x in h)


def ripemd160(b):
    try:
        return hashlib.new("ripemd160", b).digest()
    except (ValueError, TypeError):
        return _ripemd160_pure(b)


def sha256d(b):
    return hashlib.sha256(hashlib.sha256(b).digest()).digest()


B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def b58check(payload):
    data = payload + sha256d(payload)[:4]
    n = int.from_bytes(data, "big")
    s = ""
    while n:
        n, r = divmod(n, 58)
        s = B58[r] + s
    return "1" * (len(data) - len(data.lstrip(b"\0"))) + s


def _compact_size(n):
    if n < 0xFD:
        return bytes([n])
    if n <= 0xFFFF:
        return b"\xfd" + n.to_bytes(2, "little")
    return b"\xfe" + n.to_bytes(4, "little")


def doge_message_hash(message):
    p = b"Dogecoin Signed Message:\n"
    m = message.encode("utf-8")
    return sha256d(_compact_size(len(p)) + p + _compact_size(len(m)) + m)


def verify_message(address, message, signature_b64):
    try:
        sig = base64.b64decode(signature_b64, validate=True)
    except Exception:
        return False
    if len(sig) != 65 or not 27 <= sig[0] <= 34:
        return False
    compressed = sig[0] >= 31
    recid = (sig[0] - 27) & 3
    r = int.from_bytes(sig[1:33], "big")
    s = int.from_bytes(sig[33:], "big")
    Q = _recover(doge_message_hash(message), r, s, recid)
    if Q is None:
        return False
    if compressed:
        pub = bytes([2 + (Q[1] & 1)]) + Q[0].to_bytes(32, "big")
    else:
        pub = b"\x04" + Q[0].to_bytes(32, "big") + Q[1].to_bytes(32, "big")
    return b58check(b"\x1e" + ripemd160(hashlib.sha256(pub).digest())) == address


# --- BossOS DOGE-ACTION:v1 -------------------------------------------------
ACTION_PREFIX = "DOGE-ACTION:v1"
LISTING_ACTION = "marketplace.listing.publish"


def build_action_message(action, address, nonce, timestamp, **payload):
    """Byte-identical to utils/doge_action_auth.py build_action_message."""
    body = {"action": str(action), "address": str(address), "nonce": str(nonce), "timestamp": int(timestamp)}
    for k, v in payload.items():
        if v is not None:
            body[k] = v
    return ACTION_PREFIX + "\n" + json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def listing_message(merchant, sig):
    m = {k: v for k, v in merchant.items() if k != "signature"}
    return build_action_message(LISTING_ACTION, sig["address"], sig["nonce"], sig["timestamp"], merchant=m)


def check_merchant_signature(merchant):
    s = merchant.get("signature")
    if not s:
        return "unsigned", None
    if not all(s.get(k) for k in ("address", "nonce", "timestamp", "sig")):
        return "invalid", "incomplete signature"
    if merchant.get("controller_address") and s["address"] != merchant["controller_address"]:
        return "invalid", "signer is not the controller wallet"
    if verify_message(s["address"], listing_message(merchant, s), s["sig"]):
        return "signed", None
    return "invalid", "signature does not match listing"
