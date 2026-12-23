"""Ðnode pages: run a node, approve a node, the agent's pairing API and the hub's internal sync."""
import functools
import hashlib
import hmac
import json
import time
from pathlib import Path

from flask import Blueprint, Response, abort, current_app, jsonify, render_template, request, url_for

from .. import assets, dnode_auth, network, settings
from ..security import audit, rate_limit

bp = Blueprint("network", __name__, url_prefix="/network")
ROOT = Path(__file__).resolve().parents[2] / "deploy" / "node"


def _open():
    return network.enabled()


def _base():
    return (current_app.config.get("PUBLIC_BASE_URL") or request.host_url).rstrip("/")


@bp.get("/")
def home():
    if not _open():
        abort(404)
    return render_template("network/home.html", stats=network.stats(), payouts=settings.get("network_payouts_enabled"),
                           nodes=[network.public_node(r) for r in network.nodes()][:100],
                           install=f"curl -fsSL {_base()}/network/install.sh | bash")


@bp.route("/join", methods=["GET", "POST"])
def join():
    if not _open():
        abort(404)
    code = (request.values.get("code") or "").strip().upper()
    p = network.pairing(code) if code else None
    done = err = None
    if request.method == "POST" and p:
        rate_limit("network_pair", "approve")
        try:
            pid = network.approve(code, request.form.get("address"), request.form.get("signature"))
            audit("network.node_added", "network_node", pid)
            done = pid
        except network.NetworkError as e:
            err = str(e)
        p = network.pairing(code)
    return render_template("network/join.html", code=code, p=p, done=done, err=err,
                           message=network.join_message(p["name"], p["code"], network.pairing_key(p["code"])) if p else "")


# ---------- installer and agent ----------
def _agent_bytes():
    return (ROOT / "dnode.py").read_bytes()


@bp.get("/dnode.py")
def agent():
    return Response(_agent_bytes(), mimetype="text/x-python", headers={"Cache-Control": "no-cache"})


@bp.get("/install.sh")
def install():
    text = (ROOT / "install.sh").read_text()
    text = text.replace("__STORE__", _base()).replace("__AGENT_SHA256__", hashlib.sha256(_agent_bytes()).hexdigest())
    return Response(text, mimetype="text/x-shellscript", headers={"Cache-Control": "no-cache"})


# ---------- agent API (no browser session) ----------
@bp.post("/api/pair")
def api_pair():
    if not _open():
        return jsonify(ok=False, error="The node network isn't open yet."), 403
    rate_limit("network_pair")
    b = request.get_json(silent=True) or {}
    try:
        code = network.start_pairing(b.get("name"), b.get("secret_hash"), b.get("os"), b.get("version"),
                                     b.get("public_key"), b.get("proof"))
    except network.NetworkError as e:
        return jsonify(ok=False, error=str(e)), 400
    return jsonify(ok=True, code=code, url=f"{_base()}{url_for('network.join')}?code={code}", expires_in=network.PAIR_SECS)


@bp.post("/api/claim")
def api_claim():
    rate_limit("network_claim")
    b = request.get_json(silent=True) or {}
    try:
        got = network.claim(b.get("code"), b.get("secret"))
    except network.NetworkError as e:
        return jsonify(ok=False, error=str(e)), 400
    if not got:
        return jsonify(ok=True, waiting=True)
    hub = current_app.config.get("NETWORK_PUBLIC_HUB_URL") or f"{_base()}/network/hub"
    return jsonify(ok=True, waiting=False, hub=hub.rstrip("/"), hubs=[hub.rstrip("/")] + [h["url"] for h in network.hubs()[1:]], **got)


# ---------- signed node API ----------
def node_api(fn):
    """A request signed by a node's own key. The audience is this site, so it can't be replayed to another one."""
    @functools.wraps(fn)
    def wrapper(*a, **kw):
        if not _open():
            return jsonify(ok=False, error="The node network isn't open."), 403
        rate_limit("dnode_api")
        try:
            node, body = dnode_auth.require_node(_base())
        except dnode_auth.AuthError as e:
            return jsonify(ok=False, error=str(e), time=int(time.time())), 401
        return fn(node, body, *a, **kw)
    return wrapper


@bp.get("/api/v1/directory")
def api_directory():
    if not _open():
        abort(404)
    r = jsonify(network.directory())
    r.headers["Cache-Control"] = "public, max-age=60"
    return r


@bp.post("/api/v1/offer")
@node_api
def api_offer(node, b):
    return jsonify(ok=True, offer=network.save_offer(node, b.get("offer"), b.get("hardware")))


@bp.post("/api/v1/withdraw")
@node_api
def api_withdraw(node, b):
    network.withdraw(node)
    audit("network.withdraw", "network_node", node["public_id"])
    return jsonify(ok=True)


# ---------- multi-part assets ----------
@bp.get("/asset/<mid>")
def asset_page(mid):
    a = assets.get(mid)
    if not _open() or not a:
        abort(404)
    return render_template("network/asset.html", a=a)


@bp.post("/api/v1/assets")
def api_asset_register():
    if not _open():
        abort(404)
    rate_limit("dnode_asset")
    try:
        a = assets.register((request.get_json(silent=True) or {}).get("id"))
    except assets.AssetError as e:
        return jsonify(ok=False, error=str(e)), 400
    return jsonify(ok=True, asset=a, url=url_for("network.asset_page", mid=a["manifest_id"]))


@bp.get("/api/v1/assets/<mid>")
def api_asset(mid):
    a = assets.get(mid) if _open() else None
    return jsonify(ok=True, asset=a) if a else (jsonify(ok=False, error="Unknown asset."), 404)


@bp.get("/api/v1/assets/<mid>/content")
def api_asset_content(mid):
    """The verified file. Always a download with no type of its own: people inscribe anything, and it must never run here."""
    if not _open():
        abort(404)
    rate_limit("dnode_asset_content")
    try:
        data = assets.content(mid)
    except assets.AssetError as e:
        return jsonify(ok=False, error=str(e)), 404
    return Response(data, mimetype="application/octet-stream", headers={
        "Content-Disposition": f'attachment; filename="{mid[:16]}.bin"', "Content-Security-Policy": "default-src 'none'; sandbox",
        "X-Content-Type-Options": "nosniff", "Cache-Control": "public, max-age=86400"})


# ---------- hub -> store ----------
@bp.post("/internal/sync")
def internal_sync():
    hub = next((h for h in network.hubs() if h["id"] == request.headers.get("X-Hub-Id", "main")), None)
    if not hub or (hub["id"] == "main" and request.remote_addr not in ("127.0.0.1", "::1")):
        abort(404)
    secret = hub["secret"]
    raw = request.get_data(cache=False) or b""
    sig = request.headers.get("X-Hub-Signature", "")
    if not secret or not hmac.compare_digest(sig, hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()):
        abort(403)
    try:
        body = json.loads(raw)
    except ValueError:
        abort(400)
    if abs(int(body.get("ts", 0)) - int(time.time())) > 60:
        abort(403)
    removed = network.sync(body.get("online") or {}, hub["id"])
    if body.get("check"):
        network.check_nodes()
        assets.check_history()
        assets.check_pending()
    return jsonify(ok=True, removed=removed, keys=network.node_keys(), audience=hub["url"])
