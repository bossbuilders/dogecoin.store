"""DogeWorld on the real chain (beta): the starting record the admin writes once, the copy Ðnodes download, and ÐWallet's
questions to the nodes that run the world."""
import base64
import hashlib
import html
import json

from conftest import post
from test_fees import admin
from test_network import _clock, _node, _on, _sync

ISSUER = "DGingPxmC8CpXMiZGXun6feyHsPyBvmp2y"
FEE = "DH5yaieqoZN36fDVciNyRueRGvGLR3mr7L"
TIP = 5_600_000


def text(r):
    return html.unescape(r.get_data(as_text=True))


def form(**kw):
    d = {"action": "save", "issuer": ISSUER, "fee_address": FEE, "start_height": str(TIP + 60), "fee_default": "0.01", "fee_citizen_register": "1",
         "fee_ent_register": "", "fee_ent_wallet": "", "fee_exec_wallet": ""}
    d.update(kw)
    return d


def test_write_check_publish_and_never_change(app):
    app.config["FAKE_TIP"] = TIP
    c = admin(app)
    assert "Write the starting record" in c.get("/admin/world").get_data(as_text=True)
    assert c.get("/network/world/genesis.json").status_code == 404                 # nothing published yet
    for bad, why in ((form(issuer="nope"), "isn't a Dogecoin address"), (form(fee_address=ISSUER), "different address"),
                     (form(start_height=str(TIP + 5)), "between"), (form(fee_default=""), "need a default")):
        assert why in text(post(c, "/admin/world", bad, follow_redirects=True))
    assert "Saved" in text(post(c, "/admin/world", form(), follow_redirects=True))
    with app.app_context():
        from store import world
        rec = world.record()
        g = json.loads(rec["body"])
    assert (g["issuer"], g["fee_address"], g["start_height"], g["day_blocks"]) == (ISSUER, FEE, TIP + 60, 1440)
    assert g["fees"] == {"default": 1_000_000, "citizen.register": 100_000_000}
    assert g["geography"][0] == {"level": "world", "id": "dogeworld", "name": "DogeWorld"} and len(g["industries"]) >= 10
    assert rec["sha256"] == hashlib.sha256(world.canon(g).encode()).hexdigest()
    assert c.get("/network/world/genesis.json").status_code == 404                 # a draft isn't served
    assert "Tick the box" in text(post(c, "/admin/world", {"action": "publish"}, follow_redirects=True))
    assert "Published" in text(post(c, "/admin/world", {"action": "publish", "confirm": "yes"}, follow_redirects=True))
    r = c.get("/network/world/genesis.json")
    assert r.status_code == 200 and r.get_data(as_text=True) == rec["body"] and r.headers["X-Genesis-Sha256"] == rec["sha256"]
    # Published means fixed: no edits, no deleting.
    assert "can't change" in text(post(c, "/admin/world", form(fee_default="5"), follow_redirects=True))
    post(c, "/admin/world", {"action": "delete"})
    assert c.get("/network/world/genesis.json").get_data(as_text=True) == rec["body"]
    # Hidden and shown again: the same record.
    post(c, "/admin/world", {"action": "withdraw"})
    assert c.get("/network/world/genesis.json").status_code == 404
    post(c, "/admin/world", {"action": "publish", "confirm": "yes"})
    assert c.get("/network/world/genesis.json").get_data(as_text=True) == rec["body"]
    assert app.test_client().get("/admin/world").status_code in (302, 403)          # admins only


def test_too_late_to_publish(app):
    app.config["FAKE_TIP"] = TIP
    c = admin(app)
    post(c, "/admin/world", form(start_height=str(TIP + 40)))
    app.config["FAKE_TIP"] = TIP + 35                                               # time passed before publishing
    assert "Too late" in text(post(c, "/admin/world", {"action": "publish", "confirm": "yes"}, follow_redirects=True))
    assert c.get("/network/world/genesis.json").status_code == 404


def reply(d, status=200):
    return {"status": status, "ctype": "application/json", "body": base64.b64encode(json.dumps(d).encode()).decode()}


def test_wallet_asks_the_nodes_that_run_the_world(app, client, monkeypatch):
    app.config["FAKE_TIP"] = TIP
    _on(app)
    N, _ = _clock(monkeypatch)
    mac = _node(app, client, 0xB1, trusted=True)
    c1, c2 = _node(app, client, 0xB2), _node(app, client, 0xB3)
    at = {"height": TIP, "indexer": True, "index_height": TIP}
    _sync(app, client, {mac: at, c1: at, c2: at})
    answers, asked = {}, []

    def hub(ids, path, timeout_ms=4000):
        asked.append((sorted(ids), path))
        return {i: answers[i] for i in ids if answers.get(i) is not None}
    monkeypatch.setattr(N, "_hub_ask", hub)
    url = f"/network/api/v1/world/address/{ISSUER}"
    assert client.get(url).status_code == 404                                      # closed until the record is published
    c = admin(app)
    post(c, "/admin/world", form())
    post(c, "/admin/world", {"action": "publish", "confirm": "yes"})
    me = {"height": TIP + 70, "root": "ab" * 32, "address": ISSUER, "citizen": None, "nonce": 0, "executives": [], "enterprises": []}
    answers[mac] = reply(me)
    assert client.get(url).json == me and asked[-1] == ([mac], f"/world/v1/address/{ISSUER}")     # the trusted node alone
    answers[mac] = reply({"error": "the world is catching up with the chain"}, 503)
    answers[c1] = reply(me)
    assert client.get(url).status_code == 503                                      # one community node isn't enough
    answers[c2] = reply({**me, "nonce": 3})
    assert client.get(url).status_code == 503                                      # two that disagree aren't either
    answers[c2] = reply(me)
    assert client.get(url).json == me                                              # two that agree are
    answers[mac] = reply({"error": "bad key"}, 400)
    assert client.get(url).status_code == 400                                      # the trusted node's refusal is passed on
    s = {"service": "dworld", "height": TIP + 70, "feed_height": TIP + 70, "behind": 0, "root": "cd" * 32}
    answers[mac] = None
    answers[c1], answers[c2] = reply(s), reply({**s, "feed_height": TIP + 71, "behind": 1})
    assert client.get("/network/api/v1/world/status").json["root"] == "cd" * 32   # same block, a moment apart: they agree
    for bad in ("address/nope", "state/../../x", "pay/everything", f"days?from=1&x=2"):
        assert client.get("/network/api/v1/world/" + bad).status_code == 400
    assert client.post(url).status_code == 405


def test_which_inscriptions_pay_the_world_instead_of_the_store(app):
    """Only the wallet's own signed actions (or the issuer's signed records) skip the store's inscription price."""
    import random
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "world/tests"))
    import fuzz
    rnd = random.Random(3)
    me, other, issuer = fuzz.Key(rnd), fuzz.Key(rnd), fuzz.Key(rnd)
    app.config["FAKE_TIP"] = TIP
    with app.app_context():
        from store import world
        g = world.build(issuer.address, FEE, TIP + 60, {"default": 1_000_000, "citizen.register": 100_000_000})
        world.save_draft(g, None, TIP)
        world.publish(TIP)

        def act(key, **a):
            a = {"by": key.address, "nonce": 1, "ts": 1, **a}
            a["sig"] = key.sign("DOGE-ACTION:v1\n" + fuzz.canon(a))
            return a
        batch = lambda *acts, **more: json.dumps({"p": "dawg", "v": 1, "op": "act", "acts": list(acts), **more}).encode()  # noqa: E731
        kind = lambda data, ct="application/json", own=(me.address,): world.inscription_kind(ct, data, list(own))  # noqa: E731
        two = batch(act(me, action="citizen.register"), act(me, action="ent.register", charter="ab" * 32 + "i0"))
        assert kind(two) == ("act", 101_000_000)
        assert kind(two, "text/plain") is None                                 # JSON only
        assert kind(batch(act(other, action="citizen.register"))) is None      # not this wallet's own action
        forged = act(me, action="citizen.register"); forged["name"] = "changed after signing"
        assert kind(batch(forged)) is None
        assert kind(batch(act(me, action="citizen.register"), pad="x" * 2000)) is None                 # extra fields: not a plain batch
        assert kind(batch(act(me, action="citizen.register", name="x" * 1500))) is None                # too big for one action
        shared = {"action": "ent.wallet", "by": "9s5Rp1SXzoFHhsQgwUBu8EUwov6jGmfHUA", "nonce": 1, "ts": 1, "redeem": "51", "sigs": {"02" + "11" * 32: "x"}}
        assert kind(batch(shared)) == ("act", 1_000_000)                       # a shared wallet's members sign (nodes check them)
        rec = {"p": "dawg", "v": 1, "op": "ent", "world": "dogeworld", "n": 1, "industry": "FOOD", "name": "E"}
        good = dict(rec, sig=issuer.sign("DAWG-1\n" + fuzz.canon(rec)))
        assert kind(json.dumps(good).encode()) == ("issuer", 0)
        assert kind(json.dumps(dict(rec, sig=me.sign("DAWG-1\n" + fuzz.canon(rec)))).encode()) is None    # not the issuer
        assert kind(json.dumps(dict(good, world="other")).encode()) is None
        assert kind(b'{"p":"drc-20","op":"mint"}') is None and kind(b"not json") is None
        world.withdraw()
        assert kind(two) is None                                               # nothing while DogeWorld is closed
