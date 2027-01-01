"""Shared wallets made by invite: each person joins from their own wallet (proving the key is theirs), 1 to 15
people, a backup key, and edits that move everything to the new form once enough members agree."""
import pytest

from conftest import csrf
from shared_signer import Key
from test_wallet import _open

T0 = 1_800_000_000


def _post(client, path, body):
    return client.post(path, json=body, headers={"X-CSRF-Token": csrf(client)})


@pytest.fixture
def shop(app, client, monkeypatch):
    _open(app)
    import store.treasury as T
    monkeypatch.setattr(T, "now", lambda: T0 + 5)
    return T


def invite(client, key, *, m, n, name="Ðoge Bakery", purpose="business", recovery=None, parent=None, edit_m=None):
    claim = {"action": "treasury.invite", "name": name, "purpose": purpose, "m": m, "n": n, "edit_m": edit_m,
             "recovery": recovery, "parent": parent}
    body = {**{k: v for k, v in claim.items() if k != "action"}, "pub": key.pub, **key.action(claim, T0)}
    return body


def listing(key, ts=T0):
    return {"pub": key.pub, **key.action({"action": "treasury.list", "pub": key.pub}, ts)}


def new_invite(client, key, **kw):
    """The creator makes the invite; signing its terms is also their join."""
    body = invite(client, key, **kw)
    body["member_name"] = "Owner"
    r = _post(client, "/wallet/api/treasury-invites", body).json
    assert r["ok"], r
    return r


def join(client, iid, key, name=""):
    return _post(client, f"/wallet/api/treasury-invites/{iid}/join",
                 {"pub": key.pub, "name": name, **key.action({"action": "treasury.join", "invite": iid, "pub": key.pub}, T0)})


def finish(client, iid, key, address):
    return _post(client, f"/wallet/api/treasury-invites/{iid}/finish",
                 {"pub": key.pub, **key.action({"action": "treasury.finish", "invite": iid, "address": address}, T0)})


def test_invite_join_finish(shop, client):
    a, b, c, outsider = Key(1), Key(2), Key(3), Key(4)
    forged = invite(client, a, m=2, n=3)
    forged["sig"] = outsider.action({"x": 1}, T0)["sig"]
    assert _post(client, "/wallet/api/treasury-invites", forged).status_code == 400
    r = new_invite(client, a, m=2, n=3)
    iid = r["id"]
    assert [x["pub"] for x in r["members"]] == [a.pub] and r["address"] is None
    # a join signed by someone else's key is refused: the key must be the joiner's own
    forged = {"pub": c.pub, **b.action({"action": "treasury.join", "invite": iid, "pub": c.pub}, T0)}
    assert _post(client, f"/wallet/api/treasury-invites/{iid}/join", forged).status_code == 400
    assert join(client, iid, b, "Ana").json["ok"]
    assert finish(client, iid, a, "x").status_code == 400                    # not everyone yet
    r = join(client, iid, c, "Ben").json
    assert r["address"] and r["redeem"]
    assert join(client, iid, outsider).status_code == 400                     # full
    assert shop.build_redeem(2, [a.pub, c.pub, b.pub]).hex() == r["redeem"]   # sorted: any order, same address
    assert finish(client, iid, outsider, r["address"]).status_code == 400    # didn't join
    assert finish(client, iid, b, "D" + r["address"][1:]).status_code == 400  # signed a different address
    t = finish(client, iid, b, r["address"]).json
    assert t["treasury"]
    got = client.get(f"/wallet/api/treasuries/{t['treasury']}").json
    assert got["name"] == "Ðoge Bakery" and got["purpose"] == "business" and (got["m"], got["n"]) == (2, 3)
    assert {m["name"] for m in got["members"]} == {"Owner", "Ana", "Ben"}


def test_one_person_and_a_backup_key(shop, client):
    a, backup = Key(5), Key(6)
    r = new_invite(client, a, m=1, n=1, recovery={"pub": backup.pub, "after": 5_300_000})
    assert r["address"]
    d = shop.read_shared(r["redeem"])
    assert (d["m"], d["n"], d["recovery"]) == (1, 1, (backup.pub, 5_300_000))
    assert finish(client, r["id"], a, r["address"]).json["treasury"]


def test_limits(shop, client):
    a = Key(7)
    for kw in ({"m": 1, "n": 16}, {"m": 2, "n": 14, "recovery": {"pub": Key(8).pub, "after": 9}}, {"m": 3, "n": 2}, {"m": 0, "n": 2},
               {"m": 2, "n": 3, "edit_m": 1}, {"m": 2, "n": 3, "edit_m": 4}):
        body = invite(client, a, **kw)
        assert _post(client, "/wallet/api/treasury-invites", body).status_code == 400, kw
    with pytest.raises(shop.TreasuryError):
        shop.read_shared(shop.build_redeem(1, [Key(i).pub for i in range(20, 36)]).hex())


def test_edit_moves_everything_with_enough_members(shop, client, app):
    from store.doginals import serialize, sighash_all
    from store.doge import _b58decode
    from store.wallet import parse_tx
    a, b, c, d = Key(11), Key(12), Key(13), Key(14)
    r = new_invite(client, a, m=2, n=3, edit_m=3)
    join(client, r["id"], b); r = join(client, r["id"], c).json
    old = finish(client, r["id"], a, r["address"]).json["treasury"]
    old_t = client.get(f"/wallet/api/treasuries/{old}").json
    assert old_t["edit_m"] == 3
    # an outsider can't propose a change
    body = invite(client, d, m=2, n=3, parent=old)
    assert _post(client, "/wallet/api/treasury-invites", body).status_code == 400
    # a member proposes: remove c, add d
    e = new_invite(client, a, m=2, n=3, parent=old)
    join(client, e["id"], b); e = join(client, e["id"], d).json
    new = finish(client, e["id"], d, e["address"]).json["treasury"]
    assert client.get(f"/wallet/api/treasuries/{old}").json["next"]["address"] == e["address"]
    # the move may only pay the new address
    import store.treasury as T
    def unsigned_to(address_script):
        tx = {"version": 1, "locktime": 0, "vin": [{"txid": "ab" * 32, "vout": 0, "script": b"", "sequence": 0xFFFFFFFF}],
              "vout": [{"value": 5 * 10**8, "script": address_script}]}
        return serialize(tx).hex()

    def script_for(address):
        raw = _b58decode(address)
        h = raw[1:21]
        return b"\xa9\x14" + h + b"\x87" if raw[0] == 0x16 else b"\x76\xa9\x14" + h + b"\x88\xac"
    bad = unsigned_to(script_for(a.address))
    good = unsigned_to(script_for(e["address"]))
    prop = lambda u: _post(client, f"/wallet/api/treasuries/{old}/propose",
                           {"unsigned": u, "pub": a.pub, "kind": "move", **a.action({"action": "treasury.propose", "treasury": old_t["address"], "unsigned": u, "kind": "move"}, T0)})
    assert prop(bad).status_code == 400
    p = prop(good).json["proposals"][0]
    assert p["kind"] == "move" and p["needs"] == 3
    tx = parse_tx(bytes.fromhex(good)); redeem = bytes.fromhex(old_t["redeem"])
    sig = lambda k: [k.sign_digest(sighash_all(tx, 0, redeem))]
    for k in (a, b):
        assert _post(client, f"/wallet/api/treasuries/{old}/sign", {"proposal": p["id"], "pub": k.pub, "sigs": sig(k)}).json["ok"]
    # two of three is enough for payments, but this wallet's changes need all three
    r = _post(client, f"/wallet/api/treasuries/{old}/send", {"proposal": p["id"], "hex": good})
    assert r.status_code == 400 and "3 members" in r.json["error"]
    assert _post(client, f"/wallet/api/treasuries/{old}/sign", {"proposal": p["id"], "pub": c.pub, "sigs": sig(c)}).json["ok"]
    with app.app_context():
        T.mark_sent(T.proposal(T.get(old), p["id"]), "cd" * 32)
    moved = client.get(f"/wallet/api/treasuries/{old}").json
    assert moved["moved_to"] == new and moved["next"] is None
    with app.app_context():
        assert T.follow(T.get(old))["id"] == new
    assert prop(good).status_code == 400                                       # the old form takes no more proposals


def test_backup_key_proposes_only_with_the_unlock_time(shop, client):
    from store.doginals import serialize
    a, backup, other = Key(21), Key(22), Key(23)
    r = new_invite(client, a, m=1, n=1, recovery={"pub": backup.pub, "after": 5_300_000})
    tid = finish(client, r["id"], a, r["address"]).json["treasury"]
    t = client.get(f"/wallet/api/treasuries/{tid}").json

    def unsigned(lock):
        return serialize({"version": 1, "locktime": lock, "vin": [{"txid": "ef" * 32, "vout": 1, "script": b"", "sequence": 0xFFFFFFFE}],
                          "vout": [{"value": 10**8, "script": b"\x76\xa9\x14" + bytes(20) + b"\x88\xac"}]}).hex()

    def prop(key, u, kind="recover"):
        return _post(client, f"/wallet/api/treasuries/{tid}/propose",
                     {"unsigned": u, "pub": key.pub, "kind": kind, **key.action({"action": "treasury.propose", "treasury": t["address"], "unsigned": u, "kind": kind}, T0)})
    assert prop(other, unsigned(5_300_000)).status_code == 400                # not the backup key
    assert prop(backup, unsigned(5_299_999)).status_code == 400               # before the unlock time
    assert prop(backup, unsigned(1_900_000_000)).status_code == 400           # a time, not a block height
    ok = prop(backup, unsigned(5_300_000))
    assert ok.json["ok"] and ok.json["proposals"][0]["kind"] == "recover" and ok.json["proposals"][0]["needs"] == 1
    assert prop(backup, unsigned(5_300_001), kind="pay").status_code == 400  # the backup key isn't a member


def test_view_only_page_and_statement(shop, client, app):
    a, b = Key(61), Key(62)
    r = new_invite(client, a, m=2, n=2, name="=Bakery")
    join(client, r["id"], b)
    tid = finish(client, r["id"], a, client.get(f"/wallet/api/treasury-invites/{r['id']}").json["address"]).json["treasury"]
    with app.app_context():
        t = shop.get(tid)
        pid = shop.execute("INSERT INTO treasury_proposals(treasury_id, unsigned_hex, out_koinu, fee_koinu, pays, memo, created_by, created_at, status, txid, kind) "
                           "VALUES (?,?,?,?,?,?,?,?,?,?,?)", (tid, "00", 5 * 10**8, 339000, '[{"address": "DH5yaieqoZN36fDVciNyRueRGvGLR3mr7L", "koinu": 500000000}]',
                                                              "=HYPERLINK(\"x\")", a.pub, T0, "sent", "cd" * 32, "pay")).lastrowid
        shop.execute("INSERT INTO treasury_sigs(proposal_id, pub, sigs, created_at) VALUES (?,?,?,?)", (pid, a.pub, "[]", T0))
    app.config["FAKE_HISTORY"] = {t["address"]: [{"txid": "ab" * 32, "delta_koinu": 20 * 10**8, "confirmations": 9, "time": "2026-12-30T10:00:00Z"},
                                                 {"txid": "cd" * 32, "delta_koinu": -(5 * 10**8 + 339000), "confirmations": 2, "time": "2026-12-31T09:00:00Z"}]}
    app.config["FAKE_UTXOS"] = {t["address"]: [{"txid": "ef" * 32, "vout": 0, "koinu": 15 * 10**8, "confirmations": 2}]}
    page = client.get(f"/wallet/shared/{tid}")
    assert page.status_code == 200 and b"View only" in page.data and b"15" in page.data
    csv_ = client.get(f"/wallet/shared/{tid}/statement.csv")
    assert csv_.headers["Content-Type"].startswith("text/csv")
    lines = csv_.data.decode().strip().splitlines()
    assert lines[0].startswith("date,txid,direction,amount_doge")
    assert "2026-12-30 10:00 UTC" in lines[1] and ",in,20," in lines[1]
    assert ",out,-5.00339," in lines[2] and "DH5yaieqoZN36fDVciNyRueRGvGLR3mr7L" in lines[2] and "Owner" in lines[2]
    assert "'=HYPERLINK" in lines[2]                                           # a memo never runs as a spreadsheet formula
    assert client.get("/wallet/shared/nope").status_code == 404


def test_waiting_for_my_signature(shop, client, app):
    a, b, c = Key(71), Key(72), Key(73)
    r = new_invite(client, a, m=2, n=3)
    join(client, r["id"], b); r = join(client, r["id"], c).json
    tid = finish(client, r["id"], a, r["address"]).json["treasury"]
    with app.app_context():
        pid = shop.execute("INSERT INTO treasury_proposals(treasury_id, unsigned_hex, out_koinu, fee_koinu, pays, memo, created_by, created_at, kind) "
                           "VALUES (?,?,?,?,?,?,?,?,?)", (tid, "00", 7 * 10**8, 1, "[]", "Rent", a.pub, T0, "pay")).lastrowid
        shop.execute("INSERT INTO treasury_sigs(proposal_id, pub, sigs, created_at) VALUES (?,?,?,?)", (pid, a.pub, "[]", T0))
    w = lambda k: _post(client, "/wallet/api/treasuries/waiting", listing(k)).json["items"]
    assert w(a) == []                                                          # Ana already signed
    assert [(x["memo"], x["signed"], x["needs"], x["ready"]) for x in w(b)] == [("Rent", 1, 2, False)]
    with app.app_context():
        shop.execute("INSERT INTO treasury_sigs(proposal_id, pub, sigs, created_at) VALUES (?,?,?,?)", (pid, b.pub, "[]", T0))
    assert [x["ready"] for x in w(a)] == [True] and [x["ready"] for x in w(c)] == [True]
    assert w(Key(74)) == []


def test_daily_wallet_of_a_vault(shop, client, app):
    a, b, c, out = Key(111), Key(112), Key(113), Key(114)
    r = new_invite(client, a, m=2, n=2, name="Vault")
    r = join(client, r["id"], b).json
    vault = finish(client, r["id"], a, r["address"]).json["treasury"]
    body = invite(client, a, m=1, n=2, name="Daily", purpose="daily")
    assert _post(client, "/wallet/api/treasury-invites", body).status_code == 400      # a daily wallet belongs to a vault

    def daily_invite(k, **kw):
        claim = {"action": "treasury.invite", "name": "Daily", "purpose": "daily", "m": 1, "n": 2, "edit_m": None, "recovery": None, "parent": None,
                 "daily_of": vault, "daily_limit": str(kw.get("limit", 50 * 10**8))}
        for f in ("m", "n"):
            if f in kw:
                claim[f] = kw[f]
        b2 = {k2: v for k2, v in claim.items() if k2 != "action"}
        return _post(client, "/wallet/api/treasury-invites", {**b2, "pub": k.pub, **k.action(claim, T0)})
    assert daily_invite(out).status_code == 400                                         # not a vault member
    assert daily_invite(a, m=2).status_code == 400                                      # one signature only
    d = daily_invite(a).json
    assert join(client, d["id"], c).status_code == 400                                  # only the vault's members join
    d = join(client, d["id"], b).json
    daily = finish(client, d["id"], b, d["address"]).json["treasury"]
    v = client.get(f"/wallet/api/treasuries/{vault}").json
    assert v["daily"]["id"] == daily and v["daily"]["limit_koinu"] == 50 * 10**8
    got = client.get(f"/wallet/api/treasuries/{daily}").json
    assert got["vault"] == vault and got["m"] == 1 and got["purpose"] == "daily"
    e = daily_invite(a, n=1).json                                                        # Ana alone: a different address…
    r2 = finish(client, e["id"], a, client.get(f"/wallet/api/treasury-invites/{e['id']}").json["address"])
    assert r2.status_code == 400 and "already has a daily wallet" in r2.json["error"]   # …but one daily wallet per vault


def test_a_shop_gets_paid_into_its_shared_wallet(shop, client, app):
    a, b, mallory = Key(121), Key(122), Key(123)
    r = new_invite(client, a, m=2, n=2, name="Bakery")
    r = join(client, r["id"], b).json
    finish(client, r["id"], a, r["address"])
    with app.app_context():
        uid = shop.execute("INSERT INTO users(email, password_hash, role, created_at, wallet_address) VALUES (?,?,?,?,?)",
                           ("a@example.com", "x", "customer", T0, a.address)).lastrowid
        sid = shop.execute("INSERT INTO sellers(slug, name, receiving_address, owner_user_id, status, created_at) VALUES (?,?,?,?,?,?)",
                           ("bakery", "Bakery shop", a.address, uid, "approved", T0)).lastrowid
    pay = lambda k, addr: _post(client, "/wallet/api/seller-payout", {"pub": k.pub, "address": addr, **k.action({"action": "seller.payout", "address": addr}, T0)})
    assert pay(mallory, r["address"]).status_code == 400                         # no shop signs in with that wallet
    forged = {"pub": a.pub, "address": r["address"], **mallory.action({"action": "seller.payout", "address": r["address"]}, T0)}
    assert _post(client, "/wallet/api/seller-payout", forged).status_code == 400  # signed by someone else
    assert pay(a, "9" + r["address"][1:]).status_code == 400                     # not one of their shared wallets
    assert pay(a, r["address"]).json["shops"] == ["Bakery shop"]
    with app.app_context():
        from store import payments
        assert shop.query("SELECT receiving_address FROM sellers WHERE id=?", (sid,), one=True)["receiving_address"] == r["address"]
        assert payments.is_address(r["address"])
    assert pay(a, a.address).json["ok"]                                          # and back to their own wallet
