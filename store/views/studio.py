"""Studio pages: pixel editor, trait layers and the collection generator."""
from flask import Blueprint, abort, jsonify, redirect, render_template, request, url_for

from .. import studio
from ..security import current_user, login_required, rate_limit

bp = Blueprint("studio", __name__, url_prefix="/studio")


@bp.route("/", methods=["GET", "POST"])
@login_required
def home():
    u = current_user()
    if request.method == "POST":
        try:
            pid = studio.create(u, request.form.get("name"), request.form.get("size") or 32)
        except (studio.StudioError, ValueError) as e:
            return render_template("studio/index.html", projects=studio.mine(u), err=str(e))
        return redirect(url_for("studio.editor", pid=pid))
    return render_template("studio/index.html", projects=studio.mine(u), err=None)


@bp.get("/<pid>")
@login_required
def editor(pid):
    p = studio.get(pid, user=current_user())
    if not p:
        abort(404)
    layers_json = (p["layers"] or "[]").replace("<", "\\u003c")
    from .. import artist
    from flask import url_for as _u
    cp = artist.credits_product()
    return render_template("studio/editor.html", p=p, layers_json=layers_json, count=len(studio.items(p, with_png=False)),
                           artist_on=artist.enabled(), credits=artist.balance(current_user()["id"]), costs=artist.costs(),
                           has_base=bool(p["base_image"]), buy_url=_u("shop.product", slug=cp["slug"]) if cp else None)


def _api(pid, fn):
    p = studio.get(pid, user=current_user()) if current_user() else None
    if not p:
        return jsonify(ok=False, error="Not found."), 404
    try:
        return fn(p, request.get_json(silent=True) or {})
    except (studio.StudioError, ValueError, TypeError) as e:
        return jsonify(ok=False, error=str(e)), 400


@bp.post("/api/<pid>/save")
def api_save(pid):
    rate_limit("drop_save")
    return _api(pid, lambda p, b: (studio.save_layers(p, b.get("name"), b.get("layers")), jsonify(ok=True))[1])


@bp.post("/api/<pid>/items")
def api_items(pid):
    return _api(pid, lambda p, b: (studio.save_items(p, b.get("items"), start=bool(b.get("start"))), jsonify(ok=True))[1])


# ---------- DogeAI Artist ----------
@bp.post("/api/<pid>/artist")
def api_artist(pid):
    from .. import artist
    rate_limit("artist_job")
    def go(p, b):
        try:
            jid = artist.start(current_user(), p, str(b.get("kind") or ""), b.get("prompt"), b.get("layer"))
        except artist.ArtistError as e:
            return jsonify(ok=False, error=str(e)), 400
        return jsonify(ok=True, job=jid)
    return _api(pid, go)


@bp.get("/api/artist/<jid>")
def api_artist_job(jid):
    from .. import artist
    u = current_user()
    j = artist.job_status(u, jid) if u else None
    return jsonify(ok=True, job=j) if j else (jsonify(ok=False, error="Not found."), 404)


@bp.get("/api/<pid>/export")
def api_export(pid):
    """The link that opens ÐWallet with this collection ready to inscribe."""
    from .wallet import wallet_origin
    return _api(pid, lambda p, b: jsonify(ok=True, url=f"{wallet_origin()}/wallet/#studio={p['public_id']}.{p['export_token']}"))
