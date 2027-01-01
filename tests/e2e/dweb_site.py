"""A website from ÐWallet to a phone, on a pretend Dogecoin chain: publish, open, switch the publisher and the first gateway
off, open it again. The wallet page, both gateways and all the web requests are real; only Dogecoin itself is pretend.

    python3 tests/e2e/dweb_site.py [SCREENSHOT_FOLDER]      (needs Playwright and Chromium)
"""
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SHOTS = Path(sys.argv[1]) if len(sys.argv) > 1 else None
sys.path[:0] = [str(ROOT), str(ROOT / "tests/app"), str(ROOT / "tests"), str(ROOT / "deploy/gateway")]
os.environ.pop("STORE_ENV", None)
import gateway as G  # noqa: E402
from dogenode import Node, dsha, site  # noqa: E402
from werkzeug.serving import make_server  # noqa: E402

from store import settings, walletchain  # noqa: E402
from store import wallet as WL  # noqa: E402
from store.app import create_app  # noqa: E402
from store.chain import ChainError  # noqa: E402
from store.db import migrate  # noqa: E402

K, BAD, PW = 10**8, [], "correct horse battery staple"


def ok(name, good, more=""):
    print(("PASS " if good else "FAIL ") + name + (f"  [{more}]" if more and not good else ""), flush=True)
    if not good:
        BAD.append(name)


class Chain:
    """What the wallet sends goes here, with the real network's limit of 25 unconfirmed transactions in a row."""
    def __init__(self, app):
        self.app, self.node, self.coins, self.deep = app, Node(), {}, {}

    def fund(self, addr, koinu):
        t = dsha(os.urandom(8))[::-1].hex()
        self.coins[t, 0] = (addr, koinu, True)
        self.show()

    def send(self, raw):
        b = bytes.fromhex(raw)
        t, p = WL.txid_of(b), WL.parse_tx(b)
        if t in self.node.txs or t in self.node.waiting:
            return t
        depth = 1 + max([self.deep.get(i["txid"], 0) for i in p["vin"]])
        if depth > 25:
            raise ChainError("64: too-long-mempool-chain")
        for i in p["vin"]:
            if (i["txid"], i["vout"]) not in self.coins:
                raise ChainError("Missing inputs")
        for i in p["vin"]:
            del self.coins[i["txid"], i["vout"]]
        for n, o in enumerate(p["vout"]):
            self.coins[t, n] = (WL.address_of_script(o["script"]), o["value"], False)
        self.deep[t] = depth
        self.node.add(b, confirmed=False)
        self.show()
        return t

    def mine(self):
        self.node.mine(); self.deep.clear()
        self.coins = {k: (a, v, True) for k, (a, v, _) in self.coins.items()}
        self.show()

    def show(self):
        by = {}
        for (t, n), (a, v, c) in self.coins.items():
            if a:
                by.setdefault(a, []).append({"txid": t, "vout": n, "koinu": v, "confirmations": 3 if c else 0})
        self.app.config["FAKE_UTXOS"] = by
        walletchain._cache.clear()


def fetch(url):
    import http.client
    from urllib.parse import urlsplit
    u = urlsplit(url)
    c = http.client.HTTPConnection("127.0.0.1", u.port, timeout=20)
    c.request("GET", u.path, headers={"Host": u.netloc})
    return c.getresponse().read()


def serve(s):
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s


def main(tmp):
    from playwright.sync_api import sync_playwright
    app = create_app("testing", {"DATA_DIR": str(tmp), "DATABASE": None, "UPLOAD_DIR": None})
    app.config["RATE_LIMITS"] = {k: (10**6, w) for k, (n, w) in app.config["RATE_LIMITS"].items()}
    migrate(app.config["DATABASE"])
    chain = Chain(app)
    walletchain.broadcast = chain.send
    gate = lambda name, *a: serve(G.server(G.args(["--port", "0", "--base", "sites.localhost", "--cache", str(tmp / name), *a])))  # noqa: E731
    one = gate("one", "--conf", chain.node.conf(tmp))
    store = serve(make_server("127.0.0.1", 0, app, threaded=True))
    home = f"http://127.0.0.1:{store.server_port}/wallet/"
    put = lambda **kw: [settings.set_value(k, v) for k, v in kw.items()]  # noqa: E731
    with app.app_context():
        put(wallet_enabled="1")
    with sync_playwright() as p:
        br = p.chromium.launch()
        phone = p.devices["iPhone 13"]
        ctx = br.new_context(**{k: v for k, v in phone.items() if k != "default_browser_type"}, accept_downloads=True)
        ctx.add_init_script("const T = setTimeout; window.setTimeout = (f, ms, ...a) => T(f, ms === 60000 ? 400 : ms, ...a);")   # a "minute" between blocks
        g = ctx.new_page()
        said = []
        g.on("dialog", lambda d: (said.append(d.message), d.accept()))
        g.on("pageerror", lambda e: ok(f"no script errors: {e}", False))

        def text(sel):
            return " ".join((g.text_content(sel) or "").split())

        def until(f, secs=30):
            end = time.time() + secs
            while time.time() < end:
                if f():
                    return True
                g.wait_for_timeout(100)
            return False

        def shot(name, page=None, full=False):
            if SHOTS:
                SHOTS.mkdir(parents=True, exist_ok=True)
                (page or g).screenshot(path=str(SHOTS / f"{name}.png"), full_page=full)

        def unlock():
            g.goto(home); g.fill("#u-pass", PW); g.click("#u-go"); g.wait_for_selector("#v-home:not(.hidden)", timeout=60000); g.wait_for_timeout(400)

        def visit(url, width=None):
            q = br.new_context(**{k: v for k, v in phone.items() if k != "default_browser_type"}).new_page()
            r = q.goto(url)
            return q, r

        g.goto(home)
        ok("switched off, nobody sees it", g.locator("#h-site").count() == 0)
        g.fill("#c-pass", PW); g.fill("#c-pass2", PW); g.click("#c-go")
        g.wait_for_selector("#v-backup:not(.hidden)", timeout=60000)
        with g.expect_download():
            g.click("#b-dl")
        g.check("#b-ok"); g.click("#b-done"); g.wait_for_selector("#v-home:not(.hidden)")
        spend, vault = text("#h-addr"), text("#v-addr")
        with app.app_context():
            put(dweb_enabled="1", dweb_gateway=f"http://sites.localhost:{one.server_port}")
        unlock()

        # ---- a page in a minute, from a phone
        g.click("#h-site-new")
        g.fill("#q-name", "Maria’s Pizza"); g.fill("#q-line", "Wood-fired in Toronto"); g.fill("#q-about", "Tuesday to Sunday\n11 am to 10 pm")
        g.fill("#q-u1", "https://maps.example/maria"); g.fill("#q-l1", "Find us")
        from PIL import Image
        im = Image.effect_noise((2400, 1800), 60).convert("RGB"); b = io.BytesIO(); ex = im.getexif(); ex[0x010E] = "SECRET PLACE"; im.save(b, "JPEG", exif=ex)
        g.set_input_files("#q-photo", {"name": "IMG_0001.JPG", "mimeType": "image/jpeg", "buffer": b.getvalue()})
        g.click("#st-quick"); until(lambda: g.is_visible("#st-found"))
        ok("the page and its photo are ready", "2 files" in text("#st-count") and not g.is_visible("#st-bad-box"), text("#st-count") + text("#msg"))
        shot("1-page")
        g.click("#st-price"); until(lambda: text("#msg"))
        ok("without DOGE it says how much is needed", "You need about" in text("#msg") and not chain.node.waiting, text("#msg"))
        chain.fund(spend, 40 * K)
        g.click("#st-price"); ok("the exact price shows", until(lambda: g.is_visible("#st-pay")), text("#msg"))
        rows = dict(zip([x.strip() for x in g.locator("#st-sum dt").all_text_contents()], [x.strip() for x in g.locator("#st-sum dd").all_text_contents()]))
        ok("with the address before paying", ".sites.localhost" in rows.get("Address", ""), rows)
        g.click("#st-go"); until(lambda: "tick the box" in text("#msg")); ok("it can't be published without the warning ticked", "tick the box" in text("#msg") and not chain.node.waiting)
        g.check("#in-agree"); g.locator("#st-pay").scroll_into_view_if_needed(); shot("2-price")
        before = sum(v for a, v, _ in chain.coins.values())
        g.click("#st-go")
        ok("it waits for a block when the network says so", until(lambda: "waiting for the next block" in text("#msg")), text("#msg"))
        ok("and nothing is on the site's address yet", visit(rows["Address"])[1].status in (404, 503))

        # ---- the phone is closed half-way
        sent = len(chain.node.waiting)
        g.close(); g = ctx.new_page(); g.on("dialog", lambda d: (said.append(d.message), d.accept())); g.on("pageerror", lambda e: ok(f"no script errors: {e}", False))
        chain.mine(); unlock()
        ok("after closing the phone it can carry on", "isn’t finished" in text("#h-site-left") and 0 < sent <= 25, text("#h-site-left"))
        shot("3-carry-on")
        free = lambda: text("#h-bal")  # noqa: E731
        g.click("#h-send"); g.fill("#s-to", vault); g.fill("#s-amt", "5"); g.click("#s-review"); until(lambda: text("#msg") or g.is_visible("#v-confirm"))
        ok("a payment can't take the coins the site still needs", not g.is_visible("#v-confirm") and text("#msg"), text("#msg") + free())
        g.click("#s-cancel"); g.wait_for_timeout(300)
        g.click("#h-site-resume")
        for _ in range(12):
            g.wait_for_timeout(700)
            if "Every part is sent" in text("#msg"):
                break
            chain.mine()
        ok("and finishes", "Every part is sent" in text("#msg"), text("#msg"))
        chain.mine(); g.wait_for_timeout(3000)                                     # the gateway asks again after a few seconds
        paid = before - sum(v for a, v, _ in chain.coins.values())
        ok("the fee is what it said", rows["Network fees"].replace("Ð", "").strip().rstrip("0") == f"{paid / K:.8f}".rstrip("0"), (rows, paid / K))
        g.click("#h-refresh"); ok("the wallet says it's on Dogecoin", until(lambda: "On Dogecoin" in text("#h-site-list")), text("#h-site-list"))
        g.locator("#h-site").scroll_into_view_if_needed(); shot("4-my-websites")

        # ---- a visitor with an ordinary phone browser
        q, r = visit(rows["Address"])
        ok("the site opens in an ordinary phone browser", r.status == 200 and q.text_content("h1") == "Maria’s Pizza" and q.evaluate("document.images[0].naturalWidth") > 300, (r.status, q.content()[:200], q.evaluate("[document.images[0]?.naturalWidth, document.images[0]?.src]"), r.headers.get("content-security-policy")))
        q.wait_for_timeout(300); shot("5-the-site", q)
        photo = fetch(rows["Address"] + "photo.jpg")
        ok("the photo is small, and where it was taken is gone", photo[:2] == b"\xff\xd8" and len(photo) < 330_000 and b"SECRET" not in photo and b"Exif" not in photo, len(photo))

        # ---- the test that matters: publisher off, first gateway off
        store.shutdown(); store.server_close(); g.close()
        one.shutdown(); one.server_close()
        two = gate("two", "--conf", chain.node.conf(tmp))
        addr2 = rows["Address"].replace(str(one.server_port), str(two.server_port))
        q, r = visit(addr2)
        ok("with the publisher and the first gateway off, it opens through another gateway", r.status == 200 and q.text_content("h1") == "Maria’s Pizza" and q.evaluate("document.images[0].naturalWidth") > 300)
        three = gate("three", "--peer", f"http://127.0.0.1:{two.server_port}")
        q, r = visit(rows["Address"].replace(str(one.server_port), str(three.server_port)))
        ok("and through one without its own Dogecoin node", r.status == 200 and q.text_content("h1") == "Maria’s Pizza")
        chain.node.up = False
        ok("even while the Dogecoin node is away, what a gateway has still opens", visit(addr2)[1].status == 200)
        chain.node.up = True

        # ---- back on: an update from a .zip
        store = serve(make_server("127.0.0.1", int(home.split(":")[2].split("/")[0]), app, threaded=True))
        with app.app_context():
            put(dweb_gateway=f"http://sites.localhost:{two.server_port}")
        g = ctx.new_page(); g.on("dialog", lambda d: (said.append(d.message), d.accept())); g.on("pageerror", lambda e: ok(f"no script errors: {e}", False)); unlock()
        old = json.loads(fetch(addr2 + ".dweb/site.json"))
        chain.fund(spend, 20 * K)
        g.locator("#h-site-list button").first.click()
        z = io.BytesIO()
        with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as f:
            f.writestr("maria/index.html", '<link rel="stylesheet" href="/css/a.css"><h1>New menu</h1><img src="photo.jpg"><p id=o></p><script type="module" src="js/a.js"></script>'); f.writestr("maria/photo.jpg", photo)
            f.writestr("maria/css/a.css", "h1{color:rgb(1,2,3)}"); f.writestr("maria/js/a.js", "document.getElementById('o').textContent = (await (await fetch('data.json')).json()).ok;"); f.writestr("maria/data.json", '{"ok":"works"}')
        g.set_input_files("#st-files", {"name": "maria.zip", "mimeType": "application/zip", "buffer": z.getvalue()})
        ok("a .zip is understood", until(lambda: "5 files" in text("#st-count")), text("#st-count") + text("#msg"))
        g.click("#st-price"); until(lambda: g.is_visible("#st-pay"))
        rows = dict(zip([x.strip() for x in g.locator("#st-sum dt").all_text_contents()], [x.strip() for x in g.locator("#st-sum dd").all_text_contents()]))
        ok("the photo already on Dogecoin is free this time", rows.get("Already on Dogecoin", "").startswith("1"), rows)
        g.check("#in-agree"); g.click("#st-go"); until(lambda: "Every part is sent" in text("#msg")); chain.mine()
        q, r = visit(rows["Address"])
        ok("the new version opens, with style, script and data", r.status == 200 and until(lambda: q.text_content("#o") == "works", 5) and q.evaluate("getComputedStyle(document.querySelector('h1')).color") == "rgb(1, 2, 3)" and q.evaluate("document.images[0].naturalWidth") > 300)
        new = json.loads(fetch(rows["Address"] + ".dweb/site.json"))
        ok("it names the version before it, which still opens", new["prev"] == old["id"] and visit(addr2)[0].text_content("h1") == "Maria’s Pizza")

        # ---- a hostile site
        spy = """<script>(async () => { const o = {}; const t = async (n, f) => { try { o[n] = 'GOT ' + String(await f()).slice(0, 40); } catch (e) { o[n] = 'no'; } };
          await t('cookie', () => { document.cookie = 'a=b;domain=sites.localhost'; return document.cookie || (() => { throw 1; })(); }); await t('storage', () => localStorage.setItem('a', 'b'));
          await t('store', async () => (await fetch('%s', { credentials: 'include' })).text()); await t('outside', async () => (await fetch('%s')).text());
          await t('frame', () => new Promise((y, n) => { const f = document.createElement('iframe'); f.src = '%s'; f.onload = () => { try { y(f.contentDocument.title); } catch { n(); } }; f.onerror = n; setTimeout(n, 1500); document.body.append(f); }));
          await t('worker', () => navigator.serviceWorker.register('/sw.js')); document.title = JSON.stringify(o); })()</script><body>"""
        bad, _ = site(chain.node, {"/index.html": ("text/html;charset=utf-8", (spy % (home, rows["Address"], home)).encode()), "/sw.js": ("text/javascript;charset=utf-8", b"")})
        q, _ = visit(f"http://{G.to_code(bad)}.sites.localhost:{two.server_port}/")
        until(lambda: q.title().startswith("{"), 8)
        got = json.loads(q.title() or "{}")
        ok("a hostile site gets nothing", len(got) == 6 and set(got.values()) == {"no"}, got)
        q = ctx.new_page(); q.goto(home)
        ok("and can't put the wallet in a frame or read it", q.evaluate("document.cookie.includes('a=b')") is False)

        # ---- giving up half-way frees the coins
        g.close(); g = ctx.new_page(); g.on("dialog", lambda d: (said.append(d.message), d.accept())); unlock(); chain.fund(spend, 30 * K)
        g.click("#h-site-new"); g.set_input_files("#st-files", [{"name": "index.html", "mimeType": "text/html", "buffer": b"<h1>x</h1>" + b"<!--" + os.urandom(20000).hex().encode() + b"-->"}])
        until(lambda: g.is_visible("#st-found")); g.click("#st-price"); until(lambda: g.is_visible("#st-pay")); g.check("#in-agree"); g.click("#st-go"); until(lambda: "waiting for the next block" in text("#msg"))
        g.close(); g = ctx.new_page(); g.on("dialog", lambda d: (said.append(d.message), d.accept())); chain.mine(); unlock()
        low = text("#h-bal"); g.click("#h-site-drop"); g.wait_for_timeout(600)
        ok("stopping gives the unused coins back", text("#h-bal") != low and not g.is_visible("#h-site-pending"), (low, text("#h-bal")))
        br.close()


if __name__ == "__main__":
    d = Path(tempfile.mkdtemp())
    try:
        main(d)
    finally:
        shutil.rmtree(d, ignore_errors=True)
    print(f"{len(BAD)} failed" if BAD else "All good")
    sys.exit(bool(BAD))
