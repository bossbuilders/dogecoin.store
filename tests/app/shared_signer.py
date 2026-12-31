"""A small test signer (Dogecoin signed messages and transaction signatures), separate from the wallet's own code."""
import base64
import hashlib
import json
import random

from store.dogecrypto import G, N, _mul, b58check, doge_message_hash, ripemd160


def canon(o):
    if isinstance(o, dict):
        return "{" + ",".join(json.dumps(k, ensure_ascii=False) + ":" + canon(o[k]) for k in sorted(o, key=lambda k: k.encode("utf-16-be"))) + "}"
    if isinstance(o, list):
        return "[" + ",".join(canon(x) for x in o) + "]"
    return json.dumps(o, ensure_ascii=False)


class Key:
    def __init__(self, seed):
        self.rnd = random.Random(seed)
        self.d = self.rnd.randrange(1, N)
        Q = _mul(self.d, G)
        self.pub = (bytes([2 + (Q[1] & 1)]) + Q[0].to_bytes(32, "big")).hex()
        self.address = b58check(b"\x1e" + ripemd160(hashlib.sha256(bytes.fromhex(self.pub)).digest()))

    def _rs(self, z):
        while True:
            k = self.rnd.randrange(1, N)
            R = _mul(k, G)
            r = R[0] % N
            s = pow(k, -1, N) * (z + r * self.d) % N
            if r and s:
                return R, r, s

    def sign(self, message):
        R, r, s = self._rs(int.from_bytes(doge_message_hash(message), "big") % N)
        recid = (R[1] & 1) | (2 if R[0] >= N else 0)
        if s > N // 2:
            s, recid = N - s, recid ^ 1
        return base64.b64encode(bytes([27 + recid + 4]) + r.to_bytes(32, "big") + s.to_bytes(32, "big")).decode()

    def action(self, obj, ts):
        return {"ts": ts, "sig": self.sign("DOGE-ACTION:v1\n" + canon({**obj, "ts": ts}))}

    def sign_digest(self, digest):
        _, r, s = self._rs(int.from_bytes(digest, "big"))
        s = min(s, N - s)

        def der_int(v):
            b = v.to_bytes(32, "big").lstrip(b"\0")
            if b[0] & 0x80:
                b = b"\0" + b
            return b"\x02" + bytes([len(b)]) + b
        body = der_int(r) + der_int(s)
        return (b"\x30" + bytes([len(body)]) + body + b"\x01").hex()
