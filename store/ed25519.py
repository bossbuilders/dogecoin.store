"""Ed25519 (RFC 8032) in plain Python, for node identity keys only (never wallet keys).

The agent (deploy/node/dnode.py) carries the same code, so a node needs nothing but Python. Python integers aren't
constant-time: fine for verifying, and for a key that only ever signs on the machine that holds it. The tests check
it against RFC 8032 and the `cryptography` library.
"""
# --- ed25519 (identical in store/ed25519.py and deploy/node/dnode.py; a test compares them) ---
import hashlib as _hl

_P = 2 ** 255 - 19
_L = 2 ** 252 + 27742317777372353535851937790883648493
_D = -121665 * pow(121666, _P - 2, _P) % _P
_I = pow(2, (_P - 1) // 4, _P)


def _ed_add(a, b):
    e, f = (a[1] - a[0]) * (b[1] - b[0]) % _P, (a[1] + a[0]) * (b[1] + b[0]) % _P
    c, d = 2 * a[3] * b[3] * _D % _P, 2 * a[2] * b[2] % _P
    x, y, z, t = f - e, d - c, d + c, f + e
    return x * y % _P, z * t % _P, y * z % _P, x * t % _P


def _ed_mul(s, p):
    q = (0, 1, 1, 0)
    while s:
        if s & 1:
            q = _ed_add(q, p)
        p = _ed_add(p, p)
        s >>= 1
    return q


def _ed_x(y, sign):
    if y >= _P:
        return None
    x2 = (y * y - 1) * pow(_D * y * y + 1, _P - 2, _P) % _P
    if x2 == 0:
        return None if sign else 0
    x = pow(x2, (_P + 3) // 8, _P)
    if (x * x - x2) % _P:
        x = x * _I % _P
    if (x * x - x2) % _P:
        return None
    return _P - x if (x & 1) != sign else x


_GY = 4 * pow(5, _P - 2, _P) % _P
_GX = _ed_x(_GY, 0)
_G = (_GX, _GY, 1, _GX * _GY % _P)


def _ed_pack(p):
    zi = pow(p[2], _P - 2, _P)
    x, y = p[0] * zi % _P, p[1] * zi % _P
    return (y | ((x & 1) << 255)).to_bytes(32, "little")


def _ed_unpack(b):
    y = int.from_bytes(b, "little")
    sign, y = y >> 255, y & ((1 << 255) - 1)
    x = _ed_x(y, sign)
    return None if x is None else (x, y, 1, x * y % _P)


def _ed_secret(seed):
    h = _hl.sha512(seed).digest()
    a = int.from_bytes(h[:32], "little")
    return (a & ((1 << 254) - 8)) | (1 << 254), h[32:]


def ed_public(seed):
    return _ed_pack(_ed_mul(_ed_secret(seed)[0], _G))


def ed_sign(seed, msg):
    a, prefix = _ed_secret(seed)
    pub = _ed_pack(_ed_mul(a, _G))
    r = int.from_bytes(_hl.sha512(prefix + msg).digest(), "little") % _L
    rs = _ed_pack(_ed_mul(r, _G))
    h = int.from_bytes(_hl.sha512(rs + pub + msg).digest(), "little") % _L
    return rs + ((r + h * a) % _L).to_bytes(32, "little")


def ed_verify(pub, msg, sig):
    if len(pub) != 32 or len(sig) != 64:
        return False
    a, r, s = _ed_unpack(pub), _ed_unpack(sig[:32]), int.from_bytes(sig[32:], "little")
    if a is None or r is None or s >= _L:
        return False
    if _ed_pack(_ed_mul(8, a)) == _ed_pack((0, 1, 1, 0)):
        return False                                   # a small-order key would accept signatures nobody made
    h = int.from_bytes(_hl.sha512(sig[:32] + pub + msg).digest(), "little") % _L
    x, y = _ed_mul(s, _G), _ed_add(r, _ed_mul(h, a))
    return (x[0] * y[2] - y[0] * x[2]) % _P == 0 and (x[1] * y[2] - y[1] * x[2]) % _P == 0
# --- end ed25519 ---
