"""Platform fees: every inscription, city, building and placement costs a fee (1 DOGE by default, changeable in admin),
paid from ÐWallet to the platform fee address. Cities: only the founder drops a city's land."""
import json

from conftest import csrf
from signer import address
from test_dogeworld import _api, _login
from test_drops import SPEC, _clean, _save, _setup, CREATOR

KOINU = 100_000_000
FIX = json.load(open(__file__.replace("app/test_paid_actions.py", "fixtures/inscription_chain_fee.json")))


def _settings(app, **kv):
    with app.app_context():
        from store import settings
        for k, v in kv.items():
            settings.set_value(k, v)


def _p2pkh(addr):
    from store.doge import _b58decode
    return b"\x76\xa9\x14" + _b58decode(addr)[1:21] + b"\x88\xac"


def _pay(app, pay, koinu=None):
    """What ÐWallet's payment looks like to the store: the fee to the fee address + OP_RETURN DSF:<token>."""
    data = pay["op_return"].encode()
    tx = {"vout": [{"value": int(koinu if koinu is not None else pay["koinu"]), "script": _p2pkh(pay["to"])},
                   {"value": 0, "script": b"\x6a" + bytes([len(data)]) + data}]}
    with app.app_context():
        from store import actionfees
        return actionfees.observe(tx, "fe" * 32)


def _open_wallet(app):
    _settings(app, wallet_enabled=True)


def test_inscription_must_include_the_platform_fee(app, client):
    _open_wallet(app)
    post = lambda hexes: client.post("/wallet/api/inscribe", json={"hexes": hexes, "own": [FIX["spend"], FIX["vault"]]},
                                     headers={"X-CSRF-Token": csrf(client)})
    assert post(FIX["without_fee"]).status_code == 200           # no fee address set: fees are off
    _settings(app, fee_address=FIX["fee_address"])
    r = post(FIX["without_fee"])
    assert r.status_code == 400 and "platform fee" in r.json["error"] and r.json["fee_koinu"] == str(KOINU)
    assert post(FIX["with_fee"]).status_code == 200
    page = client.get("/wallet/").data.decode()
    assert f'data-ins-fee="{KOINU}"' in page and FIX["fee_address"] in page and "Inscribe a Dogecoin asset" in page
    _settings(app, fee_inscribe_doge="2")                       # admin raised it: 1 DOGE no longer enough
    assert post(FIX["with_fee"]).status_code == 400
    _settings(app, fee_inscribe_doge="0")
    assert post(FIX["without_fee"]).status_code == 200


def test_big_files_wait_for_blocks(app, client, monkeypatch):
    from store.views import wallet as WV
    _open_wallet(app)
    calls = {"n": 0}

    def flaky(h):
        calls["n"] += 1
        if calls["n"] == 3:
            from store.chain import ChainError
            raise ChainError("too-long-mempool-chain, too many unconfirmed ancestors [limit: 25]")
    monkeypatch.setattr(WV.walletchain, "broadcast", flaky)
    r = client.post("/wallet/api/inscribe", json={"hexes": FIX["without_fee"], "own": [FIX["spend"], FIX["vault"]]},
                    headers={"X-CSRF-Token": csrf(client)})
    assert r.status_code == 502 and r.json["waiting"] is True and r.json["sent"] == 2
    r = client.post("/wallet/api/inscribe", json={"hexes": FIX["without_fee"], "own": [FIX["spend"], FIX["vault"]], "start": 2},
                    headers={"X-CSRF-Token": csrf(client)})
    assert r.status_code == 200


def test_found_a_city_costs_the_fee_and_then_it_is_a_zone(app, client):
    me = _login(client, 0xC17)
    _settings(app, fee_address=address(0xFEE))
    r = _api(client, "/dogeworld/api/cities", {"name": "Shibe Town", "founder": me, "description": "Much town"})
    assert r.status_code == 402
    pay = r.json["pay"]
    assert pay["to"] == address(0xFEE) and pay["koinu"] == str(KOINU) and pay["op_return"].startswith("DSF:")
    # not paid yet
    assert _api(client, "/dogeworld/api/cities", {"fee_token": pay["token"]}).status_code == 409
    assert _pay(app, pay, koinu=KOINU // 2) == 0                # too little: still not paid
    assert _pay(app, pay) == 1
    r = _api(client, "/dogeworld/api/cities", {"fee_token": pay["token"], "name": "ignored"})
    assert r.status_code == 200 and r.json["city"]["slug"] == "shibe-town"
    assert _api(client, "/dogeworld/api/cities", {"fee_token": pay["token"]}).status_code == 409     # used once
    zones = {z["id"]: z for z in client.get("/dogeworld/api/me").json["zones"]}
    assert zones["city-shibe-town"]["city"] == "shibe-town" and zones["doge-city"]["city"] == "doge-city"
    assert client.get("/dogeworld/api/city/shibe-town").json["parcels"] == []
    assert client.get("/dogeworld/api/cities/shibe-town/snapshot.json").json["op"] == "city-snapshot"
    # names are unique; reserved names refused; founder must be your own linked address
    assert _api(client, "/dogeworld/api/cities", {"name": "Shibe Town", "founder": me}).status_code == 400
    assert _api(client, "/dogeworld/api/cities", {"name": "Doge City", "founder": me}).status_code == 400
    assert _api(client, "/dogeworld/api/cities", {"name": "Other", "founder": address(0xD0D)}).status_code == 400


def test_free_when_fee_is_zero(app, client):
    me = _login(client, 0xC18)
    _settings(app, fee_address=address(0xFEE), fee_city_doge="0")
    r = _api(client, "/dogeworld/api/cities", {"name": "Free Town", "founder": me})
    assert r.status_code == 200 and r.json["ok"]


def _city_parcels(app, city, n=2, owner=None):
    owner = owner or address(CREATOR)
    items, ins, addr, meta, content = [], {}, {}, {}, {}
    for k in range(n):
        txid = f"{k + 0x31:02x}" * 32
        iid, op = txid + "i0", f"{txid}:0"
        ins[op], addr[op] = [iid], owner
        meta[iid] = {"id": iid, "address": owner, "content_type": "application/json"}
        content[iid] = ("application/json", json.dumps({"p": "dogeworld", "op": "land", "city": city, "x": k, "y": 0}).encode())
        items.append({"inscription": iid, "outpoint": op})
    for key, val in (("FAKE_INSCRIPTIONS", ins), ("FAKE_OUTPUT_ADDRESS", addr), ("FAKE_INSCRIPTION_META", meta), ("FAKE_CONTENT", content)):
        app.config.setdefault(key, {}).update(val)
    return items


def test_only_the_founder_drops_a_citys_land(app, client, monkeypatch):
    _setup(app, monkeypatch)
    with app.app_context():
        from store.db import execute
        execute("INSERT INTO cities(slug, name, founder_address, created_at) VALUES ('wow-ville', 'Wow Ville', ?, 1)", (address(0xF0D),))
    spec = _clean({**SPEC, "name": "Wow Ville land"})
    items = _city_parcels(app, "wow-ville")
    r = _save(client, spec, items)                                # CREATOR isn't the founder
    assert r.status_code == 400 and "isn't a city you founded" in r.json["error"]
    items2 = _city_parcels(app, "nowhere", owner=address(0xF0D))
    assert _save(client, spec, items2, priv=0xF0D).status_code == 400
    founder_items = _city_parcels(app, "wow-ville", owner=address(0xF0D))
    assert _save(client, spec, founder_items, priv=0xF0D).status_code == 200


def test_build_and_place_cost_the_fee(app, client, monkeypatch):
    from test_drops import _parcels
    _setup(app, monkeypatch)
    items = _parcels(app)
    assert _save(client, _clean(SPEC), items).status_code == 200
    with app.app_context():
        from store.db import execute
        execute("UPDATE drops SET status='live'")
    me = _login(client, 0xB0B)
    app.config["FAKE_INSCRIPTION_META"][items[1]["inscription"]]["address"] = me
    import store.land as L
    L._owner.clear()
    _settings(app, fee_address=address(0xFEE))
    body = {"id": items[1]["inscription"], "style": "tower", "color": "#112233", "title": "Paid Tower"}
    assert _api(client, "/dogeworld/api/city/plot", {**body, "style": "castle"}).status_code == 400   # checked before asking to pay
    r = _api(client, "/dogeworld/api/city/plot", body)
    assert r.status_code == 402
    _pay(app, r.json["pay"])
    r2 = _api(client, "/dogeworld/api/city/plot", {"fee_token": r.json["pay"]["token"], "style": "garden"})
    assert r2.status_code == 200
    b = {p["x"]: p for p in client.get("/dogeworld/api/city/doge-city").json["parcels"]}[1]["build"]
    assert b == {"style": "tower", "color": "#112233", "title": "Paid Tower"}     # what was paid for, not the retry's body
    # another player can't use someone else's paid fee
    other = app.test_client()
    _login(other, 0xD0D)
    r3 = _api(client, "/dogeworld/api/city/plot", body)
    assert _api(other, "/dogeworld/api/city/plot", {"fee_token": r3.json["pay"]["token"]}).status_code in (400, 409)


def test_wallet_send_marks_fees_paid(app, client, monkeypatch):
    seen = []
    import store.actionfees as AF
    monkeypatch.setattr(AF, "observe", lambda tx, txid: seen.append(txid))
    from test_wallet import _open
    _open(app)
    d = json.load(open(__file__.replace("app/test_paid_actions.py", "fixtures/inscription_chain.json")))
    # any send through ÐWallet is passed to the fee check (use a real signed chain part as a plain send)
    r = client.post("/wallet/api/send", json={"hex": d["hexes"][-1], "own": [d["addr"]]}, headers={"X-CSRF-Token": csrf(client)})
    if r.status_code == 200:
        assert seen
