"""Public tip jar: /tip (the jar and tip wall), /tip/<token> (pay a named tip)."""
from flask import Blueprint, abort, jsonify, redirect, render_template, request, url_for

from .. import chain, money, tips
from ..doge import payment_uri
from ..security import current_user, rate_limit

bp = Blueprint("tips", __name__, url_prefix="/tip")
OG_WALLET_SEND = "https://bossbuilders.ca/wallet/hub#wallet-send"


def _feed():
    w = tips.wall()
    return {
        "total": tips.short(w["total"]), "total_koinu": w["total"], "count": w["count"],
        "biggest": tips.short(w["biggest"]), "goal": tips.short(w["goal"]),
        "progress": min(100, round(100 * w["total"] / w["goal"], 1)) if w["goal"] else 0,
        "tips": [tips.public_tip(r) for r in w["tips"]],
        "coins": tips.jar_layout(w["tips"]),
    }


@bp.get("/")
def jar():
    addr = tips.address()
    if not addr:
        return render_template("tip/jar.html", addr=None, feed=None)
    try:
        tips.sync(min_interval=tips.SYNC_EVERY_IDLE)
    except chain.ChainError:
        pass  # show what we have
    me = current_user()
    return render_template("tip/jar.html", addr=addr, feed=_feed(), presets=tips.presets(),
                           any_uri=f"dogecoin:{addr}", og_send=OG_WALLET_SEND,
                           default_name=(me["name"] or (me["wallet_address"][:6] + "…" + me["wallet_address"][-4:] if me["wallet_address"] else "")) if me else "")


@bp.get("/feed.json")
def feed():
    if not tips.address():
        return jsonify(enabled=False)
    resp = jsonify(enabled=True, **_feed())
    resp.headers["Cache-Control"] = "no-store"
    return resp


@bp.post("/")
def start():
    rate_limit("checkout", "tip")
    if not tips.address():
        abort(404)
    raw = (request.form.get("amount") or "").strip()
    try:
        amount = money.parse_doge(raw)
    except ValueError:
        amount = 0
    try:
        it = tips.create_intent(amount, request.form.get("name"), request.form.get("note"), current_user())
    except tips.TipError as e:
        return render_template("tip/jar.html", addr=tips.address(), feed=_feed(), presets=tips.presets(), error=str(e),
                               any_uri=f"dogecoin:{tips.address()}", og_send=OG_WALLET_SEND, default_name=""), 400
    return redirect(url_for("tips.pay", token=it["token"]))


@bp.get("/<token>")
def pay(token):
    it = tips.intent(token)
    if not it:
        abort(404)
    uri = payment_uri(it["address"], it["amount_koinu"], label="Dogecoin.Store tip jar")
    return render_template("tip/pay.html", it=it, uri=uri, amount=money.doge_exact(it["amount_koinu"]).rstrip("0").rstrip("."),
                           og_send=OG_WALLET_SEND, seconds_left=max(0, it["expires_at"] - tips.now()))


@bp.post("/<token>/check")
def check(token):
    rate_limit("payment_check", "tip")
    it = tips.intent(token)
    if not it:
        abort(404)
    if it["status"] == "open":
        try:
            tips.sync()
        except chain.ChainError:
            return jsonify(state="waiting", note="Can't reach the blockchain right now. Still watching.")
        it = tips.intent(token)
    if it["status"] == "received":
        t = tips.query("SELECT * FROM tips WHERE id=?", (it["tip_id"],), one=True)
        return jsonify(state="received", confirmations=t["confirmations"], txid=t["txid"], wall=url_for("tips.jar") + f"#tip-{t['id']}")
    return jsonify(state="expired" if it["status"] == "expired" else "waiting")
