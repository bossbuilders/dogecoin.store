"""Multi-part assets inscribed on Dogecoin (Ðnode phase 2).

Dogecoin is the only permanent copy. The store rebuilds an asset from raw transactions, checks every hash, and proves
each part is in a block before calling it "published". The copy it keeps afterwards is a cache: it's hashed on every
read and can be deleted at any time.
"""
import hashlib
import json
from pathlib import Path

from flask import current_app

from . import chain, network, settings
from .db import execute, now, query
from .onchain import read_block, read_inscription, read_manifest, rebuild_asset

DEEP = 1000                 # how far back a block must be to prove a node keeps history
PROOF_AGE = 86400


class AssetError(Exception):
    pass


# ---------- verified chain data ----------
def block_hash(height):
    """The hash at a height, from our own node or the explorer (never from the node being checked)."""
    r = query("SELECT hash FROM dnode_blocks WHERE height=?", (height,), one=True)
    if r:
        return r["hash"]
    h = chain.block_hash(height)
    tip = network.chain_tip()
    if tip and tip - height > 60:
        execute("INSERT OR IGNORE INTO dnode_blocks(height, hash) VALUES (?,?)", (height, h))
    return h


def _nodes_for_history():
    """Online nodes, the ones that have proven they keep old blocks first."""
    rows = [r for r in network.nodes() if network.online(r) and r["height"] is not None and not network.paused(r)]
    good = {r["node_id"] for r in query("SELECT node_id FROM dnode_capabilities WHERE capability='archival' AND ok=1 AND checked_at>?", (now() - PROOF_AGE,))}
    return sorted(rows, key=lambda r: (r["id"] not in good, not r["trusted"]))


def _fetch(path, own, read, tries=4):
    """read(bytes) checks an answer and raises ValueError if it's wrong. Our own node first, then the network's."""
    try:
        return read(own())
    except (chain.ChainError, ValueError):
        pass
    for r in _nodes_for_history()[:tries]:
        got = network._decode(network._hub_ask([r["public_id"]], path, 10000).get(r["public_id"]))
        if not got or got[0] != 200:
            continue
        try:
            return read(got[2])
        except ValueError:                       # it answered, and the answer is provably wrong
            execute("UPDATE network_nodes SET checks_bad=checks_bad+1 WHERE id=?", (r["id"],))
    raise AssetError("No node could supply that data right now.")


def block_txids(height):
    want = block_hash(height)
    return _fetch(f"/block/{height}", lambda: chain.raw_block(want), lambda raw: read_block(raw, want))


class _Txs:
    """Raw transactions by id. A node sends a whole inscription's chain at once; onchain.py hashes each one."""
    def __init__(self):
        self.have, self.heights = {}, {}

    def load(self, txid):
        def own():
            d = chain.tx_chain(txid)
            return json.dumps(d).encode()

        def read(raw):
            d = json.loads(raw)
            txs = [bytes.fromhex(x) for x in d["txs"]]
            from .onchain import dsha
            got = {dsha(t)[::-1].hex(): t for t in txs}
            if txid not in got:
                raise ValueError("not that transaction")
            h = d.get("height")
            return got, h if isinstance(h, int) and not isinstance(h, bool) and h > 0 else None

        def safe(raw):
            try:
                return read(raw)
            except (KeyError, TypeError, AttributeError):
                raise ValueError("bad answer")
        got, height = _fetch(f"/txchain/{txid}", own, safe)
        self.have.update(got)
        self.heights[txid] = height

    def __call__(self, txid):
        if txid not in self.have:
            self.load(txid)
        return self.have.get(txid)


# ---------- assets ----------
def register(manifest_id):
    """Start following an asset. Anyone may ask: nothing is believed until it's checked against Dogecoin."""
    import re
    if not re.fullmatch(r"[0-9a-f]{64}i0", str(manifest_id or "")):
        raise AssetError("That isn't an asset id.")
    execute("INSERT OR IGNORE INTO dnode_assets(manifest_id, created_at) VALUES (?,?)", (manifest_id, now()))
    return get(manifest_id)


def get(manifest_id):
    r = query("SELECT * FROM dnode_assets WHERE manifest_id=?", (manifest_id,), one=True)
    if not r:
        return None
    parts = query("SELECT position, inscription_id, sha256, size, height FROM dnode_asset_chunks WHERE manifest_id=? ORDER BY position", (manifest_id,))
    return {**dict(r), "encrypted": bool(r["encrypted"]), "chunks": [dict(p) for p in parts]}


def _set(mid, status, detail="", **kw):
    cols = {"status": status, "detail": detail[:200], "checked_at": now(), **kw}
    execute(f"UPDATE dnode_assets SET {', '.join(c + '=?' for c in cols)} WHERE manifest_id=?", (*cols.values(), mid))


def check(manifest_id):
    """Rebuild the asset from Dogecoin and prove every part is confirmed. Sets and returns the status:
    'checking' (data not available yet) · 'confirming' · 'published' · 'invalid'."""
    a = get(manifest_id)
    if not a:
        raise AssetError("Unknown asset.")
    if a["status"] == "invalid":
        return "invalid"
    txs = _Txs()
    try:
        try:
            _, data, _ = read_inscription(manifest_id, txs)
            m = read_manifest(data)
        except AssetError:
            raise
        except ValueError as e:                       # the transactions are right (hashed) but what they say isn't
            _set(manifest_id, "invalid", str(e))
            return "invalid"
        limit = settings.get("dnode_asset_max_mb") * 1_000_000
        _set(manifest_id, "checking", name=m.get("name", ""), type=m.get("type", ""), mime=m.get("mime", ""), size=m["size"],
             sha256=m["sha256"], encrypted=int(bool(m.get("enc"))))
        if m["size"] > limit:
            _set(manifest_id, "invalid", f"Over the {settings.get('dnode_asset_max_mb')} MB limit.")
            return "invalid"
        for k, c in enumerate(m["chunks"]):
            execute("INSERT OR IGNORE INTO dnode_asset_chunks(manifest_id, position, inscription_id, sha256, size) VALUES (?,?,?,?,?)",
                    (manifest_id, k, c["id"], c["sha256"], c["size"]))
        try:
            m, whole = rebuild_asset(manifest_id, txs)
        except AssetError:
            raise
        except ValueError as e:
            _set(manifest_id, "invalid", str(e))
            return "invalid"
        # every part's last transaction (which can't exist without the ones before it), and the manifest's, in a real block
        tip, need = network.chain_tip(), settings.get("dnode_asset_confirmations")
        low = None
        for k, iid in [(-1, manifest_id)] + [(k, c["id"]) for k, c in enumerate(m["chunks"])]:
            txid = iid[:64]
            h = txs.heights.get(txid)
            if not h or not tip or h > tip or txid not in block_txids(h):
                _set(manifest_id, "confirming", "Waiting for every part to be in a block.")
                return "confirming"
            if k >= 0:
                execute("UPDATE dnode_asset_chunks SET height=? WHERE manifest_id=? AND position=?", (h, manifest_id, k))
            low = max(low or 0, h)
        conf = tip - low + 1
        if conf < need:
            _set(manifest_id, "confirming", f"{conf} of {need} confirmations.")
            return "confirming"
        _cache(m["sha256"]).parent.mkdir(parents=True, exist_ok=True)
        _cache(m["sha256"]).write_bytes(whole)
        _set(manifest_id, "published", "")
        return "published"
    except (AssetError, chain.ChainError) as e:
        if a["status"] != "published":                # a node being away doesn't undo what was already proven
            _set(manifest_id, a["status"], str(e))
        return a["status"]


def check_pending(limit=2):
    for r in query("SELECT manifest_id FROM dnode_assets WHERE status IN ('checking','confirming') AND created_at>? "
                   "ORDER BY COALESCE(checked_at, 0) LIMIT ?", (now() - 14 * 86400, limit)):
        check(r["manifest_id"])


def _cache(sha):
    return Path(current_app.config["DATA_DIR"]) / "dnode-assets" / sha


def content(manifest_id):
    """The verified bytes of a published asset: from the cache if its hash is right, else rebuilt from Dogecoin."""
    a = get(manifest_id)
    if not a or a["status"] != "published":
        raise AssetError("That asset isn't published yet.")
    f = _cache(a["sha256"])
    try:
        data = f.read_bytes()
        if hashlib.sha256(data).hexdigest() == a["sha256"]:
            return data
    except OSError:
        pass
    try:
        _, data = rebuild_asset(manifest_id, _Txs())
    except ValueError as e:
        raise AssetError(str(e))
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(data)
    return data


# ---------- node classes ----------
def check_history(pick=None):
    """Ask nodes for a random old block and a recent one. Only a node that returns the exact old block is 'archival';
    one that only has recent blocks is 'pruned'. A node's own claim is never used."""
    import secrets
    tip = network.chain_tip()
    if not tip or tip < DEEP * 2:
        return {}
    old = pick or 1 + secrets.randbelow(tip - DEEP)
    recent = tip - 20
    due = [r for r in network.nodes() if network.online(r) and r["height"] is not None and not network.paused(r)]
    last = {r["node_id"]: r["checked_at"] for r in query("SELECT node_id, checked_at FROM dnode_capabilities WHERE capability='archival'")}
    due = sorted((r for r in due if now() - last.get(r["id"], 0) > PROOF_AGE / 4), key=lambda r: last.get(r["id"], 0))[:20]
    if not due:
        return {}
    has = {r["id"]: {} for r in due}
    for name, height in (("archival", old), ("recent", recent)):
        try:
            want = block_hash(height)
        except chain.ChainError:
            return {}
        replies = network._hub_ask([r["public_id"] for r in due], f"/block/{height}", 10000)
        for r in due:
            got = network._decode(replies.get(r["public_id"]))
            try:
                has[r["id"]][name] = bool(got) and got[0] == 200 and bool(read_block(got[2], want))
            except ValueError:
                has[r["id"]][name] = False
                execute("UPDATE network_nodes SET checks_bad=checks_bad+1 WHERE id=?", (r["id"],))
    for nid, h in has.items():
        for cap, ok in (("archival", h["archival"]), ("pruned", h["recent"] and not h["archival"])):
            execute("INSERT INTO dnode_capabilities(node_id, capability, ok, detail, checked_at) VALUES (?,?,?,?,?) "
                    "ON CONFLICT(node_id, capability) DO UPDATE SET ok=excluded.ok, detail=excluded.detail, checked_at=excluded.checked_at",
                    (nid, cap, int(ok), f"block {old}", now()))
    return has


def node_class(node_id):
    rows = {r["capability"] for r in query("SELECT capability FROM dnode_capabilities WHERE node_id=? AND ok=1 AND checked_at>?", (node_id, now() - PROOF_AGE))}
    return "archival" if "archival" in rows else "pruned" if "pruned" in rows else "unproven"
