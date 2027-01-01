"""OG Wallet's way in: the same shared wallets through /network/api/v1/shared/, no browser session, closed by default."""
from shared_signer import Key
from test_shared_wallets import T0, invite, listing

R = "/network/api/v1/shared"


def test_relay(app, client, monkeypatch):
    import store.treasury as T
    monkeypatch.setattr(T, "now", lambda: T0 + 5)
    a, b = Key(41), Key(42)
    body = invite(client, a, m=2, n=2, name="Ðoge Café")
    assert client.post(f"{R}/invites", json=body).status_code == 404           # closed until switched on
    with app.app_context():
        from store import settings
        settings.set_value("shared_relay_enabled", "1")
    r = client.post(f"{R}/invites", json=body).json                           # no CSRF token: signed by the key instead
    assert r["ok"] and r["members"][0]["pub"] == a.pub
    iid = r["id"]
    j = {"pub": b.pub, "name": "Bo", **b.action({"action": "treasury.join", "invite": iid, "pub": b.pub}, T0)}
    r = client.post(f"{R}/invites/{iid}/join", json=j).json
    assert r["address"]
    f = {"pub": b.pub, **b.action({"action": "treasury.finish", "invite": iid, "address": r["address"]}, T0)}
    tid = client.post(f"{R}/invites/{iid}/finish", json=f).json["treasury"]
    got = client.get(f"{R}/treasuries/{tid}").json
    assert got["name"] == "Ðoge Café" and got["address"] == r["address"]
    assert [x["id"] for x in client.post(f"{R}/treasuries/mine", json=listing(a)).json["items"]] == [tid]
    assert client.get(f"{R}/treasuries?pubs={a.pub}").status_code == 410 and client.get(f"{R}/waiting?pubs={a.pub}").status_code == 410
    assert client.post(f"{R}/treasuries/mine", json={**listing(b), "pub": a.pub}).status_code == 400
    assert client.post(f"{R}/waiting", json={"pub": a.pub}).status_code == 400
    app.config["FAKE_UTXOS"] = {r["address"]: [{"txid": "ab" * 32, "vout": 0, "koinu": 10**8, "confirmations": 3}]}
    app.config["FAKE_INSCRIBED"] = {f"{'ab' * 32}:0": False}
    coins = client.get(f"{R}/coins?address={r['address']}").json["coins"]
    assert coins[0]["inscriptions"] is False and coins[0]["dunes"] is False
    assert client.post(f"{R}/invites/{iid}/finish", json={**f, "sig": a.action({"x": 1}, T0)["sig"]}).status_code == 400
    assert client.get(f"{R}/nothing").status_code == 404


def test_an_older_dao_treasury_comes_in_as_it_is(app, client, monkeypatch):
    import store.treasury as T
    monkeypatch.setattr(T, "now", lambda: T0 + 5)
    with app.app_context():
        from store import settings
        settings.set_value("shared_relay_enabled", "1")
    a, b, c = Key(51), Key(52), Key(53)
    keys = sorted([a.pub, b.pub, c.pub], reverse=True)                      # an older OG Wallet didn't sort
    redeem = (bytes([0x52]) + b"".join(bytes([33]) + bytes.fromhex(k) for k in keys) + bytes([0x53, 0xAE])).hex()
    body = {"redeem": redeem, "pub": b.pub, "name": "Boss DAO", "purpose": "dao", **b.action({"action": "treasury.create", "redeem": redeem}, T0)}
    assert client.post(f"{R}/treasuries", json={**body, "pub": Key(54).pub}).status_code == 400   # not a member
    t = client.post(f"{R}/treasuries", json=body).json
    assert t["ok"] and t["legacy"] is True and t["purpose"] == "dao" and t["address"] == T.address_of(redeem)


def test_relay_paytags(app, client, monkeypatch):
    from test_paytags_and_plans import claim_msg
    with app.app_context():
        from store import settings
        settings.set_value("shared_relay_enabled", "1")
    a = Key(131)
    r = client.post(f"{R}/paytags/claim", json={"tag": "olga-farm", "address": a.address, "sig": a.sign(claim_msg("olga-farm", a.address))}).json
    assert r["ok"] and r["active"]
    assert client.get(f"{R}/paytags/olga-farm").json["address"] == a.address
    assert client.get(f"{R}/paytags?address={a.address}").json["items"][0]["tag"] == "olga-farm"
    assert client.get(f"{R}/paytags/nobody-here").status_code == 404
