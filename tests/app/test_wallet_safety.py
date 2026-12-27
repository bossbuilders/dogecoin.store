"""Ways someone could lose a Doginal or be cheated in ÐWallet. Each of these worked (or failed badly) before 2026-12-23."""
import json

import pytest
from signer import address, sign
from test_auctions import A, _auction, _setup
from test_market import L, TXID, _list, _market, _post, _purchase
from test_wallet import KOINU, ME, VAULT, _open

COIN = "cc" * 32


# ---------- the indexer hasn't reached a coin yet ----------
def test_a_lagging_indexer_never_means_no_doginal(app, monkeypatch):
    """ord-dogecoin answers "inscriptions: [], spent: true" for a coin in a block it hasn't indexed."""
    from store import walletchain
    ans = {}
    monkeypatch.setattr(walletchain, "_answers", lambda path: iter([(dict(ans), 200)]))
    app.config["CHAIN_ADAPTERS"] = "blockcypher"
    walletchain._cache.clear()
    with app.app_context():
        for bad in ({"inscriptions": [], "spent": True}, {"inscriptions": []}, {"inscriptions": [], "spent": None}, {"error": "x"}):
            ans.clear(); ans.update(bad)
            assert walletchain.inscribed(COIN, 0) is None                    # don't know: ÐWallet keeps the coin aside
        ans.clear(); ans.update({"inscriptions": ["b" * 64 + "i0"], "spent": False})
        assert walletchain.inscribed(COIN, 0) is True                        # the "don't know" wasn't remembered
        ans.update({"inscriptions": []})
        assert walletchain.inscribed(COIN, 1) is False


def test_a_lagging_indexer_doesnt_end_real_listings(app, client, monkeypatch):
    _market(app)
    pid = _list(app, client, monkeypatch).json["id"]
    st = lambda: client.get(f"/wallet/api/listing/{pid}").json["listing"]["status"]
    app.config["FAKE_SPENT"] = {L["outpoint"]}
    app.config["FAKE_INSCRIPTIONS"] = {L["outpoint"]: []}
    app.config["FAKE_UTXOS"] = {L["seller"]: [{"txid": TXID, "vout": 0, "koinu": 100000, "confirmations": 1}]}
    assert st() == "active"                                                  # the chain says the coin is still there
    app.config["FAKE_CHAIN_DOWN"] = True
    assert st() == "active"                                                  # can't tell: don't end it
    app.config["FAKE_CHAIN_DOWN"] = False
    app.config["FAKE_UTXOS"] = {}
    assert st() == "gone"


# ---------- buying ----------
def test_a_seller_cant_understate_the_coins_value(app, client, monkeypatch):
    """The buyer's first output is prep + the coin's value. If the seller says the coin is smaller than it is, a Doginal
    sitting past that point lands in the next output: the seller's own payment. The buyer pays and gets nothing."""
    _market(app)
    app.config["FAKE_OUTPUT_VALUE"] = {L["outpoint"]: 5_000_000}
    r = _list(app, client, monkeypatch, value_koinu=100000)
    assert r.status_code == 400 and "value" in r.json["error"]
    assert _list(app, client, monkeypatch, value_koinu=5_000_000).json["listing"]["value_koinu"] == 5_000_000
    # one that was listed before this check is closed as soon as someone opens it
    with app.app_context():
        from store.db import execute
        execute("UPDATE doginal_listings SET value_koinu=100000")
        pid = __import__("store.db", fromlist=["query"]).query("SELECT public_id FROM doginal_listings WHERE status='active'", one=True)["public_id"]
    assert client.get(f"/wallet/api/listing/{pid}").json["listing"]["status"] == "gone"


def test_a_coins_value_must_be_known(app, client, monkeypatch):
    _market(app)
    app.config["FAKE_INSCRIPTION_META"][L["inscription"]].pop("value")
    assert _list(app, client, monkeypatch).status_code == 400                # the seller's word isn't enough


def test_cancelled_and_expired_sales_cant_be_completed(app, client, monkeypatch):
    import store.doginals as D
    _market(app)
    send = lambda: _post(client, "/wallet/api/send", {"hex": _purchase(5 * KOINU), "own": [ME, VAULT]})
    pid = _list(app, client, monkeypatch).json["id"]
    with app.app_context():
        from store.db import execute
        for status in ("hidden", "replaced", "gone"):
            execute("UPDATE doginal_listings SET status=? WHERE public_id=?", (status, pid))
            r = send()
            assert r.status_code == 400 and "no longer for sale" in r.json["error"], status
        execute("UPDATE doginal_listings SET status='active' WHERE public_id=?", (pid,))
    monkeypatch.setattr(D, "now", lambda: L["ts"] + 31 * 86400)
    r = send()
    assert r.status_code == 400 and "no longer for sale" in r.json["error"]
    monkeypatch.setattr(D, "now", lambda: L["ts"] + 10)
    assert send().status_code == 200
    assert not app.config.get("FAKE_BROADCASTS", [])[1:]


def test_one_way_to_write_a_coin():
    """"…:00" or capitals name the same coin but didn't match it later, so a seller's sale could skip the fee and checks."""
    from store.doginals import MarketError, _coin
    assert _coin(TXID + ":0") == (TXID, 0) and _coin(TXID + ":12") == (TXID, 12)
    for odd in (TXID + ":00", TXID + ": 0", TXID + ":+0", TXID.upper() + ":0", TXID + ":-1", TXID + ":99999999999", TXID, "", TXID + ":0:0"):
        with pytest.raises(MarketError):
            _coin(odd)


def test_moving_several_listed_doginals_ends_every_listing(app, client, monkeypatch):
    import store.doginals as D
    from store.dogecrypto import G, _mul
    _market(app)
    me = 0x5151
    x, y = _mul(me, G)
    pub = bytes([2 + (y & 1)]) + x.to_bytes(32, "big")
    fake_sig = b"\x30\x06\x02\x01\x01\x02\x01\x01\x01"
    ss = bytes([len(fake_sig)]) + fake_sig + bytes([len(pub)]) + pub
    b = (1).to_bytes(4, "little") + b"\x02"
    for t in ("a1", "a2"):
        b += bytes.fromhex(t * 32) + bytes(4) + bytes([len(ss)]) + ss + b"\xff" * 4
    s = D._p2pkh(address(me))
    b += b"\x01" + (10**8).to_bytes(8, "little") + bytes([len(s)]) + s + bytes(4)
    with app.app_context():
        from store.db import execute, query
        for t in ("a1", "a2"):
            execute("INSERT INTO doginal_listings(public_id, inscription_id, outpoint, seller_address, price_koinu, value_koinu, script_sig, status, created_at, expires_at) "
                    "VALUES (?,?,?,?,100000000,100000,'aa','active',1,99999999999)", (t, t, t * 32 + ":0", address(me)))
        assert _post(client, "/wallet/api/send", {"hex": b.hex(), "own": [address(me)]}).status_code == 200
        assert {r["status"] for r in query("SELECT status FROM doginal_listings")} == {"gone"}


def test_garbage_signatures_get_a_clear_answer(app, client, monkeypatch):
    _setup(app, monkeypatch)
    lst = _auction(client)
    h = A["bid_hex"].replace("6a473044", "6a473004", 1)
    r = _post(client, f"/wallet/api/listings/{lst['id']}/bid", {"hex": h})
    assert r.status_code == 400 and r.json["error"]
    from store.doginals import MarketError, _der
    good = bytes.fromhex("3006020101020101")
    assert _der(good) == (1, 1)
    for bad in (b"", good[:4], b"\x30\x06\x02\x7f\x01\x02\x01\x01", b"\x30\x06\x02\x01\x01\x02\x7f\x01", good + b"\0"):
        with pytest.raises(MarketError):
            _der(bad)


# ---------- trades ----------
P1, P2 = 0x7001, 0x7002


@pytest.fixture
def room(app, client, monkeypatch):
    import store.trades as TR
    _open(app, market_enabled=1)
    monkeypatch.setattr(TR, "now", lambda: 1_797_000_000)
    a, b = address(P1), address(P2)
    iid = "d1" * 32 + "i0"
    app.config["FAKE_INSCRIPTIONS"] = {"d1" * 32 + ":0": [iid]}
    app.config["FAKE_UTXOS"] = {a: [{"txid": "d1" * 32, "vout": 0, "koinu": 200000, "confirmations": 5}, {"txid": "f1" * 32, "vout": 0, "koinu": 2 * KOINU, "confirmations": 5}],
                                b: [{"txid": "f2" * 32, "vout": 0, "koinu": 50 * KOINU, "confirmations": 5}]}

    class Room:
        ts = 1_797_000_000
        offer_a = {"doginals": [{"id": iid, "txid": "d1" * 32, "vout": 0, "koinu": 200000, "address": a, "content_type": "image/png"}],
                   "funding": [{"txid": "f1" * 32, "vout": 0, "koinu": 2 * KOINU, "address": a}], "doge_koinu": 0, "vault": a, "change": a}
        offer_b = {"doginals": [], "funding": [{"txid": "f2" * 32, "vout": 0, "koinu": 50 * KOINU, "address": b}], "doge_koinu": 25 * KOINU, "vault": b, "change": b}

        def act(self, priv, path, obj, **body):
            return _post(client, f"/wallet/api/trades/{self.id}/{path}", {"address": address(priv), "ts": self.ts, "sig": sign(priv, TR._msg({**obj, "ts": self.ts})), **body})

        def offer(self, priv, o):
            return self.act(priv, "offer", {"action": "trade.offer", "room": self.id, "offer": TR.offer_hash(o)}, offer=o)

        def agree(self, priv, x, y):
            h = {"a": TR.offer_hash(x), "b": TR.offer_hash(y)}
            return self.act(priv, "agree", {"action": "trade.agree", "room": self.id, **h}, a_hash=h["a"], b_hash=h["b"])
    r = Room()
    r.id = _post(client, "/wallet/api/trades", {"a": a, "b": b, "ts": r.ts, "sig": sign(P1, TR._msg({"action": "trade.open", "with": b, "ts": r.ts}))}).json["id"]
    return r


def test_an_honest_trade_still_works(room):
    for r in (room.offer(P1, room.offer_a), room.offer(P2, room.offer_b), room.agree(P1, room.offer_a, room.offer_b), room.agree(P2, room.offer_a, room.offer_b)):
        assert r.status_code == 200, r.json


def test_an_unproven_doginal_cant_be_offered(app, room):
    """With the indexer down or behind, anyone could claim a famous Doginal sat on an ordinary coin."""
    app.config["FAKE_INSCRIPTIONS"] = {}
    r = room.offer(P1, room.offer_a)
    assert r.status_code == 400 and "check" in r.json["error"]


def test_a_coins_value_cant_be_faked_in_a_trade(app, room):
    """Doginals are delivered by position. A wrong value on one coin shifts the next Doginal into the cheater's output."""
    for v in (100000, 300000):
        o = json.loads(json.dumps(room.offer_a)); o["doginals"][0]["koinu"] = v
        assert room.offer(P1, o).status_code == 400
    o = json.loads(json.dumps(room.offer_a)); o["funding"][0]["koinu"] = 90 * KOINU
    assert room.offer(P1, o).status_code == 400
    o = json.loads(json.dumps(room.offer_a)); o["funding"][0]["txid"] = "99" * 32       # spent, or never existed
    assert room.offer(P1, o).status_code == 400
    o = json.loads(json.dumps(room.offer_a)); o["funding"].append(dict(o["funding"][0]))
    assert room.offer(P1, o).status_code == 400                                         # the same coin twice
    app.config["FAKE_CHAIN_DOWN"] = True
    assert room.offer(P1, room.offer_a).status_code == 400


def test_nobody_can_offer_someone_elses_coins(app, room):
    """The victim's own wallet would have signed them, and the change went to the thief."""
    a, b = address(P1), address(P2)
    theirs = {"txid": "f2" * 32, "vout": 0, "koinu": 50 * KOINU, "address": b}
    o = json.loads(json.dumps(room.offer_a)); o["funding"].append(theirs)
    assert "own coins" in room.offer(P1, o).json["error"]
    o = json.loads(json.dumps(room.offer_a)); o["vault"] = b
    assert room.offer(P1, o).status_code == 400
    o = json.loads(json.dumps(room.offer_a)); o["change"] = b
    assert room.offer(P1, o).status_code == 400
    # an offer saved before this check can't be agreed to either
    room.offer(P1, room.offer_a); room.offer(P2, room.offer_b)
    bad = json.loads(json.dumps(room.offer_a)); bad["funding"].append(theirs)
    with app.app_context():
        from store.db import execute
        execute("UPDATE trade_rooms SET a_offer=?", (json.dumps(bad, sort_keys=True),))
    assert room.agree(P2, bad, room.offer_b).status_code == 400


def test_agreeing_checks_the_coins_again(app, room):
    assert room.offer(P1, room.offer_a).status_code == 200 and room.offer(P2, room.offer_b).status_code == 200
    app.config["FAKE_UTXOS"][address(P1)] = app.config["FAKE_UTXOS"][address(P1)][1:]   # the Doginal has moved
    assert room.agree(P2, room.offer_a, room.offer_b).status_code == 400


def test_agreeing_cant_race_a_changed_offer(app, room, monkeypatch):
    import store.trades as TR
    room.offer(P1, room.offer_a); room.offer(P2, room.offer_b)
    real, less = TR._auth, {**room.offer_b, "doge_koinu": 1 * KOINU}

    def slow(addr, obj, ts, sig):                                                       # b changes the offer while a's agreement is being checked
        real(addr, obj, ts, sig)
        TR.execute("UPDATE trade_rooms SET b_offer=? WHERE public_id=?", (json.dumps(TR._clean(less), sort_keys=True), room.id))
    monkeypatch.setattr(TR, "_auth", slow)
    assert room.agree(P1, room.offer_a, room.offer_b).status_code == 400
    with app.app_context():
        assert not TR._row(room.id)["a_locked"]


def test_a_closed_room_takes_no_signatures(app, room):
    import hashlib
    for r in (room.offer(P1, room.offer_a), room.offer(P2, room.offer_b), room.agree(P1, room.offer_a, room.offer_b), room.agree(P2, room.offer_a, room.offer_b)):
        assert r.status_code == 200
    with app.app_context():
        from store.db import execute
        execute("UPDATE trade_rooms SET status='closed'")
    r = room.act(P1, "signed", {"action": "trade.sign", "room": room.id, "tx": hashlib.sha256(b"\0").hexdigest()}, tx_hex="00")
    assert r.status_code == 400 and "finished" in r.json["error"]


# ---------- sending ----------
def test_odd_requests_never_break_after_sending(app, client):
    from test_wallet import _tx
    _open(app)
    h = _tx([(ME, 1 * KOINU)])
    for own in ([{"x": 1}, ME], [None, ME], ["nope", ME]):
        assert _post(client, "/wallet/api/send", {"hex": h, "own": own}).status_code == 200
    for body in ([], "x", {"hex": h, "own": 5}, {"hex": h, "own": {"a": 1}}, {"hex": 5}):
        assert _post(client, "/wallet/api/send", body).status_code == 400
    with app.app_context():
        from store.db import query
        assert {r["from_address"] for r in query("SELECT from_address FROM wallet_sends")} == {ME}


# ---------- shop payments ----------
def test_a_payment_that_vanishes_doesnt_hold_the_order_forever(app, client):
    """Seen, never confirmed, then dropped by the network: the order waited for ever."""
    from store import payments
    from store.db import execute, now, query
    from test_store import place_order
    place_order(app, client)
    with app.app_context():
        pr = query("SELECT * FROM payment_requests ORDER BY id DESC LIMIT 1", one=True)
        app.config["FAKE_CHAIN"][pr["address"]] = [dict(txid="ab" * 32, vout=0, value_koinu=pr["amount_koinu"], confirmations=0, seen_at=now())]
        assert payments.check(pr["id"])["status"] == "seen"
        app.config["FAKE_CHAIN"][pr["address"]] = []
        assert payments.check(pr["id"])["status"] == "seen"                             # an explorer hiccup: keep waiting
        execute("UPDATE payment_requests SET created_at=created_at-900000, expires_at=expires_at-900000 WHERE id=?", (pr["id"],))
        assert payments.check(pr["id"])["status"] == "expired"
        assert query("SELECT status FROM orders WHERE id=?", (pr["order_id"],), one=True)["status"] == "expired"


# ---------- stock, drops and links ----------
def _stock_order(app, client, stock=1):
    from test_store import place_order
    from store.db import execute, query
    with app.app_context():
        execute("UPDATE product_variants SET inventory=?", (stock,))
    token = place_order(app, client)
    with app.app_context():
        o = query("SELECT * FROM orders WHERE public_token=?", (token,), one=True)
        it = query("SELECT * FROM order_items WHERE order_id=?", (o["id"],), one=True)
    left = lambda: query("SELECT inventory FROM product_variants WHERE id=?", (it["variant_id"],), one=True)["inventory"]
    return o["id"], it, left


def test_stock_is_counted_once_whatever_happens(app, client):
    from store import orders
    from store.db import query
    oid, it, left = _stock_order(app, client, 5)
    q = it["quantity"]
    with app.app_context():
        assert left() == 5 - q
        orders.set_status(oid, "expired"); assert left() == 5
        orders.set_status(oid, "needs_review"); orders.set_status(oid, "paid")
        assert left() == 5 - q                                                          # a late payment sold it without taking it off the shelf
        orders.set_status(oid, "refund_requested"); orders.set_status(oid, "paid")
        assert left() == 5 - q                                                          # a declined refund isn't a second sale
        orders.set_status(oid, "cancelled"); assert left() == 5                          # never sent: back on sale


def test_part_paid_orders_give_their_stock_back(app, client):
    from store import orders
    oid, it, left = _stock_order(app, client, 5)
    with app.app_context():
        orders.set_status(oid, "needs_review"); orders.set_status(oid, "cancelled")
        assert left() == 5                                                              # it used to vanish


def test_a_late_payment_for_a_sold_out_item_says_so(app, client):
    from store import orders
    from store.db import execute, query
    oid, it, left = _stock_order(app, client, 1)
    with app.app_context():
        orders.set_status(oid, "expired")
        execute("UPDATE product_variants SET inventory=0")                              # someone else bought it
        orders.set_status(oid, "paid", "ok", force=True)
        assert left() == 0
        assert "Not enough stock" in " ".join(e["message"] for e in orders.events(oid))


def test_editing_a_draft_drop_ends_its_old_sales(app, client, monkeypatch):
    from test_drops import SPEC, _clean, _parcels, _save, _setup as drop_setup
    from store.db import execute, query
    drop_setup(app, monkeypatch)
    items = _parcels(app)
    items = items[0] if isinstance(items, tuple) else items
    slug = _save(client, _clean(SPEC), items).json["drop"]["slug"]
    with app.app_context():
        did = query("SELECT id FROM drops WHERE slug=?", (slug,), one=True)["id"]
        execute("INSERT INTO doginal_listings(public_id, inscription_id, outpoint, seller_address, price_koinu, value_koinu, script_sig, status, created_at, expires_at, drop_id) "
                "VALUES ('old','x','y','z',1000000,100000,'aa','active',1,99999999999,?)", (did,))
    assert _save(client, _clean({**SPEC, "price_koinu": 420 * KOINU}), items, slug=slug).status_code == 200
    with app.app_context():
        assert query("SELECT status FROM doginal_listings WHERE public_id='old'", one=True)["status"] == "hidden"


def test_adding_to_the_bag_only_returns_to_this_site(app, client):
    from conftest import post
    from store.db import query
    with app.app_context():
        v = query("SELECT v.id FROM product_variants v JOIN products p ON p.id=v.product_id WHERE p.status='active' AND v.is_active=1 LIMIT 1", one=True)["id"]
    go = lambda n: post(client, "/bag/add", {"variant_id": v, "quantity": 1, "next": n}).headers["Location"]
    for bad in ("https://evil.example", "//evil.example", "/\\evil.example", "\\\\evil.example", "javascript:alert(1)", "/\t/evil.example"):
        assert "evil" not in go(bad) and "javascript" not in go(bad)
    assert go("/shop").endswith("/shop")
    for rid in ("abc", "²", "9" * 40):
        assert post(client, "/checkout", {"country": "CA", "shipping_rate_id": rid}).status_code == 200
