"""TEST-ONLY Dogecoin message signer (compact, recoverable). Never imported by the app."""
import base64
import hashlib
import hmac
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from store.dogecrypto import G, N, P, _mul, b58check, doge_message_hash, ripemd160  # noqa: E402


def address(priv):
    Q = _mul(priv, G)
    pub = bytes([2 + (Q[1] & 1)]) + Q[0].to_bytes(32, "big")
    return b58check(b"\x1e" + ripemd160(hashlib.sha256(pub).digest()))


def sign(priv, message):
    h = doge_message_hash(message)
    e = int.from_bytes(h, "big")
    while True:
        k = int.from_bytes(hmac.new(os.urandom(32), h, hashlib.sha256).digest(), "big") % N
        if not k:
            continue
        R = _mul(k, G)
        r = R[0] % N
        if not r:
            continue
        s = pow(k, -1, N) * (e + r * priv) % N
        if not s:
            continue
        recid = (R[1] & 1) | (2 if R[0] >= N else 0)
        if s > N // 2:
            s = N - s
            recid ^= 1
        return base64.b64encode(bytes([27 + 4 + recid]) + r.to_bytes(32, "big") + s.to_bytes(32, "big")).decode()
