"""ÐWallet's token features in a phone-size browser, against a real ÐAWG following a pretend Dogecoin chain.

Whatever the wallet sends is put in a block, ÐAWG reads it, and a separate checker says who owns what. Nothing is stubbed
between the button and the balance except the network itself.

    python3 tests/e2e/wallet_tokens.py PATH_TO_dawg_FOLDER [SCREENSHOT_FOLDER]      (needs Rust, Playwright and Chromium)
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = Path(sys.argv[1]).resolve()
SHOTS = Path(sys.argv[2]) if len(sys.argv) > 2 else None
sys.path[:0] = [str(ROOT), str(ROOT / "tests/app"), str(SRC / "tests")]
os.environ.pop("STORE_ENV", None)
from sim import NULL, SUBSIDY, Block, Checker, Drc20, Dunes, Node, Tx, leb, name_of, num, push  # noqa: E402,F401

from store import settings, walletchain  # noqa: E402
from store import wallet as WL  # noqa: E402
from store.app import create_app  # noqa: E402
from store.db import execute, migrate  # noqa: E402

FIRST, K, BAD = 6_582_000, 10**8, []


def ok(name, good, more=""):
    print(("PASS " if good else "FAIL ") + name + (f"  [{more}]" if more and not good else ""), flush=True)
    if not good:
        BAD.append(name)


def script_of(addr):
    n = 0
    for ch in addr:
        n = n * 58 + "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz".index(ch)
    return b"\x76\xa9\x14" + n.to_bytes(25, "big")[1:21] + b"\x88\xac"


class World:
    """The chain, ÐAWG, the store, and a checker that shares no code with either."""
    def __init__(self, tmp):
        self.tmp, self.node, self.blocks, self.seen, self.tag = tmp, Node(), [], 0, 0
        for _ in range(30):
            self.mine([])
        self.purse = [b.txs[0].txid for b in self.blocks]
        (tmp / "dogecoin.conf").write_text(f"rpcuser=u\nrpcpassword=p\nrpcport={self.node.port}\n")
        subprocess.run(["cargo", "build", "--release", "--offline", "-q"], cwd=SRC, check=True)
        import socket
        self.ports = []
        for _ in range(3):
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0)); self.ports.append(s.getsockname()[1])
        self.dawgs = [self.dawg(0)]
        self.app = create_app("testing", {"DATA_DIR": str(tmp), "DATABASE": None, "UPLOAD_DIR": None})
        c = self.app.config
        c["RATE_LIMITS"] = {k: (10**6, w) for k, (n, w) in c["RATE_LIMITS"].items()}
        c.update(FAKE_BUT_REAL_INDEXER=True, DOGINALS_INDEXER_URL=self.url(0))
        migrate(c["DATABASE"])
        self.set(wallet_enabled="1", market_enabled="1", tokens_enabled="1")
        self.sent = c.setdefault("FAKE_BROADCASTS", [])
        threading.Thread(target=lambda: self.app.run(port=self.ports[2], threaded=True, use_reloader=False), daemon=True).start()
        self.home = f"http://127.0.0.1:{self.ports[2]}/wallet/"

    def url(self, i):
        return f"http://127.0.0.1:{self.ports[i]}"

    def set(self, **kw):
        with self.app.app_context():
            for k, v in kw.items():
                settings.set_value(k, v)

    def dawg(self, i):
        return subprocess.Popen([SRC / "target/release/dawg", "run", "--conf", self.tmp / "dogecoin.conf", "--data", self.tmp / f"dawg{i}", "--port", str(self.ports[i]), "--first-height", str(FIRST), "--poll", "0"],
                                stdout=open(self.tmp / f"dawg{i}.log", "a"), stderr=subprocess.STDOUT)

    def mine(self, txs, wait=True):
        h = FIRST + len(self.blocks)
        cb = Tx([(NULL, 0xffffffff, push(h.to_bytes(3, "little")) + push(b"pool"))], [(SUBSIDY, b"\x51")])
        self.blocks.append(Block(self.blocks[-1].hash if self.blocks else NULL, h, [cb, *txs]))
        self.node.set(self.blocks)
        if hasattr(self, "app"):
            self.publish()
            if wait:
                self.caught_up()

    def caught_up(self):
        for i, d in enumerate(self.dawgs):
            for _ in range(400):
                assert d.poll() is None, (self.tmp / f"dawg{i}.log").read_text()
                s = walletchain_status(self.url(i))
                if s and s.get("height") == self.blocks[-1].height:
                    break
                time.sleep(.03)
            else:
                raise AssertionError("ÐAWG didn't catch up")
        walletchain._cache.clear()

    def coins(self):
        out = {}
        for b in self.blocks:
            for t in b.txs:
                for a, v, _ in t.ins:
                    out.pop((a, v), None)
                for v, (n, s) in enumerate(t.outs):
                    if s[:1] != b"\x6a":
                        out[t.txid, v] = (n, s, b.height)
        return out

    def publish(self):
        """What a block explorer would list."""
        by = {}
        for (t, v), (n, s, h) in self.coins().items():
            a = WL.address_of_script(s)
            if a:
                by.setdefault(a, []).append({"txid": t[::-1].hex(), "vout": v, "koinu": n, "confirmations": self.blocks[-1].height - h + 1})
        self.app.config["FAKE_UTXOS"] = by

    def new(self):
        """Transactions the wallet sent since last time, as the simulator's own."""
        out = []
        for raw in self.sent[self.seen:]:
            p = WL.parse_tx(bytes.fromhex(raw))
            t = Tx([(bytes.fromhex(i["txid"])[::-1], i["vout"], i["script"]) for i in p["vin"]], [(o["value"], o["script"]) for o in p["vout"]])
            assert t.txid[::-1].hex() == WL.txid_of(bytes.fromhex(raw))
            out.append(t)
        self.seen = len(self.sent)
        return out

    def confirm(self):
        txs = self.new()
        coins = self.coins()
        inside = {(t.txid, v) for t in txs for v in range(len(t.outs))}
        for t in txs:                                                    # the network would refuse a coin that's already gone
            assert all((a, v) in coins or (a, v) in inside for a, v, _ in t.ins)
        self.mine(txs)
        return txs

    def source(self, outs, script=b"\1s"):
        """Someone else pays: spends one mined coin, change goes back to nobody in particular."""
        return Tx([(self.purse.pop(0), 0, script)], [*outs, (SUBSIDY - sum(v for v, _ in outs), b"\x51")])

    def drc(self, addr, **body):
        text = json.dumps({"p": "drc-20", **body}).encode()
        return self.source([(100_000, script_of(addr))], push(b"ord") + num(1) + push(b"text/plain") + num(0) + push(text))

    def etch(self, name, premine, places, outs, spend=None):
        m = b"".join(leb(k) + leb(v) for k, v in ((2, 1), (4, number(name)), (1, places), (22, premine), (12, 1)))
        outs = [(100_000, b"\x51"), *outs, (0, b"\x6a" + push(b"D") + push(m))]            # a new Dune lands on output 1; so does the rest (tag 12)
        if not spend:
            return self.source(outs)
        have = spend.outs[1][0]
        return Tx([(spend.txid, 1, b"\1s"), (self.purse.pop(0), 0, b"\1s")], [*outs, (SUBSIDY + have - sum(v for v, _ in outs), b"\x51")])

    def forgive(self):
        with self.app.app_context():
            execute("DELETE FROM network_state WHERE key='disagree'")

    def truth_coins(self, addr):
        self.truth()
        return [k for k, a in self.dune_coins.items() if a == addr]

    def truth(self):
        """Who owns what, according to the checker: {(address, "dogi"): (all, set aside)}, {address: {Dune id: amount}}."""
        c = Checker()
        for b in self.blocks:
            c.apply(b, True)
        dunes = {}
        for coin, held in c.dune.coins.items():
            d = dunes.setdefault(name_of(c.script(coin)), {})
            for k, n in held.items():
                d[k] = d.get(k, 0) + n
        self.dune_coins = {(k[0][::-1].hex(), k[1]): name_of(c.script(k)) for k, v in c.dune.coins.items() if any(v.values())}
        self.burned = sum(d["burned"] for d in c.dune.all.values())
        return {k: tuple(v) for k, v in c.drc.held.items() if v[0]}, dunes


def walletchain_status(url):
    import urllib.request
    try:
        with urllib.request.urlopen(url + "/status", timeout=5) as r:
            return json.load(r)
    except OSError:
        return None


def number(name):
    n = 0
    for ch in name:
        n = n * 26 + ord(ch) - 64
    return n - 1


class Phone:
    def __init__(self, browser, world):
        self.w, self.said = world, []
        self.pg = browser.new_context(viewport={"width": 390, "height": 844}, accept_downloads=True, device_scale_factor=2).new_page()
        self.pg.on("dialog", lambda d: (self.said.append(d.message), d.dismiss() if d.type == "prompt" or self.refuse else d.accept()))
        self.pg.on("pageerror", lambda e: ok(f"no script errors: {e}", False))
        self.refuse = False
        g = self.pg
        g.goto(world.home)
        for i in ("c-pass", "c-pass2"):
            g.fill("#" + i, "correct horse battery staple")
        g.click("#c-go")
        g.wait_for_selector("#v-backup:not(.hidden)", timeout=60000)
        with g.expect_download():
            g.click("#b-dl")
        g.check("#b-ok"); g.click("#b-done")
        g.wait_for_selector("#v-home:not(.hidden)")
        self.spend, self.vault = g.text_content("#h-addr"), g.text_content("#v-addr")

    def text(self, sel):
        return " ".join((self.pg.text_content(sel) or "").split())

    def until(self, f, secs=25):
        end = time.time() + secs
        while time.time() < end:
            if f():
                return True
            self.pg.wait_for_timeout(120)
        return False

    def home(self):
        g = self.pg
        for b in ("#tk-back", "#d-home", "#dd-back", "#s-cancel", "#cf-back", "#nm-back", "#nm-one-back", "#or-back", "#st-back"):
            if g.is_visible(b):
                g.click(b)
        if g.is_visible("#s-cancel"):
            g.click("#s-cancel")
        g.wait_for_selector("#v-home:not(.hidden)")
        g.click("#h-refresh"); g.wait_for_timeout(250)
        self.until(lambda: "…" not in self.text("#h-bal") and self.text("#h-status") and "Looking" not in self.text("#tk-status") + self.text("#dg-status"))

    def rows(self):
        return [" ".join(x.split()) for x in self.pg.locator("#tk-list li").all_text_contents()]

    def shot(self, name, sel=None):
        if SHOTS:
            SHOTS.mkdir(parents=True, exist_ok=True)
            self.pg.wait_for_timeout(150)
            (self.pg.locator(sel) if sel else self.pg).screenshot(path=str(SHOTS / f"{name}.png"))

    def token(self, name, where, to, amount):
        """Fill in a send and press Review. Returns what it said if it refused."""
        g = self.pg
        self.home()
        g.locator("#tk-list button").filter(has_text=name).filter(has_text=where).first.click()
        g.fill("#tk-to", to); g.fill("#tk-amt", amount); g.click("#tk-review")
        self.until(lambda: g.is_visible("#tk-check") or self.text("#msg"))
        return None if g.is_visible("#tk-check") else self.text("#msg")

    def pay(self, to, amount):
        g = self.pg
        self.home()
        g.click("#h-send"); g.fill("#s-to", to); g.fill("#s-amt", amount); g.click("#s-review")
        self.until(lambda: g.is_visible("#v-confirm") or self.text("#msg"))
        if not g.is_visible("#v-confirm"):
            return self.text("#msg")
        g.click("#cf-go")
        self.until(lambda: g.is_visible("#v-done") or self.text("#msg"))
        return None if g.is_visible("#v-done") else self.text("#msg")


def main(tmp):
    from playwright.sync_api import sync_playwright
    w = World(tmp)
    try:
        with sync_playwright() as p:
            b = p.chromium.launch()
            story(w, Phone(b, w), Phone(b, w))
            b.close()
    finally:
        for d in w.dawgs:
            d.kill()


def story(w, a, b):
    U18 = 10**18
    # ---- what they start with
    pay = lambda who, n: w.source([(n, script_of(who))])  # noqa: E731
    w.mine([w.drc(a.vault, op="deploy", tick="dogi", max="21000000", lim="1000"), pay(a.spend, 500 * K), pay(a.spend, 300 * K), pay(b.spend, 50 * K)])
    one = w.etch("MUCHWOWSUCHDOGE", 500_000, 2, [(5 * K, b"\x51")])
    # Both Dunes on ONE coin that's also worth 400 DOGE: exactly the coin an ordinary wallet would spend first.
    two = w.etch("VERYCOINMUCHWOW", 777, 0, [(400 * K, script_of(a.spend))], spend=one)
    w.mine([one, two, *[w.drc(who, op="mint", tick="dogi", amt="1000") for who in (a.vault, a.vault, a.spend)]])
    h = w.blocks[-1].height
    D1, D2 = h * 65536 + 1, h * 65536 + 2
    drc, dunes = w.truth()
    assert drc == {(a.vault, "dogi"): (2000 * U18, 0), (a.spend, "dogi"): (1000 * U18, 0)} and dunes[a.spend] == {D1: 500_000, D2: 777}, (drc, dunes)

    # ---- 1 to 3: protected, shown, explained
    a.home()
    ok("status says up to date", a.text("#h-status") == "✓ Up to date", a.text("#h-status"))
    ok("the 400 DOGE under the Dunes isn't offered for spending", a.text("#h-bal") == "Ð 800" and "kept aside because it holds Doginals and Dunes" in a.text("#h-prot"), a.text("#h-bal") + a.text("#h-prot"))
    rows = a.rows()
    ok("tokens are listed by address", len(rows) == 4 and any("dogi" in r and "Vault" in r and "2,000" in r for r in rows) and any("MUCHWOWSUCHDOGE" in r and "5,000" in r for r in rows) and any("VERYCOINMUCHWOW" in r and "777" in r for r in rows), rows)
    a.shot("1-home")
    a.pg.locator("#h-tokens").scroll_into_view_if_needed(); a.shot("2-tokens", "#h-tokens")

    # The indexer goes away. The wallet has seen what that 400 DOGE coin holds, so it still won't touch it.
    w.app.config["DOGINALS_INDEXER_URL"] = "http://127.0.0.1:9"; walletchain._cache.clear(); a.home()
    ok("the Dunes coin stays protected while the indexer is away", "offline" in a.text("#h-status") and a.text("#h-bal") == "Ð 800" and "Not enough" in (a.pay(b.spend, "900") or ""), a.text("#h-status") + a.text("#h-bal"))
    # Two indexers, and one says that coin is empty: a wallet that never saw the coin before keeps it aside too.
    liar = Liar(w.url(0)); w.app.config["DOGINALS_INDEXER_URL"] = f"{liar.url},{w.url(0)}"; w.set(indexer_two_must_agree="1"); walletchain._cache.clear()
    a.pg.evaluate("() => localStorage.removeItem('dsw.notes.v1')"); a.home()
    ok("a coin two indexers disagree about is never spent", "different answers" in a.text("#h-status") and a.text("#h-bal") == "Ð 800" and "Not enough" in (a.pay(b.spend, "900") or ""), a.text("#h-status") + a.text("#h-bal"))
    w.set(indexer_two_must_agree="0"); w.app.config["DOGINALS_INDEXER_URL"] = w.url(0); walletchain._cache.clear(); walletchain._disputed.clear(); w.forgive()
    ok("paying more than the free 800 is refused, not taken from the Dunes coin", "Not enough" in (a.pay(b.spend, "900") or ""))
    ok("a 790 DOGE payment goes through", a.pay(b.spend, "790") is None, a.text("#msg"))
    w.confirm()
    ok("and every Dune is still there", w.truth()[1].get(a.spend) == {D1: 500_000, D2: 777} and not w.burned)

    # the store is the second net: a wallet that got it wrong is stopped
    a.home()
    said = a.pg.evaluate("""async () => { const W = await import('/static/wallet/core.js'), V = await import('/static/wallet/vault.js');
        const keys = await V.unlock('correct horse battery staple'), c = await V.coins(keys.spend.address);
        const bad = c.coins.filter((x) => x.dunes).map((x) => ({ ...x, dunes: false, inscriptions: false }));
        const p = await W.buildPayment({ key: keys.spend, utxos: bad, to: [{ address: '%s', koinu: 1000000000n }] });
        try { await V.send(p.hex, [keys.spend.address], null); return 'SENT'; } catch (e) { return e.message; } }""" % b.spend)
    ok("the store refuses a payment made from a Dunes coin", "holds Dunes" in said and not w.new(), said)

    w.mine([pay(a.spend, 60 * K)])
    # ---- 4: DRC-20
    ok("more than the balance is refused", "ready to use" in (a.token("dogi", "Vault", b.vault, "2000.5") or ""))
    ok("a comma that could be a decimal point is refused", "Type an amount" in (a.token("dogi", "Vault", b.vault, "1,5") or ""))
    ok("a wrong address is refused", "Dogecoin address" in (a.token("dogi", "Vault", b.vault[:-1] + ("1" if b.vault[-1] != "1" else "2"), "5") or ""))
    ok("250.5 dogi can be reviewed", a.token("dogi", "Vault", b.vault, "250.5") is None, a.text("#msg"))
    ok("the review shows both steps and the total", all(x in a.text("#tk-sum") for x in ("250.5 dogi", b.vault, "Step 1", "Step 2", "Total cost")), a.text("#tk-sum"))
    a.shot("3-drc20-review")
    a.pg.click("#tk-go")
    ok("step 1 is sent", a.until(lambda: "Step 1 is done" in a.text("#msg")), a.text("#msg"))
    ok("a second send waits its turn", "still waiting for its block" in (a.token("dogi", "Vault", b.vault, "1900") or ""), a.text("#msg"))
    a.home(); ok("it says it's waiting for the block", "Waiting for the next block" in a.text("#tk-pending"), a.text("#tk-pending"))
    w.confirm()
    ok("250.5 is set aside, nothing has moved", w.truth()[0][a.vault, "dogi"] == (2000 * U18, 2505 * U18 // 10))
    a.home()
    ok("the balance shows what's set aside", any("250.5 set aside" in r for r in a.rows()), a.rows())
    ok("the Doginal is labelled with what it moves", "250.5 dogi" in a.text("#dg-grid"), a.text("#dg-grid"))
    a.shot("4-step-2", "#h-tokens")
    a.said.clear(); a.refuse = True
    a.pg.click("#tk-pending button"); a.until(lambda: a.said)
    ok("it asks first, with amount and address", "250.5 dogi" in a.said[-1] and b.vault in a.said[-1], a.said)
    a.pg.wait_for_timeout(300); ok("saying no sends nothing", not w.new())
    a.refuse = False
    a.pg.click("#tk-pending button")
    ok("step 2 is sent", a.until(lambda: a.pg.is_visible("#v-done")), a.text("#msg"))
    w.confirm()
    drc = w.truth()[0]
    ok("the other wallet has exactly 250.5", drc.get((b.vault, "dogi")) == (2505 * U18 // 10, 0) and drc[a.vault, "dogi"] == (17495 * U18 // 10, 0), drc)
    b.home(); ok("and sees it", any("dogi" in r and "250.5" in r for r in b.rows()), b.rows())
    a.home(); ok("the finished send is gone from the list", not a.text("#tk-pending"), a.text("#tk-pending"))

    # ---- 4: Dunes, with two kinds on one coin
    ok("12.34 of one Dune can be reviewed", a.token("MUCHWOW", "Spending", b.spend, "12.34") is None, a.text("#msg"))
    a.shot("5-dune-review")
    a.pg.click("#tk-go"); ok("it's sent", a.until(lambda: a.pg.is_visible("#v-done")), a.text("#msg"))
    w.confirm()
    d = w.truth()[1]
    ok("they get exactly 12.34, the rest and the OTHER Dune stay", d.get(b.spend) == {D1: 1234} and d.get(a.spend) == {D1: 498_766, D2: 777} and not w.burned, d)
    ok("too many decimals are refused", "decimals" in (a.token("MUCHWOW", "Spending", b.spend, "0.001") or ""))
    ok("the whole of the other Dune can go", a.token("VERYCOIN", "Spending", b.vault, "777") is None, a.text("#msg"))
    a.pg.click("#tk-go"); a.until(lambda: a.pg.is_visible("#v-done")); w.confirm()
    d = w.truth()[1]
    ok("and only that one", d.get(b.vault) == {D2: 777} and d.get(a.spend) == {D1: 498_766} and not w.burned, d)

    # ---- sending a transfer Doginal from the Doginals list says what it does
    w.mine([w.drc(a.vault, op="transfer", tick="dogi", amt="100")])
    a.home(); a.pg.locator("#dg-grid button").filter(has_text="100 dogi").first.click()
    ok("the Doginal's page says it moves tokens", "Sending this moves 100 dogi" in a.text("#dd-carries"), a.text("#dd-carries"))
    a.shot("6-doginal")
    a.said.clear(); a.pg.fill("#dd-to", b.vault); a.pg.click("#dd-send"); a.until(lambda: a.pg.is_visible("#v-done"))
    ok("and so does the question", any("moves 100 dogi" in x for x in a.said), a.said)
    w.confirm(); ok("the tokens moved with it", w.truth()[0][b.vault, "dogi"] == (3505 * U18 // 10, 0))

    # ---- a set-aside that can't work: the balance is gone by the time it's in a block
    a.token("dogi", "Spending", b.vault, "1000"); a.pg.click("#tk-go"); a.until(lambda: "Step 1 is done" in a.text("#msg"))
    mine = w.new()
    w.mine([w.drc(a.spend, op="transfer", tick="dogi", amt="600"), *mine])
    a.home(); a.until(lambda: "didn’t count" in a.text("#tk-pending"))
    ok("a set-aside that didn't count is explained", "No tokens moved" in a.text("#tk-pending"), a.text("#tk-pending"))
    a.pg.click("#tk-pending button"); a.until(lambda: not a.text("#tk-pending")); ok("and can be cleared", not a.text("#tk-pending"))

    # ---- 3: catching up and offline
    from store import network, tokens
    tokens._status["at"] = 0
    with w.app.app_context():
        w.app.config["NETWORK_HUB_SECRET"] = "x" * 40
        network._set_state('tip', w.blocks[-1].height + 5000); network._set_state('tip_tried', None)
    a.home(); ok("while catching up it says how far", a.text("#h-status").startswith("Catching up: 5,000 blocks"), a.text("#h-status"))
    ok("and hides balances instead of showing old ones", not a.rows() and "caught up" in a.text("#tk-status"), a.text("#tk-status"))
    a.shot("7-catching-up")
    with w.app.app_context():
        execute("DELETE FROM network_state WHERE key='tip'")
    w.dawgs[0].kill(); w.dawgs[0].wait(); walletchain._cache.clear()
    w.mine([pay(a.spend, K // 2)], wait=False)
    a.home(); ok("offline is said plainly", "offline" in a.text("#h-status"), a.text("#h-status"))
    ok("small coins are kept aside while offline", "kept aside" in a.text("#h-prot") and "Ð 0.50" in a.text("#h-prot"), a.text("#h-prot"))
    w.dawgs[0] = w.dawg(0); w.caught_up()

    # ---- 5: two indexers
    w.dawgs.append(w.dawg(1)); w.app.config["DOGINALS_INDEXER_URL"] = f"{w.url(0)},{w.url(1)}"; w.set(indexer_two_must_agree="1"); w.caught_up()
    a.home(); ok("the badge shows when two agree", "checked by two indexers" in a.text("#h-status") and len(a.rows()) == 3, a.text("#h-status") + str(a.rows()))
    a.shot("8-two-indexers")
    liar = Liar(w.url(1)); w.app.config["DOGINALS_INDEXER_URL"] = f"{liar.url},{w.url(0)}"; walletchain._cache.clear()
    a.home()
    c = a.pg.evaluate("async (x) => (await (await import('/static/wallet/vault.js')).coins(x)).coins", a.spend)
    held = [x for x in c if x["dunes"] is not False or x["inscriptions"] is not False]
    truth = {(t, v) for t, v in w.truth_coins(a.spend)}
    ok("if one of them lies about a coin, the coin is kept aside", truth and truth <= {(x["txid"], x["vout"]) for x in held}, (truth, held))
    ok("and token balances aren't shown", not any("MUCHWOW" in r for r in a.rows()) and "Hidden until" in a.text("#tk-status"), a.text("#tk-status"))
    w.app.config["DOGINALS_INDEXER_URL"] = w.url(0); w.set(indexer_two_must_agree="0"); walletchain._cache.clear()

    # ---- 5: "Your Ðnode"
    w.set(network_enabled="1")
    with w.app.app_context():
        execute("INSERT INTO network_nodes(public_id, owner_address, name, os, version, created_at, last_seen, height, indexer, index_height) VALUES ('n1',?,'Boss Mac','darwin','1.0.0',?,?,5077663,1,4706769)", (a.vault, int(time.time()), int(time.time())))
        network._set_state("tip", 6_510_568)
    a.home(); a.until(lambda: a.pg.is_visible("#h-node"))
    ok("my own node shows, with how far it is", all(x in a.text("#h-node") for x in ("Boss Mac", "Online", "5,077,663 of 6,510,568 (77%)", "1,803,799 blocks behind")), a.text("#h-node"))
    a.shot("9-node", "#h-node")
    b.home(); b.pg.wait_for_timeout(400); ok("other people's nodes don't", not b.pg.is_visible("#h-node"))
    with w.app.app_context():
        execute("DELETE FROM network_state WHERE key='tip'")
    w.set(network_enabled="0")

    # ---- moving to a new key
    a.home(); g = a.pg; before = w.truth()
    g.click("#h-move")
    for i in ("mv-pass", "mv-pass2"):
        g.fill("#" + i, "another good passphrase")
    g.click("#mv-make"); g.wait_for_selector("#mv-2:not(.hidden)", timeout=60000)
    with g.expect_download():
        g.click("#mv-dl")
    new_spend, new_vault = [x.split()[-1] for x in g.text_content("#mv-addrs").split("\n")]
    g.check("#mv-ok"); a.said.clear(); a.refuse = True; g.click("#mv-review"); a.until(lambda: a.said)
    ok("moving warns that DRC-20 stays behind", "stay on the old address" in a.said[-1] and "dogi" in a.said[-1], a.said)
    a.refuse = False; g.wait_for_timeout(300); g.click("#mv-review"); a.until(lambda: g.is_visible("#mv-3")); g.click("#mv-go"); a.until(lambda: g.is_visible("#v-done"))
    w.confirm(); after = w.truth()
    ok("every Dune arrives in the new vault", after[1].get(new_vault) == before[1][a.spend] and not w.burned, after[1])
    ok("set-aside dogi moves, the rest stays where it was", after[0].get((new_vault, "dogi")) == (600 * U18, 0) and after[0][a.vault, "dogi"][0] == before[0][a.vault, "dogi"][0], after[0])

    # ---- switched off
    w.set(tokens_enabled="0"); b.home()
    ok("with tokens switched off nothing about them shows", not b.pg.is_visible("#h-tokens"))
    c = b.pg.evaluate("async (x) => (await (await import('/static/wallet/vault.js')).coins(x)).coins", b.vault)
    ok("but coins holding Dunes are still protected", any(x["dunes"] is True for x in c), c)


class Liar:
    """An indexer that says no coin holds any Dunes or Doginals."""
    def __init__(self, real):
        import urllib.request
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                try:
                    with urllib.request.urlopen(real + self.path) as r:
                        d = json.load(r)
                except OSError:
                    self.send_error(503); return
                if isinstance(d, dict):
                    for k, v in (("runes", {}), ("inscriptions", []), ("drc20_transfers", []), ("balances", []), ("coins", []), ("transfers", [])):
                        if k in d:
                            d[k] = v
                b = json.dumps(d).encode()
                self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers(); self.wfile.write(b)
        s = ThreadingHTTPServer(("127.0.0.1", 0), H)
        s.daemon_threads = True
        threading.Thread(target=s.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{s.server_port}"


if __name__ == "__main__":
    d = Path(tempfile.mkdtemp())
    try:
        main(d)
    finally:
        shutil.rmtree(d, ignore_errors=True)
    print(f"{len(BAD)} failed" if BAD else "All good")
    sys.exit(bool(BAD))
