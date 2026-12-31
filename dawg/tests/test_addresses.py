"""The address index (`--addresses yes`): every address's unspent coins and history, checked against a plain checker
written here that follows every coin, through replaced blocks, sudden stops and waiting (mempool) transactions."""
import hashlib
import random
import time
from pathlib import Path

import pytest

import sys
sys.path.insert(0, str(Path(__file__).parent))
from sim import Block, Node, Tx, push  # noqa: E402
from test_dawg import START, Chain, Dawg, exe  # noqa: E402,F401

FIRST = START - 25
B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def b58check(ver, h):
    raw = bytes([ver]) + h
    raw += hashlib.sha256(hashlib.sha256(raw).digest()).digest()[:4]
    n, s = int.from_bytes(raw, "big"), ""
    while n:
        n, r = divmod(n, 58)
        s = B58[r] + s
    return "1" * (len(raw) - len(raw.lstrip(b"\0"))) + s


def ripemd(b):
    try:
        return hashlib.new("ripemd160", b).digest()
    except ValueError:
        sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
        from store.dogecrypto import ripemd160
        return ripemd160(b)


def addr(script):
    if len(script) == 25 and script[:3] == b"\x76\xa9\x14" and script[23:] == b"\x88\xac":
        return b58check(30, script[3:23])
    if len(script) == 23 and script[:2] == b"\xa9\x14" and script[22:] == b"\x87":
        return b58check(22, script[2:22])
    if (len(script) == 35 and script[0] == 33 and script[1] in (2, 3) or len(script) == 67 and script[0] == 65 and script[1] == 4) and script[-1] == 0xAC:
        return b58check(30, ripemd(hashlib.sha256(script[1:-1]).digest()))
    return None


class Plain:
    """Follows every coin of every address."""
    def __init__(self, blocks, hist_from=0):
        self.utxo, self.hist, self.times = {}, {}, {}
        for b in blocks:
            self.times[b.height] = b.time
            for t in b.txs:
                delta = {}
                if t.ins[0][0] != b"\0" * 32:
                    for p, v, _ in t.ins:
                        o = self.utxo.pop((p, v), None)
                        if o:
                            delta[o[0]] = delta.get(o[0], 0) - o[1]
                for n, (v, s) in enumerate(t.outs):
                    a = addr(s)
                    if a:
                        self.utxo[t.txid, n] = (a, v, b.height)
                        delta[a] = delta.get(a, 0) + v
                if b.height >= hist_from:
                    for a, d in delta.items():
                        self.hist.setdefault(a, []).append((b.height, t.txid, d))
        self.top = blocks[-1].height

    def coins(self, a):
        return sorted((t[::-1].hex(), v, val, h) for (t, v), (x, val, h) in self.utxo.items() if x == a)

    def history(self, a):
        # newest block first; inside a block, by the id's own bytes (the order is just to compare)
        return [(h, t[::-1].hex(), d) for h, t, d in sorted(self.hist.get(a, []), key=lambda x: (-x[0], x[1]))]

    def addresses(self):
        return {x for x, _, _ in self.utxo.values()} | set(self.hist)


def got_coins(d, a):
    c, j = d.js(f"/api/v1/address/{a}/utxos?behind=ok&limit=5000")
    assert c == 200, j
    return sorted((u["txid"], u["vout"], u["value"], u["height"]) for u in j["utxos"])


def got_history(d, a):
    c, j = d.js(f"/api/v1/address/{a}/history?behind=ok&limit=5000")
    assert c == 200, j
    return [(x["height"], x["txid"], x["delta"]) for x in j["history"]]


def wait_addrs(d, block, secs=60):
    end = time.time() + secs
    while time.time() < end:
        assert d.p.poll() is None, (d.tmp / "log").read_text()
        try:
            c, j = d.js("/api/v1/address-index")
            if c == 200 and j["height"] == block.height:
                return j
        except (OSError, ValueError):
            pass
        time.sleep(.05)
    raise AssertionError("address index didn't get there:\n" + (d.tmp / "log").read_text()[-1500:])


def same(d, ch, hist_from=0):
    p = Plain(ch.blocks, hist_from)
    seen = p.addresses()
    assert len(seen) >= 5
    for a in sorted(seen):
        assert got_coins(d, a) == p.coins(a), a
        assert got_history(d, a) == p.history(a), a
    return p


def with_old_coins(ch):
    """A block whose coinbase pays old pay-to-public-key coins (shown under the key's D… address) and a script address."""
    last = ch.blocks[-1]
    k33, k65 = b"\x02" + bytes(range(32)), b"\x04" + bytes(range(64))
    cb = Tx([(b"\0" * 32, 0xFFFFFFFF, push((last.height + 1).to_bytes(3, "little")) + push(b"old"))],
            [(7 * 10**8, push(k33) + b"\xac"), (3 * 10**8, push(k65) + b"\xac"), (10**8, b"\xa9\x14" + b"\x09" * 20 + b"\x87"), (5, b"\x6a\x01x")])
    ch.blocks.append(Block(last.hash, last.height + 1, [cb]))
    ch.states.append(ch.states[-1])
    return cb


@pytest.mark.parametrize("seed", range(4))
def test_every_address_matches_a_checker_through_replaced_blocks(exe, tmp_path, seed):
    ch, node = Chain(700 + seed), Node()
    ch.grow(60)
    cb = with_old_coins(ch)
    ch.grow(40)
    node.set(ch.blocks)
    d = Dawg(exe, node, tmp_path, addresses="yes", **{"address-first-height": FIRST}, threads=1 + seed % 3)
    try:
        wait_addrs(d, ch.blocks[-1])
        p = same(d, ch)
        k33 = addr(push(b"\x02" + bytes(range(32))) + b"\xac")
        assert (cb.txid[::-1].hex(), 0, 7 * 10**8, cb_height(ch, cb)) in p.coins(k33) and got_coins(d, k33) == p.coins(k33)
        for _ in range(3):
            n = ch.rng.randint(1, 20)
            ch.drop(n)
            ch.grow(n + ch.rng.randint(1, 3))
            node.set(ch.blocks)
            wait_addrs(d, ch.blocks[-1])
            same(d, ch)
    finally:
        d.kill()


def cb_height(ch, cb):
    return next(b.height for b in ch.blocks if cb in b.txs)


def test_sudden_stops_and_replaced_blocks_after_a_restart(exe, tmp_path):
    ch, node = Chain(800), Node()
    ch.grow(50)
    node.set(ch.blocks)
    d = Dawg(exe, node, tmp_path, addresses="yes", **{"address-first-height": FIRST}, **{"address-memory": 100})
    try:
        wait_addrs(d, ch.blocks[-1])
        for i in range(4):
            ch.grow(8)
            node.set(ch.blocks)
            time.sleep(.05 * i)
            d.kill()                                   # anywhere: before, during or after a save
            d.start()
            n = ch.rng.randint(1, 6)
            ch.drop(n)
            ch.grow(n + 1)
            node.set(ch.blocks)
            wait_addrs(d, ch.blocks[-1])
            same(d, ch)
    finally:
        d.kill()


def test_history_can_start_later(exe, tmp_path):
    ch, node = Chain(810), Node()
    ch.grow(40)
    node.set(ch.blocks)
    later = START + 20
    d = Dawg(exe, node, tmp_path, addresses="yes", **{"address-first-height": FIRST, "address-history-from": later})
    try:
        j = wait_addrs(d, ch.blocks[-1])
        assert j["history_from"] == later
        same(d, ch, hist_from=later)                  # coins are complete; history only from that block
    finally:
        d.kill()


def test_waiting_transactions_and_refusals(exe, tmp_path):
    ch, node = Chain(820), Node()
    ch.grow(30)
    node.set(ch.blocks)
    d = Dawg(exe, node, tmp_path, addresses="yes", **{"address-first-height": FIRST})
    try:
        wait_addrs(d, ch.blocks[-1])
        p = Plain(ch.blocks)
        a = max(p.addresses(), key=lambda x: sum(c[2] for c in p.coins(x)))
        spend = max(p.coins(a), key=lambda c: c[2])
        assert spend[2] > 10**6
        to = b"\x76\xa9\x14" + b"\x33" * 20 + b"\x88\xac"
        t = Tx([(bytes.fromhex(spend[0])[::-1], spend[1], push(b"sig"))], [(spend[2] - 1000, to)])
        node.mempool = [t]
        time.sleep(4)
        c, j = d.js(f"/api/v1/address/{a}/utxos")
        assert c == 200 and j["mempool"] is True
        assert (spend[0], spend[1]) not in {(u["txid"], u["vout"]) for u in j["utxos"]}            # spent, but not in a block yet
        b = addr(to)
        c, j = d.js(f"/api/v1/address/{b}/utxos")
        assert [(u["txid"], u["height"], u["confirmations"], u["value"]) for u in j["utxos"]] == [(t.txid[::-1].hex(), None, 0, spend[2] - 1000)]
        c, j = d.js(f"/api/v1/address/{a}/history")
        assert j["history"][0] == {"txid": t.txid[::-1].hex(), "height": None, "delta": -spend[2], "time": j["history"][0]["time"], "confirmations": 0}
        # Core can't say what's waiting: no answer unless asked for anyway
        node.no_mempool = True
        time.sleep(35)
        assert d.js(f"/api/v1/address/{a}/utxos")[0] == 503
        assert d.js(f"/api/v1/address/{a}/utxos?behind=ok")[0] == 200
        assert d.js("/api/v1/address/not-an-address/utxos?behind=ok")[0] == 400
        assert d.js(f"/api/v1/address/{a}/utxos?behind=ok&limit=0")[0] == 400
    finally:
        d.kill()


def test_off_by_default(exe, tmp_path):
    ch, node = Chain(830), Node()
    ch.grow(5)
    node.set(ch.blocks)
    d = Dawg(exe, node, tmp_path)
    try:
        d.wait(ch.blocks[-1])
        c, j = d.js("/api/v1/address/DGingPxmC8CpXMiZGXun6feyHsPyBvmp2y/utxos")
        assert c == 404 and "off" in j["error"]
        assert not (tmp_path / "data/addresses.sqlite").exists()
    finally:
        d.kill()
