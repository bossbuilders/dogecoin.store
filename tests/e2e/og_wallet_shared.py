"""One shared wallet, two wallets: Olga uses OG Wallet (bossbuilders.ca), Dina uses ÐWallet (Dogecoin.Store).
Olga makes the invite in OG Wallet, Dina joins from ÐWallet, Olga proposes a payment, Dina signs and sends it.
The transaction is checked by the independent script interpreter in tests/app.

OG Wallet's page runs from the BossOS folder given, with its relay pointed at this store. DogeKey's unlock prompt is
replaced by a fixed test key (the passphrase screen isn't what this checks).

    python3 tests/e2e/og_wallet_shared.py PATH_TO_bossbuilders-source [SCREENSHOT_FOLDER]
"""
import hashlib
import importlib.util
import os
import socket
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BOSS = Path(sys.argv[1]).resolve()
SHOTS = Path(sys.argv[2]) if len(sys.argv) > 2 else None
sys.path[:0] = [str(ROOT), str(ROOT / "tests/app")]
os.environ.pop("STORE_ENV", None)
from flask import Flask  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

from store import settings  # noqa: E402
from store.app import create_app  # noqa: E402
from store.db import migrate  # noqa: E402
from store.dogecrypto import b58check  # noqa: E402
from store.wallet import parse_tx  # noqa: E402
import test_shared_wallet_scripts as S  # noqa: E402

BAD, K, PASS = [], 10**8, "much secure wow 42"


def ok(name, good, more=""):
    print(("PASS " if good else "FAIL ") + name + (f"  [{more}]" if more and not good else ""), flush=True)
    if not good:
        BAD.append(name)


def free():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


store_port, boss_port = free(), free()
STORE, BOSSOS = f"http://127.0.0.1:{store_port}", f"http://localhost:{boss_port}"
tmp = Path(tempfile.mkdtemp())
app = create_app("testing", {"DATA_DIR": str(tmp), "DATABASE": None, "UPLOAD_DIR": None})
app.config["RATE_LIMITS"] = {k: (10**6, w) for k, (n, w) in app.config["RATE_LIMITS"].items()}
migrate(app.config["DATABASE"])
with app.app_context():
    settings.set_value("wallet_enabled", "1")
    settings.set_value("shared_relay_enabled", "1")
threading.Thread(target=lambda: app.run(port=store_port, threaded=True, use_reloader=False), daemon=True).start()
sent = app.config.setdefault("FAKE_BROADCASTS", [])
utxos = app.config.setdefault("FAKE_UTXOS", {})
app.config.setdefault("FAKE_INSCRIBED", {})

os.environ["SHARED_WALLET_HUB"] = STORE + "/network/api/v1/shared"
spec = importlib.util.spec_from_file_location("shared_wallet_routes", BOSS / "routes/shared_wallet_routes.py")
R = importlib.util.module_from_spec(spec); spec.loader.exec_module(R)
boss = Flask("bossos", static_folder=str(BOSS / "static"), static_url_path="/static", template_folder=str(BOSS / "templates"))
boss.register_blueprint(R.shared_wallet_bp)
threading.Thread(target=lambda: boss.run(port=boss_port, threaded=True, use_reloader=False), daemon=True).start()

secret = hashlib.sha256(b"olga's test key").digest()
OLGA_WIF = b58check(b"\x9e" + secret + b"\x01")


def visible(p, sel, timeout=20_000):
    p.wait_for_selector(sel + ":not(.hidden)", timeout=timeout)


def text(p, sel):
    return p.locator(sel).inner_text()


def until(p, fn, seconds=15):
    for _ in range(seconds * 10):
        if fn():
            return True
        p.wait_for_timeout(100)
    return False


def shot(p, name):
    if SHOTS:
        p.screenshot(path=str(SHOTS / f"{name}.png"), full_page=True)


with sync_playwright() as pw:
    b = pw.chromium.launch()
    errors = []

    olga_ctx = b.new_context(viewport={"width": 390, "height": 844})
    olga_ctx.add_init_script("""(() => { const wif = %r;
      Object.defineProperty(window, 'getWIFInteractive', { configurable: false, get: () => async () => wif, set: () => {} }); })();""" % OLGA_WIF)
    olga_ctx.on("weberror", lambda e: errors.append(f"OG Wallet: {e.error}"))
    olga = olga_ctx.new_page(); olga.on("dialog", lambda d: d.accept())
    olga.goto(BOSSOS + "/wallet/shared")
    olga.click("#sw-unlock"); visible(olga, "#sw-home")
    ok("OG Wallet opens shared wallets", "Your shared wallets" in text(olga, "#sw-home"))

    dina_ctx = b.new_context(viewport={"width": 390, "height": 844}, accept_downloads=True)
    dina_ctx.on("weberror", lambda e: errors.append(f"ÐWallet: {e.error}"))
    dina = dina_ctx.new_page(); dina.on("dialog", lambda d: d.accept())
    dina.goto(STORE + "/wallet/")
    dina.fill("#c-pass", PASS); dina.fill("#c-pass2", PASS); dina.click("#c-go")
    visible(dina, "#v-backup", 60_000)
    with dina.expect_download():
        dina.click("#b-dl")
    dina.check("#b-ok"); dina.click("#b-done"); visible(dina, "#v-home")

    # Olga invites from OG Wallet
    olga.click("#sw-new"); visible(olga, "#sw-create")
    olga.fill("#sw-c-name", "Ðoge Farm")
    olga.select_option("#sw-c-n", "2"); olga.select_option("#sw-c-m", "2")
    olga.click("#sw-c-go"); visible(olga, "#sw-invite")
    link = text(olga, "#sw-i-link").strip()
    iid = link.split("#join=")[1]
    ok("OG Wallet's invite link", link.startswith(BOSSOS + "/wallet/shared#join=") and len(iid) > 10)
    shot(olga, "og-1-invite")

    # Dina joins the same invite from ÐWallet
    dina.goto(STORE + "/wallet/#join=" + iid); dina.reload()
    visible(dina, "#v-unlock"); dina.fill("#u-pass", PASS); dina.click("#u-go")
    visible(dina, "#v-tinvite")
    ok("ÐWallet opens OG Wallet's invite", "Ðoge Farm" in text(dina, "#ti-name"))
    dina.fill("#ti-myname", "Dina"); dina.click("#ti-join")
    until(dina, lambda: "Dina (you)" in text(dina, "#ti-members"))
    dina_addr = text(dina, "#ti-addr").replace("Address: ", "").strip()

    olga.click("#sw-i-refresh"); visible(olga, "#sw-i-finish")
    olga_addr = text(olga, "#sw-i-addr").replace("Address: ", "").strip()
    ok("both wallets work out the same address on their own", olga_addr == dina_addr and olga_addr[0] in "9A", f"{olga_addr} / {dina_addr}")
    olga.click("#sw-i-finish"); visible(olga, "#sw-wallet")
    addr = text(olga, "#sw-w-addr").strip()
    ok("the shared wallet is made in OG Wallet", addr == olga_addr)

    utxos[addr] = [{"txid": "e1" * 32, "vout": 0, "koinu": 20 * K, "confirmations": 6},
                   {"txid": "e2" * 32, "vout": 1, "koinu": 100_000, "confirmations": 6}]
    app.config["FAKE_INSCRIBED"].update({f"{'e1' * 32}:0": False, f"{'e2' * 32}:1": True})
    olga.click("#sw-w-refresh")
    until(olga, lambda: "Doginal" in text(olga, "#sw-w-assets"))
    ok("OG Wallet shows the Doginal as kept apart", "1 coin with a Doginal" in text(olga, "#sw-w-assets"), text(olga, "#sw-w-assets"))
    # Dina claims a ÐTag in ÐWallet; Olga pays it by name from OG Wallet
    dina.goto(STORE + "/wallet/"); dina.reload(); visible(dina, "#v-unlock"); dina.fill("#u-pass", PASS); dina.click("#u-go"); visible(dina, "#v-home")
    dina.locator("summary:has-text('Your ÐTag')").click()
    dina.fill("#h-tag", "@dina-seeds"); dina.click("#h-tag-go")
    until(dina, lambda: "@dina-seeds" in text(dina, "#h-tag-now"))
    dina_addr_p2pkh = dina.evaluate("Object.keys(localStorage).map(k => localStorage[k]).join(' ').match(/D[1-9A-HJ-NP-Za-km-z]{33}/)[0]")
    olga.fill("#sw-w-to", "@dina-seeds"); olga.fill("#sw-w-amt", "7"); olga.fill("#sw-w-memo", "Seeds")
    olga.click("#sw-w-propose")
    until(olga, lambda: "1 of 2 signatures" in text(olga, "#sw-w-props"))
    ok("OG Wallet pays a ÐTag claimed in ÐWallet, checked by its signature", dina_addr_p2pkh in text(olga, "#sw-w-props"), text(olga, "#sw-w-props"))
    olga.fill("#sw-w-tag", "@doge-farm"); olga.click("#sw-w-tag-go")
    until(olga, lambda: "1 of 2 signed" in text(olga, "#sw-w-tag-now"))
    ok("OG Wallet signs a ÐTag for the shared wallet", "@doge-farm (1 of 2 signed)" in text(olga, "#sw-w-tag-now"), text(olga, "#sw-w-tag-now"))
    shot(olga, "og-2-proposed")

    # Dina signs and sends from ÐWallet
    dina.goto(STORE + "/wallet/"); dina.reload(); visible(dina, "#v-unlock"); dina.fill("#u-pass", PASS); dina.click("#u-go"); visible(dina, "#v-home")
    until(dina, lambda: "Ðoge Farm" in text(dina, "#h-tlist"))
    dina.click("#h-tlist button"); visible(dina, "#v-treasury")
    until(dina, lambda: "Seeds" in text(dina, "#tr2-props"))
    dina.click("#tr2-props button:has-text('Sign')")
    until(dina, lambda: "2 of 2 signatures" in text(dina, "#tr2-props"))
    before = len(sent)
    dina.click("#tr2-props button:has-text('Send')")
    until(dina, lambda: len(sent) > before)
    pay = sent[-1] if len(sent) > before else None
    ok("signed in both wallets and sent", pay is not None)
    if pay:
        with app.app_context():
            from store import treasury as T
            redeem = T.by_address(addr)["redeem_hex"]
        tx = parse_tx(bytes.fromhex(pay))
        ok("an independent script check accepts it", S.valid({"final": pay, "redeem": redeem}))
        ok("the Doginal's coin isn't spent", all(i["txid"] != "e2" * 32 for i in tx["vin"]))
    dina.click("#tr2-refresh"); visible(dina, "#tr2-tag-card")
    dina.fill("#tr2-tag", "doge-farm"); dina.click("#tr2-tag-go")
    until(dina, lambda: text(dina, "#tr2-tag-now").strip() == "@doge-farm")
    ok("…and ÐWallet's signature completes it", text(dina, "#tr2-tag-now").strip() == "@doge-farm", text(dina, "#tr2-tag-now"))
    olga.click("#sw-w-refresh")
    until(olga, lambda: "sent" in text(olga, "#sw-w-props"))
    ok("OG Wallet sees it sent", "sent" in text(olga, "#sw-w-props"))
    shot(olga, "og-3-sent")
    ok("no page errors", not errors, "; ".join(errors[:3]))
    b.close()

print(f"\n{'ALL PASSED' if not BAD else str(len(BAD)) + ' FAILED: ' + ', '.join(BAD)}")
sys.exit(1 if BAD else 0)
