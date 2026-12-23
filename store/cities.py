"""DogeWorld cities. Anyone can found a city (a platform fee applies). Only the founder's address can drop land
parcels for it, so nobody can squat someone else's city. 'doge-city' belongs to the house: admins drop its land.

A founded city appears in DogeWorld as its own zone ("city-<slug>"), built from its parcels the same way as Doge City.
"""
import json
import re

from . import collections
from .db import execute, now, query

SLUG = re.compile(r"^[a-z0-9](?:[a-z0-9-]{1,30}[a-z0-9])$")
RESERVED = {"doge-city", "genesis-plaza", "business-district", "marketplace", "dogecoin", "dogecoin-store", "admin", "official"}
ZONE_PREFIX = "city-"


class CityError(Exception):
    pass


def slugify(name):
    return re.sub(r"[^a-z0-9]+", "-", str(name or "").lower()).strip("-")[:32]


def get(slug):
    return query("SELECT * FROM cities WHERE slug=?", (slug,), one=True)


def active():
    return query("SELECT * FROM cities WHERE status='active' ORDER BY is_house DESC, created_at")


def admin_addresses():
    out = set()
    for u in query("SELECT * FROM users WHERE role='admin' AND is_active=1"):
        out.update(collections.addresses(u))
    return out


def can_drop(slug, creator):
    """May this address drop land parcels for this city?"""
    c = get(slug)
    if not c or c["status"] != "active":
        return False
    if c["is_house"]:
        return creator in admin_addresses()
    return c["founder_address"] == creator


def check_found(user, name, founder, description=""):
    """Validate a new city before the fee is paid. Returns the clean payload."""
    name = re.sub(r"[\x00-\x1f<>]", "", str(name or "")).strip()[:40]
    slug = slugify(name)
    if len(name) < 3 or not SLUG.match(slug or "x"):
        raise CityError("Give the city a name of 3 to 32 letters or numbers.")
    if slug in RESERVED or slug.startswith("doge-city"):
        raise CityError("That name is reserved. Pick another.")
    if get(slug):
        raise CityError("A city with that name already exists.")
    founder = str(founder or "")
    if founder not in collections.addresses(user):
        raise CityError("Use the ÐWallet address you linked in your DogeWorld wardrobe. Only that address can drop the city's land.")
    return {"name": name, "slug": slug, "founder": founder,
            "description": re.sub(r"[\x00-\x08<>]", "", str(description or "")).strip()[:300]}


def found(user, payload, fee_txid=None):
    p = check_found(user, payload["name"], payload["founder"], payload.get("description", ""))
    execute("INSERT INTO cities(slug, name, description, founder_address, founder_user_id, fee_txid, created_at) VALUES (?,?,?,?,?,?,?)",
            (p["slug"], p["name"], p["description"], p["founder"], user["id"], fee_txid, now()))
    return get(p["slug"])


def mine(user):
    addrs = set(collections.addresses(user)) if user else set()
    return [c for c in active() if c["founder_address"] in addrs or (c["is_house"] and user and user["role"] == "admin")]


def zones():
    """Founded cities as DogeWorld zones (Doge City is already a built-in zone)."""
    return {ZONE_PREFIX + c["slug"]: {"name": c["name"], "access": "public", "spawn": [0, 0, 14], "max_players": 40, "city": c["slug"]}
            for c in active() if not c["is_house"]}


def city_of_zone(zone):
    if zone == "doge-city":
        return "doge-city"
    if zone.startswith(ZONE_PREFIX) and get(zone[len(ZONE_PREFIX):]):
        return zone[len(ZONE_PREFIX):]
    return None


def snapshot(slug):
    """What's built in a city right now, as a small JSON document the founder can inscribe to keep it on Dogecoin."""
    from . import land
    c = get(slug)
    if not c:
        raise CityError("Unknown city.")
    view = land.city(slug)
    parcels = []
    for p in view["parcels"]:
        row = {"id": p["id"], "x": p["x"], "y": p["y"]}
        if p.get("build"):
            row["build"] = p["build"]
        if p.get("items"):
            row["items"] = [{"slot": i["slot"], "item": i["item"], "size": i["size"], "rot": i["rot"]} for i in p["items"]]
        parcels.append(row)
    return {"p": "dogeworld", "op": "city-snapshot", "city": slug, "name": c["name"],
            "founder": c["founder_address"] or "house", "ts": now(), "parcels": parcels}


def snapshot_bytes(slug):
    return json.dumps(snapshot(slug), separators=(",", ":"), sort_keys=True).encode()
