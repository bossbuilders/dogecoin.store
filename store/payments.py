"""Non-custodial Dogecoin payment requests and verification.

How matching works: every open request on a receiving address has a unique
amount (order total + a tiny matching code, under 0.001 DOGE, shown to the
customer). A payment matches only on an exact amount to the right address after
the request was created. Each (txid, vout) can pay one request, ever.
Anything else — wrong amount, unknown tx, late payment — goes to manual review;
nothing is guessed.
"""
import secrets
import sqlite3

from . import chain, settings
from .db import get_db, now, query, transaction
from .doge import is_address, order_proof

MATCH_CODE_MAX = 99_999          # < 0.001 DOGE
MIN_SEND = 1_000_000            # 0.01 DOGE: wallets refuse to send less
CLOCK_SKEW = 600                 # accept tx seen up to 10 min before request (explorer clocks)


class PaymentError(Exception):
    pass


def _store_address():
    addr = settings.get("receiving_address")
    if not addr or not is_address(addr):
        raise PaymentError("Dogecoin payments aren't set up yet. The store's receiving address hasn't been configured.")
    return addr


def receiving_address_for(quote):
    """Single-seller orders from an approved seller with an address pay that seller; otherwise the house address."""
    if len(quote.seller_ids) == 1:
        sid = next(iter(quote.seller_ids))
        s = query("SELECT * FROM sellers WHERE id=?", (sid,), one=True) if sid else None
        if s and s["status"] == "approved" and not s["is_house"] and s["receiving_address"]:
            if is_address(s["receiving_address"]):
                return s["receiving_address"]
    if len({sid for sid in quote.seller_ids}) > 1:
        sellers = query("SELECT COUNT(*) AS n FROM sellers WHERE id IN (%s) AND is_house=0" %
                        ",".join("?" * len(quote.seller_ids)), tuple(quote.seller_ids), one=True)
        if sellers and sellers["n"]:
            raise PaymentError("Items from different sellers need separate orders for now. "
                               "Check out one seller's items at a time.")
    return _store_address()


def plan(quote):
    """Who gets paid what: [(kind, address, koinu)]. The store fee always goes to the store's wallet, so on
    another seller's order it is a payment of its own. The store never collects a seller's money to pass it on."""
    address = receiving_address_for(quote)
    fee = quote.fee_koinu
    if not fee or address == settings.get("receiving_address"):
        return [("order", address, quote.total_koinu)]
    store = _store_address()                      # no store wallet = no checkout; the seller never gets the fee
    if quote.total_koinu == fee:                  # free product: the fee is all there is to pay
        return [("order", store, fee)]
    if quote.total_koinu - fee < MIN_SEND:
        raise PaymentError("This order is too small to pay in Dogecoin. The smallest payment is 0.01 DOGE.")
    return [("order", address, quote.total_koinu - fee), ("fee", store, fee)]


def _taken_amounts(con, address):
    grace = settings.get("late_payment_grace_minutes") * 60
    rows = con.execute("SELECT amount_koinu FROM payment_requests WHERE address=? AND (status IN ('awaiting','seen') "
                       "OR (status='expired' AND expires_at > ?))", (address, now() - grace)).fetchall()
    return {r["amount_koinu"] for r in rows}


def create_request(con, order_id, order_number, address, total_koinu, kind="order"):
    taken = _taken_amounts(con, address)
    t = now()
    window = settings.get("payment_window_minutes") * 60
    fields = {"order": order_number, "pay_to": address, "total_koinu": str(total_koinu), "created": t}
    if kind != "order":
        fields["kind"] = kind
    proof = order_proof(fields)
    for _ in range(50):
        code = secrets.randbelow(MATCH_CODE_MAX) + 1
        amount = total_koinu + code
        if amount in taken:
            continue
        try:
            con.execute("INSERT INTO payment_requests(order_id, address, amount_koinu, match_code_koinu, op_return_text, status,"
                        " required_confirmations, created_at, expires_at, kind) VALUES (?,?,?,?,?,'awaiting',?,?,?,?)",
                        (order_id, address, amount, code, proof, settings.get("required_confirmations"), t, t + window, kind))
            return
        except sqlite3.IntegrityError:
            continue
    raise PaymentError("Couldn't create a unique payment amount. Try again in a minute.")


def for_order(order_id):
    """The payment for the goods."""
    return query("SELECT * FROM payment_requests WHERE order_id=? AND kind='order' ORDER BY id DESC LIMIT 1", (order_id,), one=True)


def fee_for_order(order_id):
    """The separate store-fee payment, or None when the fee is part of the order payment."""
    return query("SELECT * FROM payment_requests WHERE order_id=? AND kind='fee' ORDER BY id DESC LIMIT 1", (order_id,), one=True)


def parts(order_id):
    return [p for p in (for_order(order_id), fee_for_order(order_id)) if p]


def is_open(order, order_parts):
    """Can the customer still pay (or is a payment still confirming)?"""
    return order["status"] == "pending_payment" and any(p["status"] in ("awaiting", "seen") for p in order_parts)


def payments_for(request_id):
    return query("SELECT * FROM payments WHERE payment_request_id=? ORDER BY id", (request_id,))


def check(request_id, outputs=None, source=None):
    """Reconcile one request against the chain. Returns the updated request row.
    Raises chain.ChainError if the chain can't be read (caller shows a retry message)."""
    con = get_db()
    pr = con.execute("SELECT * FROM payment_requests WHERE id=?", (request_id,)).fetchone()
    if pr is None or pr["status"] in ("confirmed", "cancelled", "underpaid", "overpaid"):
        return pr
    t = now()
    grace = settings.get("late_payment_grace_minutes") * 60
    if pr["status"] in ("expired", "late") and t > pr["expires_at"] + grace:
        return pr
    if outputs is None:
        outputs, sources = chain.received(pr["address"])
        source = ",".join(sources)
    # Change going back to the receiving address isn't a customer paying, even if the amount happens to match.
    hits = [o for o in outputs if not o.from_self and o.value_koinu == pr["amount_koinu"] and (not o.seen_at or o.seen_at >= pr["created_at"] - CLOCK_SKEW)]
    with transaction(con):
        con.execute("UPDATE payment_requests SET last_checked_at=? WHERE id=?", (t, pr["id"]))
        hit = None
        for o in hits:
            owner = con.execute("SELECT payment_request_id FROM payments WHERE txid=? AND vout=?", (o.txid, o.vout)).fetchone()
            if owner is None:
                con.execute("INSERT INTO payments(payment_request_id, txid, vout, value_koinu, confirmations, source,"
                            " first_seen_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
                            (pr["id"], o.txid, o.vout, o.value_koinu, o.confirmations, source or "", t, t))
                hit = o
                break
            if owner["payment_request_id"] == pr["id"]:
                con.execute("UPDATE payments SET confirmations=?, updated_at=? WHERE txid=? AND vout=?",
                            (o.confirmations, t, o.txid, o.vout))
                hit = o
                break
        if hit is None:
            # "seen" but gone again and long past the window: the network dropped it, so stop holding the order
            if (pr["status"] == "awaiting" and t > pr["expires_at"]) or (pr["status"] == "seen" and t > pr["expires_at"] + grace):
                con.execute("UPDATE payment_requests SET status='expired' WHERE id=?", (pr["id"],))
        else:
            late = (pr["status"] in ("expired", "late")) or (hit.seen_at and hit.seen_at > pr["expires_at"] + 60)
            confirmed = hit.confirmations >= pr["required_confirmations"]
            con.execute("UPDATE payment_requests SET status=?, received_koinu=?, confirmations=?, confirmed_at=? WHERE id=?",
                        ("late" if late else "confirmed" if confirmed else "seen", hit.value_koinu, hit.confirmations,
                         t if confirmed and not late else pr["confirmed_at"], pr["id"]))
        _settle(con, pr["order_id"])
    return con.execute("SELECT * FROM payment_requests WHERE id=?", (pr["id"],)).fetchone()


def check_order(order_id):
    """Check every payment of an order. Raises chain.ChainError if the chain can't be read."""
    for p in parts(order_id):
        check(p["id"])
    return parts(order_id)


def _settle(con, order_id):
    """Move the order on once its payments say so. It is paid only when every part is confirmed."""
    from . import orders  # local import avoids a cycle
    order = con.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
    if order["status"] not in ("pending_payment", "expired"):
        return
    ps = parts(order_id)
    states = [p["status"] for p in ps]
    if "late" in states:
        txid = payments_for(next(p for p in ps if p["status"] == "late")["id"])[0]["txid"]
        orders.set_status(order_id, "needs_review",
                          f"Payment {txid[:12]}… arrived after the payment window. Check stock and price before accepting.",
                          con=con, force=True)
    elif order["status"] != "pending_payment":
        return
    elif all(s == "confirmed" for s in states):
        conf = min(p["confirmations"] for p in ps)
        orders.set_status(order_id, "paid", f"Payment confirmed on the Dogecoin blockchain ({conf} confirmations).", con=con)
    elif "expired" in states and "awaiting" not in states:
        if all(s == "expired" for s in states):
            orders.set_status(order_id, "expired", "No payment arrived within the payment window.", con=con)
        else:
            missing = "store fee" if next(p for p in ps if p["status"] == "expired")["kind"] == "fee" else "payment to the seller"
            orders.set_status(order_id, "needs_review", f"Only part of the payment arrived in time. The {missing} is missing.", con=con)


def reconcile_open():
    """For cron / systemd timer: check every request that can still change."""
    grace = settings.get("late_payment_grace_minutes") * 60
    rows = query("SELECT id FROM payment_requests WHERE status IN ('awaiting','seen') OR "
                 "(status IN ('expired','late') AND expires_at > ?)", (now() - grace,))
    done, failed = 0, 0
    for r in rows:
        try:
            check(r["id"])
            done += 1
        except chain.ChainError:
            failed += 1
    return done, failed


def attach_manual(request_id, txid, vout, actor_user_id):
    """Admin: attach a specific on-chain output (e.g. customer sent a wrong amount). Verified on chain, never trusted."""
    from . import orders
    pr = query("SELECT * FROM payment_requests WHERE id=?", (request_id,), one=True)
    if not pr:
        raise PaymentError("payment request not found")
    outputs, sources = chain.received(pr["address"])
    o = next((x for x in outputs if x.txid == txid and x.vout == int(vout)), None)
    if o is None:
        raise PaymentError("That output isn't a payment to this order's receiving address.")
    con = get_db()
    with transaction(con):
        if con.execute("SELECT 1 FROM payments WHERE txid=? AND vout=?", (txid, int(vout))).fetchone():
            raise PaymentError("That output is already attached to an order.")
        t = now()
        con.execute("INSERT INTO payments(payment_request_id, txid, vout, value_koinu, confirmations, source, first_seen_at,"
                    " updated_at) VALUES (?,?,?,?,?,?,?,?)", (pr["id"], txid, int(vout), o.value_koinu, o.confirmations,
                                                               "manual:" + ",".join(sources), t, t))
        status = "underpaid" if o.value_koinu < pr["amount_koinu"] - pr["match_code_koinu"] else (
            "overpaid" if o.value_koinu > pr["amount_koinu"] else "confirmed")
        con.execute("UPDATE payment_requests SET status=?, received_koinu=?, confirmations=? WHERE id=?",
                    (status, o.value_koinu, o.confirmations, pr["id"]))
        order = con.execute("SELECT * FROM orders WHERE id=?", (pr["order_id"],)).fetchone()
        orders.add_event(order["id"], order["status"],
                         f"Admin attached payment {txid[:12]}…:{vout} for {o.value_koinu} koinu ({status}).", actor_user_id, con=con)
    return status
