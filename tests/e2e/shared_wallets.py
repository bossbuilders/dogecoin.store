"""Shared wallets in a phone-size browser, with four separate wallets (four browser profiles, like four people's phones):
an invite, joining, a payment, then a change of members that moves everything, Doginal included, to the new form.
Every transaction the wallets send is checked by the independent script interpreter in tests/app.

    python3 tests/e2e/shared_wallets.py [SCREENSHOT_FOLDER]      (needs Playwright and Chromium)
"""
import os
import socket
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SHOTS = Path(sys.argv[1]) if len(sys.argv) > 1 else None
sys.path[:0] = [str(ROOT), str(ROOT / "tests/app")]
os.environ.pop("STORE_ENV", None)
from playwright.sync_api import sync_playwright  # noqa: E402

from store import settings  # noqa: E402
from store.app import create_app  # noqa: E402
from store.db import migrate  # noqa: E402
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


tmp = Path(tempfile.mkdtemp())
port = free()
HOME = f"http://127.0.0.1:{port}/wallet/"
app = create_app("testing", {"DATA_DIR": str(tmp), "DATABASE": None, "UPLOAD_DIR": None})
app.config["RATE_LIMITS"] = {k: (10**6, w) for k, (n, w) in app.config["RATE_LIMITS"].items()}
migrate(app.config["DATABASE"])
with app.app_context():
    settings.set_value("wallet_enabled", "1")
threading.Thread(target=lambda: app.run(port=port, threaded=True, use_reloader=False), daemon=True).start()
sent = app.config.setdefault("FAKE_BROADCASTS", [])
utxos = app.config.setdefault("FAKE_UTXOS", {})


def visible(p, sel, timeout=20_000):
    p.wait_for_selector(sel + ":not(.hidden)", timeout=timeout)


def shot(p, name):
    if SHOTS:
        p.screenshot(path=str(SHOTS / f"{name}.png"), full_page=True)


def text(p, sel):
    return p.locator(sel).inner_text()


def until(p, fn, seconds=15):
    for _ in range(seconds * 10):
        if fn():
            return True
        p.wait_for_timeout(100)
    return False


def checked(raw_hex, redeem_hex, **chain):
    return S.valid({"final": raw_hex, "redeem": redeem_hex, **chain})


with sync_playwright() as pw:
    b = pw.chromium.launch()
    errors = []

    def person(name):
        ctx = b.new_context(viewport={"width": 390, "height": 844}, accept_downloads=True)
        ctx.on("weberror", lambda e: errors.append(f"{name}: {e.error}"))
        p = ctx.new_page()
        p.on("dialog", lambda d: d.accept())
        p.goto(HOME)
        p.fill("#c-pass", PASS); p.fill("#c-pass2", PASS); p.click("#c-go")
        visible(p, "#v-backup", 60_000)
        with p.expect_download():
            p.click("#b-dl")
        p.check("#b-ok"); p.click("#b-done")
        visible(p, "#v-home")
        p.click("#h-tkey")
        p.pub = text(p, "#h-tkey-v").strip()
        p.who = name
        return p

    def open_link(p, link):
        p.goto(link)
        p.reload()
        visible(p, "#v-unlock")
        p.fill("#u-pass", PASS); p.click("#u-go")

    ana, ben, cat, dan = (person(n) for n in ("Ana", "Ben", "Cat", "Dan"))
    ok("four wallets, four different keys", len({x.pub for x in (ana, ben, cat, dan)}) == 4 and all(len(x.pub) == 66 for x in (ana, ben, cat, dan)))

    # --- Ana invites Ben and Cat: 2 of 3 for payments, all 3 for changes ---
    ana.click("#h-tnew"); visible(ana, "#v-tnew")
    ana.fill("#tn-name", "Ðoge Bakery")
    ana.select_option("#tn-n", "3"); ana.select_option("#tn-m", "2"); ana.select_option("#tn-em", "3")
    shot(ana, "1-new")
    ana.click("#tn-go"); visible(ana, "#v-tinvite")
    link = text(ana, "#ti-link").strip()
    ok("the invite gives a link to send", "#join=" in link)
    ok("Ana has joined by making it", "Joined: 1 of 3" in text(ana, "#ti-count"))
    shot(ana, "2-invite")

    for p in (ben, cat):
        open_link(p, link)
        visible(p, "#v-tinvite")
        p.fill("#ti-myname", p.who)
        p.click("#ti-join")
        until(p, lambda: f"{p.who} (you)" in text(p, "#ti-members"))
    ok("Ben and Cat joined from their own wallets", "Joined: 3 of 3" in text(cat, "#ti-count"))
    shot(cat, "3-joined")
    ok("everyone's wallet works out the same address", text(cat, "#ti-addr").startswith("Address: ") and text(cat, "#ti-addr").split(" ")[1][0] in "9A")
    ok("nobody else can join a full invite", ana.locator("#ti-join").is_hidden())

    ana.click("#ti-refresh"); visible(ana, "#ti-finish")
    ana.click("#ti-finish"); visible(ana, "#v-treasury")
    addr = text(ana, "#tr2-addr").strip()
    ok("the shared wallet is made", addr == text(cat, "#ti-addr").split(" ")[1].strip(), addr)
    ok("its rules are shown", "payments need 2 of 3" in text(ana, "#tr2-rule") and "changes need 3 of 3" in text(ana, "#tr2-rule"))

    # --- it holds DOGE and a Doginal ---
    doginal = ("d1" * 32, 0)
    utxos[addr] = [{"txid": doginal[0], "vout": 0, "koinu": 100_000, "confirmations": 9},
                   {"txid": "c0" * 32, "vout": 1, "koinu": 40 * K, "confirmations": 9}]
    app.config.setdefault("FAKE_INSCRIBED", {}).update({f"{doginal[0]}:0": True, f"{'c0' * 32}:1": False})
    app.config.setdefault("FAKE_DUNES", {})
    ana.click("#tr2-refresh")
    until(ana, lambda: "Doginal" in text(ana, "#tr2-assets"))
    ok("it shows what it holds", "40 " in text(ana, "#tr2-assets") and "set aside" in text(ana, "#tr2-assets"), text(ana, "#tr2-assets"))

    # --- a payment: Ana proposes, Ben signs, Ben sends ---
    ana.fill("#tr2-to", "DH5yaieqoZN36fDVciNyRueRGvGLR3mr7L")
    ana.fill("#tr2-amt", "5"); ana.fill("#tr2-memo", "Flour")
    ana.click("#tr2-propose")
    until(ana, lambda: "1 of 2 signatures" in text(ana, "#tr2-props"))
    ben.goto(HOME); ben.reload(); visible(ben, "#v-unlock"); ben.fill("#u-pass", PASS); ben.click("#u-go"); visible(ben, "#v-home")
    until(ben, lambda: "Ðoge Bakery" in text(ben, "#h-tlist"))
    until(ben, lambda: "needs your signature" in text(ben, "#h-wait-list"))
    ok("Ben's wallet says a payment waits for him", "Flour" in text(ben, "#h-wait-list") and ben.title().startswith("(1)"), text(ben, "#h-wait-list"))
    ben.click("#h-tlist button"); visible(ben, "#v-treasury")
    until(ben, lambda: "Flour" in text(ben, "#tr2-props"))
    ben.click("#tr2-props button:has-text('Sign')")
    until(ben, lambda: "2 of 2 signatures" in text(ben, "#tr2-props"))
    before = len(sent)
    ben.click("#tr2-props button:has-text('Send')")
    until(ben, lambda: len(sent) > before)
    with app.app_context():
        from store import treasury as T
        t = T.by_address(addr)
    pay = sent[-1] if len(sent) > before else None
    ok("the payment is sent", pay is not None)
    if pay:
        tx = parse_tx(bytes.fromhex(pay))
        ok("it never touches the Doginal's coin", all((i["txid"], i["vout"]) != doginal for i in tx["vin"]))
        ok("an independent script check accepts it", checked(pay, t["redeem_hex"]))
    shot(ben, "4-paid")

    # --- pay by name: Dan claims @dan-cafe; the bakery plans a monthly payment to it ---
    dan.goto(HOME); dan.reload(); visible(dan, "#v-unlock"); dan.fill("#u-pass", PASS); dan.click("#u-go"); visible(dan, "#v-home")
    dan.locator("summary:has-text('Your ÐTag')").click()
    dan.fill("#h-tag", "@dan-cafe"); dan.click("#h-tag-go")
    until(dan, lambda: "@dan-cafe" in text(dan, "#h-tag-now"))
    ok("Dan claims a ÐTag with his own key", "@dan-cafe" in text(dan, "#h-tag-now"))
    ana.click("#tr2-refresh"); visible(ana, "#tr2-plans-card")
    ana.locator("summary:has-text('Plan a regular payment')").click()
    ana.fill("#tp-to", "@dan-cafe"); ana.fill("#tp-amt", "2"); ana.fill("#tp-memo", "Coffee beans")
    ana.click("#tp-go")
    until(ana, lambda: "Coffee beans" in text(ana, "#tr2-plans"))
    ok("a monthly payment to @dan-cafe is planned", "every month" in text(ana, "#tr2-plans") and "due for" in text(ana, "#tr2-plans"), text(ana, "#tr2-plans"))
    ana.click("#tr2-plans button:has-text('Propose')")
    until(ana, lambda: "Coffee beans ·" in text(ana, "#tr2-props"))
    with app.app_context():
        from store import treasury as T2
        p_ = T2.query("SELECT pays FROM treasury_proposals WHERE memo LIKE 'Coffee beans%'", one=True)
    dan_addr = dan.evaluate("Object.keys(localStorage).map(k => localStorage[k]).join(' ').match(/D[1-9A-HJ-NP-Za-km-z]{33}/)[0]")
    ok("the planned payment goes to Dan's address, checked by his signature", p_ and dan_addr in p_["pays"], f"{p_ and p_['pays']} / {dan_addr}")
    # --- the bakery names itself: two members sign @doge-bakery ---
    ana.fill("#tr2-tag", "@doge-bakery"); ana.click("#tr2-tag-go")
    until(ana, lambda: "1 of 2 signed" in text(ana, "#tr2-tag-now"))
    ben.click("#tr2-refresh"); visible(ben, "#tr2-tag-card")
    ben.fill("#tr2-tag", "doge-bakery"); ben.click("#tr2-tag-go")
    until(ben, lambda: "@doge-bakery" in text(ben, "#tr2-tag-now") and "signed" not in text(ben, "#tr2-tag-now"))
    ok("@doge-bakery counts once two members signed", text(ben, "#tr2-tag-now").strip() == "@doge-bakery", text(ben, "#tr2-tag-now"))
    # --- a view-only page for the accountant ---
    watch = text(ana, "#tr2-watch").strip()
    acct = b.new_context(viewport={"width": 390, "height": 844}).new_page()
    acct.goto(watch)
    ok("the accountant's page shows the wallet without any key", "View only" in acct.locator("body").inner_text() and "Ðoge Bakery" in acct.locator("h1").inner_text())
    with acct.expect_download() as dl:
        acct.click("text=Download CSV")
    ok("and downloads a statement", dl.value.suggested_filename.endswith("statement.csv"))
    shot(acct, "6-accountant")

    # --- a change: Cat leaves, Dan joins. Everyone in the new form joins again ---
    utxos[addr] = [u for u in utxos[addr] if u["txid"] != "c0" * 32] + [{"txid": "c2" * 32, "vout": 0, "koinu": 34 * K, "confirmations": 1}]
    app.config["FAKE_INSCRIBED"][f"{'c2' * 32}:0"] = False
    ana.click("#tr2-refresh"); visible(ana, "#tr2-edit")
    ana.click("#tr2-edit"); visible(ana, "#v-tnew")
    ok("a change starts from the current rules", ana.locator("#tn-n").input_value() == "3" and "joins again" in text(ana, "#tn-edit-note"))
    ana.click("#tn-go"); visible(ana, "#v-tinvite")
    link2 = text(ana, "#ti-link").strip()
    for p in (ben, dan):
        open_link(p, link2); visible(p, "#v-tinvite"); p.fill("#ti-myname", p.who); p.click("#ti-join")
        until(p, lambda: f"{p.who} (you)" in text(p, "#ti-members"))
    dan.click("#ti-refresh"); visible(dan, "#ti-finish"); dan.click("#ti-finish")
    ana.goto(HOME); ana.reload(); visible(ana, "#v-unlock"); ana.fill("#u-pass", PASS); ana.click("#u-go"); visible(ana, "#v-home")
    until(ana, lambda: ana.locator("#h-tlist button").count() >= 2)
    ana.click("#h-tlist button >> nth=0"); visible(ana, "#v-treasury")
    visible(ana, "#tr2-next")
    ok("the old form offers the move", "3 of 3 current members" in text(ana, "#tr2-next-text"), text(ana, "#tr2-next-text"))
    new_addr = text(ana, "#tr2-next-text").split(" at ")[1].split(".")[0].strip()
    ana.click("#tr2-move")
    until(ana, lambda: "Move everything" in text(ana, "#tr2-props"))
    ok("the move needs all three current members", "1 of 3 signatures" in text(ana, "#tr2-props"), text(ana, "#tr2-props"))
    for p in (ben, cat):
        p.goto(HOME); p.reload(); visible(p, "#v-unlock"); p.fill("#u-pass", PASS); p.click("#u-go"); visible(p, "#v-home")
        until(p, lambda: "Ðoge Bakery" in text(p, "#h-tlist"))
        p.click("#h-tlist button >> nth=0"); visible(p, "#v-treasury")
        until(p, lambda: "Move everything" in text(p, "#tr2-props"))
        p.click("#tr2-props li:has-text('Move everything') button:has-text('Sign')")
        p.wait_for_timeout(800)
    until(cat, lambda: "3 of 3 signatures" in text(cat, "#tr2-props"))
    before = len(sent)
    cat.click("#tr2-props li:has-text('Move everything') button:has-text('Send')")
    until(cat, lambda: len(sent) > before)
    mv = sent[-1] if len(sent) > before else None
    ok("the move is sent", mv is not None)
    if mv:
        tx = parse_tx(bytes.fromhex(mv))
        ok("an independent script check accepts it", checked(mv, t["redeem_hex"]))
        ok("the Doginal's coin is the first input and lands, same size, at the new address",
           (tx["vin"][0]["txid"], tx["vin"][0]["vout"]) == doginal and tx["vout"][0]["value"] == 100_000)
        from store.wallet import address_of_script
        ok("everything goes to the new form", {address_of_script(o["script"]) for o in tx["vout"]} == {new_addr}, new_addr)
    cat.click("#tr2-refresh"); visible(cat, "#tr2-moved")
    ok("the old form says it has moved", "has moved" in text(cat, "#tr2-moved"))
    ok("the old form takes no more changes", cat.locator("#tr2-edit").is_hidden())
    shot(cat, "5-moved")
    ok("no page errors", not errors, "; ".join(errors[:3]))
    b.close()

print(f"\n{'ALL PASSED' if not BAD else str(len(BAD)) + ' FAILED: ' + ', '.join(BAD)}")
sys.exit(1 if BAD else 0)
