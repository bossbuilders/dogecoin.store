"""Customer accounts: email/password, Dogecoin wallet sign-in (challenge-response), orders, refunds."""
import re
import secrets
from urllib.parse import urlencode

from flask import Blueprint, abort, flash, redirect, render_template, request, session, url_for

from .. import ogwallet, orders, socialid
from ..db import execute, now, query, transaction
from ..doge import build_action_message, is_address, is_p2pkh, verify_message
from ..security import (AGREE_ERROR, agreed, audit, current_user, hash_password, local_path, login_required, login_user, logout_user, password_problem, signing_domain,
                        rate_limit, verify_password)

bp = Blueprint("account", __name__, url_prefix="/account")
EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}\.[^@\s]{2,}$")
CHALLENGE_TTL = 300  # OG Wallet refuses DOGE-ACTION messages older than 5 minutes


def _safe_next(default):
    nxt = request.values.get("next") or ""
    return local_path(nxt, default)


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
        elif not agreed():
            err = AGREE_ERROR
        else:
            cur = execute("INSERT INTO users(email, password_hash, name, created_at) VALUES (?,?,?,?)",
                          (email, hash_password(pw), name, now()))
            u = query("SELECT * FROM users WHERE id=?", (cur.lastrowid,), one=True)
            # Attach guest orders placed in this browser session.
            for tok in session.get("my_orders", []):
                execute("UPDATE orders SET user_id=? WHERE public_token=? AND user_id IS NULL AND email=?", (u["id"], tok, email))
            login_user(u)
            audit("auth.register", "user", u["id"], method="password", terms=True)
            return redirect(_safe_next(url_for("account.home")))
    return render_template("account/register.html", error=err, next=_safe_next(""))


@bp.post("/logout")
def logout():
    logout_user()
    return redirect(url_for("shop.home"))


# ---------- Dogecoin wallet sign-in ----------
# Primary path: the person approves the message on OG Wallet's own page and comes back here with the
# signature (ogwallet.py). Fallback for other wallets: copy the message, paste the signature.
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
    created = False
    if not u:
        cur = execute("INSERT INTO users(wallet_address, created_at) VALUES (?,?)", (ch["address"], now()))
        u = query("SELECT * FROM users WHERE id=?", (cur.lastrowid,), one=True)
        created = True
    login_user(u)
    if created:
        audit("auth.register", "user", u["id"], method="wallet", terms=True)     # agreed in wallet_challenge
    audit("auth.login", "user", u["id"], method="wallet")
    default = url_for("admin.dashboard") if u["role"] in ("admin", "staff") else url_for("account.home")
    return local_path(nxt, default), None


def _sign_page(ch, error=None):
    return render_template("account/wallet_sign.html", ch=ch, error=error,
                           sign_url=ogwallet.approve_url(ch["message"], ogwallet.return_page("account.wallet_pending")))


@bp.post("/wallet/challenge")
def wallet_challenge():
    rate_limit("wallet_challenge")
    address = (request.form.get("address") or "").strip()
    purpose = request.form.get("purpose") or "login"
    if purpose not in ("login", "link"):
        abort(400)
    if purpose == "link" and not current_user():
        abort(403)
    if purpose == "link" and session.get("social"):       # a phone that is lost and later removed must not leave a way back in
        flash("Sign in with your email and password to link a wallet. A device can't do that.", "err")
        return redirect(url_for("account.home"))
    if not is_p2pkh(address):
        flash("That isn't a Dogecoin wallet address. It starts with D.", "err")
        return redirect(url_for("account.login" if purpose == "login" else "account.home"))
    if purpose == "login" and not agreed() and not query("SELECT 1 FROM users WHERE wallet_address=?", (address,), one=True):
        # First sign-in creates the account, so ask before the wallet does. Returning people never see this.
        return render_template("account/login.html", error=AGREE_ERROR if request.form.get("asked") else None, next=_safe_next(""),
                               address=address, new_wallet=True)
    nonce, t = secrets.token_hex(16), now()
    action = "store.auth.login" if purpose == "login" else "store.account.link_wallet"
    message = build_action_message(action, address, nonce, t, domain=signing_domain())
    execute("INSERT INTO wallet_challenges(nonce, address, message, purpose, created_at, expires_at)"
            " VALUES (?,?,?,?,?,?)", (nonce, address, message, purpose, t, t + CHALLENGE_TTL))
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


@bp.post("/wallet/verify")
def wallet_verify():
    """The signature, sent back by OG Wallet or ÐWallet, or pasted from any wallet that can sign a message."""
    rate_limit("login", "wallet")
    ch = _challenge_for_session(request.form.get("nonce"))
    if not ch:
        flash("That sign-in request expired. Start again.", "err")
        return redirect(url_for("account.login") + "#wallet")
    url, err = _finish(ch, (request.form.get("signature") or "").strip())
    if err:
        return _sign_page(ch, error=err)
    return redirect(url)


# ---------- sign-in with a ÐSocial device (socialid.py) ----------
# The app is on its own address. We send the person there with a one-time number, and it sends them back to social_back with
# the device's answer in the #fragment. The app only returns answers to this site, and an answer fits only the browser that asked.

@bp.get("/social")
def social_start():
    from .social import origin
    app_at = origin()
    if not app_at:
        abort(404)
    link = request.args.get("do") == "link"
    if link and not current_user():
        return redirect(url_for("account.login"))
    rate_limit("social_signin")
    nonce, t = secrets.token_hex(16), now()
    execute("INSERT INTO wallet_challenges(nonce, address, message, purpose, created_at, expires_at) VALUES (?,?,?,?,?,?)",
            (nonce, "", signing_domain(), "social_link" if link else "social_login", t, t + 2 * CHALLENGE_TTL))
    session["social_nonce"], session["social_next"] = nonce, _safe_next("")
    return redirect(f"{app_at}/social/#" + urlencode({"signin": signing_domain(), "n": nonce}))


@bp.get("/social/back")
def social_back():
    return render_template("account/social_back.html")


@bp.post("/social/finish")
def social_finish():
    from ..db import get_db
    from .social import origin, relays
    rate_limit("login", "social")
    nonce, nxt = session.pop("social_nonce", None), session.pop("social_next", "")
    stop = lambda why, link=False: (flash(why, "err"), redirect(url_for("account.home" if link else "account.login")))[1]
    con = get_db()
    with transaction(con):
        ch = con.execute("UPDATE wallet_challenges SET used_at=? WHERE nonce=? AND used_at IS NULL AND expires_at>=? AND purpose LIKE 'social_%'"
                         " RETURNING message, purpose", (now(), nonce or "", now())).fetchone()
    if not ch or not origin():
        return stop("That sign-in request expired. Start again.")
    link = ch["purpose"] == "social_link"
    try:
        who = socialid.proven(request.form.get("answer") or "", ch["message"], nonce)
    except socialid.No as e:
        return stop(str(e), link)
    how = socialid.standing(who["id"], who["dev"], who["by"], relays())
    if how != "ok":
        return stop("That device was removed by its wallet." if how == "removed" else
                    "That approval is from a wallet that doesn't control this identity any more. Approve this device again with the new one." if how == "moved" else
                    "Too few relays answered, so we couldn't check that the device wasn't removed. Try again in a minute, or sign in another way.", link)
    if link:
        return _social_link(who["id"])
    u = socialid.user_of(who["id"])
    if not u:
        session["social_pending"] = {"id": who["id"], "until": now() + 1800}
        flash("Your ÐSocial identity isn't connected to an account here yet. Sign in once with your wallet or email, then connect it on your account page.", "ok")
        return redirect(url_for("account.login"))
    if not u["is_active"]:
        return stop("This account is disabled.")
    if u["role"] in ("admin", "staff"):
        return stop("Staff accounts sign in with their wallet or password.")
    login_user(u)
    session["social"] = {**who, "asked": now(), "ok": now()}
    audit("auth.login", "user", u["id"], method="social")
    return redirect(local_path(nxt, url_for("account.home")))


def _social_link(social_id):
    me = current_user()
    if not me:
        flash("Sign in first.", "err")
        return redirect(url_for("account.login"))
    if me["role"] in ("admin", "staff"):
        flash("Staff accounts sign in with their wallet or password.", "err")
        return redirect(url_for("account.home"))
    cur = execute("INSERT OR IGNORE INTO social_links(social_id, user_id, created_at) VALUES (?,?,?)", (social_id, me["id"], now()))
    if cur.rowcount == 1:
        audit("account.link_social", "user", me["id"], social_id=social_id)
        flash("ÐSocial connected. Your approved devices can sign in here now.", "ok")
    else:
        mine = socialid.user_of(social_id)
        if mine and mine["id"] == me["id"]:
            flash("That identity is already connected.", "ok")
        else:
            flash("That identity is connected to another account." if mine else "Disconnect the identity you have here first.", "err")
    return redirect(url_for("account.home"))


@bp.post("/social/connect")
@login_required
def social_connect():
    """The identity this browser proved a moment before signing in another way."""
    p = session.pop("social_pending", None)
    if not p or p["until"] < now():
        flash("That took too long. Connect ÐSocial again.", "err")
        return redirect(url_for("account.home"))
    return _social_link(p["id"])


@bp.post("/social/disconnect")
@login_required
def social_disconnect():
    me = current_user()
    execute("DELETE FROM social_links WHERE user_id=?", (me["id"],))
    audit("account.unlink_social", "user", me["id"])
    flash("ÐSocial disconnected. Devices that signed in with it are signed out.", "ok")
    return redirect(url_for("account.home"))


# ---------- account area ----------
@bp.get("/")
@login_required
def home():
    me = current_user()
    my = query("SELECT * FROM orders WHERE user_id=? ORDER BY created_at DESC", (me["id"],))
    addrs = query("SELECT * FROM addresses WHERE user_id=? ORDER BY id DESC", (me["id"],))
    linked = query("SELECT social_id FROM social_links WHERE user_id=?", (me["id"],), one=True)
    pending = session.get("social_pending")
    return render_template("account/home.html", orders=my, addresses=addrs, social_id=linked and linked["social_id"],
                           social_pending=pending["id"] if pending and pending["until"] > now() and not linked else None)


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
@bp.post("/earnings/payouts/<int:pid>/confirm")
@login_required
def confirm_payout(pid):
    from .. import splits
    me = current_user()
    if not me["wallet_address"]:
        abort(404)
    try:
        splits.confirm_payout(pid, me["wallet_address"])
    except splits.SplitError as e:
        flash(str(e), "err")
    else:
        audit("splits.payout.confirm", "payout", pid)
        flash("Confirmed. It now counts as paid to you.", "ok")
    return redirect(url_for("account.earnings"))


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
                           payouts=splits.payouts(address=me["wallet_address"]),
                           link_needed=False, totals={k: sum(r[k] for r in rows) for k in ("earned", "paid", "owed")})
