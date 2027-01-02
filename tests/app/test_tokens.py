"""DRC-20 and Dunes in ÐWallet: what the store answers, what it refuses, and that "don't know" never turns into "none"."""
import json

import pytest
from conftest import csrf
from signer import address, sign
from test_market import L, _list, _market
from test_trades import T, _room
from test_wallet import KOINU, ME, SHOP, VAULT, _open, _tx

A, B = "aa" * 32, "bb" * 32


@pytest.fixture
def live(app, monkeypatch):
    """Real answers from pretend indexers: site[url][path] = JSON."""
    from store import tokens, walletchain
    site = {}

    class R:
        def __init__(self, j):
            self.status_code, self.j = (200, j) if j is not None else (503, {})

        def json(self):
            return json.loads(json.dumps(self.j))

    def get(url, **kw):
        host = url.split("/", 3)[2]
        if site.get(host) is None:
            raise walletchain.requests.ConnectionError("down")
        return R(site[host].get("/" + url.split("/", 3)[3]))

    monkeypatch.setattr(walletchain.requests, "get", get)
    app.config.update(FAKE_BUT_REAL_INDEXER=True, DOGINALS_INDEXER_URL="http://one,http://two")
    walletchain._cache.clear(); walletchain._disputed.clear(); tokens._status.update(at=0, value=None)
    yield site
    walletchain._cache.clear(); walletchain._disputed.clear()


def coin(ins=(), runes=None, transfers=(), spent=False, aware=True):
    d = {"inscriptions": list(ins), "spent": spent, "value": 100000, "address": ME}
    return {**d, "runes": runes or {}, "drc20_transfers": list(transfers)} if aware else d


def money(drc=(), transfers=(), coins=(), block=101, cur=None):
    q = "?limit=200"
    return {f"/api/v1/drc20/addresses/{ME}{q}": {"block_count": block, "balances": list(drc), "next_cursor": cur},
            f"/api/v1/drc20/transfers/{ME}{q}": {"block_count": block, "transfers": list(transfers), "next_cursor": None},
            f"/api/v1/dunes/addresses/{ME}{q}": {"block_count": block, "coins": list(coins), "next_cursor": None}}


DOGI = {"ticker": "dogi", "decimals": 8, "overall_atomic": "1000", "transferable_atomic": "400"}


def test_closed_by_default_but_coins_are_always_protected(app, client):
    _open(app)
    app.config["FAKE_UTXOS"] = {ME: [{"txid": A, "vout": 0, "koinu": 400 * KOINU, "confirmations": 1}, {"txid": B, "vout": 0, "koinu": KOINU, "confirmations": 1}]}
    app.config["FAKE_INSCRIBED"] = {f"{A}:0": False, f"{B}:0": False}
    app.config["FAKE_DUNES"] = {f"{A}:0": {"WOW": "5"}}
    assert client.get(f"/wallet/api/tokens?address={ME}").status_code == 403
    assert client.get("/wallet/api/indexer").json["tokens"] is False
    assert [c["dunes"] for c in client.get(f"/wallet/api/coins?address={ME}").json["coins"]] == [True, False]


def test_a_dunes_coin_only_leaves_on_purpose(app, client):
    _open(app)
    raw = _tx([(SHOP, KOINU)])
    app.config["FAKE_DUNES"] = {f"{'00' * 32}:0": {"WOW": "5"}}
    post = lambda **kw: client.post("/wallet/api/send", json={"hex": raw, "own": [ME], **kw}, headers={"X-CSRF-Token": csrf(client)})  # noqa: E731
    for no in ({}, {"dunes": False}, {"dunes": 1}, {"dunes": "true"}):
        r = post(**no)
        assert r.status_code == 400 and "Dunes" in r.json["error"]
    assert not app.config.get("FAKE_BROADCASTS")
    assert post(dunes=True).status_code == 200


def test_dunes_cant_slip_into_a_listing_or_a_trade(app, client, monkeypatch):
    _market(app)
    app.config["FAKE_DUNES"] = {L["outpoint"]: {"WOW": "5"}}
    r = _list(app, client, monkeypatch)
    assert r.status_code == 400 and "Dunes" in r.json["error"]
    app.config["FAKE_DUNES"] = {}
    assert _list(app, client, monkeypatch).status_code == 200


@pytest.mark.parametrize("where", ["doginals", "funding"])
def test_dunes_cant_slip_into_a_trade(app, client, monkeypatch, where):
    url = _room(app, client, monkeypatch)
    c = T["aOffer"][where][0]
    app.config["FAKE_INSCRIBED"] = {f"{x['txid']}:{x['vout']}": False for x in T["aOffer"]["funding"]}
    app.config["FAKE_DUNES"] = {f"{c['txid']}:{c['vout']}": {"WOW": "5"}}
    send = lambda: client.post(url + "/offer", json={"address": T["a"], "offer": T["aOffer"], "ts": T["ts"], "sig": T["offerA"]}, headers={"X-CSRF-Token": csrf(client)})  # noqa: E731
    r = send()
    assert r.status_code == 400 and "Dunes" in r.json["error"]
    app.config["FAKE_DUNES"] = {}
    assert send().status_code == 200


def test_an_indexer_that_doesnt_follow_tokens_means_dont_know(app, live):
    from store import walletchain
    live["one"] = {f"/output/{A}:0": coin(aware=False), f"/output/{B}:0": {**coin(aware=False), "runes": {}}}
    with app.app_context():
        for t in (A, B):                                  # ord-dogecoin also has "runes", empty when it doesn't index them
            assert walletchain.output_info(t, 0) == {"ids": [], "dunes": None, "transfers": None}


def test_balances(app, client, live):
    _open(app, tokens_enabled=1)
    get = lambda: client.get(f"/wallet/api/tokens?address={ME}")  # noqa: E731
    live["one"] = money([DOGI], [{"transfer_inscription_id": A + "i0", "ticker": "dogi", "amount_atomic": "400", "output": f"{A}:0"}],
                        [{"output": f"{B}:3", "dunes": [{"dune": "WOW", "dune_id": "6582830:1", "amount_atomic": "7", "divisibility": 2}]}])
    j = get().json
    assert j["drc20"] == [{"ticker": "dogi", "decimals": 8, "total": "1000", "waiting": "400", "available": "600"}] and j["block"] == 100
    assert j["transfers"] == [{"ticker": "dogi", "amount": "400", "id": A + "i0", "txid": A, "vout": 0}]
    assert j["dune_coins"] == [{"txid": B, "vout": 3, "dunes": [{"dune": "WOW", "id": "6582830:1", "amount": "7", "decimals": 2}]}]
    live["one"] = None
    assert get().status_code == 503                       # nobody answers: never "you have nothing"
    assert client.get("/wallet/api/tokens?address=nonsense").status_code == 400
    # answers that don't add up aren't shown
    for bad in ({**DOGI, "transferable_atomic": "1001"}, {**DOGI, "overall_atomic": "-1"}, {**DOGI, "overall_atomic": 5}, {**DOGI, "decimals": 19}, {**DOGI, "ticker": None}, "x"):
        live["one"] = money([bad])
        assert get().status_code == 503, bad
    # a block arrived half-way through: ask again rather than count a token on the move twice
    live["one"] = {**money([DOGI]), f"/api/v1/dunes/addresses/{ME}?limit=200": {"block_count": 102, "coins": [], "next_cursor": None}}
    assert get().status_code == 503


def test_long_lists(app, live):
    from store import tokens
    base = f"/api/v1/drc20/addresses/{ME}?limit=200"
    live["one"] = {**money([DOGI], cur="ab"), base + "&cursor=ab": {"block_count": 101, "balances": [{**DOGI, "ticker": "wow!"}], "next_cursor": None}}
    with app.app_context():
        assert [b["ticker"] for b in tokens.of(ME)["drc20"]] == ["dogi", "wow!"]
        live["one"][base + "&cursor=ab"]["block_count"] = 102
        assert tokens.of(ME) is None
        live["one"][base]["next_cursor"] = "../../x"
        assert tokens.of(ME) is None
        live["one"].update(money([DOGI], cur="ab")); live["one"][base + "&cursor=ab"] = {"block_count": 101, "balances": [DOGI], "next_cursor": "ab"}
        assert tokens.of(ME)["more"] is True              # it stops, and says so


def test_two_indexers_must_agree(app, client, live):
    from store import walletchain
    _open(app, tokens_enabled=1, indexer_two_must_agree=1)
    app.config["FAKE_UTXOS"] = {ME: [{"txid": A, "vout": 0, "koinu": 400 * KOINU, "confirmations": 1}]}
    look = lambda: (walletchain._cache.clear(), client.get(f"/wallet/api/coins?address={ME}").json["coins"][0])[1]  # noqa: E731
    at, state = f"/output/{A}:0", lambda: client.get("/wallet/api/indexer").json
    up = {"/status": {"height": 100, "core_height": 100}}
    live["one"] = {**up, at: coin(), **money([DOGI])}
    c = look()
    assert c["inscriptions"] is None and c["dunes"] is None and "disputed" not in c      # only one answered
    assert state()["state"] == "off"
    live["two"] = {**up, at: coin(), **money([DOGI])}
    assert look()["dunes"] is False and state()["both"] is True
    assert client.get(f"/wallet/api/tokens?address={ME}").json["drc20"][0]["total"] == "1000"
    live["two"].update(money([DOGI], block=102))                                         # one is a block ahead: wait, but no alarm
    assert client.get(f"/wallet/api/tokens?address={ME}").status_code == 503 and state()["state"] == "ready"
    live["two"][at] = coin(runes={"WOW": {"amount": 5}})
    c = look()
    assert c["disputed"] is True and c["dunes"] is None                                  # whichever is right, it isn't spent
    s = state()
    assert s["state"] == "disagree" and s["both"] is False


def test_two_indexers_with_different_balances(app, client, live):
    _open(app, tokens_enabled=1, indexer_two_must_agree=1)
    up = {"/status": {"height": 100, "core_height": 100}}
    live["one"], live["two"] = {**up, **money([DOGI])}, {**up, **money([{**DOGI, "overall_atomic": "9999"}])}
    assert client.get(f"/wallet/api/tokens?address={ME}").status_code == 503
    assert client.get("/wallet/api/indexer").json["state"] == "disagree"


def test_status(app, client, live):
    _open(app)
    say = lambda: {k: client.get("/wallet/api/indexer").json[k] for k in ("state", "behind")}  # noqa: E731
    assert say() == {"state": "off", "behind": None}
    live["one"] = {"/status": {"height": 100, "core_height": 5100}}
    assert say() == {"state": "behind", "behind": 5000}
    live["one"] = {"/status": {"height": 5099, "core_height": 5100}}
    assert say() == {"state": "ready", "behind": 1}
    from store import network
    with app.app_context():
        network._set_state("tip", 9000)                   # an indexer can't call itself up to date when its own node is behind too
    assert say() == {"state": "behind", "behind": 3901}


def test_my_nodes_needs_the_owners_signature(app, client):
    from test_network import _node, _on
    _open(app); _on(app)
    _node(app, client, 0xB055)
    who, ts = address(0xB055), int(__import__("time").time())
    msg = lambda t: f'DOGE-ACTION:v1\n{{"action":"wallet.nodes","ts":{t}}}'  # noqa: E731
    ask = lambda **b: client.post("/wallet/api/mynodes", json=b, headers={"X-CSRF-Token": csrf(client)})  # noqa: E731
    r = ask(address=who, ts=ts, sig=sign(0xB055, msg(ts)))
    assert r.status_code == 200 and [n["name"] for n in r.json["nodes"]] == ["Boss Mac b"]
    assert r.json["nodes"][0]["media"] is None
    with app.app_context():                                                   # ÐMedia on: the owner sees its state, never an address
        from store import network
        from store.db import execute
        row = network.nodes()[0]
        network.save_offer(row, {"media": True, "media_url": "wss://calls.example.net"}, {})
        assert ask(address=who, ts=ts, sig=sign(0xB055, msg(ts))).json["nodes"][0]["media"] == "waiting"
        execute("UPDATE network_nodes SET trusted=1 WHERE id=?", (row["id"],))
    got = ask(address=who, ts=ts, sig=sign(0xB055, msg(ts))).json["nodes"][0]
    assert got["media"] == "coordinator" and "calls.example.net" not in json.dumps(got)
    assert ask(address=who, ts=ts).status_code == 400
    assert ask(address=who, ts=ts, sig=sign(0xB056, msg(ts))).status_code == 400
    assert ask(address=who, ts=ts - 3600, sig=sign(0xB055, msg(ts - 3600))).status_code == 400
    assert ask(address=address(0xB056), ts=ts, sig=sign(0xB056, msg(ts))).json["nodes"] == []
    assert VAULT
