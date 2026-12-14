"""Doginals marketplace pages on the main store, and Doginal content for display (sandboxed)."""
import re

from flask import Blueprint, Response, abort, current_app, render_template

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
    return render_template("market/home.html", listings=doginals.active(), fee_bps=doginals.fee_bps())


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
