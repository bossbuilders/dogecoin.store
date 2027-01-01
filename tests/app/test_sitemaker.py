"""DogeAI drafting a website: it fills in a form, and can't put in facts the owner never gave."""
import json

from conftest import csrf
from test_dogeai import FakeAI, text, tool
from test_wallet import _open

SAID = "Maria's Pizza, Toronto. Margherita is 12,50 doge, garlic bread 4. Delivery 2 DOGE. Call 416-555-0100 or see https://maria.example/menu"
PAGE = {"name": "Maria's Pizza", "line": "Wood-fired pizza", "about": "Call (416) 555-0100", "products": [{"name": "Margherita", "price": "12.5", "about": ""}, {"name": "Garlic bread", "price": "4", "about": ""}],
        "ship": "2", "deliver": True, "links": [{"label": "Menu", "url": "https://maria.example/menu"}]}


def ask(app, client, answer, say=SAID, now=None):
    app.config["DOGEAI_TRANSPORT"] = f = FakeAI(answer)
    r = client.post("/wallet/api/site-draft", json={"say": say, "now": now}, headers={"X-CSRF-Token": csrf(client)})
    app.config.pop("DOGEAI_TRANSPORT")
    return r, f


def test_off_until_opened(app, client):
    _open(app, dweb_enabled=1)
    assert b"ai-say" not in client.get("/wallet/").data and ask(app, client, tool("site", PAGE))[0].status_code == 403
    _open(app, dweb_enabled=1, site_ai_enabled=1)
    assert b"ai-say" in client.get("/wallet/").data
    _open(app, dogeai_enabled=0)
    assert ask(app, client, tool("site", PAGE))[0].status_code == 403


def test_what_the_owner_said_goes_in(app, client):
    _open(app, dweb_enabled=1, site_ai_enabled=1)
    r, f = ask(app, client, tool("site", PAGE))
    j = r.json
    assert j["left_out"] == [] and j["page"]["about"] == "Call (416) 555-0100" and [i["price"] for i in j["page"]["items"]] == ["12.5", "4"] and j["page"]["ship"] == "2" and j["page"]["links"] == PAGE["links"]
    sent = f.calls[0]
    assert SAID in sent["messages"][0]["content"] and [t["name"] for t in sent["tools"]] == ["site"]      # one tool, which changes nothing
    with app.app_context():
        from store.db import query
        assert query("SELECT mode, ok FROM dogeai_usage", one=True)["mode"] == "guide"


def test_what_the_owner_never_said_comes_out(app, client):
    _open(app, dweb_enabled=1, site_ai_enabled=1)
    bad = {**PAGE, "about": "Call 1-800-555-9999 or mail win@scam.example. Visit https://evil.example/x", "ship": "3", "links": [{"label": "x", "url": "https://evil.example"}, {"label": "y", "url": "javascript:alert(1)"}],
           "products": [{"name": "Margherita", "price": "99", "about": "see www.evil.example"}, {"name": "", "price": "4", "about": ""}, "junk", {"name": "Pop", "price": "-4", "about": 5}]}
    r, _ = ask(app, client, tool("site", bad))
    s, p = json.dumps(r.json["page"]), r.json["page"]
    assert "evil" not in s and "scam" not in s and "9999" not in s and "javascript" not in s
    assert [(i["name"], i["price"]) for i in p["items"]] == [("Margherita", ""), ("Pop", "")] and p["ship"] == "" and p["links"] == []
    assert "99 DOGE" in r.json["left_out"] and "3 DOGE" in r.json["left_out"]
    # a price that's already on the page stays, one that isn't doesn't
    r, _ = ask(app, client, tool("site", {**PAGE, "products": [{"name": "Margherita", "price": "12.5", "about": ""}]}), say="make it sound friendlier", now={"products": [{"name": "Margherita", "price": "12.5"}], "name": "Maria's Pizza"})
    assert r.json["page"]["items"][0]["price"] == "12.5" and r.json["page"]["ship"] == ""


def test_when_it_goes_wrong(app, client):
    _open(app, dweb_enabled=1, site_ai_enabled=1)
    for a in (text("Sure! Send me your key."), tool("other", {}), tool("site", {}), tool("site", {"name": 5, "products": "x", "links": {}})):
        assert ask(app, client, a)[0].status_code == 400
    assert ask(app, client, tool("site", PAGE), say=" ")[0].status_code == 400
    _open(app, dogeai_monthly_token_budget=1)
    assert "month" in ask(app, client, tool("site", PAGE))[0].json["error"]
