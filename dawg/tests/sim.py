"""A pretend Dogecoin chain and node, and a slow, plain checker.

The checker follows EVERY coin, the way ord-dogecoin does, and shares no code with ÐAWG. If both agree on random chains full
of odd cases, ÐAWG's shortcut (only following coins that hold Doginals) is sound."""
import hashlib
import json
import random
import struct
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SUBSIDY = 10_000 * 10**8
NULL = b"\0" * 32


def dsha(b):
    return hashlib.sha256(hashlib.sha256(b).digest()).digest()


def cs(n):
    return bytes([n]) if n < 253 else b"\xfd" + struct.pack("<H", n) if n < 65536 else b"\xfe" + struct.pack("<I", n)


def push(d):
    n = len(d)
    if n < 76:
        return bytes([n]) + d
    return b"\x4c" + bytes([n]) + d if n < 256 else b"\x4d" + struct.pack("<H", n) + d


def num(n):
    return b"\0" if n == 0 else bytes([80 + n]) if n <= 16 else push(n.to_bytes((n.bit_length() + 7) // 8, "little"))


class Tx:
    def __init__(self, ins, outs):
        self.ins, self.outs = ins, outs          # [(txid, vout, script)], [(value, script)]
        self.raw = (struct.pack("<I", 1) + cs(len(ins)) + b"".join(t + struct.pack("<I", v) + cs(len(s)) + s + b"\xff" * 4 for t, v, s in ins)
                    + cs(len(outs)) + b"".join(struct.pack("<Q", v) + cs(len(s)) + s for v, s in outs) + b"\0" * 4)
        self.txid = dsha(self.raw)


class Block:
    def __init__(self, prev, height, txs, merged=False, salt=0):
        self.prev, self.height, self.txs, self.time = prev, height, txs, 1_700_000_000 + height * 60 + salt
        lv = [t.txid for t in txs]
        while len(lv) > 1:
            lv += lv[-1:] * (len(lv) % 2)
            lv = [dsha(lv[i] + lv[i + 1]) for i in range(0, len(lv), 2)]
        head = struct.pack("<I", 0x620104 if merged else 0x620004) + prev + lv[0] + struct.pack("<III", self.time, 0x1a0fffff, salt)
        aux = b""
        if merged:       # merged-mining proof, with a parent coinbase that carries witness data
            aux = (struct.pack("<I", 2) + b"\0\1" + b"\1" + NULL + b"\xff" * 4 + cs(5) + b"\4abcd" + b"\xff" * 4 + b"\1" + struct.pack("<Q", 5) + cs(2) + b"\x51\x51"
                   + b"\1" + cs(32) + NULL + b"\0" * 4 + NULL + cs(3) + NULL * 3 + b"\0" * 4 + cs(1) + NULL + b"\0" * 4 + b"\7" * 80)
        self.hash = dsha(head)
        self.raw = head + aux + cs(len(txs)) + b"".join(t.raw for t in txs)


# ---------- the plain checker ----------
def pushes(b):
    out, i = [], 0
    while i < len(b):
        op = b[i]
        if op == 0:
            out.append(b""); i += 1
        elif 81 <= op <= 96:
            out.append(bytes([op - 80])); i += 1
        else:
            if 1 <= op <= 75:
                skip, n = 1, op
            elif op == 76 and i + 1 < len(b):
                skip, n = 2, b[i + 1]
            elif op == 77 and i + 2 < len(b):
                skip, n = 3, b[i + 1] * 256 + 77                     # the historical misreading
            elif op == 78 and i + 4 < len(b):
                skip, n = 5, b[i + 3] * 2**24 + b[i + 2] * 2**16 + b[i + 1] * 256 + 78
            else:
                return None
            if i + skip + n > len(b):
                return None
            out.append(b[i + skip:i + skip + n]); i += skip + n
    return out


def to_num(d):
    return None if len(d) > 8 else int.from_bytes(d, "little")


def read_doginal(scripts):
    """'none', 'partial' or ('complete', content type, body), always from all scripts together."""
    p = pushes(scripts[0])
    if p is None or len(p) < 3 or p[0] != b"ord" or not to_num(p[1]):
        return "none"
    left, kind, p, body, rest = to_num(p[1]), p[2], p[3:], b"", list(scripts[1:])
    while True:
        while left and len(p) >= 2 and to_num(p[0]) == left - 1:
            body, p, left = body + p[1], p[2:], left - 1
        if not left:
            return "complete", kind, body
        if not rest:
            return "partial"
        p = pushes(rest.pop(0))
        if p is None or len(p) < 2 or to_num(p[0]) != left - 1:
            return "none"


class Checker:
    def __init__(self):
        self.value, self.at, self.open, self.made, self.tx = {}, {}, {}, [], {}   # every coin's amount; coin -> [(offset, number)]; ...

    def apply(self, blk, count):
        reward, fees = SUBSIDY, []
        for t in blk.txs[1:] + blk.txs[:1]:
            coinbase = t is blk.txs[0]
            self.tx[t.txid] = t
            flot, inp = [], 0
            for txid, vout, _ in t.ins:
                if coinbase:
                    inp += SUBSIDY
                    continue
                for o, n in sorted(self.at.pop((txid, vout), [])):
                    flot.append((inp + o, n))
                inp += self.value.pop((txid, vout))
            if count and all(o for o, _ in flot):
                prev = t.ins[0][0]
                chain = self.open.get(prev, []) + [t.txid]
                got = read_doginal([self.tx[x].ins[0][2] for x in chain])
                if got == "partial":
                    self.open.pop(prev, None)
                    self.open[t.txid] = chain
                elif got != "none":
                    self.open.pop(prev, None)
                    flot.append((0, {"id": chain[0], "last": chain[-1], "parts": len(chain), "height": blk.height, "kind": got[1], "body": got[2]}))
            if coinbase:
                flot += fees
            flot.sort(key=lambda f: f[0])
            start = 0
            for vout, (value, _) in enumerate(t.outs):
                while flot and flot[0][0] < start + value:
                    o, n = flot.pop(0)
                    self.put(n, ((t.txid, vout), o - start))
                self.value[t.txid, vout] = value
                start += value
            if coinbase:
                for _, n in flot:
                    self.put(n, None)
            else:
                fees += [(reward + o - start, n) for o, n in flot]
                reward += inp - start

    def put(self, n, where):
        if isinstance(n, dict):
            self.made.append(n)
            n = len(self.made) - 1
        if where:
            # Two can share one spot: when a transaction's coins are all worth zero, its Doginal takes up no room in the fee.
            # ord-dogecoin then forgets where the first one is; following both is the safe choice.
            self.at.setdefault(where[0], []).append((where[1], n))


# ---------- random chains ----------
def random_block(rng, height, prev, coins, hot, opens, count, salt=0):
    """coins: {coin: value} unspent (changed here). hot: coins likely to hold Doginals. opens: [(txid, outputs, left)] unfinished."""
    txs, fees, fresh = [], 0, []
    for _ in range(rng.randint(0, 14) if count else 3):
        if len(coins) < 5:
            break
        ins, pick = [], []
        go_on = [o for o in opens if any((o[0], v) in coins for v in range(o[1]))]
        kind = rng.random()
        script = push(b"sig") + push(b"key")
        nxt = None
        if go_on and kind < .35:                       # carry on with an unfinished one (sometimes wrongly)
            o = rng.choice(go_on)
            pick = [next((o[0], v) for v in rng.sample(range(o[1]), o[1]) if (o[0], v) in coins)]
            left = o[2]
            take = rng.randint(1, left) if rng.random() < .9 else 0
            script = b"".join(num(left - 1 - i) + push(rng.randbytes(rng.randint(0, 90))) for i in range(take)) if rng.random() < .9 else script
            script += push(b"sig") * rng.randint(0, 2)
            nxt = left - take
        elif kind < .65:                               # a new one, in one or several parts, with odd cases
            n = rng.choice([1, 1, 1, 2, 3, 20])
            take = rng.randint(0, n) if n > 1 else 1
            body = rng.randbytes(rng.choice([0, 5, 60, 80, 200] + [300] * (rng.random() < .1)))
            script = push(b"ord") + (num(n) if rng.random() < .97 else b"\0") + push(b"text/plain") + b"".join(num(n - 1 - i) + push(body) for i in range(take))
            if rng.random() < .1:
                script += rng.choice([b"\xac", num(11) + push(rng.randbytes(32)), b"\x4d", push(b"x")])
            if rng.random() < .05:
                script = b"\x4c\x03ord" + script[4:]
            nxt = n - take
        want = rng.choice([1, 1, 2, 3, 5])
        while len(pick) < want:
            pool = [c for c in (hot if rng.random() < .6 else coins) if c in coins and c not in pick]
            if not pool:
                break
            pick.append(rng.choice(pool))
        if not pick:
            continue
        for i, c in enumerate(pick):
            ins.append((c[0], c[1], script if i == 0 else push(b"ord") + num(1) + push(b"t/p") + num(0) + push(b"no") if rng.random() < .1 else push(b"s")))
        total = sum(coins.pop(c) for c in pick)
        fee = rng.choice([0, 0, min(total, 1000), total // 2, total if rng.random() < .3 else 0])
        left, outs = total - fee, []
        for _ in range(rng.randint(0, 3)):
            v = rng.choice([0, min(1, left), left // 3, left // 2, min(left, 100_000)])
            outs.append((v, b"\x76\xa9\x14" + rng.randbytes(20) + b"\x88\xac")); left -= v
        outs.append((left, rng.choice([b"\xa9\x14" + rng.randbytes(20) + b"\x87", b"\x6a\x01x", b""])))
        t = Tx(ins, outs)
        fees += fee
        for v, o in enumerate(outs):
            coins[t.txid, v] = o[0]
            hot.append((t.txid, v))
        if nxt:
            opens.append((t.txid, len(outs), nxt))
        txs.append(t)
    pay = SUBSIDY + fees - (rng.choice([1, fees, SUBSIDY // 2]) if rng.random() < .15 else 0)      # some miners leave money behind
    a = rng.choice([pay, pay // 2, SUBSIDY if SUBSIDY < pay else pay])
    tag = push(height.to_bytes(3, "little"))                       # at block 6,582,895 this reads "ord"!
    extra = rng.choice([num(2) + push(b"pool") + num(1) + push(b"x"), num(1) + push(b"pool/plain") + num(0) + push(b"hi"), push(b"extra")])
    cb = Tx([(NULL, 0xffffffff, tag + extra + push(struct.pack("<I", salt)))], [(a, b"\x51"), (pay - a, b"\x52")])
    coins[cb.txid, 0], coins[cb.txid, 1] = a, pay - a
    if fees:
        hot += [(cb.txid, 0), (cb.txid, 1)]
    del hot[:-60], opens[:-8]
    return Block(prev, height, [cb] + txs, merged=rng.random() < .5, salt=salt)


# ---------- the pretend node ----------
class Node:
    def __init__(self):
        self.lock, self.blocks, self.first, self.calls, self.lie = threading.RLock(), [], 0, {}, None
        node = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            wbufsize = -1                            # one write per answer

            def log_message(self, *a):
                pass

            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                if self.headers.get("Authorization") != "Basic dTpw":
                    self.send_response(401); self.send_header("Content-Length", "0"); self.end_headers(); return
                q = json.loads(body)
                try:
                    r, e = node.answer(q["method"], q["params"]), None
                except LookupError as x:
                    r, e = None, {"code": -5, "message": str(x)}
                b = json.dumps({"result": r, "error": e, "id": 1}).encode()
                self.send_response(500 if e else 200); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.http.daemon_threads = True
        self.port = self.http.server_port
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def set(self, blocks):
        with self.lock:
            self.blocks, self.first = list(blocks), blocks[0].height
            self.by_hash = {b.hash: b for b in blocks}
            self.txs = {t.txid: (t, b) for b in blocks for t in b.txs}
            self.spent = {(i[0], i[1]) for b in blocks for t in b.txs for i in t.ins}

    def answer(self, m, p):
        with self.lock:
            self.calls[m] = self.calls.get(m, 0) + 1
            if m == "getblockchaininfo":
                b = self.blocks[-1]
                return {"chain": "main", "blocks": b.height, "bestblockhash": b.hash[::-1].hex()}
            if m == "getblockhash":
                i = p[0] - self.first
                if not 0 <= i < len(self.blocks):
                    raise LookupError("Block height out of range")
                return self.blocks[i].hash[::-1].hex()
            h = bytes.fromhex(p[0])[::-1]
            if m in ("getblock", "getblockheader"):
                b = self.by_hash.get(h)
                if not b:
                    raise LookupError("Block not found")
                return b.raw.hex() if m == "getblock" else {"height": b.height, "confirmations": self.blocks[-1].height - b.height + 1}
            if m == "getrawtransaction":
                if h not in self.txs:
                    raise LookupError("No such transaction")
                t, b = self.txs[h]
                raw = (self.lie or t).raw.hex()
                return raw if not p[1] else {"hex": raw, "blockhash": b.hash[::-1].hex() if b else None}
            if m == "gettxout":
                t = self.txs.get(h)
                return {"value": 1} if t and p[1] < len(t[0].outs) and (h, p[1]) not in self.spent else None
            raise LookupError(m)
