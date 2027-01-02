#!/usr/bin/env python3
"""Ðnode agent: connects your Dogecoin node (and Doginals indexer) to the Dogecoin.Store ecosystem.

  dnode.py pair --store https://dogecoin.store --name "My node"   # shows a code; approve it with ÐWallet
  dnode.py run                                                     # keep connected (the installer makes this a service)
  dnode.py status
  dnode.py share --cpu 2 --ram 4 --storage 50 --hours 22-7         # choose what this computer contributes (nothing by default)
  dnode.py rebuild <manifest id> --out file                        # rebuild an asset from your own Dogecoin node alone
  dnode.py pause | resume | withdraw                               # stop for now, carry on, or leave the network
  dnode.py share --media yes; dnode.py media --dmedia DIR ...      # optional: carry ÐMedia calls (trusted nodes only)
  dnode.py app --on                                                # open ÐSocial from this computer, as signed code

What it does and doesn't do
  * It only makes OUTGOING HTTPS connections to the store's hub (no open ports, no inbound connections).
  * It answers a short list of read-only questions about the chain from your local Doginals indexer
    (a coin's Doginals, a Doginal's details and picture, the block count). Nothing else is reachable.
  * It has its own key (~/.dnode/node.key), made here and never sent anywhere. It signs every message. It isn't a wallet key.
  * It never sees wallet keys and can't move coins. Your node runs with its wallet turned off.
  * Media role (off unless you turn it on, and only used on trusted nodes): it runs a ÐMedia node that carries
    live calls. That is the one feature that needs open ports, for the calls' audio and video (UDP/TCP), and
    it's unpaid. Private calls are end-to-end encrypted: this computer forwards them but can't watch them.
Standard library only (Python 3.8+); uses the system `curl` for HTTPS.
"""
import argparse
import base64
import binascii
import hashlib
import html
import http.server
import json
import os
import platform
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

VERSION = "1.6.1"
HOME = os.path.expanduser(os.environ.get("DNODE_HOME", "~/.dnode"))
CONFIG = os.path.join(HOME, "config.json")
PATH_RE = re.compile(r"^/(output/[0-9a-f]{64}:\d{1,5}|inscription/[0-9a-f]{64}i\d{1,6}|content/[0-9a-f]{64}i\d{1,6}|api/v1/(?:drc20/(?:addresses|transfers)|dunes/addresses)/[1-9A-HJ-NP-Za-km-z]{25,40}\?limit=\d{1,4}(?:&cursor=[0-9a-f]{1,240})?|api/v1/address/[1-9A-HJ-NP-Za-km-z]{25,40}/(?:utxos|history)(?:\?limit=\d{1,4})?|api/v1/address-index|pushtx/[0-9a-f]{120,200000}|status|block/\d{1,9}|txchain/[0-9a-f]{64}|blockcount)$")
MAX_BODY = 4 * 1024 * 1024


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


def log(msg):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), msg, flush=True)


def load():
    try:
        with open(CONFIG) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save(cfg):
    os.makedirs(HOME, mode=0o700, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=HOME)
    with os.fdopen(fd, "w") as f:
        json.dump(cfg, f, indent=2)
    os.chmod(tmp, 0o600)
    os.replace(tmp, CONFIG)


# ---------- this node's own key ----------
KEYFILE = os.path.join(HOME, "node.key")
_clock = {"off": 0}


def node_seed(create=False):
    """The node's private seed. Made once, readable only by this user, and never replaced or printed."""
    try:
        st = os.lstat(KEYFILE)
        if not os.path.isfile(KEYFILE) or os.path.islink(KEYFILE) or st.st_uid != os.getuid() or st.st_mode & 0o077:
            sys.exit(f"{KEYFILE} must be a normal file only you can read (chmod 600).")
        with open(KEYFILE) as f:
            seed = bytes.fromhex(f.read().strip())
        if len(seed) != 32:
            raise ValueError
        return seed
    except FileNotFoundError:
        if not create:
            return None
    except ValueError:
        sys.exit(f"{KEYFILE} is damaged. Move it away and pair this node again.")
    os.makedirs(HOME, mode=0o700, exist_ok=True)
    seed = secrets.token_bytes(32)
    with os.fdopen(os.open(KEYFILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
        f.write(seed.hex() + "\n")
    return seed


def signed_headers(cfg, audience, path, body):
    """See store/dnode_auth.py for the format."""
    ts, nonce = str(int(time.time() + _clock["off"])), secrets.token_hex(16)
    msg = "\n".join(["Dnode-Signed-v1", audience, cfg["node"], path, ts, nonce, hashlib.sha256(body).hexdigest()]).encode()
    return [f"X-Dnode-Node: {cfg['node']}", f"X-Dnode-Ts: {ts}", f"X-Dnode-Nonce: {nonce}",
            "X-Dnode-Sig: " + base64.b64encode(ed_sign(node_seed(), msg)).decode()]


def call(cfg, base, path, body, timeout=40):
    """POST to a hub or the store: signed with this node's key, or with the older token if it was paired that way."""
    url, raw = base + path, json.dumps(body).encode()
    if not cfg.get("signed"):
        return curl(url, body, token=cfg.get("token"), timeout=timeout)
    st, j = curl(url, raw=raw, headers=signed_headers(cfg, base, re.sub(r"^https?://[^/]+", "", url), raw), timeout=timeout)
    if st == 401 and isinstance(j, dict) and isinstance(j.get("time"), int) and abs(j["time"] - time.time() - _clock["off"]) > 20:
        _clock["off"] = j["time"] - time.time()        # this computer's clock is off: use the server's and try once more
        st, j = curl(url, raw=raw, headers=signed_headers(cfg, base, re.sub(r"^https?://[^/]+", "", url), raw), timeout=timeout)
    return st, j


def safe_url(u):
    """Encrypted, or on this very computer. Nothing else is ever connected to."""
    try:
        p = urllib.parse.urlsplit(u if isinstance(u, str) else "")
        p.port                                                       # raises when it's nonsense
    except ValueError:
        return False
    if not p.hostname or p.username is not None or p.password is not None or re.search(r"[\s\\\x00-\x1f]", u):
        return False
    return p.scheme == "https" or (p.scheme == "http" and p.hostname in ("127.0.0.1", "localhost", "::1"))


def hub_ok(u, store):
    """A hub is always encrypted. One on this very computer counts only while testing, when the store is on it too:
    otherwise a store that was broken into could point nodes at programs running beside them."""
    return safe_url(u) and (u.lower().startswith("https:") or str(store).lower().startswith("http:"))


def curl(url, body=None, token=None, timeout=40, raw=None, headers=()):
    """POST JSON with the system curl (it uses the system's certificates). Returns (http_status, parsed_json_or_None)."""
    if not safe_url(url):
        log("refused an address that isn't encrypted (https)")
        return 0, None
    cmd = ["curl", "-sS", "--proto", "=https" if url.lower().startswith("https:") else "=http", "--max-time", str(timeout), "-X", "POST", "-H", "Content-Type: application/json",
           "-w", "\n%{http_code}", "--data-binary", "@-"]
    hdr = None
    for h in headers:
        cmd += ["-H", h]
    if token:                                   # header from a private file, so the token never shows in `ps`
        fd, hdr = tempfile.mkstemp(dir=HOME)
        with os.fdopen(fd, "w") as f:
            f.write(f"Authorization: Bearer {token}\n")
        cmd += ["-H", "@" + hdr]
    try:
        p = subprocess.run(cmd + [url], input=raw if raw is not None else json.dumps(body or {}).encode(), capture_output=True, timeout=timeout + 5)
    except subprocess.TimeoutExpired:
        return 0, None
    finally:
        if hdr:
            os.unlink(hdr)
    out = p.stdout.decode("utf-8", "replace")
    text, _, code = out.rpartition("\n")
    try:
        status = int(code)
    except ValueError:
        return 0, None
    try:
        return status, json.loads(text) if text.strip() else None
    except ValueError:
        return status, None


# --- onchain (identical in store/onchain.py and deploy/node/dnode.py; a test compares them) ---
import hashlib as _h

ASSET_MAX_CHUNKS = 200


def dsha(b):
    return _h.sha256(_h.sha256(b).digest()).digest()


def _varint(b, i):
    if i >= len(b):
        raise ValueError("cut short")
    n = b[i]
    if n < 253:
        return n, i + 1
    size = {253: 2, 254: 4, 255: 8}[n]
    if i + 1 + size > len(b):
        raise ValueError("cut short")
    return int.from_bytes(b[i + 1:i + 1 + size], "little"), i + 1 + size


def parse_tx(b, i=0, witness=False):
    """One transaction at offset i. Returns (inputs [(txid, vout, script)], number of outputs, end)."""
    start = i
    i += 4
    n, i = _varint(b, i)
    wit = False
    if n == 0 and witness:                       # only a merge-mined parent coinbase can look like this
        if b[i:i + 1] != b"\x01":
            raise ValueError("bad transaction")
        wit, (n, i) = True, _varint(b, i + 1)
    if not 0 < n <= 20000:
        raise ValueError("bad transaction")
    vin = []
    for _ in range(n):
        txid, vout = b[i:i + 32][::-1].hex(), int.from_bytes(b[i + 32:i + 36], "little")
        size, i = _varint(b, i + 36)
        vin.append((txid, vout, b[i:i + size]))
        i += size + 4
    outs, i = _varint(b, i)
    if not 0 < outs <= 20000:
        raise ValueError("bad transaction")
    for _ in range(outs):
        size, i = _varint(b, i + 8)
        i += size
    if wit:
        for _ in range(n):
            items, i = _varint(b, i)
            for _ in range(min(items, 20000)):
                size, i = _varint(b, i)
                i += size
    i += 4
    if i > len(b) or i - start < 60:
        raise ValueError("cut short")
    return vin, outs, i


def read_block(raw, want_hash):
    """The transaction ids of a raw block, after checking the header hashes to `want_hash` and commits to every one of
    them. Merge-mining data is skipped, not judged: proof of work is the Dogecoin node's job."""
    if len(raw) < 141 or dsha(raw[:80])[::-1].hex() != want_hash:
        raise ValueError("not that block")
    i = 80
    if int.from_bytes(raw[:4], "little") & 0x100:
        _, _, i = parse_tx(raw, i, witness=True)
        i += 32
        for _ in range(2):
            n, i = _varint(raw, i)
            i += 32 * n + 4
        i += 80
    n, i = _varint(raw, i)
    if not 0 < n <= 20000:
        raise ValueError("bad block")
    ids = []
    for _ in range(n):
        _, _, end = parse_tx(raw, i)
        ids.append(dsha(raw[i:end]))
        i = end
    if i != len(raw) or len(set(ids)) != len(ids):
        raise ValueError("bad block")
    level = ids
    while len(level) > 1:
        if len(level) % 2:
            level = level + [level[-1]]
        level = [dsha(level[k] + level[k + 1]) for k in range(0, len(level), 2)]
    if level[0] != raw[36:68]:
        raise ValueError("transactions don't match the header")
    return [t[::-1].hex() for t in ids]


def _pushes(s):
    out, i = [], 0
    while i < len(s):
        op, i = s[i], i + 1
        if op == 0:
            size = 0
        elif 0x51 <= op <= 0x60:
            out.append(bytes([op - 0x50]))
            continue
        elif op < 0x4c:
            size = op
        elif op in (0x4c, 0x4d):
            w = op - 0x4b
            size, i = int.from_bytes(s[i:i + w], "little"), i + w
        else:
            raise ValueError("not an inscription")
        if i + size > len(s):
            raise ValueError("not an inscription")
        out.append(s[i:i + size])
        i += size
    return out


def read_inscription(iid, get_raw, max_txs=420):
    """Rebuild one inscription from raw transactions. get_raw(txid) may be anyone: each answer is hashed.
    Returns (content type, bytes, [txids, first to last])."""
    m = re.fullmatch(r"([0-9a-f]{64})i0", str(iid))
    if not m:
        raise ValueError("not an inscription id")
    txid, parts, ids = m[1], [], []
    while True:
        raw = get_raw(txid)
        if not raw or dsha(raw)[::-1].hex() != txid:
            raise ValueError(f"transaction {txid[:12]} is missing or wrong")
        vin, _, end = parse_tx(raw)
        if end != len(raw):
            raise ValueError("bad transaction")
        items = _pushes(vin[0][2])[:-2]            # the last two are the signature and the lock script
        parts.insert(0, items)
        ids.insert(0, txid)
        if items and items[0] == b"ord":
            break
        if not items or len(ids) > max_txs:
            raise ValueError("not an inscription")
        txid = vin[0][0]
    flat = [p for piece in parts for p in piece]
    if len(flat) < 5 or len(flat) % 2 == 0:
        raise ValueError("not an inscription")
    count, body = int.from_bytes(flat[1], "little"), flat[3:]
    if count != len(body) // 2 or [int.from_bytes(x, "little") for x in body[::2]] != list(range(count - 1, -1, -1)):
        raise ValueError("parts are missing or out of order")
    return flat[2].decode("utf-8", "replace"), b"".join(body[1::2]), ids


def asset_root(hashes):
    """Merkle root over the parts' SHA-256 hashes (an odd one moves up unchanged)."""
    level = [bytes.fromhex(x) for x in hashes]
    while len(level) > 1:
        level = [_h.sha256(b"\x01" + level[k] + level[k + 1]).digest() if k + 1 < len(level) else level[k] for k in range(0, len(level), 2)]
    return level[0].hex()


def read_manifest(data):
    """Check an asset manifest (version 1) and return it. Raises ValueError with the reason."""
    if len(data) > 100_000:
        raise ValueError("manifest too big")
    m = json.loads(data)
    hx = lambda v: isinstance(v, str) and re.fullmatch(r"[0-9a-f]{64}", v)
    num = lambda v: isinstance(v, int) and not isinstance(v, bool) and v > 0
    if not isinstance(m, dict) or m.get("p") != "dnode" or m.get("op") != "asset" or m.get("v") != 1 or m.get("network") != "dogecoin":
        raise ValueError("not a Dnode asset manifest")
    chunks = m.get("chunks")
    if not isinstance(chunks, list) or not 0 < len(chunks) <= ASSET_MAX_CHUNKS or not num(m.get("size")) or not hx(m.get("sha256")):
        raise ValueError("bad manifest")
    for c in chunks:
        if not isinstance(c, dict) or not re.fullmatch(r"[0-9a-f]{64}i0", str(c.get("id"))) or not hx(c.get("sha256")) or not num(c.get("size")):
            raise ValueError("bad manifest")
    if len({c["id"] for c in chunks}) != len(chunks) or sum(c["size"] for c in chunks) != m["size"] or m.get("root") != asset_root([c["sha256"] for c in chunks]):
        raise ValueError("the manifest doesn't add up")
    if not all(isinstance(m.get(k, ""), str) and len(m.get(k, "")) <= 200 for k in ("name", "type", "mime")):
        raise ValueError("bad manifest")
    return m


def rebuild_asset(manifest_id, get_raw, progress=lambda done, total: None):
    """The whole file, from transactions alone: manifest, then every part in order, each checked, then the full hash.
    Returns (manifest, bytes)."""
    _, data, _ = read_inscription(manifest_id, get_raw)
    m = read_manifest(data)
    out = []
    for k, c in enumerate(m["chunks"]):
        _, part, _ = read_inscription(c["id"], get_raw)
        if len(part) != c["size"] or _h.sha256(part).hexdigest() != c["sha256"]:
            raise ValueError(f"part {k + 1} doesn't match its hash")
        out.append(part)
        progress(k + 1, len(m["chunks"]))
    whole = b"".join(out)
    if _h.sha256(whole).hexdigest() != m["sha256"]:
        raise ValueError("the file doesn't match its hash")
    return m, whole

def tx_chain(txid, rpc, most=420):
    """An inscription's raw transactions, last to first, read from a Dogecoin node (txindex=1). None if it has none."""
    out, size, height, t = [], 0, None, txid
    while len(out) <= most and size < 3_000_000:
        d = rpc("getrawtransaction", [t, 1])
        if not isinstance(d, dict) or not isinstance(d.get("hex"), str):
            return None
        if not out and d.get("blockhash"):
            b = rpc("getblockheader", [d["blockhash"]])
            height = b.get("height") if isinstance(b, dict) else None
        out.append(d["hex"])
        size += len(d["hex"])
        try:
            vin, _, _ = parse_tx(bytes.fromhex(d["hex"]))
            items = _pushes(vin[0][2])[:-2]
        except (ValueError, IndexError):
            break
        if not items or items[0] == b"ord":
            break
        t = vin[0][0]
    return {"txs": out, "height": height}
# --- end onchain ---


# --- app release (identical in dsocial/release/release.py and deploy/node/dnode.py; a test compares them) ---
RELEASE_MAX = 8 * 1024 * 1024
RELAY_RE = re.compile(r"wss://[a-z0-9.-]+(:\d{1,5})?/[A-Za-z0-9/_-]*|ws://127\.0\.0\.1:\d{1,5}/[A-Za-z0-9/_-]*")
SITE_RE = re.compile(r"https://[a-z0-9.-]+(:\d{1,5})?|http://127\.0\.0\.1:\d{1,5}")


def text_print(text):
    return hashlib.sha256(text.encode()).hexdigest()


_SP, _SN = 2 ** 256 - 2 ** 32 - 977, 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
_SG = (0x79BE667EF9DCBBAC55A06295CE870B07029BFCDB2DCE28D959F2815B16F81798, 0x483ADA7726A3C4655DA4FBFC0E1108A8FD17B448A68554199C47D08FFB10D4B8)


def _sec_add(a, b):
    if a is None or b is None:
        return a or b
    if a[0] == b[0]:
        if (a[1] + b[1]) % _SP == 0:
            return None
        m = 3 * a[0] * a[0] * pow(2 * a[1], _SP - 2, _SP) % _SP
    else:
        m = (b[1] - a[1]) * pow(b[0] - a[0], _SP - 2, _SP) % _SP
    x = (m * m - a[0] - b[0]) % _SP
    return x, (m * (a[0] - x) - a[1]) % _SP


def _sec_mul(k, p):
    q = None
    while k:
        if k & 1:
            q = _sec_add(q, p)
        p, k = _sec_add(p, p), k >> 1
    return q


def wallet_verify(pub, msg, sig):
    """A signed Dogecoin message (65 bytes), checked against a wallet's compressed public key."""
    if len(pub) != 33 or pub[0] not in (2, 3) or len(sig) != 65:
        return False
    x, r, s = int.from_bytes(pub[1:], "big"), int.from_bytes(sig[1:33], "big"), int.from_bytes(sig[33:], "big")
    y = pow(x * x * x + 7, (_SP + 1) // 4, _SP)
    if x >= _SP or (y * y - x * x * x - 7) % _SP or not 0 < r < _SN or not 0 < s < _SN:
        return False
    y = y if y & 1 == pub[0] & 1 else _SP - y
    n = len(msg)
    size = bytes([n]) if n < 253 else b"\xfd" + n.to_bytes(2, "little") if n < 65536 else b"\xfe" + n.to_bytes(4, "little")
    z = int.from_bytes(hashlib.sha256(hashlib.sha256(b"\x19Dogecoin Signed Message:\n" + size + msg).digest()).digest(), "big")
    w = pow(s, _SN - 2, _SN)
    at = _sec_add(_sec_mul(z * w % _SN, _SG), _sec_mul(r * w % _SN, (x, y)))
    return at is not None and at[0] % _SN == r


def good_sig(key, label, text, sig):
    """key: 64 characters for a key file's key, 66 for the release key ÐWallet makes."""
    return (ed_verify if len(key) == 64 else wallet_verify)(bytes.fromhex(key), f"{label}\n{text}".encode(), base64.b64decode(sig))


def signed_by(who, label, text, sigs):
    """Did enough of these signers sign this very text?"""
    return sum(k in sigs and good_sig(k, label, text, sigs[k]) for k in who["keys"]) >= who["need"]


def read_signers(text):
    """Who may sign: {"v":1,"n":1,"need":2,"keys":[...]}. n counts the changes."""
    d = json.loads(text)
    keys = d["keys"]
    if d["v"] != 1 or type(d["n"]) is not int or d["n"] < 1 or not 0 < len(keys) <= 10 or len(set(keys)) != len(keys) \
            or not all(re.fullmatch(r"[0-9a-f]{64}|0[23][0-9a-f]{64}", k) for k in keys) or type(d["need"]) is not int or not 1 <= d["need"] <= len(keys):
        raise ValueError("bad list of signers")
    return d


def version_tuple(v):
    if not re.fullmatch(r"\d{1,4}\.\d{1,4}\.\d{1,4}", v):
        raise ValueError("bad version")
    return tuple(int(x) for x in v.split("."))


def read_release(raw, root=None, pin=None, have=None):
    """Opens a release file only when the right people signed it. Raises ValueError with the reason.

    root: the fingerprint of the first list of signers, the one thing a person checks by hand. Used when there is no pin.
    pin: the text of the list believed until now. A newer list counts only when the one before it signed it, and it signed itself.
    have: {"version", "print"} of the release already in use. Nothing older is taken, nor another one with the same number.
    """
    try:
        if len(raw) > RELEASE_MAX:
            raise ValueError("the file is too big")
        box = json.loads(raw)
        now = read_signers(pin) if pin else None
        for s in box["signers"]:
            d = read_signers(s["text"])
            if now is None:
                if d["n"] != 1 or not root or text_print(s["text"]) != root:
                    raise ValueError("it comes from other signers than the ones you chose")
            elif d["n"] <= now["n"]:
                continue
            elif d["n"] != now["n"] + 1 or not signed_by(now, "DSOCIAL-SIGNERS:v1", s["text"], s["sigs"]):
                raise ValueError("the signers changed without the old ones agreeing")
            if not signed_by(d, "DSOCIAL-SIGNERS:v1", s["text"], s["sigs"]):
                raise ValueError("the signers haven't all shown that they hold their keys")
            pin, now = s["text"], d
        if now is None or not signed_by(now, "DSOCIAL-RELEASE:v1", box["release"], box["sigs"]):
            raise ValueError("it isn't signed by enough of the signers")
        m, mark = json.loads(box["release"]), text_print(box["release"])
        if m["v"] != 1 or m["app"] != "dsocial":
            raise ValueError("it isn't a release of this app")
        if have and version_tuple(m["version"]) < version_tuple(have["version"]):
            raise ValueError(f"it is older ({m['version']}) than the one you have ({have['version']})")
        if have and m["version"] == have["version"] and mark != have["print"]:
            raise ValueError(f"it is a different {m['version']} than the one you have")
        version_tuple(m["version"])
        files = {k: base64.b64decode(v, validate=True) for k, v in box["files"].items()}
        if {k: hashlib.sha256(v).hexdigest() for k, v in files.items()} != m["files"] or "index.html" not in files:
            raise ValueError("its files aren't the ones that were signed")
        c = m["config"]
        if not all(RELAY_RE.fullmatch(u) for u in c["relays"]) or not SITE_RE.fullmatch(c["og"]) or not SITE_RE.fullmatch(c["dw"]):
            raise ValueError("bad settings")
    except (KeyError, TypeError, AttributeError, RecursionError, UnicodeError, json.JSONDecodeError, binascii.Error) as e:
        raise ValueError("it isn't a release file, or it is damaged") from e
    return {"version": m["version"], "print": mark, "source": m["source"], "config": c, "files": files, "pin": pin}
# --- end app release ---


# ---------- pairing ----------
def cmd_pair(a):
    store = a.store.rstrip("/")
    if not safe_url(store):
        sys.exit("The store's address must start with https://")
    secret = secrets.token_urlsafe(32)
    seed, secret_hash = node_seed(create=True), hashlib.sha256(secret.encode()).hexdigest()
    pub = ed_public(seed)
    st, j = curl(store + "/network/api/pair", {"name": a.name or "Doge node", "os": sys.platform,
                                               "version": VERSION, "secret_hash": secret_hash, "public_key": pub.hex(),
                                               "proof": base64.b64encode(ed_sign(seed, f"Dnode-Enroll-v1\n{secret_hash}".encode())).decode()})
    if st != 200 or not j or not j.get("ok"):
        sys.exit("Couldn't start pairing: " + ((j or {}).get("error") or f"HTTP {st}"))
    print("\n  Approve this node with your Dogecoin address (ÐWallet):\n")
    print("     " + j["url"])
    fp = hashlib.sha256(pub).hexdigest()[:16].upper()
    print("\n  Code: " + j["code"] + "   (check it matches on the page)")
    print("  Node key: " + "-".join(fp[i:i + 4] for i in range(0, 16, 4)) + "   (it's in the message you sign)\n")
    print("  Waiting for approval… (Ctrl+C to stop; codes last an hour)")
    deadline = time.time() + int(j.get("expires_in") or 3600)
    while time.time() < deadline:
        time.sleep(4)
        st, c = curl(store + "/network/api/claim", {"code": j["code"], "secret": secret}, timeout=20)
        if st == 200 and c and c.get("ok") and not c.get("waiting"):
            if not hub_ok(c.get("hub"), store):
                sys.exit("Pairing stopped: the store named a hub that isn't encrypted (https). Nothing was saved.")
            cfg = load()
            cfg.update({"store": store, "hub": c["hub"], "node": c["node"], "token": c.get("token"), "owner": c["owner"], "signed": not c.get("token"),
                        "hubs": [h for h in c.get("hubs") or [c["hub"]] if hub_ok(h, store)], "directory_key": c.get("directory_key"),
                        "withdrawn": False})
            save(cfg)
            print(f"\n  Approved. Node {c['node']}; owner {c['owner']}.\n")
            return
        if st not in (200, 0, 429) or (c and not c.get("ok")):
            sys.exit("Pairing failed: " + ((c or {}).get("error") or f"HTTP {st}"))
    sys.exit("The code expired. Run pairing again.")


# ---------- local node and indexer ----------
_height = {"v": None, "t": 0}
_indexer = {"v": None, "t": 0}


def _conf_values(path):
    out = {}
    try:
        with open(path) as f:
            for line in f:
                line = line.split("#", 1)[0].strip()
                if "=" in line:
                    k, v = line.split("=", 1)
                    out[k.strip()] = v.strip()
    except OSError:
        pass
    return out


# Everything this program may ever ask your node. Dogecoin Core can't limit a login (it has no rpcwhitelist), so the limit is here:
# whatever a hub asks for, nothing else is sent. All of these only read.
READ_ONLY = frozenset({"getblockcount", "getblockchaininfo", "getblockhash", "getblockheader", "getblock", "getrawtransaction"})


def rpc(cfg, method, params=None):
    """Ask the local Dogecoin node (JSON-RPC on this machine only), using the credentials in its dogecoin.conf."""
    if method not in READ_ONLY:
        raise ValueError("refused: this program only reads from your node")
    conf = _conf_values(cfg.get("conf") or "")
    user, pw = conf.get("rpcuser"), conf.get("rpcpassword")
    if not (user and pw) and cfg.get("datadir"):
        try:
            with open(os.path.join(cfg["datadir"], ".cookie")) as f:
                user, pw = f.read().strip().split(":", 1)
        except (OSError, ValueError):
            return None
    port = conf.get("rpcport") or "22555"
    req = urllib.request.Request(f"http://127.0.0.1:{port}/", data=json.dumps({"id": 1, "method": method, "params": params or []}).encode(),
                                 headers={"Content-Type": "application/json",
                                          "Authorization": "Basic " + base64.b64encode(f"{user}:{pw}".encode()).decode()})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read()).get("result")
    except (urllib.error.URLError, OSError, ValueError):
        return None


def node_height(cfg):
    if time.time() - _height["t"] < 30:
        return _height["v"]
    v = rpc(cfg, "getblockcount")
    _height["v"] = v if isinstance(v, int) else None
    _height["t"] = time.time()
    return _height["v"]


def local_get(cfg, path, timeout=20):
    base = (cfg.get("indexer") or "http://127.0.0.1:8080").rstrip("/")
    req = urllib.request.Request(base + path, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:      # only ever this machine (see install.sh)
            body = r.read(MAX_BODY + 1)
            if len(body) > MAX_BODY:
                return 413, "", b""
            return r.status, r.headers.get("Content-Type", ""), body
    except urllib.error.HTTPError as e:
        return e.code, "", b""
    except (urllib.error.URLError, OSError, ValueError):
        return 503, "", b""


def _read_index_height(cfg):
    _indexer["kind"] = ""
    st, _, body = local_get(cfg, "/status", timeout=5)
    if st == 200:
        try:
            s = json.loads(body)
        except ValueError:
            s = None                            # older indexers have a plain-text status page
        if isinstance(s, dict) and s.get("unrecoverably_reorged") is True:
            return None                         # its data can't be trusted any more: it has to be rebuilt
        _indexer["kind"] = "dawg" if isinstance(s, dict) and s.get("service") == "dawg" else "ord"
    for path in ("/block-count", "/blockcount"):    # the name changed between indexer versions
        st, _, body = local_get(cfg, path, timeout=5)
        if st == 200 and body.strip().isdigit() and int(body) > 0:
            return int(body) - 1                # a count of blocks starting at block 0
    return None


def index_height(cfg):
    """The last block the local indexer has processed, or None if there's no working indexer."""
    if cfg.get("no_indexer"):
        return None
    if time.time() - _indexer["t"] > 30:
        _indexer["v"] = _read_index_height(cfg)
        _indexer["t"] = time.time()
    return _indexer["v"]


def from_node(cfg, path):
    """A raw block or an inscription's transactions, straight from the local Dogecoin node."""
    kind, _, arg = path[1:].partition("/")
    if kind == "block":
        h = rpc(cfg, "getblockhash", [int(arg)])
        raw = rpc(cfg, "getblock", [h, False]) if isinstance(h, str) else None
        return (200, "application/octet-stream", bytes.fromhex(raw)) if isinstance(raw, str) else (404, "", b"")
    d = tx_chain(arg, lambda m, p: rpc(cfg, m, p))
    return (200, "application/json", json.dumps(d).encode()) if d else (404, "", b"")


def send_tx(cfg, raw_hex):
    """Hand a signed transaction to the local Dogecoin node to pass on to the network, only when this computer's owner
    turned it on (`dnode.py set --send-tx yes`). It can't spend anything: it is already signed by its owner, and this
    node has no wallet. Returns (status, json)."""
    if not cfg.get("send_tx"):
        return 403, {"error": "this node doesn't send transactions"}
    try:
        bytes.fromhex(raw_hex)
    except ValueError:
        return 400, {"error": "not a transaction"}
    conf = _conf_values(cfg.get("conf") or "")
    user, pw = conf.get("rpcuser"), conf.get("rpcpassword")
    if not (user and pw) and cfg.get("datadir"):
        try:
            with open(os.path.join(cfg["datadir"], ".cookie")) as f:
                user, pw = f.read().strip().split(":", 1)
        except (OSError, ValueError):
            return 503, {"error": "can't reach the node"}
    port = conf.get("rpcport") or "22555"
    req = urllib.request.Request(f"http://127.0.0.1:{port}/", data=json.dumps({"id": 1, "method": "sendrawtransaction", "params": [raw_hex]}).encode(),
                                 headers={"Content-Type": "application/json", "Authorization": "Basic " + base64.b64encode(f"{user}:{pw}".encode()).decode()})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            txid = json.loads(r.read()).get("result")
    except urllib.error.HTTPError as e:
        try:
            msg = (json.loads(e.read(65536)).get("error") or {}).get("message") or "refused"
        except ValueError:
            msg = "refused"
        return 400, {"error": str(msg)[:300]}
    except (urllib.error.URLError, OSError, ValueError):
        return 503, {"error": "can't reach the node"}
    return (200, {"txid": txid}) if isinstance(txid, str) and len(txid) == 64 else (503, {"error": "odd answer"})


def answer(cfg, job):
    path = str(job.get("path") or "")
    if PATH_RE.match(path) and path.startswith("/pushtx/"):
        st, d = send_tx(cfg, path[len("/pushtx/"):])
        call(cfg, cfg["hub"], "/reply", {"id": job.get("id"), "status": st, "ctype": "application/json", "body": base64.b64encode(json.dumps(d).encode()).decode()}, timeout=60)
        return
    if PATH_RE.match(path) and path.startswith(("/block/", "/txchain/")):
        try:
            st, ct, body = from_node(cfg, path)
        except ValueError:
            st, ct, body = 500, "", b""
    elif not PATH_RE.match(path) or cfg.get("no_indexer"):
        st, ct, body = 400, "", b""
    else:
        st, ct, body = local_get(cfg, path)
    call(cfg, cfg["hub"], "/reply", {"id": job.get("id"), "status": st, "ctype": ct, "body": base64.b64encode(body).decode()}, timeout=60)


# ---------- what this computer has, and what its owner shares ----------
def _out(*cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def hardware():
    mac = sys.platform == "darwin"
    ram = 0
    try:
        ram = int(_out("sysctl", "-n", "hw.memsize") or 0) if mac else os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    except (ValueError, OSError):
        pass
    try:
        s = os.statvfs(HOME)
        free = s.f_bavail * s.f_frsize
    except OSError:
        free = 0
    gpus = [g.strip()[:80] for g in _out("nvidia-smi", "--query-gpu=name", "--format=csv,noheader").splitlines() if g.strip()][:16]
    return {"os": platform.system(), "arch": platform.machine(), "cpu": os.cpu_count() or 0, "ram_mb": ram // 1048576,
            "disk_free_gb": free // 10**9, "gpus": gpus, "power": power()}


def power():
    """{'on_ac': bool or None, 'battery': percent or None}. None = this computer doesn't say (usually no battery)."""
    if sys.platform == "darwin":
        t = _out("pmset", "-g", "batt")
        m = re.search(r"(\d+)%", t)
        return {"on_ac": "AC Power" in t if t else None, "battery": int(m[1]) if m else None}
    base, out = "/sys/class/power_supply", {"on_ac": None, "battery": None}
    try:
        for d in os.listdir(base):
            rd = lambda f: open(os.path.join(base, d, f)).read().strip()
            kind = rd("type")
            if kind == "Mains":
                out["on_ac"] = bool(out["on_ac"]) or rd("online") == "1"
            elif kind == "Battery":
                out["battery"] = int(rd("capacity"))
    except (OSError, ValueError):
        pass
    return out


def may_work(cfg, at=None, pw=None):
    """Is this computer allowed to do contributed work right now? Its owner's rules decide, here, not on a server."""
    o = cfg.get("share") or {}
    if cfg.get("paused") or cfg.get("withdrawn") or not o.get("cpu"):
        return False
    if o.get("hours"):
        a, b = o["hours"]
        h = (at or time.localtime()).tm_hour
        if not (a <= h < b if a < b else h >= a or h < b):
            return False
    pw = pw or power()
    if pw["battery"] is not None and pw["on_ac"] is not True:
        return bool(o.get("on_battery")) and pw["battery"] >= int(o.get("min_battery", 50))
    return True


# ---------- jobs, in a sandbox ----------
IMAGE_RE = re.compile(r"^(?:[a-z0-9][a-z0-9._/:-]{0,200}@)?sha256:[0-9a-f]{64}$")
MAX_IO = 2_000_000
OUR_IMAGES = "ghcr.io/bossbuilders/"             # programs are only ever downloaded from here, whatever the store asks for


def docker_ok():
    return bool(_out("docker", "version", "--format", "{{.Server.Version}}"))


def own_kernel():
    """True when Docker can run programs with gVisor (runsc), which keeps them away from this computer's kernel."""
    return "runsc" in _out("docker", "info", "--format", "{{range $k, $v := .Runtimes}}{{$k}} {{end}}").split()


def sandbox_command(run, name, gvisor=False):
    """The program gets its input and a small scratch space, and nothing else: no network, none of this computer's
    files, no privileges, not root, a read-only system, and hard limits on processor, memory and processes."""
    n = lambda k, lo, hi: min(max(int(run[k]), lo), hi)
    if not IMAGE_RE.match(str(run["image"])) or not isinstance(run["command"], list) or not all(isinstance(c, str) for c in run["command"]):
        raise ValueError("refused: the program isn't named by its digest")
    ram = n("ram_mb", 16, 1_048_576)
    cmd = ["docker", "run", "--rm", "-i", "--name", name, "--network", "none", "--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
           "--user", "65534:65534", "--pids-limit", "128", "--memory", f"{ram}m", "--memory-swap", f"{ram}m", "--cpus", str(n("cpu", 1, 64)), "--ulimit", "nofile=256:256",
           "--ulimit", "core=0", "--ipc", "none", "--log-driver", "none", "--tmpfs", "/tmp:rw,noexec,nosuid,nodev,mode=1777,size=64m", "--workdir", "/tmp", "--hostname", "dnode", "--pull", "never"]
    if gvisor:
        cmd += ["--runtime", "runsc"]
    if int(run.get("gpu") or 0):
        cmd += ["--gpus", str(n("gpu", 1, 8))]
    return cmd + ["--entrypoint", run["command"][0], run["image"]] + run["command"][1:] if run["command"] else cmd + [run["image"]]


def run_job(run, data, keep_going=lambda: True, shared_kernel=False):
    """Returns (status, output, seconds, detail). Stops when time is up, output is too big, or the owner says so."""
    name, t0 = "dnode-" + secrets.token_hex(6), time.time()
    try:
        gvisor = own_kernel()
        if not gvisor and not shared_kernel:
            return "stopped", b"", 0, "this computer's owner hasn't allowed programs that share its kernel"
        cmd = sandbox_command(run, name, gvisor)
    except (ValueError, KeyError, TypeError) as e:
        return "failed", b"", 0, str(e)
    if not _out("docker", "image", "inspect", "--format", "ok", run["image"]):
        if "@" not in run["image"]:
            return "stopped", b"", 0, "the program isn't on this computer"
        if not run["image"].startswith(OUR_IMAGES):
            return "stopped", b"", 0, f"programs are only downloaded from {OUR_IMAGES}"
        if subprocess.run(["docker", "pull", "-q", run["image"]], capture_output=True, timeout=3600).returncode:
            return "stopped", b"", 0, "the program couldn't be downloaded"
    out, why = bytearray(), []
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    def feed():
        try:
            p.stdin.write(data)
            p.stdin.close()
        except OSError:
            pass

    def read():
        while True:
            b = p.stdout.read1(65536)
            if not b:
                return
            if len(out) <= MAX_IO:
                out.extend(b)
                if len(out) > MAX_IO:
                    why.append("too much output")
            # keep reading (and dropping) the rest: a full pipe would jam Docker, and the program couldn't be stopped
    threads = [threading.Thread(target=f, daemon=True) for f in (feed, read)]
    [t.start() for t in threads]
    limit, asked = min(max(int(run["seconds"]), 1), 86400), time.time()
    status = None
    while p.poll() is None:
        time.sleep(0.2)
        if why:
            status = "failed"
        elif time.time() - t0 > limit:
            status = "failed"
            why.append("ran out of time")
        elif time.time() - asked > 10:
            asked = time.time()
            if not keep_going():
                status = "stopped"
                why.append("stopped")
        if status:
            for cmd in (["docker", "kill", name], ["docker", "rm", "-f", name]):
                try:
                    subprocess.run(cmd, capture_output=True, timeout=20)
                except subprocess.TimeoutExpired:
                    log(f"job: Docker is slow to stop {name}")
            p.kill()
            break
    p.wait()
    threads[1].join(10)
    if not status:
        status = "done" if p.returncode == 0 and not why else "failed"
        why.append("" if status == "done" else f"exit code {p.returncode}")
    return status, bytes(out) if status == "done" else b"", int(time.time() - t0), why[0]


def work(cfg):
    """Ask for one job, run it, send the answer. Returns True if there was one."""
    st, j = call(cfg, cfg["store"], "/network/api/v1/jobs/lease", {})
    job = (j or {}).get("job") if st == 200 else None
    if not job:
        return False
    data = base64.b64decode(job["input"])
    if hashlib.sha256(data).hexdigest() != job["input_sha256"]:
        return False
    o, r = cfg.get("share") or {}, job["runner"]          # the owner's limits hold here, whatever the store sent
    if (r["name"] not in o.get("kinds", []) and "all" not in o.get("kinds", [])) or r["cpu"] > o.get("cpu", 0) or r["ram_mb"] > o.get("ram_mb", 0) or r.get("gpu", 0) > o.get("gpu", 0):
        call(cfg, cfg["store"], "/network/api/v1/jobs/result", {"lease": job["lease"], "status": "stopped", "detail": "over this computer's limits"})
        return False
    log(f"job: {r['name']}")

    def keep_going():
        if not may_work(load()):
            return False
        s, r = call(cfg, cfg["store"], "/network/api/v1/jobs/progress", {"lease": job["lease"], "percent": 0}, timeout=15)
        return not (s == 200 and r.get("go_on") is False)
    status, out, secs, why = run_job(job["runner"], data, keep_going, bool((load().get("share") or {}).get("shared_kernel")))
    body = {"lease": job["lease"], "status": status, "output": base64.b64encode(out).decode(), "seconds": secs, "detail": why}
    for wait in (0, 5, 20, 60):                            # a short outage shouldn't waste finished work
        time.sleep(wait)
        s, r = call(cfg, cfg["store"], "/network/api/v1/jobs/result", body, timeout=60)
        if s in (200, 400):
            break
    log(f"job: {status}{' (' + why + ')' if why else ''} in {secs}s")
    return True


def job_loop():
    checked, ok = 0, False
    while True:
        time.sleep(15)
        try:
            cfg = load()
            if not cfg.get("signed") or not (cfg.get("share") or {}).get("kinds") or not may_work(cfg):
                continue
            if time.time() - checked > 600:
                checked, ok = time.time(), docker_ok()
                if not ok:
                    log("jobs need Docker running on this computer")
            while ok and may_work(load()) and work(cfg):
                pass
        except Exception as e:                             # a job must never take the agent down
            log(f"job loop: {e.__class__.__name__}: {e}")


def send_offer(cfg):
    if not cfg.get("signed"):
        return False
    o = cfg.get("share") or {}
    st, j = call(cfg, cfg["store"], "/network/api/v1/offer", {"hardware": hardware() if o else {}, "offer": {
        "cpu": o.get("cpu", 0), "ram_mb": o.get("ram_mb", 0), "storage_gb": o.get("storage_gb", 0), "gpu": o.get("gpu", 0),
        "bandwidth_gb_day": o.get("bandwidth_gb_day", 0), "kinds": o.get("kinds", []), "media": bool(o.get("media"))}})
    return st == 200


def refresh_hubs(cfg):
    """Learn about new hubs from the signed directory. An unsigned or wrongly signed one is ignored."""
    if not safe_url(cfg.get("store")):
        return False
    try:
        with urllib.request.urlopen(cfg["store"] + "/network/api/v1/directory", timeout=15) as r:
            d = json.loads(r.read(4 * 1024 * 1024))
        key, text = bytes.fromhex(cfg.get("directory_key") or ""), d["directory"]
        if not ed_verify(key, b"Dnode-Directory-v1\n" + text.encode(), bytes.fromhex(d["signature"] or "")):
            return False
        body = json.loads(text)
        if time.time() + _clock["off"] - body["at"] > 86400:
            return False
        hubs = [h for h in body["hubs"] if hub_ok(h, cfg["store"])][:10]
    except (OSError, ValueError, KeyError, TypeError):
        return False
    if hubs and hubs != cfg.get("hubs"):
        fresh = load()
        fresh["hubs"] = cfg["hubs"] = hubs
        save(fresh)
    return bool(hubs)


# ---------- media role: a ÐMedia node beside the agent ----------
ID_OK = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def media_env(cfg):
    """The ÐMedia node's settings. It signs in to the anchor with this Ðnode's own key file, so no new key is made."""
    m = cfg.get("media") or {}
    env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "TMPDIR") if k in os.environ}      # nothing else from this computer's settings
    env.update({"DMEDIA_ENV": "production", "DMEDIA_MODE": "node", "DMEDIA_NODE_ID": cfg["node"], "DMEDIA_NODE_PRIVATE_KEY_FILE": KEYFILE,
                "DMEDIA_ANCHOR_URL": m["anchor"], "DMEDIA_ANCHOR_PUBLIC_KEY": m["anchor_key"], "DMEDIA_HOST": "127.0.0.1",
                "DMEDIA_RTC_LISTEN_IP": "0.0.0.0", "DMEDIA_RTC_ANNOUNCED_ADDRESS": m["public_ip"],
                "DMEDIA_RTC_PORT_BASE": str(m.get("port_base", 40000)), "DMEDIA_WORKERS": str(m.get("workers", 2)),
                "DMEDIA_REGION": m.get("region") or "home", "DMEDIA_SERVE_DEMO": "0"})
    if m.get("turn_urls") and m.get("turn_secret_file"):
        with open(m["turn_secret_file"]) as f:
            env.update({"DMEDIA_TURN_URLS": m["turn_urls"], "DMEDIA_TURN_SECRET": f.read().strip()})
    return env


def media_wanted(cfg):
    return bool((cfg.get("share") or {}).get("media") and cfg.get("media") and cfg.get("signed")
                and not cfg.get("paused") and not cfg.get("withdrawn"))


class MediaRole:
    """Starts the ÐMedia node when the owner has turned the role on, restarts it if it stops, and stops it on pause or withdraw."""

    def __init__(self, popen=subprocess.Popen):
        self.popen, self.proc, self.started, self.wait = popen, None, 0, 5

    def tick(self, cfg):
        want = media_wanted(cfg)
        if self.proc and self.proc.poll() is not None:
            log(f"ÐMedia node stopped (exit {self.proc.returncode}); restarting in {self.wait}s")
            self.proc, self.started = None, time.time() + self.wait
            self.wait = min(self.wait * 2, 300)
        if not want and self.proc:
            self.stop()
        elif want and not self.proc and time.time() >= self.started:
            entry = os.path.join(cfg["media"]["dmedia"], "server", "src", "index.js")
            try:
                self.proc = self.popen(["node", entry], env=media_env(cfg), cwd=cfg["media"]["dmedia"])
                log(f"ÐMedia node started for {cfg['media']['anchor']}")
                self.started = time.time()
            except (OSError, KeyError) as e:
                log(f"couldn't start the ÐMedia node: {e}")
                self.started = time.time() + 300
        if self.proc and time.time() - self.started > 600:
            self.wait = 5                                     # ran fine for a while: next restart is quick again

    def stop(self):
        if self.proc:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
            log("ÐMedia node stopped")
        self.proc = None


def media_loop(role):
    while True:
        try:
            role.tick(load())
        except Exception as e:                             # the media role must never take the agent down
            log(f"media role: {e.__class__.__name__}: {e}")
        time.sleep(5)


# ---------- relay role: an ÐSocial relay beside the agent ----------
def relay_wanted(cfg):
    return bool((cfg.get("share") or {}).get("relay") and cfg.get("relay") and not cfg.get("paused") and not cfg.get("withdrawn"))


def relay_command(cfg):
    """The relay keeps its own key in its own folder. It gets neither this node's key nor anything about a wallet."""
    r, o = cfg["relay"], cfg.get("share") or {}
    cmd = ["node", "--no-warnings=ExperimentalWarning", os.path.join(r["code"], "dsocial", "relay", "main.mjs"), "run", "--data", os.path.join(HOME, "relay"),
           "--port", str(r["port"]), "--copy", r["copy"], "--storage", str(o.get("storage_gb") or 5), "--traffic", str(o.get("bandwidth_gb_day") or 20)]
    for p in r["peers"]:
        cmd += ["--peer", p]
    return cmd + (["--url", r["url"], "--proxy"] if r.get("url") else [])


class RelayRole:
    """Starts the relay when the owner has turned the role on, and again after a stop or a changed setting. Stops it on pause or withdraw."""

    def __init__(self, popen=subprocess.Popen):
        self.popen, self.proc, self.cmd, self.at, self.wait = popen, None, None, 0, 5

    def tick(self, cfg):
        cmd = relay_command(cfg) if relay_wanted(cfg) else None
        if self.proc and self.proc.poll() is not None:
            log(f"ÐSocial relay stopped (exit {self.proc.returncode}); restarting in {self.wait}s")
            self.proc, self.at, self.wait = None, time.time() + self.wait, min(self.wait * 2, 300)
        if self.proc and cmd != self.cmd:
            self.stop()
            self.at = 0
        if cmd and not self.proc and time.time() >= self.at:
            try:
                env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "TMPDIR") if k in os.environ}
                self.proc, self.cmd, self.at = self.popen(cmd, env=env, cwd=cfg["relay"]["code"]), cmd, time.time()
                log("ÐSocial relay started")
            except OSError as e:
                log(f"couldn't start the ÐSocial relay: {e}")
                self.at = time.time() + 300
        if self.proc and time.time() - self.at > 600:
            self.wait = 5

    def stop(self):
        if self.proc:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
            log("ÐSocial relay stopped")
        self.proc = None


def relay_loop(role):
    while True:
        try:
            role.tick(load())
        except Exception as e:                             # like the media role, it must never take the agent down
            log(f"relay role: {e.__class__.__name__}: {e}")
        time.sleep(5)


def cmd_relay(a):
    """Set up the relay role. It still only runs after `share --relay yes`."""
    cfg = load()
    if a.off:
        cfg.pop("relay", None)
        save(cfg)
        print(f"Relay role removed. What it kept is still in {os.path.join(HOME, 'relay')}; delete that folder if you don't want it.")
        return
    if not a.code or not os.path.isfile(os.path.join(a.code, "dsocial", "relay", "main.mjs")):
        sys.exit(f"--code is a folder with the code from https://github.com/{GITHUB} (dsocial/relay/main.mjs is missing).")
    try:
        ver = tuple(int(x) for x in subprocess.run(["node", "--version"], capture_output=True, text=True, timeout=20).stdout.strip().lstrip("v").split(".")[:2])
    except (OSError, ValueError, subprocess.SubprocessError):
        ver = ()
    if ver < (22, 13):
        sys.exit("The relay needs Node.js 22.13 or newer.")
    address = re.compile(r"wss://[A-Za-z0-9.-]+(:\d{1,5})?/[A-Za-z0-9/_-]*")
    for u in [a.url] * bool(a.url) + (a.peer or []):
        if not address.fullmatch(u):
            sys.exit(f"{u} isn't a relay address. They look like wss://relay.example/dsocial")
    if not a.url and not a.peer:
        sys.exit("Give --peer for a home node (the relays it copies from and feeds), or --url for a public relay.")
    if not 1024 <= a.port <= 65535:
        sys.exit("--port must be 1024 to 65535.")
    if not re.fullmatch(r"all|records|ds1[0-9a-f]{40}(,ds1[0-9a-f]{40})*", a.copy):
        sys.exit("--copy takes all, records, or identity IDs separated by commas.")
    if not a.accept_risks:
        sys.exit("Before you set this up, know that:\n"
                 "  - this computer will keep and pass on what other people post. You can refuse or remove anything on your own relay;\n"
                 "  - it also keeps private messages for people. They are encrypted and you can't read them, but you can see when\n"
                 "    a mailbox gets something and how large it is;\n"
                 + ("  - a public relay needs your own domain and certificate, and sees its visitors' internet addresses;\n" if a.url else
                    "  - nothing is opened on your router: it only connects outward. The relays it uses see your internet address;\n")
                 + "  - it runs as your user. It never asks for a wallet key and doesn't get this node's key.\n"
                 "If that's all right, run this again with --accept-risks.")
    cfg["relay"] = {"code": os.path.abspath(a.code), "url": a.url or "", "peers": a.peer or [], "port": a.port, "copy": a.copy}
    save(cfg)
    print("Relay role set up." + (f" Point {a.url} at 127.0.0.1:{a.port} (see dsocial/relay/README.md)." if a.url else ""))
    if not (cfg.get("share") or {}).get("relay"):
        print("It starts once you turn it on: dnode.py share --relay yes")


# ---------- app role: a signed copy of the ÐSocial app, opened from this computer ----------
APP_FILE = os.path.join(HOME, "dsocial-app.json")
APP_PORT = 5091                       # fixed: both wallets answer the ÐSocial copy at this address only, and the browser keeps its keys by address
APP_AT = f"http://127.0.0.1:{APP_PORT}"
APP_ROOT = ""                         # the fingerprint of the first list of signers. Empty until the signing keys have been made
APP_TYPES = {"html": "text/html; charset=utf-8", "css": "text/css", "mjs": "text/javascript", "js": "text/javascript", "woff": "font/woff", "wasm": "application/wasm"}


def app_open(cfg, raw=None):
    """The release in use, or a new one (raw), checked against the signers this computer believes. Raises ValueError."""
    p = cfg["app"]
    if raw is None:
        try:
            with open(APP_FILE, "rb") as f:
                raw = f.read(RELEASE_MAX + 1)
        except OSError as e:
            raise ValueError("there is no release here yet") from e
    return read_release(raw, root=p["root"], pin=p.get("pin"), have=p.get("have"))


def app_take(raw):
    """Puts a newer genuine release in place. Returns it, or None when it's the one already here. Raises ValueError, and then nothing changed."""
    cfg = load()
    r = app_open(cfg, raw)
    if cfg["app"].get("have") == {"version": r["version"], "print": r["print"]} and cfg["app"].get("pin") == r["pin"] and os.path.exists(APP_FILE):
        return None
    fd, tmp = tempfile.mkstemp(dir=HOME)
    with os.fdopen(fd, "wb") as f:
        f.write(raw)
    os.replace(tmp, APP_FILE)
    cfg["app"].update(pin=r["pin"], have={"version": r["version"], "print": r["print"]})
    save(cfg)
    return r


def app_fetch(cfg):
    """Looks for a newer release in the store and on GitHub. Where it comes from doesn't matter: only the signatures do.
    Returns (the new release or None, what was wrong with each place)."""
    new, wrong = None, []
    store = (cfg.get("store") or "https://dogecoin.store").rstrip("/")
    for name, url in (("the store", store + "/network/dsocial-app.json"), ("GitHub", f"https://raw.githubusercontent.com/{GITHUB}/main/dsocial/release/dsocial-app.json")):
        raw = download(url, RELEASE_MAX)
        try:
            new = (app_take(raw) if raw else wrong.append(f"{name} has no release, or can't be reached")) or new
        except ValueError as e:
            if "it is older" not in str(e):              # the store is often one release behind GitHub
                wrong.append(f"REFUSED the release from {name}: {e}")
    return new, wrong


def app_relays(cfg, r):
    return cfg["app"].get("relays") or r["config"]["relays"]


def app_answer(cfg, r, host, path):
    """(status, headers, body) for one request. Everything comes from the release in memory."""
    if host != f"127.0.0.1:{APP_PORT}":                   # another website's name pointed at this computer, or "localhost"
        return (302, {"Location": APP_AT + "/"}, b"") if host == f"localhost:{APP_PORT}" else (421, {}, b"")
    name, relays = path.split("?")[0].lstrip("/") or "index.html", app_relays(cfg, r)
    if name not in r["files"]:
        return 404, {}, b""
    body = r["files"][name]
    if name == "index.html":
        config = {"site": "your ÐNode", "relays": relays, "og": r["config"]["og"], "dw": r["config"]["dw"]}
        mark = r["print"][:16].upper()
        for k, v in (("version", r["version"]), ("print", " ".join(mark[i:i + 4] for i in range(0, 16, 4))), ("config", json.dumps(config))):
            body = body.replace(b"{{%s}}" % k.encode(), html.escape(v).encode())
    at = " ".join(re.match(r"wss?://[^/]+", u)[0] for u in relays) or "'none'"
    return 200, {"Content-Type": APP_TYPES.get(name.rsplit(".", 1)[-1], "application/octet-stream"), "Cache-Control": "no-store",
                 "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; "
                 f"connect-src {at}; form-action 'none'; frame-ancestors 'none'; base-uri 'none'",
                 "Cross-Origin-Opener-Policy": "same-origin-allow-popups"}, body


class AppRole:
    """Serves the signed app to this computer's own browser. Nothing else can reach it: it listens on 127.0.0.1."""

    def __init__(self):
        self.server, self.seen, self.cfg, self.release, self.asked, self.said = None, None, None, None, time.time(), None

    def tick(self, cfg):
        p = cfg.get("app")
        if not p or cfg.get("withdrawn"):
            return self.stop()
        if p.get("auto", True) and time.time() - self.asked > 86400:
            self.asked = time.time()
            new, wrong = app_fetch(cfg)
            for w in wrong:
                log(f"ÐSocial app: {w}")
            if new:
                log(f"ÐSocial app: now {new['version']}, signed by the signers you chose")
            cfg = load()
            p = cfg.get("app")
            if not p:
                return self.stop()
        self.cfg = cfg
        try:
            seen = (os.stat(APP_FILE).st_mtime_ns, json.dumps(p, sort_keys=True))
        except OSError:
            seen = None
        if seen != self.seen or not self.release:
            try:
                self.release, self.seen = app_open(cfg), seen
            except ValueError as e:                       # changed on disk by something else: better no app than that one
                self.stop()
                if self.said != str(e):
                    self.said = str(e)
                    log(f"ÐSocial app not opened: {e}. Run: dnode.py app --update")
                return
        if not self.server:
            self.start()

    def start(self):
        role = self

        class Answer(http.server.BaseHTTPRequestHandler):
            timeout = 20

            def do_GET(self):
                r = role.release
                status, headers, body = app_answer(role.cfg, r, self.headers.get("Host", ""), self.path) if r else (503, {}, b"")
                self.send_response(status)
                for k, v in {**headers, "Content-Length": str(len(body)), "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
                             "Cross-Origin-Resource-Policy": "same-origin"}.items():
                    self.send_header(k, v)
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)
            do_HEAD = do_GET

            def log_message(self, *a):
                pass
        try:
            self.server = http.server.ThreadingHTTPServer(("127.0.0.1", APP_PORT), Answer)
        except OSError as e:
            if self.said != str(e):
                self.said = str(e)
                log(f"ÐSocial app: another program uses port {APP_PORT} on this computer ({e})")
            return
        self.server.daemon_threads, self.said = True, None
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        log(f"ÐSocial app {self.release['version']} is open at {APP_AT}")

    def stop(self):
        self.release = self.seen = None
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.server = None
            log("ÐSocial app closed")


def app_loop(role):
    while True:
        try:
            role.tick(load())
        except Exception as e:                             # like the other roles, it must never take the agent down
            log(f"app role: {e.__class__.__name__}: {e}")
        time.sleep(5)


def cmd_app(a):
    """Open ÐSocial from this computer, with code that only the signers can change."""
    cfg = load()
    if a.off:
        cfg.pop("app", None)
        save(cfg)
        if os.path.exists(APP_FILE):
            os.unlink(APP_FILE)
        print("ÐSocial is no longer opened from this computer, and the signers are forgotten. What the app kept is in your browser: sign out there to erase it.")
        return
    for u in a.relay or []:
        if not RELAY_RE.fullmatch(u):
            sys.exit(f"{u} isn't a relay address. They look like wss://relay.example/dsocial")
    root = re.sub(r"[\s-]", "", a.signers or "").lower()
    if a.signers and not re.fullmatch(r"[0-9a-f]{64}", root):
        sys.exit("--signers is the 64-character fingerprint of who signs the app.")
    if a.on or cfg.get("app"):
        p = cfg.setdefault("app", {"root": root or APP_ROOT})
        if not p["root"]:
            sys.exit("Nobody signs the app yet, so there is nothing to open. Once the signers are announced, update this program or give --signers.")
        if root and root != p["root"]:
            sys.exit("This computer already trusts other signers. Nothing was changed.\nA genuine change of signers arrives by itself, signed by the old ones."
                     " To start over with new ones anyway: dnode.py app --off, then --on.")
        if a.relay:
            p["relays"] = a.relay
        if a.auto:
            p["auto"] = a.auto == "yes"
        before = load().get("app")
        save(cfg)
        new, wrong = None, []
        if a.file:
            try:
                with open(a.file, "rb") as f:
                    new = app_take(f.read(RELEASE_MAX + 1))
            except (OSError, ValueError) as e:
                wrong = [f"REFUSED {a.file}: {e}"]
        elif a.update or a.on:
            new, wrong = app_fetch(cfg)
        for w in wrong:
            print(w)
        cfg = load()
        try:
            r = app_open(cfg)
        except ValueError as e:
            if not before:                                 # nothing was ever opened: leave no half-made choice behind
                cfg.pop("app", None)
                save(cfg)
            sys.exit(f"ÐSocial can't be opened from this computer: {e}.")
        print(("Installed" if new else "In use") + f": ÐSocial {r['version']}, signed.\n  Fingerprint: {r['print'][:16].upper()}   (the page shows it too)\n  Signers:     {cfg['app']['root'].upper()}"
              f"\n  Open it at {APP_AT} on this computer, while this program runs.")
        if len(app_relays(cfg, r)) < 2:
            print("It needs at least two relays to send anything. Add them: dnode.py app --relay wss://… --relay wss://…")
        if wrong and (a.file or any(w.startswith("REFUSED") for w in wrong)):
            sys.exit(1)
        return
    sys.exit("Turn it on first: dnode.py app --on")


def cmd_media(a):
    """Set up the media role. It still only runs after `share --media yes`, and only trusted nodes are given calls."""
    cfg = load()
    if a.off:
        cfg.pop("media", None)
        save(cfg)
        print("Media role removed.")
        return
    if not a.dmedia:
        sys.exit("--dmedia is the folder with the ÐMedia code.")
    if not a.accept_risks:
        sys.exit("Before you set this up, know that:\n"
                 "  - you have to open ports on your router, so people on the internet can reach this computer;\n"
                 "  - it runs the ÐMedia program, whose code isn't public, as your user: it could read your files;\n"
                 "  - it gets this node's key, to sign in with. It never gets a wallet key;\n"
                 "  - callers see your home's internet address.\n"
                 "Use a computer without a wallet or personal files on it. If that's all right, run this again with --accept-risks.")
    if not a.anchor.startswith("wss://") or not re.fullmatch(r"[A-Za-z0-9_-]{43}|[0-9a-f]{64}", a.anchor_key or ""):
        sys.exit("--anchor must be a wss:// address and --anchor-key the anchor's public key.")
    if not os.path.isfile(os.path.join(a.dmedia, "server", "src", "index.js")):
        sys.exit(f"{a.dmedia} doesn't look like a ÐMedia folder (server/src/index.js is missing).")
    if not re.fullmatch(r"[0-9a-fA-F:.]{2,45}", a.public_ip or ""):
        sys.exit("--public-ip is the address other people reach this computer at.")
    if not (1024 <= a.port_base <= 65000) or not (1 <= a.workers <= 16):
        sys.exit("--port-base must be 1024 to 65000 and --workers 1 to 16.")
    cfg["media"] = {"dmedia": os.path.abspath(a.dmedia), "anchor": a.anchor, "anchor_key": a.anchor_key, "public_ip": a.public_ip,
                    "port_base": a.port_base, "workers": a.workers, "region": (a.region or "")[:32]}
    if a.turn_urls:
        if not a.turn_secret_file or not os.path.isfile(a.turn_secret_file):
            sys.exit("--turn-urls needs --turn-secret-file (the same secret as your coturn's static-auth-secret).")
        cfg["media"].update(turn_urls=a.turn_urls, turn_secret_file=os.path.abspath(a.turn_secret_file))
    save(cfg)
    ports = f"{a.port_base}-{a.port_base + a.workers - 1}"
    print(f"Media role set up. Open (forward) UDP and TCP ports {ports} to this computer for the calls' audio and video.")
    if not (cfg.get("share") or {}).get("media"):
        print("It starts once you turn it on: dnode.py share --media yes")


def cmd_run(a):
    cfg = load()
    if not cfg.get("token") and not cfg.get("signed"):
        sys.exit("Not paired yet. Run: dnode.py pair --store https://dogecoin.store")
    log(f"Ðnode {cfg['node']} v{VERSION} connecting to {cfg['hub']}")
    pool = ThreadPoolExecutor(max_workers=4)
    threading.Thread(target=job_loop, daemon=True).start()
    threading.Thread(target=media_loop, args=(MediaRole(),), daemon=True).start()
    threading.Thread(target=relay_loop, args=(RelayRole(),), daemon=True).start()
    threading.Thread(target=app_loop, args=(AppRole(),), daemon=True).start()
    wait, seen, last_dir, last_offer = 2, None, 0, None
    while True:
        try:                                             # pause, resume, share and withdraw take effect without a restart
            if os.stat(CONFIG).st_mtime != seen:
                seen = os.stat(CONFIG).st_mtime
                cfg = {**load(), "hub": cfg["hub"]}
        except OSError:
            pass
        if cfg.get("withdrawn"):
            time.sleep(60)
            continue
        if cfg.get("signed") and time.time() - last_dir > 21600:
            last_dir = time.time()
            refresh_hubs(cfg)
        if cfg.get("signed") and last_offer != cfg.get("share") and send_offer(cfg):
            last_offer = cfg.get("share")
        paused = bool(cfg.get("paused"))
        idx = None if paused else index_height(cfg)
        st, j = call(cfg, cfg["hub"], "/poll", {"height": node_height(cfg), "indexer": idx is not None, "index_height": idx, "software": _indexer.get("kind", ""),
                                                "paused": paused, "version": VERSION})
        if st == 200 and j is not None:
            wait = 2
            for job in (j.get("jobs") or [])[:20]:
                if not paused:
                    pool.submit(answer, cfg, job)
            continue
        if st == 403 or (st == 401 and not cfg.get("signed")):
            log((j or {}).get("error") or "The network refused this node. Pair again with the installer.")
            time.sleep(600)
            continue
        hubs = cfg.get("hubs") or []                     # try the next hub straight away; wait only after trying them all
        if len(hubs) > 1:
            i = hubs.index(cfg["hub"]) if cfg["hub"] in hubs else -1
            cfg["hub"] = hubs[(i + 1) % len(hubs)]
            log(f"hub not reachable (HTTP {st}); trying {cfg['hub']}")
            if (i + 1) % len(hubs):
                continue
        else:
            log(f"hub not reachable (HTTP {st}); retrying in {wait}s")
        time.sleep(wait)
        wait = min(wait * 2, 120)


CHAIN_AT_LEAST = 6_500_000            # Dogecoin passed this block in December 2026: anything lower is a node that has only begun


def core_progress(cfg):
    """(blocks, headers) of the local node, or None when it doesn't answer."""
    r = rpc(cfg, "getblockchaininfo")
    if not isinstance(r, dict) or type(r.get("blocks")) is not int or type(r.get("headers")) is not int:
        return None
    return r["blocks"], r["headers"]


def core_done(p):
    return p is not None and p[1] >= CHAIN_AT_LEAST and p[0] >= p[1] - 50


def cmd_core_ready(a):
    """For the indexers' start scripts: succeeds once Dogecoin Core has read the whole chain."""
    p = core_progress({"conf": a.conf, "datadir": os.path.dirname(a.conf)})
    if core_done(p):
        return
    print(f"Waiting for Dogecoin Core: block {p[0]} of {max(p[1], CHAIN_AT_LEAST)}" if p else "Waiting for Dogecoin Core to answer", flush=True)
    sys.exit(1)


def cmd_status(a):
    cfg = load()
    if not cfg.get("token") and not cfg.get("signed"):
        print("Not paired.")
        return
    state = "withdrawn" if cfg.get("withdrawn") else "paused" if cfg.get("paused") else "active"
    print(f"State: {state} · identity: {'own key' if cfg.get('signed') else 'older token (run the installer again to get a key)'}")
    print("Sharing: " + (json.dumps(cfg["share"]) if cfg.get("share") else "nothing (see: dnode.py share --help)"))
    if cfg.get("media"):
        print(f"Media role: {'on' if media_wanted(cfg) else 'set up, not running'} · anchor {cfg['media']['anchor']}"
              " · calls are given only to trusted nodes")
    if cfg.get("relay"):
        print(f"Relay role: {'on' if relay_wanted(cfg) else 'set up, not running'} · {cfg['relay'].get('url') or 'home node, connects outward only'}")
    if cfg.get("app"):
        print(f"ÐSocial app: {(cfg['app'].get('have') or {}).get('version', 'no release yet')}, signed · {APP_AT} on this computer")
    print(f"Node {cfg['node']} · owner {cfg['owner']} · hub {cfg['hub']}")
    print(f"Dogecoin node height: {node_height(cfg)}")
    node, idx = node_height(cfg), index_height(cfg)
    if cfg.get("no_indexer"):
        print("Indexer: none (node only)")
    elif idx is None:
        p = core_progress(cfg)
        print("Indexer: not answering" + ("" if p is None or core_done(p) else " (it starts when Dogecoin Core has finished syncing)"))
    else:
        print(f"Indexer height: {idx}" + (f" ({max(0, node - idx)} blocks behind your node)" if node is not None else "")
              + (" · ÐAWG, on trial: the network doesn't use its answers yet" if _indexer.get("kind") == "dawg" else ""))
    if cfg.get("dawg") and cfg["dawg"] != cfg.get("indexer"):        # running beside the main one, only to compare
        h = _read_index_height({"indexer": cfg["dawg"]})
        print("ÐAWG (on trial): " + ("not answering" if h is None else f"{h}" + (f" ({max(0, node - h)} blocks behind your node)" if node is not None else "")))


def cmd_share(a):
    """Choose what this computer contributes. Everything is off until you turn it on, and --off turns it all off."""
    cfg, hw = load(), hardware()
    if a.off:
        cfg.pop("share", None)
    else:
        o = cfg.get("share") or {}
        for k, v, most in (("cpu", a.cpu, hw["cpu"]), ("ram_mb", None if a.ram is None else int(a.ram * 1024), hw["ram_mb"]),
                           ("storage_gb", a.storage, hw["disk_free_gb"]), ("gpu", a.gpu, len(hw["gpus"]))):
            if v is not None:
                if v < 0 or v > most:
                    sys.exit(f"This computer has {most} for {k}; choose 0 to {most}.")
                o[k] = v
        if a.bandwidth is not None:
            o["bandwidth_gb_day"] = max(0, a.bandwidth)
        if a.hours is not None:
            m = re.fullmatch(r"(\d{1,2})-(\d{1,2})", a.hours)
            if a.hours != "always" and (not m or int(m[1]) > 23 or int(m[2]) > 23 or m[1] == m[2]):
                sys.exit("Hours look like 22-7 (from 22:00 to 7:00), or always.")
            o["hours"] = [int(m[1]), int(m[2])] if m else None
        if a.jobs is not None:
            o["kinds"] = [] if a.jobs == "none" else sorted({x.strip().lower() for x in a.jobs.split(",") if x.strip()})
            if o["kinds"] and not docker_ok():
                print("Note: jobs run inside Docker, and Docker isn't running here yet.")
        if a.shared_kernel is not None:
            o["shared_kernel"] = a.shared_kernel == "yes"
        if o.get("kinds") and not o.get("shared_kernel") and not own_kernel():
            print("Note: no jobs will run yet. Other people's programs run in a closed box, but plain Docker shares this computer's\n"
                  "kernel with them, so a serious flaw in the kernel could let one out. Install gVisor (https://gvisor.dev), or accept\n"
                  "that on a computer with nothing important on it: dnode.py share --shared-kernel yes")
        if a.media is not None:
            o["media"] = a.media == "yes"
            if o["media"] and not cfg.get("media"):
                print("Note: set the media role up too: dnode.py media --help")
        if a.relay is not None:
            o["relay"] = a.relay == "yes"
            if o["relay"] and not cfg.get("relay"):
                print("Note: set the relay role up too: dnode.py relay --help")
        if a.on_battery is not None:
            o["on_battery"] = a.on_battery == "yes"
        if a.min_battery is not None:
            o["min_battery"] = min(100, max(0, a.min_battery))
        cfg["share"] = o
    save(cfg)
    print("Sharing: " + (json.dumps(cfg["share"]) if cfg.get("share") else "nothing"))


def cmd_pause(a):
    cfg = load()
    cfg["paused"] = a.cmd == "pause"
    save(cfg)
    print("Paused. This computer answers nothing and does no work until you resume." if cfg["paused"] else "Resumed.")


def cmd_withdraw(a):
    cfg = load()
    if cfg.get("signed") and not cfg.get("withdrawn"):
        st, j = call(cfg, cfg["store"], "/network/api/v1/withdraw", {})
        if st != 200:
            sys.exit("Couldn't reach the network to withdraw: " + ((j or {}).get("error") or f"HTTP {st}") + ". Use 'pause' for now.")
    elif not cfg.get("signed"):
        print("This node was paired the older way: also ask the network's admin to remove it.")
    cfg.update(withdrawn=True, signed=False, token=None)
    cfg.pop("share", None)
    save(cfg)
    if os.path.exists(KEYFILE):
        os.replace(KEYFILE, KEYFILE + ".old")            # its key no longer works; pairing again makes a new one
    print("Withdrawn. Your Dogecoin node and its data are untouched. Run the installer again to rejoin.")


def cmd_rebuild(a):
    """Rebuild a multi-part asset from this computer's own Dogecoin node: no store, no indexer, no other server."""
    cfg = load()
    cfg.update({k: v for k, v in (("conf", a.conf), ("datadir", a.datadir)) if v})
    have = {}

    def get_raw(txid):
        if txid not in have:
            d = tx_chain(txid, lambda m, p: rpc(cfg, m, p))
            have.update({dsha(bytes.fromhex(t))[::-1].hex(): bytes.fromhex(t) for t in (d or {}).get("txs", [])})
        return have.get(txid)
    if os.path.exists(a.out):
        sys.exit(f"{a.out} already exists.")
    try:
        m, data = rebuild_asset(a.id, get_raw, lambda k, n: print(f"  part {k} of {n} checked", flush=True))
    except ValueError as e:
        sys.exit(f"Couldn't rebuild it: {e}. (The node needs txindex=1 and the full chain.)")
    with open(a.out, "xb") as f:
        f.write(data)
    print(f"Rebuilt {m.get('name') or 'the asset'}: {len(data):,} bytes, SHA-256 {m['sha256']} matches."
          + (" It's encrypted: open it with its recovery code." if m.get("enc") else ""))


# ---------- updating ----------
GITHUB = "bossbuilders/dogecoin.store"


def download(url, most=2_000_000):
    """A page over https only, redirects included. None when it can't be had."""
    try:
        p = subprocess.run(["curl", "-fsSL", "--proto", "=https", "--proto-redir", "=https", "--max-time", "60", "--max-filesize", str(most), url],
                           capture_output=True, timeout=70)
    except (OSError, subprocess.SubprocessError):
        return None
    return p.stdout if p.returncode == 0 and len(p.stdout) <= most else None


def version_of(code):
    m = re.search(rb'^VERSION = "(\d+)\.(\d+)\.(\d+)"$', code, re.M)
    return tuple(int(x) for x in m.groups()) if m else None


def newest(store):
    """The program in the newest release on GitHub, only when the store serves exactly the same one. Two places, run
    separately, would have to be broken into to slip a false update through. Returns (code, tag)."""
    try:
        tag = json.loads(download(f"https://api.github.com/repos/{GITHUB}/releases/latest") or b"")["tag_name"]
    except (ValueError, KeyError, TypeError):
        sys.exit("GitHub couldn't be asked for the newest release. Nothing was changed; try again later.")
    if not re.fullmatch(r"v\d+\.\d+\.\d+", str(tag)):
        sys.exit("The newest release has an odd name. Nothing was changed.")
    code, served = download(f"https://raw.githubusercontent.com/{GITHUB}/{tag}/deploy/node/dnode.py"), download(store + "/network/dnode.py")
    if not code or not served:
        sys.exit("The new program couldn't be downloaded. Nothing was changed; try again later.")
    if code != served:
        sys.exit(f"STOP: the store and GitHub ({tag}) don't have the same program. Nothing was changed.\n"
                 "Right after a release this can be normal for an hour. If it stays like this, tell the store's owner and don't update.")
    return code, tag


def cmd_update(a):
    code, tag = newest((load().get("store") or "https://dogecoin.store").rstrip("/"))
    me = os.path.join(HOME, "dnode.py")
    with open(me, "rb") as f:
        old = f.read()
    if code == old:
        print(f"You have the newest version ({VERSION}).")
        return
    new, now = version_of(code), version_of(old)
    if not new or (now and new < now):
        sys.exit("The released program is older than yours. Nothing was changed.")
    compile(code, me, "exec")                                            # a damaged program never replaces a working one
    print(f"New version {'.'.join(map(str, new))} (you have {VERSION}), the same on GitHub and in the store.")
    print(f"  Fingerprint: {hashlib.sha256(code).hexdigest()}\n  Read it:     https://github.com/{GITHUB}/blob/{tag}/deploy/node/dnode.py")
    if not a.yes:
        try:
            if input("Install it? (yes/no) ").strip().lower() not in ("y", "yes"):
                print("Nothing was changed.")
                return
        except EOFError:
            sys.exit("Nothing was changed. Add --yes to install it without being asked.")
    for path, data in ((me + ".old", old), (me + ".new", code)):
        with open(path, "wb") as f:
            f.write(data)
        os.chmod(path, 0o700)
    os.replace(me + ".new", me)
    if sys.platform == "darwin":
        done = subprocess.run(["launchctl", "kickstart", "-k", f"gui/{os.getuid()}/store.dogecoin.dnode.agent"], capture_output=True).returncode == 0
    else:
        done = subprocess.run(["systemctl", "--user", "restart", "dnode-agent"], capture_output=True).returncode == 0
    print("Updated." + (" The program was restarted." if done else " Restart the computer, or the program, to use it.") + f" The old one is kept as {me}.old")


def cmd_set(a):
    cfg = load()
    for k in ("conf", "datadir", "indexer", "dawg"):
        v = getattr(a, k)
        if v is not None:
            cfg[k] = v
    if a.no_indexer is not None:
        cfg["no_indexer"] = a.no_indexer == "yes"
    if a.send_tx is not None:
        cfg["send_tx"] = a.send_tx == "yes"
    save(cfg)


def main():
    ap = argparse.ArgumentParser(description="Ðnode agent")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("pair"); p.add_argument("--store", default="https://dogecoin.store"); p.add_argument("--name")
    sub.add_parser("run"); sub.add_parser("status")
    for name in ("pause", "resume", "withdraw"):
        sub.add_parser(name)
    r = sub.add_parser("rebuild")
    r.add_argument("id", help="the manifest's inscription id"); r.add_argument("--out", required=True)
    r.add_argument("--conf"); r.add_argument("--datadir")
    c = sub.add_parser("share")
    c.add_argument("--cpu", type=int, help="processor cores"); c.add_argument("--ram", type=float, help="GB of memory")
    c.add_argument("--storage", type=int, help="GB of disk"); c.add_argument("--gpu", type=int, help="graphics cards")
    c.add_argument("--bandwidth", type=int, help="GB a day"); c.add_argument("--hours", help="22-7, or always")
    c.add_argument("--on-battery", choices=("yes", "no")); c.add_argument("--min-battery", type=int)
    c.add_argument("--jobs", help="job types to accept, separated by commas, or all, or none")
    c.add_argument("--shared-kernel", choices=("yes", "no"), help="let jobs run in plain Docker, which shares this computer's kernel")
    c.add_argument("--media", choices=("yes", "no"), help="carry ÐMedia live calls (unpaid; trusted nodes only)")
    c.add_argument("--relay", choices=("yes", "no"), help="run an ÐSocial relay (unpaid)")
    c.add_argument("--off", action="store_true", help="share nothing")
    m = sub.add_parser("media", help="set up the ÐMedia node this agent runs when sharing --media yes")
    m.add_argument("--dmedia", help="folder with the ÐMedia code"); m.add_argument("--anchor", default="", help="wss://…/v1/node")
    m.add_argument("--anchor-key", help="the anchor's public key"); m.add_argument("--public-ip")
    m.add_argument("--port-base", type=int, default=40000); m.add_argument("--workers", type=int, default=2)
    m.add_argument("--region"); m.add_argument("--turn-urls"); m.add_argument("--turn-secret-file")
    m.add_argument("--accept-risks", action="store_true", help="you have read what it does; run without this to see it")
    m.add_argument("--off", action="store_true", help="remove the media role")
    rl = sub.add_parser("relay", help="set up the ÐSocial relay this agent runs when sharing --relay yes")
    rl.add_argument("--code", help="folder with the code from GitHub"); rl.add_argument("--url", default="", help="wss://…/dsocial, for a public relay")
    rl.add_argument("--peer", action="append", help="another relay to copy from; may be repeated"); rl.add_argument("--port", type=int, default=5090)
    rl.add_argument("--copy", default="all", help="all, records, or identity IDs separated by commas")
    rl.add_argument("--accept-risks", action="store_true", help="you have read what it does; run without this to see it")
    rl.add_argument("--off", action="store_true", help="remove the relay role")
    ap2 = sub.add_parser("app", help="open ÐSocial from this computer, with signed code that no website can change")
    ap2.add_argument("--on", action="store_true", help="get the newest signed release and keep it open on this computer")
    ap2.add_argument("--signers", help="the fingerprint of who signs the app, if you were given one")
    ap2.add_argument("--relay", action="append", help="wss://…/dsocial; may be repeated. Use two or more, run by different people")
    ap2.add_argument("--update", action="store_true", help="look for a newer release now"); ap2.add_argument("--file", help="install a release from a file")
    ap2.add_argument("--auto", choices=("yes", "no"), help="look for a newer signed release every day (default yes)")
    ap2.add_argument("--off", action="store_true", help="stop, and forget the signers")
    s = sub.add_parser("core-ready"); s.add_argument("--conf", required=True)
    s = sub.add_parser("update", help="get the newest version, if the store and GitHub agree on it"); s.add_argument("--yes", action="store_true")
    s = sub.add_parser("set")
    for k in ("conf", "datadir", "indexer", "dawg"):
        s.add_argument("--" + k)
    s.add_argument("--no-indexer", choices=("yes", "no"))
    s.add_argument("--send-tx", choices=("yes", "no"), help="pass signed transactions from wallets on to the network (default no)")
    a = ap.parse_args()
    {"pair": cmd_pair, "run": cmd_run, "status": cmd_status, "set": cmd_set, "update": cmd_update, "core-ready": cmd_core_ready, "share": cmd_share, "rebuild": cmd_rebuild,
     "pause": cmd_pause, "resume": cmd_pause, "withdraw": cmd_withdraw, "media": cmd_media, "relay": cmd_relay, "app": cmd_app}[a.cmd](a)


if __name__ == "__main__":
    main()
