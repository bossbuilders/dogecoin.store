"""Wallet data from Ðnodes (ÐAWG's address index): coins, history and sending, in the order the owner chose, with
BlockCypher as the other source. Off by default."""
import base64
import json

import pytest

from test_network import _clock, _node, _on, _sync

A = "DGingPxmC8CpXMiZGXun6feyHsPyBvmp2y"
TX = "ab" * 32


def reply(d, status=200):
    return {"status": status, "ctype": "application/json", "body": base64.b64encode(json.dumps(d).encode()).decode()}


def coins_page(coins, **extra):
    return {"address": A, "height": 100, "core_height": 100, "history_from": 0, "mempool": True, "more": False, "utxos": coins, **extra}


COIN = {"txid": TX, "vout": 1, "value": 5 * 10**8, "height": 90, "confirmations": 11}


@pytest.fixture
def net(app, client, monkeypatch):
    _on(app)
    N, t = _clock(monkeypatch)
    app.config["FAKE_TIP"] = 5_500_000
    mac = _node(app, client, 0xA1, trusted=True)
    c1, c2, c3 = _node(app, client, 0xA2), _node(app, client, 0xA3), _node(app, client, 0xA4)
    at = {"height": 5_500_000, "indexer": True, "index_height": 5_500_000}
    _sync(app, client, {mac: at, c1: at, c2: at, c3: at})
    answers = {}                                   # node -> reply (or a function of the path)
    asked = []

    def hub(ids, path, timeout_ms=4000):
        asked.append((sorted(ids), path))
        out = {}
        for i in ids:
            a = answers.get(i)
            a = a(path) if callable(a) else a
            if a is not None:
                out[i] = a
        return out
    monkeypatch.setattr(N, "_hub_ask", hub)
    app.config["FAKE_NODE_WALLET"] = True
    app.config["FAKE_UTXOS"] = {A: [{"txid": "cd" * 32, "vout": 0, "koinu": 7, "confirmations": 50}]}
    return {"N": N, "mac": mac, "c": [c1, c2, c3], "answers": answers, "asked": asked}


def setting(app, **kw):
    with app.app_context():
        from store import settings
        for k, v in kw.items():
            settings.set_value(k, "1" if v else "0")


def test_off_by_default_blockcypher_only(app, net):
    net["answers"][net["mac"]] = reply(coins_page([COIN]))
    from store import walletchain as WC
    from store.chain import ChainError
    with app.test_request_context():
        assert [c["txid"] for c in WC.utxos(A)] == ["cd" * 32]
        app.config["FAKE_CHAIN_DOWN"] = True
        with pytest.raises(ChainError):
            WC.utxos(A)
    assert net["asked"] == []                                                   # nodes weren't asked at all


def test_nodes_as_a_fallback(app, net):
    setting(app, network_wallet_data=True)
    net["answers"][net["mac"]] = reply(coins_page([COIN]))
    from store import walletchain as WC
    with app.test_request_context():
        assert [c["txid"] for c in WC.utxos(A)] == ["cd" * 32]                   # BlockCypher answers: nodes not asked
        assert net["asked"] == []
        app.config["FAKE_CHAIN_DOWN"] = True
        assert WC.utxos(A) == [{"txid": TX, "vout": 1, "koinu": 5 * 10**8, "confirmations": 11}]
        assert net["asked"][-1] == ([net["mac"]], f"/api/v1/address/{A}/utxos?limit=2000")


@pytest.mark.parametrize("bad", [coins_page([COIN], more=True), coins_page([COIN], mempool=False), coins_page([COIN], address="DH5yaieqoZN36fDVciNyRueRGvGLR3mr7L"),
                                 coins_page([{**COIN, "value": -1}]), coins_page([{**COIN, "txid": "x"}]), {"error": "behind"}])
def test_an_incomplete_or_odd_answer_is_never_paid_from(app, net, bad):
    setting(app, network_wallet_data=True)
    net["answers"][net["mac"]] = reply(bad)
    app.config["FAKE_CHAIN_DOWN"] = True
    from store import walletchain as WC
    from store.chain import ChainError
    with app.test_request_context(), pytest.raises(ChainError):
        WC.utxos(A)


def test_community_nodes_must_agree(app, net):
    setting(app, network_wallet_data=True)
    app.config["FAKE_CHAIN_DOWN"] = True
    c1, c2, c3 = net["c"]
    from store import walletchain as WC
    from store.chain import ChainError
    lying = coins_page([{**COIN, "value": 9 * 10**8}])
    net["answers"][c1] = reply(coins_page([COIN]))
    net["answers"][c2] = reply(coins_page([{**COIN, "confirmations": 12}]))   # a block later: the same coins
    net["answers"][c3] = reply(lying)
    with app.test_request_context():
        assert WC.utxos(A)[0]["koinu"] == 5 * 10**8                              # two of three agree
        net["answers"][c2] = reply(coins_page([{**COIN, "vout": 2}]))
        with pytest.raises(ChainError):
            WC.utxos(A)                                                         # all three differ: no answer


def test_nodes_first_with_a_second_look(app, net):
    setting(app, network_wallet_data=True, network_wallet_first=True)
    from store import walletchain as WC
    net["answers"][net["mac"]] = reply(coins_page([COIN]))
    with app.test_request_context():
        WC._checks["n"] = 0
        for _ in range(9):
            assert WC.utxos(A)[0]["txid"] == TX                                  # the node, not BlockCypher
        # every tenth time BlockCypher is asked too; they list different settled coins: BlockCypher's answer is used
        assert WC.utxos(A)[0]["txid"] == "cd" * 32
        assert net["N"]._state("wallet_disagree") is not None                   # noted for the owner
        net["answers"][net["mac"]] = None
        assert WC.utxos(A)[0]["txid"] == "cd" * 32                               # node can't answer: BlockCypher


def test_history_from_nodes(app, net):
    setting(app, network_wallet_data=True, network_wallet_first=True)
    net["answers"][net["mac"]] = reply({"address": A, "height": 100, "history": [
        {"txid": TX, "height": None, "delta": -5, "time": 1_800_000_000, "confirmations": 0},
        {"txid": "cd" * 32, "height": 99, "delta": 7, "time": 1_799_999_000, "confirmations": 2}]})
    from store import walletchain as WC
    with app.test_request_context():
        h = WC.history(A, limit=20)
    assert h[0] == {"txid": TX, "delta_koinu": -5, "confirmations": 0, "time": "2027-01-15T08:00:00Z"} and h[1]["delta_koinu"] == 7
    assert net["asked"][-1][1] == f"/api/v1/address/{A}/history?limit=20"


def test_sending_through_nodes(app, net):
    raw = "01" * 100
    from store import walletchain as WC
    from store.chain import ChainError
    sent = app.config.setdefault("FAKE_BROADCASTS", [])
    setting(app, network_wallet_data=True, network_wallet_first=True)
    with app.test_request_context():
        net["answers"][net["mac"]] = reply({"error": "this node doesn't send transactions"}, 403)
        net["answers"][net["c"][0]] = reply({"txid": "ef" * 32})
        assert WC.broadcast(raw) == "ef" * 32 and sent == []                    # a node whose owner allows it sent it
        assert net["asked"][-2] == ([net["mac"]], "/pushtx/" + raw)              # trusted asked first
        net["answers"][net["c"][0]] = reply({"error": "bad-txns-inputs-spent"}, 400)
        with pytest.raises(ChainError, match="inputs-spent"):
            WC.broadcast(raw)                                                   # refused by Dogecoin Core: final
        assert sent == []
        for i in net["c"]:
            net["answers"][i] = None
        assert WC.broadcast(raw) == "f" * 64 and sent == [raw]                  # no node could take it: BlockCypher
    setting(app, network_wallet_first=False)
    with app.test_request_context():
        app.config["FAKE_CHAIN_DOWN"] = True
        net["answers"][net["mac"]] = reply({"txid": "aa" * 32})
        assert WC.broadcast(raw) == "aa" * 32                                    # fallback: BlockCypher down, a node sends it


def test_paths_are_allowed_everywhere():
    """The store, the hub and the agent accept the same questions."""
    import re
    from pathlib import Path
    from store.network import PATH_RE
    root = Path(__file__).resolve().parents[2]
    hub = re.search(r"export const PATH_RE = /(.*)/;", (root / "deploy/network/hub.mjs").read_text())[1].replace("\\/", "/")
    agent = re.search(r'PATH_RE = re.compile\(r"(.*)"\)', (root / "deploy/node/dnode.py").read_text())[1]
    assert PATH_RE.pattern == hub == agent
    ins = "ab" * 32 + "i0"
    for ok in (f"/api/v1/address/{A}/utxos", f"/api/v1/address/{A}/history?limit=50", "/api/v1/address-index", "/pushtx/" + "ab" * 100,
               "/world/v1/status", f"/world/v1/address/{A}", f"/world/v1/rejected/{ins}", "/world/v1/state/exec/000001", f"/world/v1/state/ent/{ins}",
               "/world/v1/days?from=3", "/world/v1/places", "/world/v1/enterprises"):
        assert PATH_RE.match(ok), ok
    for bad in (f"/api/v1/address/{A}/delete", "/pushtx/zz" * 80, "/pushtx/ab", f"/api/v1/address/{A}/utxos?limit=1&x=2",
                "/world/v1/state/../meta", "/world/v1/state/other/x", "/world/v1/days?from=1&x=2", "/world/v1/move", "/world/v2/status"):
        assert not PATH_RE.match(bad), bad


def test_the_agent_sends_only_when_its_owner_allows(tmp_path, monkeypatch):
    from test_network import _agent
    mod, cfg, srv = _agent(tmp_path, monkeypatch, {})
    try:
        assert mod.send_tx(cfg, "01" * 100)[0] == 403
        assert mod.send_tx({**cfg, "send_tx": True}, "zz")[0] == 400
        assert mod.send_tx({**cfg, "send_tx": True, "conf": str(tmp_path / "none.conf")}, "01" * 100)[0] == 503    # no node here
        assert "sendrawtransaction" not in mod.READ_ONLY                         # still not one of the read-only questions
    finally:
        srv.shutdown()


def test_coins_for_og_wallet(app, client, net):
    assert client.get(f"/network/api/v1/wallet/utxos?address={A}").status_code == 404     # closed until switched on
    setting(app, network_wallet_data=True)
    app.config["FAKE_CHAIN_DOWN"] = True
    app.config["FAKE_INSCRIBED"] = {f"{TX}:1": True}
    net["answers"][net["mac"]] = reply(coins_page([COIN]))
    r = client.get(f"/network/api/v1/wallet/utxos?address={A}").json
    assert r["utxos"] == [{"txid": TX, "vout": 1, "koinu": 5 * 10**8, "confirmations": 11, "inscriptions": True, "dunes": False}]
    net["answers"][net["mac"]] = None
    assert client.get(f"/network/api/v1/wallet/utxos?address={A}").status_code == 503
    assert client.get("/network/api/v1/wallet/utxos?address=nope").status_code == 400


def test_og_wallet_can_ask_nodes_alone(app, client, net):
    setting(app, network_wallet_data=True)
    net["answers"][net["mac"]] = reply(coins_page([COIN]))
    r = client.get(f"/network/api/v1/wallet/utxos?address={A}&from=nodes").json   # BlockCypher is up, but not asked
    assert r["source"] == "nodes" and [c["txid"] for c in r["utxos"]] == [TX]
    net["answers"][net["mac"]] = None
    assert client.get(f"/network/api/v1/wallet/utxos?address={A}&from=nodes").status_code == 503   # no BlockCypher answer instead


def test_og_wallet_sends_through_nodes(app, client, net):
    raw = "01" * 100
    sent = app.config.setdefault("FAKE_BROADCASTS", [])
    assert client.post("/network/api/v1/wallet/pushtx", json={"hex": raw}).status_code == 404   # closed until switched on
    setting(app, network_wallet_data=True)
    net["answers"][net["mac"]] = reply({"txid": "ef" * 32})
    assert client.post("/network/api/v1/wallet/pushtx", json={"hex": raw}).json == {"ok": True, "txid": "ef" * 32}
    net["answers"][net["mac"]] = reply({"error": "bad-txns-inputs-spent"}, 400)
    r = client.post("/network/api/v1/wallet/pushtx", json={"hex": raw})
    assert r.status_code == 422 and r.json["refused"] and "inputs-spent" in r.json["error"]
    net["answers"][net["mac"]] = None
    for i in net["c"]:
        net["answers"][i] = None
    assert client.post("/network/api/v1/wallet/pushtx", json={"hex": raw}).status_code == 503
    assert client.post("/network/api/v1/wallet/pushtx", json={"hex": "zz"}).status_code == 400
    assert sent == []                                                           # never BlockCypher from here


def test_og_wallet_can_ask_blockcypher_alone(app, client, net):
    setting(app, network_wallet_data=True, network_wallet_first=True)
    net["answers"][net["mac"]] = reply(coins_page([COIN]))
    r = client.get(f"/network/api/v1/wallet/utxos?address={A}&from=blockcypher").json
    assert r["source"] == "blockcypher" and [c["txid"] for c in r["utxos"]] == ["cd" * 32] and net["asked"] == []
    app.config["FAKE_CHAIN_DOWN"] = True
    assert client.get(f"/network/api/v1/wallet/utxos?address={A}&from=blockcypher").status_code == 503
    assert client.get(f"/network/api/v1/wallet/utxos?address={A}&from=elsewhere").status_code == 400


# ---------- payment checks follow the same two settings ----------
@pytest.fixture
def paid_in(app, net):
    """One payment of Ð5 to a fresh address, known to the trusted node; BlockCypher knows another."""
    from payer import paid
    from shared_signer import Key
    from store import chain
    chain._receipts.clear()
    to = Key(401).address
    txid = paid(app, [Key(402)], {to: 5 * 10**8})
    app.config["FAKE_CHAIN"][to] = [dict(txid="bc" * 32, vout=0, value_koinu=7, confirmations=9, seen_at=0)]
    import time
    row = {"txid": txid, "height": 5_499_999, "delta": 5 * 10**8, "time": int(time.time()), "confirmations": 2}
    page = {"address": to, "height": 5_500_000, "core_height": 5_500_000, "history_from": 0, "mempool": True, "history": [row]}
    raw = app.config["FAKE_RAW_TXS"][txid]

    def node(path):
        return reply({"txs": [raw], "height": 5_499_999}) if path.startswith("/txchain/") else reply(page)
    net["answers"][net["mac"]] = node
    return {**net, "to": to, "txid": txid, "page": page, "row": row, "node": node, "raw": raw}


def _check(app, to):
    from store import chain
    with app.test_request_context():
        outs, sources = chain.received(to)
        return [(o.txid, o.value_koinu, o.confirmations, o.from_self) for o in outs], sources


def test_payment_checks_follow_the_admin_settings(app, paid_in):
    p = paid_in
    bc, node = ([("bc" * 32, 7, 9, False)], ["fake"]), ([(p["txid"], 5 * 10**8, 2, False)], ["dnode"])
    assert _check(app, p["to"]) == bc and p["asked"] == []                      # off: nodes aren't asked
    setting(app, network_wallet_data=True)
    assert _check(app, p["to"]) == bc and p["asked"] == []                      # on: nodes only when BlockCypher can't answer
    app.config["FAKE_CHAIN_DOWN"] = True
    assert _check(app, p["to"]) == node
    app.config["FAKE_CHAIN_DOWN"] = False
    setting(app, network_wallet_first=True)
    assert _check(app, p["to"]) == node                                          # nodes first
    p["answers"][p["mac"]] = None
    assert _check(app, p["to"]) == bc
    setting(app, network_enabled=False)
    p["answers"][p["mac"]] = p["node"]
    assert _check(app, p["to"]) == bc                                            # Ðnode closed: nobody to ask


def test_community_nodes_are_never_asked_about_payments(app, paid_in):
    p = paid_in
    setting(app, network_wallet_data=True, network_wallet_first=True)
    p["answers"][p["mac"]] = None
    for c in p["c"]:
        p["answers"][c] = p["node"]                                              # all three agree, and it still isn't enough
    assert _check(app, p["to"])[1] == ["fake"]


@pytest.mark.parametrize("change", [{"core_height": 5_400_000}, {"mempool": False}, {"address": A}, {"history": "x"}, {"delta": 6 * 10**8}, {"raw": "lie"}])
def test_a_node_answer_that_doesnt_hold_up_is_not_used(app, paid_in, change):
    from shared_signer import Key
    p = paid_in
    setting(app, network_wallet_data=True, network_wallet_first=True)
    if "raw" in change:
        lie = p["raw"].replace(Key(402).pub, Key(403).pub)
        p["answers"][p["mac"]] = lambda path: reply({"txs": [lie], "height": 1}) if path.startswith("/txchain/") else reply(p["page"])
    elif "delta" in change:
        p["row"].update(change)
    else:
        p["page"].update(change)
    assert _check(app, p["to"])[1] == ["fake"]


def test_the_agent_passes_world_questions_to_its_own_follower(tmp_path, monkeypatch):
    """DogeWorld: the agent asks the world follower on its own computer, and only when its owner runs one."""
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from test_network import _agent
    mod, cfg, srv = _agent(tmp_path, monkeypatch, {})
    seen = []

    class W(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            seen.append(self.path)
            b = json.dumps({"service": "dworld", "height": 7}).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers(); self.wfile.write(b)
    w = HTTPServer(("127.0.0.1", 0), W)
    threading.Thread(target=w.serve_forever, daemon=True).start()
    sent = []
    monkeypatch.setattr(mod, "call", lambda cfg, base, path, body, timeout=0: sent.append(body) or (200, {}))
    cfg = {**cfg, "hub": "https://hub.example"}
    try:
        mod.answer(cfg, {"id": 1, "path": "/world/v1/status"})
        assert sent[-1]["status"] == 404 and seen == []                         # no follower set up here
        mod.answer({**cfg, "world": f"http://127.0.0.1:{w.server_port}"}, {"id": 2, "path": "/world/v1/status"})
        assert sent[-1]["status"] == 200 and json.loads(base64.b64decode(sent[-1]["body"]))["height"] == 7 and seen == ["/world/v1/status"]
        mod.answer({**cfg, "world": f"http://127.0.0.1:{w.server_port}"}, {"id": 3, "path": "/world/v1/state/../../etc"})
        assert sent[-1]["status"] == 400 and len(seen) == 1                      # never a question it doesn't know
    finally:
        srv.shutdown()
        w.shutdown()
