"""Inscribing in a real phone-size browser: the price, the time, the warning, and what really goes out. Only the block chain is pretend.

    python3 tests/e2e/inscribe.py [SCREENSHOT_FOLDER]      (needs Playwright and Chromium)
"""
import os
import re
import socket
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SHOTS = Path(sys.argv[1]) if len(sys.argv) > 1 else None
sys.path[:0] = [str(ROOT)]
os.environ.pop("STORE_ENV", None)
from playwright.sync_api import sync_playwright  # noqa: E402

from store import onchain, settings, walletchain  # noqa: E402
from store import wallet as WL  # noqa: E402
from store.app import create_app  # noqa: E402
from store.chain import ChainError  # noqa: E402
from store.db import migrate, query  # noqa: E402

BAD, K, PASS, FEE = [], 10**8, "much secure wow 42", "DH5yaieqoZN36fDVciNyRueRGvGLR3mr7L"


def ok(name, good, more=""):
    print(("PASS " if good else "FAIL ") + name + (f"  [{more}]" if more != "" and not good else ""), flush=True)
    if not good:
        BAD.append(name)


with socket.socket() as s:
    s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]
app = create_app("testing", {"DATA_DIR": tempfile.mkdtemp(), "DATABASE": None, "UPLOAD_DIR": None})
app.config["RATE_LIMITS"] = {k: (10**6, w) for k, (n, w) in app.config["RATE_LIMITS"].items()}
migrate(app.config["DATABASE"])


def put(**kw):
    with app.app_context():
        for k, v in kw.items():
            settings.set_value(k, v)


def rows():
    with app.app_context():
        return [dict(r) for r in query("SELECT * FROM inscriptions ORDER BY rowid")]


put(wallet_enabled="1", fee_address=FEE)
sent, block = app.config.setdefault("FAKE_BROADCASTS", []), {"room": 24, "limit": False}
real = walletchain.broadcast


def broadcast(h):                                            # like a node: 24 in a row, then the next block has to come
    if block["limit"]:
        if block["room"] == 0:
            block["room"] = 24
            raise ChainError("too-long-mempool-chain")
        block["room"] -= 1
    return real(h)


walletchain.broadcast = broadcast
threading.Thread(target=lambda: app.run(port=port, threaded=True, use_reloader=False), daemon=True).start()

with sync_playwright() as pw:
    b = pw.chromium.launch()

    def phone(locale):
        ctx = b.new_context(viewport={"width": 390, "height": 844}, locale=locale, accept_downloads=True)
        p, errors, asked = ctx.new_page(), [], []
        p.on("pageerror", lambda e: errors.append(str(e)))
        p.on("dialog", lambda d: (asked.append(d.message), d.accept() if p.say else d.dismiss()))
        p.say, p.errors, p.asked = True, errors, asked
        p.add_init_script("const st = window.setTimeout; window.setTimeout = (f, ms, ...a) => st(f, ms >= 60000 && ms < 100000 ? 700 : ms, ...a);")      # a block a second
        p.goto(f"http://127.0.0.1:{port}/wallet/")
        p.fill("#c-pass", PASS); p.fill("#c-pass2", PASS); p.click("#c-go")
        p.wait_for_selector("#v-backup:not(.hidden)", timeout=60_000)
        with p.expect_download():
            p.click("#b-dl")
        p.check("#b-ok"); p.click("#b-done")
        p.wait_for_selector("#v-home:not(.hidden)", timeout=30_000)
        mine = p.evaluate("Object.keys(localStorage).map(k => localStorage[k]).join(' ').match(/D[1-9A-HJ-NP-Za-km-z]{33}/)[0]")
        app.config.setdefault("FAKE_UTXOS", {})[mine] = [{"txid": f"{i + port * 1000:064x}", "vout": 0, "koinu": 40 * K, "confirmations": 50} for i in range(1, 9)]
        return p

    def pick(p, *files):
        p.set_input_files("#in-files", [{"name": n, "mimeType": t, "buffer": d} for n, t, d in files])
        p.wait_for_selector("#in-sum dd")
        return p.locator("#in-sum").inner_text()

    def go(p, wait="Done."):
        sent.clear(); p.asked.clear(); p.evaluate("document.querySelector('#msg').textContent = ''")
        p.click("#in-go")
        for _ in range(600):
            t = p.locator("#msg").inner_text()
            if t.startswith(wait):
                break
            p.wait_for_timeout(100)
        return t

    def shot(p, name):
        if SHOTS:
            p.screenshot(path=str(SHOTS / f"{name}.png"), full_page=True)

    p = phone("en-CA")
    p.click("#h-inscribe")
    ok("the price list shows", "Up to 30 KB: Ð1.50, network fee included" in p.locator("#in-prices").inner_text(), p.locator("#in-prices").inner_text())
    ok("English warning for an English phone", p.locator("#in-notice-en").is_visible() and not p.locator("#in-notice-fr").is_visible())
    ok("the button is off until the box is ticked", p.locator("#in-go").is_disabled() and not p.locator("#in-agree").is_checked())
    t = pick(p, ("dog.png", "image/png", os.urandom(25_000)))
    ok("price and split before anything is signed", "Ð 1.5, network fee included" in t and "to the Dogecoin network" in t and "to Dogecoin.Store" in t, t)
    ok("a small file shows a time too", "About 1 minute," in t, t)
    shot(p, "inscribe-en")
    p.check("#in-agree")
    ok("ticking switches the button on", p.locator("#in-go").is_enabled())
    pick(p, ("cat.png", "image/png", os.urandom(26_000)))
    ok("another file needs another tick", p.locator("#in-go").is_disabled())
    p.check("#in-agree")
    p.say = False; p.click("#in-go"); p.wait_for_timeout(800)
    ok("saying no at the end sends nothing", len(p.asked) == 1 and not sent and rows() == [], p.asked)
    p.say = True; said = go(p)
    ok("done", said.startswith("Done."), said)
    ok("the last question names the price and who gets it", "Ð 1.5 in total, network fee included" in p.asked[0] and "to Dogecoin.Store" in p.asked[0], p.asked)
    r = rows()[-1]
    fees = [o["value"] for o in WL.parse_tx(bytes.fromhex(sent[0]))["vout"] if WL.address_of_script(o["script"]) == FEE]
    change = WL.parse_tx(bytes.fromhex(sent[-1]))["vout"][1]["value"]
    ok("exactly DOGE 1.50 left the wallet", 40 * K - change == 150_000_000, 40 * K - change)
    ok("the rest reached the fee address and is in the record", fees == [r["fee_koinu"]] and fees[0] > 110_000_000 and (r["notice"], r["notice_lang"], r["bytes"]) == ("2026-12-30", "en", 26_000), r)
    raw = {WL.txid_of(bytes.fromhex(h)): bytes.fromhex(h) for h in sent}
    ok("and the file is whole", onchain.read_inscription(r["id"], raw.get)[0] == "image/png")
    ok("afterwards the box is empty again", p.locator("#in-go").is_disabled())

    for n, t, d in (("clip.mp4", "video/mp4", os.urandom(9000)), ("song.mp3", "audio/mpeg", b"x" * 500), ("paper.pdf", "application/pdf", b"%PDF"), ("all.zip", "application/zip", b"PK")):
        pick(p, (n, t, d)); p.check("#in-agree"); said = go(p)
        ok(f"a small {n} is accepted", said.startswith("Done.") and rows()[-1]["content_type"] == t, said)
    p.set_input_files("#in-files", [{"name": "x.exe", "mimeType": "application/x-msdownload", "buffer": b"MZ"}]); p.wait_for_timeout(300)
    ok("a program is still refused", "can't be inscribed" in p.locator("#msg").inner_text() and p.locator("#in-sum dd").count() == 0)

    t = pick(p, ("a.png", "image/png", os.urandom(100_000)), ("b.png", "image/png", os.urandom(100_000)))
    ok("two big files: both prices, both times", "Ð 5, network fee included" in t and "About 8 minutes" in t, t)
    block["limit"] = True; seen = []
    p.check("#in-agree"); sent.clear(); p.evaluate("document.querySelector('#msg').textContent = ''"); p.click("#in-go")
    for _ in range(900):
        m = p.locator("#msg").inner_text()
        if m and m not in seen:
            seen.append(m)
        if m.startswith("Done."):
            break
        p.wait_for_timeout(30)
    left = [int(x) for m in seen for x in re.findall(r"About (\d+) minutes? left", m)]
    ok("the time left counts down across both files", len(left) >= 4 and left == sorted(left, reverse=True) and left[0] <= 8, seen)
    ok("both were finished", all(x["sent_at"] for x in rows()) and seen[-1].startswith("Done."), seen[-1])
    block["limit"] = False

    put(inscribe_30_doge="2")                                                # the price goes up while the page is open
    pick(p, ("late.png", "image/png", b"z" * 700)); p.check("#in-agree"); said = go(p, "The price")
    ok("a changed price stops it, and nothing is sent", "Nothing was sent. Reload" in said and not sent, said)
    ok("and it leaves nothing to finish", p.evaluate("JSON.parse(localStorage['dsw.notes.v1'] || '{}').inscribing === undefined"))
    put(inscribe_30_doge="0.01"); p.reload(); p.fill("#u-pass", PASS); p.click("#u-go"); p.wait_for_selector("#v-home:not(.hidden)"); p.click("#h-inscribe")
    t = pick(p, ("cheap.png", "image/png", os.urandom(20_000)))
    ok("a price below the network's cost shows the real cost", re.search(r"Ð 0\.2\d+, network fee included", t) and "to Dogecoin.Store" not in t, t)
    p.check("#in-agree"); said = go(p); ok("and works", said.startswith("Done."), said)
    put(inscribe_30_doge="1.5")

    p.check("#in-private")
    ok("a private file gets one more warning", "Encrypted files stay public forever" in p.locator("#in-notice").inner_text())
    t = pick(p, ("me.pdf", "application/pdf", b"secret" * 100))
    ok("a private file shows its cost and time", "Price (about)" in t and "minutes" in t, t)
    p.check("#in-code-ok"); p.check("#in-agree"); said = go(p, "Sent.")
    ok("and goes out", said.startswith("Sent.") and "for about Ð" in p.asked[0], said)
    ok("no page errors", not p.errors, p.errors)

    f = phone("fr-CA")
    f.click("#h-inscribe")
    ok("French warning for a French phone", f.locator("#in-notice-fr").is_visible() and "droit de publier" in f.locator("#in-agree-t").inner_text())
    pick(f, ("chien.png", "image/png", os.urandom(4000))); f.check("#in-agree")
    shot(f, "inscribe-fr")
    f.click("[data-in-lang=en]")
    ok("changing the language asks again", f.locator("#in-go").is_disabled() and f.locator("#in-notice-en").is_visible())
    f.click("[data-in-lang=fr]"); f.check("#in-agree"); go(f)
    ok("the record says it was read in French", rows()[-1]["notice_lang"] == "fr", rows()[-1])
    ok("the screen isn't wider than the phone", f.evaluate("document.documentElement.scrollWidth <= innerWidth"))
    ok("no page errors in French", not f.errors, f.errors)
    b.close()

print(f"\n{len(BAD)} failed" if BAD else "\nAll passed")
sys.exit(bool(BAD))
