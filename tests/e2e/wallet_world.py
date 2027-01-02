"""DogeWorld in ÐWallet, end to end, in a phone-size browser: the store publishes the world's starting record, a real
ÐAWG keeps the world's feed of a pretend Dogecoin chain, the real world follower (dworld) runs the world, and ÐWallet
signs, pays for and inscribes the issuer's records and a player's actions. Whatever the wallet sends is put in a block.

    python3 tests/e2e/wallet_world.py PATH_TO_dawg_FOLDER [SCREENSHOT_FOLDER]      (needs Rust, Playwright and Chromium)
"""
import json
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import wallet_tokens as WT  # noqa: E402  (its chain, store and phone)
from wallet_tokens import FIRST, K, ROOT, SRC, World, ok, script_of, BAD  # noqa: E402
from sim import num, push  # noqa: E402

START = FIRST + 34
FEE_TO = "DH5yaieqoZN36fDVciNyRueRGvGLR3mr7L"


class WorldChain(World):
    def dawg(self, i):
        return subprocess.Popen([SRC / "target/release/dawg", "run", "--conf", self.tmp / "dogecoin.conf", "--data", self.tmp / f"dawg{i}", "--port", str(self.ports[i]),
                                 "--first-height", str(FIRST), "--poll", "0", "--world-from", str(START)],
                                stdout=open(self.tmp / f"dawg{i}.log", "a"), stderr=subprocess.STDOUT)

    def card(self, addr, n):
        return self.source([(100_000, script_of(addr))], push(b"ord") + num(1) + push(b"image/png") + num(0) + push(b"\x89PNG card %d" % n))


def get(url):
    try:
        with urllib.request.urlopen(url, timeout=10) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def main(tmp):
    from playwright.sync_api import sync_playwright
    w = WorldChain(tmp)
    follower = None
    try:
        with sync_playwright() as p:
            b = p.chromium.launch()
            a = WT.Phone(b, w)
            follower = story(w, a, tmp)
            b.close()
    finally:
        for d in w.dawgs:
            d.kill()
        if follower:
            follower.kill()


def story(w, a, tmp):
    from store import world, settings
    # ---- the store's admin writes the starting record: this phone's wallet is the issuer
    with w.app.app_context():
        g = world.build(a.spend, FEE_TO, START, {"default": 1_000_000, "citizen.register": 100_000_000})
        world.save_draft(g, None, START - world.MIN_LEAD)
        world.publish(START - 20)
        settings.set_value("network_enabled", "1")
        body = world.published()
    ok("the store serves the starting record", get(f"http://127.0.0.1:{w.ports[2]}/network/world/genesis.json") == (200, body.encode()))
    (tmp / "genesis.json").write_text(body)
    subprocess.run(["cargo", "build", "--release", "--offline", "-q"], cwd=ROOT / "world", check=True)
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0)); wport = s.getsockname()[1]
    follower = subprocess.Popen([ROOT / "world/target/release/dworld", "follow", "--genesis", tmp / "genesis.json", "--dawg", w.url(0), "--data", tmp / "world",
                                 "--port", str(wport), "--poll", "50"], stdout=open(tmp / "world.log", "a"), stderr=subprocess.STDOUT)
    wurl = f"http://127.0.0.1:{wport}"

    def ask(path):                                       # the trusted node, without a hub in between (the relay has its own tests)
        code, body = get(wurl + path)
        return code, "application/json", body
    world.ask = ask

    def status():
        try:
            return json.loads(get(wurl + "/world/v1/status")[1])
        except (OSError, ValueError):
            return {}

    def settle(txs_expected=None):
        """Mine what the wallet sent and wait until the world has read it."""
        sent = w.confirm()
        if txs_expected is not None:
            assert len(sent) >= txs_expected, sent
        for _ in range(400):
            s = status()
            if s.get("height") == w.blocks[-1].height and s.get("ready"):
                return s
            assert follower.poll() is None, (tmp / "world.log").read_text()
            time.sleep(.05)
        raise AssertionError("the world didn't catch up:\n" + (tmp / "world.log").read_text()[-1500:])

    # ---- the chain reaches the start block; the wallet gets some DOGE; two DOGExecutive cards land in its vault
    pay = lambda who, n: w.source([(n, script_of(who))])  # noqa: E731
    while w.blocks[-1].height < START:
        w.mine([pay(a.spend, 400 * K)] if w.blocks[-1].height == START - 2 else [])
    w.mine([w.card(a.vault, 1), w.card(a.vault, 2)])
    cards = [t.txid[::-1].hex() + "i0" for t in w.blocks[-1].txs[1:3]]
    s = settle()
    ok("the world follows the chain from its start block", s["start_height"] == START and s["executives"] == 0, s)

    g_ = a.pg

    def press(sel):
        # The pretend chain's blocks are dated years ahead; the world counts an action only within days of its block's time.
        g_.clock.set_system_time(w.blocks[-1].time)
        g_.evaluate("() => { document.querySelector('#msg').textContent = '' }")
        g_.click(sel)
    a.home()
    ok("ÐWallet shows DogeWorld once it's published", a.until(lambda: g_.is_visible("#h-world")) and "Not a citizen yet" in a.text("#h-world-line"), a.text("#h-world-line"))
    g_.click("#h-world-open")
    g_.wait_for_selector("#v-world:not(.hidden)")
    ok("the issuer's tools show for the issuer's wallet", a.until(lambda: g_.is_visible("#wo-issuer")))
    a.shot("w1-world")

    # ---- the issuer's collection list
    g_.click("#wo-issuer summary")
    g_.fill("#wo-is-cards", "\n".join(cards))
    press("#wo-is-col")
    ok("the collection list is sent", a.until(lambda: "Sent" in a.text("#msg")), a.text("#msg"))
    s = settle(2)
    ok("two DOGExecutives are registered", s["executives"] == 2, s)

    # ---- a charter, signed by the issuer; it arrives in this wallet's vault
    g_.click("#wo-refresh"); g_.wait_for_timeout(300)
    g_.fill("#wo-is-n", "1"); g_.fill("#wo-is-name", "Much Food Inc")
    press("#wo-is-ent")
    ok("the charter is sent", a.until(lambda: "Sent" in a.text("#msg")), a.text("#msg"))
    s = settle(2)
    ok("the charter is known, not registered yet", s["enterprises"] == 1, s)

    # ---- a player: citizen, then the enterprise, with the world's fees paid to the fee address
    g_.click("#wo-refresh")
    ok("the wallet sees its executives and its charter", a.until(lambda: "DOGExecutive #0001" in a.text("#wo-you") and "charter, not registered yet" in a.text("#wo-you")), a.text("#wo-you"))
    a.shot("w2-you")
    g_.fill("#wo-cit-name", "Alice")
    press("#wo-cit-go")
    ok("becoming a citizen is sent", a.until(lambda: "Sent" in a.text("#msg")), a.text("#msg"))
    ok("the confirmation named the world fee", any("World fee Ð 1" in m for m in a.said), a.said[-1:])
    sent = settle(2)
    fee_paid = sum(v for t in w.blocks[-1].txs for v, sc in t.outs if sc == script_of(FEE_TO))
    ok("Alice is a citizen and the fee went to the world", sent["citizens"] == 1 and fee_paid == 100_000_000, (sent, fee_paid))
    g_.click("#wo-refresh")
    ok("the enterprise can be registered", a.until(lambda: g_.is_visible("#wo-ent")))
    press("#wo-ent-go")
    ok("registering the enterprise is sent", a.until(lambda: "Sent" in a.text("#msg")), a.text("#msg"))
    settle(2)
    me = json.loads(get(f"{wurl}/world/v1/address/{a.vault}")[1])
    ok("the enterprise is registered, signed by the vault that holds its charter", me["enterprises"][0]["registered"] == w.blocks[-1].height and me["nonce"] == 1, me)
    g_.click("#wo-refresh")
    ok("everything sent shows as counted", a.until(lambda: a.text("#wo-sent").count("✓ Counted") == 4), a.text("#wo-sent"))
    g_.click("#wo-back")
    ok("home says who Alice is in the world", (a.home() or True) and a.until(lambda: "Citizen Alice" in a.text("#h-world-line")) and "Citizen Alice" in a.text("#h-world-line") and "1 enterprise" in a.text("#h-world-line"), a.text("#h-world-line"))
    a.shot("w3-home")

    # ---- the same blocks, run offline, give the same state
    lines = []
    for h in range(START, w.blocks[-1].height + 1):
        d = json.loads(get(f"{w.url(0)}/api/v1/world/block/{h}")[1]); d.pop("prev"); lines.append(json.dumps(d))
    (tmp / "blocks.jsonl").write_text("\n".join(lines) + "\n")
    off = json.loads(subprocess.run([ROOT / "world/target/release/dworld", tmp / "genesis.json", tmp / "blocks.jsonl"], capture_output=True, check=True, text=True).stdout)
    ok("an offline replay reaches the same root", off["root"] == status()["root"], (off["root"], status()["root"]))

    # ---- the store won't send a payment to the world's fee address that isn't a world action
    said = g_.evaluate("""async () => { const W = await import('/static/wallet/core.js'), V = await import('/static/wallet/vault.js');
        const keys = await V.unlock('correct horse battery staple'), c = await V.coins(keys.spend.address);
        const b = await W.buildInscription({ key: keys.spend, utxos: c.coins, to: keys.vault.address, contentType: 'text/plain', data: new TextEncoder().encode('hello'),
                                            storeFee: { address: '%s', koinu: 1000000n } });
        try { await V.inscribe(b.hexes, [keys.spend.address, keys.vault.address]); return 'SENT'; } catch (e) { return e.message; } }""" % FEE_TO)
    ok("a fake world fee is refused", "Only DogeWorld actions" in said, said)
    return follower


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as d:
        main(Path(d))
    print("ALL PASSED" if not BAD else f"FAILED: {BAD}")
    sys.exit(1 if BAD else 0)
