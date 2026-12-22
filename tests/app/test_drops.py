"""Drops: creator-signed specs, land parcels read from their inscriptions, listings that must match the spec,
start-time gating and the public pages."""
import json

from conftest import csrf
from signer import address, sign
from test_wallet import _open, KOINU

CREATOR = 0xC0FFEE
TS = 1797000000


def _parcels(app, n=3, owner=None):
    owner = owner or address(CREATOR)
    items, ins, addr, meta, content = [], {}, {}, {}, {}
    for k in range(n):
        txid = f"{k + 1:02x}" * 32
        iid, op = txid + "i0", f"{txid}:0"
        ins[op], addr[op] = [iid], owner
        meta[iid] = {"id": iid, "content_type": "application/json", "value": 100000}
        content[iid] = ("application/json", json.dumps({"p": "dogeworld", "op": "land", "city": "doge-city", "x": k, "y": 0,
                                                       "tier": "plaza" if k == 0 else "regular"}).encode())
        items.append({"inscription": iid, "outpoint": op})
    app.config.update(FAKE_INSCRIPTIONS=ins, FAKE_OUTPUT_ADDRESS=addr, FAKE_INSCRIPTION_META=meta, FAKE_CONTENT=content)
    return items


def _setup(app, monkeypatch, t=TS):
    import store.doginals as D, store.drops as R
    _open(app, market_enabled=1)
    clock = {"t": t}
    monkeypatch.setattr(D, "now", lambda: clock["t"]); monkeypatch.setattr(R, "now", lambda: clock["t"])
    with app.app_context():                          # Doge City's land is dropped by the house: make the creator an admin
        from store.db import execute
        execute("INSERT OR IGNORE INTO users(wallet_address, role, created_at) VALUES (?, 'admin', 1)", (address(CREATOR),))
    return clock


SPEC = {"name": "Doge City Land", "description": "Season 1 parcels", "kind": "english", "draw": "pick",
        "price_koinu": 100 * KOINU, "duration_secs": 48 * 3600, "per_wallet": 0, "starts_at": TS + 3600, "utility": "land"}


def _save(client, spec, items, slug="", priv=CREATOR, ts=TS):
    from store.drops import message, save_hash
    a = address(priv)
    sig = sign(priv, message({"action": "drop.save", "creator": a, "slug": slug, "hash": save_hash(spec, items), "ts": ts}))
    return client.post("/wallet/api/drops", json={"creator": a, "spec": spec, "items": items, "slug": slug, "ts": ts, "sig": sig},
                       headers={"X-CSRF-Token": csrf(client)})


def _clean(spec):
    from store.drops import clean_spec
    return clean_spec(spec)


def test_land_drop_from_draft_to_live(app, client, monkeypatch):
    clock = _setup(app, monkeypatch)
    items = _parcels(app)
    spec = _clean(SPEC)
    r = _save(client, spec, items)
    assert r.status_code == 200, r.json
    d = r.json["drop"]
    assert d["slug"] == "doge-city-land" and d["phase"] == "draft" and d["supply"] == 3
    assert d["items"][0]["attrs"] == {"city": "doge-city", "x": 0, "y": 0, "tier": "plaza"}
    # edit while draft: the creator changes the starting bid
    spec2 = _clean({**SPEC, "price_koinu": 420 * KOINU})
    assert _save(client, spec2, items, slug="doge-city-land").json["drop"]["price_koinu"] == 420 * KOINU
    # someone else can't edit it
    assert _save(client, spec2, items, slug="doge-city-land", priv=0xBAD).status_code == 400
    # go live: one signed auction listing per parcel, matching the spec
    from store.doginals import listing_message
    a, ends = address(CREATOR), spec2["starts_at"] + spec2["duration_secs"]
    def listing(it, price=420 * KOINU, end=ends):
        msg = listing_message(it["inscription"], it["outpoint"], price, a, TS, "english", {"ends_at": end})
        return {"kind": "english", "inscription": it["inscription"], "outpoint": it["outpoint"], "seller": a, "price_koinu": price,
                "ts": TS, "ends_at": end, "value_koinu": 100000, "message_sig": sign(CREATOR, msg)}
    post = lambda body: client.post("/wallet/api/drops/doge-city-land/listings", json=body, headers={"X-CSRF-Token": csrf(client)})
    assert "match" in post({"listings": [listing(items[0], price=1 * KOINU)]}).json["error"]
    assert "end" in post({"listings": [listing(items[0], end=ends + 60)]}).json["error"]
    r = post({"listings": [listing(i) for i in items]})
    assert r.status_code == 200 and r.json["left"] == 0, r.json
    d = client.get("/wallet/api/drops/doge-city-land").json["drop"]
    assert d["status"] == "live" and d["phase"] == "upcoming" and all(i["listing"] for i in d["items"])
    # live: only the description may change
    assert "only its description" in _save(client, _clean({**SPEC, "price_koinu": 1 * KOINU}), items, slug="doge-city-land").json["error"]
    r = _save(client, _clean({**SPEC, "price_koinu": 420 * KOINU, "description": "Now with a plaza"}), items, slug="doge-city-land")
    assert r.status_code == 200 and r.json["drop"]["description"] == "Now with a plaza"
    # bids wait for the start
    lid = d["items"][0]["listing"]
    r = client.post(f"/wallet/api/listings/{lid}/bid", json={"hex": "00"}, headers={"X-CSRF-Token": csrf(client)})
    assert "hasn't started" in r.json["error"]
    # pages
    page = client.get("/drops/doge-city-land").data.decode()
    assert "land-grid" in page and page.count('class="lc ') == 3 and "lc-prem" in page and f"#buy={lid}" in page
    assert "Doge City Land" in client.get("/drops/").data.decode()
    clock["t"] = TS + 3601
    assert client.get("/wallet/api/drops/doge-city-land").json["drop"]["phase"] == "live"


def test_drop_rules(app, client, monkeypatch):
    _setup(app, monkeypatch)
    items = _parcels(app)
    # not the owner of the parcels
    assert _save(client, _clean(SPEC), items, priv=0xBAD).status_code == 400
    # two parcels on one spot
    app.config["FAKE_CONTENT"][items[1]["inscription"]] = app.config["FAKE_CONTENT"][items[0]["inscription"]]
    assert "same spot" in _save(client, _clean(SPEC), items).json["error"]
    # land drops need land parcels
    app.config["FAKE_CONTENT"][items[1]["inscription"]] = ("image/png", b"x")
    assert "land parcel" in _save(client, _clean(SPEC), items).json["error"]
    # art drops take anything the creator holds
    r = _save(client, _clean({**SPEC, "utility": "art", "kind": "fixed", "draw": "random"}), items)
    assert r.status_code == 200
    # bad signature
    bad = client.post("/wallet/api/drops", json={"creator": address(CREATOR), "spec": SPEC, "items": items, "ts": TS, "sig": "x"},
                      headers={"X-CSRF-Token": csrf(client)})
    assert bad.status_code == 400 and "confirm" in bad.json["error"]
    # draft drops aren't public; the mint needs a live fixed drop
    assert client.get("/drops/" + r.json["drop"]["slug"]).status_code == 404
    with app.test_request_context():
        import store.drops as R
        try:
            R.draw(r.json["drop"]["slug"]); assert False
        except R.DropError as e:
            assert "mint" in str(e)
