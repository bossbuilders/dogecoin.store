"""Shipping zones, rates and taxes. The store (seller_id None) and each seller keep their own.

Every read and write takes the seller_id, so a seller can only ever see or change their own rows.
"""
from decimal import Decimal

from .db import execute, query
from .money import parse_doge, parse_fiat


class DeliveryError(Exception):
    """The message is safe to show to the person."""


def zones(seller_id):
    return query("SELECT * FROM shipping_zones WHERE seller_id IS ? ORDER BY sort_order, id", (seller_id,))


def rates(seller_id):
    return query("SELECT r.* FROM shipping_rates r JOIN shipping_zones z ON z.id=r.zone_id WHERE z.seller_id IS ? "
                 "ORDER BY r.zone_id, r.price_minor", (seller_id,))


def taxes(seller_id):
    return query("SELECT * FROM tax_rates WHERE seller_id IS ? ORDER BY country, region", (seller_id,))


def has_rate(seller_id):
    return any(r["is_active"] for r in rates(seller_id))


def _id(f, key):
    try:
        return int(f.get(key) or "")
    except ValueError:
        raise DeliveryError("That entry no longer exists. Refresh the page.")


def _changed(cur):
    if cur.rowcount != 1:
        raise DeliveryError("That entry no longer exists. Refresh the page.")


def update_shipping(f, seller_id):
    kind = f.get("kind")
    if kind == "zone":
        codes = [c.strip().upper() for c in (f.get("countries") or "").split(",") if c.strip()] or ["*"]
        if codes != ["*"] and not all(len(c) == 2 and c.isascii() and c.isalpha() for c in codes):
            raise DeliveryError("Use two-letter country codes such as CA or US,MX, or * for the rest of the world.")
        execute("INSERT INTO shipping_zones(name, countries, sort_order, seller_id) VALUES (?,?,0,?)",
                ((f.get("name") or "").strip()[:60] or ", ".join(codes), ",".join(codes), seller_id))
    elif kind == "rate":
        zone = query("SELECT id FROM shipping_zones WHERE id=? AND seller_id IS ?", (_id(f, "zone_id"), seller_id), one=True)
        if not zone:
            raise DeliveryError("That zone no longer exists. Refresh the page.")
        cur = f.get("currency") if f.get("currency") in ("DOGE", "CAD", "USD") else "DOGE"
        try:
            price = parse_doge(f.get("price") or "") if cur == "DOGE" else parse_fiat(f.get("price") or "")
        except (ValueError, TypeError, ArithmeticError):
            raise DeliveryError("Enter the price as a number. Use 0 for free shipping.")
        if price > 10 ** 15:
            raise DeliveryError("That shipping price is too high.")
        execute("INSERT INTO shipping_rates(zone_id, name, currency, price_minor, carrier_note) VALUES (?,?,?,?,?)",
                (zone["id"], (f.get("name") or "").strip()[:60] or "Shipping", cur, price, (f.get("carrier_note") or "")[:200]))
    elif kind == "toggle_rate":
        _changed(execute("UPDATE shipping_rates SET is_active = 1 - is_active WHERE id=? AND zone_id IN "
                         "(SELECT id FROM shipping_zones WHERE seller_id IS ?)", (_id(f, "id"), seller_id)))
    elif kind == "delete_zone":
        _changed(execute("DELETE FROM shipping_zones WHERE id=? AND seller_id IS ?", (_id(f, "id"), seller_id)))
    else:
        raise DeliveryError("Nothing to change.")


def update_taxes(f, seller_id):
    if f.get("kind") == "toggle":
        _changed(execute("UPDATE tax_rates SET is_active = 1 - is_active WHERE id=? AND seller_id IS ?", (_id(f, "id"), seller_id)))
        return
    try:
        # Basis points, with a tenth when needed: Quebec's 9.975% is 997.5 (SQLite keeps it as a REAL).
        bp = (Decimal(f.get("rate_percent") or "") * 100).quantize(Decimal("0.1"))
        bp = int(bp) if bp == int(bp) else float(bp)
    except (ValueError, ArithmeticError):
        raise DeliveryError("Enter the tax rate as a number, such as 5 or 9.975.")
    if not 0 <= bp <= 10000:
        raise DeliveryError("The tax rate must be between 0 and 100%.")
    country = (f.get("country") or "").strip().upper()
    if not (len(country) == 2 and country.isascii() and country.isalpha()):
        raise DeliveryError("Use a two-letter country code such as CA.")
    execute("INSERT INTO tax_rates(country, region, name, rate_bp, applies_to_shipping, seller_id) VALUES (?,?,?,?,?,?)",
            (country, (f.get("region") or "").strip().upper()[:3], (f.get("name") or "").strip()[:40] or "Tax", bp,
             1 if f.get("applies_to_shipping") else 0, seller_id))
