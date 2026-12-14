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
