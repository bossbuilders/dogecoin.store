"""ÐSocial's pages. The app itself is dsocial/ and runs in the browser: this server sends the files and keeps nothing about anyone.

In production they live on their own host (STORE_SOCIAL_HOST, e.g. social.dogecoin.store), away from the shop and the wallet,
so a mistake in a page full of other people's words can't reach either. Off until an admin opens it (social_enabled).
"""
import hashlib
import hmac
import json
import re
from pathlib import Path

from flask import Blueprint, abort, current_app, redirect, render_template, request, send_from_directory, session

from .. import settings
from ..ogwallet import return_page
from ..security import current_user, signing_domain
from .wallet import wallet_origin

bp = Blueprint("social", __name__, url_prefix="/social")
ROOT = Path(__file__).resolve().parents[2]
FILES = {"core/core.js": "store/static/wallet/core.js", "core/social.js": "store/static/wallet/social.js",
         "core/vendor/noble-secp256k1.esm.js": "store/static/wallet/vendor/noble-secp256k1.esm.js", "core/vendor/ripemd160.js": "store/static/wallet/vendor/ripemd160.js",
         "rules/rules.mjs": "dsocial/rules/rules.mjs", **{f"client/{n}": f"dsocial/client/{n}" for n in ("chain.mjs", "keep.mjs", "me.mjs", "pool.mjs", "profile.mjs", "secret.mjs")},
         **{f"app/{n}": f"dsocial/app/{n}" for n in ("app.mjs", "app.css", "look.mjs", "person.mjs", "recovery.mjs", "wallets.mjs")}}
RELAY = re.compile(r"wss://[a-z0-9.-]+(:\d{1,5})?/[A-Za-z0-9/_-]*")
LOCAL = re.compile(r"ws://127\.0\.0\.1:\d{1,5}/[A-Za-z0-9/_-]*")


def host():
    return (current_app.config.get("SOCIAL_HOST") or "").strip().lower()


def relays():
    """The relays the app starts with. Only well-formed addresses, because they also go into the page's security policy."""
    ok = [RELAY] if current_app.config["ENV"] == "production" else [RELAY, LOCAL]
    given = [u.strip() for u in (current_app.config.get("SOCIAL_RELAYS") or "").split(",")]
    return [u for u in dict.fromkeys(given) if any(r.fullmatch(u) for r in ok)]


def preview_code():
    return hmac.new((current_app.config.get("SECRET_KEY") or "").encode(), b"dogecoin-store-social-preview", hashlib.sha256).hexdigest()[:24]


def _open():
    if not relays() or (not host() and current_app.config["ENV"] == "production"):
        return False
    me = current_user()
    return bool(settings.get("social_enabled") or session.get("social_preview") or (me and me["role"] == "admin"))


def origin():
    """Where the app is, or None while it's closed to this person."""
    return (f"https://{host()}" if host() else request.host_url.rstrip("/")) if _open() else None


@bp.before_request
def _gate():
    h = host()
    if h and request.host.split(":")[0].lower() != h:
        return redirect(f"https://{h}/social/", 302) if request.method == "GET" else abort(404)
    code = request.args.get("preview")
    if code and hmac.compare_digest(code.encode(), preview_code().encode()):
        session["social_preview"] = True
    if not _open():
        abort(404)


@bp.after_request
def _headers(resp):
    at = " ".join(re.match(r"wss?://[^/]+", u)[0] for u in relays())
    resp.headers["Content-Security-Policy"] = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; font-src 'self'; "
                                               f"connect-src {at or chr(39) + 'none' + chr(39)}; form-action 'none'; frame-ancestors 'none'; base-uri 'none'")
    resp.headers["Cache-Control"] = "no-cache"
    resp.headers["Referrer-Policy"] = "no-referrer"
    return resp


@bp.get("/")
def page():
    config = {"site": "Dogecoin.Store", "relays": relays(), "og": current_app.config["BOSSOS_URL"].rstrip("/"), "dw": wallet_origin(),
              "signin": {signing_domain(): return_page("account.social_back")}}
    return render_template("social.html", config=json.dumps(config))


@bp.get("/js/<path:name>")
def script(name):
    f = ROOT / FILES[name] if name in FILES else abort(404)
    return send_from_directory(f.parent, f.name, mimetype="text/css" if name.endswith(".css") else "text/javascript")
