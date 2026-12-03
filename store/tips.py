"""Tip jar: non-custodial tips straight to a dedicated Dogecoin address.

* Any wallet can tip by sending any amount to the tip address. Those show as anonymous tips.
* To attach a name and a note, the tipper gets a unique amount (their tip plus a matching code
  under 0.001 DOGE, the same scheme as order payments). The receipt with that exact amount
  carries their name and note.
* The tip wall is built from the blockchain only. Each (txid, vout) is one tip, ever. Change
  coming back to the tip address (a tx that also spends from it) is never counted.
* The chain is read at most every SYNC_EVERY seconds, so explorers aren't hammered.
"""
import hashlib
import math
import re
import secrets

from . import chain, money, settings
from .db import get_db, now, query, transaction  # noqa: F401  (now/query used by views)
from .doge import is_address

MATCH_CODE_MAX = 99_999
INTENT_TTL = 30 * 60
CLOCK_SKEW = 600
SYNC_EVERY = 20           # seconds between chain reads while someone is waiting on a tip
SYNC_EVERY_IDLE = 300     # background timer cadence
NAME_MAX, NOTE_MAX = 40, 140
MIN_TIP_KOINU = money.KOINU  # 1 DOGE
MAX_TIP_KOINU = 10_000_000 * money.KOINU
_CTRL = re.compile(r"[\x00-\x1f\x7f]")


class TipError(Exception):
    pass


def address():
    a = (settings.get("tip_address") or "").strip()
    return a if a and is_address(a) else None


def presets():
    out = []
    for part in (settings.get("tip_presets") or "").split(","):
        try:
            k = money.parse_doge(part)
        except Exception:
            continue
        if MIN_TIP_KOINU <= k <= MAX_TIP_KOINU and k not in out:
            out.append(k)
    return out[:6] or [10 * money.KOINU, 42 * money.KOINU, 69 * money.KOINU]


def clean(text, limit):
    return _CTRL.sub(" ", (text or "")).strip()[:limit]


def create_intent(amount_koinu, name="", note="", user=None):
    addr = address()
    if not addr:
        raise TipError("The tip jar isn't set up yet.")
    if not (MIN_TIP_KOINU <= amount_koinu <= MAX_TIP_KOINU):
        raise TipError("Tips start at Ð1.")
    con = get_db()
    t = now()
    with transaction(con):
        taken = {r["amount_koinu"] for r in con.execute(
            "SELECT amount_koinu FROM tip_intents WHERE address=? AND status='open' AND expires_at > ?", (addr, t - CLOCK_SKEW))}
        for _ in range(50):
            amount = amount_koinu + secrets.randbelow(MATCH_CODE_MAX) + 1
            if amount not in taken:
                break
        else:
            raise TipError("The tip jar is busy. Try again in a minute.")
        token = secrets.token_urlsafe(18)
        con.execute("INSERT INTO tip_intents(token, address, amount_koinu, name, note, user_id, wallet_address, created_at, expires_at)"
                    " VALUES (?,?,?,?,?,?,?,?,?)",
                    (token, addr, amount, clean(name, NAME_MAX), clean(note, NOTE_MAX), user["id"] if user else None,
                     user["wallet_address"] if user else None, t, t + INTENT_TTL))
    return intent(token)


def intent(token):
    return query("SELECT * FROM tip_intents WHERE token=?", (token,), one=True)


def sync(force=False, min_interval=SYNC_EVERY):
    """Read the tip address from the chain and record new tips. Returns number of new tips.
    Raises chain.ChainError if the chain can't be read."""
    addr = address()
    if not addr:
        return 0
    con = get_db()
    t = now()
    last = con.execute("SELECT last_sync_at FROM tip_sync WHERE address=?", (addr,)).fetchone()
    if not force and last and t - last["last_sync_at"] < min_interval:
        return 0
    con.execute("INSERT INTO tip_sync(address, last_sync_at) VALUES (?,?) "
                "ON CONFLICT(address) DO UPDATE SET last_sync_at=excluded.last_sync_at", (addr, t))
    con.commit()
    outputs, _ = chain.received(addr)
    new = 0
    with transaction(con):
        con.execute("UPDATE tip_intents SET status='expired' WHERE status='open' AND expires_at < ?", (t - CLOCK_SKEW,))
        for o in sorted(outputs, key=lambda o: (o.seen_at or t, o.txid, o.vout)):
            if o.from_self:
                continue
            row = con.execute("SELECT id FROM tips WHERE txid=? AND vout=?", (o.txid, o.vout)).fetchone()
            if row:
                con.execute("UPDATE tips SET confirmations=?, updated_at=? WHERE id=?", (o.confirmations, t, row["id"]))
                continue
            seen = o.seen_at or t
            it = con.execute(
                "SELECT * FROM tip_intents WHERE address=? AND amount_koinu=? AND tip_id IS NULL AND created_at <= ? "
                "AND expires_at >= ? ORDER BY id LIMIT 1", (addr, o.value_koinu, seen + CLOCK_SKEW, seen - CLOCK_SKEW)).fetchone()
            cur = con.execute(
                "INSERT INTO tips(address, txid, vout, value_koinu, confirmations, seen_at, intent_id, name, note, wallet_address,"
                " created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (addr, o.txid, o.vout, o.value_koinu, o.confirmations, seen, it["id"] if it else None,
                 it["name"] if it else "", it["note"] if it else "", it["wallet_address"] if it else None, t, t))
            if it:
                con.execute("UPDATE tip_intents SET status='received', tip_id=? WHERE id=?", (cur.lastrowid, it["id"]))
            new += 1
    return new


def wall(limit=40):
    addr = address()
    if not addr:
        return {"tips": [], "total": 0, "count": 0, "biggest": 0, "goal": 0}
    rows = query("SELECT * FROM tips WHERE address=? ORDER BY seen_at DESC, id DESC LIMIT ?", (addr, limit))
    agg = query("SELECT COALESCE(SUM(value_koinu),0) AS total, COUNT(*) AS n, COALESCE(MAX(value_koinu),0) AS big "
                "FROM tips WHERE address=?", (addr,), one=True)
    goal = settings.get("tip_goal_doge") * money.KOINU
    if not goal or goal <= agg["total"]:
        goal = next_milestone(agg["total"])
    return {"tips": rows, "total": agg["total"], "count": agg["n"], "biggest": agg["big"], "goal": goal}


def next_milestone(total_koinu):
    d = total_koinu / money.KOINU
    for m in (100, 420, 1000, 4200, 10_000, 42_000, 100_000, 420_000, 1_000_000):
        if d < m:
            return m * money.KOINU
    return int(10 ** (math.floor(math.log10(d)) + 1)) * money.KOINU


def short(koinu):
    """Ð display without the matching code: 42.00012345 -> '42'."""
    return money.doge_str(koinu - koinu % 1_000_000)


def public_tip(r):
    return {
        "id": r["id"],
        "name": "" if r["hidden"] else r["name"],
        "note": "" if r["hidden"] else r["note"],
        "doge": short(r["value_koinu"]),
        "koinu": r["value_koinu"],
        "r": coin_radius(r["value_koinu"]),
        "confirmations": r["confirmations"],
        "seen_at": r["seen_at"],
        "txid": r["txid"],
        "signed_in": bool(r["wallet_address"]) and not r["hidden"],
    }


# ---------- the jar: a pile of coins, one per tip, oldest at the bottom ----------
JAR_W, JAR_FLOOR, JAR_TOP, JAR_X = 220, 318, 96, 70
MAX_COINS = 140


def coin_radius(koinu):
    d = max(koinu / money.KOINU, 1)
    return round(min(22, max(7, 6 + 3.2 * math.log10(d) * 1.6)), 1)


def _pile(coins):
    """Drop coins one by one. Each falls near a spot picked from its txid, then settles into the
    lowest nearby gap (a little roll), resting on the floor or on coins below it."""
    placed, out = [], []
    for r in coins:
        rad = coin_radius(r["value_koinu"])
        h = int(hashlib.sha256(f'{r["txid"]}:{r["vout"]}'.encode()).hexdigest()[:8], 16)
        home = rad + (h % 10_000) / 10_000 * (JAR_W - 2 * rad)
        best = None
        for step in range(-12, 13):
            cx = home + step * rad / 4
            if cx < rad or cx > JAR_W - rad:
                continue
            cy = rad
            for px, py, pr in placed:
                dx = abs(px - cx)
                if dx < pr + rad:
                    cy = max(cy, py + math.sqrt((pr + rad) ** 2 - dx * dx))
            key = (round(cy, 1), abs(step))
            if best is None or key < best[0]:
                best = (key, cx, cy)
        _, cx, cy = best
        placed.append((cx, cy, rad))
        out.append((r, cx, cy, rad))
    return out


def jar_layout(tips):
    """Deterministic pile, oldest coins at the bottom. If the jar overflows, the oldest coins are
    left out of the picture (they still count in the totals and stay on the wall)."""
    coins = sorted(tips, key=lambda r: (r["seen_at"], r["id"]))[-MAX_COINS:]
    capacity = JAR_FLOOR - JAR_TOP - 6
    while True:
        pile = _pile(coins)
        if len(coins) <= 1 or all(cy + rad <= capacity for _, _, cy, rad in pile):
            break
        coins = coins[max(1, len(coins) // 10):]
    return [{"id": r["id"], "x": round(JAR_X + cx, 1), "y": round(JAR_FLOOR - cy, 1), "r": rad,
             "label": ((r["name"] if not r["hidden"] else "") or "Anonymous shibe") + " · Ð" + short(r["value_koinu"]),
             "pending": r["confirmations"] < 1} for r, cx, cy, rad in pile]
