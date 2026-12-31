"""Export today's DogeWorld (cities and their land parcels, plus what's built on them) as the starting state of the
ÐWorld Engine. Read-only: nothing in the store changes.

The output has three parts:
  geography       places for the genesis record (world, nation, region, cities)
  districts       unsigned `geo` records, one per district: the issuer signs and inscribes them after genesis
  builds          today's buildings and placed items, kept for phase 2 (construction) to import
"""
import json
import re

from .db import query

WORLD, NATION, REGION = "dogeworld", "genesis", "genesis-coast"
MAX_PARCELS = 300  # keeps each district record well under the 30 KB limit


def _slug(s):
    s = re.sub(r"[^a-z0-9-]+", "-", (s or "").lower()).strip("-")
    return s[:40] or "place"


def export():
    from . import cities, land
    geography = [
        {"level": "world", "id": WORLD, "name": "DogeWorld"},
        {"level": "nation", "id": NATION, "parent": WORLD, "name": "Genesis"},
        {"level": "region", "id": REGION, "parent": NATION, "name": "Genesis Coast"},
    ]
    districts, used = [], set()
    rows = query("SELECT slug, name, founder_address, is_house FROM cities WHERE status='active' ORDER BY id")
    for c in rows:
        cid = _slug(c["slug"])
        geography.append({"level": "city", "id": cid, "parent": REGION, "name": c["name"][:60]})
        by_tier = {}
        for r, a in land._parcel_rows(c["slug"]):
            iid = r["inscription_id"]
            if iid in used:
                continue
            used.add(iid)
            by_tier.setdefault(_slug(a.get("tier") or "parcels"), []).append((a.get("y", 0), a.get("x", 0), iid))
        for tier in sorted(by_tier):
            ids = [i for _, _, i in sorted(by_tier[tier])]
            for k in range(0, len(ids), MAX_PARCELS):
                part = k // MAX_PARCELS
                did = _slug(f"{cid}-{tier}" + (f"-{part + 1}" if part else ""))
                name = f"{c['name'][:40]} {tier.replace('-', ' ').title()}" + (f" {part + 1}" if part else "")
                districts.append({"p": "dawg", "v": 1, "op": "geo", "world": WORLD, "level": "district", "id": did, "parent": cid,
                                  "name": name[:60], "parcels": ids[k:k + MAX_PARCELS]})
    builds = [dict(r) for r in query("SELECT * FROM land_builds ORDER BY inscription_id")]
    items = [dict(r) for r in query("SELECT * FROM land_items ORDER BY parcel_id, slot")]
    return {"geography": geography, "districts": districts, "builds": builds, "placed_items": items}


def export_json():
    return json.dumps(export(), indent=1, sort_keys=True, default=str)
