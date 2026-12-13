"""DogeWorld pages and JSON API (same-origin, session + CSRF). Players sign in with their Dogecoin wallet."""
import time
from pathlib import Path

from flask import Blueprint, abort, current_app, jsonify, render_template, request, url_for

from .. import dogeworld
from ..security import current_user, rate_limit

bp = Blueprint("dogeworld", __name__, url_prefix="/dogeworld")


def _player():
    u = current_user()
    return u if u and u["wallet_address"] else None


def _api_player():
    u = _player()
    if not u:
        abort(401, description="Sign in with your Dogecoin wallet to play.")
    return u


def _engine_installed():
    if current_app.config.get("DOGEWORLD_SKIP_ENGINE_CHECK"):
        return True
    return (Path(current_app.static_folder) / "dogeworld" / "vendor" / "three.module.min.js").is_file()


@bp.get("/")
@bp.get("")
def world():
    u = _player()
    if not u:
        return render_template("dogeworld/enter.html", signed_in=bool(current_user()),
                               login_url=url_for("account.login", next="/dogeworld/") + "#wallet",
                               items=[i for i in dogeworld.items() if i["for_sale"]][:8])
    if not _engine_installed():
        return render_template("dogeworld/enter.html", signed_in=True, setting_up=True, login_url="", items=[]), 503
    resp = current_app.make_response(render_template("dogeworld/world.html"))
    resp.headers["Cache-Control"] = "no-store"
    return resp


@bp.get("/api/items")
def api_items():
    return jsonify({"items": dogeworld.items()})


@bp.get("/api/me")
def api_me():
    u = _api_player()
    owned = dogeworld.owned_keys(u["id"])
    p = dogeworld.profile(u)
    return jsonify({
        "player": {"id": dogeworld.public_player_id(u["id"]) if current_app.config.get("DOGEWORLD_TICKET_SECRET") else None,
                   "display_name": p["display_name"], "equipped": p["equipped"],
                   "look": dogeworld.look_specs(p["equipped"]),
                   "wallet": u["wallet_address"][:5] + "…" + u["wallet_address"][-4:]},
        "owned": sorted(owned),
        "items": dogeworld.items(),
        "zones": [{"id": k, **v} for k, v in dogeworld.ZONES.items()],
        "live": {"enabled": bool(current_app.config.get("DOGEWORLD_TICKET_SECRET")),
                 "url": current_app.config.get("DOGEWORLD_REALTIME_URL")},
        "links": {"shop": url_for("shop.category", slug="dogeworld"), "account": url_for("account.home")},
        "is_ceo": u["role"] == "admin",
        "server_time_ms": int(time.time() * 1000),
    })


@bp.post("/api/profile")
def api_profile():
    u = _api_player()
    rate_limit("dogeworld_profile")
    data = request.get_json(silent=True) or {}
    try:
        p = dogeworld.save_profile(u, display_name=data.get("display_name"), equipped=data.get("equipped"))
    except dogeworld.DogeWorldError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    return jsonify({"ok": True, "display_name": p["display_name"], "equipped": p["equipped"],
                    "look": dogeworld.look_specs(p["equipped"])})


@bp.post("/api/ticket")
def api_ticket():
    u = _api_player()
    rate_limit("dogeworld_ticket")
    zone = (request.get_json(silent=True) or {}).get("zone") or "genesis-plaza"
    try:
        ticket, body = dogeworld.issue_ticket(u, zone)
    except dogeworld.DogeWorldError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    return jsonify({"ok": True, "ticket": ticket, "expires_at": body["exp"], "player_id": body["pid"],
                    "url": current_app.config.get("DOGEWORLD_REALTIME_URL")})
