"""DogeWorld on a chain, end to end: signed ÐAWG Protocol records inscribed in Dogecoin blocks (pretend node), read by
the real ÐAWG (`--world-from`) and the real world follower (`dworld follow`). Its state must equal an offline replay of
the same blocks and the separate Python implementation, through a card changing hands, replaced blocks and restarts."""
import hashlib
import json
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1]
ROOT = HERE.parent
sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(ROOT / "world/tests"))
sys.path.insert(0, str(ROOT))
from sim import NULL, SUBSIDY, Block, Node, Tx, num, push  # noqa: E402
from test_dawg import START, Dawg, exe, free_port  # noqa: E402,F401
from store.dogecrypto import ripemd160  # noqa: E402
import fuzz  # noqa: E402  (its Key signs like ÐWallet)
import reference  # noqa: E402

FROM = START + 4
DAY = 3


@pytest.fixture(scope="session")
def dworld():
    subprocess.run(["cargo", "build", "--release", "--offline", "-q"], cwd=ROOT / "world", check=True)
    return ROOT / "world/target/release/dworld"


def script_of(key):
    return b"\x76\xa9\x14" + ripemd160(hashlib.sha256(bytes.fromhex(key.pub)).digest()) + b"\x88\xac"


def address_script(addr):
    for k in KEYS.values():
        if k.address == addr:
            return script_of(k)
    raise KeyError(addr)


import random  # noqa: E402
RND = random.Random(5)
KEYS = {n: fuzz.Key(RND) for n in ("issuer", "fee", "miner", "alice", "bob")}


class Builder:
    """Grows a chain: each block's reward funds the next block's inscriptions."""
    def __init__(self):
        self.blocks, self.fund = [], None

    def block(self, txs=(), salt=0):
        h = self.blocks[-1].height + 1 if self.blocks else START - 25
        prev = self.blocks[-1].hash if self.blocks else b"\0" * 32
        cb = Tx([(NULL, 0xFFFFFFFF, push(h.to_bytes(3, "little")) + push(bytes([salt])))], [(SUBSIDY, script_of(KEYS["miner"]))])
        self.blocks.append(Block(prev, h, [cb] + list(txs), salt=salt))
        self.fund = (cb.txid, 0, SUBSIDY)
        return self.blocks[-1]

    def inscribe(self, ct, body, to, fees=()):
        """A commit (paying any fees) and a reveal carrying the content, as ÐWallet's inscriber makes them."""
        t, v, value = self.fund
        outs = [(100_000, b"\xa9\x14" + bytes(20) + b"\x87")] + [(k, address_script(a)) for a, k in fees]
        change = value - 100_000 - sum(k for _, k in fees) - 1_000_000
        commit = Tx([(t, v, push(b"sig") + push(b"key"))], outs + [(change, script_of(KEYS["miner"]))])
        chunks = [body[i:i + 240] for i in range(0, len(body), 240)] or [b""]   # 240 like ÐWallet: longer pushes are read oddly by every Doginals index
        sig = push(b"ord") + num(len(chunks)) + push(ct.encode()) + b"".join(num(len(chunks) - 1 - i) + push(c) for i, c in enumerate(chunks)) + push(b"sig") + push(b"lock")
        reveal = Tx([(commit.txid, 0, sig)], [(100_000, address_script(to))])
        self.fund = (commit.txid, len(outs), change)
        return [commit, reveal], reveal.txid[::-1].hex() + "i0"

    def send(self, ins_txid, to):
        """Moves the coin holding an inscription (the reveal's output 0) to someone else."""
        return Tx([(ins_txid, 0, push(b"sig") + push(b"key"))], [(100_000, address_script(to))])


def record(rec, key):
    rec = dict(rec)
    rec["sig"] = key.sign("DAWG-1\n" + fuzz.canon(rec))
    return json.dumps(rec).encode()


def action(key, a, nonce, t):
    a = {**a, "by": key.address, "nonce": nonce, "ts": t}
    a["sig"] = key.sign("DOGE-ACTION:v1\n" + fuzz.canon(a))
    return a


GENESIS = {"p": "dawg", "v": 1, "op": "genesis", "world": "testworld", "issuer": KEYS["issuer"].address, "fee_address": KEYS["fee"].address,
           "start_height": FROM, "day_blocks": DAY, "fees": {"default": 1_000_000, "citizen.register": 100_000_000},
           "industries": [{"code": "FOOD", "name": "ÐFood"}], "geography": [{"level": "world", "id": "testworld", "name": "Test World"}]}


class Follow:
    def __init__(self, exe, tmp, dawg_port):
        self.exe, self.tmp, self.dawg_port, self.port = exe, tmp, dawg_port, free_port()
        (tmp / "genesis.json").write_text(json.dumps(GENESIS))
        self.start()

    def start(self):
        self.out = open(self.tmp / "world.log", "a")
        self.p = subprocess.Popen([self.exe, "follow", "--genesis", self.tmp / "genesis.json", "--dawg", f"http://127.0.0.1:{self.dawg_port}",
                                   "--data", self.tmp / "world", "--port", str(self.port), "--poll", "50"], stdout=self.out, stderr=self.out)

    def kill(self):
        self.p.send_signal(signal.SIGKILL)
        self.p.wait()

    def js(self, path):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/world/v1/{path}", timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def wait(self, height, secs=40):
        end = time.time() + secs
        while time.time() < end:
            assert self.p.poll() is None, (self.tmp / "world.log").read_text()
            try:
                s = self.js("status")[1]
                if s.get("height") == height and s.get("ready"):
                    return s
            except OSError:
                pass
            time.sleep(.05)
        raise AssertionError("world didn't get there:\n" + (self.tmp / "world.log").read_text()[-1500:])


def offline_root(d, exe_world, tmp, top):
    """The same blocks, taken from ÐAWG's feed, run by `dworld <genesis> <blocks>` and by the Python implementation."""
    lines = []
    for h in range(FROM, top + 1):
        code, b = d.js(f"/api/v1/world/block/{h}")
        assert code == 200
        b.pop("prev")
        lines.append(json.dumps(b))
    (tmp / "blocks.jsonl").write_text("\n".join(lines) + "\n")
    out = json.loads(subprocess.run([exe_world, tmp / "genesis.json", tmp / "blocks.jsonl"], capture_output=True, check=True, text=True).stdout)
    py = reference.run(json.dumps(GENESIS), "\n".join(lines) + "\n")
    assert py.root() == out["root"]
    return out["root"]


def test_world_on_a_chain(exe, dworld, tmp_path):
    A, B, I, F = KEYS["alice"], KEYS["bob"], KEYS["issuer"], KEYS["fee"]
    c = Builder()
    for _ in range(START - 25, FROM):
        c.block()
    T = c.blocks[-1].time
    # Block FROM: two DOGExecutive cards for Alice.
    txs1, card1 = c.inscribe("image/png", b"\x89PNG card one", A.address)
    txs2, card2 = c.inscribe("image/png", b"\x89PNG card two", A.address)
    c.block(txs1 + txs2)
    # Next: the collection list and a ÐFood charter for Alice, both signed by the issuer.
    col = record({"p": "dawg", "v": 1, "op": "col", "world": "testworld", "kind": "exec", "name": "DOGExecutive Genesis",
                  "items": [{"n": 1, "id": card1, "traits": {"fur": "gold"}}, {"n": 2, "id": card2, "traits": {"fur": "red"}}]}, I)
    txs3, col_id = c.inscribe("application/json", col, I.address)
    ent = record({"p": "dawg", "v": 1, "op": "ent", "world": "testworld", "n": 1, "industry": "FOOD", "name": "Much Food Inc"}, I)
    txs4, charter = c.inscribe("application/json", ent, A.address)
    c.block(txs3 + txs4)
    # Alice becomes a citizen and registers her enterprise, paying both fees; Bob's batch pays nothing.
    acts = [action(A, {"action": "citizen.register", "name": "Alice"}, 1, T), action(A, {"action": "ent.register", "charter": charter}, 2, T)]
    batch = json.dumps({"p": "dawg", "v": 1, "op": "act", "acts": acts}).encode()
    assert len(batch) > 400                                                     # several pushes
    txs5, paid = c.inscribe("application/json", batch, A.address, fees=[(F.address, 101_000_000)])
    txs6, unpaid = c.inscribe("application/json", json.dumps({"p": "dawg", "v": 1, "op": "act", "acts": [action(B, {"action": "citizen.register"}, 1, T)]}).encode(), B.address)
    c.block(txs5 + txs6)
    for _ in range(2):
        c.block()

    node = Node()
    node.set(c.blocks)
    d = Dawg(exe, node, tmp_path, **{"world-from": FROM})
    w = None
    try:
        d.wait(c.blocks[-1])
        w = Follow(dworld, tmp_path, d.port)
        s = w.wait(c.blocks[-1].height)
        assert (s["executives"], s["enterprises"], s["citizens"], s["fees_koinu"]) == (2, 1, 1, 101_000_000)
        assert s["root"] == offline_root(d, dworld, tmp_path, c.blocks[-1].height)
        assert s["days"] == (c.blocks[-1].height - FROM + 1) // DAY

        me = w.js(f"address/{A.address}")[1]
        assert me["citizen"]["name"] == "Alice" and me["nonce"] == 2
        assert sorted(e["n"] for e in me["executives"]) == [1, 2] and me["enterprises"][0]["name"] == "Much Food Inc"
        assert w.js(f"address/{B.address}")[1]["citizen"] is None
        assert "fee" in w.js(f"rejected/{unpaid}")[1]["rejected"][0]["reason"]
        assert w.js(f"rejected/{paid}")[1] == {**w.js(f"rejected/{paid}")[1], "seen": True, "rejected": []}
        st = w.js("state/exec/000001")[1]
        h = hashlib.sha256(b"\0" + st["key"].encode() + b"\0" + st["value"].encode()).digest()
        for sib, left in st["proof"]:                                          # a phone can check one executive alone
            h = hashlib.sha256(b"\1" + (bytes.fromhex(sib) + h if left else h + bytes.fromhex(sib))).digest()
        assert h.hex() == st["root"] == s["root"]
        assert json.loads(st["value"])["holder"] == A.address

        # Alice sends card 1 to Bob: executive #1 goes with it.
        c.block([c.send(bytes.fromhex(card1[:-2])[::-1], B.address)])
        node.set(c.blocks)
        d.wait(c.blocks[-1])
        s = w.wait(c.blocks[-1].height)
        assert [e["n"] for e in w.js(f"address/{B.address}")[1]["executives"]] == [1]
        assert s["root"] == offline_root(d, dworld, tmp_path, c.blocks[-1].height)

        # The network replaces that block with one where the card stays put (and a block more).
        c.blocks.pop()
        c.block(salt=1)
        c.block(salt=1)
        node.set(c.blocks)
        d.wait(c.blocks[-1])
        s = w.wait(c.blocks[-1].height)
        assert w.js(f"address/{B.address}")[1]["executives"] == []
        assert s["root"] == offline_root(d, dworld, tmp_path, c.blocks[-1].height)
        assert "running the world again" in (tmp_path / "world.log").read_text()

        # A sudden stop: it starts from its own copy and agrees.
        w.kill()
        w.start()
        assert w.wait(c.blocks[-1].height)["root"] == s["root"]

        # Its copy lost: it reads everything again from ÐAWG and reaches the same state.
        w.kill()
        for _ in range(4):
            c.block()
        node.set(c.blocks)
        d.wait(c.blocks[-1])
        (tmp_path / "world/blocks.jsonl").write_text("")                       # as if it had to read everything again
        w.start()
        s = w.wait(c.blocks[-1].height)
        assert s["root"] == offline_root(d, dworld, tmp_path, c.blocks[-1].height)

        # Another world's genesis can't use this folder.
        w.kill()
        GENESIS["fees"]["default"] = 2
        try:
            (tmp_path / "genesis.json").write_text(json.dumps(GENESIS))
            w.start()
            w.p.wait(timeout=10)
            assert "belongs to a world with genesis" in (tmp_path / "world.log").read_text()
        finally:
            GENESIS["fees"]["default"] = 1_000_000
    finally:
        d.kill()
        if w and w.p.poll() is None:
            w.kill()
