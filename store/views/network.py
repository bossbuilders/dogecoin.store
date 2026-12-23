"""Ðnode pages: run a node, approve a node, the agent's pairing API and the hub's internal sync."""
import hashlib
import hmac
import json
import time
from pathlib import Path

from flask import Blueprint, Response, abort, current_app, jsonify, render_template, request, url_for

from .. import network, settings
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
                           message=network.join_message(p["name"], p["code"]) if p else "")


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
        code = network.start_pairing(b.get("name"), b.get("secret_hash"), b.get("os"), b.get("version"))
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
    return jsonify(ok=True, waiting=False, hub=hub.rstrip("/"), **got)


# ---------- hub -> store ----------
@bp.post("/internal/sync")
def internal_sync():
    if request.remote_addr not in ("127.0.0.1", "::1"):
        abort(404)
    secret = current_app.config.get("NETWORK_HUB_SECRET")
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
    removed = network.sync(body.get("online") or {})
    if body.get("check"):
        network.check_nodes()
    return jsonify(ok=True, removed=removed)
