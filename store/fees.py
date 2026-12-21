"""Store fees: what each order owed the store, and whether it reached the store's wallet."""
from .db import query

PAID = ("paid", "processing", "shipped", "delivered", "refund_requested")

# f = the separate fee payment (another seller's order). Without one, the fee was part of the order payment p:
# to the store's wallet on the store's own orders, or to the seller on seller orders placed before fees were split out.
_SQL = """
SELECT o.number, o.created_at, o.status AS order_status, o.ecosystem_fee_koinu AS fee_koinu,
       COALESCE(s.name, '') AS seller, COALESCE(f.address, p.address) AS address, COALESCE(f.status, p.status) AS pay_status,
       (SELECT txid FROM payments x WHERE x.payment_request_id = COALESCE(f.id, p.id) ORDER BY x.id LIMIT 1) AS txid,
       f.id AS fee_request_id, COALESCE(s.is_house, 1) AS is_house,
       (f.id IS NULL AND COALESCE(s.is_house, 1) = 0 AND p.address = s.receiving_address) AS went_to_seller
FROM orders o
LEFT JOIN payment_requests p ON p.order_id = o.id AND p.kind = 'order'
LEFT JOIN payment_requests f ON f.order_id = o.id AND f.kind = 'fee'
LEFT JOIN sellers s ON s.id = (SELECT seller_id FROM order_items i WHERE i.order_id = o.id ORDER BY i.id LIMIT 1)
WHERE o.ecosystem_fee_koinu > 0
ORDER BY o.created_at DESC, o.id DESC
"""


def _state(r):
    """received | waiting | review | missing | seller | refunded"""
    if r["went_to_seller"]:
        return "seller" if r["order_status"] in PAID else "missing"
    if r["fee_request_id"]:
        return {"confirmed": "received", "overpaid": "received", "awaiting": "waiting", "seen": "waiting",
                "late": "review", "underpaid": "review"}.get(r["pay_status"], "missing")
    if r["order_status"] in PAID:
        return "received"
    return {"pending_payment": "waiting", "needs_review": "review", "refunded": "refunded"}.get(r["order_status"], "missing")


def _all():
    return [dict(r, state=_state(r)) for r in query(_SQL)]


def rows(limit=300):
    """Newest first. Orders that were never paid at all are left out."""
    return [r for r in _all() if not (r["state"] == "missing" and r["order_status"] in ("expired", "cancelled"))][:limit]


def totals():
    out = {"received": 0, "waiting": 0, "review": 0, "missing": 0, "seller": 0, "refunded": 0}
    for r in rows(limit=None):
        out[r["state"]] += r["fee_koinu"]
    return out
