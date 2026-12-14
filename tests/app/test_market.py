"""Doginals marketplace: listings signed in ÐWallet are checked by the server, and purchases must pay seller and fee.
The fixture listing was signed by ÐWallet's own code (tests/js) with a fixed test key."""
import json

from conftest import csrf
from test_wallet import _open, _tx, KOINU

L = json.loads('''{"seller":"DDCyH9UkeJ6Kv8Jgz3eNhqZeud196bkGTL","script_sig":"483045022100e10f42fd42e52608a55fe89ef8c52d759f1497e5efc066cc586dc01b7618278f022070d8541f18a4f348db86e76574d61792c38e2f9fab2988097ddde1ffdaf9feaf83210284bf7562262bbd6940085748f3be6afa52ae317155181ece31b66351ccffa4b0","message_sig":"H+OSLrPG85xhRzLGpem40Nw+vaapTvOG+GLFyt23tyHES4f8LAikY54q8hTlrppARHdWHnMYzaYoGGtPnAb3LJY=","inscription":"ababababababababababababababababababababababababababababababababi0","outpoint":"abababababababababababababababababababababababababababababababab:0","price_koinu":500000000,"ts":1797000000,"value_koinu":100000}''')
TXID = L["outpoint"][:64]


def _market(app, **kw):
    _open(app, market_enabled=1, **kw)
    app.config["FAKE_INSCRIPTIONS"] = {L["outpoint"]: [L["inscription"]]}
    app.config["FAKE_OUTPUT_ADDRESS"] = {L["outpoint"]: L["seller"]}
    app.config["FAKE_INSCRIPTION_META"] = {L["inscription"]: {"id": L["inscription"], "content_type": "image/png", "value": 100000}}


def _post(client, path, body):
    return client.post(path, json=body, headers={"X-CSRF-Token": csrf(client)})


def _list(app, client, monkeypatch, **over):
    import store.doginals as D
    monkeypatch.setattr(D, "now", lambda: L["ts"] + 5)
    return _post(client, "/wallet/api/listings", {**L, **over})


def test_listing_is_checked_and_published(app, client, monkeypatch):
    _market(app, market_fee_address="DDCyH9UkeJ6Kv8Jgz3eNhqZeud196bkGTL")
    r = _list(app, client, monkeypatch)
    assert r.status_code == 200, r.json
    lst = r.json["listing"]
    assert lst["price_koinu"] == 5 * KOINU and lst["fee_koinu"] == int(5 * KOINU * 0.025)
    assert client.get(f"/wallet/api/listing/{lst['id']}").json["listing"]["status"] == "active"
    page = client.get("/doginals/").data.decode()
    assert "dg-card" in page and f"#buy={lst['id']}" in page, page[-1500:]


def test_bad_listings_are_refused(app, client, monkeypatch):
    _market(app)
    tampered = L["script_sig"][:20] + ("0" if L["script_sig"][20] != "0" else "1") + L["script_sig"][21:]
    assert _list(app, client, monkeypatch, script_sig=tampered).status_code == 400
    r = _list(app, client, monkeypatch, price_koinu=L["price_koinu"] + 1)        # message signature no longer matches
    assert r.status_code == 400 and "isn't signed" in r.json["error"]
    app.config["FAKE_INSCRIPTIONS"] = {L["outpoint"]: []}
    r = _list(app, client, monkeypatch)
    assert r.status_code == 400 and "isn't on that coin" in r.json["error"]
    app.config["FAKE_INSCRIPTIONS"] = {L["outpoint"]: [L["inscription"]]}
    app.config["FAKE_SPENT"] = {L["outpoint"]}
    assert "isn't on that coin" in _list(app, client, monkeypatch).json["error"]


def test_marketplace_closed_until_opened(app, client, monkeypatch):
    _open(app)
    assert _list(app, client, monkeypatch).status_code == 403
    assert client.get("/doginals/").status_code == 404


def _purchase(seller_value, fee=None, vin1=True):
    """A purchase-shaped transaction spending the listed coin at input 1."""
    import store.wallet as Wm
    from store.doge import _b58decode
    outs = [("ME", 0)]
    b = (1).to_bytes(4, "little") + b"\x02"
    b += bytes(32) + (0).to_bytes(4, "little") + b"\x00" + b"\xff\xff\xff\xff"
    ss = bytes.fromhex(L["script_sig"])
    b += (bytes.fromhex(TXID)[::-1] if vin1 else bytes(32)) + (0).to_bytes(4, "little") + bytes([len(ss)]) + ss + b"\xff\xff\xff\xff"
    def p2pkh(a): return b"\x76\xa9\x14" + _b58decode(a)[1:21] + b"\x88\xac"
    from test_wallet import VAULT, ME
    vo = [(VAULT, 1100000), (L["seller"], seller_value)] + ([(fee[0], fee[1])] if fee else [])
    b += bytes([len(vo)])
    for a, v in vo:
        s = p2pkh(a); b += v.to_bytes(8, "little") + bytes([len(s)]) + s
    return (b + (0).to_bytes(4, "little")).hex()


def test_purchase_must_pay_seller_and_fee(app, client, monkeypatch):
    from test_wallet import ME, VAULT
    fee_addr = "DDCyH9UkeJ6Kv8Jgz3eNhqZeud196bkGTL"
    _market(app, market_fee_address=fee_addr)
    pid = _list(app, client, monkeypatch).json["id"]
    fee = int(5 * KOINU * 0.025)
    send = lambda h: _post(client, "/wallet/api/send", {"hex": h, "own": [ME, VAULT]})
    assert "pay the seller" in send(_purchase(4 * KOINU, (fee_addr, fee))).json["error"]
    assert "fee" in send(_purchase(5 * KOINU)).json["error"]
    r = send(_purchase(5 * KOINU, (fee_addr, fee)))
    assert r.status_code == 200, r.json
    assert client.get(f"/wallet/api/listing/{pid}").json["listing"]["status"] == "sold"


def test_doginals_on_an_address(app, client):
    from test_wallet import ME
    _market(app)
    app.config["FAKE_UTXOS"] = {ME: [{"txid": TXID, "vout": 0, "koinu": 100000, "confirmations": 9},
                                     {"txid": "c" * 64, "vout": 1, "koinu": 5 * KOINU, "confirmations": 9}]}
    app.config["FAKE_INSCRIPTIONS"][f"{'c' * 64}:1"] = []
    j = client.get(f"/wallet/api/doginals?address={ME}").json
    assert [d["id"] for d in j["doginals"]] == [L["inscription"]] and j["doginals"][0]["content_type"] == "image/png"


def test_content_is_sandboxed(app, client):
    _market(app)
    app.config["FAKE_CONTENT"] = {L["inscription"]: ("image/svg+xml", b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>")}
    r = client.get(f"/doginals/content/{L['inscription']}")
    assert r.status_code == 200 and "sandbox" in r.headers["Content-Security-Policy"] and r.headers["X-Content-Type-Options"] == "nosniff"
    assert client.get("/doginals/content/nope").status_code == 404
