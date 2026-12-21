"""Public JSON API v1 (read-only). Write operations go through CSRF-protected forms
until authenticated API clients (merchant/BossOS integrations) are added."""
from flask import Blueprint, abort, jsonify, request, url_for

from .. import catalog, orders, payments
from ..money import doge_exact

bp = Blueprint("api", __name__, url_prefix="/api/v1")


def _product(p, detail=False):
    d = {
        "slug": p["slug"], "title": p["title"], "subtitle": p["subtitle"],
        "category": p["category_slug"], "seller": p["seller_slug"],
        "price": {"currency": p["price_currency"], "minor": p["price_minor"]},
        "url": url_for("shop.product", slug=p["slug"], _external=True),
    }
    if detail:
        d["description"] = p["description"]
        d["variants"] = [{"id": v["id"], "sku": v["sku"], "color": v["color"], "size": v["size"],
                          "price_minor": v["price_minor_override"] if v["price_minor_override"] is not None else p["price_minor"],
                          "in_stock": v["inventory"] is None or v["inventory"] > 0} for v in catalog.variants(p["id"])]
    return d


@bp.get("/products")
def products():
    cat = catalog.category(request.args.get("category", "")) if request.args.get("category") else None
    rows = catalog.products(category_id=cat["id"] if cat else None, q=(request.args.get("q") or None),
                            sort=request.args.get("sort", "new"), limit=min(int(request.args.get("limit", 48)), 100),
                            offset=max(int(request.args.get("offset", 0)), 0))
    return jsonify({"products": [_product(p) for p in rows]})


@bp.get("/products/<slug>")
def product(slug):
    p = catalog.product(slug=slug) or abort(404)
    return jsonify(_product(p, detail=True))


@bp.get("/categories")
def categories():
    return jsonify({"categories": [{"slug": c["slug"], "name": c["name"], "products": c["n"]} for c in catalog.categories()]})


def _payment(pr):
    return None if not pr else {
        "status": pr["status"], "address": pr["address"], "amount_doge": doge_exact(pr["amount_koinu"]),
        "confirmations": pr["confirmations"], "required_confirmations": pr["required_confirmations"],
        "expires_at": pr["expires_at"], "proof": pr["op_return_text"],
    }


@bp.get("/orders/<token>")
def order(token):
    """Order status for the holder of the order's private token (guest tracking link)."""
    o = orders.by_token(token) or abort(404)
    pr, fee = payments.for_order(o["id"]), payments.fee_for_order(o["id"])
    return jsonify({
        "number": o["number"], "status": o["status"], "status_label": orders.LABELS[o["status"]],
        "total_doge": doge_exact(o["total_koinu"]),
        "payment": _payment(pr),
        "fee_payment": _payment(fee),      # only on another seller's order; both must be paid
    })
