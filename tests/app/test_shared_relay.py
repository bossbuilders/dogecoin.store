"""OG Wallet's way in: the same shared wallets through /network/api/v1/shared/, no browser session, closed by default."""
from shared_signer import Key
from test_shared_wallets import T0, invite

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
    assert [x["id"] for x in client.get(f"{R}/treasuries?pubs={a.pub}").json["items"]] == [tid]
    app.config["FAKE_UTXOS"] = {r["address"]: [{"txid": "ab" * 32, "vout": 0, "koinu": 10**8, "confirmations": 3}]}
    app.config["FAKE_INSCRIBED"] = {f"{'ab' * 32}:0": False}
    coins = client.get(f"{R}/coins?address={r['address']}").json["coins"]
    assert coins[0]["inscriptions"] is False and coins[0]["dunes"] is False
    assert client.post(f"{R}/invites/{iid}/finish", json={**f, "sig": a.action({"x": 1}, T0)["sig"]}).status_code == 400
    assert client.get(f"{R}/nothing").status_code == 404
