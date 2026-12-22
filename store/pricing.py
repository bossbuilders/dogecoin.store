"""Server-side pricing engine. The browser never supplies a price.

quote() turns cart lines + destination into a fully itemized DOGE total:
    subtotal (product prices, CAD/USD converted at a current rate)
  + shipping (zone rate set by whoever sells the items: the store or the seller)
  + tax (rates set by whoever sells the items)
  + ecosystem fee (setting, its own line)
  − discount (reserved for promotions)
The customer's wallet adds the Dogecoin network fee on top; it is shown as a
note, never folded into a line or misrepresented as a store charge.
"""
from dataclasses import dataclass, field

from . import catalog, delivery, fx, settings
from .db import query
from .money import apply_bp, fiat_to_koinu


class PricingError(Exception):
    pass


@dataclass
class Line:
    product: dict
    variant: dict
    quantity: int
    unit_currency: str
    unit_minor: int
    unit_koinu: int
    line_koinu: int
    label: str


@dataclass
class Quote:
    lines: list
    subtotal_koinu: int = 0
    shipping_koinu: int = 0
    tax_koinu: int = 0
    tax_lines: list = field(default_factory=list)
    discount_koinu: int = 0
    fee_koinu: int = 0
    fee_label: str = ""
    total_koinu: int = 0
    requires_shipping: bool = False
    shipping_rate: dict = None
    fx: dict = None        # {currency, rate_micro, source, fetched_at} when a conversion was used
    seller_ids: set = field(default_factory=set)
    errors: list = field(default_factory=list)


def _to_koinu(currency, minor, need_fx):
    if currency == "DOGE":
        return minor
    rate = fx.latest(currency)
    if rate is None:
        raise PricingError(f"Prices in {currency} need a current DOGE/{currency} exchange rate. "
                           "The store has paused checkout for these items until the rate is updated.")
    need_fx[currency] = rate
    return fiat_to_koinu(minor, rate["rate_micro"])


def variant_label(v):
    return " / ".join(x for x in (v["color"], v["size"]) if x) if v else ""


def build_lines(cart_items):
    """cart_items: [{'variant_id': int, 'quantity': int}] → (lines, fx_used, errors)"""
    lines, need_fx, errors = [], {}, []
    for it in cart_items:
        v = catalog.variant(int(it["variant_id"]))
        p = catalog.product(pid=v["product_id"]) if v and v["is_active"] else None
        if not p:
            errors.append("An item in your bag is no longer available and was removed.")
            continue
        qty = max(1, min(int(it["quantity"]), 99))
        if v["inventory"] is not None and v["inventory"] < qty:
            errors.append(f"Only {max(v['inventory'], 0)} left of {p['title']} {variant_label(v)}.".strip())
            qty = max(v["inventory"], 0)
            if qty == 0:
                continue
        unit_minor = v["price_minor_override"] if v["price_minor_override"] is not None else p["price_minor"]
        unit_k = _to_koinu(p["price_currency"], unit_minor, need_fx)
        lines.append(Line(dict(p), dict(v), qty, p["price_currency"], unit_minor, unit_k, unit_k * qty, variant_label(v)))
    return lines, need_fx, errors


def delivery_seller(seller_ids):
    """Whose shipping and taxes an order uses: a seller's id, or None for the store's own products.
    The house rates never apply to another seller's products."""
    ids = {i for i in seller_ids if i}
    others = {r["id"] for r in query("SELECT id FROM sellers WHERE is_house=0 AND id IN (%s)" % ",".join("?" * len(ids)), tuple(ids))}
    if others and len(set(seller_ids)) > 1:
        raise PricingError("Items from different sellers need separate orders for now. Check out one seller's items at a time.")
    return next(iter(others), None)


def cart_options(cart_items, country):
    """Shipping rates to offer for this bag."""
    ids = [int(i["variant_id"]) for i in cart_items]
    rows = query("SELECT DISTINCT p.seller_id FROM product_variants v JOIN products p ON p.id=v.product_id "
                 "WHERE v.is_active=1 AND p.status='active' AND v.id IN (%s)" % ",".join("?" * len(ids)), tuple(ids))
    try:
        return shipping_options(country, delivery_seller({r["seller_id"] for r in rows}))
    except PricingError:
        return None, []


def shipping_options(country, seller_id=None):
    country = (country or "").upper()
    zones = delivery.zones(seller_id)
    zone = next((z for z in zones if country in [c.strip().upper() for c in z["countries"].split(",")]), None)
    zone = zone or next((z for z in zones if z["countries"].strip() == "*"), None)
    if not zone:
        return None, []
    return zone, query("SELECT * FROM shipping_rates WHERE zone_id=? AND is_active=1 ORDER BY price_minor", (zone["id"],))


def quote(cart_items, country=None, region=None, shipping_rate_id=None):
    lines, need_fx, errors = build_lines(cart_items)
    q = Quote(lines=lines, errors=errors)
    q.subtotal_koinu = sum(l.line_koinu for l in lines)
    q.requires_shipping = any(l.product["requires_shipping"] for l in lines)
    q.seller_ids = {l.product["seller_id"] for l in lines}
    seller_id = delivery_seller(q.seller_ids) if country else None
    if q.requires_shipping and country:
        zone, rates = shipping_options(country, seller_id)
        rate = next((r for r in rates if r["id"] == shipping_rate_id), None) if shipping_rate_id else (rates[0] if rates else None)
        if rate is None:
            raise PricingError("This seller doesn't ship to that country yet." if seller_id else "We don't ship to that country yet.")
        q.shipping_rate = dict(rate)
        q.shipping_koinu = _to_koinu(rate["currency"], rate["price_minor"], need_fx)
    if country:
        taxes = query("SELECT * FROM tax_rates WHERE is_active=1 AND seller_id IS ? AND country=? AND (region='' OR region=?)",
                      (seller_id, (country or "").upper(), (region or "").upper()))
        for t in taxes:
            base = q.subtotal_koinu + (q.shipping_koinu if t["applies_to_shipping"] else 0)
            amt = apply_bp(base, t["rate_bp"])
            q.tax_lines.append({"name": t["name"], "rate_bp": t["rate_bp"], "koinu": amt})
            q.tax_koinu += amt
    if lines:
        q.fee_koinu = settings.get("ecosystem_fee_koinu")
        q.fee_label = settings.get("ecosystem_fee_label")
    q.total_koinu = q.subtotal_koinu + q.shipping_koinu + q.tax_koinu + q.fee_koinu - q.discount_koinu
    if need_fx:
        cur, r = next(iter(need_fx.items()))
        q.fx = {"currency": cur, "rate_micro": r["rate_micro"], "source": r["source"], "fetched_at": r["fetched_at"]}
    return q
