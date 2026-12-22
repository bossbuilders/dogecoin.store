"""DogeWorld: world items, player inventory, equipped look, and realtime admission tickets.

Rules
* Ownership comes only from (a) starter items, (b) a PAID order whose payment was confirmed on
  the Dogecoin blockchain by payments.check(), or (c) an audited admin grant. Never from a browser.
* What a player looks like in the live world is decided here (equipped items checked against
  inventory) and signed into a short-lived ticket. The realtime server trusts only the ticket.
* No DOGE balances live here. Items are game items, not tokens or investments.
"""
import base64
import hashlib
import hmac
import json
import re
import secrets

from flask import current_app

from .db import get_db, now, query

SLOTS = ("character", "hat", "top", "accessory", "emote")
WEARABLE = ("character", "hat", "top", "accessory")
DEFAULT_LOOK = {"character": "shiba-classic", "top": "exec-suit"}
NAME_RE = re.compile(r"^[\w .\-]{2,20}$")   # letters in any language (é, Ð, ü…), digits, space . - _
TICKET_TTL = 120          # seconds; the client asks for a new one on every (re)connect
ZONES = {
    "genesis-plaza": {"name": "Genesis Plaza", "access": "public", "spawn": [0, 0, 18], "max_players": 60},
    "business-district": {"name": "Business District", "access": "public", "spawn": [0, 0, 10], "max_players": 60},
    "marketplace": {"name": "Marketplace", "access": "public", "spawn": [0, 0, 10], "max_players": 60},
    "doge-city": {"name": "Doge City", "access": "public", "spawn": [0, 0, 14], "max_players": 80},
}


class DogeWorldError(Exception):
    pass


def all_zones():
    """Built-in zones plus every founded city."""
    from . import cities
    return {**ZONES, "doge-city": {**ZONES["doge-city"], "city": "doge-city"}, **cities.zones()}


# ---------- items ----------
def item(key):
    return query("SELECT * FROM dogeworld_items WHERE key=? AND is_active=1", (key,), one=True)


def items(active_only=True):
    rows = query("SELECT i.*, p.slug AS product_slug, p.status AS product_status, p.price_minor, p.price_currency "
                 "FROM dogeworld_items i LEFT JOIN products p ON p.dogeworld_item_key=i.key AND p.status='active' "
                 + ("WHERE i.is_active=1 " if active_only else "") + "ORDER BY i.slot, i.sort_order, i.name")
    return [public_item(r) for r in rows]


def public_item(r):
    d = {"key": r["key"], "name": r["name"], "slot": r["slot"], "rarity": r["rarity"],
         "spec": json.loads(r["spec"] or "{}"), "starter": bool(r["is_starter"])}
    if "product_slug" in r.keys():
        d["for_sale"] = bool(r["product_slug"])
        d["product_url"] = f"/product/{r['product_slug']}" if r["product_slug"] else None
    return d


# ---------- inventory ----------
def owned_keys(user_id):
    rows = query("SELECT key FROM dogeworld_items WHERE is_starter=1 AND is_active=1 "
                 "UNION SELECT item_key FROM dogeworld_inventory WHERE user_id=? AND revoked_at IS NULL", (user_id,))
    return {r[0] for r in rows}


def owns(user_id, key):
    return key in owned_keys(user_id)


def grant(con, user_id, key, source, order_id=None, granted_by=None):
    """Give an item (idempotent). Re-activates a previously revoked row."""
    if source not in ("order", "grant"):
        raise DogeWorldError("bad source")
    if not con.execute("SELECT 1 FROM dogeworld_items WHERE key=?", (key,)).fetchone():
        raise DogeWorldError(f"unknown item {key}")
    con.execute("INSERT INTO dogeworld_inventory(user_id, item_key, source, order_id, granted_by, acquired_at) "
                "VALUES (?,?,?,?,?,?) ON CONFLICT(user_id, item_key) DO UPDATE SET "
                "source=excluded.source, order_id=excluded.order_id, granted_by=excluded.granted_by, "
                "acquired_at=excluded.acquired_at, revoked_at=NULL WHERE dogeworld_inventory.revoked_at IS NOT NULL",
                (user_id, key, source, order_id, granted_by, now()))


def grant_for_order(con, order_id):
    """Called inside the transaction that marks an order PAID. Returns the keys granted.

    Orders without an account (guest checkout) can't receive world items; checkout prevents that,
    and this logs it on the order instead of failing the payment."""
    o = con.execute("SELECT id, user_id FROM orders WHERE id=?", (order_id,)).fetchone()
    keys = [r["dogeworld_item_key"] for r in con.execute(
        "SELECT DISTINCT p.dogeworld_item_key FROM order_items oi JOIN products p ON p.id=oi.product_id "
        "WHERE oi.order_id=? AND p.dogeworld_item_key IS NOT NULL", (order_id,)).fetchall()]
    if not keys:
        return []
    if not o or not o["user_id"]:
        from . import orders
        orders.add_event(order_id, "paid", "DogeWorld items could not be delivered: the order has no account. "
                         "Grant them from Admin once the buyer signs in.", con=con)
        return []
    for k in keys:
        grant(con, o["user_id"], k, "order", order_id=order_id)
    from . import orders
    orders.add_event(order_id, "paid", "DogeWorld items delivered: " + ", ".join(keys), con=con)
    return keys


def revoke_for_order(con, order_id):
    """Refund/cancel: take back items that this order delivered."""
    con.execute("UPDATE dogeworld_inventory SET revoked_at=? WHERE order_id=? AND source='order' AND revoked_at IS NULL",
                (now(), order_id))


def world_items_in_cart(lines):
    return [l for l in lines if l.product["dogeworld_item_key"]]


def cart_problems(lines, user):
    """Checkout rules for world items. Returns a list of messages (empty = OK)."""
    world = world_items_in_cart(lines)
    if not world:
        return []
    if not user or not user["wallet_address"]:
        return ["DogeWorld items go to your player account. Sign in with your Dogecoin wallet before checking out."]
    errs = []
    have = owned_keys(user["id"])
    for l in world:
        if l.product["dogeworld_item_key"] in have:
            errs.append(f"You already own {l.product['title']} in DogeWorld. Remove it from your bag.")
        elif l.quantity > 1:
            errs.append(f"{l.product['title']} is a DogeWorld item: one per player. Set the quantity to 1.")
    return errs


# ---------- profile / look ----------
def profile(user):
    row = query("SELECT * FROM dogeworld_profiles WHERE user_id=?", (user["id"],), one=True)
    equipped = json.loads(row["equipped"]) if row else {}
    name = row["display_name"] if row and row["display_name"] else default_name(user)
    return {"display_name": name, "equipped": sanitize_equipped(user["id"], equipped)}


def default_name(user):
    a = user["wallet_address"] or ""
    return f"Doge {a[1:5]}" if a else (user["name"] or "Doge")[:20]


def sanitize_equipped(user_id, equipped):
    """Keep only owned, active, slot-correct wearables; fill defaults."""
    have = owned_keys(user_id)
    out = dict(DEFAULT_LOOK)
    for slot in WEARABLE:
        k = (equipped or {}).get(slot)
        if k is None:
            if slot in ("hat", "accessory"):
                out.pop(slot, None)
            continue
        if not isinstance(k, str) or k not in have:
            continue
        it = item(k)
        if it and it["slot"] == slot:
            out[slot] = k
    return out


def save_profile(user, display_name=None, equipped=None):
    cur = profile(user)
    name = cur["display_name"]
    if display_name is not None:
        display_name = display_name.strip()
        if not NAME_RE.match(display_name):
            raise DogeWorldError("Names are 2–20 letters, numbers, spaces, dots, dashes or underscores.")
        name = display_name
    eq = cur["equipped"]
    if equipped is not None:
        if not isinstance(equipped, dict):
            raise DogeWorldError("bad equipped")
        have = owned_keys(user["id"])
        for slot, k in equipped.items():
            if slot not in WEARABLE:
                raise DogeWorldError(f"Unknown slot {slot}.")
            if k is not None and k not in have:
                raise DogeWorldError("You don't own that item yet.")
        eq = sanitize_equipped(user["id"], {**eq, **equipped})
    get_db().execute("INSERT INTO dogeworld_profiles(user_id, display_name, equipped, updated_at) VALUES (?,?,?,?) "
                     "ON CONFLICT(user_id) DO UPDATE SET display_name=excluded.display_name, equipped=excluded.equipped,"
                     " updated_at=excluded.updated_at", (user["id"], name, json.dumps(eq, sort_keys=True), now()))
    return {"display_name": name, "equipped": eq}


def full_look(user, equipped):
    """Shop wearables plus the approved Doginal collectible the player holds and wears (if any)."""
    from . import collections
    out = look_specs(equipped)
    try:
        part = collections.look_part(user)
    except Exception:
        part = None
    if part:
        out["collectible"] = part
    return out


def look_specs(equipped):
    """Resolve equipped keys to the visual specs the client renders."""
    out = {}
    for slot, k in equipped.items():
        it = item(k)
        if it:
            out[slot] = {"key": k, "spec": json.loads(it["spec"] or "{}")}
    return out


# ---------- realtime tickets ----------
def _secret():
    s = current_app.config.get("DOGEWORLD_TICKET_SECRET")
    if not s:
        raise DogeWorldError("Live DogeWorld isn't configured (DOGEWORLD_TICKET_SECRET).")
    return s.encode()


def _b64(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def public_player_id(user_id):
    """Stable id other players see; doesn't reveal the account id or wallet address."""
    return "p" + hmac.new(_secret(), f"pid:{user_id}".encode(), hashlib.sha256).hexdigest()[:12]


def _fight_card(user_id):
    from . import fightclub
    f = fightclub.fighter(user_id)
    return {"rating": f["rating"], "wins": f["wins"], "losses": f["losses"], "champion": f["champion"]}


def _games_card(user_id):
    from . import games
    return games.card(user_id)


def _games_open():
    from . import games
    return [{"key": g["key"], "ranked": g["ranked"]} for g in games.public_games()]


def issue_ticket(user, zone):
    """HMAC-SHA256 ticket: base64url(json).base64url(sig). Verified by dogeworld/realtime/server.mjs."""
    if zone not in all_zones():
        raise DogeWorldError("Unknown zone.")
    p = profile(user)
    emotes = sorted(k for k in owned_keys(user["id"]) if (it := item(k)) and it["slot"] == "emote")
    body = {
        "v": 1, "uid": user["id"], "pid": public_player_id(user["id"]),
        "name": p["display_name"], "look": full_look(user, p["equipped"]), "emotes": emotes,
        "zone": zone, "role": user["role"], "exp": now() + TICKET_TTL, "nonce": secrets.token_urlsafe(9),
        "fight": _fight_card(user["id"]),
        "games": _games_card(user["id"]),
        "games_open": _games_open(),
    }
    raw = json.dumps(body, separators=(",", ":"), sort_keys=True, ensure_ascii=False).encode()
    sig = hmac.new(_secret(), raw, hashlib.sha256).digest()
    return _b64(raw) + "." + _b64(sig), body


def verify_ticket(ticket):
    """Python twin of the server's check (used by tests and admin tools)."""
    try:
        a, b = ticket.split(".")
        raw = base64.urlsafe_b64decode(a + "=" * (-len(a) % 4))
        sig = base64.urlsafe_b64decode(b + "=" * (-len(b) % 4))
    except (ValueError, AttributeError):
        return None
    if not hmac.compare_digest(sig, hmac.new(_secret(), raw, hashlib.sha256).digest()):
        return None
    body = json.loads(raw)
    return body if body.get("exp", 0) >= now() else None
