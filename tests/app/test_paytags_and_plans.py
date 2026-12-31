"""Pay by name (ÐTags signed by their owner, or by enough members of a shared wallet) and planned payments."""
from shared_signer import Key, canon
from test_shared_wallets import T0, _post, finish, join, new_invite, shop  # noqa: F401  (shop: the fixture)


def claim_msg(tag, address, redeem=None):
    body = {"action": "paytag.claim", "tag": tag, "address": address, **({"redeem": redeem} if redeem else {})}
    return "DOGE-ACTION:v1\n" + canon(body)


def test_a_person_claims_a_name(shop, client):
    a, b = Key(81), Key(82)
    c = lambda tag, k, addr=None: _post(client, "/wallet/api/paytags/claim", {"tag": tag, "address": addr or k.address, "sig": k.sign(claim_msg(tag.lstrip("@").lower(), addr or k.address))})
    assert c("@Doge-Bakery", a).json["ok"]
    got = client.get("/wallet/api/paytags/doge-bakery").json
    assert got["address"] == a.address and got["active"]
    assert c("doge-bakery", b).status_code == 400                             # taken
    assert c("admin", b).status_code == 400 and c("-x-", b).status_code == 400 and c("ab", b).status_code == 400
    forged = _post(client, "/wallet/api/paytags/claim", {"tag": "bens", "address": b.address, "sig": a.sign(claim_msg("bens", b.address))})
    assert forged.status_code == 400                                          # signed by someone else
    for t in ("two", "three"):
        assert c(t, a).json["ok"]
    assert c("four", a).status_code == 400                                     # up to 3 per address
    rel = _post(client, "/wallet/api/paytags/release", {"tag": "two", "sig": a.sign("DOGE-ACTION:v1\n" + canon({"action": "paytag.release", "tag": "two", "address": a.address}))})
    assert rel.json["ok"] and client.get("/wallet/api/paytags/two").status_code == 404


def test_a_shared_wallet_names_itself_and_keeps_the_name_when_it_changes(shop, client, app):
    a, b, c, d = Key(91), Key(92), Key(93), Key(94)
    r = new_invite(client, a, m=2, n=3)
    join(client, r["id"], b); r = join(client, r["id"], c).json
    tid = finish(client, r["id"], a, r["address"]).json["treasury"]
    addr, redeem = r["address"], r["redeem"]
    sign = lambda k, tag, ad, rd: _post(client, "/wallet/api/paytags/claim", {"tag": tag, "address": ad, "redeem": rd, "pub": k.pub, "sig": k.sign(claim_msg(tag, ad, rd))})
    assert sign(d, "bakery", addr, redeem).status_code == 400                  # not a member
    one = sign(a, "bakery", addr, redeem).json
    assert one["ok"] and not one["active"]
    assert client.get("/wallet/api/paytags/bakery").status_code == 404        # doesn't count yet
    assert sign(c, "bakery", addr, redeem).json["active"]
    # the wallet changes form (a, b, d); its new form may take the name over, nobody else can
    e = new_invite(client, a, m=2, n=3, parent=tid)
    join(client, e["id"], b); e = join(client, e["id"], d).json
    new = finish(client, e["id"], a, e["address"]).json["treasury"]
    assert sign(a, "bakery", e["address"], e["redeem"]).status_code == 400   # the old form hasn't moved yet
    with app.app_context():
        shop.execute("UPDATE treasuries SET moved_to=? WHERE id=?", (new, tid))
    sign(a, "bakery", e["address"], e["redeem"])
    assert sign(d, "bakery", e["address"], e["redeem"]).json["active"]
    assert client.get("/wallet/api/paytags/bakery").json["address"] == e["address"]


def test_planned_payments(shop, client, app, monkeypatch):
    from store.doginals import serialize
    from store.doge import _b58decode
    a, b, out = Key(101), Key(102), Key(103)
    r = new_invite(client, a, m=2, n=2)
    r = join(client, r["id"], b).json
    tid = finish(client, r["id"], a, r["address"]).json["treasury"]
    t = client.get(f"/wallet/api/treasuries/{tid}").json
    plan = lambda k, **kw: _post(client, f"/wallet/api/treasuries/{tid}/plan", {**kw, "pub": k.pub, **k.action({"action": "treasury.plan", "treasury": t["address"], **kw}, T0)})
    assert plan(out, to=out.address, koinu="500000000", every="month", memo="Rent").status_code == 400   # not a member
    assert plan(a, to=t["address"], koinu="500000000", every="month", memo="Rent").status_code == 400    # to itself
    assert plan(a, to=out.address, koinu="5", every="month", memo="Rent").status_code == 400             # too small
    assert plan(a, to=out.address, koinu="500000000", every="month", memo="Rent").json["ok"]
    p = client.get(f"/wallet/api/treasuries/{tid}").json["plans"][0]
    assert p["due"] and p["period"] == "2027-01" and p["every"] == "month"

    def unsigned(to, koinu):
        h = _b58decode(to)[1:21]
        return serialize({"version": 1, "locktime": 0, "vin": [{"txid": "ab" * 32, "vout": 0, "script": b"", "sequence": 0xFFFFFFFF}],
                          "vout": [{"value": koinu, "script": b"\x76\xa9\x14" + h + b"\x88\xac"}]}).hex()
    prop = lambda u, **kw: _post(client, f"/wallet/api/treasuries/{tid}/propose",
                                 {"unsigned": u, "pub": a.pub, **kw, **a.action({"action": "treasury.propose", "treasury": t["address"], "unsigned": u}, T0)})
    assert prop(unsigned(out.address, 400_000_000), plan=p["id"]).status_code == 400      # not the planned amount
    assert prop(unsigned(out.address, 500_000_000), plan=p["id"]).json["ok"]
    assert prop(unsigned(out.address, 500_000_000), plan=p["id"]).status_code == 400      # this month's is already proposed
    got = client.get(f"/wallet/api/treasuries/{tid}").json["plans"][0]
    assert not got["due"] and got["status"] == "open"
    monkeypatch.setattr(shop, "now", lambda: T0 + 40 * 86400)                              # next month: due again
    assert client.get(f"/wallet/api/treasuries/{tid}").json["plans"][0]["due"]
    stop = _post(client, f"/wallet/api/treasuries/{tid}/unplan", {"plan": p["id"], "pub": b.pub, **b.action({"action": "treasury.unplan", "treasury": t["address"], "plan": p["id"]}, T0 + 40 * 86400)})
    assert stop.json["ok"] and client.get(f"/wallet/api/treasuries/{tid}").json["plans"] == []
