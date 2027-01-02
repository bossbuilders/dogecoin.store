"""Administration. Staff: catalog + orders. Admin: also settings, money settings, users, sellers, audit log."""
import json

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, url_for

from .. import catalog, chain, delivery, fees, fx, orders, payments, settings
from ..catalog import slugify
from ..db import execute, get_db, now, query, transaction
from ..doge import is_address
from ..images import UploadError, save_image
from ..money import doge_str, parse_doge, parse_fiat
from ..security import ROLE_RANK, audit, current_user, rate_limit, role_required

bp = Blueprint("admin", __name__, url_prefix="/admin")


def _price_from_form(currency, text):
    return parse_doge(text or "0") if currency == "DOGE" else parse_fiat(text or "0")


def _price_to_form(currency, minor):
    if minor is None:
        return ""
    return doge_str(minor).replace(",", "") if currency == "DOGE" else f"{minor / 100:.2f}"


def _split_groups(p):
    if not p:
        return []
    from .. import splits
    return splits.groups(p["id"])


def _fee_koinu(text):
    v = parse_doge((text or "").strip() or "0")
    if 0 < v < payments.MIN_SEND:
        raise ValueError("wallets can't send less than 0.01 DOGE. Use 0 for no fee.")
    return str(v)


def _seller_scope():
    """Staff and admins see every product. An approved merchant sees only their own seller's products."""
    me = current_user()
    if ROLE_RANK.get(me["role"], 0) >= ROLE_RANK["staff"]:
        return None
    s = query("SELECT * FROM sellers WHERE owner_user_id=? AND status='approved'", (me["id"],), one=True)
    if not s:
        abort(403)
    return s


def _scoped_product(pid):
    p = catalog.product(pid=pid, include_inactive=True) or abort(404)
    s = _seller_scope()
    if s and p["seller_id"] != s["id"]:
        abort(404)
    return p, s


@bp.get("/")
@role_required("staff")
def dashboard():
    stats = {
        "pending": query("SELECT COUNT(*) n FROM orders WHERE status='pending_payment'", one=True)["n"],
        "to_ship": query("SELECT COUNT(*) n FROM orders WHERE status IN ('paid','processing')", one=True)["n"],
        "review": query("SELECT COUNT(*) n FROM orders WHERE status IN ('needs_review','refund_requested')", one=True)["n"],
        "products": query("SELECT COUNT(*) n FROM products WHERE status='active'", one=True)["n"],
        "paid_koinu": query("SELECT COALESCE(SUM(total_koinu),0) s FROM orders WHERE status IN ('paid','processing','shipped','delivered')", one=True)["s"],
    }
    checks = []
    stats["fees_koinu"] = fees.totals()["received"]
    if not is_address(settings.get("receiving_address") or ""):
        checks.append(("Set the house receiving address so customers can pay.", url_for("admin.settings_page")))
    if not delivery.has_rate(None):
        checks.append(("Add at least one shipping rate, or customers can't check out physical items.", url_for("admin.shipping")))
    if query("SELECT 1 FROM products WHERE status='active' AND price_currency!='DOGE' LIMIT 1", one=True) and not fx.latest("CAD"):
        checks.append(("Some prices are in CAD/USD but there's no current exchange rate.", url_for("admin.rates")))
    recent = query("SELECT * FROM orders ORDER BY created_at DESC LIMIT 10")
    return render_template("admin/dashboard.html", stats=stats, checks=checks, recent=recent)


# ---------------- products ----------------
@bp.get("/products")
@role_required("merchant")
def products():
    q = (request.args.get("q") or "").strip()
    status = request.args.get("status") or None
    sc = _seller_scope()
    rows = catalog.products(q=q or None, status=status, sort="new", limit=500, seller_id=sc["id"] if sc else None)
    return render_template("admin/products.html", rows=rows, q=q, status=status, merchant=sc)


@bp.route("/products/new", methods=["GET", "POST"])
@bp.route("/products/<int:pid>", methods=["GET", "POST"])
@role_required("merchant")
def product_edit(pid=None):
    sc = _seller_scope()
    p, _ = _scoped_product(pid) if pid else (None, sc)
    if request.method == "POST":
        f = request.form
        title = (f.get("title") or "").strip()[:140]
        currency = f.get("price_currency") if f.get("price_currency") in ("DOGE", "CAD", "USD") else "DOGE"
        try:
            price = _price_from_form(currency, f.get("price"))
            compare = _price_from_form(currency, f.get("compare_at")) if f.get("compare_at") else None
        except ValueError as e:
            flash(f"Price: {e}", "err")
            return redirect(request.url)
        if not title:
            flash("Give the product a title.", "err")
            return redirect(request.url)
        fields = dict(
            title=title, subtitle=(f.get("subtitle") or "")[:200], description=(f.get("description") or "")[:8000],
            category_id=int(f.get("category_id") or 0) or None, seller_id=int(f.get("seller_id") or 0) or None,
            price_currency=currency, price_minor=price, compare_at_minor=compare,
            requires_shipping=1 if f.get("requires_shipping") else 0, is_customizable=1 if f.get("is_customizable") else 0,
            status=f.get("status") if f.get("status") in ("draft", "active", "archived") else "draft",
            is_featured=1 if f.get("is_featured") else 0, weight_grams=int(f.get("weight_grams") or 0) or None, updated_at=now())
        if not sc:  # only the house links products to DogeWorld items
            key = (f.get("dogeworld_item_key") or "").strip() or None
            if key and not query("SELECT 1 FROM dogeworld_items WHERE key=?", (key,), one=True):
                flash("Unknown DogeWorld item.", "err")
                return redirect(request.url)
            fields["dogeworld_item_key"] = key
            fc = (f.get("game_entries") or "").strip()
            fields["game_entries"] = int(fc) if fc.isdigit() and 1 <= int(fc) <= 1000 else None
            ac = (f.get("artist_credits") or "").strip()
            fields["artist_credits"] = int(ac) if ac.isdigit() and 1 <= int(ac) <= 1000 else None
        if sc:  # merchants: own seller only, no featuring, and going live needs an admin's approval
            current = p["status"] if p else "draft"
            fields.update(seller_id=sc["id"], is_featured=p["is_featured"] if p else 0)
            if fields["status"] == "active" and current != "active":
                fields["status"] = current
            if f.get("submit_review") and fields["status"] != "active":
                fields.update(review_requested_at=now(), review_note="")
        con = get_db()
        with transaction(con):
            if p:
                con.execute("UPDATE products SET " + ", ".join(f"{k}=?" for k in fields) + " WHERE id=?", (*fields.values(), p["id"]))
                pid = p["id"]
            else:
                slug = slugify(f.get("slug") or title)
                while con.execute("SELECT 1 FROM products WHERE slug=?", (slug,)).fetchone():
                    slug += "-2"
                fields.update(slug=slug, created_at=now())
                pid = con.execute(f"INSERT INTO products({', '.join(fields)}) VALUES ({', '.join('?' * len(fields))})",
                                  tuple(fields.values())).lastrowid
                con.execute("INSERT INTO product_variants(product_id, sku) VALUES (?, NULL)", (pid,))
            if not sc:
                con.execute("DELETE FROM product_collections WHERE product_id=?", (pid,))
                for cid in f.getlist("collections"):
                    con.execute("INSERT OR IGNORE INTO product_collections(product_id, collection_id) VALUES (?,?)", (pid, int(cid)))
        audit("product.save", "product", pid, status=fields["status"], price=f"{currency}:{price}")
        flash("Sent for review. It goes live once it's approved." if sc and f.get("submit_review") else "Product saved.", "ok")
        return redirect(url_for("admin.product_edit", pid=pid))
    return render_template("admin/product_edit.html", p=p, variants=catalog.variants(pid, active_only=False) if p else [],
                           images=catalog.images(pid) if p else [], cats=catalog.categories(active_only=False),
                           cols=catalog.collections(active_only=False),
                           sellers=query("SELECT * FROM sellers ORDER BY is_house DESC, name"), merchant=sc,
                           split_groups=_split_groups(p),
                           dw_items=query("SELECT key, name, slot FROM dogeworld_items WHERE is_starter=0 ORDER BY slot, sort_order"),
                           in_cols={c["id"] for c in catalog.product_collections(pid)} if p else set(),
                           price_text=_price_to_form(p["price_currency"], p["price_minor"]) if p else "0",
                           compare_text=_price_to_form(p["price_currency"], p["compare_at_minor"]) if p else "")


@bp.post("/products/<int:pid>/variants")
@role_required("merchant")
def variants_save(pid):
    p, _ = _scoped_product(pid)
    f = request.form
    con = get_db()
    try:
        with transaction(con):
            for v in catalog.variants(pid, active_only=False):
                k = str(v["id"])
                if f.get(f"delete_{k}"):
                    used = con.execute("SELECT 1 FROM order_items WHERE variant_id=?", (v["id"],)).fetchone()
                    if used:
                        con.execute("UPDATE product_variants SET is_active=0 WHERE id=?", (v["id"],))
                    else:
                        con.execute("DELETE FROM product_variants WHERE id=?", (v["id"],))
                    continue
                inv = f.get(f"inventory_{k}", "").strip()
                ov = f.get(f"price_{k}", "").strip()
                con.execute("UPDATE product_variants SET color=?, size=?, sku=?, inventory=?, price_minor_override=?, is_active=? WHERE id=?",
                            ((f.get(f"color_{k}") or "")[:40], (f.get(f"size_{k}") or "")[:20], (f.get(f"sku_{k}") or "").strip() or None,
                             int(inv) if inv else None, _price_from_form(p["price_currency"], ov) if ov else None,
                             1 if f.get(f"active_{k}") else 0, v["id"]))
            # Quick-add a matrix: colors × sizes
            colors = [c.strip() for c in (f.get("new_colors") or "").split(",") if c.strip()]
            sizes = [s.strip() for s in (f.get("new_sizes") or "").split(",") if s.strip()]
            for c in colors or [""]:
                for s in sizes or [""]:
                    if not c and not s:
                        continue
                    if not con.execute("SELECT 1 FROM product_variants WHERE product_id=? AND color=? AND size=?", (pid, c, s)).fetchone():
                        con.execute("INSERT INTO product_variants(product_id, color, size) VALUES (?,?,?)", (pid, c[:40], s[:20]))
    except ValueError as e:
        flash(f"Variant price: {e}", "err")
    except Exception as e:  # unique SKU etc.
        flash(f"Couldn't save options: {e}", "err")
    else:
        audit("product.variants", "product", pid)
        flash("Options saved.", "ok")
    return redirect(url_for("admin.product_edit", pid=pid) + "#options")


@bp.post("/products/<int:pid>/splits")
@role_required("merchant")
def splits_save(pid):
    from .. import splits
    _scoped_product(pid)
    f = request.form
    act = f.get("action")
    try:
        if act == "add_group":
            splits.add_group(pid, f.get("name"), f.get("kind"), f.get("pct"))
        elif act == "update_group":
            splits.update_group(pid, int(f.get("group_id") or 0), f.get("name"), f.get("pct"))
        elif act == "delete_group":
            splits.delete_group(pid, int(f.get("group_id") or 0))
        elif act == "add_member":
            splits.add_member(pid, int(f.get("group_id") or 0), f.get("address"), f.get("label"), f.get("weight") or 1)
        elif act == "remove_member":
            splits.remove_member(pid, int(f.get("member_id") or 0))
        else:
            abort(400)
    except splits.SplitError as e:
        flash(str(e), "err")
    else:
        audit("product.splits." + act, "product", pid)
        flash("Revenue split updated. It applies to sales from now on.", "ok")
    return redirect(url_for("admin.product_edit", pid=pid) + "#split")


@bp.post("/products/<int:pid>/images")
@role_required("merchant")
def images_upload(pid):
    _scoped_product(pid)
    rate_limit("upload")
    f = request.files.get("image")
    if not f:
        flash("Choose an image to upload.", "err")
    else:
        try:
            name = save_image(f)
        except UploadError as e:
            flash(str(e), "err")
        else:
            n = query("SELECT COUNT(*) n FROM product_images WHERE product_id=?", (pid,), one=True)["n"]
            execute("INSERT INTO product_images(product_id, path, alt, sort_order) VALUES (?,?,?,?)",
                    (pid, "upload:" + name, (request.form.get("alt") or "")[:200], n))
            audit("product.image_add", "product", pid, file=name)
            flash("Image added.", "ok")
    return redirect(url_for("admin.product_edit", pid=pid) + "#images")


@bp.post("/products/<int:pid>/images/<int:iid>/delete")
@role_required("merchant")
def image_delete(pid, iid):
    _scoped_product(pid)
    execute("DELETE FROM product_images WHERE id=? AND product_id=?", (iid, pid))
    audit("product.image_delete", "product", pid, image=iid)
    return redirect(url_for("admin.product_edit", pid=pid) + "#images")


# ---------------- categories & collections (no code change needed to add more) ----------------
@bp.route("/categories", methods=["GET", "POST"])
@role_required("staff")
def categories():
    return _taxonomy("categories", "Categories")


@bp.route("/collections", methods=["GET", "POST"])
@role_required("staff")
def collections():
    return _taxonomy("collections", "Collections")


def _taxonomy(table, title):
    if request.method == "POST":
        f = request.form
        name = (f.get("name") or "").strip()[:80]
        if f.get("id"):
            execute(f"UPDATE {table} SET name=?, description=?, sort_order=?, is_active=? WHERE id=?",
                    (name, (f.get("description") or "")[:500], int(f.get("sort_order") or 0), 1 if f.get("is_active") else 0, int(f["id"])))
        elif name:
            slug = slugify(f.get("slug") or name)
            if query(f"SELECT 1 FROM {table} WHERE slug=?", (slug,), one=True):
                flash("That name is already used.", "err")
                return redirect(request.url)
            execute(f"INSERT INTO {table}(slug, name, description, sort_order) VALUES (?,?,?,?)",
                    (slug, name, (f.get("description") or "")[:500], int(f.get("sort_order") or 0)))
        audit(f"{table}.save", table, f.get("id") or name)
        flash("Saved.", "ok")
        return redirect(request.url)
    rows = catalog.categories(active_only=False) if table == "categories" else catalog.collections(active_only=False)
    return render_template("admin/taxonomy.html", rows=rows, title=title, table=table)


# ---------------- orders ----------------
@bp.get("/orders")
@role_required("staff")
def orders_list():
    st = request.args.get("status") or ""
    q = (request.args.get("q") or "").strip()
    sql, args = "SELECT * FROM orders WHERE 1=1", []
    if st:
        sql += " AND status=?"; args.append(st)
    if q:
        sql += " AND (number LIKE ? OR email LIKE ?)"; args += [f"%{q}%", f"%{q}%"]
    rows = query(sql + " ORDER BY created_at DESC LIMIT 300", tuple(args))
    return render_template("admin/orders.html", rows=rows, st=st, q=q, labels=orders.LABELS)


@bp.get("/orders/<number>")
@role_required("staff")
def order_detail(number):
    o = query("SELECT * FROM orders WHERE number=?", (number,), one=True) or abort(404)
    parts = [dict(p, pays=payments.payments_for(p["id"])) for p in payments.parts(o["id"])]
    return render_template("admin/order.html", o=o, parts=parts,
                           items=orders.items(o["id"]), events=orders.events(o["id"]),
                           refunds=query("SELECT * FROM refunds WHERE order_id=? ORDER BY id DESC", (o["id"],)),
                           next_states=sorted(orders.TRANSITIONS.get(o["status"], set())), labels=orders.LABELS)


@bp.post("/orders/<number>/status")
@role_required("staff")
def order_status(number):
    o = query("SELECT * FROM orders WHERE number=?", (number,), one=True) or abort(404)
    new = request.form.get("status")
    msg = (request.form.get("message") or "").strip()[:500]
    if new == "paid" and o["status"] in ("needs_review", "expired"):
        pr = payments.for_order(o["id"])
        if not payments.payments_for(pr["id"]):
            flash("Attach the on-chain payment before marking this order paid.", "err")
            return redirect(url_for("admin.order_detail", number=number))
    con = get_db()
    try:
        with transaction(con):
            orders.set_status(o["id"], new, msg, current_user()["id"], con=con)
    except orders.OrderError as e:
        flash(str(e), "err")
    else:
        audit("order.status", "order", number, to=new, message=msg)
        flash("Order updated.", "ok")
    return redirect(url_for("admin.order_detail", number=number))


@bp.post("/orders/<number>/note")
@role_required("staff")
def order_note(number):
    o = query("SELECT * FROM orders WHERE number=?", (number,), one=True) or abort(404)
    msg = (request.form.get("message") or "").strip()[:500]
    if msg:
        orders.add_event(o["id"], o["status"], msg, current_user()["id"])
        audit("order.note", "order", number)
    return redirect(url_for("admin.order_detail", number=number))


@bp.post("/orders/<number>/check-payment")
@role_required("staff")
def order_check_payment(number):
    o = query("SELECT * FROM orders WHERE number=?", (number,), one=True) or abort(404)
    try:
        payments.check_order(o["id"])
        flash("Checked the blockchain.", "ok")
    except chain.ChainError as e:
        flash(f"Couldn't read the blockchain: {e}", "err")
    return redirect(url_for("admin.order_detail", number=number))


@bp.post("/orders/<number>/attach-payment")
@role_required("admin")
def order_attach_payment(number):
    o = query("SELECT * FROM orders WHERE number=?", (number,), one=True) or abort(404)
    pr = payments.fee_for_order(o["id"]) if request.form.get("part") == "fee" else payments.for_order(o["id"])
    if not pr:
        abort(404)
    txid = (request.form.get("txid") or "").strip().lower()
    try:
        status = payments.attach_manual(pr["id"], txid, int(request.form.get("vout") or 0), current_user()["id"])
    except (payments.PaymentError, chain.ChainError, ValueError) as e:
        flash(str(e), "err")
    else:
        audit("payment.attach", "order", number, txid=txid, result=status)
        flash(f"Payment attached ({status}). Review the amount before changing the order status.", "ok")
    return redirect(url_for("admin.order_detail", number=number))


@bp.post("/refunds/<int:rid>")
@role_required("admin")
def refund_action(rid):
    r = query("SELECT * FROM refunds WHERE id=?", (rid,), one=True) or abort(404)
    o = query("SELECT * FROM orders WHERE id=?", (r["order_id"],), one=True)
    act = request.form.get("action")
    con = get_db()
    try:
        if act == "approve" and r["status"] == "requested":
            amt = parse_doge(request.form.get("amount") or "0")
            if amt <= 0 or amt > o["total_koinu"] + 100_000:
                raise ValueError("Refund amount must be more than 0 and no more than the order total.")
            execute("UPDATE refunds SET status='approved', amount_koinu=?, decided_by=?, updated_at=? WHERE id=?",
                    (amt, current_user()["id"], now(), rid))
        elif act == "reject" and r["status"] == "requested":
            with transaction(con):
                con.execute("UPDATE refunds SET status='rejected', decided_by=?, updated_at=? WHERE id=?", (current_user()["id"], now(), rid))
                prev = con.execute("SELECT status FROM order_events WHERE order_id=? AND status NOT IN ('refund_requested') "
                                   "ORDER BY at DESC, id DESC LIMIT 1", (o["id"],)).fetchone()
                orders.set_status(o["id"], prev["status"] if prev else "paid", "Refund request declined: " +
                                  (request.form.get("message") or "")[:300], current_user()["id"], con=con, force=True)
        elif act == "sent" and r["status"] == "approved":
            txid = (request.form.get("txid") or "").strip().lower()
            outs, _ = chain.received(r["refund_address"])
            got = sum(x.value_koinu for x in outs if x.txid == txid)
            if got < r["amount_koinu"]:
                raise ValueError("That transaction doesn't send the approved amount to the customer's refund address (yet).")
            with transaction(con):
                con.execute("UPDATE refunds SET status='verified', txid=?, updated_at=? WHERE id=?", (txid, now(), rid))
                orders.set_status(o["id"], "refunded", f"Refund sent on chain: {txid[:16]}…", current_user()["id"], con=con)
        else:
            raise ValueError("That action isn't available for this refund.")
    except (ValueError, chain.ChainError, orders.OrderError) as e:
        flash(str(e), "err")
    else:
        audit("refund." + act, "order", o["number"], refund=rid)
        flash("Refund updated.", "ok")
    return redirect(url_for("admin.order_detail", number=o["number"]))


# ---------------- approvals (each decision is signed in OG Wallet) ----------------
APPROVAL_TARGETS = ("seller", "product", "ad", "ad_creative")


@bp.get("/approvals")
@role_required("admin")
def approvals():
    return render_template(
        "admin/approvals.html",
        sellers=query("SELECT s.*, u.wallet_address AS owner_wallet FROM sellers s LEFT JOIN users u ON u.id=s.owner_user_id "
                      "WHERE s.status='pending' AND s.applied_at IS NOT NULL ORDER BY s.applied_at"),
        products=query("SELECT p.*, s.name AS seller_name FROM products p LEFT JOIN sellers s ON s.id=p.seller_id "
                       "WHERE p.review_requested_at IS NOT NULL AND p.status!='active' ORDER BY p.review_requested_at"),
        ads=query("SELECT a.*, sl.name AS slot_name FROM ads a JOIN ad_slots sl ON sl.id=a.slot_id "
                  "WHERE a.status='in_review' ORDER BY a.updated_at"),
        creatives=query("SELECT a.*, sl.name AS slot_name FROM ads a JOIN ad_slots sl ON sl.id=a.slot_id "
                        "WHERE a.pending_image_path IS NOT NULL AND a.status IN ('approved','in_review') ORDER BY a.updated_at"),
        images={p_["id"]: catalog.images(p_["id"]) for p_ in query(
            "SELECT id FROM products WHERE review_requested_at IS NOT NULL AND status!='active'")})


def _approval_label(target, tid):
    if target == "seller":
        r = query("SELECT name FROM sellers WHERE id=?", (tid,), one=True)
    elif target == "product":
        r = query("SELECT title AS name FROM products WHERE id=?", (tid,), one=True)
    else:
        r = query("SELECT title AS name FROM ads WHERE id=?", (tid,), one=True)
    return r["name"] if r else None


@bp.post("/approvals/decide")
@role_required("admin")
def approvals_decide():
    from .. import actions
    f = request.form
    target, decision = f.get("target"), f.get("decision")
    if target not in APPROVAL_TARGETS or decision not in ("approve", "reject"):
        abort(400)
    tid = int(f.get("id") or 0)
    name = _approval_label(target, tid) or abort(404)
    label = {"seller": "seller", "product": "product", "ad": "ad", "ad_creative": "new ad image"}[target]
    try:
        token = actions.start("admin.decide", current_user(), {
            "decision": decision, "target": target, "id": tid, "name": name, "note": (f.get("note") or "").strip()[:300]},
            title=f"{decision.capitalize()} {label}: {name}")
    except actions.ActionError as e:
        flash(str(e), "err")
        return redirect(url_for("admin.approvals"))
    return redirect(url_for("act.show", token=token))


def _decide(payload, user, a):
    from .. import actions, ads
    fresh = query("SELECT role FROM users WHERE id=?", (user["id"],), one=True)
    if not fresh or fresh["role"] != "admin":
        raise actions.ActionError("Only an admin can approve.")
    target, tid, ok, note, t = payload["target"], int(payload["id"]), payload["decision"] == "approve", payload["note"], now()
    con = get_db()
    with transaction(con):
        if target == "seller":
            sel = con.execute("SELECT * FROM sellers WHERE id=?", (tid,)).fetchone()
            if not sel or sel["status"] != "pending":
                raise actions.ActionError("That application was already decided.")
            con.execute("UPDATE sellers SET status=?, reviewed_at=?, review_note=? WHERE id=?",
                        ("approved" if ok else "suspended", t, note, tid))
            if ok and sel["owner_user_id"]:
                con.execute("UPDATE users SET role='merchant' WHERE id=? AND role='customer'", (sel["owner_user_id"],))
        elif target == "product":
            p_ = con.execute("SELECT * FROM products WHERE id=?", (tid,)).fetchone()
            if not p_ or not p_["review_requested_at"]:
                raise actions.ActionError("That product isn't waiting for review.")
            con.execute("UPDATE products SET status=?, review_requested_at=NULL, review_note=?, updated_at=? WHERE id=?",
                        ("active" if ok else p_["status"], note, t, tid))
        elif target == "ad":
            ads.decide(con, tid, ok, note)
        else:
            ads.decide_creative(con, tid, ok, note)
    flash(f"{'Approved' if ok else 'Rejected'}: {payload['name']}.", "ok")
    return url_for("admin.approvals")


def _register_actions():
    from .. import actions
    actions.handler("admin.decide")(_decide)


_register_actions()


# ---------------- advertising ----------------
@bp.route("/ads", methods=["GET", "POST"])
@role_required("admin")
def ads_page():
    from .. import ads
    if request.method == "POST":
        if request.form.get("sync"):
            try:
                ads.sync(force=True)
                flash("Checked the blockchain for ad payments.", "ok")
            except chain.ChainError as e:
                flash(f"Couldn't read the blockchain: {e}", "err")
        else:
            sid = int(request.form.get("slot_id") or 0)
            try:
                price = parse_doge(request.form.get("price") or "0")
            except ValueError as e:
                flash(f"Price: {e}", "err")
                return redirect(url_for("admin.ads_page"))
            execute("UPDATE ad_slots SET name=?, description=?, price_koinu_week=?, is_active=? WHERE id=?",
                    ((request.form.get("name") or "")[:60], (request.form.get("description") or "")[:300], price,
                     1 if request.form.get("is_active") else 0, sid))
            audit("ads.slot", "ad_slot", sid, price=price)
            flash("Ad space saved.", "ok")
        return redirect(url_for("admin.ads_page"))
    return render_template("admin/ads.html", slots=ads.slots(active_only=False), addr=ads.address(),
                           rows=query("SELECT a.*, sl.name AS slot_name FROM ads a JOIN ad_slots sl ON sl.id=a.slot_id "
                                      "ORDER BY a.created_at DESC LIMIT 200"), now=now())


# ---------------- ÐTag payouts for the house (Dogecoin.Store's own products) ----------------
@bp.route("/payouts", methods=["GET", "POST"])
@role_required("admin")
def payouts():
    from .sell import payouts_page
    house = query("SELECT * FROM sellers WHERE is_house=1 LIMIT 1", one=True) or abort(404)
    return payouts_page(house, "admin.payouts")


# ---------------- tip jar ----------------
@bp.route("/tips", methods=["GET", "POST"])
@role_required("admin")
def tips_page():
    from .. import tips
    if request.method == "POST":
        if request.form.get("sync"):
            try:
                n = tips.sync(force=True)
                flash(f"Tip jar synced. {n} new tip(s).", "ok")
            except chain.ChainError as e:
                flash(f"Couldn't read the blockchain: {e}", "err")
        elif request.form.get("tip_id"):
            tid = int(request.form["tip_id"])
            hide = 1 if request.form.get("hide") == "1" else 0
            execute("UPDATE tips SET hidden=?, updated_at=? WHERE id=?", (hide, now(), tid))
            audit("tip.hide" if hide else "tip.show", "tip", tid)
            flash("Tip note hidden from the wall." if hide else "Tip note visible again.", "ok")
        return redirect(url_for("admin.tips_page"))
    w = tips.wall(limit=200)
    return render_template("admin/tips.html", w=w, addr=tips.address(), short=tips.short)


# ---------------- settings, shipping, taxes, rates ----------------
@bp.route("/settings", methods=["GET", "POST"])
@role_required("admin")
def settings_page():
    if request.method == "POST":
        changed = {}
        for k in settings.DEFAULTS:
            t = settings.DEFAULTS[k][0]
            if t == "bool":
                raw = "1" if request.form.get(k) else "0"
            elif k in request.form:
                raw = request.form[k]
            else:
                continue
            if k == "fee_address" and raw.strip() and not is_address(raw.strip()):
                flash("The platform fee address isn't a valid Dogecoin address. Nothing was saved.", "err")
                return redirect(request.url)
            if k.startswith("fee_") and k.endswith("_doge"):
                try:
                    v = float(raw.strip() or "0")
                    assert 0 <= v <= 1_000_000
                except (ValueError, AssertionError):
                    flash(f"{settings.DEFAULTS[k][2]} must be a DOGE amount like 1 or 0.5. Nothing was saved.", "err")
                    return redirect(request.url)
            if k == "receiving_address" and raw.strip() and not is_address(raw.strip()):
                flash("The receiving address isn't a valid Dogecoin address. Nothing was saved.", "err")
                return redirect(request.url)
            if k == "ads_address" and raw.strip():
                others = {(request.form.get(x) or settings.get(x) or "").strip() for x in ("receiving_address", "tip_address")}
                if not is_address(raw.strip()) or raw.strip() in others:
                    flash("The advertising address must be a valid Dogecoin address, separate from the order and tip addresses."
                          " Nothing was saved.", "err")
                    return redirect(request.url)
            if k == "tip_address" and raw.strip():
                order_addr = (request.form.get("receiving_address") or settings.get("receiving_address") or "").strip()
                if not is_address(raw.strip()):
                    flash("The tip jar address isn't a valid Dogecoin address. Nothing was saved.", "err")
                    return redirect(request.url)
                if raw.strip() == order_addr:
                    flash("Use a separate address for tips. Every payment to the tip address shows on the public tip wall,"
                          " so it can't be the order address. Nothing was saved.", "err")
                    return redirect(request.url)
            if k == "ecosystem_fee_koinu":
                try:
                    raw = _fee_koinu(raw)
                except ValueError as e:
                    flash(f"Ecosystem fee: {e}", "err")
                    return redirect(request.url)
            old = settings.get(k)
            try:
                new = settings.set_value(k, raw, current_user()["id"])
            except ValueError as e:
                flash(f"{settings.DEFAULTS[k][2]}: {e}", "err")
                return redirect(request.url)
            if new != old:
                changed[k] = {"from": old, "to": new}
        audit("settings.update", "settings", "", changed=changed)
        flash("Settings saved." if changed else "No changes.", "ok")
        return redirect(request.url)
    from .wallet import preview_code
    h = (current_app.config.get("WALLET_HOST") or "").strip()
    wallet_test = (f"https://{h}" if h else request.host_url.rstrip("/")) + "/wallet/?preview=" + preview_code()
    from . import social
    h = social.host()
    social_test = (f"https://{h}" if h else request.host_url.rstrip("/")) + "/social/?preview=" + social.preview_code() if social.relays() else None
    from .. import actionfees
    return render_template("admin/settings.html", defs=settings.DEFAULTS, values=settings.all_settings(), wallet_test=wallet_test, social_test=social_test,
                           fees=actionfees.collected(50), fee_to=actionfees.address(), made=actionfees.inscriptions(50))


def shipping_page(seller, endpoint):
    """Shipping zones and rates. seller None = the store's own; the seller portal passes its own seller."""
    sid = seller["id"] if seller else None
    if request.method == "POST":
        try:
            delivery.update_shipping(request.form, sid)
        except delivery.DeliveryError as e:
            flash(str(e), "err")
        else:
            audit("shipping.update", "shipping", request.form.get("kind"), seller=sid)
            flash("Shipping updated.", "ok")
        return redirect(url_for(endpoint))
    return render_template("admin/shipping.html", zones=delivery.zones(sid), rates=delivery.rates(sid), seller=seller)


def taxes_page(seller, endpoint):
    sid = seller["id"] if seller else None
    if request.method == "POST":
        try:
            delivery.update_taxes(request.form, sid)
        except delivery.DeliveryError as e:
            flash(str(e), "err")
        else:
            audit("tax.update", "tax", request.form.get("kind") or "add", seller=sid)
            flash("Taxes updated.", "ok")
        return redirect(url_for(endpoint))
    return render_template("admin/taxes.html", rows=delivery.taxes(sid), seller=seller)


@bp.route("/shipping", methods=["GET", "POST"])
@role_required("admin")
def shipping():
    return shipping_page(None, "admin.shipping")


@bp.route("/taxes", methods=["GET", "POST"])
@role_required("admin")
def taxes():
    return taxes_page(None, "admin.taxes")


@bp.route("/rates", methods=["GET", "POST"])
@role_required("admin")
def rates():
    if request.method == "POST":
        try:
            if request.form.get("kind") == "fetch":
                got = fx.fetch_coingecko()
                flash(f"Fetched from CoinGecko: {', '.join(got) or 'nothing'}.", "ok")
            else:
                fx.record(request.form.get("currency"), request.form.get("rate"), "manual:" + (current_user()["email"] or "admin"))
                flash("Rate saved.", "ok")
            audit("fx.update", "fx", request.form.get("kind") or "manual")
        except Exception as e:
            flash(f"Couldn't update the rate: {e}", "err")
        return redirect(request.url)
    return render_template("admin/rates.html", rows=query("SELECT * FROM fx_rates ORDER BY fetched_at DESC LIMIT 50"),
                           cad=fx.latest("CAD"), usd=fx.latest("USD"))


# ---------------- store fees ----------------
@bp.route("/fees", methods=["GET", "POST"])
@role_required("admin")
def fees_page():
    if request.method == "POST":
        try:
            new = {"ecosystem_fee_koinu": _fee_koinu(request.form.get("amount"))}
        except ValueError as e:
            flash(f"Store fee: {e}", "err")
            return redirect(request.url)
        if (request.form.get("label") or "").strip():
            new["ecosystem_fee_label"] = request.form["label"].strip()[:40]
        changed = {}
        for k, raw in new.items():
            old, val = settings.get(k), settings.set_value(k, raw, current_user()["id"])
            if val != old:
                changed[k] = {"from": old, "to": val}
        audit("settings.update", "settings", "", changed=changed)
        flash("Store fee saved. It applies to new orders." if changed else "No changes.", "ok")
        return redirect(request.url)
    return render_template("admin/fees.html", rows=fees.rows(), totals=fees.totals(), values=settings.all_settings())


# ---------------- users, sellers, audit ----------------
@bp.route("/users", methods=["GET", "POST"])
@role_required("admin")
def users():
    if request.method == "POST":
        uid, role = int(request.form["id"]), request.form.get("role")
        if role not in ROLE_RANK:
            abort(400)
        if uid == current_user()["id"] and role != "admin":
            flash("You can't remove your own admin role.", "err")
        else:
            execute("UPDATE users SET role=?, is_active=? WHERE id=?", (role, 1 if request.form.get("is_active") else 0, uid))
            audit("user.role", "user", uid, role=role)
            flash("User updated.", "ok")
        return redirect(request.url)
    return render_template("admin/users.html", rows=query("SELECT * FROM users ORDER BY created_at DESC LIMIT 500"), roles=ROLE_RANK)


@bp.route("/sellers", methods=["GET", "POST"])
@role_required("admin")
def sellers():
    if request.method == "POST":
        f = request.form
        addr = (f.get("receiving_address") or "").strip()
        if addr and not is_address(addr):
            flash("That receiving address isn't a valid Dogecoin address.", "err")
            return redirect(request.url)
        status = f.get("status") if f.get("status") in ("pending", "approved", "suspended") else "pending"
        if f.get("id"):
            execute("UPDATE sellers SET name=?, description=?, receiving_address=?, status=? WHERE id=?",
                    ((f.get("name") or "")[:80], (f.get("description") or "")[:500], addr or None, status, int(f["id"])))
        else:
            execute("INSERT INTO sellers(slug, name, description, receiving_address, status, created_at) VALUES (?,?,?,?,?,?)",
                    (slugify(f.get("name") or "seller"), (f.get("name") or "")[:80], (f.get("description") or "")[:500],
                     addr or None, status, now()))
        audit("seller.save", "seller", f.get("id") or f.get("name"), status=status, address=addr)
        flash("Seller saved.", "ok")
        return redirect(request.url)
    return render_template("admin/sellers.html", rows=query("SELECT * FROM sellers ORDER BY is_house DESC, name"))


@bp.get("/audit")
@role_required("admin")
def audit_log():
    rows = query("SELECT a.*, u.email, u.wallet_address FROM audit_log a LEFT JOIN users u ON u.id=a.actor_user_id "
                 "ORDER BY a.id DESC LIMIT 500")
    return render_template("admin/audit.html", rows=rows)


# ---------------- DogeWorld games ----------------
@bp.route("/games", methods=["GET", "POST"])
@role_required("admin")
def games():
    from .. import games as g
    if request.method == "POST":
        f = request.form
        key = f.get("key", "")
        row = g.game(key)
        if f.get("grant_to") is not None:
            addr = (f.get("grant_to") or "").strip()
            n = int(f.get("grant_n") or 0) if (f.get("grant_n") or "").lstrip("-").isdigit() else 0
            u = query("SELECT id FROM users WHERE wallet_address=?", (addr,), one=True)
            if not u or not (-1000 <= n <= 1000) or n == 0:
                flash("Grant: enter a wallet address that has signed in, and a number of entries (1 to 1000, or negative to remove).", "err")
            else:
                con = get_db()
                with transaction(con):
                    g.grant(con, u["id"], n)
                audit("games.grant", "user", u["id"], entries=n)
                flash(f"{'Granted' if n > 0 else 'Removed'} {abs(n)} game entries.", "ok")
            return redirect(url_for("admin.games"))
        if not row:
            abort(404)
        name = (f.get("name") or row["name"]).strip()[:60] or row["name"]
        execute("UPDATE games SET name=?, tagline=?, enabled=?, ranked_enabled=?, sort_order=?, updated_at=? WHERE key=?",
                (name, (f.get("tagline") or "")[:160], 1 if f.get("enabled") else 0, 1 if f.get("ranked_enabled") else 0,
                 int(f.get("sort_order") or 0) if (f.get("sort_order") or "0").lstrip("-").isdigit() else row["sort_order"], now(), key))
        audit("games.save", "game", None, key=key, enabled=bool(f.get("enabled")), ranked=bool(f.get("ranked_enabled")))
        flash(f"{name} saved. Players see the change next time they open DogeWorld.", "ok")
        return redirect(url_for("admin.games"))
    passes = query("SELECT id, title, status, game_entries, price_currency, price_minor FROM products WHERE game_entries IS NOT NULL ORDER BY game_entries")
    played = {r["game"]: r for r in query("SELECT game, COUNT(*) n, SUM(ranked) r FROM matches WHERE started_at>? GROUP BY game", (now() - 30 * 86400,))}
    return render_template("admin/games.html", games=g.all_games(), passes=passes, played=played)


# ---------- Doginal collections (approved for DogeWorld and verified in the marketplace) ----------
@bp.route("/doginal-collections", methods=["GET", "POST"])
@role_required("admin")
def doginal_collections():
    from .. import collections as C
    if request.method == "POST":
        f = request.form
        try:
            cid, n = C.save_collection(f.get("slug"), f.get("name"), f.get("description"), f.get("recipe") or "{}",
                                       f.get("ids"), active=bool(f.get("active")), use=f.get("use") or "wear")
        except C.CollectionError as e:
            flash(str(e), "err")
        else:
            audit("collections.save", "nft_collection", cid, items=n)
            flash(f"Saved: {n} Doginals approved. Holders can wear them in DogeWorld.", "ok")
        return redirect(url_for("admin.doginal_collections"))
    edit = request.args.get("edit")
    cur = None
    if edit:
        r = query("SELECT * FROM nft_collections WHERE slug=?", (edit,), one=True)
        if r:
            cur = dict(r)
            cur["ids"] = "\n".join(f"{i['inscription_id']} {i['name']}".strip() for i in
                                   query("SELECT * FROM nft_collection_items WHERE collection_id=? ORDER BY rowid", (r["id"],)))
    return render_template("admin/collections.html", collections=C.all_collections(), cur=cur)


# ---------- Ðnode ----------
@bp.route("/network", methods=["GET", "POST"])
@role_required("admin")
def network_nodes():
    from .. import network
    f = request.form
    if request.method == "POST":
        pid = f.get("node", "")
        if f.get("action") in ("trust", "untrust"):
            execute("UPDATE network_nodes SET trusted=? WHERE public_id=?", (1 if f["action"] == "trust" else 0, pid))
            audit("network." + f["action"], "network_node", pid)
        elif f.get("action") == "remove":
            execute("UPDATE network_nodes SET status='removed', trusted=0 WHERE public_id=?", (pid,))
            audit("network.remove", "network_node", pid)
            flash("Removed. The hub disconnects it within 15 seconds.", "ok")
        elif f.get("action") == "paid":
            try:
                koinu = parse_doge(f.get("doge") or "0")
                network.record_payout(f["owner"], int(f["points"]), koinu, (f.get("txid") or "").strip() or None)
            except (ValueError, KeyError, network.NetworkError) as e:
                flash(f"Couldn't record that payout: {e}", "err")
            else:
                audit("network.payout", "network_owner", f["owner"], koinu=koinu)
                flash("Payout recorded.", "ok")
        return redirect(url_for("admin.network_nodes", pool=request.args.get("pool", "")))
    payouts = settings.get("network_payouts_enabled")
    pool = request.args.get("pool", "") if payouts else ""
    try:
        pool_koinu = parse_doge(pool) if pool else 0
    except ValueError:
        pool_koinu = 0
    return render_template("admin/network.html", nodes=network.nodes(active_only=False), online=network.online,
                           rewards=network.split_pool(pool_koinu) if pool_koinu else network.reward_table(),
                           pool=pool, stats=network.stats(), enabled=network.enabled(), payouts=payouts,
                           tip=network.chain_tip(), index_lag=network.index_lag, index_ready=network.index_ready, kind_allowed=network.kind_allowed,
                           hub_ready=bool(current_app.config.get("NETWORK_HUB_SECRET")),
                           wallet_data=settings.get("network_wallet_data"), wallet_first=settings.get("network_wallet_first"),
                           wallet_disagree=network._state("wallet_disagree"))


# ---------- DogeWorld on the chain (beta): the world's starting record ----------
@bp.route("/world", methods=["GET", "POST"])
@role_required("admin")
def world_genesis_page():
    from .. import world
    me = current_user()
    tip = None
    try:
        tip = chain.tip_height()
    except Exception:
        current_app.logger.exception("chain tip for the world page")
    f = request.form
    if request.method == "POST":
        try:
            if f.get("action") == "save":
                if tip is None:
                    raise ValueError("Can't see the chain's height right now, so the start block can't be checked. Try again in a minute.")
                fees = {}
                for k in world.FEE_KEYS:
                    raw = (f.get("fee_" + k.replace(".", "_")) or "").strip()
                    if raw:
                        fees[k] = parse_doge(raw)
                g = world.build(f.get("issuer", "").strip(), f.get("fee_address", "").strip(), int(f.get("start_height") or 0), fees)
                sha = world.save_draft(g, me["id"], tip)
                audit("world.genesis_draft", "world", sha)
                flash("Saved. Check it, then publish it for the nodes.", "ok")
            elif f.get("action") == "publish":
                if f.get("confirm") != "yes":
                    raise ValueError("Tick the box to confirm: once published, the starting record can't change.")
                if tip is None:
                    raise ValueError("Can't see the chain's height right now. Try again in a minute.")
                world.publish(tip)
                audit("world.genesis_published", "world", world.record()["sha256"])
                flash("Published. Ðnodes can now set up DogeWorld with: --world yes", "ok")
            elif f.get("action") == "withdraw":
                world.withdraw()
                audit("world.genesis_withdrawn", "world", "")
                flash("Hidden from nodes. Nodes already following it carry on; publishing again shows the same record.", "ok")
            elif f.get("action") == "delete":
                world.delete_draft()
                flash("Draft deleted.", "ok")
        except (ValueError, TypeError) as e:
            flash(str(e), "err")
        return redirect(url_for("admin.world_genesis_page"))
    r = world.record()
    g = json.loads(r["body"]) if r else None
    try:
        t = json.loads(world.TEMPLATE.read_text(encoding="utf-8"))
    except OSError:
        t = {"fees": {}}
    defaults = (g or t).get("fees", {})
    return render_template("admin/world.html", rec=r, g=g, tip=tip, fee_keys=world.FEE_KEYS, defaults=defaults,
                           suggest=(tip + 60) if tip else None, min_lead=world.MIN_LEAD)
