"""Approved Doginal collections: admins approve them, players link ÐWallet addresses by signing, and holders wear them."""
from conftest import post
from signer import address, sign
from test_dogeworld import _api, _login

IID = "77" * 32 + "i0"
OTHER = "78" * 32 + "i0"
VAULT_PRIV = 0xC011EC7


def test_admin_approves_link_and_wear(app, client):
    a = _login(client, 0x6A8)
    with app.app_context():
        from store.db import execute
        execute("UPDATE users SET role='admin' WHERE wallet_address=?", (a,))
    assert b"Doginal collections" in client.get("/admin/doginal-collections").data
    post(client, "/admin/doginal-collections", {"slug": "dogexecs", "name": "Dogexecutives", "description": "",
         "recipe": '{"fur": "#c98a3a", "suit": "#111111", "badge": true, "evil": "<x>"}', "ids": f"{IID} Exec #1", "active": "1"})
    vault = address(VAULT_PRIV)
    app.config["FAKE_UTXOS"] = {vault: [{"txid": "77" * 32, "vout": 0, "koinu": 100000}, {"txid": "78" * 32, "vout": 0, "koinu": 100000}]}
    app.config["FAKE_INSCRIPTIONS"] = {f"{'77' * 32}:0": [IID], f"{'78' * 32}:0": [OTHER]}

    c = client.get("/dogeworld/api/collectibles").json
    assert c["items"] == [] and c["linked"] == [a]
    # a wrong signature links nothing
    r = _api(client, "/dogeworld/api/collectibles/link", {"items": [{"address": vault, "signature": sign(VAULT_PRIV, "nope")}]})
    assert r.status_code == 400
    c = client.get("/dogeworld/api/collectibles").json
    r = _api(client, "/dogeworld/api/collectibles/link", {"items": [{"address": vault, "signature": sign(VAULT_PRIV, c["link_message"])}]})
    assert r.status_code == 200, r.json
    c = client.get("/dogeworld/api/collectibles").json
    assert [i["id"] for i in c["items"]] == [IID] and c["items"][0]["name"] == "Exec #1"       # OTHER isn't approved

    assert _api(client, "/dogeworld/api/collectibles/equip", {"id": OTHER}).status_code == 400
    r = _api(client, "/dogeworld/api/collectibles/equip", {"id": IID})
    assert r.status_code == 200, r.json
    spec = r.json["player"]["look"]["collectible"]["spec"]
    assert spec["fur"] == "#c98a3a" and spec["badge"] is True and "evil" not in spec and spec["image"].endswith(IID)
    assert client.get("/dogeworld/api/me").json["player"]["look"]["collectible"]["key"] == IID

    # sold it: no longer worn
    app.config["FAKE_UTXOS"] = {vault: []}
    with app.app_context():
        from store import collections
        collections._owned_cache.clear()
    assert "collectible" not in client.get("/dogeworld/api/me").json["player"]["look"]
