"""Security core: CSRF, headers, rate limiting, authentication helpers, RBAC, audit log."""
import functools
import hmac
import json
import secrets

from flask import abort, current_app, g, redirect, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from .db import execute, get_db, now, query


def known_hosts(config):
    """The names this site answers under in production. Empty elsewhere (any name will do for development and tests)."""
    if config["ENV"] != "production":
        return frozenset()
    from urllib.parse import urlsplit
    main = (urlsplit(config["PUBLIC_BASE_URL"]).hostname or "").lower()
    more = [h.strip().lower() for h in (config.get("WALLET_HOST") or "", config.get("SOCIAL_HOST") or "", *(config.get("EXTRA_HOSTS") or "").split(","))]
    return frozenset(h for h in (main, "www." + main, "localhost", "127.0.0.1", *more) if h)


def signing_domain():
    """The site's name inside messages wallets sign. In production it's ours from the settings, never the name the request
    came in under: whoever signs must see "dogecoin.store", even on a page that only pretends to be it."""
    if current_app.config["ENV"] == "production":
        from urllib.parse import urlsplit
        return urlsplit(current_app.config["PUBLIC_BASE_URL"]).netloc
    return request.host

ROLE_RANK = {"customer": 0, "merchant": 1, "staff": 2, "admin": 3}

# ---------- CSRF ----------
def csrf_token():
    tok = session.get("_csrf")
    if not tok:
        tok = session["_csrf"] = secrets.token_urlsafe(32)
    return tok


def check_csrf():
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return
    sent = request.form.get("_csrf") or request.headers.get("X-CSRF-Token") or ""
    if not sent or not hmac.compare_digest(sent, session.get("_csrf", "")):
        abort(400, description="Your session expired. Go back, refresh the page and try again.")


def local_path(target, default):
    """A page on this site to go back to. Anything a browser could read as another site gives the default."""
    t = target or ""
    ok = t.startswith("/") and not t.startswith("//") and "\\" not in t and all(ord(c) > 32 for c in t[:3])
    return t if ok else default


# ---------- headers ----------
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; "
       "font-src 'self'; connect-src 'self'; frame-ancestors 'none'; form-action 'self'; "
       "base-uri 'self'; object-src 'none'")


def security_headers(resp):
    resp.headers.setdefault("Content-Security-Policy", CSP)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    if current_app.config.get("SESSION_COOKIE_SECURE"):
        resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    if request.endpoint and (request.endpoint.startswith(("admin.", "account.", "checkout.")) or request.path.startswith("/api/")):
        resp.headers["Cache-Control"] = "no-store"
    return resp


# ---------- rate limiting (SQLite-backed, works across gunicorn workers) ----------
def client_ip():
    # Behind nginx, set ProxyFix in the app factory so remote_addr is the client.
    return request.remote_addr or "unknown"


def rate_limit(name, key_extra=""):
    limit, window = current_app.config["RATE_LIMITS"][name]
    key = f"{name}:{client_ip()}:{key_extra}"
    t = now()
    con = get_db()
    con.execute("BEGIN IMMEDIATE")
    try:
        row = con.execute("SELECT window_start, count FROM rate_limits WHERE key=?", (key,)).fetchone()
        if row is None or t - row["window_start"] >= window:
            con.execute("INSERT OR REPLACE INTO rate_limits(key, window_start, count) VALUES (?,?,1)", (key, t))
            count = 1
        else:
            count = row["count"] + 1
            con.execute("UPDATE rate_limits SET count=? WHERE key=?", (count, key))
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise
    if count > limit:
        abort(429, description="Too many attempts. Wait a few minutes and try again.")


# ---------- passwords ----------
def hash_password(pw):
    return generate_password_hash(pw, method="scrypt")


def verify_password(hash_, pw):
    return bool(hash_) and check_password_hash(hash_, pw)


def password_problem(pw):
    if len(pw) < 10:
        return "Use at least 10 characters."
    if len(pw) > 200:
        return "That password is too long."
    return None


# ---------- sessions / auth ----------
def login_user(user):
    keep = {k: session[k] for k in ("cart", "my_orders", "social_pending") if k in session}  # bag survives sign-in
    session.clear()
    session.update(keep)
    session.permanent = True
    session["uid"] = user["id"]
    session["role"] = user["role"]
    csrf_token()
    execute("UPDATE users SET last_login_at=? WHERE id=?", (now(), user["id"]))


def logout_user():
    session.clear()


def current_user():
    if "user" not in g:
        uid = session.get("uid")
        g.user = query("SELECT * FROM users WHERE id=? AND is_active=1", (uid,), one=True) if uid else None
        s = session.get("social")
        if g.user and s:                     # came in with an approved device, which its wallet can remove at any time
            from . import socialid
            from .views.social import relays
            s = dict(s)
            if socialid.still_good(s, uid, relays()):
                if s != session["social"]:
                    session["social"] = s
            else:
                session.clear()
                g.user = None
    return g.user


def login_required(fn):
    @functools.wraps(fn)
    def wrapper(*a, **kw):
        if not current_user():
            return redirect(url_for("account.login", next=request.full_path))
        return fn(*a, **kw)
    return wrapper


def role_required(min_role):
    def deco(fn):
        @functools.wraps(fn)
        def wrapper(*a, **kw):
            u = current_user()
            if not u:
                return redirect(url_for("account.login", next=request.full_path))
            if ROLE_RANK.get(u["role"], -1) < ROLE_RANK[min_role]:
                abort(403)
            return fn(*a, **kw)
        return wrapper
    return deco


# ---------- audit ----------
AGREE_ERROR = "Tick the box to agree to the terms and privacy policy."


def agreed():
    """Did they tick the terms box (_macros.html: agree)? Callers put terms=True in the audit log as the record."""
    return request.form.get("agree") == "1"


def audit(action, entity="", entity_id="", **detail):
    u = current_user() if request else None
    execute("INSERT INTO audit_log(at, actor_user_id, actor_ip, action, entity, entity_id, detail) VALUES (?,?,?,?,?,?,?)",
            (now(), u["id"] if u else None, client_ip() if request else None, action, entity, str(entity_id),
             json.dumps(detail, default=str)[:4000]))
