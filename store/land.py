"""DogeWorld land: parcels come from land drops (each parcel is a Doginal with {"p":"dogeworld","op":"land",...}).
Whoever holds the parcel's Doginal (per the indexer) owns the plot and can build on it. Builds are kept here; the
parcel itself is never touched, so selling the Doginal hands the plot (and what's on it) to the buyer."""
import json
import re
import time

from . import collections, walletchain
from .db import execute, now, query

STYLES = ("cottage", "shop", "tower", "garden")
COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
OWNER_TTL = 300
_owner = {}                          # inscription id -> (until, address)


class LandError(Exception):
    pass


def _parcel_rows(city):
    rows = query("SELECT i.inscription_id, i.attrs, l.public_id, l.status, l.kind, l.price_koinu, l.seller_address, l.buyer_address, l.id AS lid, d.slug "
                 "FROM drop_items i JOIN drops d ON d.id=i.drop_id LEFT JOIN doginal_listings l ON l.id=i.listing_id "
                 "WHERE d.utility='land' AND d.status IN ('live','ended')")
    out = []
    for r in rows:
        a = json.loads(r["attrs"] or "{}")
        if (a.get("city") or "doge-city") == city:
            out.append((r, a))
    return out


def owner_of(iid, budget=None):
    """Current holder of a parcel (cached). budget: a list with one int, the lookups still allowed in this request."""
    hit = _owner.get(iid)
    if hit and hit[0] > time.time():
        return hit[1]
    if budget is not None:
        if budget[0] <= 0:
            return hit[1] if hit else None
        budget[0] -= 1
    try:
        meta = walletchain.inscription(iid) or {}
    except Exception:
        meta = {}
    addr = meta.get("address") if isinstance(meta.get("address"), str) else None
    if addr:
        _owner[iid] = (time.time() + OWNER_TTL, addr)
    return addr or (hit[1] if hit else None)


def _names(addresses):
    """Address -> DogeWorld display name, for players who signed in with or linked that address."""
    if not addresses:
        return {}
    qs = ",".join("?" * len(addresses))
    from .dogeworld import default_name
    rows = query(f"SELECT u.wallet_address AS a, u.id AS uid FROM users u WHERE u.wallet_address IN ({qs}) "
                 f"UNION SELECT l.address AS a, l.user_id AS uid FROM user_linked_addresses l WHERE l.address IN ({qs})", tuple(addresses) * 2)
    out = {}
    for r in rows:
        p = query("SELECT display_name FROM dogeworld_profiles WHERE user_id=?", (r["uid"],), one=True)
        u = query("SELECT * FROM users WHERE id=?", (r["uid"],), one=True)
        out[r["a"]] = (p["display_name"] if p and p["display_name"] else default_name(u)) if u else None
    return {a: n for a, n in out.items() if n}


def city(name, user=None):
    rows = _parcel_rows(name)
    budget = [60]                                    # refresh at most 60 owners per request from the indexer; the rest fill in over time
    mine = set(collections.addresses(user)) if user else set()
    builds = {b["inscription_id"]: b for b in query("SELECT * FROM land_builds")}
    tops = {r["listing_id"]: r["m"] for r in query("SELECT listing_id, MAX(amount_koinu) m FROM doginal_bids WHERE status='active' GROUP BY listing_id")}
    # who holds each parcel: the indexer when it has answered, else what the drop's own sale says (buyer, or still the creator)
    owners = {}
    for r, _ in rows:
        o = owner_of(r["inscription_id"], budget)
        owners[r["inscription_id"]] = o or (r["buyer_address"] if r["status"] == "sold" else r["seller_address"])
    names = _names([a for a in owners.values() if a])
    parcels = []
    for r, a in rows:
        iid = r["inscription_id"]
        sale = None
        if r["status"] == "active":
            sale = {"listing": r["public_id"], "kind": r["kind"], "price_koinu": r["price_koinu"], "top_bid_koinu": tops.get(r["lid"])}
        o = owners.get(iid)
        unsold = sale is not None or (o and o == r["seller_address"] and r["status"] != "sold")
        b = builds.get(iid)
        parcels.append({
            "id": iid, "x": a["x"], "y": a["y"], "tier": a.get("tier") or "regular", "drop": r["slug"], "sale": sale,
            "owner": None if unsold or not o else {"name": names.get(o) or (o[:5] + "…" + o[-4:]), "me": o in mine},
            "build": {"style": b["style"], "color": b["color"], "title": b["title"]} if b and not unsold else None,
        })
    return {"city": name, "parcels": parcels}


def build(user, iid, style, color, title):
    if style not in STYLES or not COLOR.match(str(color or "")):
        raise LandError("Pick a building and a colour.")
    title = re.sub(r"[\x00-\x1f<>]", "", str(title or ""))[:32].strip()
    if not query("SELECT 1 FROM drop_items i JOIN drops d ON d.id=i.drop_id WHERE i.inscription_id=? AND d.utility='land'", (iid,), one=True):
        raise LandError("That isn't a DogeWorld parcel.")
    _owner.pop(iid, None)
    o = owner_of(iid)
    if not o or o not in collections.addresses(user):
        raise LandError("Only the parcel's owner can build on it. Link the ÐWallet that holds it in your wardrobe.")
    execute("INSERT INTO land_builds(inscription_id, style, color, title, user_id, updated_at) VALUES (?,?,?,?,?,?) "
            "ON CONFLICT(inscription_id) DO UPDATE SET style=excluded.style, color=excluded.color, title=excluded.title, "
            "user_id=excluded.user_id, updated_at=excluded.updated_at", (iid, style, color.lower(), title, user["id"], now()))
