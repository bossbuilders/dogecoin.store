"""Trade rooms: offers, agreeing and the signed swap. Signatures and the transaction were made by ÐWallet's own code."""
import json

from conftest import csrf
from test_wallet import _open

T = json.loads('''{"a":"DQmjvCRvMHfUsSQD3qktznGqctVdicuihP","b":"DSpmuaxBeA3pAFizV7G4aBukDXsvd3uEoK","ts":1797000000,"room":"ROOM12345678","aOffer":{"doginals":[{"id":"1111111111111111111111111111111111111111111111111111111111111111i0","txid":"1111111111111111111111111111111111111111111111111111111111111111","vout":0,"koinu":100000,"address":"DQpxKVqDvPXLLYsyLHRBt6WSnu3F2kfXT7","content_type":"image/png"}],"funding":[{"txid":"1212121212121212121212121212121212121212121212121212121212121212","vout":1,"koinu":200000000,"address":"DQmjvCRvMHfUsSQD3qktznGqctVdicuihP"}],"doge_koinu":0,"vault":"DQpxKVqDvPXLLYsyLHRBt6WSnu3F2kfXT7","change":"DQmjvCRvMHfUsSQD3qktznGqctVdicuihP"},"bOffer":{"doginals":[],"funding":[{"txid":"2121212121212121212121212121212121212121212121212121212121212121","vout":0,"koinu":5000000000,"address":"DSpmuaxBeA3pAFizV7G4aBukDXsvd3uEoK"}],"doge_koinu":2500000000,"vault":"D9NKGnu1FBnNHQbkrPgHmBpHC6UTFLAbuR","change":"DSpmuaxBeA3pAFizV7G4aBukDXsvd3uEoK"},"ah":"8847beb9ab2b621b438f2a7cd0e1c3939e19e55eabc7f5fc23c5b8e0ccbde9cf","bh":"a9906b6bf84c580dc0b13c2cdc7e30eb0a1d5d36fc8e9cb6d50786ddb287e887","same":true,"open":"IG88k1/U6UnZTa01EIEHkMBC8xfVaoGQ8Zy1Z4iPeVL0dlriUZbosHkmH/ReRrqdt/+EgkzMwQuJ9iLq7HyuPnk=","offerA":"IIhl/lRXWWrS2HhmXmFOHwZxXGHemB6UQZEKbl8XcEQ3NkpfzhmiKDcgF6vbv0xdPffuS6UICTeDAmQ/7uQ+f5Y=","offerB":"HyQUrYOW4qvHnu6hvwWPAvd1Dm/UR+f+X8/Wg1WhBhFiUnDNa07kT+Rn0LwiCsZWwWcptMUHIUlDzKDHPxEF7QE=","agreeA":"IL4VGqglCvGn2sdQf+nuWpHcp86J/2z0Oa8/hfzc+gPOAo7Yrm90pl9saQqVuUapbQEmok0d1SRTcfbeGNwiuIc=","agreeB":"H59apUn8Uf0ul/uKmPVdG0ta8gwbGtLyjGzIyFkKuRBkKR8jrVVtjIsSJDmMmNkYwOLUbie7/Tkc91k0fQqHprY=","half":"01000000031111111111111111111111111111111111111111111111111111111111111111000000006b483045022100951803946db01eaf1927023229596123111fbf17a00eb42f4839f9624ba789ff022011676214dab9467df4188dc54ae974944030307f8a366a85858469b4db5ffd0e012103adca63413798668311a1e8a524b4969cf206cec957920eb1196e9092bbfaed0dffffffff1212121212121212121212121212121212121212121212121212121212121212010000006b483045022100bd9b9d76a9caecacab108bc7ff93a1a4057f904665fc942a5b468939b3344f1b02206250dfc7d0a2d65bfebc2325e572fe232fee11833e1c44da1216509003f968c201210261ca0d0545edc1ebaab2da2e884bc559171869b9d1e8b58b23b4d7f8e59f9032ffffffff21212121212121212121212121212121212121212121212121212121212121210000000000ffffffff04a0860100000000001976a9142e608a368f1e6fe63020fb50ea12bec0ea38181888ac00f90295000000001976a914d75890fa7245dcbbb8dd5f816f266e2f12b39fbb88aca841e70b000000001976a914d75890fa7245dcbbb8dd5f816f266e2f12b39fbb88aca878fe94000000001976a914eddbb9fb072abd539d36829cb11211a85e25479e88ac00000000","full":"01000000031111111111111111111111111111111111111111111111111111111111111111000000006b483045022100951803946db01eaf1927023229596123111fbf17a00eb42f4839f9624ba789ff022011676214dab9467df4188dc54ae974944030307f8a366a85858469b4db5ffd0e012103adca63413798668311a1e8a524b4969cf206cec957920eb1196e9092bbfaed0dffffffff1212121212121212121212121212121212121212121212121212121212121212010000006b483045022100bd9b9d76a9caecacab108bc7ff93a1a4057f904665fc942a5b468939b3344f1b02206250dfc7d0a2d65bfebc2325e572fe232fee11833e1c44da1216509003f968c201210261ca0d0545edc1ebaab2da2e884bc559171869b9d1e8b58b23b4d7f8e59f9032ffffffff2121212121212121212121212121212121212121212121212121212121212121000000006a47304402204e0ff41b46544cc63dc319e511a9d1efefa6aaa044e53dcf91d71c953a3d2690022005700cdda210769ec204ac7511d547fa40101fee1a4f06c48e074c4a88b3047a0121021f8a566c205633d029094747d2e18f44e05993dda7a5f88f496078205f656e59ffffffff04a0860100000000001976a9142e608a368f1e6fe63020fb50ea12bec0ea38181888ac00f90295000000001976a914d75890fa7245dcbbb8dd5f816f266e2f12b39fbb88aca841e70b000000001976a914d75890fa7245dcbbb8dd5f816f266e2f12b39fbb88aca878fe94000000001976a914eddbb9fb072abd539d36829cb11211a85e25479e88ac00000000","signA":"H5gUJNGnKhmctBd+32S7jylXS83XOcsAfB2L7SgMRZXILjx5Skvtx/Z9bNd2x2ATLOucHB6YkUl5UkjfBQNI8N4="}''')


def _post(client, path, body):
    return client.post(path, json=body, headers={"X-CSRF-Token": csrf(client)})


def _room(app, client, monkeypatch):
    import store.trades as TR
    _open(app, market_enabled=1)
    monkeypatch.setattr(TR, "now", lambda: T["ts"] + 5)
    monkeypatch.setattr(TR.secrets, "token_urlsafe", lambda n: T["room"])
    app.config["FAKE_INSCRIPTIONS"] = {f"{'11' * 32}:0": [T["aOffer"]["doginals"][0]["id"]]}
    app.config["FAKE_UTXOS"] = {}
    for c in T["aOffer"]["doginals"] + T["aOffer"]["funding"] + T["bOffer"]["funding"]:
        app.config["FAKE_UTXOS"].setdefault(c["address"], []).append({"txid": c["txid"], "vout": c["vout"], "koinu": c["koinu"], "confirmations": 9})
    r = _post(client, "/wallet/api/trades", {"a": T["a"], "b": T["b"], "ts": T["ts"], "sig": T["open"]})
    assert r.status_code == 200 and r.json["id"] == T["room"], r.json
    return f"/wallet/api/trades/{T['room']}"


def test_hashes_match_the_wallet():
    from store.trades import offer_hash
    assert offer_hash(T["aOffer"]) == T["ah"] and offer_hash(T["bOffer"]) == T["bh"] and T["same"]


def test_full_trade(app, client, monkeypatch):
    url = _room(app, client, monkeypatch)
    assert _post(client, url + "/offer", {"address": T["a"], "offer": T["aOffer"], "ts": T["ts"], "sig": T["offerA"]}).status_code == 200
    # agreeing before the other side has an offer fails
    assert _post(client, url + "/agree", {"address": T["a"], "a_hash": T["ah"], "b_hash": T["bh"], "ts": T["ts"], "sig": T["agreeA"]}).status_code == 400
    assert _post(client, url + "/offer", {"address": T["b"], "offer": T["bOffer"], "ts": T["ts"], "sig": T["offerB"]}).status_code == 200
    # signing before both agree fails
    assert _post(client, url + "/signed", {"address": T["a"], "tx_hex": T["half"], "ts": T["ts"], "sig": T["signA"]}).status_code == 400
    for who, s in (("a", "agreeA"), ("b", "agreeB")):
        r = _post(client, url + "/agree", {"address": T[who], "a_hash": T["ah"], "b_hash": T["bh"], "ts": T["ts"], "sig": T[s]})
        assert r.status_code == 200, r.json
    r = _post(client, url + "/signed", {"address": T["a"], "tx_hex": T["half"], "ts": T["ts"], "sig": T["signA"]})
    assert r.status_code == 200, r.json
    room = client.get(url).json["room"]
    assert room["tx_hex"] == T["half"] and room["a_locked"] and room["b_locked"]
    import store.trades as TR
    with app.app_context():
        r = TR.match_completion(T["full"])
        assert r and r["public_id"] == T["room"]


def test_strangers_and_forgeries_are_refused(app, client, monkeypatch):
    url = _room(app, client, monkeypatch)
    # b's signature can't post a's offer
    assert _post(client, url + "/offer", {"address": T["a"], "offer": T["aOffer"], "ts": T["ts"], "sig": T["offerB"]}).status_code == 400
    # a changed offer no longer matches its signature
    changed = {**T["aOffer"], "doge_koinu": 1}
    assert _post(client, url + "/offer", {"address": T["a"], "offer": changed, "ts": T["ts"], "sig": T["offerA"]}).status_code == 400
    # a Doginal that isn't on the coin is refused
    app.config["FAKE_INSCRIPTIONS"] = {f"{'11' * 32}:0": []}
    r = _post(client, url + "/offer", {"address": T["a"], "offer": T["aOffer"], "ts": T["ts"], "sig": T["offerA"]})
    assert r.status_code == 400 and "isn't on that coin" in r.json["error"]
