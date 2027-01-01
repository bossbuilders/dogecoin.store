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
                   "look": dogeworld.full_look(u, p["equipped"]),
                   "wallet": u["wallet_address"][:5] + "…" + u["wallet_address"][-4:]},
        "owned": sorted(owned),
        "items": dogeworld.items(),
        "zones": [{"id": k, **v} for k, v in dogeworld.all_zones().items()],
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
                    "look": dogeworld.full_look(u, p["equipped"])})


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


# ---------------- Games: Game Pass, Fight Club, Chess, Blocks, Poker, ... ----------------
def _pass_url():
    from .. import games
    p = games.pass_product()
    return url_for("shop.product", slug=p["slug"]) if p else None


@bp.get("/api/fightclub")
def api_fightclub():
    from .. import fightclub
    u = _player()
    return jsonify({
        "leaderboard": fightclub.leaderboard(10),
        "me": ({"credits": fightclub.credits(u["id"]), **fightclub.fighter(u["id"])} if u else None),
        "pass_url": _pass_url(),
    })


@bp.get("/api/games")
def api_games():
    from .. import games
    u = _player()
    out = []
    for g in games.public_games():
        out.append({**g, "leaderboard": games.leaderboard(g["key"], 10),
                    "me": games.stats(u["id"], g["key"]) if u else None})
    return jsonify({"games": out, "entries": games.entries(u["id"]) if u else 0, "pass_url": _pass_url()})


def _internal_body():
    """Live server -> store. Only from this machine, signed with the shared ticket secret, fresh timestamp."""
    import hashlib
    import hmac as _hmac
    import json as _json
    if request.remote_addr not in ("127.0.0.1", "::1"):
        abort(404)
    secret = current_app.config.get("DOGEWORLD_TICKET_SECRET")
    raw = request.get_data(cache=False) or b""
    sig = request.headers.get("X-DogeWorld-Signature", "")
    if not secret or not _hmac.compare_digest(sig, _hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()):
        abort(403)
    try:
        body = _json.loads(raw)
    except ValueError:
        abort(400)
    if abs(int(body.get("ts", 0)) - int(time.time())) > 60:
        abort(403)
    return body


@bp.post("/internal/match/start")
def internal_match_start():
    from .. import games
    from ..db import get_db, transaction
    b = _internal_body()
    uids = b.get("uids")
    con = get_db()
    try:
        with transaction(con):
            mid = games.start_match(con, str(b.get("match_id", ""))[:40], str(b.get("game", ""))[:20], uids, bool(b.get("ranked")))
    except games.GameError as e:
        return jsonify({"ok": False, "code": e.code, "error": str(e)}), 409
    out = {"ok": True, "id": mid}
    if b.get("ranked"):
        out["entries"] = {str(u): games.entries(u) for u in uids if u}
    return jsonify(out)


@bp.post("/internal/match/result")
def internal_match_result():
    from .. import games
    from ..db import get_db, transaction
    b = _internal_body()
    con = get_db()
    try:
        with transaction(con):
            m = games.finish_match(con, str(b.get("match_id", ""))[:40], b.get("places"), str(b.get("method", "")),
                                   b.get("detail"), b.get("scores"))
    except (games.GameError, ValueError, TypeError) as e:
        return jsonify({"ok": False, "code": getattr(e, "code", "bad_request"), "error": str(e)}), 409
    uids = [r["user_id"] for r in get_db().execute("SELECT user_id FROM match_players WHERE match_id=?", (m["id"],)) if r["user_id"]]
    return jsonify({"ok": True, "status": m["status"], "cards": {str(u): games.card(u) for u in uids}})


@bp.post("/internal/fight/start")
def internal_fight_start():
    from .. import fightclub
    from ..db import get_db, transaction
    b = _internal_body()
    con = get_db()
    try:
        with transaction(con):
            fid = fightclub.start_fight(con, str(b.get("fight_id", ""))[:40], b.get("a_uid"), b.get("b_uid"), bool(b.get("ranked")))
    except fightclub.FightError as e:
        return jsonify({"ok": False, "code": e.code, "error": str(e)}), 409
    out = {"ok": True, "id": fid}
    if b.get("ranked"):
        out["credits"] = {str(b["a_uid"]): fightclub.credits(b["a_uid"]), str(b["b_uid"]): fightclub.credits(b["b_uid"])}
    return jsonify(out)


@bp.post("/internal/fight/result")
def internal_fight_result():
    from .. import fightclub
    from ..db import get_db, transaction
    b = _internal_body()
    con = get_db()
    try:
        with transaction(con):
            f = fightclub.finish_fight(con, str(b.get("fight_id", ""))[:40], b.get("winner_uid"), b.get("method", ""),
                                       b.get("rounds", 0), b.get("detail"))
    except fightclub.FightError as e:
        return jsonify({"ok": False, "code": e.code, "error": str(e)}), 409
    cards = {}
    for uid in (f.get("a_user_id"), f.get("b_user_id")):
        if uid:
            fi = fightclub.fighter(uid)
            cards[str(uid)] = {"rating": fi["rating"], "wins": fi["wins"], "losses": fi["losses"], "champion": fi["champion"]}
    return jsonify({"ok": True, "status": f["status"], "cards": cards})


# ---------- cities and land (every change has a platform fee, paid from ÐWallet) ----------
def _paid(u, kind, run, check):
    """Run an action that costs a platform fee. Without a paid fee token: check it, then answer 402 with what to pay.
    With one: run the action with the details saved when the fee was asked for, and give the fee back if it fails."""
    from .. import actionfees
    b = request.get_json(silent=True) or {}
    if not actionfees.required(kind):
        run(check(b))
        return jsonify({"ok": True})
    token = b.get("fee_token")
    if not token:
        pay = actionfees.create(u, kind, check(b))
        return jsonify({"ok": False, "pay": pay, "error": f"This costs a Ð{pay['doge']} platform fee. Approve it in ÐWallet."}), 402
    try:
        r, payload = actionfees.claim(u, kind, token)
        actionfees.use(r)                                 # first, so two requests at once can't both run on one fee
    except actionfees.FeeError as e:
        return jsonify({"ok": False, "error": str(e)}), 409
    try:
        out = run(payload, r["txid"])
    except Exception:
        actionfees.give_back(r)
        raise
    return jsonify({"ok": True, **(out or {})})


@bp.get("/api/city/<name>")
def api_city(name):
    from .. import cities, land
    u = _api_player()
    rate_limit("dogeworld_profile")
    if not cities.get(name):
        return jsonify({"ok": False, "error": "Unknown city."}), 404
    return jsonify({"ok": True, **land.city(name, u)})


@bp.post("/api/city/plot")
def api_city_plot():
    from .. import land
    u = _api_player()
    rate_limit("dogeworld_profile")
    check = lambda b: land.build(u, str(b.get("id") or ""), b.get("style"), b.get("color"), b.get("title"), dry_run=True)
    run = lambda p, txid=None: land.build(u, p["id"], p["style"], p["color"], p["title"])
    try:
        return _paid(u, "build", run, check)
    except land.LandError as e:
        return jsonify({"ok": False, "error": str(e)}), 400


@bp.get("/api/city/placeables")
def api_city_placeables():
    from .. import land
    u = _api_player()
    rate_limit("dogeworld_profile")
    return jsonify({"ok": True, "items": land.placeables(u)})


@bp.post("/api/city/place")
def api_city_place():
    from .. import land
    u = _api_player()
    rate_limit("dogeworld_profile")
    b = request.get_json(silent=True) or {}
    try:
        if not b.get("item") and not b.get("fee_token"):
            land.unplace(u, str(b.get("parcel") or ""), b.get("slot") or 0)       # taking something off is free
            return jsonify({"ok": True})
        check = lambda b: land.place(u, str(b.get("parcel") or ""), b.get("slot"), str(b.get("item") or ""),
                                     str(b.get("size") or "medium"), b.get("rot") or 0, dry_run=True)
        run = lambda p, txid=None: land.place(u, p["parcel"], p["slot"], p["item"], p["size"], p["rot"])
        return _paid(u, "place", run, check)
    except land.LandError as e:
        return jsonify({"ok": False, "error": str(e)}), 400


@bp.get("/api/cities")
def api_cities():
    from .. import actionfees, cities, collections
    u = _api_player()
    fee = actionfees.required("city")
    return jsonify({"ok": True, "cities": [{"slug": c["slug"], "name": c["name"], "zone": "doge-city" if c["is_house"] else cities.ZONE_PREFIX + c["slug"],
                                            "house": bool(c["is_house"]), "founder": c["founder_address"]} for c in cities.active()],
                    "mine": [c["slug"] for c in cities.mine(u)], "addresses": collections.addresses(u),
                    "fee_doge": (str(fee[0] / 100_000_000).rstrip("0").rstrip(".") if fee else None)})


@bp.post("/api/cities")
def api_city_found():
    from .. import cities
    u = _api_player()
    rate_limit("dogeworld_profile")
    check = lambda b: cities.check_found(u, b.get("name"), b.get("founder"), b.get("description"))
    def run(p, txid=None):
        c = cities.found(u, p, txid)
        return {"city": {"slug": c["slug"], "name": c["name"], "zone": cities.ZONE_PREFIX + c["slug"]}}
    try:
        return _paid(u, "city", run, check)
    except cities.CityError as e:
        return jsonify({"ok": False, "error": str(e)}), 400


@bp.get("/api/cities/<slug>/snapshot.json")
def api_city_snapshot(slug):
    from .. import cities, collections
    u = _api_player()
    c = cities.get(slug) or abort(404)
    if not (c["founder_address"] in collections.addresses(u) or (c["is_house"] and u["role"] == "admin")):
        abort(403, description="Only the city's founder can take a snapshot.")
    resp = current_app.response_class(cities.snapshot_bytes(slug), mimetype="application/json")
    resp.headers["Content-Disposition"] = f'attachment; filename="{slug}-snapshot.json"'
    return resp


# ---------- Doginal collectibles (approved collections) ----------
@bp.get("/api/collectibles")
def api_collectibles():
    from .. import collections
    u = _api_player()
    rate_limit("dogeworld_profile")
    out = []
    for iid in collections.owned(u, fresh=request.args.get("fresh") == "1"):
        info = collections.item_info(iid) or {}
        if info.get("use") != "wear":
            continue
        out.append({"id": iid, "name": info.get("name") or info.get("collection"), "collection": info.get("collection"),
                    "image": url_for("market.content", iid=iid)})
    return jsonify({"ok": True, "items": out, "equipped": collections.equipped(u), "linked": collections.addresses(u),
                    "link_message": collections.link_message(collections.new_nonce())})


@bp.post("/api/collectibles/link")
def api_collectibles_link():
    from .. import collections
    u = _api_player()
    try:
        n = collections.link(u, (request.get_json(silent=True) or {}).get("items"))
    except collections.CollectionError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    return jsonify({"ok": True, "linked": n})


@bp.post("/api/collectibles/equip")
def api_collectibles_equip():
    from .. import collections
    u = _api_player()
    rate_limit("dogeworld_profile")
    iid = (request.get_json(silent=True) or {}).get("id")
    try:
        collections.equip(u, iid if isinstance(iid, str) else None)
    except collections.CollectionError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    p = dogeworld.profile(u)
    return jsonify({"ok": True, "look": dogeworld.full_look(u, p["equipped"])})
