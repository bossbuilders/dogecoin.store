"""Advertising: anyone with OG Wallet can book an ad space, pay in Dogecoin and change their image.

Booking and image changes are signed in OG Wallet (see actions.py). Payment goes straight to the
store's advertising address with a unique amount (price plus a matching code under 0.001 DOGE),
verified on the blockchain, one (txid, vout) per ad. Nothing shows until an admin approves it,
and that approval is signed too. A new image waits for approval while the approved one stays up.
"""
import secrets

from . import chain, money, settings
from .db import get_db, now, query, transaction
from .doge import is_address

WEEK = 7 * 24 * 3600
PAY_WINDOW = 60 * 60
CLOCK_SKEW = 600
LATE_GRACE = 24 * 3600
SYNC_EVERY = 20
MATCH_CODE_MAX = 99_999


class AdError(Exception):
    pass


def address():
    a = (settings.get("ads_address") or "").strip()
    return a if a and is_address(a) else None


def slots(active_only=True):
    return query("SELECT * FROM ad_slots" + (" WHERE is_active=1" if active_only else "") + " ORDER BY id")


def slot(key_or_id):
    col = "id" if isinstance(key_or_id, int) else "key"
    return query(f"SELECT * FROM ad_slots WHERE {col}=?", (key_or_id,), one=True)


def next_start(slot_id, con=None):
    """One ad per space at a time: the next booking starts when the last booked one ends."""
    con = con or get_db()
    t = now()
    row = con.execute(
        "SELECT MAX(ends_at) AS e FROM ads WHERE slot_id=? AND ends_at > ? AND (status IN ('approved','in_review') "
        "OR (status='awaiting_payment' AND pay_expires_at > ?))", (slot_id, t, t)).fetchone()
    return max(t, row["e"] or 0)


def book(user, slot_id, weeks, title, link, image, alt):
    """Create the booking after the wallet signature. Returns the ad row."""
    sl = slot(int(slot_id))
    if not sl or not sl["is_active"]:
        raise AdError("That ad space isn't available.")
    addr = address()
    if not addr:
        raise AdError("Advertising isn't open yet.")
    weeks = int(weeks)
    if not 1 <= weeks <= 12:
        raise AdError("Book between 1 and 12 weeks.")
    price = sl["price_koinu_week"] * weeks
    con = get_db()
    t = now()
    with transaction(con):
        start = next_start(sl["id"], con)
        amount, status = None, "in_review"
        if price > 0:
            taken = {r["pay_amount_koinu"] for r in con.execute(
                "SELECT pay_amount_koinu FROM ads WHERE pay_address=? AND status='awaiting_payment'", (addr,))}
            for _ in range(50):
                amount = price + secrets.randbelow(MATCH_CODE_MAX) + 1
                if amount not in taken:
                    break
            else:
                raise AdError("Too many bookings at once. Try again in a minute.")
            status = "awaiting_payment"
        cur = con.execute(
            "INSERT INTO ads(slot_id, user_id, wallet_address, title, link_url, image_path, alt, weeks, starts_at, ends_at,"
            " price_koinu, pay_address, pay_amount_koinu, pay_expires_at, status, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (sl["id"], user["id"], user["wallet_address"], title, link, "upload:" + image, alt, weeks, start,
             start + weeks * WEEK, price, addr if price else None, amount, t + PAY_WINDOW if price else None, status, t, t))
    return query("SELECT * FROM ads WHERE id=?", (cur.lastrowid,), one=True)


def sync(force=False):
    """Match ad payments on the advertising address. Raises chain.ChainError if the chain can't be read."""
    addr = address()
    if not addr:
        return 0
    t = now()
    con = get_db()
    open_ads = con.execute("SELECT * FROM ads WHERE pay_address=? AND status IN ('awaiting_payment','expired') "
                           "AND pay_expires_at > ?", (addr, t - LATE_GRACE)).fetchall()
    if not open_ads:
        return 0
    last = con.execute("SELECT last_sync_at FROM tip_sync WHERE address=?", (addr,)).fetchone()
    if not force and last and t - last["last_sync_at"] < SYNC_EVERY:
        return 0
    con.execute("INSERT INTO tip_sync(address, last_sync_at) VALUES (?,?) "
                "ON CONFLICT(address) DO UPDATE SET last_sync_at=excluded.last_sync_at", (addr, t))
    outputs, _ = chain.received(addr)
    paid = 0
    with transaction(con):
        for ad in open_ads:
            for o in outputs:
                if o.from_self or o.value_koinu != ad["pay_amount_koinu"]:
                    continue
                if o.seen_at and o.seen_at < ad["created_at"] - CLOCK_SKEW:
                    continue
                if con.execute("SELECT 1 FROM ads WHERE txid=? AND vout=?", (o.txid, o.vout)).fetchone():
                    continue
                late = o.seen_at and o.seen_at > ad["pay_expires_at"] + 60
                con.execute("UPDATE ads SET status='in_review', txid=?, vout=?, confirmations=?, updated_at=?, review_note=? WHERE id=?",
                            (o.txid, o.vout, o.confirmations, t, "Paid after the payment window." if late else "", ad["id"]))
                paid += 1
                break
        con.execute("UPDATE ads SET status='expired', updated_at=? WHERE status='awaiting_payment' AND pay_expires_at < ?",
                    (t, t))
        for ad in con.execute("SELECT id, txid, vout FROM ads WHERE pay_address=? AND txid IS NOT NULL AND confirmations < 6",
                              (addr,)).fetchall():
            for o in outputs:
                if o.txid == ad["txid"] and o.vout == ad["vout"]:
                    con.execute("UPDATE ads SET confirmations=? WHERE id=?", (o.confirmations, ad["id"]))
    return paid


def decide(con, ad_id, ok, note):
    ad = con.execute("SELECT * FROM ads WHERE id=?", (ad_id,)).fetchone()
    if not ad or ad["status"] != "in_review":
        from .actions import ActionError
        raise ActionError("That ad isn't waiting for review.")
    t = now()
    if ok:
        other = con.execute("SELECT MAX(ends_at) AS e FROM ads WHERE slot_id=? AND id!=? AND status='approved' AND ends_at>?",
                            (ad["slot_id"], ad_id, t)).fetchone()["e"] or 0
        start = max(ad["starts_at"], t, other)
        con.execute("UPDATE ads SET status='approved', starts_at=?, ends_at=?, review_note=?, updated_at=? WHERE id=?",
                    (start, start + ad["weeks"] * WEEK, note, t, ad_id))
    else:
        con.execute("UPDATE ads SET status='rejected', review_note=?, updated_at=? WHERE id=?", (note, t, ad_id))


def decide_creative(con, ad_id, ok, note):
    ad = con.execute("SELECT * FROM ads WHERE id=?", (ad_id,)).fetchone()
    if not ad or not ad["pending_image_path"]:
        from .actions import ActionError
        raise ActionError("There's no new image waiting for that ad.")
    if ok:
        con.execute("UPDATE ads SET image_path=pending_image_path, link_url=pending_link_url, alt=pending_alt, title=pending_title,"
                    " pending_image_path=NULL, pending_link_url=NULL, pending_alt=NULL, pending_title=NULL, review_note=?, updated_at=?"
                    " WHERE id=?", (note, now(), ad_id))
    else:
        con.execute("UPDATE ads SET pending_image_path=NULL, pending_link_url=NULL, pending_alt=NULL, pending_title=NULL,"
                    " review_note=?, updated_at=? WHERE id=?", (note, now(), ad_id))


def live(slot_key):
    t = now()
    return query("SELECT a.*, sl.width, sl.height FROM ads a JOIN ad_slots sl ON sl.id=a.slot_id "
                 "WHERE sl.key=? AND sl.is_active=1 AND a.status='approved' AND a.starts_at<=? AND a.ends_at>? "
                 "ORDER BY a.starts_at LIMIT 1", (slot_key, t, t), one=True)


def price_text(koinu):
    return money.doge_str(koinu)
