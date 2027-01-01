"""ÐTag v2: percentage groups per product, share links, earnings and verified payouts.

How money moves (non-custodial): the customer pays the seller (or the house) as usual. When the
order is paid, each item's revenue is allocated to the product's groups. Stakeholders see what
they've earned; the seller pays them from their own wallet and records the transaction, which
the store checks on the blockchain: it counts when every coin in it was spent by a wallet the seller
has signed for, or when the person paid confirms it.
"""
import secrets
from collections import defaultdict

from . import chain, payoutproof
from .db import get_db, now, query, transaction
from .doge import is_address

REF_COOKIE = "ds_ref"
REF_DAYS = 30
CONFIRMATIONS = 6          # blocks on top before a payout is recorded


class SplitError(Exception):
    pass


# ---------- groups ----------
def groups(product_id):
    gs = query("SELECT * FROM split_groups WHERE product_id=? ORDER BY sort_order, id", (product_id,))
    members = defaultdict(list)
    if gs:
        for m in query(f"SELECT * FROM split_members WHERE group_id IN ({','.join('?' * len(gs))}) ORDER BY id",
                       tuple(g["id"] for g in gs)):
            members[m["group_id"]].append(m)
    return [dict(g, members=members[g["id"]]) for g in gs]


def total_bps(product_id, exclude_group=None):
    r = query("SELECT COALESCE(SUM(bps),0) AS s FROM split_groups WHERE product_id=? AND id!=?",
              (product_id, exclude_group or 0), one=True)
    return r["s"]


def add_group(product_id, name, kind, pct):
    name = (name or "").strip()[:40]
    if not name:
        raise SplitError("Name the group, e.g. Printer, Artist, Ambassadors.")
    if kind not in ("team", "sharers"):
        raise SplitError("Choose a group type.")
    bps = pct_to_bps(pct)
    if total_bps(product_id) + bps > 10000:
        raise SplitError("Groups can't add up to more than 100%.")
    get_db().execute("INSERT INTO split_groups(product_id, name, kind, bps, sort_order, created_at) VALUES (?,?,?,?,?,?)",
                     (product_id, name, kind, bps, int(now()), now()))


def update_group(product_id, group_id, name, pct):
    bps = pct_to_bps(pct)
    if total_bps(product_id, exclude_group=group_id) + bps > 10000:
        raise SplitError("Groups can't add up to more than 100%.")
    get_db().execute("UPDATE split_groups SET name=?, bps=? WHERE id=? AND product_id=?",
                     ((name or "").strip()[:40] or "Group", bps, group_id, product_id))


def _settle(product_id, group_id):
    """Turn what a team group has earned so far into each member's own, before its members change. Without this, taking someone
    out of a group (or adding others) would take away money they had already earned."""
    ms = query("SELECT m.* FROM split_members m JOIN split_groups g ON g.id=m.group_id WHERE g.id=? AND g.product_id=? ORDER BY m.id",
               (group_id, product_id))
    total_w = sum(m["weight"] for m in ms)
    if not total_w:
        return                                            # nobody in it yet: it waits for the first members
    con = get_db()
    with transaction(con):
        for a in con.execute("SELECT * FROM split_allocations WHERE group_id=? AND kind='team' AND address IS NULL", (group_id,)).fetchall():
            given = 0
            for i, m in enumerate(ms):
                share = a["amount_koinu"] * m["weight"] // total_w if i < len(ms) - 1 else a["amount_koinu"] - given
                given += share
                con.execute("INSERT INTO split_allocations(order_id, order_item_id, seller_id, product_id, group_id, group_name, kind,"
                            " address, amount_koinu, status, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                            (a["order_id"], a["order_item_id"], a["seller_id"], a["product_id"], a["group_id"], a["group_name"], "team",
                             m["address"], share, a["status"], a["created_at"]))
            con.execute("DELETE FROM split_allocations WHERE id=?", (a["id"],))


def delete_group(product_id, group_id):
    _settle(product_id, group_id)
    get_db().execute("DELETE FROM split_groups WHERE id=? AND product_id=?", (group_id, product_id))


def add_member(product_id, group_id, address, label="", weight=1):
    g = query("SELECT * FROM split_groups WHERE id=? AND product_id=?", (group_id, product_id), one=True)
    if not g:
        raise SplitError("Group not found.")
    address = (address or "").strip()
    if not is_address(address):
        raise SplitError("That isn't a Dogecoin address.")
    try:
        weight = max(1, min(1000, int(weight or 1)))
    except ValueError:
        weight = 1
    _settle(product_id, group_id)
    get_db().execute("INSERT INTO split_members(group_id, address, label, weight, added_at) VALUES (?,?,?,?,?) "
                     "ON CONFLICT(group_id, address) DO UPDATE SET label=excluded.label, weight=excluded.weight",
                     (group_id, address, (label or "").strip()[:40], weight, now()))


def remove_member(product_id, member_id):
    m = query("SELECT group_id FROM split_members WHERE id=?", (member_id,), one=True)
    if m:
        _settle(product_id, m["group_id"])
    get_db().execute("DELETE FROM split_members WHERE id=? AND group_id IN (SELECT id FROM split_groups WHERE product_id=?)",
                     (member_id, product_id))


def pct_to_bps(pct):
    try:
        v = round(float(str(pct).strip().rstrip("%")) * 100)
    except ValueError:
        raise SplitError("Enter a percentage like 10 or 12.5.")
    if not 1 <= v <= 10000:
        raise SplitError("A group gets between 0.01% and 100%.")
    return v


# ---------- share links ----------
def ref_code(user):
    if user["ref_code"]:
        return user["ref_code"]
    con = get_db()
    for _ in range(10):
        code = secrets.token_urlsafe(6).replace("-", "x").replace("_", "y")
        try:
            con.execute("UPDATE users SET ref_code=? WHERE id=? AND ref_code IS NULL", (code, user["id"]))
            break
        except Exception:
            continue
    return query("SELECT ref_code FROM users WHERE id=?", (user["id"],), one=True)["ref_code"]


def user_for_code(code):
    if not code or len(code) > 20:
        return None
    return query("SELECT * FROM users WHERE ref_code=? AND is_active=1", (code,), one=True)


def sharer_offer(product_id, wallet):
    """Which sharers group (and %) this wallet would earn from when its link sells this product."""
    gs = [g for g in groups(product_id) if g["kind"] == "sharers"]
    if wallet:
        for g in gs:
            if any(m["address"] == wallet for m in g["members"]):
                return g
    for g in gs:
        if not g["members"]:
            return g
    return None


# ---------- allocation when an order is paid ----------
def allocate(con, order_id):
    if con.execute("SELECT 1 FROM split_allocations WHERE order_id=? LIMIT 1", (order_id,)).fetchone():
        return 0
    o = con.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
    ref = None
    if o["ref_user_id"] and o["ref_user_id"] != o["user_id"]:
        ref = con.execute("SELECT * FROM users WHERE id=? AND is_active=1", (o["ref_user_id"],)).fetchone()
    house = con.execute("SELECT id FROM sellers WHERE is_house=1 LIMIT 1").fetchone()
    n, t = 0, now()
    for it in con.execute("SELECT oi.*, p.seller_id AS p_seller FROM order_items oi LEFT JOIN products p ON p.id=oi.product_id "
                          "WHERE oi.order_id=?", (order_id,)).fetchall():
        if not it["product_id"]:
            continue
        seller_id = it["seller_id"] or it["p_seller"] or (house["id"] if house else None)
        gs = groups(it["product_id"])
        offer = sharer_offer(it["product_id"], ref["wallet_address"]) if ref and ref["wallet_address"] else None
        for g in gs:
            if g["kind"] == "sharers" and (not offer or g["id"] != offer["id"]):
                continue  # no referrer, or the referrer isn't in this group: stays with the seller
            amount = it["line_koinu"] * g["bps"] // 10000
            if amount <= 0:
                continue
            con.execute("INSERT INTO split_allocations(order_id, order_item_id, seller_id, product_id, group_id, group_name, kind,"
                        " address, amount_koinu, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                        (order_id, it["id"], seller_id, it["product_id"], g["id"], g["name"], g["kind"],
                         ref["wallet_address"] if g["kind"] == "sharers" else None, amount, t))
            n += 1
    return n


def void(con, order_id):
    con.execute("UPDATE split_allocations SET status='void' WHERE order_id=?", (order_id,))


# ---------- ledger ----------
def _team_shares(seller_id=None):
    """Divide team allocations not yet settled on someone among each group's current members. Returns ({(seller, address): koinu}, unassigned)."""
    where, args = ["a.status='earned'", "a.kind='team'", "a.address IS NULL"], []
    if seller_id is not None:
        where.append("a.seller_id=?"); args.append(seller_id)
    rows = query("SELECT a.seller_id, a.group_id, a.group_name, SUM(a.amount_koinu) AS amt FROM split_allocations a "
                 "WHERE " + " AND ".join(where) + " GROUP BY a.seller_id, a.group_id", tuple(args))
    out, unassigned = defaultdict(int), []
    for r in rows:
        ms = query("SELECT * FROM split_members WHERE group_id=?", (r["group_id"],)) if r["group_id"] else []
        total_w = sum(m["weight"] for m in ms)
        if not total_w:
            unassigned.append({"seller_id": r["seller_id"], "group_name": r["group_name"], "amount": r["amt"]})
            continue
        given = 0
        for i, m in enumerate(ms):
            share = r["amt"] * m["weight"] // total_w if i < len(ms) - 1 else r["amt"] - given
            given += share
            out[(r["seller_id"], m["address"])] += share
    return out, unassigned


def ledger(seller_id=None, address=None):
    """Earned, paid and owed per (seller, address)."""
    earned = defaultdict(int)
    where, args = ["status='earned'", "address IS NOT NULL"], []
    if seller_id is not None:
        where.append("seller_id=?"); args.append(seller_id)
    for r in query("SELECT seller_id, address, SUM(amount_koinu) AS amt FROM split_allocations WHERE " + " AND ".join(where) +
                   " GROUP BY seller_id, address", tuple(args)):
        earned[(r["seller_id"], r["address"])] += r["amt"]
    team, unassigned = _team_shares(seller_id)
    for k, v in team.items():
        earned[k] += v
    paid = defaultdict(int)
    pw, pa = ["proof!='unproven'"], []
    if seller_id is not None:
        pw.append("seller_id=?"); pa.append(seller_id)
    for r in query("SELECT seller_id, address, SUM(amount_koinu) AS amt FROM split_payouts" + (" WHERE " + " AND ".join(pw) if pw else "") +
                   " GROUP BY seller_id, address", tuple(pa)):
        paid[(r["seller_id"], r["address"])] += r["amt"]
    rows = []
    for key in set(earned) | set(paid):
        if address and key[1] != address:
            continue
        e, p = earned.get(key, 0), paid.get(key, 0)
        rows.append({"seller_id": key[0], "address": key[1], "earned": e, "paid": p, "owed": max(e - p, 0)})
    rows.sort(key=lambda r: (-r["owed"], r["address"]))
    return rows, unassigned


def _first_earned(seller_id, address):
    return query("SELECT MIN(created_at) t FROM split_allocations WHERE seller_id IS ? AND status='earned' AND (address=? OR (address IS NULL "
                 "AND group_id IN (SELECT group_id FROM split_members WHERE address=?)))", (seller_id, address, address), one=True)["t"]


def record_payout(seller_id, txid, user_id):
    """Check a transaction on chain and record what it paid to each address this seller owes. Money the earner got for something
    else (before they earned anything here, their own change, an order, a tip, a refund) isn't a payout."""
    txid = (txid or "").strip().lower()
    if len(txid) != 64 or any(c not in "0123456789abcdef" for c in txid):
        raise SplitError("Paste the 64-character transaction ID from your wallet.")
    before = query("SELECT * FROM split_payouts WHERE txid=?", (txid,))
    if any(r["proof"] != "unproven" for r in before):
        raise SplitError("That transaction is already recorded.")
    owed = [r for r in ledger(seller_id)[0] if r["owed"] > 0]
    if not owed:
        raise SplitError("Nobody is owed anything right now.")
    if any(query(f"SELECT 1 FROM {t} WHERE txid=? LIMIT 1", (txid,), one=True) for t in ("payments", "tips", "ads", "refunds")):
        raise SplitError("That transaction already paid for something else here, so it isn't a payout.")
    found, waiting = [], False
    for r in owed:
        since = _first_earned(seller_id, r["address"])
        outs, _ = chain.received(r["address"])
        outs = [o for o in outs if o.txid == txid and not o.from_self and (not o.seen_at or since is None or o.seen_at >= since - 600)]
        waiting = waiting or any(o.confirmations < CONFIRMATIONS for o in outs)
        got = sum(o.value_koinu for o in outs if o.confirmations >= CONFIRMATIONS)
        if got > 0:
            found.append((r["address"], got))
    if waiting:
        raise SplitError(f"That transaction is too new. Record it once it has {CONFIRMATIONS} confirmations, in about {CONFIRMATIONS} minutes.")
    if not found:
        raise SplitError("That transaction doesn't pay any of the addresses you owe (or the network hasn't seen it yet).")
    # The transaction itself says who signed for the coins it spent, and what it paid.
    received, senders, _ = payoutproof.read(txid)
    if any(received.get(a, 0) < amt for a, amt in found):
        raise SplitError("The blockchain sources don't agree about that transaction. Try again in a few minutes.")
    seller = query("SELECT * FROM sellers WHERE id=?", (seller_id,), one=True)
    proven = bool(senders) and senders <= payoutproof.seller_addresses(seller)
    proof, payer = ("proven" if proven else "unproven"), ",".join(sorted(a for a in senders if a))[:400] or None
    if before and not proven:
        raise SplitError("That transaction is already recorded, and waits for the person you paid to confirm it.")
    con = get_db()
    with transaction(con):
        if proof == "proven":
            con.execute("DELETE FROM split_payouts WHERE txid=? AND proof='unproven'", (txid,))    # proof beats an earlier claim to it
        for addr, amt in found:
            con.execute("INSERT INTO split_payouts(seller_id, address, amount_koinu, txid, recorded_by, created_at, proof, payer) "
                        "VALUES (?,?,?,?,?,?,?,?)", (seller_id, addr, amt, txid, user_id, now(), proof, payer))
    return found, proof


def payouts(seller_id=None, address=None, limit=50):
    """Recorded payouts, newest first: a seller's, or the ones to an earner."""
    col, val = ("seller_id", seller_id) if address is None else ("address", address)
    return query(f"SELECT * FROM split_payouts WHERE {col}=? ORDER BY created_at DESC, id DESC LIMIT ?", (val, limit))


def confirm_payout(payout_id, address):
    """The earner says an unproven payment was this seller's payout, so it counts. Only they can."""
    cur = get_db().execute("UPDATE split_payouts SET proof='confirmed', confirmed_at=? WHERE id=? AND address=? AND proof='unproven'",
                           (now(), payout_id, address))
    if cur.rowcount != 1:
        raise SplitError("That payout can't be confirmed.")


def history(address):
    """An earner's sales history: each allocation that pays this address (directly or via a team group)."""
    rows = query("SELECT a.*, o.number, o.created_at AS ordered_at, s.name AS seller_name FROM split_allocations a "
                 "JOIN orders o ON o.id=a.order_id LEFT JOIN sellers s ON s.id=a.seller_id "
                 "WHERE a.status='earned' AND (a.address=? OR (a.kind='team' AND a.address IS NULL AND a.group_id IN "
                 "(SELECT group_id FROM split_members WHERE address=?))) ORDER BY a.created_at DESC LIMIT 200", (address, address))
    return rows
