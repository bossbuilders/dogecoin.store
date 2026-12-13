"""Doge Fight Club: Fight Pass credits from confirmed payments, signed live-server calls, rankings without prizes."""
import hashlib
import hmac
import json
import time

from conftest import first_variant, post
from test_dogeworld import _api, _confirm, _login, _owned  # noqa: F401  (shared helpers)

SECRET = "test-dogeworld-ticket-secret"


def _uid(app, address):
    with app.app_context():
        from store.db import query
        return query("SELECT id FROM users WHERE wallet_address=?", (address,), one=True)["id"]


def _credits(app, uid):
    with app.app_context():
        from store import fightclub
        return fightclub.credits(uid)


def _buy_pass(app, client, price=10 * 100_000_000):
    with app.app_context():
        from store.db import execute
        execute("UPDATE products SET status='active', price_minor=? WHERE slug='fight-pass-10'", (price,))
    post(client, "/bag/add", {"variant_id": first_variant(app, "fight-pass-10"), "quantity": 1})
    return post(client, "/checkout", {"place": "1", "email": ""})


def _signed(client, path, body, secret=SECRET, addr="127.0.0.1", ts=None):
    body = {"ts": int(ts if ts is not None else time.time()), **body}
    raw = json.dumps(body).encode()
    sig = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return client.post(path, data=raw, content_type="application/json",
                       headers={"X-DogeWorld-Signature": sig}, environ_base={"REMOTE_ADDR": addr})


def _grant(app, uid, n):
    with app.app_context():
        from store import fightclub
        from store.db import get_db, transaction
        con = get_db()
        with transaction(con):
            fightclub._ledger(con, uid, n, "grant")


def test_pass_credits_arrive_only_after_payment_confirms(app, client):
    a = _login(client, 0xF1)
    uid = _uid(app, a)
    token = _buy_pass(app, client).headers["Location"].rsplit("/", 1)[-1]
    assert _credits(app, uid) == 0
    _confirm(app, client, token)
    assert _credits(app, uid) == 10
    # a second check of the same paid order doesn't double-grant
    with app.app_context():
        from store import fightclub
        from store.db import get_db, query, transaction
        oid = query("SELECT id FROM orders WHERE public_token=?", (token,), one=True)["id"]
        con = get_db()
        with transaction(con):
            assert fightclub.grant_for_order(con, oid) == 0
    assert _credits(app, uid) == 10


def test_refund_takes_back_only_unused_fights(app, client):
    a = _login(client, 0xF2)
    uid = _uid(app, a)
    token = _buy_pass(app, client).headers["Location"].rsplit("/", 1)[-1]
    _confirm(app, client, token)
    b_uid = _uid(app, _login(app.test_client(), 0xF3))
    _grant(app, b_uid, 1)
    assert _signed(client, "/dogeworld/internal/fight/start", {"fight_id": "f-refund", "a_uid": uid, "b_uid": b_uid, "ranked": True}).json["ok"]
    assert _credits(app, uid) == 9
    with app.app_context():
        from store import orders
        from store.db import get_db, query, transaction
        oid = query("SELECT id FROM orders WHERE public_token=?", (token,), one=True)["id"]
        con = get_db()
        with transaction(con):
            orders.set_status(oid, "refund_requested", con=con)
            orders.set_status(oid, "refunded", con=con)
    assert _credits(app, uid) == 0


def test_guests_cannot_buy_a_pass(app, client):
    r = _buy_pass(app, client)
    assert r.status_code == 200 and b"Sign in with your Dogecoin wallet" in r.data


def test_internal_calls_need_localhost_signature_and_fresh_time(app, client):
    body = {"fight_id": "x1", "a_uid": _uid(app, _login(client, 0xFB)), "b_uid": None, "ranked": False}
    assert _signed(client, "/dogeworld/internal/fight/start", body, addr="203.0.113.9").status_code == 404
    assert _signed(client, "/dogeworld/internal/fight/start", body, secret="wrong-secret-wrong").status_code == 403
    assert _signed(client, "/dogeworld/internal/fight/start", body, ts=time.time() - 300).status_code == 403
    assert client.post("/dogeworld/internal/fight/start", json=body).status_code == 403    # unsigned
    assert _signed(client, "/dogeworld/internal/fight/start", body).json["ok"]               # free spar
    assert _signed(client, "/dogeworld/internal/fight/start", {**body, "fight_id": "x2", "a_uid": 99999}).status_code == 409


def test_ranked_fight_needs_a_fight_from_both(app, client):
    a, b = _uid(app, _login(client, 0xF4)), _uid(app, _login(app.test_client(), 0xF5))
    _grant(app, a, 2)
    r = _signed(client, "/dogeworld/internal/fight/start", {"fight_id": "r1", "a_uid": a, "b_uid": b, "ranked": True})
    assert r.status_code == 409 and r.json["code"] == "no_credits"
    assert _credits(app, a) == 2                       # nothing taken when it can't start
    _grant(app, b, 1)
    r = _signed(client, "/dogeworld/internal/fight/start", {"fight_id": "r2", "a_uid": a, "b_uid": b, "ranked": True})
    assert r.json["ok"] and r.json["credits"] == {str(a): 1, str(b): 0}
    assert _signed(client, "/dogeworld/internal/fight/start", {"fight_id": "r2", "a_uid": a, "b_uid": b, "ranked": True}).status_code == 409


def test_results_update_rankings_and_champion_with_no_money(app, client):
    a, b = _uid(app, _login(client, 0xF6)), _uid(app, _login(app.test_client(), 0xF7))
    _grant(app, a, 5); _grant(app, b, 5)
    for i in range(3):
        _signed(client, "/dogeworld/internal/fight/start", {"fight_id": f"c{i}", "a_uid": a, "b_uid": b, "ranked": True})
        r = _signed(client, "/dogeworld/internal/fight/result", {"fight_id": f"c{i}", "winner_uid": a, "method": "ko", "rounds": 2})
        assert r.json["ok"]
    card = r.json["cards"][str(a)]
    assert card["wins"] == 3 and card["rating"] > 1000 and card["champion"] is True
    assert r.json["cards"][str(b)]["losses"] == 3 and r.json["cards"][str(b)]["rating"] < 1000
    lb = client.get("/dogeworld/api/fightclub").json["leaderboard"]
    assert lb[0]["champion"] and lb[0]["wins"] == 3 and lb[0]["kos"] == 3
    # results never touch money: no orders, tips or payouts created
    with app.app_context():
        from store.db import query
        assert query("SELECT COUNT(*) n FROM orders", one=True)["n"] == 0
    # a finished fight can't be re-scored, and the winner must have been in it
    assert _signed(client, "/dogeworld/internal/fight/result", {"fight_id": "c0", "winner_uid": b, "method": "points"}).json["status"] == "finished"
    _signed(client, "/dogeworld/internal/fight/start", {"fight_id": "c9", "a_uid": a, "b_uid": b, "ranked": True})
    assert _signed(client, "/dogeworld/internal/fight/result", {"fight_id": "c9", "winner_uid": 999, "method": "ko"}).status_code == 409


def test_void_fight_gives_fights_back(app, client):
    a, b = _uid(app, _login(client, 0xF8)), _uid(app, _login(app.test_client(), 0xF9))
    _grant(app, a, 1); _grant(app, b, 1)
    _signed(client, "/dogeworld/internal/fight/start", {"fight_id": "v1", "a_uid": a, "b_uid": b, "ranked": True})
    assert _credits(app, a) == 0
    _signed(client, "/dogeworld/internal/fight/result", {"fight_id": "v1", "winner_uid": None, "method": "void"})
    assert _credits(app, a) == 1 and _credits(app, b) == 1


def test_fightclub_api_and_ticket_carry_my_record(app, client):
    a = _login(client, 0xFA)
    _grant(app, _uid(app, a), 3)
    me = client.get("/dogeworld/api/fightclub").json["me"]
    assert me["credits"] == 3 and me["rating"] == 1000
    t = _api(client, "/dogeworld/api/ticket", {"zone": "genesis-plaza"}).json["ticket"]
    with app.app_context():
        from store import dogeworld
        assert dogeworld.verify_ticket(t)["fight"] == {"rating": 1000, "wins": 0, "losses": 0, "champion": False}
