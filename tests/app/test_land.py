"""Doge City: parcels from land drops, owners from the chain, only the holder can build, and builds follow the Doginal."""
import json

from conftest import csrf
from signer import address
from test_dogeworld import _api, _login
from test_drops import SPEC, _clean, _parcels, _save, _setup, CREATOR


def test_city_parcels_owners_and_building(app, client, monkeypatch):
    _setup(app, monkeypatch)
    items = _parcels(app)
    assert _save(client, _clean(SPEC), items).status_code == 200
    with app.app_context():
        from store.db import execute
        execute("UPDATE drops SET status='live'")
    buyer = _login(client, 0xB0B)                               # this player signed in with the buyer's address
    holder = {items[0]["inscription"]: address(CREATOR), items[1]["inscription"]: buyer, items[2]["inscription"]: address(0xD0D)}
    for iid, a in holder.items():
        app.config["FAKE_INSCRIPTION_META"][iid]["address"] = a
    import store.land as L
    L._owner.clear()
    c = client.get("/dogeworld/api/city/doge-city").json
    by = {p["x"]: p for p in c["parcels"]}
    assert len(c["parcels"]) == 3 and by[0]["tier"] == "plaza"
    assert by[1]["owner"]["me"] is True and by[2]["owner"]["me"] is False and by[2]["owner"]["name"].startswith(address(0xD0D)[:5])
    # build on my plot; not on someone else's
    ok = _api(client, "/dogeworld/api/city/plot", {"id": items[1]["inscription"], "style": "shop", "color": "#ff8800", "title": "Much <b>Coffee"})
    assert ok.status_code == 200, ok.json
    assert _api(client, "/dogeworld/api/city/plot", {"id": items[2]["inscription"], "style": "shop", "color": "#ff8800"}).status_code == 400
    assert _api(client, "/dogeworld/api/city/plot", {"id": items[1]["inscription"], "style": "castle", "color": "#ff8800"}).status_code == 400
    b = {p["x"]: p for p in client.get("/dogeworld/api/city/doge-city").json["parcels"]}[1]["build"]
    assert b == {"style": "shop", "color": "#ff8800", "title": "Much bCoffee"}
    # sold to someone else: the plot (and the building) follow the Doginal
    app.config["FAKE_INSCRIPTION_META"][items[1]["inscription"]]["address"] = address(0xD0D)
    L._owner.clear()
    p1 = {p["x"]: p for p in client.get("/dogeworld/api/city/doge-city").json["parcels"]}[1]
    assert p1["owner"]["me"] is False and p1["build"]["style"] == "shop"
    assert _api(client, "/dogeworld/api/city/plot", {"id": items[1]["inscription"], "style": "tower", "color": "#ff8800"}).status_code == 400


def test_place_approved_doginals_on_a_plot(app, client, monkeypatch):
    _setup(app, monkeypatch)
    items = _parcels(app)
    assert _save(client, _clean(SPEC), items).status_code == 200
    with app.app_context():
        from store.db import execute
        execute("UPDATE drops SET status='live'")
    me = _login(client, 0xB0C)
    plot = items[1]["inscription"]
    statue, pic, other = "aa" * 32 + "i0", "ab" * 32 + "i0", "ac" * 32 + "i0"
    meta = app.config["FAKE_INSCRIPTION_META"]
    meta[plot]["address"] = me
    meta[statue] = {"id": statue, "content_type": "model/gltf-binary", "address": me}
    meta[pic] = {"id": pic, "content_type": "image/png", "address": me}
    meta[other] = {"id": other, "content_type": "image/png", "address": me}
    app.config["FAKE_UTXOS"] = {me: [{"txid": s[:64], "vout": 0, "koinu": 100000} for s in (statue, pic, other)]}
    app.config["FAKE_INSCRIPTIONS"].update({f"{s[:64]}:0": [s] for s in (statue, pic, other)})
    with app.app_context():
        from store import collections
        collections.save_collection("doge-decor", "Doge Decor", "", "{}", f"{statue} Gold Doge statue\n{pic} Moon poster", use="place")
        collections.save_collection("dogexecs", "DOGExecutives", "", "{}", other, use="wear")
    import store.land as L
    L._owner.clear()
    pl = client.get("/dogeworld/api/city/placeables").json["items"]
    assert {i["id"]: i["kind"] for i in pl} == {statue: "model", pic: "image"}          # wearables aren't placeable
    assert [i["id"] for i in client.get("/dogeworld/api/collectibles").json["items"]] == [other]   # and placeables aren't wearable
    place = lambda body: _api(client, "/dogeworld/api/city/place", body)
    assert place({"parcel": plot, "slot": 4, "item": statue, "size": "large"}).status_code == 200
    assert place({"parcel": plot, "slot": 0, "item": pic}).status_code == 200
    assert place({"parcel": plot, "slot": 1, "item": other}).status_code == 400           # not approved for placing
    assert place({"parcel": items[2]["inscription"], "slot": 1, "item": pic}).status_code == 400   # not my plot
    city = {p["x"]: p for p in client.get("/dogeworld/api/city/doge-city").json["parcels"]}
    assert sorted((i["slot"], i["kind"], i["size"]) for i in city[1]["items"]) == [(0, "image", "medium"), (4, "model", "large")]
    # with a building, items go in the front row; moving an item frees its old spot
    assert _api(client, "/dogeworld/api/city/plot", {"id": plot, "style": "shop", "color": "#ff8800"}).status_code == 200
    assert "front row" in place({"parcel": plot, "slot": 3, "item": pic}).json["error"]
    assert place({"parcel": plot, "slot": 7, "item": pic}).status_code == 200
    city = {p["x"]: p for p in client.get("/dogeworld/api/city/doge-city").json["parcels"]}
    assert sorted(i["slot"] for i in city[1]["items"]) == [4, 7]
    # sold the poster: it disappears from the plot
    meta[pic]["address"] = address(0xD0D)
    L._owner.clear()
    city = {p["x"]: p for p in client.get("/dogeworld/api/city/doge-city").json["parcels"]}
    assert [i["slot"] for i in city[1]["items"]] == [4]
    assert place({"parcel": plot, "slot": 4}).status_code == 200                           # remove
    assert client.get("/dogeworld/api/city/doge-city").json["parcels"][1]["items"] == []
