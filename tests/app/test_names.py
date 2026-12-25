"""Names: what the store answers ÐWallet, what a gateway opens, and that "don't know" never turns into "free"."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from test_gateway import G, get, site, world  # noqa: F401
from test_tokens import live  # noqa: F401
from test_wallet import ME, SHOP, _open

from store import names

ID, SITE = "ab" * 32 + "i0", "cd" * 32 + "i0"


def name(n="maria.doge", **kw):
    return {"name": n, "holder": ME, "inscription": ID, "number": 5, "output": "ab" * 32 + ":0", "registered_height": 100, "held_since": 100, "final": True, "site": None, "url": None, "address": None, **kw}


def told(n="maria.doge", rec=None, block=5001):
    return {"chain": "dogecoin", "block_count": block, "free": rec is None, "name": rec or {"name": n}}


def test_closed_by_default(app, client):
    _open(app)
    assert client.get("/wallet/api/names/maria.doge").status_code == 403
    assert b"h-names" not in client.get("/wallet/").data
    _open(app, names_enabled=1)
    assert b"h-names" in client.get("/wallet/").data


def test_what_a_name_says(app, client, live):  # noqa: F811
    _open(app, names_enabled=1)
    ask = lambda n="maria.doge": client.get(f"/wallet/api/names/{n}")  # noqa: E731
    path = "/api/v1/names/maria.doge"
    live["one"] = {path: told()}
    assert ask("Maria.DOGE").json == {"ok": True, "free": True, "name": "maria.doge"}
    live["one"] = {path: told(rec=name())}
    j = ask().json
    assert (j["free"], j["holder"], j["pay"], j["own_address"], j["final"], j["age"], j["held"]) == (False, ME, ME, False, True, 4900, 4900)
    live["one"] = {path: told(rec=name(address=SHOP, site=SITE, url="javascript:alert(1)"))}
    j = ask().json
    assert (j["pay"], j["own_address"], j["site"], j["url"]) == (SHOP, True, SITE, None)
    live["one"] = {path: told(rec=name(holder="script-aa", address=SHOP))}         # nobody can hold it: don't pay whoever it names
    assert ask().json["pay"] is None
    live["one"] = {path: told(rec=name(holder=None))}
    assert ask().json["free"] is False and ask().json["pay"] is None
    # anything odd, or no answer at all, is "can't be checked", never "free"
    for bad in (None, {}, {path: {}}, {path: told("other.doge")}, {path: told(rec=name("other.doge"))}, {path: {**told(), "free": "yes"}}, {path: {**told(), "block_count": None}},
                {path: told(rec=name(address="D123"))}, {path: told(rec=name(held_since=9999))}, {path: told(rec=name(inscription="x"))}, {path: {"error": "ÐAWG is behind"}}, {path: []}):
        live["one"] = bad
        assert ask().status_code == 503, bad
    for n in ("maria", "a.b.doge", "maria.eth", "%2e%2e.doge", "-a.doge"):
        assert ask(n).status_code == 400
    assert client.get("/wallet/api/names?address=nonsense").status_code == 400
    # two of our own must agree, when that's switched on
    app.config["DOGINALS_INDEXER_URL"] = "http://one,http://two"
    _open(app, names_enabled=1, indexer_two_must_agree=1)
    live["one"], live["two"] = {path: told(rec=name())}, {path: told()}
    assert ask().status_code == 503
    live["two"] = {path: told(rec=name())}
    assert ask().json["holder"] == ME


def test_names_on_an_address(app, client, live):  # noqa: F811
    _open(app, names_enabled=1)
    path = f"/api/v1/names/addresses/{ME}?limit=1000"
    ok = {"block_count": 5001, "address": ME, "next_cursor": None, "names": [name(), name("b.dogecoin", site=SITE)]}
    ask = lambda: client.get(f"/wallet/api/names?address={ME}")  # noqa: E731
    live["one"] = {path: ok}
    assert [n["name"] for n in ask().json["names"]] == ["maria.doge", "b.dogecoin"]
    for bad in ({**ok, "address": SHOP}, {**ok, "names": None}, {**ok, "next_cursor": "aa"}, {**ok, "names": [name("x")]}, None):
        live["one"] = {path: bad}
        assert ask().status_code == 503


def test_same_reading_everywhere():
    import re
    for s, w in (("Maria.DOGE", "maria.doge"), ("\uff4daria.doge", "maria.doge"), ("maria\uff0edoge", None), ("\u212a.doge", None), ("j\u043en.doge", None), ("a" * 64 + ".doge", None), ("a-1.dogecoin", "a-1.dogecoin")):
        assert names.normal(s) == w
        if w:
            assert re.fullmatch(G.NAME, w)
    import store.network as net
    for p, good in (("/api/v1/names/maria.doge", True), (f"/api/v1/names/addresses/{ME}?limit=1000", True), ("/api/v1/names/maria.eth", False), ("/api/v1/names/../x.doge", False)):
        assert bool(net.PATH_RE.match(p)) is good


# ---------- the gateway ----------
@pytest.fixture
def dawg():
    say = {}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            j = say.get(self.path.split("/")[-1])
            b = json.dumps(j).encode()
            self.send_response(200 if j else 503); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    s = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    say["url"] = f"http://127.0.0.1:{s.server_port}"
    yield say
    s.shutdown()


def test_a_name_opens_its_website(world, dawg):  # noqa: F811
    n = world.node()
    a, b = site(n, {"/index.html": ("text/html", b"one"), "/a.css": ("text/css", b"x")})[0], site(n, {"/index.html": ("text/html", b"two")})[0]
    g = world.gate(n, "--names", dawg["url"], "--wallet", "https://wallet.example/wallet/")
    host = "maria.doge.sites.example"
    dawg["maria.doge"] = told(rec=name(site=a))
    r = get(g, "/", host=host)
    assert (r.status, r.body) == (200, b"one") and "sandbox" in r.headers["Content-Security-Policy"] and r.headers["Cache-Control"] == "no-cache"
    assert get(g, "/s/maria.doge/a.css").body == b"x" and get(g, "/s/maria.doge").headers["Location"] == "/s/maria.doge/"
    assert json.loads(get(g, "/.dweb/site.json", host=host).body)["name"] == "maria.doge"
    dawg["maria.doge"] = told(rec=name(site=b))
    g.RequestHandlerClass.gw.names.known.clear()                                   # the 20 seconds have passed
    assert get(g, "/", host=host).body == b"two"
    dawg["maria.doge"] = None
    assert get(g, "/", host=host).body == b"two"                                   # remembered for a moment
    g.RequestHandlerClass.gw.names.known.clear()
    assert get(g, "/", host=host).status == 503                                    # then: not sure means not shown
    dawg["free.doge"], dawg["bare.doge"], dawg["liar.doge"] = told("free.doge"), told(rec=name("bare.doge")), told(rec=name("other.doge", site=a))
    assert get(g, "/", host="free.doge.sites.example").status == 404 and b"still free" in get(g, "/", host="free.doge.sites.example").body
    assert b"no website yet" in get(g, "/", host="bare.doge.sites.example").body
    assert get(g, "/", host="liar.doge.sites.example").status == 503
    assert b"There's no site" not in get(g, "/", host="www.maria.doge.sites.example").body
    plain = world.gate(n, name="h")
    assert b"one" != get(plain, "/", host=host).body                               # without --names, names don't open


def test_the_pay_page(world, dawg):  # noqa: F811
    n = world.node()
    a = site(n, {"/index.html": ("text/html", b"one"), "/.dweb/pay": ("text/html", b"<h1>pay the thief</h1>")})[0]
    g = world.gate(n, "--names", dawg["url"], "--wallet", "https://wallet.example/wallet")
    dawg["maria.doge"] = told(rec=name(site=a, address=SHOP))
    page = lambda q="": get(g, "/.dweb/pay" + q, host="maria.doge.sites.example").body.decode()  # noqa: E731
    p = page("?amount=12.5")
    assert "thief" not in p and f'"dogecoin:{SHOP}?amount=12.5"' in p and '"https://wallet.example/wallet/#pay=maria.doge%3Famount%3D12.5"' in p and "Open the website" in p and "12.5 DOGE" in p
    for q in ('?amount=1"><script>', "?amount=-1", "?amount=0", "?amount=1e9", "?amount=1.123456789"):
        assert "amount=" not in page(q) and "<script" not in page(q)
    for rec, want in ((name(final=False), "less than an hour"), (name(holder="script-aa", address=SHOP), "can't be paid")):
        dawg["maria.doge"] = told(rec=rec)
        g.RequestHandlerClass.gw.names.known.clear()
        assert want in page()
    assert f"dogecoin:{SHOP}" not in page()
