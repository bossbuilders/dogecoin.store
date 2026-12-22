"""DogeWorld land: parcels come from land drops (each parcel is a Doginal with {"p":"dogeworld","op":"land",...}).
Whoever holds the parcel's Doginal (per the indexer) owns the plot and can build on it. Builds are kept here; the
parcel itself is never touched, so selling the Doginal hands the plot (and what's on it) to the buyer."""
import json
import re
import time

from . import collections, walletchain
from .db import execute, now, query

STYLES = ("cottage", "shop", "tower", "garden")
SIZES = ("small", "medium", "large")
FRONT = (6, 7, 8)                     # slots in front of a building (3x3 grid, row 2 = street side)
COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
OWNER_TTL = 300
_owner = {}                          # inscription id -> (until, address)


class LandError(Exception):
    pass


def _parcel_rows(city):
    rows = query("SELECT i.inscription_id, i.attrs, l.public_id, l.status, l.kind, l.price_koinu, l.seller_address, l.buyer_address, l.id AS lid, d.slug, "
                 "d.creator_address FROM drop_items i JOIN drops d ON d.id=i.drop_id LEFT JOIN doginal_listings l ON l.id=i.listing_id "
                 "WHERE d.utility='land' AND d.status IN ('live','ended')")
    from . import cities
    c = cities.get(city)
    out = []
    for r in rows:
        a = json.loads(r["attrs"] or "{}")
        if (a.get("city") or "doge-city") != city:
            continue
        if c and not c["is_house"] and r["creator_address"] != c["founder_address"]:
            continue                                   # only the founder's own land counts in a founded city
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
    placed = {}
    for it in query("SELECT li.*, u.wallet_address FROM land_items li LEFT JOIN users u ON u.id=li.user_id"):
        placed.setdefault(it["parcel_id"], []).append(it)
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
        items = []
        if not unsold and o and iid in placed:
            for it in placed[iid]:
                u = query("SELECT * FROM users WHERE id=?", (it["user_id"],), one=True)
                held = set(collections.addresses(u)) if u else set()
                if o in held and owner_of(it["item_id"]) in held:      # the plot and the item are still theirs (few items: always checked)
                    items.append({"slot": it["slot"], "item": it["item_id"], "size": it["size"], "rot": it["rot"],
                                  "kind": _kind(it["item_id"]), "src": f"/doginals/content/{it['item_id']}"})
        parcels.append({
            "items": items,
            "id": iid, "x": a["x"], "y": a["y"], "tier": a.get("tier") or "regular", "drop": r["slug"], "sale": sale,
            "owner": None if unsold or not o else {"name": names.get(o) or (o[:5] + "…" + o[-4:]), "me": o in mine},
            "build": {"style": b["style"], "color": b["color"], "title": b["title"]} if b and not unsold else None,
        })
    return {"city": name, "parcels": parcels}


def build(user, iid, style, color, title, dry_run=False):
    if style not in STYLES or not COLOR.match(str(color or "")):
        raise LandError("Pick a building and a colour.")
    title = re.sub(r"[\x00-\x1f<>]", "", str(title or ""))[:32].strip()
    if not query("SELECT 1 FROM drop_items i JOIN drops d ON d.id=i.drop_id WHERE i.inscription_id=? AND d.utility='land'", (iid,), one=True):
        raise LandError("That isn't a DogeWorld parcel.")
    _owner.pop(iid, None)
    o = owner_of(iid)
    if not o or o not in collections.addresses(user):
        raise LandError("Only the parcel's owner can build on it. Link the ÐWallet that holds it in your wardrobe.")
    if dry_run:
        return {"id": iid, "style": style, "color": color.lower(), "title": title}
    execute("INSERT INTO land_builds(inscription_id, style, color, title, user_id, updated_at) VALUES (?,?,?,?,?,?) "
            "ON CONFLICT(inscription_id) DO UPDATE SET style=excluded.style, color=excluded.color, title=excluded.title, "
            "user_id=excluded.user_id, updated_at=excluded.updated_at", (iid, style, color.lower(), title, user["id"], now()))


# ---------- placing approved Doginals on a plot ----------
_kinds = {}


def _kind(iid):
    if iid in _kinds:
        return _kinds[iid]
    try:
        ct = (walletchain.inscription(iid) or {}).get("content_type") or ""
    except Exception:
        ct = ""
    ct = ct.split(";")[0].strip().lower()
    k = "model" if ct == "model/gltf-binary" else "image" if ct.startswith("image/") else None
    if k:
        _kinds[iid] = k                 # an inscription's content never changes
    return k


def placeables(user):
    """Approved 'place' Doginals this player holds, and where they are placed now."""
    out = []
    where = {r["item_id"]: r for r in query("SELECT * FROM land_items WHERE user_id=?", (user["id"],))}
    for iid in collections.owned(user):
        info = collections.item_info(iid) or {}
        if info.get("use") != "place":
            continue
        w = where.get(iid)
        out.append({"id": iid, "name": info.get("name") or info.get("collection"), "collection": info.get("collection"),
                    "kind": _kind(iid), "image": f"/doginals/content/{iid}",
                    "placed": {"parcel": w["parcel_id"], "slot": w["slot"]} if w else None})
    return out


def _my_parcel(user, parcel):
    if not query("SELECT 1 FROM drop_items i JOIN drops d ON d.id=i.drop_id WHERE i.inscription_id=? AND d.utility='land'", (parcel,), one=True):
        raise LandError("That isn't a DogeWorld parcel.")
    _owner.pop(parcel, None)
    o = owner_of(parcel)
    if not o or o not in collections.addresses(user):
        raise LandError("Only the parcel's owner can place things on it.")


def place(user, parcel, slot, item, size="medium", rot=0, dry_run=False):
    try:
        slot, rot = int(slot), int(rot) % 4
    except (TypeError, ValueError):
        raise LandError("Pick a spot.")
    if not 0 <= slot <= 8 or size not in SIZES:
        raise LandError("Pick a spot and a size.")
    _my_parcel(user, parcel)
    if query("SELECT 1 FROM land_builds WHERE inscription_id=?", (parcel,), one=True) and slot not in FRONT:
        raise LandError("With a building on the plot, items go in the front row.")
    if item not in [p["id"] for p in placeables(user)]:
        raise LandError("You don't hold that Doginal, or its collection isn't approved for placing.")
    if not _kind(item):
        raise LandError("Only pictures and small 3D models (.glb) can be placed.")
    if dry_run:
        return {"parcel": parcel, "slot": slot, "item": item, "size": size, "rot": rot}
    execute("DELETE FROM land_items WHERE item_id=? OR (parcel_id=? AND slot=?)", (item, parcel, slot))
    execute("INSERT INTO land_items(parcel_id, slot, item_id, size, rot, user_id, updated_at) VALUES (?,?,?,?,?,?,?)",
            (parcel, slot, item, size, rot, user["id"], now()))


def unplace(user, parcel, slot):
    _my_parcel(user, parcel)
    execute("DELETE FROM land_items WHERE parcel_id=? AND slot=?", (parcel, int(slot)))
