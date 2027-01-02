"""Ðnode pages: run a node, approve a node, the agent's pairing API and the hub's internal sync."""
import base64
import functools
import hashlib
import hmac
import ipaddress
import json
import os
import re
import socket
import time
from pathlib import Path

from flask import Blueprint, Response, abort, current_app, jsonify, render_template, request, url_for

from .. import aimodels, assets, cloud, compute, dnode_auth, network, settings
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
    return render_template("network/home.html", stats=network.stats(),
                           nodes=[network.public_node(r) for r in network.nodes()][:100],
                           install=f"curl -fsSL {_base()}/network/install.sh | bash",
                           install_dawg=f"curl -fsSL {_base()}/network/install.sh | bash -s -- --indexer dawg",
                           install_media=f"curl -fsSL {_base()}/network/install.sh | bash -s -- --media yes",
                           media_ready=bool(_media_bundle()))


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


@bp.get("/api/v1/media-nodes")
def api_media_nodes():
    """For the ÐMedia anchor: trusted Ðnodes with the media role, signed. Node ids and public keys only."""
    if not _open():
        abort(404)
    r = jsonify(network.media_directory())
    r.headers["Cache-Control"] = "no-store"
    return r


@bp.post("/api/v1/media-nodes/members")
def api_media_members():
    """The members list for ÐMedia: coordinator addresses included. Only for a request signed by a trusted Ðnode
    (Dnode-Signed-v1) or by a registered app's key (Dmedia-App-v1, for LiveÐ). Never cached, never public."""
    if not _open():
        abort(404)
    rate_limit("dnode_api")
    try:
        if request.headers.get("X-Dmedia-App"):
            dnode_auth.require_app(_base(), network.media_apps())
        else:
            node, _ = dnode_auth.require_node(_base())
            if not node["trusted"]:
                raise dnode_auth.AuthError("Only trusted nodes get this list.")
    except dnode_auth.AuthError as e:
        return jsonify(ok=False, error=str(e), time=int(time.time())), 401
    r = jsonify(network.media_members_directory())
    r.headers["Cache-Control"] = "no-store"
    return r


# ---------- ÐMedia setup for trusted Ðnodes (dnode.py media --setup) ----------
BUNDLE_NAME = re.compile(r"dmedia-server-\d{1,3}\.\d{1,3}\.\d{1,3}-[0-9a-f]{7,40}\.tgz")
_bundle_cache = {}


def _media_bundle():
    """The bundle named by DMEDIA_BUNDLE_FILE, with its SHA-256. None when there is none, or it isn't a bundle."""
    path = current_app.config.get("DMEDIA_BUNDLE_FILE") or ""
    if not path or not BUNDLE_NAME.fullmatch(os.path.basename(path)):
        return None
    try:
        st = os.stat(path)
    except OSError:
        return None
    if not 0 < st.st_size <= 20_000_000:
        return None
    key = (path, st.st_mtime_ns, st.st_size)
    if _bundle_cache.get("key") != key:
        with open(path, "rb") as f:
            data = f.read()
        _bundle_cache.update(key=key, data=data, info={"name": os.path.basename(path)[:-4], "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)})
    return _bundle_cache


def _caller_ip():
    """The internet address this request came from, if it is a public one. Told only to the node itself; never kept."""
    try:
        ip = ipaddress.ip_address(request.remote_addr or "")
    except ValueError:
        return None
    return str(ip) if ip.is_global else None


def _trusted_node_api(fn):
    @functools.wraps(fn)
    def wrapper(node, body, *a, **kw):
        if not node["trusted"]:
            return jsonify(ok=False, trusted=False, error="ÐMedia is only for trusted Ðnodes. Dogecoin.Store marks a node trusted after checking it."), 403
        rate_limit("dnode_media_setup")
        return fn(node, body, *a, **kw)
    return wrapper


@bp.post("/api/v1/media/setup")
@node_api
def api_media_setup(node, body):
    """What `dnode.py media --setup` needs: may this node carry calls, the address the store sees it at, and which
    ÐMedia bundle it would install. An untrusted node only learns that it isn't trusted yet."""
    if not node["trusted"]:
        return jsonify(ok=True, trusted=False)
    b = _media_bundle()
    return jsonify(ok=True, trusted=True, your_ip=_caller_ip(), bundle=b["info"] if b else None)


@bp.post("/api/v1/media/bundle")
@node_api
@_trusted_node_api
def api_media_bundle(node, body):
    """The ÐMedia server bundle, for trusted nodes only (its code isn't public)."""
    b = _media_bundle()
    if not b:
        return jsonify(ok=False, error="The store has no ÐMedia bundle to give out yet."), 404
    audit("dnode.media_bundle", "dnode", node["public_id"], bundle=b["info"]["name"])
    r = jsonify(ok=True, **b["info"], data=base64.b64encode(b["data"]).decode())
    r.headers["Cache-Control"] = "no-store"
    return r


@bp.post("/api/v1/media/check")
@node_api
@_trusted_node_api
def api_media_check(node, body):
    """Can people on the internet reach this node? The store tries a TCP connection back to the address the request
    came from, on the node's own ÐMedia ports only (at most 8), and says which answered. It never connects anywhere else."""
    ip = _caller_ip()
    if not ip:
        return jsonify(ok=False, error="The store can't see a public internet address for this node."), 400
    ports = body.get("ports") if isinstance(body, dict) else None
    if not isinstance(ports, list) or not 0 < len(ports) <= 8 or not all(isinstance(p, int) and (p in (80, 443) or 1024 <= p <= 65535) for p in ports):
        return jsonify(ok=False, error="ports: up to 8 numbers, 80, 443 or 1024 to 65535."), 400

    def reachable(port):
        try:
            with socket.create_connection((ip, port), timeout=3):
                return True
        except OSError:
            return False
    return jsonify(ok=True, open={str(p): reachable(p) for p in sorted(set(ports))})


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


# ---------- jobs: the node's side ----------
@bp.post("/api/v1/jobs/lease")
@node_api
def api_job_lease(node, b):
    j = compute.lease(node)
    if not j:
        return jsonify(ok=True, job=None)
    return jsonify(ok=True, job={**j, "input": base64.b64encode(j["input"]).decode()})


@bp.post("/api/v1/jobs/progress")
@node_api
def api_job_progress(node, b):
    return jsonify(ok=True, go_on=compute.progress(node, b.get("lease"), b.get("percent")))


@bp.post("/api/v1/jobs/result")
@node_api
def api_job_result(node, b):
    try:
        out = base64.b64decode(str(b.get("output") or ""), validate=True)
        compute.finish(node, b.get("lease"), b.get("status"), out, b.get("seconds"), b.get("detail") or "")
    except (compute.JobError, ValueError) as e:
        return jsonify(ok=False, error=str(e)), 400
    return jsonify(ok=True)


# ---------- services: the customer's side (business account keys) ----------
def service(scope):
    def deco(fn):
        @functools.wraps(fn)
        def wrapper(*a, **kw):
            if not _open():
                return jsonify(ok=False, error="Not open."), 403
            try:
                t = cloud.by_key(request.headers.get("Authorization"), scope)
            except cloud.CloudError as e:
                rate_limit("dnode_service_bad")
                return jsonify(ok=False, error=str(e)), 401
            rate_limit("dnode_service", t["public_id"])
            b = request.get_json(silent=True) if request.method == "POST" else {}
            try:
                return fn(t, b if isinstance(b, dict) else {}, *a, **kw)
            except (compute.JobError, cloud.CloudError, aimodels.ModelError, ValueError) as e:
                return jsonify(ok=False, error=str(e)), 400
        return wrapper
    return deco


def _data(b, name="input"):
    """Input as text ("input") or base64 ("input_base64")."""
    if f"{name}_base64" in b:
        return base64.b64decode(str(b[f"{name}_base64"]), validate=True)
    return str(b.get(name) or "").encode()


@bp.post("/api/v1/services/jobs")
@service("jobs:write")
def svc_submit(t, b):
    return jsonify(ok=True, id=compute.submit(t, b.get("runner"), _data(b), b.get("private") is True, b.get("request_key")))


@bp.get("/api/v1/services/jobs/<jid>")
@service("jobs:read")
def svc_job(t, b, jid):
    j = compute.job(t, jid)
    if not j:
        return jsonify(ok=False, error="Unknown job."), 404
    out = compute.public_job(j)
    if j["output"] is not None:
        out["output_base64"] = base64.b64encode(j["output"]).decode()
    return jsonify(ok=True, job=out)


@bp.post("/api/v1/services/jobs/<jid>/cancel")
@service("jobs:write")
def svc_cancel(t, b, jid):
    return jsonify(ok=compute.cancel(t, jid))


@bp.post("/api/v1/services/jobs/<jid>/dispute")
@service("jobs:write")
def svc_dispute(t, b, jid):
    cloud.dispute(t, jid, b.get("reason"))
    return jsonify(ok=True)


@bp.get("/api/v1/services/models")
@service("ai")
def svc_models(t, b):
    return jsonify(ok=True, models=aimodels.available(t))


@bp.post("/api/v1/services/ai")
@service("ai")
def svc_ai(t, b):
    return jsonify(ok=True, id=aimodels.infer(t, b.get("model"), b.get("prompt"), b.get("private") is True, b.get("request_key")))


@bp.post("/api/v1/services/datasets")
@service("datasets")
def svc_dataset(t, b):
    return jsonify(ok=True, id=aimodels.add_dataset(t, b.get("name"), b.get("version"), b.get("sha256"), b.get("license") or "", b.get("keep_days")))


@bp.post("/api/v1/services/datasets/<did>/consent")
@service("datasets")
def svc_consent(t, b, did):
    aimodels.set_consent(t, did, b.get("training"), b.get("public_models"))
    return jsonify(ok=True)


@bp.post("/api/v1/services/train")
@service("datasets")
def svc_train(t, b):
    return jsonify(ok=True, id=aimodels.train(t, b.get("runner"), b.get("dataset"), _data(b), b.get("request_key")))


@bp.post("/api/v1/services/models")
@service("datasets")
def svc_save_model(t, b):
    return jsonify(ok=True, id=aimodels.save_trained(t, b.get("job"), b.get("name"), b.get("version"), b.get("license") or ""))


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


@bp.get("/api/v1/txchain/<txid>")
def api_txchain(txid):
    """The raw transactions behind one inscription, for clients that check them on their own (see /network/lite)."""
    if not _open() or len(txid) != 64 or set(txid) - set("0123456789abcdef"):
        abort(404)
    rate_limit("dnode_txchain")
    t = assets._Txs()
    try:
        if not t(txid):
            raise assets.AssetError("Not found.")
    except assets.AssetError as e:
        return jsonify(ok=False, error=str(e)), 404
    r = jsonify(ok=True, txs=[x.hex() for x in t.have.values()])
    r.headers["Cache-Control"] = "public, max-age=3600"
    return r


@bp.get("/lite")
def lite():
    """Ðnode on a phone: network status, and checking an asset on the device itself. No app store, nothing in the background."""
    if not _open():
        abort(404)
    return render_template("network/lite.html", stats=network.stats())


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
        compute.tidy()
        cloud.check_invoices()
    return jsonify(ok=True, removed=removed, keys=network.node_keys(), audience=hub["url"])


# ---------- coin checks for other wallets (ÐWorld change B10: OG Wallet on bossbuilders.ca) ----------
@bp.get("/api/v1/indexer/output/<outpoint>")
def indexer_output(outpoint):
    """What a coin holds (Doginals, DRC-20 transfers, Dunes), ord-style, from our indexers then Ðnode. Read only."""
    import re
    from .. import walletchain
    if not settings.get("indexer_relay_enabled"):
        return jsonify(error="closed"), 404
    if not re.fullmatch(r"[0-9a-f]{64}:\d{1,6}", outpoint):
        return jsonify(error="a coin is <txid>:<output>"), 400
    rate_limit("indexer_relay")
    data, status = walletchain._get_json(f"/output/{outpoint}")
    if status == 404:
        return jsonify(error="unknown coin"), 404
    if data is None:
        return jsonify(error="no indexer could answer; treat the coin as unknown"), 503
    resp = jsonify(data)
    resp.headers["Cache-Control"] = "no-store"
    return resp


# ---------- shared wallets for other wallets (OG Wallet on bossbuilders.ca) ----------
# The same shared wallets as ÐWallet's, for wallets on other sites. No browser session here: every change is signed
# by a member's key (DOGE-ACTION), and only public data passes through (docs/protocol/SHARED-WALLETS.md).
@bp.route("/api/v1/shared/<path:rest>", methods=["GET", "POST"])
def shared_api(rest):
    import re
    from .. import treasury, walletchain
    from .. import wallet as W
    from ..chain import ChainError
    from ..doge import is_address
    if not settings.get("shared_relay_enabled"):
        return jsonify(ok=False, error="closed"), 404
    rate_limit("shared_relay")
    body = request.get_json(silent=True) or {}
    parts = rest.strip("/").split("/")
    try:
        if parts in (["treasuries"], ["waiting"]) and request.method == "GET":
            return jsonify(ok=False, error="Sign for your list: see docs/protocol/SHARED-WALLETS.md."), 410
        if parts in (["treasuries", "mine"], ["waiting"]) and request.method == "POST":
            return jsonify(ok=True, items=treasury.waiting_mine(body) if parts == ["waiting"] else treasury.list_mine(body))
        if parts == ["treasuries"] and request.method == "POST":       # bring an existing shared wallet (an older DAO treasury)
            tid = treasury.create(body)
            audit("wallet.treasury.create", "treasury", tid, via="relay", imported=True)
            return jsonify(ok=True, **treasury.public(treasury.get(tid)))
        if parts[0] == "paytags":
            from .. import paytags
            if len(parts) == 1 and request.method == "GET":
                address = (request.args.get("address") or "").strip()
                if not is_address(address):
                    return jsonify(ok=False, error="Not a Dogecoin address."), 400
                return jsonify(ok=True, items=paytags.of_address(address))
            if len(parts) == 2 and parts[1] in ("claim", "release") and request.method == "POST":
                try:
                    if parts[1] == "claim":
                        return jsonify(ok=True, **paytags.claim(body))
                    paytags.release(body)
                    return jsonify(ok=True)
                except paytags.TagError as e:
                    return jsonify(ok=False, error=str(e)), 400
            if len(parts) == 2 and request.method == "GET":
                row = paytags.get(parts[1])
                if not row or not row["active"]:
                    return jsonify(ok=False, error="No one has that ÐTag."), 404
                return jsonify(ok=True, **paytags.public(row))
            return jsonify(ok=False, error="unknown"), 404
        if parts == ["coins"] and request.method == "GET":
            address = (request.args.get("address") or "").strip()
            if not is_address(address):
                return jsonify(ok=False, error="Not a Dogecoin address."), 400
            try:
                coins = walletchain.mark(walletchain.utxos(address))
            except ChainError:
                return jsonify(ok=False, error="Couldn't reach the Dogecoin network. Try again in a minute."), 503
            return jsonify(ok=True, address=address, coins=coins)
        if parts == ["invites"] and request.method == "POST":
            iid = treasury.invite(body)
            audit("wallet.treasury.invite", "treasury_invite", iid, via="relay")
            return jsonify(ok=True, **treasury.public_invite(treasury.get_invite(iid)))
        if len(parts) in (2, 3) and parts[0] == "invites" and re.fullmatch(r"[\w-]{6,40}", parts[1]):
            inv = treasury.get_invite(parts[1])
            if not inv:
                return jsonify(ok=False, error="unknown invite"), 404
            if len(parts) == 3 and request.method == "POST" and parts[2] in ("join", "leave", "finish"):
                if parts[2] == "join":
                    treasury.join(inv, body)
                elif parts[2] == "leave":
                    treasury.leave(inv, body)
                else:
                    tid = treasury.finish(inv, body)
                    audit("wallet.treasury.create", "treasury", tid, invite=inv["id"], via="relay")
                inv = treasury.get_invite(parts[1])
            elif len(parts) == 3 or request.method != "GET":
                return jsonify(ok=False, error="unknown"), 404
            return jsonify(ok=True, **treasury.public_invite(inv))
        if len(parts) in (2, 3) and parts[0] == "treasuries" and re.fullmatch(r"[\w-]{6,40}", parts[1]):
            t = treasury.get(parts[1])
            if not t:
                return jsonify(ok=False, error="unknown shared wallet"), 404
            if len(parts) == 3 and request.method == "POST":
                action = parts[2]
                if action == "propose":
                    treasury.propose(t, body)
                elif action == "plan":
                    treasury.plan(t, body)
                elif action == "unplan":
                    treasury.unplan(t, body)
                elif action in ("sign", "cancel", "send"):
                    p = treasury.proposal(t, body.get("proposal") or 0)
                    if not p:
                        return jsonify(ok=False, error="unknown proposal"), 404
                    if action == "sign":
                        treasury.add_sigs(t, p, body)
                    elif action == "cancel":
                        treasury.cancel(t, p, body)
                    else:
                        raw = treasury.check_final(t, p, str(body.get("hex") or ""))
                        info = W.check(raw.hex(), [t["address"]])
                        try:
                            txid = walletchain.broadcast(raw.hex())
                        except ChainError as e:
                            return jsonify(ok=False, error="The Dogecoin network didn't accept it. The coins may already be spent: refresh.", detail=str(e)[:300]), 502
                        W.record(txid, t["address"], info["out_koinu"])
                        treasury.mark_sent(p, txid)
                        audit("wallet.treasury.send", "treasury", t["id"], txid=txid, via="relay")
                else:
                    return jsonify(ok=False, error="unknown"), 404
                t = treasury.get(parts[1])
            elif len(parts) == 3 or request.method != "GET":
                return jsonify(ok=False, error="unknown"), 404
            return jsonify(ok=True, **treasury.public(t))
    except (treasury.TreasuryError, W.WalletError) as e:
        return jsonify(ok=False, error=str(e)), 400
    except (TypeError, ValueError):
        return jsonify(ok=False, error="bad request"), 400
    return jsonify(ok=False, error="unknown"), 404


# ---------- coins for other wallets (OG Wallet): BlockCypher or Ðnodes, as the owner set, with Doginal/Dunes marks ----------
@bp.get("/api/v1/wallet/utxos")
def wallet_utxos():
    from .. import walletchain
    from ..chain import ChainError
    from ..doge import is_address
    if not settings.get("network_wallet_data"):
        return jsonify(ok=False, error="closed"), 404
    address = (request.args.get("address") or "").strip()
    if not is_address(address):
        return jsonify(ok=False, error="Not a Dogecoin address."), 400
    rate_limit("shared_relay")
    src = request.args.get("from")
    if src == "nodes":                    # OG Wallet chooses its own order, so it can ask for nodes alone...
        coins = walletchain._node_utxos(address)
        if coins is None:
            return jsonify(ok=False, error="No node could answer."), 503
        coins = walletchain.mark(coins)
    elif src == "blockcypher":            # ...or BlockCypher alone, for its one-in-ten check of what nodes said
        try:
            coins = walletchain.mark(walletchain._bc_utxos(address))
        except ChainError:
            return jsonify(ok=False, error="BlockCypher could not answer."), 503
    elif src:
        return jsonify(ok=False, error="from must be nodes or blockcypher."), 400
    else:
        try:
            coins = walletchain.mark(walletchain.utxos(address))
        except ChainError:
            return jsonify(ok=False, error="Neither the nodes nor BlockCypher could answer. Try again in a minute."), 503
    resp = jsonify(ok=True, address=address, utxos=coins, source=src or "store")
    resp.headers["Cache-Control"] = "no-store"
    return resp


@bp.post("/api/v1/wallet/pushtx")
def wallet_pushtx():
    """Send an already-signed transaction through Ðnodes whose owners allow it (OG Wallet). Nodes only: the caller has
    its own other ways to send. Nothing here can spend: the transaction is signed before it arrives."""
    import re as _re
    from .. import network as N
    if not settings.get("network_wallet_data") or not settings.get("network_enabled"):
        return jsonify(ok=False, error="closed"), 404
    rate_limit("shared_relay")
    raw = ((request.get_json(silent=True) or {}).get("hex") or "").strip().lower()
    if not _re.fullmatch(r"[0-9a-f]{120,200000}", raw) or len(raw) % 2:
        return jsonify(ok=False, error="Not a signed transaction."), 400
    got = N.push(raw)
    if got and got[0] == "sent":
        return jsonify(ok=True, txid=got[1])
    if got and got[0] == "refused":
        return jsonify(ok=False, refused=True, error=str(got[1])[:300]), 422
    return jsonify(ok=False, error="No node could take it."), 503



# ---------- DogeWorld on the chain (beta) ----------
@bp.get("/world/genesis.json")
def world_genesis_json():
    """The world's starting record, for the Ðnode installer (--world yes). Only once the admin has published it."""
    from .. import world
    body = world.published()
    if body is None:
        return jsonify(ok=False, error="DogeWorld's starting record isn't published yet."), 404
    resp = current_app.response_class(body, mimetype="application/json")
    resp.headers["X-Genesis-Sha256"] = world.record()["sha256"]
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@bp.get("/api/v1/world/<path:rest>")
def world_relay(rest):
    """ÐWallet asking the nodes that run DogeWorld: a trusted node's answer, or what enough community nodes agree on."""
    from .. import world
    if world.published() is None or not settings.get("network_enabled"):
        return jsonify(ok=False, error="DogeWorld isn't open yet."), 404
    path = "/world/v1/" + rest + (("?" + request.query_string.decode()) if request.query_string else "")
    from ..network import PATH_RE
    if not PATH_RE.match(path):
        return jsonify(ok=False, error="Not a DogeWorld question."), 400
    rate_limit("world_relay")
    got = world.ask(path)
    if got is None:
        return jsonify(ok=False, error="No node that runs DogeWorld answered. Try again in a minute."), 503
    status, ctype, body = got
    resp = current_app.response_class(body, status=status, mimetype="application/json")
    resp.headers["Cache-Control"] = "no-store"
    return resp
