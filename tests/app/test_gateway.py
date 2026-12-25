"""The ÐWeb gateway, against pretend Dogecoin nodes over real HTTP."""
import http.client
import json
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "deploy/gateway"), str(ROOT / "tests")]
import gateway as G  # noqa: E402
from dogenode import Node, dsha, inscribe, site  # noqa: E402

HTML = "text/html;charset=utf-8"
FILES = {"/index.html": (HTML, b"<h1>Maria</h1>" * 60), "/menu.html": (HTML, b"menu"), "/shop/index.html": (HTML, b"shop"), "/style.css": ("text/css;charset=utf-8", b"h1{}"),
         "/a.mp3": ("audio/mpeg", bytes(range(256)) * 8)}


@pytest.fixture
def world(tmp_path):
    made = []

    class W:
        def node(self):
            n = Node(); made.append(n.http)
            return n

        def gate(self, node=None, *more, name="g", base="sites.example"):
            a = [*(("--conf", node.conf(tmp_path)) if node else ()), "--port", "0", "--base", base, "--cache", str(tmp_path / f"cache-{name}"), *map(str, more)]
            s = G.server(G.args(a)); made.append(s)
            threading.Thread(target=s.serve_forever, daemon=True).start()
            return s
    yield W()
    for s in made:
        s.shutdown(); s.server_close()


def get(s, path="/", iid=None, host=None, method="GET", **head):
    c = http.client.HTTPConnection("127.0.0.1", s.server_port, timeout=10)
    c.request(method, path, headers={"Host": host or (f"{G.to_code(iid)}.sites.example" if iid else "sites.example"), **{k.replace("_", "-"): v for k, v in head.items()}})
    r = c.getresponse()
    r.body = r.read()
    c.close()
    return r


def test_a_site_opens_with_every_page(world):
    n = world.node()
    s, (iid, _) = world.gate(n), site(n, FILES, title="Maria")
    for path, want in {"/": "/index.html", "/index.html": "/index.html", "/menu": "/menu.html", "/shop/": "/shop/index.html", "/style.css": "/style.css", "/?utm=1": "/index.html"}.items():
        r = get(s, path, iid)
        assert r.status == 200 and r.body == FILES[want][1] and r.headers["Content-Type"] == FILES[want][0], path
    assert (get(s, "/shop", iid).status, get(s, "/shop", iid).headers["Location"]) == (301, "/shop/")
    assert get(s, "/nope", iid).status == 404
    assert get(s, f"/s/{G.to_code(iid)}/menu").body == b"menu"                       # without a wildcard name
    assert get(s, f"/s/{G.to_code(iid)}").headers["Location"] == f"/s/{G.to_code(iid)}/"
    r = get(s, "/", iid, method="HEAD")
    assert r.status == 200 and r.body == b"" and r.headers["Content-Length"] == "840"
    assert get(s, "/", iid, If_None_Match=r.headers["ETag"]).status == 304
    assert get(s, "/.dweb/site.json", iid).body.startswith(b'{"id"')
    assert json.loads(get(s, "/.dweb/health").body) == {"service": "dweb-gateway", "version": G.VERSION, "node": True, "height": 100, "peers": 0, "names": False, "orders": False}


def test_pieces_of_a_file_for_iphones(world):
    n = world.node()
    s, (iid, _) = world.gate(n), site(n, FILES)
    whole = FILES["/a.mp3"][1]
    for ask, a, z in (("bytes=0-1", 0, 1), ("bytes=100-", 100, 2047), ("bytes=-5", 2043, 2047), ("bytes=2040-9999", 2040, 2047)):
        r = get(s, "/a.mp3", iid, Range=ask)
        assert r.status == 206 and r.body == whole[a:z + 1] and r.headers["Content-Range"] == f"bytes {a}-{z}/2048"
    assert get(s, "/a.mp3", iid, Range="bytes=5000-").status == 416
    for odd in ("bytes=-", "bytes=1-2,4-5", "lines=1-2"):
        assert get(s, "/a.mp3", iid, Range=odd).status == 200


def test_sites_are_kept_in_a_box(world):
    n = world.node()
    s = world.gate(n, "--https")
    iid, _ = site(n, {"/index.html": ("text/html\r\nSet-Cookie: a=b", b"x"), "/a.html": (HTML, b"<script>")})
    r = get(s, "/", iid)
    assert r.headers["Content-Type"] == "application/octet-stream" and not r.headers["Set-Cookie"]         # a type can't add headers
    r = get(s, "/a", iid)
    csp = r.headers["Content-Security-Policy"]
    assert "sandbox allow-scripts" in csp and "allow-same-origin" not in csp and "allow-forms" not in csp and "form-action 'none'" in csp and "frame-ancestors 'none'" in csp
    assert f"default-src https://{G.to_code(iid)}.sites.example data: blob: 'unsafe-inline'" in csp and "*" not in csp
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    for bad in ("a.example; script-src *", "x y", "a\tb", "..."[:0] or "a_b"):
        assert get(s, "/", host=bad).status == 400
    assert get(s, "/%ff", iid).status == 400
    for p in ("/..%2f..%2fetc/passwd", "/%2e%2e/%2e%2e/etc/passwd", "/a%00b", "//evil.example/"):
        r = get(s, p, iid)
        assert r.status in (400, 404) and "Location" not in r.headers, p


def test_a_lying_node_or_a_damaged_disk_cant_change_a_site(world, tmp_path):
    n = world.node()
    s, (iid, ids) = world.gate(n), site(n, FILES)
    t = ids["/menu.html"][:64]
    n.lie[t] = n.txs[t].replace(b"menu", b"EVIL")
    assert b"EVIL" not in get(s, "/menu", iid).body and get(s, "/menu", iid).status in (404, 503)
    n.lie.clear()
    s.RequestHandlerClass.gw.missing.clear()
    assert get(s, "/menu", iid).body == b"menu"
    for f in (tmp_path / "cache-g").iterdir():
        f.write_bytes(f.read_bytes().replace(b"menu", b"EVIL"))
    assert get(s, "/menu", iid).body == b"menu"
    # a list whose hash doesn't fit the file
    m = {"p": "dweb", "v": 1, "entry": "/i.html", "map": {"/i.html": ids["/menu.html"]}, "sha256": {"/i.html": "0" * 64}}
    r = get(s, "/", inscribe(n, "application/json", json.dumps(m).encode()))
    assert r.status == 502 and b"menu" not in r.body


def test_not_a_site_not_there_and_not_sure_are_different(world):
    n = world.node()
    s = world.gate(n)
    assert get(s, "/", "ab" * 32 + "i0").status == 404
    assert get(s, "/", inscribe(n, "text/html", b"just a page")).status == 404
    assert get(s, "/", inscribe(n, "text/plain", b'{"p":"dweb"}')).status == 404
    code = G.to_code("ab" * 32 + "i0")
    assert get(s, "/", host=f"{code[:-1]}r.sites.example").status == 404                # the same number written another way
    assert get(s, "/", host="hello.sites.example").status == 200 and get(s, "/x", host="hello.sites.example").status == 404
    iid, _ = site(n, FILES, confirmed=False)
    r = get(s, "/", iid)
    assert r.status == 503 and b"still being written" in r.body
    n.mine()
    assert get(s, "/", iid).status == 200                                              # and it isn't remembered as missing
    n.up = False
    other, _ = site(n, {"/index.html": (HTML, b"new")})
    assert get(s, "/", other).status == 503
    assert get(s, "/", iid).status == 200                                              # what it has still opens
    assert json.loads(get(s, "/.dweb/health").body)["node"] is False


def test_another_gateway_helps_out_but_isnt_trusted(world):
    a, b = world.node(), world.node()
    iid, ids = site(a, FILES)
    ga = world.gate(a, name="a")
    gb = world.gate(b, "--peer", f"http://127.0.0.1:{ga.server_port}", name="b")
    gc = world.gate(None, "--peer", f"http://127.0.0.1:{gb.server_port}", "--peer", f"http://127.0.0.1:{ga.server_port}", name="c")
    assert get(gb, "/menu", iid).body == b"menu" and get(gc, "/menu", iid).body == b"menu"
    # gateways never ask in a circle: b's own node doesn't have it, so b says so to others
    assert get(gb, f"/.dweb/tx/{iid[:64]}").status == 404 and get(ga, f"/.dweb/tx/{iid[:64]}").status == 200
    assert dsha(get(ga, f"/.dweb/tx/{iid[:64]}").body)[::-1].hex() == iid[:64]
    a.up = False
    new, _ = site(a, {"/index.html": (HTML, b"x")})
    assert get(gb, "/", new).status == 503                                             # one source is away: not "no such site"
    a.up = True
    a.lie[ids["/shop/index.html"][:64]] = b"\0" * 200
    assert get(gb, "/shop/", iid).status in (404, 503)


def test_a_liar_doesnt_stop_an_honest_source(world):
    good, liar = world.node(), world.node()
    iid, ids = site(good, FILES)
    for t in good.txs:
        liar.txs[t] = b"\0" * 200
    g, bad = world.gate(good, name="good"), world.gate(liar, name="liar")
    bad.RequestHandlerClass.gw.chain.tx = lambda t, ask_peers=True: (b"\0" * 200, True)       # a dishonest gateway
    first = world.gate(None, "--peer", f"http://127.0.0.1:{bad.server_port}", "--peer", f"http://127.0.0.1:{g.server_port}", name="x")
    assert get(first, "/menu", iid).body == b"menu"
    own = world.gate(liar, "--peer", f"http://127.0.0.1:{g.server_port}", name="y")
    assert get(own, "/menu", iid).body == b"menu"


def test_one_site_has_one_address(world):
    n = world.node()
    s, (iid, _) = world.gate(n), site(n, FILES)
    code = G.to_code(iid)
    twin = code[:-1] + "abcdefghijklmnopqrstuvwxyz234567"["abcdefghijklmnopqrstuvwxyz234567".index(code[-1]) + 1]     # same bytes when read loosely
    assert get(s, "/", host=f"{code}.sites.example").status == 200 and get(s, "/", host=f"{twin}.sites.example").status == 404


def test_the_owner_can_refuse_a_site_or_a_file(world, tmp_path):
    n, f = world.node(), tmp_path / "refuse.txt"
    iid, ids = site(n, FILES)
    f.write_text("# nothing yet\n")
    s = world.gate(n, "--refuse", f)
    assert get(s, "/", iid).status == 200
    f.write_text(f"{ids['/menu.html']}  # stolen picture\n")
    assert get(s, "/menu", iid).status == 451 and get(s, "/", iid).status == 200
    time.sleep(.01); f.write_text(G.to_code(iid) + "\n")
    assert get(s, "/", iid).status == 451
    f.unlink()
    assert get(s, "/", iid).status == 451                                              # a missing list doesn't open the gate


def test_ten_visitors_are_one_rebuild_and_the_cache_stays_small(world, tmp_path):
    n = world.node()
    iid, _ = site(n, {"/index.html": (HTML, b"x" * 30_000)})
    s = world.gate(n)
    out = []
    ts = [threading.Thread(target=lambda: out.append(get(s, "/", iid).status)) for _ in range(10)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert out == [200] * 10 and n.calls.count("getrawtransaction") == len(n.txs)
    k = world.gate(n, "--cache-mb", 0, name="small")
    assert get(k, "/", iid).status == 200 and get(k, "/", iid).status == 200
    assert not list((tmp_path / "cache-small").iterdir())


def test_one_visitor_cant_take_it_all(world):
    n = world.node()
    s, (iid, _) = world.gate(n), site(n, FILES)
    codes = [get(s, "/", iid, X_Real_IP="1.1.1.1").status for _ in range(420)]
    assert 429 in codes and codes[:250] == [200] * 250
    assert get(s, "/", iid, X_Real_IP="2.2.2.2").status == 200


def test_same_code_as_the_store_and_the_same_cases():
    cut = lambda p: (ROOT / p).read_text().split("# --- onchain")[1].split("# --- end onchain")[0]  # noqa: E731
    assert cut("deploy/gateway/gateway.py") == cut("store/onchain.py")
    v = json.loads((ROOT / "tests/vectors/dweb.json").read_text())
    for c in v["sites"]:
        try:
            G.read_site(c["text"].encode()); ok = True
        except ValueError:
            ok = False
        assert ok == c["ok"], c["name"]
    for path, at, move in v["lookups"]["cases"]:
        assert G.find(v["lookups"]["site"], path) == (at, move), path
    for iid, code in v["codes"]:
        assert G.to_code(iid) == code and G.from_code(code) == iid
    with pytest.raises(ValueError):
        G.read_site(b'{"p":"dweb","p":"dweb"}')
    for deep in (b"[" * 100_000, b'{"a":' * 30_000):
        with pytest.raises(ValueError):
            G.read_site(deep)


def test_needs_a_source():
    for a in ([], ["--peer", "ftp://x"], ["--peer", "sites.example"]):
        with pytest.raises(SystemExit):
            G.args(a)


def test_publishing_is_off_until_opened(app, client):
    from store import settings
    from test_wallet import _open
    _open(app)
    assert b'id="h-site"' not in client.get("/wallet/").data
    with app.app_context():
        settings.set_value("dweb_enabled", "1")
        settings.set_value("dweb_gateway", "https://sites.example/")
    assert b'data-gateway="https://sites.example"' in client.get("/wallet/").data
    for bad in ("javascript:alert(1)", "http://sites.example", "https://a.example/x?y", 'https://a"b'):
        with app.app_context():
            settings.set_value("dweb_gateway", bad)
        page = client.get("/wallet/").data
        assert b'data-gateway=""' in page and b'id="h-site"' in page
