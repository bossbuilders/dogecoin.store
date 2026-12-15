"""Shared wallets (2-of-3 multisig): created, proposed, signed and sent; every signature checked by the store."""
import json
import os

from conftest import csrf
from test_wallet import _open

FIX = json.load(open(os.path.join(os.path.dirname(__file__), "..", "fixtures", "treasury_2of3.json")))


def _post(client, path, body):
    return client.post(path, json=body, headers={"X-CSRF-Token": csrf(client)})


def test_shared_wallet_flow(app, client, monkeypatch):
    _open(app)
    import store.treasury as T
    monkeypatch.setattr(T, "now", lambda: FIX["ts"] + 5)
    f = FIX
    assert T.address_of(f["redeem"]) == f["address"] and f["address"][0] in "9A"
    # wrong signature or not a member: refused
    assert _post(client, "/wallet/api/treasuries", {**f["create"], "redeem": f["redeem"], "sig": f["propose"]["sig"]}).status_code == 400
    r = _post(client, "/wallet/api/treasuries", {**f["create"], "redeem": f["redeem"], "name": "Boss fund", "names": {f["pubs"][1]: "Ana"}}).json
    assert r["ok"] and r["m"] == 2 and r["n"] == 3 and r["address"] == f["address"]
    tid = r["id"]
    assert [t["id"] for t in client.get(f"/wallet/api/treasuries?pubs={f['pubs'][2]}").json["items"]] == [tid]
    # coins endpoint accepts the shared (P2SH) address
    app.config["FAKE_UTXOS"] = {f["address"]: []}
    assert client.get(f"/wallet/api/coins?address={f['address']}").status_code == 200
    # propose
    r = _post(client, f"/wallet/api/treasuries/{tid}/propose", {**f["propose"], "unsigned": f["unsigned"], "fee_koinu": f["fee"], "memo": "Server bill"}).json
    assert r["ok"], r
    p = r["proposals"][0]
    assert p["out_koinu"] == 10 * 100_000_000 and p["status"] == "open"
    # signatures: a bad one is refused, good ones stored
    bad = [f["s0"][0][:-6] + "000001"]
    assert _post(client, f"/wallet/api/treasuries/{tid}/sign", {"proposal": p["id"], "pub": f["pubs"][0], "sigs": bad}).status_code == 400
    assert _post(client, f"/wallet/api/treasuries/{tid}/sign", {"proposal": p["id"], "pub": f["pubs"][2], "sigs": f["s0"]}).status_code == 400   # s0 isn't key 2's
    for pub, s in ((f["pubs"][0], f["s0"]), (f["pubs"][1], f["s1"])):
        assert _post(client, f"/wallet/api/treasuries/{tid}/sign", {"proposal": p["id"], "pub": pub, "sigs": s}).json["ok"]
    # send: must be exactly the proposal
    assert _post(client, f"/wallet/api/treasuries/{tid}/send", {"proposal": p["id"], "hex": f["unsigned"][:-2] + "01"}).status_code == 400
    r = _post(client, f"/wallet/api/treasuries/{tid}/send", {"proposal": p["id"], "hex": f["final"]}).json
    assert r["ok"] and r["proposals"][0]["status"] == "sent"
    assert app.config["FAKE_BROADCASTS"][-1] == f["final"]


def test_final_multisig_spend_checks_out_independently():
    """Python re-check of the finished spend: OP_0 <sig><sig> <redeem>, each sig valid for its key, in key order."""
    from store.doginals import ecdsa_verify, sighash_all
    from store.wallet import parse_tx
    tx = parse_tx(bytes.fromhex(FIX["final"]))
    redeem = bytes.fromhex(FIX["redeem"])
    s = tx["vin"][0]["script"]
    assert s[0] == 0
    o, pushes = 1, []
    while o < len(s):
        n = s[o]; o += 1
        if n == 0x4C:
            n = s[o]; o += 1
        pushes.append(s[o:o + n]); o += n
    assert pushes[-1] == redeem and len(pushes) == 3
    h = sighash_all(parse_tx(bytes.fromhex(FIX["unsigned"])), 0, redeem)
    order = [p for p in sorted(FIX["pubs"]) if p in FIX["pubs"][:2]]          # signers, in the script's key order
    for sig, pub in zip(pushes[:2], order):
        assert sig[-1] == 1 and ecdsa_verify(bytes.fromhex(pub), h, sig[:-1])
