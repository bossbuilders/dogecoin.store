"""Ðnode: pairing with a signed approval, tokens, hub sync and the trust rules for answers."""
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
    agent = client.get("/network/dnode.py").data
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
    app.config["FAKE_TIP"] = 5_500_000
    online = {p: {"height": 5_500_000, "indexer": True, "index_height": 5_499_999, "version": "1.1.0"} for p in (mac, c1, c2, c3)}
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
    # payouts are paused by default: no split shown, and recording one is refused
    page = client.get("/admin/network?pool=10").data.decode()
    assert nid in page and "Payouts are paused" in page and "Ð 10" not in page
    post(client, "/admin/network", {"action": "paid", "owner": address(0xD1), "points": "7200", "doge": "10", "txid": ""})
    with app.app_context():
        from store import settings
        from store.db import query
        assert query("SELECT COUNT(*) c FROM network_payouts", one=True)["c"] == 0
        settings.set_value("network_payouts_enabled", "1")
    page = client.get("/admin/network?pool=10").data.decode()
    assert "Ð 10" in page
    post(client, "/admin/network", {"node": nid, "action": "trust"})
    post(client, "/admin/network?pool=10", {"action": "paid", "owner": address(0xD1), "points": "7200", "doge": "10", "txid": ""})
    with app.app_context():
        from store import network
        from store.db import query
        assert query("SELECT trusted FROM network_nodes WHERE public_id=?", (nid,), one=True)["trusted"] == 1
        assert [r["unpaid"] for r in network.reward_table() if r["owner"] == address(0xD1)] == [0]
    post(client, "/admin/network", {"node": nid, "action": "remove"})
    assert _sync(app, client, {}).json["removed"] == [nid]


# ---------- phase 1A: reports are checked, not believed ----------
def _clock(monkeypatch):
    import store.network as N
    t = {"v": 2_000_000}
    monkeypatch.setattr(N, "now", lambda: t["v"])
    return N, t


def _row(app, pid):
    with app.app_context():
        from store.db import query
        return query("SELECT * FROM network_nodes WHERE public_id=?", (pid,), one=True)


def _run(app, client, t, reports, times=4, step=100):
    for _ in range(times):
        assert _sync(app, client, reports).status_code == 200
        t["v"] += step


def test_false_heights_earn_nothing_and_are_not_shown(app, client, monkeypatch):
    _on(app)
    N, t = _clock(monkeypatch)
    app.config["FAKE_TIP"] = 5_500_000
    liar, behind, honest = (_node(app, client, p) for p in (0xE1, 0xE2, 0xE3))
    _run(app, client, t, {liar: {"height": 999_999_999, "indexer": True, "index_height": 999_999_999},
                          behind: {"height": 100, "indexer": False}, honest: {"height": 5_500_002, "indexer": False}})
    assert _row(app, liar)["points"] == 0 and _row(app, liar)["height"] is None and _row(app, liar)["index_height"] is None
    assert _row(app, behind)["points"] == 0
    assert _row(app, honest)["points"] == 300
    with app.app_context():
        assert N.stats()["height"] == 5_500_002 and N.stats()["indexers"] == 0


def test_odd_reports_are_ignored(app, client, monkeypatch):
    _on(app)
    N, t = _clock(monkeypatch)
    app.config["FAKE_TIP"] = 5_500_000
    n = _node(app, client, 0xE4)
    for h in (True, -1, "5500000", None, 5.5e6, [], 10**30):
        _run(app, client, t, {n: {"height": h, "indexer": True, "index_height": h}}, times=2)
    assert _row(app, n)["points"] == 0 and _row(app, n)["height"] is None


def test_no_independent_tip_means_no_points(app, client, monkeypatch):
    _on(app)
    N, t = _clock(monkeypatch)
    n = _node(app, client, 0xE5)                          # FAKE_TIP isn't set: the tip source is down
    _run(app, client, t, {n: {"height": 5_500_000, "indexer": True, "index_height": 5_500_000}})
    assert _row(app, n)["points"] == 0
    with app.app_context():
        assert not N.index_ready(_row(app, n))            # a community indexer can't vouch for itself


def test_tip_is_read_rarely_and_expires(app, client, monkeypatch):
    _on(app)
    N, t = _clock(monkeypatch)
    calls = []

    def tip():
        calls.append(t["v"])
        if len(calls) > 1:
            raise N.chain.ChainError("down")
        return 5_500_000
    monkeypatch.setattr(N.chain, "tip_height", tip)
    with app.app_context():
        for _ in range(40):                               # ten minutes of hub syncs
            N.refresh_tip()
            t["v"] += 15
        assert len(calls) == 2 and N.chain_tip() == 5_500_000
        t["v"] += N.TIP_MAX_AGE
        assert N.chain_tip() is None


def test_lagging_indexers_are_not_asked(app, client, monkeypatch):
    _on(app)
    N, t = _clock(monkeypatch)
    app.config["FAKE_TIP"] = 5_500_000
    mac, c1, c2 = _node(app, client, 0xF1, trusted=True), _node(app, client, 0xF2), _node(app, client, 0xF3)
    asked = []
    ok = {"status": 200, "ctype": "application/json", "body": base64.b64encode(b'{"inscriptions": []}').decode()}
    monkeypatch.setattr(N, "_hub_ask", lambda nodes, path, timeout_ms=4000: asked.append(sorted(nodes)) or {p: ok for p in nodes})
    path = "/output/" + "cd" * 32 + ":0"
    at = lambda ih, h=5_500_000: {"height": h, "indexer": True, "index_height": ih}

    _sync(app, client, {mac: at(5_400_000), c1: at(5_500_000), c2: at(5_500_000)})
    with app.test_request_context():
        assert N.ask(path) and asked == [sorted([c1, c2])]                 # even the trusted one is skipped while behind
    _sync(app, client, {mac: at(5_400_000), c1: at(5_500_000), c2: at(5_499_993)})
    with app.test_request_context():
        assert N.ask(path) is None                                         # 7 behind: no quorum left -> safe mode
    _sync(app, client, {mac: at(5_499_994), c1: at(None), c2: at(None)})
    with app.test_request_context():
        assert N.ask(path) and asked[-1] == [mac]                          # 6 behind is fine
    _sync(app, client, {mac: at(5_499_996, h=5_500_020)})                  # its own node is ahead of our cached tip
    with app.test_request_context():
        assert N.ask(path) is None
    _sync(app, client, {mac: {"height": 5_500_000, "indexer": True}})      # old agent: doesn't say how far its index is
    with app.test_request_context():
        assert N.ask(path) is None


def test_trusted_indexer_still_works_when_the_tip_source_is_down(app, client, monkeypatch):
    _on(app)
    N, t = _clock(monkeypatch)
    mac = _node(app, client, 0xF4, trusted=True)
    _sync(app, client, {mac: {"height": 5_500_000, "indexer": True, "index_height": 5_499_999}})
    with app.app_context():
        assert N.index_ready(_row(app, mac))
    _sync(app, client, {mac: {"height": 5_500_000, "indexer": True, "index_height": 5_000_000}})
    with app.app_context():
        assert not N.index_ready(_row(app, mac))


def test_nothing_people_see_promises_rewards(app, client):
    """Owner's decision, 2026-12-30: no rewards or DOGE promised for running a node, whatever the settings say."""
    from pathlib import Path
    import re
    from store import network, settings
    _on(app)
    with app.app_context():
        settings.set_value("network_payouts_enabled", "1")
    main = lambda u: client.get(u).data.decode().split("<main", 1)[1].split("</main>", 1)[0].lower()  # noqa: E731
    seen = {"page": main("/network/"), "lite": main("/network/lite"), "message": network.join_message("n", "CODE").lower(),
            "installer": client.get("/network/install.sh").data.decode().lower(), "program": client.get("/network/dnode.py").data.decode().lower(),
            "join": (Path(network.__file__).parent / "templates/network/join.html").read_text().lower()}
    for where, text in seen.items():
        for word in ("reward", "earn", "payout", "paid in doge", "points", "income"):
            assert not re.search(rf"\b{word}s?\b", text), (where, word)


def test_tip_height_sources(app, monkeypatch):
    from store import chain
    import pytest

    class R:
        def __init__(self, code, body): self.status_code, self._b, self.text = code, body, json.dumps(body)
        def json(self): return self._b
    app.config.update(CHAIN_ADAPTERS="blockcypher", DOGE_RPC_URL="http://node")
    with app.app_context():
        monkeypatch.setattr(chain.requests, "post", lambda *a, **k: R(200, {"result": 77}))
        assert chain.tip_height() == 77                   # our own node first
        def down(*a, **k): raise chain.requests.ConnectionError("x")
        monkeypatch.setattr(chain.requests, "post", down)
        monkeypatch.setattr(chain.requests, "get", lambda *a, **k: R(200, {"height": 78}))
        assert chain.tip_height() == 78
        monkeypatch.setattr(chain.requests, "get", lambda *a, **k: R(429, {}))
        with pytest.raises(chain.ChainError):
            chain.tip_height()


# ---------- the agent ----------
def _agent(tmp_path, monkeypatch, pages):
    """The real agent, talking to a small local indexer that serves `pages`."""
    import importlib.util
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from pathlib import Path

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            body = pages.get(self.path)
            self.send_response(200 if body is not None else 404)
            self.end_headers()
            self.wfile.write((body or "").encode())

        def log_message(self, *a): pass
    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setenv("DNODE_HOME", str(tmp_path / "dnode"))
    spec = importlib.util.spec_from_file_location("dnode_agent", Path(__file__).resolve().parents[2] / "deploy/node/dnode.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod, {"indexer": f"http://127.0.0.1:{srv.server_port}"}, srv


def test_agent_reads_the_index_height(tmp_path, monkeypatch):
    pages = {"/block-count": "5500001"}                   # the name current indexers use
    mod, cfg, srv = _agent(tmp_path, monkeypatch, pages)
    try:
        fresh = lambda: mod._indexer.update(v=None, t=0) or mod.index_height(cfg)
        assert fresh() == 5_500_000
        pages.clear(); pages["/blockcount"] = "42"        # the name older ones use
        assert fresh() == 41
        pages["/status"] = '{"unrecoverably_reorged": true}'
        assert fresh() is None
        pages["/status"] = '{"unrecoverably_reorged": false}'
        assert fresh() == 41
        pages["/status"] = "OK"
        assert fresh() == 41
        pages["/blockcount"] = "0"
        assert fresh() is None
        pages.clear()
        assert fresh() is None
        assert mod.index_height({**cfg, "no_indexer": True}) is None
    finally:
        srv.shutdown()


def test_indexer_version_is_pinned_everywhere():
    import re
    from pathlib import Path
    root = Path(__file__).resolve().parents[2] / "deploy"
    pins = set()
    for f, pat in (("node/install.sh", r'ORD_REF="([^"]*)"'), ("indexer/install-on-node.sh", r'\bREF="([^"]*)"'),
                   ("indexer/vm-setup.sh", r'REF="\$\{REF:-([^}]*)\}"')):
        s = (root / f).read_text()
        pins.add(re.search(pat, s)[1])
        assert "build --release --locked" in s
    assert len(pins) == 1 and re.fullmatch(r"[0-9a-f]{40}", pins.pop())


def test_dawg_is_not_believed_until_the_owner_says_so(app, client, monkeypatch):
    _on(app)
    N, t = _clock(monkeypatch)
    mac = _node(app, client, 0xF4, trusted=True)
    at = {"height": 5_500_000, "indexer": True, "index_height": 5_500_000}
    monkeypatch.setattr(N, "_hub_ask", lambda ids, path, **k: {i: {"status": 200, "ctype": "application/json", "body": base64.b64encode(b'{"inscriptions":[]}').decode()} for i in ids})
    path = f"/output/{'cd' * 32}:0"
    from store import tokens
    _sync(app, client, {mac: {**at, "software": "dawg"}})
    with app.test_request_context():
        assert not N.index_ready(_row(app, mac)) and N.ask(path) is None and N.stats()["indexers"] == 0
        from store import settings
        settings.set_value("network_dawg_ok", "1")
        assert N.index_ready(_row(app, mac)) and N.ask(path)
        settings.set_value("network_dawg_ok", "0")
    for other in ("ord", None, "DAWG?", 5):
        _sync(app, client, {mac: {**at, "software": other}})
        with app.app_context():
            assert _row(app, mac)["software"] == ("ord" if other == "ord" else "") and N.index_ready(_row(app, mac))
    assert tokens
