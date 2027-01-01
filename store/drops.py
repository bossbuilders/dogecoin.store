"""Drops: a creator sells a set of their Doginals on a schedule, as auctions or fixed-price mints.

  * The spec (name, sale type, price, start, length, per-wallet cap, what it is in DogeWorld) belongs to the creator:
    every save is signed with the address that holds the items. Anything can change until the drop goes live;
    after that only the description (so buyers can trust what they bid on).
  * Going live = ÐWallet signs a listing for every item (the same signed listings the marketplace uses). The Doginals
    stay in the creator's vault until someone pays; each sale moves the Doginal and the DOGE in one transaction.
  * Buying and bidding open at the start time; the per-wallet cap is checked on every purchase.
  * Ownership after the drop always comes from the chain (the indexer), so resales anywhere are reflected.
"""
import hashlib
import hmac
import json
import random
import re
import time

from flask import current_app

from . import doginals, walletchain
from .db import execute, now, query
from .doge import is_p2pkh
from .dogecrypto import verify_message

KINDS = ("fixed", "english")
DRAWS = ("random", "pick")
UTILITIES = ("art", "land", "wearable", "character")
MAX_ITEMS = 1000
_reserved = {}                                     # listing id -> until (a random draw holds a piece for 2 minutes)


class DropError(Exception):
    pass


def canon(obj):
    return json.dumps(obj, separators=(",", ":"), sort_keys=True)


def save_hash(spec, items):
    return hashlib.sha256(canon({"spec": spec, "items": [i["inscription"] for i in items]}).encode()).hexdigest()


def message(obj):
    return "DOGE-ACTION:v1\n" + canon(obj)


def _auth(address, obj, ts, sig):
    try:
        ts = int(ts)
    except (TypeError, ValueError):
        raise DropError("Couldn't confirm it's you.")
    if abs(now() - ts) > 600 or not verify_message(address, message({**obj, "ts": ts}), str(sig or "")):
        raise DropError("Couldn't confirm it's you.")


def _slugify(name):
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "drop"
    base, n = s, 2
    while query("SELECT 1 FROM drops WHERE slug=?", (s,), one=True):
        s, n = f"{base}-{n}", n + 1
    return s


def clean_spec(raw):
    if not isinstance(raw, dict):
        raise DropError("Missing the drop's details.")
    try:
        spec = {
            "name": str(raw.get("name") or "").strip()[:80],
            "description": str(raw.get("description") or "").strip()[:2000],
            "kind": str(raw.get("kind") or "fixed"),
            "draw": str(raw.get("draw") or "random"),
            "price_koinu": int(raw.get("price_koinu")),
            "duration_secs": int(raw.get("duration_secs") or 172800),
            "per_wallet": int(raw.get("per_wallet") or 0),
            "starts_at": int(raw.get("starts_at")),
            "utility": str(raw.get("utility") or "art"),
            "cover": str(raw.get("cover") or "")[:80],
        }
    except (TypeError, ValueError):
        raise DropError("Check the price and start time.")
    if not spec["name"]:
        raise DropError("Give the drop a name.")
    if spec["kind"] not in KINDS or spec["draw"] not in DRAWS or spec["utility"] not in UTILITIES:
        raise DropError("Unknown sale type.")
    if not 1_000_000 <= spec["price_koinu"] <= 10_000_000 * 100_000_000:
        raise DropError("Prices go from 0.01 DOGE to 10,000,000 DOGE.")
    if spec["kind"] == "english" and not 600 <= spec["duration_secs"] <= 14 * 86400:
        raise DropError("Auctions run from 10 minutes to 14 days.")
    if not 0 <= spec["per_wallet"] <= 1000:
        raise DropError("Per-wallet limit must be 0 (no limit) to 1000.")
    return spec


def _land_attrs(iid):
    got = walletchain.content(iid)
    try:
        d = json.loads(got[1]) if got else None
    except ValueError:
        d = None
    if not (isinstance(d, dict) and d.get("p") == "dogeworld" and d.get("op") == "land"
            and isinstance(d.get("x"), int) and isinstance(d.get("y"), int)):
        raise DropError(f"{iid[:10]}… isn't a DogeWorld land parcel.")
    return {k: d[k] for k in ("city", "x", "y", "tier", "district") if k in d}


def save(body):
    """Create or edit a drop (signed by the address that holds every item). Returns the slug."""
    creator = str(body.get("creator") or "")
    if not is_p2pkh(creator):
        raise DropError("Bad creator address.")
    spec = clean_spec(body.get("spec"))
    items = body.get("items")
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_ITEMS:
        raise DropError(f"A drop has 1 to {MAX_ITEMS} Doginals.")
    items = [{"inscription": str(i.get("inscription") or ""), "outpoint": str(i.get("outpoint") or "")} for i in items if isinstance(i, dict)]
    if len({i["inscription"] for i in items}) != len(items):
        raise DropError("The same Doginal is in the drop twice.")
    slug = str(body.get("slug") or "")
    _auth(creator, {"action": "drop.save", "creator": creator, "slug": slug, "hash": save_hash(spec, items)}, body.get("ts"), body.get("sig"))
    row = query("SELECT * FROM drops WHERE slug=?", (slug,), one=True) if slug else None
    if slug and not row:
        raise DropError("That drop doesn't exist.")
    if row and row["creator_address"] != creator:
        raise DropError("That drop belongs to another address.")
    if row and row["status"] != "draft":
        same = {k: (row["cover_iid"] or "") if k == "cover" else row[k] for k in spec if k != "description"}
        if any(same[k] != spec[k] for k in same):
            raise DropError("This drop is live: only its description can change now.")
        execute("UPDATE drops SET description=?, updated_at=? WHERE id=?", (spec["description"], now(), row["id"]))
        return row["slug"]
    if spec["starts_at"] < now() - 60:
        raise DropError("Pick a start time in the future (or now).")
    checked = []
    for n, it in enumerate(items, 1):                   # every item must be on its coin, at the creator's address
        try:
            doginals._check_owner(it["inscription"], it["outpoint"], creator)
        except doginals.MarketError as e:
            raise DropError(f"{it['inscription'][:10]}…: {e}")
        attrs = _land_attrs(it["inscription"]) if spec["utility"] == "land" else {}
        checked.append((it, n, attrs))
    if spec["utility"] == "land":
        spots = [(a.get("city") or "doge-city", a["x"], a["y"]) for _, _, a in checked]
        if len(set(spots)) != len(spots):
            raise DropError("Two parcels have the same spot.")
        from . import cities
        for name in sorted({c for c, _, _ in spots}):
            if not cities.can_drop(name, creator):
                c = cities.get(name)
                raise DropError(f"“{name}” isn't a city you founded. Found it in DogeWorld first (Travel → Found a city), "
                                "then drop its land from the founder's address." if not c or not c["is_house"] else
                                "Doge City's land is dropped by Dogecoin.Store only.")
        taken = {(r["c"], r["x"], r["y"]) for r in _taken_spots({c for c, _, _ in spots}, slug)}
        if any(sp in taken for sp in spots):
            raise DropError("Some of these parcels' spots are already in another land drop for this city.")
    if row:
        did = row["id"]
        execute("UPDATE drops SET name=?, description=?, cover_iid=?, kind=?, draw=?, price_koinu=?, duration_secs=?, per_wallet=?, "
                "starts_at=?, utility=?, updated_at=? WHERE id=?",
                (spec["name"], spec["description"], spec["cover"] or None, spec["kind"], spec["draw"], spec["price_koinu"],
                 spec["duration_secs"], spec["per_wallet"], spec["starts_at"], spec["utility"], now(), did))
        # sales signed for the earlier version (another price, or a piece that's been taken out) must not stay open
        execute("UPDATE doginal_listings SET status='hidden', updated_at=? WHERE drop_id=? AND status='active'", (now(), did))
        execute("DELETE FROM drop_items WHERE drop_id=?", (did,))
    else:
        slug = _slugify(spec["name"])
        did = execute("INSERT INTO drops(slug, creator_address, name, description, cover_iid, kind, draw, price_koinu, duration_secs, "
                      "per_wallet, starts_at, utility, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (slug, creator, spec["name"], spec["description"], spec["cover"] or None, spec["kind"], spec["draw"],
                       spec["price_koinu"], spec["duration_secs"], spec["per_wallet"], spec["starts_at"], spec["utility"],
                       now(), now())).lastrowid
    for it, n, attrs in checked:
        execute("INSERT INTO drop_items(drop_id, inscription_id, outpoint, number, attrs) VALUES (?,?,?,?,?)",
                (did, it["inscription"], it["outpoint"], n, canon(attrs)))
    return slug


def _taken_spots(city_names, own_slug):
    out = []
    for r in query("SELECT i.attrs, d.slug FROM drop_items i JOIN drops d ON d.id=i.drop_id WHERE d.utility='land' "
                   "AND d.status IN ('draft','live','ended')"):
        if r["slug"] == own_slug:
            continue
        a = json.loads(r["attrs"] or "{}")
        c = a.get("city") or "doge-city"
        if c in city_names and "x" in a and "y" in a:
            out.append({"c": c, "x": a["x"], "y": a["y"]})
    return out


def add_listings(slug, listings):
    """Go live: the creator's signed listings for the drop's items (in batches)."""
    d = query("SELECT * FROM drops WHERE slug=?", (slug,), one=True)
    if not d:
        raise DropError("That drop doesn't exist.")
    if not isinstance(listings, list) or not 1 <= len(listings) <= 100:
        raise DropError("Send 1 to 100 listings at a time.")
    done = []
    for body in listings:
        if not isinstance(body, dict) or body.get("seller") != d["creator_address"]:
            raise DropError("Listings must come from the drop's creator.")
        try:
            pid = doginals.create_listing(body, drop=d)
        except doginals.MarketError as e:
            raise DropError(f"{str(body.get('inscription'))[:10]}…: {e}")
        lid = query("SELECT id FROM doginal_listings WHERE public_id=?", (pid,), one=True)["id"]
        execute("UPDATE drop_items SET listing_id=? WHERE drop_id=? AND inscription_id=?", (lid, d["id"], body.get("inscription")))
        done.append(pid)
    left = query("SELECT COUNT(*) n FROM drop_items WHERE drop_id=? AND listing_id IS NULL", (d["id"],), one=True)["n"]
    if not left and d["status"] == "draft":
        execute("UPDATE drops SET status='live', updated_at=? WHERE id=?", (now(), d["id"]))
    return done, left


def cancel(slug, creator, ts, sig):
    d = query("SELECT * FROM drops WHERE slug=?", (slug,), one=True)
    if not d or d["creator_address"] != creator:
        raise DropError("Not your drop.")
    _auth(creator, {"action": "drop.cancel", "slug": slug}, ts, sig)
    if d["status"] == "live" and now() >= d["starts_at"]:
        raise DropError("This drop has started. Hide single listings from ÐWallet instead.")
    execute("UPDATE doginal_listings SET status='hidden', updated_at=? WHERE drop_id=? AND status='active'", (now(), d["id"]))
    execute("UPDATE drops SET status='cancelled', updated_at=? WHERE id=?", (now(), d["id"]))


# ---------- reading ----------
def items(d):
    rows = query("SELECT i.*, l.public_id, l.status AS lstatus, l.price_koinu, l.ends_at, l.kind AS lkind, l.buyer_address "
                 "FROM drop_items i LEFT JOIN doginal_listings l ON l.id=i.listing_id WHERE i.drop_id=? ORDER BY i.number", (d["id"],))
    tops = {r["listing_id"]: r["m"] for r in query(
        "SELECT listing_id, MAX(amount_koinu) m FROM doginal_bids WHERE status='active' AND listing_id IN "
        "(SELECT listing_id FROM drop_items WHERE drop_id=? AND listing_id IS NOT NULL) GROUP BY listing_id", (d["id"],))}
    out = []
    for r in rows:
        out.append({"n": r["number"], "inscription": r["inscription_id"], "attrs": json.loads(r["attrs"] or "{}"),
                    "listing": r["public_id"], "status": r["lstatus"] or "unlisted", "top_bid_koinu": tops.get(r["listing_id"]),
                    "ends_at": r["ends_at"]})
    return out


def public(d, with_items=True):
    its = items(d) if with_items else []
    sold = sum(1 for i in its if i["status"] == "sold") if with_items else query(
        "SELECT COUNT(*) n FROM doginal_listings WHERE drop_id=? AND status='sold'", (d["id"],), one=True)["n"]
    supply = len(its) if with_items else query("SELECT COUNT(*) n FROM drop_items WHERE drop_id=?", (d["id"],), one=True)["n"]
    t = now()
    phase = ("cancelled" if d["status"] == "cancelled" else "draft" if d["status"] == "draft" else "upcoming" if t < d["starts_at"]
             else "ended" if (d["kind"] == "english" and t >= d["starts_at"] + d["duration_secs"]) or sold >= supply else "live")
    out = {k: d[k] for k in ("slug", "name", "description", "kind", "draw", "price_koinu", "duration_secs", "per_wallet",
                             "starts_at", "utility", "status", "creator_address")}
    # never went live: only its creator sees it
    out["private"] = d["status"] == "draft" or d["status"] == "cancelled" and not query(
        "SELECT 1 FROM drop_items WHERE drop_id=? AND listing_id IS NOT NULL LIMIT 1", (d["id"],), one=True)
    out.update({"cover": d["cover_iid"], "supply": supply, "sold": sold, "phase": phase,
                "ends_at": d["starts_at"] + d["duration_secs"] if d["kind"] == "english" else None, "fee_bps": doginals.fee_bps()})
    if with_items:
        out["items"] = its
    return out


def get(slug, with_items=True):
    d = query("SELECT * FROM drops WHERE slug=?", (slug,), one=True)
    return public(d, with_items) if d else None


def preview_token(slug):
    """Opens one draft. Its creator gets it after signing, and can pass the link on."""
    key = (current_app.config.get("SECRET_KEY") or "").encode()
    return hmac.new(key, f"drop-preview:{slug}".encode(), hashlib.sha256).hexdigest()[:32]


def visible(slug, token=None):
    """The drop, if it's public or the preview code is right. Names are easy to guess, so a draft's address isn't a secret."""
    d = get(slug)
    if d and d["private"] and not hmac.compare_digest(str(token or "").encode(), preview_token(slug).encode()):
        return None
    return d


def mine(body):
    creator = str(body.get("creator") or "")
    if not is_p2pkh(creator):
        raise DropError("Bad creator address.")
    _auth(creator, {"action": "drop.list", "creator": creator}, body.get("ts"), body.get("sig"))
    return [{**d, "preview": preview_token(d["slug"])} for d in by_creator(creator)]


def listing_all(include_drafts=False):
    rows = query("SELECT * FROM drops WHERE status IN ('live'" + (",'draft'" if include_drafts else "") + ") ORDER BY starts_at DESC LIMIT 100")
    return [public(d, with_items=False) for d in rows]


def by_creator(address):
    return [public(d, with_items=False) for d in query("SELECT * FROM drops WHERE creator_address=? ORDER BY id DESC", (address,))]


def draw(slug):
    """Random draw for fixed-price drops: hold one unsold piece for 2 minutes and return its listing id."""
    d = query("SELECT * FROM drops WHERE slug=? AND status='live'", (slug,), one=True)
    if not d or d["kind"] != "fixed":
        raise DropError("This drop doesn't have a mint.")
    if now() < d["starts_at"]:
        raise DropError("The mint hasn't started yet.")
    t = time.time()
    for k in [k for k, v in _reserved.items() if v < t]:
        _reserved.pop(k, None)
    ids = [r["public_id"] for r in query("SELECT public_id FROM doginal_listings WHERE drop_id=? AND status='active'", (d["id"],))]
    free = [i for i in ids if i not in _reserved]
    if not free:
        raise DropError("Sold out." if not ids else "Everything left is being minted right now. Try again in a minute.")
    pick = random.SystemRandom().choice(free)
    _reserved[pick] = t + 120
    return pick
