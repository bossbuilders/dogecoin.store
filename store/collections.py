"""Approved Doginal collections in DogeWorld: owners wear them.

* The owner approves a collection in Admin (its Doginal ids and how they look in DogeWorld).
* A player links their ÐWallet addresses to their store account by signing a message with each key.
* Whenever the player enters DogeWorld, the store checks with the indexer that they still hold the Doginal they
  wear. Sold or moved: it comes off. Looks only: collectibles never give an edge in games.
"""
import json
import re
import secrets
import time

from flask import session

from . import walletchain
from .db import execute, now, query
from .doge import is_p2pkh
from .dogecrypto import verify_message

HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
IID = re.compile(r"^[0-9a-f]{64}i\d{1,6}$")
_owned_cache = {}                                    # user_id -> (expires, [ids])


class CollectionError(Exception):
    pass


def clean_recipe(raw):
    try:
        r = json.loads(raw) if isinstance(raw, str) else (raw or {})
    except ValueError:
        raise CollectionError("The look must be JSON, e.g. {\"fur\": \"#c98a3a\", \"suit\": \"#111111\", \"badge\": true}.")
    out = {}
    for k in ("fur", "belly", "suit"):
        if r.get(k):
            if not HEX.match(str(r[k])):
                raise CollectionError(f"{k} must be a colour like #c98a3a.")
            out[k] = str(r[k])
    out["badge"] = bool(r.get("badge", True))
    return out


USES = ("wear", "place")


def save_collection(slug, name, description, recipe, ids_text, active=True, use="wear"):
    if use not in USES:
        raise CollectionError("Pick how the collection is used in DogeWorld.")
    slug = re.sub(r"[^a-z0-9-]", "", (slug or "").lower())[:40]
    if not slug or not (name or "").strip():
        raise CollectionError("A collection needs a name and a short web name (letters, numbers, dashes).")
    rec = clean_recipe(recipe)
    items = []
    for line in (ids_text or "").splitlines():
        parts = line.strip().split(None, 1)
        if not parts:
            continue
        if not IID.match(parts[0]):
            raise CollectionError(f"Not a Doginal id: {parts[0][:20]}…")
        items.append((parts[0], (parts[1] if len(parts) > 1 else "")[:60]))
    row = query("SELECT id FROM nft_collections WHERE slug=?", (slug,), one=True)
    if row:
        cid = row["id"]
        execute("UPDATE nft_collections SET name=?, description=?, recipe=?, active=?, use=? WHERE id=?",
                (name.strip()[:80], (description or "")[:400], json.dumps(rec), 1 if active else 0, use, cid))
    else:
        cid = execute("INSERT INTO nft_collections(slug, name, description, recipe, active, created_at, use) VALUES (?,?,?,?,?,?,?)",
                      (slug, name.strip()[:80], (description or "")[:400], json.dumps(rec), 1 if active else 0, now(), use)).lastrowid
    execute("DELETE FROM nft_collection_items WHERE collection_id=?", (cid,))
    for iid, nm in items[:20000]:
        execute("INSERT OR REPLACE INTO nft_collection_items(inscription_id, collection_id, name) VALUES (?,?,?)", (iid, cid, nm))
    _owned_cache.clear()
    return cid, len(items)


def all_collections():
    return [dict(r) for r in query("SELECT c.*, (SELECT COUNT(*) FROM nft_collection_items i WHERE i.collection_id=c.id) n "
                                   "FROM nft_collections c ORDER BY c.created_at DESC")]


def item_info(iid):
    r = query("SELECT i.inscription_id, i.name, c.slug, c.name AS collection, c.recipe, c.use FROM nft_collection_items i "
              "JOIN nft_collections c ON c.id=i.collection_id WHERE i.inscription_id=? AND c.active=1", (iid,), one=True)
    return dict(r) if r else None


def verified_ids(ids):
    if not ids:
        return {}
    qs = ",".join("?" * len(ids))
    return {r["inscription_id"]: r["collection"] for r in query(
        f"SELECT i.inscription_id, c.name AS collection FROM nft_collection_items i JOIN nft_collections c ON c.id=i.collection_id "
        f"WHERE c.active=1 AND i.inscription_id IN ({qs})", tuple(ids))}


# ---------- linking ÐWallet addresses ----------
def link_message(nonce):
    return f"Link this address to my Dogecoin.Store account (DogeWorld collectibles).\nCode: {nonce}"


def new_nonce():
    session["link_nonce"] = secrets.token_urlsafe(12)
    session["link_nonce_at"] = now()
    return session["link_nonce"]


def link(user, items):
    nonce = session.get("link_nonce")
    if not nonce or now() - int(session.get("link_nonce_at") or 0) > 900:
        raise CollectionError("That link request expired. Try again.")
    added = 0
    for it in (items or [])[:3]:
        a, sig = str(it.get("address") or ""), str(it.get("signature") or "")
        if is_p2pkh(a) and verify_message(a, link_message(nonce), sig):
            execute("INSERT OR IGNORE INTO user_linked_addresses(user_id, address, created_at) VALUES (?,?,?)", (user["id"], a, now()))
            added += 1
    session.pop("link_nonce", None)
    if not added:
        raise CollectionError("Couldn't confirm those addresses.")
    _owned_cache.pop(user["id"], None)
    return added


def addresses(user):
    out = [r["address"] for r in query("SELECT address FROM user_linked_addresses WHERE user_id=?", (user["id"],))]
    if user["wallet_address"] and user["wallet_address"] not in out:
        out.append(user["wallet_address"])
    return out


def owned(user, fresh=False):
    """Approved collectibles this player holds right now (checked with the indexer; cached for 5 minutes)."""
    hit = _owned_cache.get(user["id"])
    if hit and hit[0] > time.time() and not fresh:
        return hit[1]
    ids = []
    for a in addresses(user):
        try:
            coins = walletchain.utxos(a)
        except Exception:
            return hit[1] if hit else []
        for c in coins[:200]:
            for iid in walletchain.output_ids(c["txid"], c["vout"]) or []:
                ids.append(iid)
    approved = [i for i in ids if item_info(i)]
    _owned_cache[user["id"]] = (time.time() + 300, approved)
    return approved


def equipped(user):
    r = query("SELECT collectible FROM dogeworld_profiles WHERE user_id=?", (user["id"],), one=True)
    return r["collectible"] if r and r["collectible"] else None


def equip(user, iid):
    if iid is not None and (iid not in owned(user, fresh=True) or (item_info(iid) or {}).get("use") != "wear"):
        raise CollectionError("You don't hold that Doginal (or its collection isn't approved for DogeWorld).")
    execute("INSERT INTO dogeworld_profiles(user_id, display_name, equipped, updated_at, collectible) VALUES (?, '', '{}', ?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET collectible=excluded.collectible, updated_at=excluded.updated_at", (user["id"], now(), iid))


def look_part(user):
    """The collectible part of a player's look, only if they still hold it."""
    iid = equipped(user)
    if not iid or iid not in owned(user):
        return None
    info = item_info(iid)
    if not info or info.get("use") != "wear":
        return None
    return {"key": iid, "spec": {**json.loads(info["recipe"] or "{}"), "image": f"/doginals/content/{iid}",
                                 "name": info["name"] or info["collection"]}}
