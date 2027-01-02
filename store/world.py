"""DogeWorld on the real chain (beta): the world's starting record, and asking the Ðnodes that run the world.

The starting record (genesis, docs/protocol/DAWG-1.md §3) fixes the issuer, the fee address, the start block and the fees
for good: every node's state roots depend on it. The admin writes it here once; publishing serves it to Ðnodes at
/network/world/genesis.json, and from then on it can't be edited (a different record is a different world).
"""
import hashlib
import json
from pathlib import Path

from flask import current_app

from .db import execute, now, query

WORLD_ID = "dogeworld"
DAY_BLOCKS = 1440
TEMPLATE = Path(__file__).resolve().parents[1] / "world/genesis/dogeworld.template.json"
FEE_KEYS = ("default", "citizen.register", "ent.register", "ent.wallet", "exec.wallet")
MIN_LEAD = 30          # blocks between saving and the start: time to publish and for nodes to set up
MAX_LEAD = 60 * 24 * 30


def canon(v):
    """The engine's canonical form, for the fingerprint shown to the admin (the engine computes it the same way)."""
    if isinstance(v, dict):
        return "{" + ",".join(json.dumps(k, ensure_ascii=False) + ":" + canon(v[k]) for k in sorted(v, key=lambda k: k.encode("utf-16-be"))) + "}"
    if isinstance(v, list):
        return "[" + ",".join(canon(x) for x in v) + "]"
    return json.dumps(v, ensure_ascii=False)


def record():
    r = query("SELECT * FROM world_genesis WHERE id=1", one=True)
    return dict(r) if r else None


def published():
    """The published record's text, or None."""
    r = record()
    return r["body"] if r and r["published_at"] and not r["withdrawn_at"] else None


def build(issuer, fee_address, start_height, fees):
    """A genesis record from the template: the industries, today's cities as geography, the admin's choices."""
    from . import world_genesis
    from .doge import is_address
    t = json.loads(TEMPLATE.read_text(encoding="utf-8"))
    for k, v in (("issuer", issuer), ("fee address", fee_address)):
        if not is_address(v or ""):
            raise ValueError(f"The {k} isn't a Dogecoin address.")
    if not fee_address.startswith(("D", "A", "9")) or not issuer.startswith("D"):
        raise ValueError("The issuer must be an ordinary address (starting with D): it signs records with its key.")
    if issuer == fee_address:
        raise ValueError("Use a different address for fees than for the issuer: the issuer's key should stay offline.")
    g = {"p": "dawg", "v": 1, "op": "genesis", "world": WORLD_ID, "issuer": issuer, "fee_address": fee_address,
         "start_height": int(start_height), "day_blocks": DAY_BLOCKS,
         "fees": {k: int(fees[k]) for k in FEE_KEYS if k in fees},
         "industries": t["industries"], "geography": world_genesis.export()["geography"]}
    if "default" not in g["fees"] or any(v < 0 for v in g["fees"].values()):
        raise ValueError("Fees need a default, and none can be below zero.")
    return g


def save_draft(g, user_id, tip):
    r = record()
    if r and r["published_at"]:
        raise ValueError("The starting record is published and can't change: every node's world depends on it.")
    if not (tip + MIN_LEAD <= g["start_height"] <= tip + MAX_LEAD):
        raise ValueError(f"The start block must be between {tip + MIN_LEAD:,} and {tip + MAX_LEAD:,} (the chain is at {tip:,}). "
                         "Nodes can only follow a world from a block their indexer hasn't read yet.")
    body = json.dumps(g, ensure_ascii=False, indent=1, sort_keys=True) + "\n"
    sha = hashlib.sha256(canon(g).encode()).hexdigest()
    if r:
        execute("UPDATE world_genesis SET body=?, sha256=?, created_by=?, updated_at=? WHERE id=1", (body, sha, user_id, now()))
    else:
        execute("INSERT INTO world_genesis(id, body, sha256, created_by, updated_at) VALUES (1,?,?,?,?)", (body, sha, user_id, now()))
    return sha


def publish(tip):
    r = record()
    if not r:
        raise ValueError("Save a starting record first.")
    g = json.loads(r["body"])
    if not r["published_at"] and tip + 10 > g["start_height"]:
        raise ValueError(f"Too late for block {g['start_height']:,}: the chain is at {tip:,}. Save it again with a later start block.")
    execute("UPDATE world_genesis SET published_at=coalesce(published_at, ?), withdrawn_at=NULL WHERE id=1", (now(),))


def withdraw():
    execute("UPDATE world_genesis SET withdrawn_at=? WHERE id=1 AND published_at IS NOT NULL", (now(),))


def delete_draft():
    execute("DELETE FROM world_genesis WHERE id=1 AND published_at IS NULL")


# ---------- asking the nodes ----------
def _meaning(got):
    """Two nodes agree when they give the same answer about the same block (the moment's 'feed_height' aside)."""
    try:
        d = json.loads(got[2])
        if isinstance(d, dict):
            d.pop("feed_height", None)
            d.pop("behind", None)
        return json.dumps([got[0], d], sort_keys=True)
    except (ValueError, TypeError):
        return None


def ask(path):
    """A world answer from the network: a trusted node's, or what enough community nodes agree on.
    (status, content_type, bytes) or None. Nodes refuse by themselves while they're behind the chain."""
    from . import network, settings
    if not network.PATH_RE.match(path) or not path.startswith("/world/v1/") or not current_app.config.get("NETWORK_HUB_SECRET"):
        return None
    rows = [r for r in network.nodes() if network.online(r)]
    trusted = [r["public_id"] for r in rows if r["trusted"]]
    if trusted:
        replies = network._hub_ask(trusted, path, timeout_ms=6000)
        for pid in trusted:
            got = network._decode(replies.get(pid))
            if got and got[0] in (200, 400, 404):
                return got
    community = [r["public_id"] for r in rows if not r["trusted"] and network.reliable(r)]
    need = max(2, settings.get("network_quorum"))
    if len(community) < need:
        return None
    import secrets
    secrets.SystemRandom().shuffle(community)
    answers = [g for g in map(network._decode, network._hub_ask(community[:max(need + 2, 5)], path, timeout_ms=6000).values()) if g and g[0] == 200]
    votes = {}
    for g in answers:
        votes.setdefault(_meaning(g), []).append(g)
    best = max(votes.values(), key=len, default=[])
    return best[0] if len(best) >= need and len(best) > len(answers) / 2 else None


# ---------- world inscriptions sent through ÐWallet ----------
MAX_ACT_BYTES = 1_200          # per action: a person's is ~400, a shared wallet's (script and signatures) ~1,000
ISSUER_OPS = ("col", "ent", "geo", "key")


def genesis():
    body = published()
    return json.loads(body) if body else None


def inscription_kind(ctype, data, own):
    """What a world inscription built in ÐWallet is, so the store sends it without its own inscription price:
      ("act", fee)   a batch of the wallet's own signed actions, and the world fee it must pay to the fee address
      ("issuer", 0)  a record signed by the world's issuer
    None for anything else (it pays the store's price like any inscription). Only shape and signatures are checked
    here; every node checks everything again."""
    from .dogecrypto import verify_message
    g = genesis()
    if not g or (ctype or "").split(";")[0].strip().lower() != "application/json" or len(data) > 30_000:
        return None
    try:
        v = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(v, dict) or v.get("p") != "dawg" or v.get("v") != 1:
        return None
    if v.get("op") == "act":
        acts = v.get("acts")
        if set(v) != {"p", "v", "op", "acts"} or not isinstance(acts, list) or not 1 <= len(acts) <= 25 or len(data) > MAX_ACT_BYTES * len(acts):
            return None
        fee = 0
        for a in acts:
            if not isinstance(a, dict) or not isinstance(a.get("action"), str) or not isinstance(a.get("by"), str):
                return None
            if a["by"].startswith(("9", "A")):                                  # a shared wallet: its members sign
                if not isinstance(a.get("redeem"), str) or not isinstance(a.get("sigs"), dict) or not a["sigs"]:
                    return None
            else:
                body = {k: x for k, x in a.items() if k != "sig"}
                if a["by"] not in own or not isinstance(a.get("sig"), str) or not verify_message(a["by"], "DOGE-ACTION:v1\n" + canon(body), a["sig"]):
                    return None
            fee += int(g["fees"].get(a["action"], g["fees"]["default"]))
        return ("act", fee)
    if v.get("op") in ISSUER_OPS and v.get("world") == g["world"] and isinstance(v.get("sig"), str):
        body = {k: x for k, x in v.items() if k != "sig"}
        if verify_message(g["issuer"], "DAWG-1\n" + canon(body), v["sig"]):   # the first issuer; a later one pays the price
            return ("issuer", 0)
    return None
