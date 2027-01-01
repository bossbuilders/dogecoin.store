"""A payout counts when the transaction itself shows the seller sent it, or when the person paid says so."""
import flask
import pytest

from conftest import csrf
from payer import HOUSE, paid, push, signed_by
from shared_signer import Key
from test_other_peoples_things import _owed, team  # noqa: F401

HALF = 50 * 10**8


def _record(sid, txid):
    from store import splits
    return splits.record_payout(sid, txid, None)[1]


def test_someone_elses_payment_isnt_the_sellers(app, team):
    pid, sid, g, ana, bo = team
    for payers in ([Key(301)], [HOUSE, Key(301)], [HOUSE, b"\x51"], [b""]):       # a stranger; partly a stranger; can't tell
        assert _record(sid, paid(app, payers, {ana: HALF}, memo=str(len(payers[-1]) if isinstance(payers[-1], bytes) else len(payers)) + "x")) == "unproven"
    assert _owed(sid) == {ana: HALF, bo: HALF}                                    # none of it counts
    assert _record(sid, paid(app, [HOUSE, HOUSE], {ana: HALF, bo: HALF}, memo="real")) == "proven"
    assert _owed(sid) == {}


def test_only_the_person_paid_can_confirm(app, client, team):
    from store import splits
    from store.db import execute, query
    pid, sid, g, ana, bo = team
    _record(sid, paid(app, [Key(301)], {ana: HALF}))
    row = query("SELECT * FROM split_payouts", one=True)
    with pytest.raises(splits.SplitError):
        splits.confirm_payout(row["id"], bo)
    u = execute("INSERT INTO users(wallet_address, role, created_at) VALUES (?, 'customer', 1)", (bo,)).lastrowid
    v = execute("INSERT INTO users(wallet_address, role, created_at) VALUES (?, 'customer', 1)", (ana,)).lastrowid
    ok = f"/account/earnings/payouts/{row['id']}/confirm"

    def as_user(uid):
        with client.session_transaction() as s:
            s["uid"] = uid
        flask.g.pop("user", None); flask.g.pop("_user", None)                     # the fixture's app context outlives each request
    as_user(u); client.post(ok, data={"_csrf": csrf(client)})
    assert _owed(sid)[ana] == HALF
    as_user(v)
    assert b"Yes, this was my payout" in client.get("/account/earnings").data
    client.post(ok, data={"_csrf": csrf(client)})
    assert _owed(sid) == {bo: HALF}
    assert b"Confirmed by the person paid" in client.get("/account/earnings").data


def test_proof_beats_an_earlier_claim_to_the_same_payment(app, team):
    from store import splits
    from store.db import execute, query
    pid, sid, g, ana, bo = team
    txid = paid(app, [HOUSE], {ana: HALF})
    other = query("SELECT id FROM sellers WHERE is_house=0 LIMIT 1", one=True)
    other = other["id"] if other else execute("INSERT INTO sellers(slug, name, status, created_at) VALUES ('other','Other','approved',1)").lastrowid
    execute("INSERT INTO split_payouts(seller_id, address, amount_koinu, txid, created_at, proof) VALUES (?,?,?,?,1,'unproven')", (other, ana, HALF, txid))
    assert _record(sid, txid) == "proven"
    assert [r["seller_id"] for r in query("SELECT seller_id FROM split_payouts")] == [sid]
    with pytest.raises(splits.SplitError):                                        # and counts once
        _record(sid, txid)


def test_wallets_a_seller_can_pay_from(app, team):
    from store import payoutproof, treasury
    from store.db import execute, query
    a, b, c = Key(311), Key(312), Key(313)
    redeem = treasury.build_redeem(2, [a.pub, b.pub])
    redeem = redeem if isinstance(redeem, str) else redeem.hex()
    shared = treasury.address_of(redeem)
    assert payoutproof.sender(signed_by(a)) == a.address
    assert payoutproof.sender(b"\x00" + push(b"\x30" + bytes(70), b"\x30" + bytes(70), bytes.fromhex(redeem))) == shared
    uid = execute("INSERT INTO users(wallet_address, role, created_at) VALUES (?, 'merchant', 1)", (a.address,)).lastrowid
    seller = {"is_house": 0, "owner_user_id": uid, "receiving_address": c.address}
    assert payoutproof.seller_addresses(seller) == {a.address}                    # an address only typed in isn't proof
    seller["receiving_address"] = shared
    tid = execute("INSERT INTO treasuries(id, address, redeem_hex, m, n, name, created_by, created_at) VALUES ('t',?,?,2,2,'T','x',1)", (shared, redeem)) and "t"
    assert payoutproof.seller_addresses(seller) == {a.address}                    # nor someone else's shared wallet
    execute("INSERT INTO treasury_members(treasury_id, pub, name) VALUES (?,?,'')", (tid, a.pub))
    assert payoutproof.seller_addresses(seller) == {a.address, shared}


def test_a_transaction_that_was_altered_is_refused(app, team):
    from store import chain
    pid, sid, g, ana, bo = team
    txid = paid(app, [Key(301)], {ana: HALF})
    raw = app.config["FAKE_RAW_TXS"][txid]
    app.config["FAKE_RAW_TXS"][txid] = raw.replace(Key(301).pub, HOUSE.pub)        # a source that lies about who paid
    with pytest.raises(chain.ChainError):
        _record(sid, txid)
    assert _owed(sid)[ana] == HALF


def test_earlier_payouts_still_count(app, team):
    from store.db import execute
    pid, sid, g, ana, bo = team
    execute("INSERT INTO split_payouts(seller_id, address, amount_koinu, txid, created_at) VALUES (?,?,?,?,1)", (sid, ana, HALF, "ee" * 32))
    assert _owed(sid) == {bo: HALF}


def test_the_payout_pages_open(app, client, team):
    pid, sid, g, ana, bo = team
    _record(sid, paid(app, [HOUSE], {ana: HALF}))
    from store.db import query
    uid = query("SELECT id FROM users WHERE wallet_address=?", (HOUSE.address,), one=True)["id"]
    with client.session_transaction() as s:
        s["uid"] = uid
    page = client.get("/admin/payouts").get_data(as_text=True)
    assert "Proven on the blockchain" in page and HOUSE.address in page


def test_any_source_will_do_but_none_is_believed(app, monkeypatch):
    """Our own node first, then the explorer. Bytes that don't hash to the transaction's id are ignored, whoever sent them."""
    from store import chain
    txid = paid(app, [HOUSE], {Key(301).address: HALF})
    true = app.config["FAKE_RAW_TXS"][txid]
    lie = true.replace(HOUSE.pub, Key(302).pub)
    app.config.update(CHAIN_ADAPTERS="rpc", DOGE_RPC_URL="http://127.0.0.1:1")
    node, explorer, asked = {"hex": true}, {"hex": true}, []
    monkeypatch.setattr(chain.DogecoinRPC, "_call", lambda self, m, p: node["hex"])

    class R:
        status_code = 200
        def json(self): return explorer
    monkeypatch.setattr(chain.requests, "get", lambda *a, **k: asked.append(1) or R())
    with app.app_context():
        assert chain.raw_tx(txid).hex() == true and not asked
        node["hex"] = lie
        assert chain.raw_tx(txid).hex() == true and asked
        explorer["hex"] = lie
        with pytest.raises(chain.ChainError):
            chain.raw_tx(txid)
