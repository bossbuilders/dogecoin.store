"""Orders at the gateway: only for a real shop, only opened by its owner, never more than there's room for."""
import hashlib
import http.client
import json

from test_gateway import G, site, world  # noqa: F401

SECRET = "5e" * 32
BOX = hashlib.sha256(SECRET.encode()).hexdigest()


def order(box=BOX, c="C" * 60, **kw):
    return {"v": 1, "box": box, "e": "E" * 87, "iv": "I" * 16, "c": c, **kw}


def post(s, path, d, host="sites.example", ip="9.9.9.9", raw=None):
    c = http.client.HTTPConnection("127.0.0.1", s.server_port, timeout=10)
    c.request("POST", path, raw if raw is not None else json.dumps(d), headers={"Host": host, "X-Real-IP": ip})
    r = c.getresponse()
    j = json.loads(r.read())
    c.close()
    return r.status, j


def shop(node, box=BOX, p="dweb-shop"):
    return site(node, {"/index.html": ("text/html", b"x"), "/shop.json": ("application/json", json.dumps({"p": p, "v": 1, "box": box}).encode())})[0]


def test_from_customer_to_owner(world, tmp_path):  # noqa: F811
    n = world.node()
    a = shop(n)
    g = world.gate(n, "--orders", tmp_path / "o")
    s = f"/s/{G.to_code(a)}/.dweb/order"
    st, j = post(g, s, order())
    assert st == 200 and post(g, s, order())[1]["id"] == j["id"]                       # the same one twice is one
    assert post(g, "/.dweb/order", order(c="D" * 60), host=f"{G.to_code(a)}.sites.example")[0] == 200
    got = post(g, "/.dweb/orders", {"secret": SECRET})[1]
    assert [o["order"]["c"][0] for o in got["orders"]] == ["C", "D"] and got["more"] is False
    assert [o["order"]["c"][0] for o in post(g, "/.dweb/orders", {"secret": SECRET, "after": got["orders"][0]["at"]})[1]["orders"]] == ["D"]
    for other in ("00" * 32, BOX):                                                     # knowing the box isn't knowing the secret
        assert post(g, "/.dweb/orders", {"secret": other})[1]["orders"] == [] and post(g, "/.dweb/orders/done", {"secret": other, "ids": [j["id"]]})[1]["gone"] == 0
    assert post(g, "/.dweb/orders/done", {"secret": SECRET, "ids": [j["id"]]})[1]["gone"] == 1
    assert len(post(g, "/.dweb/orders", {"secret": SECRET})[1]["orders"]) == 1


def test_not_everything_is_an_order(world, tmp_path):  # noqa: F811
    n = world.node()
    a, other, plain, odd = shop(n), shop(n, "ab" * 32), site(n, {"/index.html": ("text/html", b"x")})[0], shop(n, p="else")
    (tmp_path / "refuse").write_text(G.to_code(other))
    g = world.gate(n, "--orders", tmp_path / "o", "--refuse", tmp_path / "refuse")
    i = iter(range(10**6))
    send = lambda iid, d=None, **kw: post(g, f"/s/{G.to_code(iid)}/.dweb/order", d, ip=f"1.1.{next(i)}", **kw)[0]  # noqa: E731
    assert send(a, order(box="ab" * 32)) == 400                                        # someone else's box
    assert send(plain, order()) == send(odd, order()) == send("99" * 32 + "i0", order()) == 404
    assert send(other, order(box="ab" * 32)) == 404                                    # this gateway doesn't show that shop
    for bad in (order(x=1), order(v=2), order(box="../../etc"), order(c="<b>" * 20), order(c="C" * 6000), order(e="E"), [], "x", None, {}):
        assert send(a, bad) == 400, bad
    assert send(a, raw=b"\xff\xfe") == 400 and send(a, raw=b"x" * 50_000) == 413
    for path, d in (("/.dweb/orders", {"secret": "../.."}), ("/.dweb/orders", {}), ("/.dweb/orders", []), ("/.dweb/orders/pass", {"site": "x", "order": order()})):
        assert post(g, path, d)[0] == 400
    assert post(g, "/.dweb/orders/pass", {"site": plain, "order": order()})[0] == 404 and post(g, "/.dweb/orders/pass", {"site": a, "order": order()})[0] == 200
    assert post(world.gate(n, name="none"), f"/s/{G.to_code(a)}/.dweb/order", order())[0] == 501


def test_room_and_time(world, tmp_path, monkeypatch):  # noqa: F811
    n = world.node()
    a = shop(n)
    g = world.gate(n, "--orders", tmp_path / "o")
    s = f"/s/{G.to_code(a)}/.dweb/order"
    codes = [post(g, s, order(c=f"{k:060}"))[0] for k in range(14)]
    assert codes[0] == 200 and codes[-1] == 429                                        # one visitor can't flood a shop
    monkeypatch.setattr(G.Orders, "BOX_MOST", len(list((tmp_path / "o").glob("*/*"))))
    assert post(g, s, order(), ip="2.2.2.2")[0] == 503                                 # full: the shop page then says not to pay
    f = next((tmp_path / "o").glob("*/*"))
    f.rename(f.with_name("0000000000001-" + f.name.split("-")[1]))
    o = g.RequestHandlerClass.gw.orders
    o.swept = 0
    assert post(g, s, order(c="Z" * 60), ip="2.2.2.3")[0] == 200                      # adding one sweeps first, so there's room again
    assert not list((tmp_path / "o").glob("*/0000000000001-*"))                        # older than 60 days: gone
    assert not [x for x in (tmp_path / "o").iterdir() if x.name.startswith(".")]
