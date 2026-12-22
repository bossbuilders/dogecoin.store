"""Orders: creation (atomic stock reservation), status transitions, events."""
import secrets

from . import payments
from .db import get_db, now, query, transaction

TRANSITIONS = {
    "pending_payment": {"paid", "cancelled", "expired", "needs_review"},
    "expired": {"needs_review", "paid", "cancelled"},
    "needs_review": {"paid", "cancelled", "refund_requested"},
    "paid": {"processing", "refund_requested", "cancelled"},
    "processing": {"shipped", "refund_requested"},
    "shipped": {"delivered", "refund_requested"},
    "delivered": {"refund_requested"},
    "refund_requested": {"refunded", "paid", "processing", "shipped", "delivered"},
    "cancelled": set(),
    "refunded": set(),
}
LABELS = {
    "pending_payment": "Awaiting payment", "paid": "Paid", "processing": "Being prepared", "shipped": "Shipped",
    "delivered": "Delivered", "cancelled": "Cancelled", "expired": "Payment window closed",
    "refund_requested": "Refund requested", "refunded": "Refunded", "needs_review": "Being reviewed",
}
OPEN_INVENTORY_STATES = ("pending_payment",)


class OrderError(Exception):
    pass


def _number(con):
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    while True:
        n = "DS-" + "".join(secrets.choice(alphabet) for _ in range(7))
        if not con.execute("SELECT 1 FROM orders WHERE number=?", (n,)).fetchone():
            return n


def create(quote, email, user_id=None, ship=None, note=""):
    if not quote.lines:
        raise OrderError("Your bag is empty.")
    if quote.errors:
        raise OrderError(" ".join(quote.errors))
    if quote.requires_shipping and not ship:
        raise OrderError("A shipping address is required.")
    pay_plan = payments.plan(quote)
    ship = ship or {}
    t = now()
    con = get_db()
    with transaction(con):
        # Reserve stock atomically; fails if someone else bought the last one.
        for l in quote.lines:
            if l.variant["inventory"] is not None:
                cur = con.execute("UPDATE product_variants SET inventory = inventory - ? WHERE id=? AND inventory >= ?",
                                  (l.quantity, l.variant["id"], l.quantity))
                if cur.rowcount != 1:
                    raise OrderError(f"{l.product['title']} just sold out in that option.")
        number = _number(con)
        fxd = quote.fx or {}
        cur = con.execute(
            "INSERT INTO orders(number, public_token, user_id, email, status, ship_name, ship_line1, ship_line2, ship_city,"
            " ship_region, ship_postal, ship_country, ship_phone, shipping_rate_name, subtotal_koinu, shipping_koinu, tax_koinu,"
            " discount_koinu, ecosystem_fee_koinu, total_koinu, fx_currency, fx_rate_micro, fx_source, fx_fetched_at, note,"
            " created_at, updated_at) VALUES (?,?,?,?, 'pending_payment', ?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (number, secrets.token_urlsafe(24), user_id, email.strip().lower(), ship.get("name"), ship.get("line1"),
             ship.get("line2", ""), ship.get("city"), ship.get("region", "").upper(), ship.get("postal_code", "").upper(),
             (ship.get("country") or "").upper() or None, ship.get("phone", ""),
             quote.shipping_rate["name"] if quote.shipping_rate else None,
             quote.subtotal_koinu, quote.shipping_koinu, quote.tax_koinu, quote.discount_koinu, quote.fee_koinu,
             quote.total_koinu, fxd.get("currency"), fxd.get("rate_micro"), fxd.get("source"), fxd.get("fetched_at"),
             note[:500], t, t))
        oid = cur.lastrowid
        for l in quote.lines:
            con.execute("INSERT INTO order_items(order_id, product_id, variant_id, seller_id, title, variant_label, quantity,"
                        " unit_price_currency, unit_price_minor, unit_koinu, line_koinu) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                        (oid, l.product["id"], l.variant["id"], l.product["seller_id"], l.product["title"], l.label,
                         l.quantity, l.unit_currency, l.unit_minor, l.unit_koinu, l.line_koinu))
        add_event(oid, "pending_payment", "Order placed.", con=con)
        for kind, address, koinu in pay_plan:
            payments.create_request(con, oid, number, address, koinu, kind)
    return query("SELECT * FROM orders WHERE id=?", (oid,), one=True)


def add_event(order_id, status, message="", actor_user_id=None, con=None):
    (con or get_db()).execute("INSERT INTO order_events(order_id, at, status, message, actor_user_id) VALUES (?,?,?,?,?)",
                              (order_id, now(), status, message, actor_user_id))


def set_status(order_id, new, message="", actor_user_id=None, con=None, force=False):
    con = con or get_db()
    o = con.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
    if not o:
        raise OrderError("order not found")
    if o["status"] == new:
        return o
    if not force and new not in TRANSITIONS.get(o["status"], set()):
        raise OrderError(f"Can't move an order from {LABELS[o['status']]} to {LABELS[new]}.")
    con.execute("UPDATE orders SET status=?, updated_at=? WHERE id=?", (new, now(), order_id))
    if new in ("cancelled", "expired") and o["status"] in OPEN_INVENTORY_STATES:
        release_stock(order_id, con)
    from . import artist, dogeworld, fightclub, splits
    if new == "paid":
        splits.allocate(con, order_id)
        dogeworld.grant_for_order(con, order_id)
        fightclub.grant_for_order(con, order_id)
        artist.grant_for_order(con, order_id)
    elif new in ("refunded", "cancelled"):
        splits.void(con, order_id)
        dogeworld.revoke_for_order(con, order_id)
        fightclub.revoke_for_order(con, order_id)
        artist.revoke_for_order(con, order_id)
    add_event(order_id, new, message, actor_user_id, con=con)
    return con.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()


def release_stock(order_id, con):
    for it in con.execute("SELECT variant_id, quantity FROM order_items WHERE order_id=?", (order_id,)).fetchall():
        con.execute("UPDATE product_variants SET inventory = inventory + ? WHERE id=? AND inventory IS NOT NULL",
                    (it["quantity"], it["variant_id"]))


def by_token(token):
    return query("SELECT * FROM orders WHERE public_token=?", (token,), one=True)


def items(order_id):
    return query("SELECT * FROM order_items WHERE order_id=? ORDER BY id", (order_id,))


def events(order_id):
    return query("SELECT * FROM order_events WHERE order_id=? ORDER BY at, id", (order_id,))
