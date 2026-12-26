"""Reading Dogecoin's own data without trusting whoever handed it over: blocks, inscriptions and multi-part assets.

Everything here checks itself: a transaction must hash to its id, a block to its hash, a file to its manifest. The
agent carries the same code (`dnode.py rebuild`), so any node with a Dogecoin node can rebuild an asset alone.
"""
import json
import re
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
