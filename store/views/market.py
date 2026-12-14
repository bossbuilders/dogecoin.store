"""Doginals marketplace pages on the main store, and Doginal content for display (sandboxed)."""
import re

from flask import Blueprint, Response, abort, current_app, render_template, request

from .. import doginals, settings, walletchain
from ..security import current_user

bp = Blueprint("market", __name__, url_prefix="/doginals")
IID = re.compile(r"^[0-9a-f]{64}i\d{1,6}$")


def _open():
    me = current_user()
    return bool(settings.get("wallet_enabled") and settings.get("market_enabled")) or bool(me and me["role"] == "admin")


@bp.get("/")
def home():
    if not _open():
        abort(404)
    from .. import collections
    listings = doginals.active()
    verified = collections.verified_ids([l["inscription"] for l in listings])
    for l in listings:
        l["collection"] = verified.get(l["inscription"])
    kind = request.args.get("kind")
    if kind in ("fixed", "dutch", "english"):
        listings = [l for l in listings if l["kind"] == kind]
    return render_template("market/home.html", listings=listings, fee_bps=doginals.fee_bps(), kind=kind, now=doginals.now())


@bp.get("/content/<iid>")
def content(iid):
    """A Doginal's file, only safe display types, served so it can never run as a page of this site."""
    if not IID.match(iid):
        abort(404)
    got = walletchain.content(iid)
    if not got:
        abort(404)
    ctype, body = got
    r = Response(body, mimetype=ctype)
    r.headers["Content-Security-Policy"] = "default-src 'none'; img-src data:; style-src 'unsafe-inline'; sandbox"
    r.headers["X-Content-Type-Options"] = "nosniff"
    r.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    r.headers["Cross-Origin-Resource-Policy"] = "cross-origin"
    r.headers["Content-Disposition"] = "inline"
    return r
