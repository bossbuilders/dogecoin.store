"""ÐWallet's approval popup in a real browser: the shop can ask for things, and nobody else can, whatever they pretend.

The shop, the wallet and an attacker's website run on three different addresses. Only the block chain is pretend.

    python3 tests/e2e/wallet_connect.py [SCREENSHOT_FOLDER]      (needs Playwright and Chromium)
"""
import json
import os
import socket
import sys
import tempfile
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SHOTS = Path(sys.argv[1]) if len(sys.argv) > 1 else None
sys.path[:0] = [str(ROOT), str(ROOT / "tests/app")]
os.environ.pop("STORE_ENV", None)
from playwright.sync_api import sync_playwright  # noqa: E402

from store import settings  # noqa: E402
from store import wallet as WL  # noqa: E402
from store.app import create_app  # noqa: E402
from store.db import migrate  # noqa: E402

BAD, K, PASS = [], 10**8, "much secure wow 42"
THIEF = "DH5yaieqoZN36fDVciNyRueRGvGLR3mr7L"


def ok(name, good, more=""):
    print(("PASS " if good else "FAIL ") + name + (f"  [{more}]" if more and not good else ""), flush=True)
    if not good:
        BAD.append(name)


def free():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Evil(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        self.send_response(200); self.send_header("Content-Type", "text/html"); self.end_headers()
        self.wfile.write(b"<!doctype html><title>Free DOGE</title><button id=b>Claim</button><script>window.got=[];addEventListener('message',e=>got.push([e.origin,e.data]))</script>")


tmp = Path(tempfile.mkdtemp())
port, evil_port = free(), free()
SHOP, WALLET, EVIL = f"http://localhost:{port}", f"http://127.0.0.1:{port}", f"http://localhost:{evil_port}"
app = create_app("testing", {"DATA_DIR": str(tmp), "DATABASE": None, "UPLOAD_DIR": None, "WALLET_ORIGINS": SHOP})
app.config["RATE_LIMITS"] = {k: (10**6, w) for k, (n, w) in app.config["RATE_LIMITS"].items()}
app.context_processor(lambda: {"dsw_origin": WALLET})                      # in production: https://wallet.dogecoin.store
migrate(app.config["DATABASE"])
with app.app_context():
    settings.set_value("wallet_enabled", "1")
threading.Thread(target=lambda: app.run(port=port, threaded=True, use_reloader=False), daemon=True).start()
threading.Thread(target=HTTPServer(("127.0.0.1", evil_port), Evil).serve_forever, daemon=True).start()
sent = app.config.setdefault("FAKE_BROADCASTS", [])


def title(p):
    return p.locator("#c-title").inner_text()


def until(p, js, seconds=14):
    """The pages forbid eval, which Playwright's own waiting uses."""
    for _ in range(seconds * 10):
        if p.evaluate(js):
            return True
        p.wait_for_timeout(100)
    return False


def refused(p):
    """It must end at 'Not a valid request', with nothing to approve and no site named."""
    return (until(p, "document.querySelector('#c-title').textContent === 'Not a valid request'") and not p.locator("#c-pass").is_visible()
            and "Request from" not in p.locator("body").inner_text() and THIEF not in p.locator("body").inner_text())


with sync_playwright() as pw:
    b = pw.chromium.launch()
    ctx = b.new_context(viewport={"width": 390, "height": 844}, accept_downloads=True)
    errors = []
    ctx.on("weberror", lambda e: errors.append(str(e.error)))

    w = ctx.new_page()
    w.goto(WALLET + "/wallet/")
    w.fill("#c-pass", PASS); w.fill("#c-pass2", PASS)
    ok("the setup page is honest about what a web wallet is", "less safe than a hardware wallet" in w.locator("#v-setup").inner_text())
    if SHOTS:
        w.screenshot(path=str(SHOTS / "setup.png"), full_page=True)
    w.click("#c-go")
    w.wait_for_selector("#v-backup:not(.hidden)", timeout=60_000)
    mine = w.evaluate("Object.keys(localStorage).map(k => localStorage[k]).join(' ').match(/D[1-9A-HJ-NP-Za-km-z]{33}/)[0]")
    app.config["FAKE_UTXOS"] = {mine: [{"txid": f"{i:064x}", "vout": 0, "koinu": 100 * K, "confirmations": 50} for i in range(1, 4)]}
    w.close()

    # --- attacks ---
    def attack(name, script, arg=None, act=None):
        e = ctx.new_page(); e.goto(EVIL)
        with e.expect_popup() as pop:
            e.evaluate(script, arg)
        p = pop.value
        if act:
            act(e, p)
        ok(name, refused(p) and not sent, title(p))
        if SHOTS and name.startswith("a request in the link"):
            p.screenshot(path=str(SHOTS / "refused.png"))
        got = e.evaluate("got")
        ok("  and the other site hears nothing back", got == [], got)
        p.close(); e.close()

    pay = {"id": "x1", "kind": "pay", "to": THIEF, "koinu": str(50 * K), "memo": "Order 1001", "origin": SHOP}
    link = WALLET + "/wallet/connect#" + urllib.parse.quote(json.dumps(pay))
    attack("a request in the link, claiming to be the shop, is refused", "u => { window.open(u) }", link)
    attack("another website that sends the request itself is refused",
           "([u, q]) => { window.p = window.open(u); setInterval(() => p.postMessage({dsw: 1, ask: q}, '*'), 50) }", [WALLET + "/wallet/connect", pay])

    def go_to_shop(e, p):
        e.goto(SHOP + "/account/login")                                    # the window that opened the wallet turns into the real shop
    attack("the attacker's window turning into the real shop asks for nothing", "u => { window.open(u) }", link, act=lambda e, p: go_to_shop(e, p) or e.evaluate("window.got = []"))
    p = ctx.new_page(); p.goto(link)
    ok("a link opened by itself is refused", refused(p) and not sent, title(p)); p.close()

    s = ctx.new_page(); s.goto(SHOP + "/account/login")
    with s.expect_popup() as pop:
        s.evaluate("q => { window.dswAsk(q).then(r => window.r = r, e => window.r = e.message) }", {"kind": "pay", "to": mine, "koinu": str(K)})
    p = pop.value
    p.wait_for_selector("#c-auth:not(.hidden)")
    p.evaluate("q => window.postMessage({dsw: 1, ask: q}, '*')", pay)
    p.wait_for_timeout(500)
    ok("a request that's on screen can't be swapped for another", THIEF not in p.locator("#c-sum").inner_text() and mine in p.locator("#c-sum").inner_text())
    p.click("#c-no")
    until(s, "!!window.r")
    ok("declining tells the shop so", "declined" in s.evaluate("window.r")); s.close()

    # --- the real shop still works ---
    s = ctx.new_page(); s.goto(SHOP + "/account/login")

    def ask(q):
        s.evaluate("window.r = null")
        with s.expect_popup() as pop:
            s.evaluate("q => { window.dswAsk(q).then(r => window.r = r, e => window.r = {error: e.message}) }", q)
        p = pop.value
        p.wait_for_selector("#c-auth:not(.hidden)")
        ok(f"{q['kind']}: the wallet names the site itself", p.locator("#c-from").inner_text() == f"Request from localhost:{port}", p.locator("#c-from").inner_text())
        if SHOTS:
            p.screenshot(path=str(SHOTS / f"{q['kind']}.png"))
        p.fill("#c-pass", PASS); p.click("#c-ok")
        until(s, "!!window.r", 60)
        return s.evaluate("window.r")

    r = ask({"kind": "sign", "message": "hello shop"})
    ok("sign: the signature comes back", r.get("ok") and r["address"] == mine and len(r["signature"]) > 80, r)
    r = ask({"kind": "link", "message": "Link this address to my Dogecoin.Store account (DogeWorld collectibles).\nCode: abcdefgh1234"})
    ok("link: signatures come back", r.get("ok") and len(r["items"]) >= 1, r)
    r = ask({"kind": "pay", "to": THIEF, "koinu": str(12 * K), "memo": "Order 7"})
    tx = WL.parse_tx(bytes.fromhex(sent[0])) if sent else {"vout": []}
    ok("pay: exactly the approved payment goes out", r.get("ok") and len(sent) == 1 and tx["vout"][0]["value"] == 12 * K and WL.address_of_script(tx["vout"][0]["script"]) == THIEF, r)

    s.goto(SHOP + "/account/login")
    with s.expect_popup() as pop:                                          # the real button on the real page
        s.click("[data-dsw=address]")
    p = pop.value
    p.wait_for_selector("#c-auth:not(.hidden)")
    p.fill("#c-pass", PASS)
    with s.expect_navigation():
        p.click("#c-ok")
    ok("the shop's own “Use my ÐWallet” button works", mine in s.content(), s.url)
    ok("no page errors", not errors, errors)
    b.close()

print(f"\n{len(BAD)} failed" if BAD else "\nAll passed")
sys.exit(bool(BAD))
