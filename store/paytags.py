"""Pay by name: ÐTags (@doge-bakery) that point at a Dogecoin address.

The owner signs `DOGE-ACTION:v1` {action: "paytag.claim", tag, address} with the address's key. For a shared wallet
(P2SH) the claim also names its script and M members sign it, each with their own key; it counts once enough have.
Every wallet checks the signatures itself before paying, so the store can't point a name somewhere else.
"""
import json
import re

from .db import execute, get_db, now, query, transaction
from .dogecrypto import b58check, ripemd160, verify_message
from . import treasury

TAG = re.compile(r"[a-z0-9](?:[a-z0-9-]{1,30}[a-z0-9])")
RESERVED = {"admin", "support", "dogecoin", "doge", "store", "wallet", "bossos", "bossbuilders", "dogeworld", "official", "help", "team", "dawg"}
PER_ADDRESS = 3


class TagError(Exception):
    pass


def claim_text(tag, address, redeem=None):
    body = {"action": "paytag.claim", "tag": tag, "address": address}
    if redeem:
        body["redeem"] = redeem
    return "DOGE-ACTION:v1\n" + treasury._canon(body)


def _addr_of_pub(pub):
    import hashlib
    return b58check(b"\x1e" + ripemd160(hashlib.sha256(bytes.fromhex(pub)).digest()))


def _valid_tag(tag):
    tag = str(tag or "").strip().lstrip("@").lower()
    if not TAG.fullmatch(tag) or "--" in tag or tag in RESERVED:
        raise TagError("A ÐTag is 3 to 32 letters, digits or dashes (not at either end), and not a reserved word.")
    return tag


def get(tag):
    try:
        tag = _valid_tag(tag)
    except TagError:
        return None
    return query("SELECT * FROM pay_tags WHERE tag=? AND active=1", (tag,), one=True)


def public(row, active=True):
    return {"tag": row["tag"], "address": row["address"], "redeem": row["redeem_hex"], "sigs": json.loads(row["sigs"]), "active": active}


def claim(body):
    """A person's claim (address + sig), or one member's signature toward a shared wallet's claim (address, redeem,
    pub + sig)."""
    from .doge import is_address
    tag, address = _valid_tag(body.get("tag")), str(body.get("address") or "")
    if not is_address(address):
        raise TagError("That isn't a Dogecoin address.")
    old = query("SELECT * FROM pay_tags WHERE tag=? AND active=1", (tag,), one=True)
    shared = address[0] in "9A"
    redeem = str(body.get("redeem") or "").lower() if shared else None
    sig = str(body.get("sig") or "")
    if old and old["address"] != address:
        held = treasury.by_address(old["address"])
        moved = treasury.follow(held) if held else None
        # A shared wallet that changed form keeps its names: the new form may take them over.
        if not (moved and moved["address"] == address):
            raise TagError("That ÐTag is taken.")
    if not old or old["address"] != address:
        if (query("SELECT COUNT(*) c FROM pay_tags WHERE address=? AND active=1", (address,), one=True)["c"] or 0) >= PER_ADDRESS:
            raise TagError(f"An address can have up to {PER_ADDRESS} ÐTags.")
    if not shared:
        if not verify_message(address, claim_text(tag, address), sig):
            raise TagError("The signature doesn't match that address.")
        sigs, active = {address: sig}, True
    else:
        d = treasury.read_shared(redeem)
        if treasury.address_of(redeem) != address:
            raise TagError("That script isn't this shared wallet's.")
        pub = str(body.get("pub") or "").lower()
        if pub not in d["pubs"] or not verify_message(_addr_of_pub(pub), claim_text(tag, address, redeem), sig):
            raise TagError("That signature isn't from one of the shared wallet's members.")
        # While members are still signing, the claim waits beside the name. Whoever holds the name keeps it until enough have.
        part = old if old and old["address"] == address else \
            query("SELECT * FROM pay_tag_claims WHERE tag=? AND address=?", (tag, address), one=True)
        sigs = {**(json.loads(part["sigs"]) if part else {}), pub: sig}
        active = len(sigs) >= d["m"]
        if not active:
            execute("INSERT OR REPLACE INTO pay_tag_claims(tag, address, redeem_hex, sigs, created_at) VALUES (?,?,?,?,?)",
                    (tag, address, redeem, json.dumps(sigs), now()))
            return public({"tag": tag, "address": address, "redeem_hex": redeem, "sigs": json.dumps(sigs)}, False)
    con = get_db()
    with transaction(con):
        holder = con.execute("SELECT address FROM pay_tags WHERE tag=? AND active=1", (tag,)).fetchone()
        if (holder["address"] if holder else None) != (old["address"] if old else None):
            raise TagError("That ÐTag is taken.")                     # someone else got it while we were checking
        con.execute("INSERT OR REPLACE INTO pay_tags(tag, address, redeem_hex, sigs, active, created_at) VALUES (?,?,?,?,1,?)",
                    (tag, address, redeem, json.dumps(sigs), now()))
        con.execute("DELETE FROM pay_tag_claims WHERE tag=?", (tag,))
    return public(get(tag))


def release(body):
    """Let a name go. For a shared wallet that takes as many members as a payment does (`sigs`: {pub: signature}): once a name
    is free anyone can claim it, and its payments."""
    tag = _valid_tag(body.get("tag"))
    row = get(tag)
    if not row:
        raise TagError("No such ÐTag.")
    msg = "DOGE-ACTION:v1\n" + treasury._canon({"action": "paytag.release", "tag": tag, "address": row["address"]})
    if not row["redeem_hex"]:
        if not verify_message(row["address"], msg, str(body.get("sig") or "")):
            raise TagError("Only its owner can let it go.")
    else:
        d = treasury.read_shared(row["redeem_hex"])
        sigs = body.get("sigs") if isinstance(body.get("sigs"), dict) else {}
        if sum(1 for p in d["pubs"] if p in sigs and verify_message(_addr_of_pub(p), msg, str(sigs[p] or ""))) < d["m"]:
            raise TagError(f"{d['m']} members of the shared wallet must sign to let it go.")
    execute("DELETE FROM pay_tags WHERE tag=?", (tag,))


def of_address(address):
    return [public(r) for r in query("SELECT * FROM pay_tags WHERE address=? AND active=1 ORDER BY created_at", (address,))] + \
        [public(r, False) for r in query("SELECT * FROM pay_tag_claims WHERE address=? ORDER BY created_at", (address,))]
