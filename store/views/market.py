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


# ---------- drops ----------
drops_bp = Blueprint("drops", __name__, url_prefix="/drops")


@drops_bp.get("/")
def drops_home():
    if not _open():
        abort(404)
    from .. import drops
    return render_template("drops/index.html", drops=drops.listing_all())


@drops_bp.get("/<slug>")
def drop_page(slug):
    if not _open():
        abort(404)
    from .. import drops
    d = drops.get(slug)
    if not d or d["status"] == "draft" and request.args.get("preview") != "1":
        abort(404)
    grid = None
    if d["utility"] == "land" and d["items"]:
        xs = [i["attrs"].get("x", 0) for i in d["items"]]; ys = [i["attrs"].get("y", 0) for i in d["items"]]
        grid = {"x0": min(xs), "y0": min(ys), "w": max(xs) - min(xs) + 1, "h": max(ys) - min(ys) + 1}
    return render_template("drops/show.html", d=d, grid=grid, now=doginals.now())


@drops_bp.post("/<slug>/mint")
def drop_mint(slug):
    if not _open():
        abort(404)
    from flask import flash, redirect, url_for
    from .. import drops
    from ..security import rate_limit
    rate_limit("payment_check", slug)
    try:
        pid = drops.draw(slug)
    except drops.DropError as e:
        flash(str(e), "err")
        return redirect(url_for("drops.drop_page", slug=slug))
    from .wallet import wallet_origin
    return redirect(f"{wallet_origin()}/wallet/#buy={pid}")
