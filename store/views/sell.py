"""Seller portal: apply with OG Wallet, then manage your own products and orders once approved."""
import re

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from .. import actions, delivery, orders, shopbuilder
from ..catalog import slugify
from ..db import execute, get_db, now, query, transaction
from ..security import audit, current_user, login_required, rate_limit, role_required

bp = Blueprint("sell", __name__, url_prefix="/sell")
WEBSITE = re.compile(r"^https?://[^\s<>\"']{3,200}$")
SHIP_STATES = ("processing", "shipped", "delivered")


def my_seller(user):
    if not user:
        return None
    return query("SELECT * FROM sellers WHERE owner_user_id=? ORDER BY id DESC LIMIT 1", (user["id"],), one=True)


def _approved_seller():
    s = my_seller(current_user())
    if not s or s["status"] != "approved":
        abort(403)
    return s


@bp.get("/")
def home():
    me = current_user()
    s = my_seller(me)
    ctx = {"s": s, "enterprise": "", "biz": None, "biz_error": None}
    if request.args.get("enterprise"):                 # "Open my shop" in ShopBuilder
        ctx["enterprise"] = eid = request.args["enterprise"][:64]
        if s and s["enterprise_id"] == eid:
            ctx["enterprise"] = ""                     # already linked: just show the shop
        elif me and me["wallet_address"]:
            rate_limit("shopbuilder")
            try:
                ctx["biz"] = shopbuilder.business(eid, me["wallet_address"])
            except shopbuilder.ShopBuilderError as e:
                ctx["biz_error"] = str(e)
    if s and s["status"] == "approved":
        ctx.update(
            counts={r["status"]: r["n"] for r in
                    query("SELECT status, COUNT(*) n FROM products WHERE seller_id=? GROUP BY status", (s["id"],))},
            in_review=query("SELECT COUNT(*) n FROM products WHERE seller_id=? AND review_requested_at IS NOT NULL "
                            "AND status!='active'", (s["id"],), one=True)["n"],
            recent=_seller_orders(s["id"], limit=8),
            needs_shipping=not delivery.has_rate(s["id"]) and bool(query(
                "SELECT 1 FROM products WHERE seller_id=? AND requires_shipping=1 LIMIT 1", (s["id"],), one=True)))
    return render_template("sell/home.html", **ctx)


@bp.post("/apply")
@login_required
def apply():
    me = current_user()
    if not me["wallet_address"]:
        flash("Link your OG Wallet first. Your shop is paid to that wallet and your application is signed with it.", "err")
        return redirect(url_for("sell.home"))
    s = my_seller(me)
    if s and s["status"] in ("pending", "approved") and s["applied_at"]:
        flash("You already have an application or a shop.", "err")
        return redirect(url_for("sell.home"))
    f = request.form
    name = (f.get("business") or "").strip()[:60]
    desc = (f.get("description") or "").strip()[:500]
    web = (f.get("website") or "").strip()[:200]
    errors = []
    if len(name) < 2:
        errors.append("Enter your business name.")
    if web and not WEBSITE.match(web):
        errors.append("The website must start with https://")
    eid = (f.get("enterprise") or "").strip()
    if errors:
        for e in errors:
            flash(e, "err")
        return redirect(url_for("sell.home", enterprise=eid or None))
    details = {"business": name, "description": desc, "website": web, "receiving_address": me["wallet_address"]}
    if eid:
        try:
            details.update(_business_details(eid, me))
        except shopbuilder.ShopBuilderError as e:
            flash(str(e), "err")
            return redirect(url_for("sell.home"))
    token = actions.start("seller.apply", me, details, title="Apply to sell on Dogecoin.Store")
    return redirect(url_for("act.show", token=token))


def _business_details(eid, me):
    rate_limit("shopbuilder")
    return {"shopbuilder_business": shopbuilder.business(eid, me["wallet_address"])["name"], "enterprise_id": eid}


def _confirm_business(payload, user, seller_id):
    """Checked again when the signature arrives. Returns the enterprise ID to store, or None."""
    eid = payload.get("enterprise_id")
    if not eid:
        return None
    try:
        shopbuilder.business(eid, user["wallet_address"])
    except shopbuilder.ShopBuilderError as e:
        raise actions.ActionError(str(e))
    if query("SELECT 1 FROM sellers WHERE enterprise_id=? AND id IS NOT ?", (eid, seller_id), one=True):
        raise actions.ActionError("That business already has a shop.")
    return eid


@bp.post("/link")
@role_required("merchant")
def link():
    """Connect a shop that is already open to its owner's ShopBuilder business."""
    s, me = _approved_seller(), current_user()
    eid = (request.form.get("enterprise") or "").strip()
    try:
        details = dict(_business_details(eid, me), shop=s["name"])
        token = actions.start("seller.link", me, details, title="Connect your shop to your business")
    except (shopbuilder.ShopBuilderError, actions.ActionError) as e:
        flash(str(e), "err")
        return redirect(url_for("sell.home"))
    return redirect(url_for("act.show", token=token))


@actions.handler("seller.link")
def _link(payload, user, a):
    s = my_seller(user)
    if not s or s["status"] != "approved":
        raise actions.ActionError("Your shop isn't open.")
    execute("UPDATE sellers SET enterprise_id=? WHERE id=?", (_confirm_business(payload, user, s["id"]), s["id"]))
    flash("Your shop is connected to your ShopBuilder business.", "ok")
    return url_for("sell.home")


@actions.handler("seller.apply")
def _apply(payload, user, a):
    s = my_seller(user)
    eid = _confirm_business(payload, user, s["id"] if s else None)
    t = now()
    con = get_db()
    with transaction(con):
        if s and s["status"] in ("pending", "approved") and s["applied_at"]:
            raise actions.ActionError("You already have an application or a shop.")
        if s:
            con.execute("UPDATE sellers SET name=?, description=?, website=?, receiving_address=?, status='pending', applied_at=?,"
                        " review_note='', enterprise_id=COALESCE(?, enterprise_id) WHERE id=?",
                        (payload["business"], payload["description"], payload["website"], payload["receiving_address"], t, eid, s["id"]))
        else:
            slug = slugify(payload["business"]) or "shop"
            while con.execute("SELECT 1 FROM sellers WHERE slug=?", (slug,)).fetchone():
                slug += "-2"
            con.execute("INSERT INTO sellers(slug, name, description, website, receiving_address, owner_user_id, status, applied_at,"
                        " created_at, enterprise_id) VALUES (?,?,?,?,?,?, 'pending', ?, ?, ?)",
                        (slug, payload["business"], payload["description"], payload["website"], payload["receiving_address"],
                         user["id"], t, t, eid))
    flash("Application signed and sent. You'll be able to add products as soon as it's approved.", "ok")
    return url_for("sell.home")


def _seller_orders(seller_id, limit=200):
    return query("SELECT o.* FROM orders o WHERE o.id IN (SELECT order_id FROM order_items WHERE seller_id=?) "
                 "ORDER BY o.created_at DESC LIMIT ?", (seller_id, limit))


@bp.get("/orders")
@role_required("merchant")
def orders_list():
    s = _approved_seller()
    return render_template("sell/orders.html", s=s, rows=_seller_orders(s["id"]), labels=orders.LABELS)


@bp.route("/orders/<number>", methods=["GET", "POST"])
@role_required("merchant")
def order(number):
    s = _approved_seller()
    o = query("SELECT * FROM orders WHERE number=? AND id IN (SELECT order_id FROM order_items WHERE seller_id=?)",
              (number, s["id"]), one=True) or abort(404)
    if request.method == "POST":
        new = request.form.get("status")
        msg = (request.form.get("message") or "").strip()[:500]
        if new not in SHIP_STATES:
            abort(400)
        if o["status"] == "refund_requested":             # the customer is waiting for the store's answer, not the seller's
            flash("The customer asked for a refund. The store decides that first.", "err")
            return redirect(url_for("sell.order", number=number))
        con = get_db()
        try:
            with transaction(con):
                orders.set_status(o["id"], new, msg, current_user()["id"], con=con)
        except orders.OrderError as e:
            flash(str(e), "err")
        else:
            audit("order.status", "order", number, to=new, by="seller", seller=s["id"])
            flash("Order updated.", "ok")
        return redirect(url_for("sell.order", number=number))
    nxt = [] if o["status"] == "refund_requested" else [st for st in SHIP_STATES if st in orders.TRANSITIONS.get(o["status"], set())]
    return render_template("sell/order.html", s=s, o=o, items=orders.items(o["id"]), events=orders.events(o["id"]),
                           next_states=nxt, labels=orders.LABELS)


# ---------- each seller's own shipping and taxes ----------
@bp.route("/shipping", methods=["GET", "POST"])
@role_required("merchant")
def shipping():
    from .admin import shipping_page
    return shipping_page(_approved_seller(), "sell.shipping")


@bp.route("/taxes", methods=["GET", "POST"])
@role_required("merchant")
def taxes():
    from .admin import taxes_page
    return taxes_page(_approved_seller(), "sell.taxes")


# ---------- ÐTag payouts: pay stakeholders from your own wallet, then record the transaction ----------
def payouts_page(seller, back_endpoint):
    from .. import chain, splits
    if request.method == "POST":
        try:
            found, proof = splits.record_payout(seller["id"], request.form.get("txid"), current_user()["id"])
        except (splits.SplitError, chain.ChainError) as e:
            flash(str(e), "err")
        else:
            audit("splits.payout", "seller", seller["id"], txid=request.form.get("txid"), outputs=len(found), proof=proof)
            if proof == "proven":
                flash(f"Payout recorded for {len(found)} address(es).", "ok")
            else:
                flash("The payment is real, but it didn't come from a wallet you've signed for here, so it isn't counted yet. It counts when the "
                      "person you paid confirms it on their earnings page, or when you link that wallet and record it again.", "err")
        return redirect(url_for(back_endpoint))
    rows, unassigned = splits.ledger(seller["id"])
    from .. import payoutproof
    return render_template("sell/payouts.html", s=seller, payouts=splits.payouts(seller["id"]), wallets=sorted(payoutproof.seller_addresses(seller)), rows=rows, unassigned=unassigned,
                           owed_total=sum(r["owed"] for r in rows), og_send="https://bossbuilders.ca/wallet/hub#wallet-send")


@bp.route("/payouts", methods=["GET", "POST"])
@role_required("merchant")
def payouts():
    return payouts_page(_approved_seller(), "sell.payouts")
