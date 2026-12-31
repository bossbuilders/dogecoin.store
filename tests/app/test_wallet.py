"""ÐWallet (non-custodial): pages, isolation, chain API, and the limits the server enforces."""
from conftest import csrf
from test_dogeworld import _login

from store.doge import _b58decode
from store.dogecrypto import b58check

KOINU = 100_000_000


def _addr(n):
    return b58check(b"\x1e" + bytes([n]) * 20)


ME, VAULT, SHOP = _addr(1), _addr(2), _addr(3)


def _tx(outs):
    """A well-formed legacy transaction paying outs = [(address | 'opreturn' | 'weird', koinu)]."""
    b = (1).to_bytes(4, "little") + b"\x01" + bytes(32) + (0).to_bytes(4, "little") + b"\x00" + b"\xff\xff\xff\xff" + bytes([len(outs)])
    for a, v in outs:
        if a == "opreturn":
            s = b"\x6a\x05hello"
        elif a == "weird":
            s = b"\x51"
        else:
            s = b"\x76\xa9\x14" + _b58decode(a)[1:21] + b"\x88\xac"
        b += v.to_bytes(8, "little") + bytes([len(s)]) + s
    return (b + (0).to_bytes(4, "little")).hex()


def _open(app, on=True, **kw):
    with app.app_context():
        from store import settings
        settings.set_value("wallet_enabled", "1" if on else "0")
        for k, v in kw.items():
            settings.set_value(k, str(v))


def _send(client, hexstr, own=(ME, VAULT)):
    return client.post("/wallet/api/send", json={"hex": hexstr, "own": list(own)}, headers={"X-CSRF-Token": csrf(client)})


def test_closed_until_the_owner_opens_it(app, client):
    r = client.get("/wallet/")
    assert r.status_code == 200 and b'data-open="0"' in r.data
    assert client.get(f"/wallet/api/coins?address={ME}").status_code == 403
    assert b"dsw-origin" not in client.get("/").data                       # shop doesn't offer it yet
    # the admin test link opens it on this device only
    with app.test_request_context():
        from store.views.wallet import preview_code
        code = preview_code()
    assert b'data-open="1"' in client.get(f"/wallet/?preview={code}").data
    assert b'data-open="0"' in app.test_client().get("/wallet/").data
    _open(app)
    assert b'data-open="1"' in app.test_client().get("/wallet/").data
    assert b"dsw-origin" in app.test_client().get("/").data


def test_wallet_pages_are_locked_down(app, client):
    r = client.get("/wallet/")
    csp = r.headers["Content-Security-Policy"]
    assert "default-src 'none'" in csp and "script-src 'self'" in csp and "frame-ancestors 'none'" in csp
    assert r.headers["Cache-Control"] == "no-store"
    assert b"<script>" not in r.data                                       # no inline scripts on the wallet's pages


def test_own_host_in_production(app):
    app.config["WALLET_HOST"] = "wallet.dogecoin.store"
    c = app.test_client()
    r = c.get("/wallet/", headers={"Host": "dogecoin.store"})               # main site sends you to the wallet's host
    assert r.status_code == 302 and r.headers["Location"].startswith("https://wallet.dogecoin.store/wallet/")
    r = c.get("/shop", headers={"Host": "wallet.dogecoin.store"})          # the wallet's host shows nothing else
    assert r.status_code == 302 and r.headers["Location"].endswith("/wallet/")
    assert c.get("/wallet/", headers={"Host": "wallet.dogecoin.store"}).status_code == 200
    assert c.get(f"/wallet/api/coins?address={ME}", headers={"Host": "dogecoin.store"}).status_code == 404
    with app.test_request_context("/", headers={"Host": "wallet.dogecoin.store"}):
        from store.views.wallet import store_origins
        assert store_origins() == ["https://dogecoin.store", "https://www.dogecoin.store"]


def test_coins_report_doginals(app, client):
    _open(app)
    app.config["FAKE_UTXOS"] = {ME: [{"txid": "a" * 64, "vout": 0, "koinu": 100000, "confirmations": 3},
                                     {"txid": "b" * 64, "vout": 1, "koinu": 50 * KOINU, "confirmations": 9}]}
    app.config["FAKE_INSCRIBED"] = {f"{'a' * 64}:0": True, f"{'b' * 64}:1": False}
    j = client.get(f"/wallet/api/coins?address={ME}").json
    assert [c["inscriptions"] for c in j["coins"]] == [True, False]
    assert j["limits"]["max_send_koinu"] == 1000 * KOINU
    assert client.get("/wallet/api/coins?address=nope").status_code == 400
    app.config["FAKE_CHAIN_DOWN"] = True
    assert client.get(f"/wallet/api/coins?address={ME}").status_code == 503


def test_send_passes_signed_transactions_and_enforces_limits(app, client):
    _open(app, wallet_max_send_doge=100, wallet_daily_send_doge=150)
    r = _send(client, _tx([(SHOP, 80 * KOINU), ("opreturn", 0), (ME, 900 * KOINU)]))   # change back doesn't count
    assert r.status_code == 200 and r.json["out_koinu"] == 80 * KOINU
    assert len(app.config["FAKE_BROADCASTS"]) == 1
    r = _send(client, _tx([(SHOP, 101 * KOINU)]))
    assert r.status_code == 400 and "100 DOGE" in r.json["error"]
    r = _send(client, _tx([(SHOP, 80 * KOINU)]))                                      # 160 today > 150
    assert r.status_code == 400 and "per day" in r.json["error"]
    assert _send(client, _tx([(VAULT, 500 * KOINU)])).status_code == 200              # moving to your own vault is fine
    assert "proof output" in _send(client, _tx([(SHOP, KOINU), ("opreturn", 5)])).json["error"]
    assert "only pays to Dogecoin addresses" in _send(client, _tx([("weird", KOINU)])).json["error"]
    assert _send(client, "zz").status_code == 400
    assert _send(client, _tx([(SHOP, KOINU)]), own=[]).status_code == 400
    assert client.post("/wallet/api/send", json={"hex": _tx([(SHOP, KOINU)]), "own": [ME]}).status_code == 400   # CSRF
    app.config["FAKE_CHAIN_DOWN"] = True
    r = _send(client, _tx([(SHOP, KOINU)]))
    assert r.status_code == 502 and "Nothing was sent" in r.json["error"]
    with app.app_context():
        from store.db import query
        assert query("SELECT COUNT(*) n FROM wallet_sends", one=True)["n"] == 2


def test_shop_pages_offer_the_wallet(app, client):
    _open(app)
    assert b'data-dsw="address"' in client.get("/account/login").data
    a = _login(client, 0x7A1)
    with app.app_context():
        from store.db import execute
        execute("UPDATE users SET role='admin' WHERE wallet_address=?", (a,))
    assert b"preview=" in client.get("/admin/settings").data


def test_pay_page_offers_one_tap_payment(app, client):
    from conftest import first_variant, post
    _open(app)
    with app.app_context():
        from store.db import query
        slug = query("SELECT slug FROM products WHERE status='active' AND game_entries IS NULL LIMIT 1", one=True)["slug"]
    post(client, "/bag/add", {"variant_id": first_variant(app, slug), "quantity": 1})
    r = post(client, "/checkout", {"place": "1", "email": "a@b.co", "name": "A", "line1": "1 St", "city": "X", "region": "QC",
                                   "postal": "H0H0H0", "country": "CA"})
    page = client.get(r.headers["Location"]).data.decode()
    assert 'data-dsw="pay"' in page and 'data-koinu="' in page


def test_several_indexers_first_answer_wins_and_key_is_sent(app, monkeypatch):
    from store import walletchain
    calls = []

    class R:
        def __init__(self, code, body): self.status_code, self._b = code, body
        def json(self): return self._b

    def fake_get(url, headers=None, timeout=None, **kw):
        calls.append((url, headers.get("X-Indexer-Key")))
        if url.startswith("https://down"):
            raise walletchain.requests.ConnectionError("down")
        return R(200, {"inscriptions": ["abci0"] if url.endswith(":1") else [], "spent": False})

    monkeypatch.setattr(walletchain.requests, "get", fake_get)
    app.config.update(CHAIN_ADAPTERS="blockcypher", DOGINALS_INDEXER_URL="https://down.example, https://idx.example/",
                      DOGINALS_INDEXER_TOKEN="k3y")
    walletchain._cache.clear()
    with app.app_context():
        assert walletchain.inscribed("e" * 64, 1) is True
        assert walletchain.inscribed("e" * 64, 0) is False
        app.config["DOGINALS_INDEXER_URL"] = "https://down.example"
        assert walletchain.inscribed("f" * 64, 0) is None            # nobody answered: safe mode
    assert calls[1] == (f"https://idx.example/output/{'e' * 64}:1", "k3y")


def test_indexer_that_has_not_reached_a_coin_is_not_believed(app, monkeypatch):
    """A lagging ord-dogecoin answers "inscriptions: [], spent: true" for a coin it hasn't indexed yet."""
    from store import walletchain
    ans = {"inscriptions": [], "spent": True}
    monkeypatch.setattr(walletchain, "_answers", lambda path: iter([(ans, 200)]))
    app.config["CHAIN_ADAPTERS"] = "blockcypher"
    walletchain._cache.clear()
    with app.app_context():
        assert walletchain.inscribed("a" * 64, 0) is None                    # don't know -> safe mode
        ans = {"inscriptions": ["b" * 64 + "i0"], "spent": False}
        assert walletchain.inscribed("a" * 64, 0) is True                    # asked again once it has caught up
        ans = {"inscriptions": [], "spent": False}
        assert walletchain.inscribed("a" * 64, 1) is False


def test_wallet_api_refuses_plain_http_in_production(app, client):
    _open(app)
    app.config["SESSION_COOKIE_SECURE"] = True
    r = client.get(f"/wallet/api/coins?address={ME}")                       # test client = http
    assert r.status_code == 403 and "https" in r.json["error"]
    r = client.get(f"/wallet/api/coins?address={ME}", base_url="https://localhost")
    assert r.status_code == 200


def test_links_to_dwallet_once_it_is_open(app, client):
    assert b">\xc3\x90Wallet</a>" not in client.get("/").data
    _open(app)
    page = client.get("/").data.decode()
    assert '/wallet/">ÐWallet</a>' in page and "ÐWallet: your own Dogecoin wallet" in page


def test_inscription_chain_is_checked_and_sent(app, client):
    import json as _j
    from conftest import csrf
    _open(app)
    d = _j.load(open(__file__.replace("test_wallet.py", "../fixtures/inscription_chain.json")))
    post = lambda body: client.post("/wallet/api/inscribe", json=body, headers={"X-CSRF-Token": csrf(client)})
    assert post({"hexes": d["hexes"], "own": ["DDCyH9UkeJ6Kv8Jgz3eNhqZeud196bkGTL"]}).status_code == 400   # not this wallet
    assert post({"hexes": d["hexes"][::-1], "own": [d["addr"]]}).status_code == 400                       # broken chain
    r = post({"hexes": d["hexes"], "own": [d["addr"]], "notice": {"version": "2026-12-30", "lang": "en"}})
    assert r.status_code == 200 and r.json["sent"] == len(d["hexes"]) and r.json["id"].endswith("i0")
    assert app.config["FAKE_BROADCASTS"][-len(d["hexes"]):] == d["hexes"]
    app.config["FAKE_CHAIN_DOWN"] = True
    r = post({"hexes": d["hexes"], "own": [d["addr"]], "start": 2})
    assert r.status_code == 502 and r.json["sent"] == 2


def test_history_merges_the_wallets_addresses(app, client):
    _open(app)
    spend, vault = "DDCyH9UkeJ6Kv8Jgz3eNhqZeud196bkGTL", "DH5yaieqoZN36fDVciNyRueRGvGLR3mr7L"
    app.config["FAKE_HISTORY"] = {
        spend: [{"txid": "a" * 64, "delta_koinu": 50 * KOINU, "confirmations": 10, "time": "2026-12-14T10:00:00Z"},
                {"txid": "b" * 64, "delta_koinu": -100_000 - 2_000_000, "confirmations": 0, "time": None}],
        vault: [{"txid": "b" * 64, "delta_koinu": 100_000, "confirmations": 0, "time": None}],
    }
    r = client.get(f"/wallet/api/history?addresses={spend},{vault}").json
    assert [i["txid"][0] for i in r["items"]] == ["b", "a"]                  # pending first
    b = r["items"][0]
    assert b["delta_koinu"] == -2_000_000 and sorted(b["addresses"]) == sorted([spend, vault])   # a move to the vault: only the fee left
    assert client.get("/wallet/api/history?addresses=nope").status_code == 400
    app.config["FAKE_CHAIN_DOWN"] = True
    assert client.get(f"/wallet/api/history?addresses={spend}").status_code == 503


def test_rates_and_camera_policy(app, client):
    _open(app)
    with app.app_context():
        from store import fx
        fx.record("CAD", "0.25", "manual")
    r = client.get("/wallet/api/rates").json
    assert r["rates"]["CAD"]["micro"] == 250_000
    page = client.get("/wallet/")
    assert "camera=(self)" in page.headers["Permissions-Policy"]
    assert "camera=()" in client.get("/wallet/api/rates").headers.get("Permissions-Policy", "camera=()")


def test_home_screen_app_files(app, client):
    _open(app)
    m = client.get("/wallet/manifest.webmanifest")
    assert m.status_code == 200 and m.json["display"] == "standalone" and m.json["scope"] == "/wallet/"
    sw = client.get("/wallet/sw.js")
    assert sw.status_code == 200 and sw.headers["Service-Worker-Allowed"] == "/wallet/" and b"/wallet/api/" in sw.data
    assert client.get("/wallet/offline").status_code == 200
    csp = client.get("/wallet/").headers["Content-Security-Policy"]
    assert "worker-src 'self'" in csp and "manifest-src 'self'" in csp
