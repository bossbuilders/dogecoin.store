"""Customer accounts: email/password, Dogecoin wallet sign-in (challenge-response), orders, refunds."""
import re
import secrets

from flask import Blueprint, abort, flash, jsonify, redirect, render_template, request, session, url_for

from .. import ogwallet, orders
from ..db import execute, now, query, transaction
from ..doge import build_action_message, is_address, is_p2pkh, verify_message
from ..security import (audit, current_user, hash_password, login_required, login_user, logout_user, password_problem,
                        rate_limit, verify_password)

bp = Blueprint("account", __name__, url_prefix="/account")
EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}\.[^@\s]{2,}$")
CHALLENGE_TTL = 300  # OG Wallet refuses DOGE-ACTION messages older than 5 minutes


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


# ---------- Dogecoin wallet sign-in ----------
# Primary path: the store drops a sign-in request into the user's OG Wallet "To Sign" queue
# (existing BossOS API, no BossOS changes). They approve it in OG Wallet and this page signs
# them in automatically. Fallback for other wallets: copy the message, paste the signature.
# Security: challenge is single use, expires in 5 minutes, bound to this browser session and
# to this domain, and the signature is always verified here, never trusted from elsewhere.

def _challenge_for_session(nonce):
    if not nonce or session.get("wallet_nonce") != nonce:
        return None
    ch = query("SELECT * FROM wallet_challenges WHERE nonce=?", (nonce,), one=True)
    if not ch or ch["used_at"] or ch["expires_at"] < now():
        return None
    return ch


def _finish(ch, sig):
    """Verify and consume the challenge, then sign in or link. Returns (redirect_url, error)."""
    if not verify_message(ch["address"], ch["message"], sig):
        return None, "That signature doesn't match this sign-in request."
    from ..db import get_db
    con = get_db()
    with transaction(con):
        cur = con.execute("UPDATE wallet_challenges SET used_at=? WHERE nonce=? AND used_at IS NULL", (now(), ch["nonce"]))
        if cur.rowcount != 1:
            return None, "That sign-in request was already used."
    session.pop("wallet_nonce", None)
    nxt = session.pop("wallet_next", "")
    if ch["purpose"] == "link":
        me = current_user()
        if not me:
            return None, "Sign in first."
        other = query("SELECT id FROM users WHERE wallet_address=?", (ch["address"],), one=True)
        if other and other["id"] != me["id"]:
            flash("That wallet is already linked to another account.", "err")
        else:
            execute("UPDATE users SET wallet_address=? WHERE id=?", (ch["address"], me["id"]))
            audit("account.link_wallet", "user", me["id"], address=ch["address"])
            flash("Wallet linked to your account.", "ok")
        return url_for("account.home"), None
    u = query("SELECT * FROM users WHERE wallet_address=?", (ch["address"],), one=True)
    if u and not u["is_active"]:
        return None, "This account is disabled."
    if not u:
        cur = execute("INSERT INTO users(wallet_address, created_at) VALUES (?,?)", (ch["address"], now()))
        u = query("SELECT * FROM users WHERE id=?", (cur.lastrowid,), one=True)
    login_user(u)
    audit("auth.login", "user", u["id"], method="wallet")
    default = url_for("admin.dashboard") if u["role"] in ("admin", "staff") else url_for("account.home")
    return (nxt if nxt.startswith("/") and not nxt.startswith("//") else default), None


def _sign_page(ch, error=None):
    return render_template("account/wallet_sign.html", ch=ch, error=error,
                           sign_url=ogwallet.sign_page_url(ch["ogw_request_id"], ch["address"]) if ch["ogw_request_id"] else None)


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
    rid = None
    try:
        rid = ogwallet.create_request(
            address, message, action,
            title="Sign in to Dogecoin.Store" if purpose == "login" else "Link wallet to Dogecoin.Store",
            summary=f"Proves you own this address to {request.host}. It can't move funds.",
            minutes=CHALLENGE_TTL // 60)
    except ogwallet.OGWalletUnavailable:
        rid = None  # OG Wallet queue unreachable: the copy/paste path still works
    execute("INSERT INTO wallet_challenges(nonce, address, message, purpose, created_at, expires_at, ogw_request_id)"
            " VALUES (?,?,?,?,?,?,?)", (nonce, address, message, purpose, t, t + CHALLENGE_TTL, rid))
    session["wallet_nonce"] = nonce
    session["wallet_next"] = _safe_next("")
    return redirect(url_for("account.wallet_pending"))


@bp.get("/wallet/pending")
def wallet_pending():
    ch = _challenge_for_session(session.get("wallet_nonce"))
    if not ch:
        flash("That sign-in request expired. Start again.", "err")
        return redirect(url_for("account.login") + "#wallet")
    return _sign_page(ch)


@bp.post("/wallet/status")
def wallet_status():
    """Polled by the waiting page. Signs the user in once OG Wallet has the request signed."""
    rate_limit("payment_check", "wallet")
    ch = _challenge_for_session(request.form.get("nonce"))
    if not ch:
        return jsonify(state="expired")
    if not ch["ogw_request_id"]:
        return jsonify(state="manual")
    try:
        item = ogwallet.fetch(ch["ogw_request_id"])
    except ogwallet.OGWalletUnavailable:
        return jsonify(state="pending")
    status = str(item.get("status") or "").upper()
    if status in ("REJECTED", "EXPIRED"):
        return jsonify(state=status.lower())
    if status not in ("SIGNED", "EXECUTED"):
        return jsonify(state="pending")
    if (item.get("signed_address") or ch["address"]) != ch["address"] or item.get("message") != ch["message"]:
        return jsonify(state="error", error="OG Wallet returned a different request.")
    url, err = _finish(ch, item.get("signature") or "")
    return jsonify(state="error", error=err) if err else jsonify(state="signed", redirect=url)


@bp.post("/wallet/verify")
def wallet_verify():
    """Manual path: any wallet that can sign a message."""
    rate_limit("login", "wallet")
    ch = _challenge_for_session(request.form.get("nonce"))
    if not ch:
        flash("That sign-in request expired. Start again.", "err")
        return redirect(url_for("account.login") + "#wallet")
    url, err = _finish(ch, (request.form.get("signature") or "").strip())
    if err:
        return _sign_page(ch, error=err)
    return redirect(url)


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


# ---------- ÐTag earnings ----------
@bp.get("/earnings")
@login_required
def earnings():
    from .. import splits
    me = current_user()
    if not me["wallet_address"]:
        return render_template("account/earnings.html", rows=[], history=[], sellers={}, link_needed=True)
    rows, _ = splits.ledger(address=me["wallet_address"])
    sellers = {s["id"]: s["name"] for s in query("SELECT id, name FROM sellers")}
    return render_template("account/earnings.html", rows=rows, history=splits.history(me["wallet_address"]), sellers=sellers,
                           link_needed=False, totals={k: sum(r[k] for r in rows) for k in ("earned", "paid", "owed")})
