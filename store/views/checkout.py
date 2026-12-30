"""Bag, checkout, Dogecoin payment page, order pages and guest tracking."""
import re

from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, session, url_for

from .. import catalog, chain, orders, payments, pricing, settings
from ..db import now, query
from ..doge import payment_uri
from ..money import doge_exact
from ..security import AGREE_ERROR, agreed, audit, current_user, local_path, rate_limit

bp = Blueprint("checkout", __name__)
EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}\.[^@\s]{2,}$")
COUNTRY = re.compile(r"^[A-Z]{2}$")
PART_ORDER = ("late", "expired", "cancelled", "underpaid", "awaiting", "seen", "overpaid", "confirmed")


def _cart():
    return session.setdefault("cart", [])


def _save(cart):
    session["cart"] = [i for i in cart if i["quantity"] > 0][:50]
    session.modified = True


@bp.post("/bag/add")
def bag_add():
    try:
        vid, qty = int(request.form["variant_id"]), int(request.form.get("quantity", 1))
    except (KeyError, ValueError):
        abort(400, description="Choose an option before adding to your bag.")
    v = catalog.variant(vid)
    p = catalog.product(pid=v["product_id"]) if v and v["is_active"] else None
    if not p:
        abort(404)
    cart = _cart()
    for it in cart:
        if it["variant_id"] == vid:
            it["quantity"] = min(99, it["quantity"] + max(1, qty))
            break
    else:
        cart.append({"variant_id": vid, "quantity": max(1, min(qty, 99))})
    _save(cart)
    flash(f"Added {p['title']} to your bag.", "ok")
    return redirect(local_path(request.form.get("next"), url_for("checkout.bag")))


@bp.post("/bag/update")
def bag_update():
    cart = _cart()
    for it in cart:
        key = f"qty_{it['variant_id']}"
        if key in request.form:
            try:
                it["quantity"] = max(0, min(99, int(request.form[key])))
            except ValueError:
                pass
    if request.form.get("remove"):
        cart = [i for i in cart if str(i["variant_id"]) != request.form["remove"]]
    _save(cart)
    return redirect(url_for("checkout.bag"))


@bp.get("/bag")
def bag():
    err = None
    try:
        q = pricing.quote(_cart())
    except pricing.PricingError as e:
        q, err = None, str(e)
    return render_template("bag.html", q=q, error=err)


def _ship_from_form(f):
    ship = {k: (f.get(k) or "").strip()[:120] for k in ("name", "line1", "line2", "city", "region", "postal_code", "country", "phone")}
    ship["country"] = ship["country"].upper()
    return ship


@bp.route("/checkout", methods=["GET", "POST"])
def checkout():
    cart = _cart()
    if not cart:
        return redirect(url_for("checkout.bag"))
    if not settings.get("checkout_enabled"):
        flash("Checkout is paused right now. Your bag is saved.", "err")
        return redirect(url_for("checkout.bag"))
    me = current_user()
    f = request.form if request.method == "POST" else {}
    ship = _ship_from_form(f) if f else {"country": (request.args.get("country") or "CA").upper()}
    saved = query("SELECT * FROM addresses WHERE user_id=? ORDER BY id DESC LIMIT 1", (me["id"],), one=True) if me else None
    if not f and saved:
        ship = {k: saved[k] for k in ("name", "line1", "line2", "city", "region", "postal_code", "country", "phone")}
    rid = str(f.get("shipping_rate_id") or "")
    rate_id = int(rid) if rid.isascii() and rid.isdigit() and len(rid) < 12 else None
    errors, q = [], None
    try:
        q = pricing.quote(cart, ship.get("country"), ship.get("region"), rate_id)
    except pricing.PricingError as e:
        errors.append(str(e))
    zone, rates = pricing.cart_options(cart, ship.get("country"))
    email = (f.get("email") or (me["email"] if me and me["email"] else "")).strip()
    if request.method == "POST" and f.get("place") == "1":
        rate_limit("checkout")
        wallet_user = bool(me and me["wallet_address"])
        if email and not EMAIL.match(email):
            errors.append("That email address doesn't look right.")
        elif not email and not wallet_user:
            errors.append("Enter an email address so we can send your receipt and tracking, or sign in with your wallet.")
        if q and q.requires_shipping:
            missing = [k for k in ("name", "line1", "city", "country") if not ship.get(k)]
            if missing or not COUNTRY.match(ship.get("country", "")):
                errors.append("Fill in your name, street address, city and country.")
        if q and q.errors:
            errors += q.errors
        if q:
            from .. import dogeworld
            errors += dogeworld.cart_problems(q.lines, me)
            from .. import fightclub
            errors += fightclub.cart_problems(q.lines, me)
            from .. import artist
            errors += artist.cart_problems(q.lines, me)
        if not agreed():
            errors.append(AGREE_ERROR)
        if not errors and q:
            try:
                o = orders.create(q, email, me["id"] if me else None, ship if q.requires_shipping else None,
                                  note=(f.get("note") or "")[:500])
            except (orders.OrderError, payments.PaymentError, pricing.PricingError) as e:
                errors.append(str(e))
            else:
                if me and f.get("save_address") and q.requires_shipping:
                    from ..db import execute
                    execute("INSERT INTO addresses(user_id, name, line1, line2, city, region, postal_code, country, phone, created_at)"
                            " VALUES (?,?,?,?,?,?,?,?,?,?)", (me["id"], ship["name"], ship["line1"], ship["line2"], ship["city"],
                                                              ship["region"], ship["postal_code"], ship["country"], ship["phone"], now()))
                from .. import splits
                from ..db import execute as _x
                ref = splits.user_for_code(request.cookies.get(splits.REF_COOKIE))
                if ref and (not me or ref["id"] != me["id"]):
                    _x("UPDATE orders SET ref_user_id=? WHERE id=?", (ref["id"], o["id"]))
                audit("order.create", "order", o["number"], total_koinu=o["total_koinu"], terms=True)
                session["cart"] = []
                session.setdefault("my_orders", []).append(o["public_token"])
                session.modified = True
                return redirect(url_for("checkout.pay", token=o["public_token"]))
    return render_template("checkout.html", q=q, ship=ship, rates=rates, zone=zone, rate_id=rate_id, email=email,
                           errors=errors, saved=saved)


def _order_or_404(token):
    o = orders.by_token(token)
    if not o:
        abort(404)
    return o


@bp.get("/pay/<token>")
def pay(token):
    o = _order_or_404(token)
    ps = payments.parts(o["id"])
    if not payments.is_open(o, ps):
        return redirect(url_for("checkout.order", token=token))
    parts = [dict(p, uri=payment_uri(p["address"], p["amount_koinu"], settings.get("store_name"),
                                     f"Order {o['number']}" + (" store fee" if p["kind"] == "fee" else ""))) for p in ps]
    return render_template("pay.html", o=o, pr=parts[0], parts=parts, due=[p for p in parts if p["status"] == "awaiting"],
                           items=orders.items(o["id"]), seconds_left=max(0, parts[0]["expires_at"] - now()))


@bp.post("/pay/<token>/check")
def pay_check(token):
    o = _order_or_404(token)
    rate_limit("payment_check", token[:12])
    if not payments.for_order(o["id"]):
        abort(404)
    try:
        payments.check_order(o["id"])
        chain_ok = True
    except chain.ChainError:
        chain_ok = False
    ps = payments.parts(o["id"])
    pr = min(ps, key=lambda p: PART_ORDER.index(p["status"]))     # the part that still needs the most
    o = orders.by_token(token)
    return jsonify({
        "order_status": o["status"], "order_label": orders.LABELS[o["status"]],
        "payment_status": pr["status"], "confirmations": pr["confirmations"],
        "required_confirmations": pr["required_confirmations"], "seconds_left": max(0, pr["expires_at"] - now()),
        "parts": [{"kind": p["kind"], "status": p["status"]} for p in ps],
        "chain_ok": chain_ok, "order_url": url_for("checkout.order", token=token),
    })


@bp.get("/orders/<token>")
def order(token):
    o = _order_or_404(token)
    ps = payments.parts(o["id"])
    refunds = query("SELECT * FROM refunds WHERE order_id=? ORDER BY id DESC", (o["id"],))
    return render_template("order.html", o=o, can_pay=payments.is_open(o, ps), pays=[x for p in ps for x in payments.payments_for(p["id"])],
                           items=orders.items(o["id"]), events=orders.events(o["id"]), refunds=refunds)


@bp.route("/track", methods=["GET", "POST"])
def track():
    err = None
    if request.method == "POST":
        rate_limit("login", "track")
        number = (request.form.get("number") or "").strip().upper()
        email = (request.form.get("email") or "").strip().lower()
        o = query("SELECT public_token FROM orders WHERE number=? AND email=?", (number, email), one=True)
        if o:
            return redirect(url_for("checkout.order", token=o["public_token"]))
        err = "We couldn't find an order with that number and email."
    return render_template("track.html", error=err)
