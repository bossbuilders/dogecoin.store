"""Bidding auctions: a bid is a full purchase signed by the bidder (SIGHASH_ALL) with the seller's input left empty;
the seller completes it by signing that input. Fixture made by ÐWallet's own code (core.js) with fixed test keys."""
import json

from conftest import csrf
from test_wallet import _open, KOINU

A = json.loads('''{"seller":"DDCyH9UkeJ6Kv8Jgz3eNhqZeud196bkGTL","bidder":"DJ7sB85QapWbwSrAhQgU4X4Bx3syysGTUe","vault":"DPLCsQbyTH1L2p5tkFi5geZDnnMf4DxFvj","fee_address":"DDCyH9UkeJ6Kv8Jgz3eNhqZeud196bkGTL","ts":1797000000,"ends_at":1797003600,"inscription":"cdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdi0","outpoint":"cdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcd:0","message_sig":"H2gJnZJNv2TllG6oVOrYi1QXdu16esbiFT+UL56jm/kjDMyk6MuHcROGsn8GuYKsCbSGA5/tIilIjLSHPr4oNMw=","bid_hex":"0100000003eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee000000006a4730440220725d3f100bd2d27e19f6e8cac99f3147cdf8dbda7eba3739326a7f0cb3ad1cf402204959b309a022b816d7b8678c0e9ca319918d285ec28c2aee6e6b2fbc413158180121035f84c922ccf216c3cd652428dd74eef025d07721945a357c69f8682f2cea33d1ffffffffcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcd0000000000ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff010000006a473044022026d5cdae78c697066bf47baad52cb840184320ee4522f2d39962adccdb8aa183022034bd723a937127f4fe4523790a130731139da9d92efa9c23ede0b6ee7a7617fe0121035f84c922ccf216c3cd652428dd74eef025d07721945a357c69f8682f2cea33d1ffffffff05e0c81000000000001976a914c78c1fb3f6eb006569e20c4b17be05799f54db9388ac0046c323000000001976a914587c9bfc87a837a056f716c2f9de891adbc46c9088acc0e1e400000000001976a914587c9bfc87a837a056f716c2f9de891adbc46c9088ac40420f00000000001976a9148e5e102cb0c472b15486dc977ce7706c3211cc2b88ac98fe4405010000001976a9148e5e102cb0c472b15486dc977ce7706c3211cc2b88ac00000000","accept_hex":"0100000003eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee000000006a4730440220725d3f100bd2d27e19f6e8cac99f3147cdf8dbda7eba3739326a7f0cb3ad1cf402204959b309a022b816d7b8678c0e9ca319918d285ec28c2aee6e6b2fbc413158180121035f84c922ccf216c3cd652428dd74eef025d07721945a357c69f8682f2cea33d1ffffffffcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcd000000006b48304502210091c4b0ada11c19261dcb237026b2a2a2f0787cb1a7e5373c532453e7bb6015b20220474863e27e38faaa70a3732d54c595b93cc31abbcea46e217ce46f158de871aa01210284bf7562262bbd6940085748f3be6afa52ae317155181ece31b66351ccffa4b0ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff010000006a473044022026d5cdae78c697066bf47baad52cb840184320ee4522f2d39962adccdb8aa183022034bd723a937127f4fe4523790a130731139da9d92efa9c23ede0b6ee7a7617fe0121035f84c922ccf216c3cd652428dd74eef025d07721945a357c69f8682f2cea33d1ffffffff05e0c81000000000001976a914c78c1fb3f6eb006569e20c4b17be05799f54db9388ac0046c323000000001976a914587c9bfc87a837a056f716c2f9de891adbc46c9088acc0e1e400000000001976a914587c9bfc87a837a056f716c2f9de891adbc46c9088ac40420f00000000001976a9148e5e102cb0c472b15486dc977ce7706c3211cc2b88ac98fe4405010000001976a9148e5e102cb0c472b15486dc977ce7706c3211cc2b88ac00000000","prep":{"txid":"eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee","vout":0,"koinu":"1000000"},"fund":{"txid":"ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff","vout":1,"koinu":"5000000000","inscriptions":false}}''')


def _post(client, path, body):
    return client.post(path, json=body, headers={"X-CSRF-Token": csrf(client)})


def _setup(app, monkeypatch, at=None):
    import store.doginals as D
    _open(app, market_enabled=1, market_fee_address=A["fee_address"])
    app.config["FAKE_INSCRIPTIONS"] = {A["outpoint"]: [A["inscription"]]}
    app.config["FAKE_OUTPUT_ADDRESS"] = {A["outpoint"]: A["seller"]}
    app.config["FAKE_INSCRIPTION_META"] = {A["inscription"]: {"id": A["inscription"], "content_type": "image/png", "value": 100000}}
    coins = [{"txid": A["prep"]["txid"], "vout": 0, "koinu": int(A["prep"]["koinu"])}, {"txid": A["fund"]["txid"], "vout": 1, "koinu": 50 * KOINU}]
    app.config["FAKE_UTXOS"] = {A["bidder"]: coins}
    clock = {"t": A["ts"] + 5}
    monkeypatch.setattr(D, "now", lambda: clock["t"])
    return clock


def _auction(client):
    r = _post(client, "/wallet/api/listings", {"kind": "english", "inscription": A["inscription"], "outpoint": A["outpoint"],
              "seller": A["seller"], "price_koinu": 3 * KOINU, "ts": A["ts"], "ends_at": A["ends_at"],
              "message_sig": A["message_sig"], "value_koinu": 100000})
    assert r.status_code == 200, r.json
    return r.json["listing"]


def test_bid_then_seller_accepts(app, client, monkeypatch):
    _setup(app, monkeypatch)
    lst = _auction(client)
    assert lst["kind"] == "english" and lst["min_bid_koinu"] == 3 * KOINU
    r = _post(client, f"/wallet/api/listings/{lst['id']}/bid", {"hex": A["bid_hex"]})
    assert r.status_code == 200, r.json
    pub = client.get(f"/wallet/api/listing/{lst['id']}").json["listing"]
    assert pub["top_bid_koinu"] == 6 * KOINU and pub["bids"] == 1
    assert pub["min_bid_koinu"] == int(6 * KOINU * 1.05)
    # the same bid again is now below the minimum
    assert _post(client, f"/wallet/api/listings/{lst['id']}/bid", {"hex": A["bid_hex"]}).status_code == 400
    # the seller's completed transaction is recognised as the sale of this auction
    import store.doginals as D
    with app.app_context():
        row, what = D.check_purchase(A["accept_hex"])
        assert what == "sold" and row["public_id"] == lst["id"]
        D.mark_sold(row, "aa" * 32, A["accept_hex"])
        from store.db import query
        assert query("SELECT status FROM doginal_bids", one=True)["status"] == "won"


def test_bids_are_checked(app, client, monkeypatch):
    clock = _setup(app, monkeypatch)
    lst = _auction(client)
    url = f"/wallet/api/listings/{lst['id']}/bid"
    bad = A["bid_hex"][:300] + ("0" if A["bid_hex"][300] != "0" else "1") + A["bid_hex"][301:]
    assert _post(client, url, {"hex": bad}).status_code == 400
    assert _post(client, url, {"hex": A["accept_hex"]}).status_code == 400      # seller input already filled
    app.config["FAKE_UTXOS"] = {A["bidder"]: []}
    r = _post(client, url, {"hex": A["bid_hex"]})
    assert r.status_code == 400 and "spent" in r.json["error"]
    app.config["FAKE_UTXOS"] = {A["bidder"]: [{"txid": A["prep"]["txid"], "vout": 0, "koinu": 1}, {"txid": A["fund"]["txid"], "vout": 1, "koinu": 1}]}
    clock["t"] = A["ends_at"] + 1
    r = _post(client, url, {"hex": A["bid_hex"]})
    assert r.status_code == 400 and "ended" in r.json["error"]


def test_late_bid_extends_the_auction(app, client, monkeypatch):
    clock = _setup(app, monkeypatch)
    lst = _auction(client)
    clock["t"] = A["ends_at"] - 60
    assert _post(client, f"/wallet/api/listings/{lst['id']}/bid", {"hex": A["bid_hex"]}).status_code == 200
    assert client.get(f"/wallet/api/listing/{lst['id']}").json["listing"]["ends_at"] == A["ends_at"] - 60 + 300


def test_market_page_shows_auction_and_verified_collection(app, client, monkeypatch):
    _setup(app, monkeypatch)
    lst = _auction(client)
    with app.app_context():
        from store import collections
        collections.save_collection("execs", "Dogexecutives", "", "{}", A["inscription"])
    page = client.get("/doginals/").data.decode()
    assert "Starting bid" in page and "✓ Dogexecutives" in page and f"#buy={lst['id']}" in page
    assert "Starting bid" in client.get("/doginals/?kind=english").data.decode()
    assert f"#buy={lst['id']}" not in client.get("/doginals/?kind=fixed").data.decode()
