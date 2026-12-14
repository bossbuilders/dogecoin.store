"""Boss Node Network: pairing with a signed approval, tokens, hub sync and the trust rules for answers."""
import base64
import hashlib
import json

from conftest import csrf
from signer import address, sign

OWNER = 0xB055


def _on(app):
    with app.app_context():
        from store import settings
        settings.set_value("network_enabled", "1")


def _pair(client, secret="s3cret"):
    r = client.post("/network/api/pair", json={"name": "Boss Mac <b>", "os": "darwin", "version": "1.0.0",
                                               "secret_hash": hashlib.sha256(secret.encode()).hexdigest()})
    assert r.status_code == 200, r.json
    return r.json["code"]


def _approve(app, client, code, priv=OWNER):
    page = client.get(f"/network/join?code={code}").data.decode()
    assert "Boss Mac b" in page and code in page
    with app.app_context():
        from store import network
        msg = network.join_message(network.pairing(code)["name"], code)
    return client.post("/network/join", data={"_csrf": csrf(client), "code": code, "address": address(priv), "signature": sign(priv, msg)})


def test_closed_by_default(client):
    assert client.get("/network/").status_code == 404
    assert client.post("/network/api/pair", json={}).status_code == 403


def test_pair_approve_claim(app, client):
    _on(app)
    code = _pair(client)
    assert client.post("/network/api/claim", json={"code": code, "secret": "s3cret"}).json["waiting"] is True
    assert client.post("/network/api/claim", json={"code": code, "secret": "wrong"}).status_code == 400
    bad = client.post("/network/join", data={"_csrf": csrf(client), "code": code, "address": address(OWNER), "signature": sign(OWNER, "nope")})
    assert b"doesn" in bad.data
    assert b"Added." in _approve(app, client, code).data
    c = client.post("/network/api/claim", json={"code": code, "secret": "s3cret"}).json
    assert c["ok"] and not c["waiting"] and c["owner"] == address(OWNER) and c["hub"].endswith("/network/hub")
    with app.app_context():
        from store import network
        assert network.check_token(c["token"]) == c["node"]
        assert network.check_token(c["token"][:-2] + "xx") is None
    assert client.post("/network/api/claim", json={"code": code, "secret": "s3cret"}).status_code == 400   # once only
    page = client.get("/network/").data.decode()
    assert "Boss Mac b" in page and "curl -fsSL" in page and "/network/install.sh | bash" in page


def test_installer_pins_the_agent(app, client):
    _on(app)
    sh = client.get("/network/install.sh").data.decode()
    agent = client.get("/network/boss_node.py").data
    assert hashlib.sha256(agent).hexdigest() in sh and "__STORE__" not in sh


def _node(app, client, priv, trusted=False):
    code = _pair(client, "x" + str(priv))
    _approve(app, client, code, priv)
    c = client.post("/network/api/claim", json={"code": code, "secret": "x" + str(priv)}).json
    if trusted:
        with app.app_context():
            from store.db import execute
            execute("UPDATE network_nodes SET trusted=1 WHERE public_id=?", (c["node"],))
    return c["node"]


def _sync(app, client, online, monkeypatch=None):
    import hmac
    import time
    raw = json.dumps({"ts": int(time.time()), "online": online}).encode()
    sig = hmac.new(b"test-network-hub-secret", raw, hashlib.sha256).hexdigest()
    return client.post("/network/internal/sync", data=raw, headers={"X-Hub-Signature": sig, "Content-Type": "application/json"})


def test_sync_points_and_trust(app, client, monkeypatch):
    _on(app)
    mac = _node(app, client, 0xA1, trusted=True)
    c1, c2, c3 = (_node(app, client, p) for p in (0xC1, 0xC2, 0xC3))
    assert _sync(app, client, {}).json["removed"] == []
    raw = b"x"
    assert client.post("/network/internal/sync", data=raw, headers={"X-Hub-Signature": "0"}).status_code == 403
    import store.network as N
    t = {"v": 1_000_000}
    monkeypatch.setattr(N, "now", lambda: t["v"])
    online = {p: {"height": 5_500_000, "indexer": True, "version": "1.0.0"} for p in (mac, c1, c2, c3)}
    _sync(app, client, online)
    t["v"] += 60
    _sync(app, client, online)
    with app.app_context():
        from store.db import query
        assert query("SELECT points FROM network_nodes WHERE public_id=?", (c1,), one=True)["points"] == 120   # 60 s x2 (indexer)

    ans = {"inscriptions": ["ab" * 32 + "i0"]}
    good = {"status": 200, "ctype": "application/json", "body": base64.b64encode(json.dumps(ans).encode()).decode()}
    liar = {"status": 200, "ctype": "application/json", "body": base64.b64encode(b'{"inscriptions": []}').decode()}
    calls = []

    def fake_hub(nodes, path, timeout_ms=4000):
        calls.append(list(nodes))
        return {p: (liar if p == c3 else good) for p in nodes if p != "gone"}
    monkeypatch.setattr(N, "_hub_ask", fake_hub)
    path = "/output/" + "ab" * 32 + ":0"
    with app.test_request_context():
        got = N.ask(path)
        assert got and json.loads(got[2]) == ans and calls[-1] == [mac]          # the trusted node alone decides
        # without the trusted node: two community nodes agree, the liar is outvoted
        from store.db import execute
        execute("UPDATE network_nodes SET trusted=0 WHERE public_id=?", (mac,))
        got = N.ask(path)
        assert got and json.loads(got[2]) == ans
        # quorum can't be reached -> no answer (wallet stays in safe mode)
        from store import settings
        settings.set_value("network_quorum", "4")
        assert N.ask(path) is None
        settings.set_value("network_quorum", "2")
        # spot checks: the liar is caught once a trusted node exists
        execute("UPDATE network_nodes SET trusted=1 WHERE public_id=?", (mac,))
        for _ in range(6):
            N.check_nodes()
        from store.db import query
        r = query("SELECT * FROM network_nodes WHERE public_id=?", (c3,), one=True)
        assert r["checks_bad"] == 6 and not N.reliable(r)
        assert query("SELECT checks_ok FROM network_nodes WHERE public_id=?", (c1,), one=True)["checks_ok"] == 6
        assert N.ask("/etc/passwd") is None


def test_admin_trust_remove_and_payout(app, client):
    from test_dogeworld import _login
    from conftest import post
    _on(app)
    nid = _node(app, client, 0xD1)
    a = _login(client, 0x6A9)
    with app.app_context():
        from store.db import execute
        execute("UPDATE users SET role='admin' WHERE wallet_address=?", (a,))
        execute("UPDATE network_nodes SET points=7200 WHERE public_id=?", (nid,))
    page = client.get("/admin/network?pool=10").data.decode()
    assert nid in page and "Ð 10" in page
    post(client, "/admin/network", {"node": nid, "action": "trust"})
    post(client, "/admin/network?pool=10", {"action": "paid", "owner": address(0xD1), "points": "7200", "doge": "10", "txid": ""})
    with app.app_context():
        from store import network
        from store.db import query
        assert query("SELECT trusted FROM network_nodes WHERE public_id=?", (nid,), one=True)["trusted"] == 1
        assert [r["unpaid"] for r in network.reward_table() if r["owner"] == address(0xD1)] == [0]
    post(client, "/admin/network", {"node": nid, "action": "remove"})
    assert _sync(app, client, {}).json["removed"] == [nid]
