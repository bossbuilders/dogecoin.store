"""Customer accounts: email/password, Dogecoin wallet sign-in (challenge-response), orders, refunds."""
import re
import secrets

from flask import Blueprint, abort, flash, redirect, render_template, request, session, url_for

from .. import orders
from ..db import execute, now, query, transaction
from ..doge import build_action_message, is_address, is_p2pkh, verify_message
from ..security import (audit, current_user, hash_password, login_required, login_user, logout_user, password_problem,
                        rate_limit, verify_password)

bp = Blueprint("account", __name__, url_prefix="/account")
EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}\.[^@\s]{2,}$")
CHALLENGE_TTL = 600
OG_WALLET_SIGN = "https://bossbuilders.ca/wallet/hub#wallet-sign"  # link only; nothing is sent to BossOS


def _safe_next(default):
    nxt = request.values.get("next") or ""
    return nxt if nxt.startswith("/") and not nxt.startswith("//") else default


@bp.route("/login", methods=["GET", "POST"])
def login():
    err = None
    if request.method == "POST":
        rate_limit("login")
        email = (request.form.get("email") or "").strip().lower()
        u = query("SELECT * FROM users WHERE email=? AND is_active=1", (email,), one=True)
        if u and verify_password(u["password_hash"], request.form.get("password") or ""):
            login_user(u)
            audit("auth.login", "user", u["id"], method="password")
            return redirect(_safe_next(url_for("admin.dashboard") if u["role"] in ("admin", "staff") else url_for("account.home")))
        err = "That email and password don't match."
    return render_template("account/login.html", error=err, next=_safe_next(""))


@bp.route("/register", methods=["GET", "POST"])
def register():
    err = None
    if request.method == "POST":
        rate_limit("register")
        email = (request.form.get("email") or "").strip().lower()
        pw = request.form.get("password") or ""
        name = (request.form.get("name") or "").strip()[:80]
        if not EMAIL.match(email):
            err = "Enter a valid email address."
        elif (p := password_problem(pw)):
            err = p
        elif query("SELECT 1 FROM users WHERE email=?", (email,), one=True):
            err = "An account with that email already exists. Sign in instead."
        else:
            cur = execute("INSERT INTO users(email, password_hash, name, created_at) VALUES (?,?,?,?)",
                          (email, hash_password(pw), name, now()))
            u = query("SELECT * FROM users WHERE id=?", (cur.lastrowid,), one=True)
            # Attach guest orders placed in this browser session.
            for tok in session.get("my_orders", []):
                execute("UPDATE orders SET user_id=? WHERE public_token=? AND user_id IS NULL AND email=?", (u["id"], tok, email))
            login_user(u)
            audit("auth.register", "user", u["id"])
            return redirect(_safe_next(url_for("account.home")))
    return render_template("account/register.html", error=err, next=_safe_next(""))


@bp.post("/logout")
def logout():
    logout_user()
    return redirect(url_for("shop.home"))


# ---------- Dogecoin wallet sign-in (OG Wallet or any wallet with "sign message") ----------
@bp.post("/wallet/challenge")
def wallet_challenge():
    rate_limit("wallet_challenge")
    address = (request.form.get("address") or "").strip()
    purpose = request.form.get("purpose") or "login"
    if purpose not in ("login", "link"):
        abort(400)
    if purpose == "link" and not current_user():
        abort(403)
    if not is_p2pkh(address):
        flash("That isn't a Dogecoin wallet address. It starts with D.", "err")
        return redirect(url_for("account.login" if purpose == "login" else "account.home"))
    nonce, t = secrets.token_hex(16), now()
    action = "store.auth.login" if purpose == "login" else "store.account.link_wallet"
    message = build_action_message(action, address, nonce, t, domain=request.host)
    execute("INSERT INTO wallet_challenges(nonce, address, message, purpose, created_at, expires_at) VALUES (?,?,?,?,?,?)",
            (nonce, address, message, purpose, t, t + CHALLENGE_TTL))
    return render_template("account/wallet_sign.html", address=address, message=message, nonce=nonce, purpose=purpose,
                           next=_safe_next(""), og_wallet_sign=OG_WALLET_SIGN)


@bp.post("/wallet/verify")
def wallet_verify():
    rate_limit("login", "wallet")
    nonce = request.form.get("nonce") or ""
    sig = (request.form.get("signature") or "").strip()
    con_rows = query("SELECT * FROM wallet_challenges WHERE nonce=?", (nonce,), one=True)
    if not con_rows or con_rows["used_at"] or con_rows["expires_at"] < now():
        flash("That sign-in request expired. Start again.", "err")
        return redirect(url_for("account.login"))
    ch = con_rows
    if not verify_message(ch["address"], ch["message"], sig):
        return render_template("account/wallet_sign.html", address=ch["address"], message=ch["message"], nonce=nonce,
                               purpose=ch["purpose"], next=_safe_next(""), og_wallet_sign=OG_WALLET_SIGN,
                               error="That signature doesn't match. Sign the whole message with the same address.")
    from ..db import get_db
    con = get_db()
    with transaction(con):
        cur = con.execute("UPDATE wallet_challenges SET used_at=? WHERE nonce=? AND used_at IS NULL", (now(), nonce))
        if cur.rowcount != 1:
            abort(400, description="That sign-in request was already used.")
    if ch["purpose"] == "link":
        me = current_user()
        if not me:
            abort(403)
        other = query("SELECT id FROM users WHERE wallet_address=?", (ch["address"],), one=True)
        if other and other["id"] != me["id"]:
            flash("That wallet is already linked to another account.", "err")
        else:
            execute("UPDATE users SET wallet_address=? WHERE id=?", (ch["address"], me["id"]))
            audit("account.link_wallet", "user", me["id"], address=ch["address"])
            flash("Wallet linked to your account.", "ok")
        return redirect(url_for("account.home"))
    u = query("SELECT * FROM users WHERE wallet_address=? AND is_active=1", (ch["address"],), one=True)
    if not u:
        cur = execute("INSERT INTO users(wallet_address, created_at) VALUES (?,?)", (ch["address"], now()))
        u = query("SELECT * FROM users WHERE id=?", (cur.lastrowid,), one=True)
    login_user(u)
    audit("auth.login", "user", u["id"], method="wallet")
    return redirect(_safe_next(url_for("admin.dashboard") if u["role"] in ("admin", "staff") else url_for("account.home")))


# ---------- account area ----------
@bp.get("/")
@login_required
def home():
    me = current_user()
    my = query("SELECT * FROM orders WHERE user_id=? ORDER BY created_at DESC", (me["id"],))
    addrs = query("SELECT * FROM addresses WHERE user_id=? ORDER BY id DESC", (me["id"],))
    return render_template("account/home.html", orders=my, addresses=addrs)


@bp.post("/addresses/<int:aid>/delete")
@login_required
def delete_address(aid):
    execute("DELETE FROM addresses WHERE id=? AND user_id=?", (aid, current_user()["id"]))
    return redirect(url_for("account.home"))


def _can_manage(o):
    me = current_user()
    return (me and o["user_id"] == me["id"]) or o["public_token"] in session.get("my_orders", [])


@bp.post("/orders/<token>/refund")
def request_refund(token):
    o = orders.by_token(token)
    if not o or not _can_manage(o):
        abort(404)
    addr = (request.form.get("refund_address") or "").strip()
    reason = (request.form.get("reason") or "").strip()[:1000]
    if o["status"] not in ("paid", "processing", "shipped", "delivered"):
        flash("Refunds can be requested once an order is paid.", "err")
    elif not is_address(addr):
        flash("Enter the Dogecoin address the refund should go to.", "err")
    elif query("SELECT 1 FROM refunds WHERE order_id=? AND status IN ('requested','approved','sent')", (o["id"],), one=True):
        flash("A refund request is already open for this order.", "err")
    else:
        from ..db import get_db
        con = get_db()
        with transaction(con):
            con.execute("INSERT INTO refunds(order_id, status, reason, refund_address, requested_by, created_at, updated_at)"
                        " VALUES (?, 'requested', ?, ?, ?, ?, ?)", (o["id"], reason, addr,
                                                                    current_user()["id"] if current_user() else None, now(), now()))
            orders.set_status(o["id"], "refund_requested", "Customer requested a refund.", con=con)
        audit("refund.request", "order", o["number"])
        flash("Refund requested. We'll review it and reply by email.", "ok")
    return redirect(url_for("checkout.order", token=token))
