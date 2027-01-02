"""A name, a shop and an order, on phone-size screens: get maria.doge while someone tries to copy it, put a shop on Dogecoin,
point the name at it, order from another phone, pay, and read the order. ÐAWG, both gateways, the wallet and every web request
are real; only the Dogecoin network is pretend.

    python3 tests/e2e/names_shop.py PATH_TO_dawg_FOLDER [SCREENSHOT_FOLDER]      (ÐAWG 0.5; needs Rust, Playwright, Chromium)
"""
import io
import json
import shutil
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "tests/e2e"), str(ROOT / "deploy/gateway")]
import gateway as G  # noqa: E402
import wallet_tokens as T  # noqa: E402
from wallet_tokens import BAD, K, Phone, World, ok, script_of  # noqa: E402

from sim import num, push  # noqa: E402


class Town(World):
    def __init__(self, tmp):
        super().__init__(tmp)
        real = self.node.answer

        def answer(m, p):
            r = real(m, p)
            if m == "getrawtransaction" and p[1]:
                t, b = self.node.txs[bytes.fromhex(p[0])[::-1]]
                r["confirmations"] = self.node.blocks[-1].height - b.height + 1 if b else 0
            return r
        self.node.answer = answer
        self.gates = {}

    def gate(self, name, *more, port=0):
        s = G.server(G.args(["--conf", str(self.tmp / "dogecoin.conf"), "--port", str(port), "--base", "sites.localhost", "--cache", str(self.tmp / f"cache-{name}"),
                             "--names", self.url(0), "--wallet", self.home, "--orders", str(self.tmp / f"orders-{name}"), *more]))
        threading.Thread(target=s.serve_forever, daemon=True).start()
        self.gates[name] = s
        return f"http://sites.localhost:{s.server_port}"

    def publish(self):
        super().publish()
        self.app.config["FAKE_HISTORY"] = h = {}
        value = {}
        for b in self.blocks:
            for t in b.txs:
                d = {}
                for v, (n, s) in enumerate(t.outs):
                    value[t.txid, v] = (n, s)
                    d[s] = d.get(s, 0) + n
                for a, v, _ in t.ins:
                    if (a, v) in value:
                        n, s = value[a, v]
                        d[s] = d.get(s, 0) - n
                for s, n in d.items():
                    a = T.WL.address_of_script(s)
                    if a:
                        h.setdefault(a, []).insert(0, {"txid": t.txid[::-1].hex(), "delta_koinu": n, "confirmations": self.blocks[-1].height - b.height + 1, "time": b.time})

    def fresh(self):
        for s in self.gates.values():
            s.RequestHandlerClass.gw.names.known.clear()


def read_code(png):
    import cv2
    import numpy as np
    return cv2.QRCodeDetector().detectAndDecode(cv2.imdecode(np.frombuffer(png, np.uint8), 1))[0]


def main(tmp):
    from playwright.sync_api import sync_playwright
    w = Town(tmp)
    try:
        with sync_playwright() as p:
            play(w, p)
    finally:
        for d in w.dawgs:
            d.kill()
        for s in w.gates.values():
            s.shutdown()


def play(w, p):
    br = p.chromium.launch()
    iphone = {k: v for k, v in p.devices["iPhone 13"].items() if k != "default_browser_type"}
    m = Phone(br, w)
    g = m.pg
    ok("switched off, nobody sees names or orders", not g.locator("#h-names").count() and not g.locator("#h-orders").count())
    two = w.gate("two")
    one = w.gate("one", "--peer", two.replace("sites.localhost", "127.0.0.1"))
    w.set(names_enabled="1", dweb_enabled="1", site_ai_enabled="1", dweb_gateway=one, dweb_more=two, fee_address=T.name_of(b"\x76\xa9\x14" + b"\x77" * 20 + b"\x88\xac"))
    w.mine([w.source([(80 * K, script_of(m.spend))])])

    def again(ph):
        q = ph.pg
        q.goto("about:blank"); q.goto(w.home); q.fill("#u-pass", "correct horse battery staple"); q.click("#u-go"); q.wait_for_selector("#v-home:not(.hidden)", timeout=60000); ph.home()

    def look(ph, name):
        q = ph.pg
        ph.home(); q.click("#h-names-new"); q.fill("#nm-q", name); q.click("#nm-look")
        ph.until(lambda: q.is_visible("#nm-found") or ph.text("#msg"))
        ph.until(lambda: q.is_enabled("#nm-look"))
        return ph.text("#nm-found") if q.is_visible("#nm-found") else ph.text("#msg")
    again(m)

    # ---- a name
    ok("nonsense isn't a name", "Use letters" in look(m, "maria's pizza"))
    t = look(m, "Maria")
    ok("a free name shows its whole price", "maria.doge is free" in t and "Ð 1" in t and "Total" in t, t)
    m.shot("1-name")
    g.click("#nm-get"); m.until(lambda: m.text("#msg"))
    ok("not without the warning ticked", "tick the box" in m.text("#msg") and len(w.sent) == w.seen, m.text("#msg"))
    g.check("#in-agree"); g.click("#nm-get"); m.until(lambda: "Step 1 of 2" in m.text("#msg"))
    ok("the first step is sent", "Step 1 of 2" in m.text("#msg") and len(w.sent) == w.seen + 1, m.text("#msg"))
    ok("and gives nothing away", b"maria".hex() not in w.sent[-1])
    g.evaluate("window.T = 1")
    p0 = T.WL.parse_tx(bytes.fromhex(w.sent[-1]))                  # explorers list a coin before it's in a block
    w.app.config["FAKE_UTXOS"][m.spend].append({"txid": T.WL.txid_of(bytes.fromhex(w.sent[-1])), "vout": 1, "koinu": p0["vout"][1]["value"], "confirmations": 0})
    m.home(); g.wait_for_timeout(600); ok("the second waits for a block", len(w.sent) == w.seen + 1 and "Step 2 follows" in m.text("#h-names-list"), m.text("#h-names-list"))
    w.confirm()
    m.home(); m.until(lambda: len(w.sent) > w.seen)
    ok("then goes out by itself", len(w.sent) == w.seen + 1 and b"maria.doge".hex() in w.sent[-1])
    # Now it's in plain sight. Someone copies it, and a miner puts the copy in an earlier block.
    thief = T.name_of(b"\x76\xa9\x14" + b"\x66" * 20 + b"\x88\xac")
    copy = w.source([(100_000, script_of(thief))], push(b"ord") + num(1) + push(b"text/plain") + num(0) + push(b"maria.doge"))
    w.mine([copy])
    m.home(); ok("for a moment the copy is first", "maria.doge" in m.text("#h-names-list") and "Yours for certain" not in m.text("#h-names-list"))
    w.confirm(); m.home()
    m.until(lambda: "Yours for certain" in m.text("#h-names-list"))
    ok("but the name goes to whoever locked it in first", "maria.doge" in m.text("#h-names-list") and "Yours for certain" in m.text("#h-names-list"), m.text("#h-names-list"))
    ok("and it's in the vault", m.vault in look(m, "maria.doge") or "is yours" in m.text("#nm-h"))
    for _ in range(32):
        w.mine([], wait=False)
    w.caught_up()

    # ---- paying it from another phone
    a = Phone(br, w); again(a)
    w.mine([w.source([(50 * K, script_of(a.spend))])]); a.home()
    q = a.pg
    ok("someone else can't get it", "is taken" in look(a, "maria.doge") and not q.is_visible("#nm-get"))
    a.home(); q.click("#h-send"); q.fill("#s-to", "Maria.doge"); q.fill("#s-amt", "3"); q.click("#s-review"); a.until(lambda: q.is_visible("#v-confirm") or a.text("#msg"))
    ok("paying a name shows the whole address too", f"maria.doge ({m.vault})" in a.text("#cf-sum") and "registered in the last day" in a.text("#cf-warn"), a.text("#cf-sum") + a.text("#cf-warn") + a.text("#msg"))
    a.shot("2-pay-a-name")
    q.click("#cf-go"); a.until(lambda: q.is_visible("#v-done")); w.confirm()
    ok("and the holder gets it", any(n == 3 * K for (n, s, _) in w.coins().values() if s == script_of(m.vault)))
    a.home(); ok("a name nobody has can't be paid", "Nobody has" in a.pay("mario.doge", "3"))

    # ---- a shop
    from PIL import Image
    def jpg(c):
        b = io.BytesIO(); Image.new("RGB", (900, 700), c).save(b, "JPEG"); return {"name": "IMG.JPG", "mimeType": "image/jpeg", "buffer": b.getvalue()}  # noqa: E702
    m.home(); g.click("#h-site-new")
    g.fill("#q-name", "Maria’s Pizza"); g.fill("#q-line", "Wood-fired in Toronto"); g.click("#q-shop summary")
    for i, (n, pr, c) in enumerate((("Margherita", "12.5", "tomato"), ("Garlic bread", "4", "wheat"))):
        g.click("#q-add"); g.fill(f"#g-n{i}", n); g.fill(f"#g-p{i}", pr); g.set_input_files(f"#g-f{i}", jpg(c)); g.wait_for_timeout(300)
    g.fill("#q-ship", "2"); g.check("#q-deliver")
    m.shot("3-products", "#v-site")
    g.click("#st-quick"); m.until(lambda: g.is_visible("#st-found") or m.text("#msg"))
    ok("the shop is ready", "4 files" in m.text("#st-count") and not g.is_visible("#st-bad-box") and not g.is_visible("#st-warn-box"), m.text("#st-count") + m.text("#msg") + m.text("#st-bad") + m.text("#st-warn"))
    g.click("#st-price"); m.until(lambda: g.is_visible("#st-pay") or m.text("#msg"))
    ok("with an exact price", g.is_visible("#st-pay"), m.text("#msg"))

    def publish():
        g.check("#in-agree"); g.click("#st-go")
        m.until(lambda: "Every part is sent" in m.text("#msg") or "waiting" in m.text("#msg"), 60)
        ok("every part is sent", "Every part is sent" in m.text("#msg"), m.text("#msg"))
        w.confirm(); m.home()
    publish()
    site = json.loads(g.evaluate("localStorage.getItem('dsw.notes.v1')"))["sites"][0]

    # ---- the name opens it
    def point(title):
        m.home(); g.locator("#h-names-list button[aria-label='Open maria.doge']").click()
        g.select_option("#nm-site", label=next(x for x in g.locator("#nm-site option").all_text_contents() if x.startswith(title)))
        g.check("#in-agree"); g.click("#nm-site-go"); m.until(lambda: "Step 1 of 2" in m.text("#msg"))
        w.confirm(); m.home(); m.until(lambda: len(w.sent) > w.seen); w.confirm(); m.home(); w.fresh()
        m.until(lambda: "Step" not in m.text("#h-names-list"))
    point("Maria")
    ok("the name points at the shop", "Opens a website" in m.text("#h-names-list"), m.text("#h-names-list"))
    g.locator("#h-names-list button[aria-label='Open maria.doge']").click(); g.fill("#nm-amt", "5"); g.wait_for_timeout(200)
    link = read_code(g.locator("#nm-qr").screenshot())
    ok("its code holds the name, not an address", link == m.text("#nm-tag") == f"{one.replace('sites.', 'maria.doge.sites.')}/.dweb/pay?amount=5", link)
    m.shot("4-name-code")
    c = br.new_context(**iphone); s = c.new_page()
    s.on("pageerror", lambda e: ok(f"no script errors in the shop: {e}", False))
    s.goto(link)
    ok("one scan: open the shop or pay the name", "Open the website" in s.content() and f"dogecoin:{m.vault}?amount=5" in s.content())
    if T.SHOTS:
        s.screenshot(path=str(T.SHOTS / "5-scan.png"))
    s.click("text=Open the website")

    # ---- an order
    def order(s, fail=False):
        s.wait_for_selector("text=Margherita")
        s.click("button[aria-label='Add Margherita']"); s.click("button[aria-label='One more Margherita']"); s.click("button[aria-label='Add Garlic bread']")
        if T.SHOTS and not fail:
            s.screenshot(path=str(T.SHOTS / "6-shop.png"), full_page=True)
        s.click("#co"); s.click("#go")
        ok("it asks for what the shop needs", "Put in your name" in s.text_content("#er"))
        s.fill("#name", "Ann Lee"); s.fill("#contact", "ann@example.com"); s.fill("#address", "1 Queen St, Toronto"); s.fill("#note", "Ring twice"); s.click("#go")
        s.wait_for_selector("#am" if not fail else "text=please don’t pay", timeout=20000)
    ok("the shop opens at the name", s.url.startswith("http://maria.doge.sites.localhost"))
    order(s)
    amount, addr = s.input_value("#am"), s.input_value("#ad")
    ok("then it says exactly what to pay, and where", amount.startswith("31.000") and len(amount) > 6 and addr == m.spend, (amount, addr))
    code = read_code(s.locator("canvas.q").screenshot())
    ok("the payment code reads right", code == f"dogecoin:{addr}?amount={amount}", code)
    if T.SHOTS:
        s.screenshot(path=str(T.SHOTS / "7-pay.png"), full_page=True)
    kept = [f for n in ("one", "two") for f in (w.tmp / f"orders-{n}").glob("*/*")]
    for _ in range(40):
        if len(kept) >= 2:
            break
        s.wait_for_timeout(100); kept = [f for n in ("one", "two") for f in (w.tmp / f"orders-{n}").glob("*/*")]
    ok("both gateways have the order", len(kept) == 2, kept)
    ok("and can't read it", not any(x in f.read_bytes() for f in kept for x in (b"Ann", b"Queen", b"Toronto")))

    # ---- the owner, with the first gateway switched off
    w.gates["one"].shutdown(); w.gates["one"].server_close(); port = w.gates.pop("one").server_port
    m.home(); m.until(lambda: "Ann Lee" in m.text("#h-orders-list"))
    ok("the order arrives even with the shop's own gateway off", "Ann Lee" in m.text("#h-orders-list") and "Not paid yet" in m.text("#h-orders-list"), m.text("#h-orders-list") + m.text("#h-orders-note"))
    n = round(float(amount) * K)
    w.mine([w.source([(n - 1, script_of(m.spend))])]); m.home(); m.until(lambda: "Ann" in m.text("#h-orders-list"))
    ok("nearly the right amount isn't it", "Not paid yet" in m.text("#h-orders-list"))
    w.mine([w.source([(n, script_of(m.spend))])]); m.home(); m.until(lambda: "· Paid" in m.text("#h-orders-list"))
    ok("the exact amount is", "· Paid" in m.text("#h-orders-list"), m.text("#h-orders-list"))
    g.locator("#h-orders-list button").first.click()
    t = m.text("#v-order")
    ok("the owner can read all of it", all(x in t for x in ("2 × Margherita".replace(" M", "M"), "Garlic bread", "Ann Lee", "ann@example.com", "1 Queen St", "Ring twice", "Paid")), t)
    m.shot("8-order", "#v-order")
    store = g.evaluate("JSON.stringify(localStorage)")
    ok("customers' details aren't left open on the phone", "Queen" not in store and "Ann Lee" not in store)
    g.click("#or-done"); g.wait_for_selector("#v-home:not(.hidden)"); m.home()
    ok("done puts it away, also at the gateway", "Ann" not in m.text("#h-orders-list") and not list((w.tmp / "orders-two").glob("*/*")))
    w.gate("one", "--peer", two.replace("sites.localhost", "127.0.0.1"), port=port)
    m.home(); g.wait_for_timeout(800)
    ok("and it doesn't come back", "Ann" not in m.text("#h-orders-list"), m.text("#h-orders-list"))

    # ---- people who try things
    c2 = br.new_context(**iphone); s2 = c2.new_page()
    s2.add_init_script("const F = fetch; window.fetch = async (u, o) => { const r = await F(u, o); if (!String(u).endsWith('shop.json')) return r; const j = await r.json(); j.items.forEach((i) => { i.price = '0.1'; }); return { json: async () => j }; };")
    s2.goto(f"http://maria.doge.sites.localhost:{port}/"); order(s2)
    m.home(); m.until(lambda: "Ann Lee" in m.text("#h-orders-list"))
    ok("an order with made-up prices is pointed out", "Check this one" in m.text("#h-orders-list"), m.text("#h-orders-list"))
    g.locator("#h-orders-list button").first.click(); ok("with what it should have been", "it should be 31 DOGE" in m.text("#or-warn"), m.text("#or-warn")); g.click("#or-done"); g.wait_for_selector("#v-home:not(.hidden)")
    s3 = br.new_context(**iphone).new_page(); s3.route("**/.dweb/order", lambda r: r.fulfill(status=503, json={"ok": False}))
    s3.goto(f"http://maria.doge.sites.localhost:{port}/"); order(s3, fail=True)
    ok("an order that can't be delivered never asks for money", not s3.locator("#am").count())

    # ---- a new price: only what changed is paid for
    m.home(); g.locator("#h-site-list button").filter(has_text="Update").first.click()
    m.until(lambda: "as it is now" in m.text("#msg"))
    ok("the shop comes back to change it", g.input_value("#g-n0") == "Margherita" and g.input_value("#q-ship") == "2" and g.is_checked("#q-deliver"), m.text("#msg"))
    g.fill("#g-p0", "13"); g.click("#st-quick"); m.until(lambda: g.is_visible("#st-found")); g.click("#st-price"); m.until(lambda: g.is_visible("#st-pay"))
    ok("a new price is one small file and the list", "1, and the list" in m.text("#st-sum") and "3, used again" in m.text("#st-sum"), m.text("#st-sum") + m.text("#msg"))
    publish()
    # Point the name at the newest version: it's the first of the two in the list.
    point("Maria"); s.goto(f"http://maria.doge.sites.localhost:{port}/"); s.wait_for_selector("text=Margherita")
    ok("the name shows the new price", "13 DOGE" in s.content(), s.text_content("main"))
    ok("the old version is still at its own address", b"12.5" in w_get(f"{two}/s/{site['code']}/shop.json"))

    # ---- telling DogeAI instead (its AI service is pretend here: it answers with one price the owner never said)
    said = []

    def brain(payload):
        said.append(json.dumps(payload))
        return {"stop_reason": "tool_use", "usage": {}, "content": [{"type": "tool_use", "id": "1", "name": "site", "input": {
            "name": "Bob’s Bikes", "line": "Repairs while you wait", "about": "Open every day", "products": [{"name": "Tune-up", "price": "30", "about": ""}, {"name": "New bell", "price": "7", "about": ""}], "ship": "", "deliver": False, "links": []}}]}
    w.app.config["DOGEAI_TRANSPORT"] = brain
    n = len(w.sent)
    m.home(); g.click("#h-site-new"); g.fill("#ai-say", "Bob's Bikes. Repairs while you wait, open every day. Tune-up 30 DOGE, and I sell bells."); g.set_input_files("#ai-photos", [jpg("navy"), jpg("silver")])
    g.click("#ai-go"); m.until(lambda: m.text("#ai-note") or m.text("#msg"))
    ok("DogeAI fills in the form", g.input_value("#q-name") == "Bob’s Bikes" and g.input_value("#g-p0") == "30" and "you have one" in m.text("#q-items"), m.text("#msg"))
    ok("and leaves out a price nobody gave it", g.input_value("#g-p1") == "" and "needs a price: New bell" in m.text("#ai-note") and "7 DOGE" in m.text("#ai-note"), m.text("#ai-note"))
    ok("photos stay on the phone", len(said) == 1 and "image" not in said[0] and m.spend not in said[0])
    g.click("#st-quick"); m.until(lambda: "New bell" in m.text("#msg")); ok("it can't go on without that price", "put in a price" in m.text("#msg"), m.text("#msg"))
    g.fill("#g-p1", "5"); g.click("#st-quick"); m.until(lambda: g.is_visible("#st-prev"))
    ok("and the owner sees the page before paying", "Bob’s Bikes" in m.text("#st-prev") and "5 DOGE" in m.text("#st-prev") and g.locator("#st-prev img").count() == 2 and len(w.sent) == n, m.text("#msg"))
    m.shot("9-dogeai", "#v-site")

    # ---- giving the name away
    m.home(); m.until(lambda: g.locator("#dg-grid button").count() > 3)
    named = False
    for i in range(g.locator("#dg-grid button").count()):
        g.locator("#dg-grid button").nth(i).click()
        if "This is the name maria.doge" in m.text("#dd-carries"):
            named = True
            break
        g.click("#dd-back"); g.wait_for_selector("#v-home:not(.hidden)"); m.until(lambda: g.locator("#dg-grid button").count() > 3)
    ok("the wallet says which Doginal is the name", named)
    g.fill("#dd-to", a.vault); g.click("#dd-send"); m.until(lambda: g.is_visible("#v-done") or m.text("#msg")); w.confirm(); w.fresh()
    a.home(); a.until(lambda: "maria.doge" in a.text("#h-names-list"))
    ok("whoever gets it has the name, and nothing of the last holder's", "maria.doge" in a.text("#h-names-list") and "No website yet" in a.text("#h-names-list"), a.text("#h-names-list"))
    s = br.new_context(**iphone).new_page(); s.goto(f"http://maria.doge.sites.localhost:{port}/"); ok("so it no longer opens the shop", "no website yet" in s.content(), s.content()[:300] + s.url)
    b = Phone(br, w); again(b); w.mine([w.source([(20 * K, script_of(b.spend))])]); b.home()
    b.pg.evaluate("(v) => { const n = JSON.parse(localStorage.getItem('dsw.notes.v1') || '{}'); n.paidNames = { 'maria.doge': v }; localStorage.setItem('dsw.notes.v1', JSON.stringify(n)); }", m.vault)
    b.pg.click("#h-send"); b.pg.fill("#s-to", "maria.doge"); b.pg.fill("#s-amt", "1"); b.pg.click("#s-review"); b.until(lambda: b.pg.is_visible("#v-confirm"))
    ok("someone who paid it before is warned", "different address than last time" in b.text("#cf-warn") and a.vault in b.text("#cf-sum"), b.text("#cf-warn"))

    # ---- not sure means not shown
    w.dawgs[0].kill(); w.dawgs[0].wait(); T.walletchain._cache.clear(); w.fresh()
    ok("without ÐAWG no name is called free", "can’t be checked" in look(a, "zed.doge") or "can't be checked" in a.text("#msg"), a.text("#msg"))
    s = br.new_context(**iphone).new_page(); s.goto(f"http://maria.doge.sites.localhost:{port}/"); ok("and no name opens", "Not ready yet" in s.content(), s.content()[:300] + s.url)


def w_get(url):
    import http.client
    from urllib.parse import urlsplit
    u = urlsplit(url)
    c = http.client.HTTPConnection("127.0.0.1", u.port, timeout=20)
    c.request("GET", u.path, headers={"Host": u.netloc})
    return c.getresponse().read()


if __name__ == "__main__":
    d = Path(tempfile.mkdtemp())
    try:
        main(d)
    finally:
        shutil.rmtree(d, ignore_errors=True)
    print(f"{len(BAD)} failed" if BAD else "All good")
    sys.exit(bool(BAD))
