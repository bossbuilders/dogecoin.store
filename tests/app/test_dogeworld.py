"""DogeWorld: wallet-only access, item delivery on confirmed payment, refunds, wardrobe rules, live tickets."""
import json

from conftest import csrf, first_variant, order_state, pay_to, post
from signer import sign
from test_store import _wallet_login


def _login(client, priv=0xD06E1):
    a, msg, nonce = _wallet_login(client, priv)
    r = post(client, "/account/wallet/verify", {"nonce": nonce, "signature": sign(priv, msg)})
    assert r.status_code == 302
    return a


def _api(client, url, body):
    return client.post(url, data=json.dumps(body), content_type="application/json",
                       headers={"X-CSRF-Token": csrf(client)})


def _publish(app, key, price_koinu=10_000_000_000):
    with app.app_context():
        from store.db import execute, query
        execute("UPDATE products SET status='active', price_minor=? WHERE dogeworld_item_key=?", (price_koinu, key))
        return query("SELECT slug FROM products WHERE dogeworld_item_key=?", (key,), one=True)["slug"]


def _buy(app, client, key):
    slug = _publish(app, key)
    post(client, "/bag/add", {"variant_id": first_variant(app, slug), "quantity": 1})
    return post(client, "/checkout", {"place": "1", "email": ""})


def _confirm(app, client, token):
    _, pr = order_state(app, token)
    pay_to(app, pr["address"], pr["amount_koinu"], conf=pr["required_confirmations"])
    r = post(client, f"/pay/{token}/check")
    assert r.json["order_status"] == "paid", r.json


def _owned(app, address):
    with app.app_context():
        from store import dogeworld
        from store.db import query
        u = query("SELECT id FROM users WHERE wallet_address=?", (address,), one=True)
        return dogeworld.owned_keys(u["id"])


def test_world_requires_wallet_sign_in(client):
    r = client.get("/dogeworld/")
    assert r.status_code == 200 and b"Sign in with OG Wallet" in r.data
    assert client.get("/dogeworld/api/me").status_code == 401
    assert _api(client, "/dogeworld/api/ticket", {"zone": "genesis-plaza"}).status_code == 401


def test_signed_in_player_gets_world_and_starter_items(client):
    _login(client)
    r = client.get("/dogeworld/")
    assert r.status_code == 200 and b'id="scene"' in r.data and b"dogeworld/main.js" in r.data
    me = client.get("/dogeworld/api/me").json
    assert {"shiba-classic", "exec-suit", "emote-wave", "emote-highfive"} <= set(me["owned"])
    assert "drip-cap" not in me["owned"]
    assert me["player"]["equipped"] == {"character": "shiba-classic", "top": "exec-suit"}


def test_drafts_are_not_for_sale(client):
    items = {i["key"]: i for i in client.get("/dogeworld/api/items").json["items"]}
    assert items["drip-cap"]["for_sale"] is False and items["drip-cap"]["product_url"] is None


def test_item_delivered_only_after_payment_confirms(app, client):
    a = _login(client)
    r = _buy(app, client, "drip-cap")
    assert r.status_code == 302, r.data[:1500]
    token = r.headers["Location"].rsplit("/", 1)[-1]
    assert "drip-cap" not in _owned(app, a)                      # unpaid: nothing yet
    _, pr = order_state(app, token)
    pay_to(app, pr["address"], pr["amount_koinu"], conf=0)       # seen, not confirmed
    post(client, f"/pay/{token}/check")
    assert "drip-cap" not in _owned(app, a)
    _confirm(app, client, token)
    assert "drip-cap" in _owned(app, a)
    eq = _api(client, "/dogeworld/api/profile", {"equipped": {"hat": "drip-cap"}}).json
    assert eq["ok"] and eq["equipped"]["hat"] == "drip-cap" and eq["look"]["hat"]["spec"]["model"] == "cap"


def test_refund_takes_item_back_and_unequips(app, client):
    a = _login(client, 0xD06E2)
    token = _buy(app, client, "gold-crown").headers["Location"].rsplit("/", 1)[-1]
    _confirm(app, client, token)
    _api(client, "/dogeworld/api/profile", {"equipped": {"hat": "gold-crown"}})
    with app.app_context():
        from store import orders
        from store.db import get_db, transaction
        o, _ = order_state(app, token)
        con = get_db()
        with transaction(con):
            orders.set_status(o["id"], "refund_requested", con=con)
            orders.set_status(o["id"], "refunded", con=con)
    assert "gold-crown" not in _owned(app, a)
    assert "hat" not in client.get("/dogeworld/api/me").json["player"]["equipped"]


def test_guest_cannot_buy_world_items(app, client):
    slug = _publish(app, "shades")
    post(client, "/bag/add", {"variant_id": first_variant(app, slug), "quantity": 1})
    r = post(client, "/checkout", {"place": "1", "email": "guest@example.com"})
    assert r.status_code == 200 and b"Sign in with your Dogecoin wallet" in r.data


def test_cannot_buy_twice_or_more_than_one(app, client):
    _login(client, 0xD06E3)
    token = _buy(app, client, "shades").headers["Location"].rsplit("/", 1)[-1]
    _confirm(app, client, token)
    r = _buy(app, client, "shades")
    assert r.status_code == 200 and b"already own" in r.data
    client.post("/bag/update", data={"_csrf": csrf(client), "remove": str(first_variant(app, "dw-shades"))})
    slug = _publish(app, "gold-chain")
    post(client, "/bag/add", {"variant_id": first_variant(app, slug), "quantity": 2})
    r = post(client, "/checkout", {"place": "1", "email": ""})
    assert r.status_code == 200 and b"one per player" in r.data


def test_cannot_equip_unowned_or_wrong_slot(client):
    _login(client, 0xD06E4)
    assert _api(client, "/dogeworld/api/profile", {"equipped": {"hat": "gold-crown"}}).status_code == 400
    assert _api(client, "/dogeworld/api/profile", {"equipped": {"wings": "x"}}).status_code == 400
    r = _api(client, "/dogeworld/api/profile", {"equipped": {"hat": "exec-suit"}}).json   # owned, but a top
    assert "hat" not in r["equipped"]
    assert _api(client, "/dogeworld/api/profile", {"display_name": "<script>"}).status_code == 400
    assert _api(client, "/dogeworld/api/profile", {"display_name": "Boss Doge"}).json["display_name"] == "Boss Doge"


def test_profile_needs_csrf(client):
    _login(client, 0xD06E5)
    r = client.post("/dogeworld/api/profile", data=json.dumps({"display_name": "Nope"}), content_type="application/json")
    assert r.status_code == 400


def test_ticket_is_signed_and_carries_server_look(app, client):
    _login(client, 0xD06E6)
    t = _api(client, "/dogeworld/api/ticket", {"zone": "genesis-plaza"}).json
    assert t["ok"]
    with app.app_context():
        from store import dogeworld
        body = dogeworld.verify_ticket(t["ticket"])
        assert body and body["zone"] == "genesis-plaza" and body["look"]["character"]["key"] == "shiba-classic"
        assert "wallet" not in json.dumps(body) and "uid" in body
        a, b = t["ticket"].split(".")
        assert dogeworld.verify_ticket(a + "." + b[:-2] + ("AA" if b[-2:] != "AA" else "BB")) is None
    assert _api(client, "/dogeworld/api/ticket", {"zone": "nowhere"}).status_code == 400


def test_physical_merch_can_carry_a_world_item(app, client):
    """A real ÐRIP hoodie linked to the in-world hoodie: shipping and the item both happen."""
    a = _login(client, 0xD06E7)
    with app.app_context():
        from store.db import execute
        execute("UPDATE products SET dogeworld_item_key='drip-hoodie' WHERE slug='d-cap'")
    post(client, "/bag/add", {"variant_id": first_variant(app, "d-cap"), "quantity": 1})
    r = post(client, "/checkout", {"place": "1", "email": "", "name": "Boss", "line1": "1 Rue", "city": "Montréal",
                                   "region": "QC", "postal_code": "H2X 1Y4", "country": "CA"})
    token = r.headers["Location"].rsplit("/", 1)[-1]
    _confirm(app, client, token)
    assert "drip-hoodie" in _owned(app, a)


def test_store_ticket_verifies_in_live_server(app, client):
    """Format lock between store/dogeworld.py and dogeworld/realtime/server.mjs."""
    import os
    import shutil
    import subprocess
    import pytest
    if not shutil.which("node"):
        pytest.skip("node not installed")
    _login(client, 0xD06E8)
    _api(client, "/dogeworld/api/profile", {"display_name": "Ðoge Ünïcode"})
    t = _api(client, "/dogeworld/api/ticket", {"zone": "genesis-plaza"}).json["ticket"]
    root = os.path.join(os.path.dirname(__file__), "..", "..")
    js = ("import {verifyTicket} from './dogeworld/realtime/server.mjs';"
          "const b = verifyTicket(process.argv[1], 'test-dogeworld-ticket-secret');"
          "process.stdout.write(JSON.stringify(b));")
    out = subprocess.run(["node", "--input-type=module", "-e", js, t], cwd=root, capture_output=True, text=True, timeout=30)
    body = json.loads(out.stdout or "null")
    assert body and body["name"] == "Ðoge Ünïcode" and body["zone"] == "genesis-plaza"


def test_world_waits_for_engine_install(app, client):
    _login(client, 0xD06E9)
    app.config["DOGEWORLD_SKIP_ENGINE_CHECK"] = False
    r = client.get("/dogeworld/")
    if r.status_code == 503:
        assert b"being set up" in r.data
    else:   # three.js already vendored on this machine
        assert b'id="scene"' in r.data
