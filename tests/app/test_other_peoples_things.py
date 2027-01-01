"""What one person must never be able to read or take from another. Each test failed before its fix."""
import json

import pytest

from conftest import csrf
from payer import HOUSE, paid
from shared_signer import Key, canon
from signer import address, sign
from test_drops import CREATOR, SPEC, TS, _clean, _parcels, _save, _setup
from test_paytags_and_plans import claim_msg
from test_shared_wallets import T0, _post, finish, join, listing, new_invite, shop  # noqa: F401


def _shared(client, *keys, m=2, parent=None):
    r = new_invite(client, keys[0], m=m, n=len(keys), parent=parent)
    r = {**r}
    for k in keys[1:]:
        r = join(client, r["id"], k).json
    return finish(client, r["id"], keys[0], r["address"]).json["treasury"], r["address"], r["redeem"]


def _claim(client, tag, key, addr=None, redeem=None):
    body = {"tag": tag, "address": addr or key.address, "sig": key.sign(claim_msg(tag, addr or key.address, redeem))}
    return _post(client, "/wallet/api/paytags/claim", {**body, **({"redeem": redeem, "pub": key.pub} if redeem else {})})


def _owner(client, tag):
    return client.get(f"/wallet/api/paytags/{tag}").json.get("address")


# ---------- shared wallets ----------
def test_a_public_key_alone_doesnt_list_someones_shared_wallets(shop, client):
    a, b, thief = Key(201), Key(202), Key(203)
    tid, *_ = _shared(client, a, b)
    for path in ("", "/waiting"):
        r = client.get(f"/wallet/api/treasuries{path}?pubs={a.pub}")
        assert r.status_code == 410 and tid not in r.get_data(as_text=True)
    mine = lambda body, what="mine": _post(client, f"/wallet/api/treasuries/{what}", body)
    assert [t["id"] for t in mine(listing(a)).json["items"]] == [tid]
    for what in ("mine", "waiting"):
        for body in ({"pub": a.pub}, {**listing(thief), "pub": a.pub}, listing(a, T0 - 3600), {"pub": "zz" * 33, "ts": T0, "sig": "x"}, {}):
            assert mine(body, what).status_code == 403
    assert mine(listing(thief)).json["items"] == []


# ---------- ÐTags ----------
def test_a_name_stays_put_while_a_changed_wallet_signs_for_it(shop, client, app):
    a, b, c, thief = Key(211), Key(212), Key(213), Key(214)
    tid, addr, redeem = _shared(client, a, b)
    _claim(client, "bakery", a, addr, redeem)
    assert _claim(client, "bakery", b, addr, redeem).json["active"]
    new, addr2, redeem2 = _shared(client, a, b, c, parent=tid)
    with app.app_context():
        shop.execute("UPDATE treasuries SET moved_to=? WHERE id=?", (new, tid))
    assert not _claim(client, "bakery", a, addr2, redeem2).json["active"]       # one of two signatures so far
    assert _owner(client, "bakery") == addr
    assert _claim(client, "bakery", thief).status_code == 400 and _owner(client, "bakery") == addr
    pending = client.get(f"/wallet/api/paytags?address={addr2}").json["items"]
    assert [(p["tag"], p["active"], len(p["sigs"])) for p in pending] == [("bakery", False, 1)]
    assert _claim(client, "bakery", c, addr2, redeem2).json["active"] and _owner(client, "bakery") == addr2
    assert client.get(f"/wallet/api/paytags?address={addr2}").json["items"][0]["active"]


def test_one_member_cant_let_the_shared_name_go(shop, client):
    a, b = Key(221), Key(222)
    _, addr, redeem = _shared(client, a, b)
    _claim(client, "bakery", a, addr, redeem); _claim(client, "bakery", b, addr, redeem)
    msg = "DOGE-ACTION:v1\n" + canon({"action": "paytag.release", "tag": "bakery", "address": addr})
    let_go = lambda **kw: _post(client, "/wallet/api/paytags/release", {"tag": "bakery", **kw})
    assert let_go(pub=a.pub, sig=a.sign(msg)).status_code == 400
    assert let_go(sigs={a.pub: a.sign(msg), b.pub: a.sign(msg)}).status_code == 400
    assert _owner(client, "bakery") == addr
    assert let_go(sigs={a.pub: a.sign(msg), b.pub: b.sign(msg)}).json["ok"] and _owner(client, "bakery") is None


def test_claims_under_way_survive_the_update(tmp_path):
    import sqlite3
    from store.db import MIGRATIONS
    con = sqlite3.connect(tmp_path / "x.db")
    con.executescript((MIGRATIONS / "0033_pay_tags.sql").read_text())
    con.executemany("INSERT INTO pay_tags VALUES (?,?,?,?,?,?)", [("one", "D1", None, "{}", 1, 1), ("two", "9x", "aa", '{"k":"s"}', 0, 2)])
    con.executescript((MIGRATIONS / "0035_pay_tag_claims.sql").read_text())
    assert con.execute("SELECT tag, active FROM pay_tags").fetchall() == [("one", 1), ("two", 0)]   # migrations only add
    assert con.execute("SELECT tag, sigs FROM pay_tag_claims").fetchall() == [("two", '{"k":"s"}')]


def test_an_old_half_signed_row_holds_no_name(shop, client, app):
    a = Key(241)
    with app.app_context():
        shop.execute("INSERT INTO pay_tags VALUES ('bakery','9x','aa','{}',0,1)")
    assert _owner(client, "bakery") is None
    assert _claim(client, "bakery", a).json["active"] and _owner(client, "bakery") == a.address


# ---------- drops ----------
def test_a_draft_drop_is_only_for_its_creator(app, client, monkeypatch):
    _setup(app, monkeypatch)
    d = _save(client, _clean(SPEC), _parcels(app)).json["drop"]
    slug, a = d["slug"], address(CREATOR)
    for path in (f"/drops/{slug}", f"/drops/{slug}?preview=1", f"/wallet/api/drops/{slug}", f"/wallet/api/drops/{slug}?code=%C3%90"):
        assert client.get(path).status_code == 404, path
    assert client.get(f"/wallet/api/drops?creator={a}").json["drops"] == []
    from store.drops import message
    ask = lambda priv: client.post("/wallet/api/drops/mine", headers={"X-CSRF-Token": csrf(client)}, json={
        "creator": a, "ts": TS, "sig": sign(priv, message({"action": "drop.list", "creator": a, "ts": TS}))})
    assert ask(0xBAD).status_code == 400
    code = ask(CREATOR).json["drops"][0]["preview"]
    assert code == d["preview"]
    assert client.get(f"/drops/{slug}?preview={code}").status_code == 200
    assert client.get(f"/wallet/api/drops/{slug}?code={code}").json["drop"]["slug"] == slug


# ---------- Ðnode ----------
def test_a_nodes_owner_and_computer_name_arent_public(app, client):
    from store import network, settings
    with app.app_context():
        from store.db import execute
        settings.set_value("network_enabled", "1")
        for n, name in enumerate(("Marys-MacBook.local", "Doge Garage")):
            execute("INSERT INTO network_nodes(public_id, owner_address, name, os, version, created_at) VALUES (?,?,?,?,?,?)",
                    (f"n{n}", address(0xB1), name, "darwin", "1.6.0", 1))
        out = json.dumps([network.public_node(r) for r in network.nodes()])
    page = client.get("/network/").get_data(as_text=True)
    for text in (out, page):
        assert address(0xB1)[:6] not in text and address(0xB1)[-4:] not in text and "Marys" not in text
        assert "Doge Garage" in text


# ---------- signing in ----------
def test_a_copy_of_the_site_on_another_address_cant_pass_our_messages_on(app, client):
    import store.security as S
    app.config.update(ENV="production", PUBLIC_BASE_URL="https://dogecoin.store", WALLET_HOST="wallet.dogecoin.store")
    assert client.post("/network/api/pair", json={}, headers={"Host": "dogecoin.store.evil.example"}).status_code == 421
    r = client.get("/account/login", headers={"Host": "evil.example"})
    assert r.status_code == 302 and r.headers["Location"] == "https://dogecoin.store/"
    for host in ("dogecoin.store", "www.dogecoin.store", "127.0.0.1:5080"):
        assert client.get("/shop", headers={"Host": host}).status_code == 200
        with app.test_request_context("/", headers={"Host": host}):
            assert S.signing_domain() == "dogecoin.store"
    assert client.get("/healthz", headers={"Host": "10.0.0.9"}).status_code == 200


# ---------- ÐTag earnings ----------
@pytest.fixture
def team(app, client):
    """A product whose team group (two members, half each) has earned Ð100."""
    from store import splits
    from store.db import execute, now, query
    from test_store import place_order
    place_order(app, client)
    ctx = app.app_context(); ctx.push()
    item = query("SELECT * FROM order_items", one=True)
    pid = item["product_id"]
    sid = query("SELECT id FROM sellers WHERE is_house=1", one=True)["id"]
    splits.add_group(pid, "Artists", "team", "10")
    g = query("SELECT * FROM split_groups WHERE name='Artists'", one=True)["id"]
    ana, bo = Key(231).address, Key(232).address
    splits.add_member(pid, g, ana); splits.add_member(pid, g, bo)
    execute("INSERT INTO split_allocations(order_id, order_item_id, seller_id, product_id, group_id, group_name, kind, amount_koinu, created_at) "
            "VALUES (?,?,?,?,?,'Artists','team',?,?)", (item["order_id"], item["id"], sid, pid, g, 100 * 10**8, now()))
    yield pid, sid, g, ana, bo
    ctx.pop()


def _owed(sid):
    from store import splits
    return {r["address"]: r["owed"] for r in splits.ledger(sid)[0] if r["owed"]}


@pytest.mark.parametrize("change", ["remove", "add", "delete"])
def test_changing_a_team_doesnt_take_what_someone_already_earned(team, change):
    from store import splits
    from store.db import query
    pid, sid, g, ana, bo = team
    half = 50 * 10**8
    assert _owed(sid) == {ana: half, bo: half}
    if change == "remove":
        splits.remove_member(pid, query("SELECT id FROM split_members WHERE address=?", (ana,), one=True)["id"])
    elif change == "add":
        splits.add_member(pid, g, Key(233).address, weight=1000)
    else:
        splits.delete_group(pid, g)
    assert _owed(sid) == {ana: half, bo: half}


def test_a_payout_must_be_money_sent_for_it(app, team):
    from store import splits
    from store.db import now
    pid, sid, g, ana, bo = team
    half, t = 50 * 10**8, now()
    for when, kw in (("old", {"conf": 9, "seen_at": t - 86400}), ("new", {"conf": 5, "seen_at": t})):   # old money; too new
        txid = paid(app, [HOUSE], {ana: half}, memo=when, **kw)
        with pytest.raises(splits.SplitError):
            splits.record_payout(sid, txid, None)
    txid = paid(app, [HOUSE], {ana: half}, memo="change", seen_at=t)
    app.config["FAKE_CHAIN"][ana][-1]["from_self"] = True                       # Ana's own change
    with pytest.raises(splits.SplitError):
        splits.record_payout(sid, txid, None)
    assert _owed(sid)[ana] == half
    txid = paid(app, [HOUSE], {ana: half}, memo="payout", seen_at=t)
    assert splits.record_payout(sid, txid, None) == ([(ana, half)], "proven")
    assert _owed(sid) == {bo: half}


# ---------- paid actions ----------
def test_one_fee_runs_one_action(app, monkeypatch):
    """A second request that arrives while the first is still running finds the fee used; a failed action gives it back."""
    from store import actionfees
    from store.db import execute, query
    from store.views import dogeworld
    with app.test_request_context("/", method="POST", json={"fee_token": "tok"}):
        uid = execute("INSERT INTO users(wallet_address, role, created_at) VALUES (?, 'customer', 1)", (address(0xB2),)).lastrowid
        u = {"id": uid}
        execute("INSERT INTO action_fees(token, kind, user_id, payload, fee_koinu, address, status, txid, created_at) VALUES ('tok','build',?,'{}',1,'D','paid','t',1)", (uid,))
        monkeypatch.setattr(actionfees, "required", lambda kind: (1, "D"))
        runs = []

        def broken(p, txid):
            raise RuntimeError("the plot changed hands")
        with pytest.raises(RuntimeError):
            dogeworld._paid(u, "build", broken, None)
        assert query("SELECT status FROM action_fees", one=True)["status"] == "paid"

        def run(p, txid):
            runs.append(1)
            assert dogeworld._paid(u, "build", run, None)[1] == 409
        assert dogeworld._paid(u, "build", run, None).json["ok"] and runs == [1]


# ---------- refunds ----------
def test_a_seller_cant_wave_away_a_refund_request(app, monkeypatch):
    from store.orders import TRANSITIONS
    from store.views import sell
    o = {"id": 1, "status": "refund_requested"}
    assert "shipped" in TRANSITIONS["refund_requested"]                         # the store itself still can
    called = []
    monkeypatch.setattr(sell, "query", lambda *a, **k: o)
    monkeypatch.setattr(sell, "_approved_seller", lambda: {"id": 1})
    monkeypatch.setattr(sell.orders, "set_status", lambda *a, **k: called.append(a))
    with app.test_request_context("/sell/orders/X", method="POST", data={"status": "shipped"}):
        assert sell.order.__wrapped__("X").status_code == 302
    assert called == []
