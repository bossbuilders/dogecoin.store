"""A pretend Dogecoin chain and node, and a slow, plain checker.

The checker follows EVERY coin, the way ord-dogecoin does, and shares no code with ÐAWG. If both agree on random chains full
of odd cases, ÐAWG's shortcut (only following coins that hold Doginals) is sound."""
import hashlib
import json
import random
import re
import struct
import threading
from fractions import Fraction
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
        self.value, self.at, self.open, self.made, self.tx = {}, {}, {}, [], {}
        self.drc, self.dune = Drc20(), Dunes()   # every coin's amount; coin -> [(offset, number)]; ...

    def apply(self, blk, count):
        reward, fees = SUBSIDY, []
        self.ops = {t.txid: [] for t in blk.txs}       # transaction -> [(Doginal, new?, coin it left, coin it went to)]
        for t in blk.txs[1:] + blk.txs[:1]:
            coinbase = t is blk.txs[0]
            self.tx[t.txid] = t
            flot, inp = [], 0
            for txid, vout, _ in t.ins:
                if coinbase:
                    inp += SUBSIDY
                    continue
                for o, n in sorted(self.at.pop((txid, vout), [])):
                    flot.append((inp + o, n, (txid, vout), t.txid))
                inp += self.value.pop((txid, vout))
            if count and all(o for o, *_ in flot):
                prev = t.ins[0][0]
                chain = self.open.get(prev, []) + [t.txid]
                got = read_doginal([self.tx[x].ins[0][2] for x in chain])
                if got == "partial":
                    self.open.pop(prev, None)
                    self.open[t.txid] = chain
                elif got != "none":
                    self.open.pop(prev, None)
                    flot.append((0, {"id": chain[0], "last": chain[-1], "parts": len(chain), "height": blk.height, "kind": got[1], "body": got[2]}, None, t.txid))
            if coinbase:
                flot += fees
            flot.sort(key=lambda f: f[0])
            start = 0
            for vout, (value, _) in enumerate(t.outs):
                while flot and flot[0][0] < start + value:
                    o, *f = flot.pop(0)
                    self.put(f, ((t.txid, vout), o - start))
                self.value[t.txid, vout] = value
                start += value
            if coinbase:
                for _, *f in flot:
                    self.put(f, None)
            else:
                fees += [(reward + o - start, *f) for o, *f in flot]
                reward += inp - start

        if count:
            for i, t in enumerate(blk.txs[1:], 1):
                self.drc.apply(self, blk, t)
            for i, t in enumerate(blk.txs):
                self.dune.apply(blk, i, t)

    def script(self, coin):
        return self.tx[coin[0]].outs[coin[1]][1]

    def put(self, f, where):
        n, left, mover = f
        new = isinstance(n, dict)
        if new:
            self.made.append(n)
            n = len(self.made) - 1
        self.ops[mover].append((n, new, left, where and where[0]))
        if where:
            # Two can share one spot: when a transaction's coins are all worth zero, its Doginal takes up no room in the fee.
            # ord-dogecoin then forgets where the first one is; following both is the safe choice.
            self.at.setdefault(where[0], []).append((where[1], n))


# ---------- the plain token checkers ----------
B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def name_of(script):
    """The address a script pays, or a stand-in for scripts without one."""
    if len(script) == 25 and script[:3] == b"\x76\xa9\x14" and script[23:] == b"\x88\xac":
        d = b"\x1e" + script[3:23]
    elif len(script) == 23 and script[:2] == b"\xa9\x14" and script[22:] == b"\x87":
        d = b"\x16" + script[2:22]
    else:
        return "script-" + hashlib.sha256(script).hexdigest()[:40]
    d += dsha(d)[:4]
    n, out = int.from_bytes(d, "big"), ""
    while n:
        n, x = divmod(n, 58)
        out = B58[x] + out
    return out


def amount(text):
    """(value, decimal places written), or None if it isn't a plain number."""
    if not re.fullmatch(r"[0-9][0-9_]*(\.[0-9_]*)?", text) or text.endswith("."):
        return None
    whole, _, part = text.replace("_", "").partition(".")
    return (Fraction(int(whole + part), 10 ** len(part)), len(part)) if len(part) <= 18 else None


class Drc20:
    MAX = 2**64 - 1

    def __init__(self):
        self.tokens, self.held, self.waiting = {}, {}, {}          # name -> facts; (owner, name) -> [all, waiting]; Doginal -> (owner, name, n)

    def apply(self, chain, blk, t):
        for n, new, left, to in chain.ops[t.txid]:
            mine = to and to[0] == t.txid
            if not new:
                if n in self.waiting and left[0] == chain.made[n]["id"]:
                    who, tick, amt = self.waiting.pop(n)
                    self.held[who, tick][0] -= amt
                    self.held[who, tick][1] -= amt
                    self.held.setdefault((name_of(chain.script(to)) if mine else who, tick), [0, 0])[0] += amt
                continue
            m = chain.made[n]
            if m["parts"] > 1 or not mine or not m["kind"].startswith((b"text/plain", b"application/json")) or len(m["body"]) < 40:
                continue
            try:
                j = json.loads(m["body"].decode())
            except ValueError:
                continue
            if isinstance(j, dict) and j.get("p") == "drc-20":
                self.message(j, n, name_of(chain.script(to)), blk)

    def message(self, j, n, who, blk):
        text = lambda *ks: all(isinstance(j.get(k), str) for k in ks)  # noqa: E731
        if not text("tick", "op") or len(j["tick"].encode()) != 4:
            return
        tick = j["tick"].lower()
        tok = self.tokens.get(tick)
        if j["op"] == "deploy":
            if tok or not text("max") or any(j.get(k) is not None and not text(k) for k in ("lim", "dec")):
                return
            places = amount(j.get("dec") if j.get("dec") is not None else "18")
            top, lim = amount(j["max"]), amount(j["lim"] if j.get("lim") is not None else j["max"])
            if not places or places[0].denominator > 1 or places[0] > 18 or not top or not lim or not 0 < top[0] <= self.MAX or not 0 < lim[0] <= self.MAX:
                return
            top, lim = top[0] * 10 ** int(places[0]), lim[0] * 10 ** int(places[0])
            if top.denominator == lim.denominator == 1:
                self.tokens[tick] = {"shown": j["tick"], "n": n, "max": int(top), "lim": int(lim), "dec": int(places[0]), "minted": 0, "by": who, "height": blk.height, "last": blk.height}
            return
        if j["op"] not in ("mint", "transfer") or not text("amt") or not tok:
            return
        a = amount(j["amt"])
        if not a or a[1] > tok["dec"] or not a[0]:
            return
        a = int(a[0] * 10 ** tok["dec"])
        if j["op"] == "mint":
            if a <= tok["lim"] and tok["minted"] < tok["max"]:
                a = min(a, tok["max"] - tok["minted"])
                tok["minted"] += a
                tok["last"] = blk.height
                self.held.setdefault((who, tick), [0, 0])[0] += a
        else:
            h = self.held.get((who, tick), [0, 0])
            if a <= tok["max"] and h[0] - h[1] >= a:
                h[1] += a
                self.waiting[n] = (who, tick, a)


U = 2**128
CLAIM = 2**48
RESERVED = 6402364363415443603228541259936211926


def letters(n):
    out = ""
    n += 1
    while n:
        n, x = divmod(n - 1, 26)
        out = chr(65 + x) + out
    return out


def leb(n):
    """How Dunes messages write a number."""
    out = [n % 128]
    while n > 127:
        n = n // 128 - 1
        out.append(n % 128 + 128)
    return bytes(out[::-1])


def script_steps(b):
    """An ordinary script as pushes (bytes) and commands (numbers); None at the point where it's cut off."""
    i = 0
    while i < len(b):
        op, i = b[i], i + 1
        if op > 78:
            yield op
            continue
        if op > 75:
            w = {76: 1, 77: 2, 78: 4}[op]
            n, i, short = int.from_bytes(b[i:i + w], "little"), i + w, i + w > len(b)
        else:
            n, short = op, False
        if short or i + n > len(b):
            yield None
            return
        yield b[i:i + n]
        i += n


class Dunes:
    FIRST, PACE = 5_084_000, 175_000

    def __init__(self):
        self.all, self.names, self.coins, self.reserved = {}, {}, {}, 0          # id -> facts; number -> id; coin -> {id: amount}

    def shortest(self, height):
        done, part = divmod(height + 1 - self.FIRST, self.PACE)
        if done >= 12:
            return 0
        step = lambda k: sum(26**i for i in range(1, k + 1))  # noqa: E731
        return step(12 - done) - (step(12 - done) - step(11 - done)) * part // self.PACE

    @staticmethod
    def message(t):
        for _, s in t.outs:
            steps = list(script_steps(s))
            for i, want in enumerate((0x6a, b"D")):
                if i >= len(steps) or steps[i] != want:
                    if i < len(steps) and steps[i] is None:
                        return None
                    break
            else:
                return None if None in steps else b"".join(x for x in steps[2:] if isinstance(x, bytes))
        return None

    def apply(self, blk, index, t):
        loose = {}
        for a, v, _ in t.ins:
            for k, n in self.coins.pop((a, v), {}).items():
                loose[k] = loose.get(k, 0) + n
        msg = self.message(t)
        broken, pointer, edicts, tags = False, None, [], {}
        given = [{} for _ in t.outs]
        fresh = None
        if msg is not None:
            nums, i = [], 0
            while i < len(msg):
                n = 0
                while i < len(msg):
                    b, i = msg[i], i + 1
                    n = min(n * 128, U - 1)
                    n = min(n + (b if b < 128 else b - 127), U - 1)
                    if b < 128:
                        break
                nums.append(n)
            for k in range(0, len(nums), 2):
                if nums[k] == 0:
                    at, body = 0, nums[k + 1:]
                    for e in range(0, len(body) - len(body) % 3, 3):
                        at = min(at + body[e], U - 1)
                        if at >> 80 or 0 < at < 65536 or body[e + 2] > len(t.outs):
                            broken = True
                        else:
                            edicts.append((at, body[e + 1], body[e + 2]))
                    break
                if k + 1 < len(nums):
                    tags.setdefault(nums[k], nums[k + 1])
            fits = lambda tag, top: (lambda x: x if x is not None and x < top else None)(tags.pop(tag, None))  # noqa: E731
            pointer, places, spacers, symbol = fits(12, 2**32), fits(1, 39), fits(3, 2**27), fits(5, 0x110000)
            if symbol is not None and 0xd800 <= symbol < 0xe000:
                symbol = None
            limit, number, cap, premine, flags = tags.pop(6, None), tags.pop(4, None), tags.pop(20, None), tags.pop(22, 0), tags.pop(2, 0)
            limit = limit and min(limit, 2**64 - 1)
            when = [fits(x, 2**64) for x in (14, 18, 16, 8)]
            if premine:
                edicts.append((0, premine, 1))
            broken = broken or (cap or 0) * (limit or 0) + premine >= U or flags > 7 or any(x % 2 == 0 for x in tags)
            if flags & 1 and not (number is not None and (number < self.shortest(blk.height) or number >= RESERVED or number in self.names)):
                if number is None:
                    number, self.reserved = RESERVED + self.reserved, self.reserved + 1
                fresh = {"id": blk.height * 65536 + index, "left": U - 1, "name": number, "n": len(self.all), "spacers": spacers or 0, "places": places or 0, "symbol": symbol, "premine": 0,
                         "supply": 0, "burned": 0, "mints": 0, "block": blk.height, "etching": t.txid, "terms": (limit, cap, when) if flags & 2 and not broken else None}
        if not broken:
            pots = {e[0] ^ CLAIM: self.open(e[0] ^ CLAIM, blk.height) for e in edicts if e[0] & CLAIM}
            pots = {k: v for k, v in pots.items() if v is not None}
            full = dict(pots)
            for what, n, out in edicts:
                if out >= len(t.outs):
                    continue
                if what == 0:
                    if not fresh:
                        continue
                    fresh["premine"] = (fresh["premine"] + n) % U
                    n = min(n or U, fresh["left"])
                    fresh["left"] -= n
                    what = fresh["id"]
                else:
                    pot = pots if what & CLAIM else loose
                    what ^= what & CLAIM
                    if what not in pot:
                        continue
                    n = min(n or U, pot[what])
                    pot[what] -= n
                if n:
                    given[out][what] = (given[out].get(what, 0) + n) % U
            for k in pots:
                if pots[k] < full[k]:
                    self.all[k]["supply"] = (self.all[k]["supply"] + full[k] - pots[k]) % U
                    self.all[k]["mints"] += 1
        if fresh:
            fresh["supply"] = (U - 1 - fresh.pop("left") - fresh["premine"]) % U
            self.all[fresh["id"]], self.names[fresh["name"]] = fresh, fresh["id"]
        spots = [i for i, (_, s) in enumerate(t.outs) if s[:1] != b"\x6a"]
        rest = None if broken else pointer if pointer is not None and pointer < len(t.outs) else spots[0] if spots else None
        for k, n in loose.items():
            if rest is None:
                self.all[k]["burned"] = (self.all[k]["burned"] + n) % U
            elif n:
                given[rest][k] = (given[rest].get(k, 0) + n) % U
        for i, g in enumerate(given):
            if g and i in spots:
                self.coins[t.txid, i] = g
            elif g:
                for k, n in g.items():
                    self.all[k]["burned"] = (self.all[k]["burned"] + n) % U

    def open(self, k, height):
        d = self.all.get(k)
        if not d or not d["terms"]:
            return None
        limit, cap, (a, b, da, db) = d["terms"]
        top = 2**64 - 1
        start = [x for x in (a, None if da is None else min(d["block"] + da, top)) if x is not None]
        end = [x for x in (b, None if db is None else min(d["block"] + db, top)) if x is not None]
        if (start and height < max(start)) or (end and height >= min(end)) or (cap is not None and d["mints"] >= cap):
            return None
        return limit or 0


# ---------- random token messages ----------
PEOPLE = [b"\x76\xa9\x14" + bytes([i]) * 20 + b"\x88\xac" for i in range(4)] + [b"\xa9\x14" + b"\7" * 20 + b"\x87", b"\x51"]
TICKS = ["dogi", "DOGI", "wow!", "\u00e912", "\u00c912", "none"]


def drc20_body(rng):
    amt = lambda: rng.choice(["1", "10", "100", "250", "999", "1000", "0", "1.5", "0.25", "1.0", "1_0", "0010", "1e2", "-1", "", ".5", "5.", "1001", "7.123456789", "99999999999999999999999999999999999999999"][:rng.choice([6, 6, 6, 20])])  # noqa: E731
    op = rng.choices(["deploy", "mint", "transfer", "Mint"], [2, 7, 6, .3])[0]
    j = {"p": "drc-20", "op": op, "tick": rng.choice(TICKS[:rng.choice([2, 6])])}
    if op == "deploy":
        j["max"] = rng.choice(["21000", "5000", "1000.5", "18446744073709551615", "18446744073709551616", "0", "3000.0"])
        if rng.random() < .8:
            j["lim"] = rng.choice(["1000", "1000", "0", None, "30000", "1.5"])
        if rng.random() < .8:
            j["dec"] = rng.choice(["0", "1", "8", "18", "19", "18.0", "0.5", None])
    else:
        j["amt"] = amt()
    x = rng.random()
    if x < .04:
        j[rng.choice(list(j))] = rng.choice([5, None, True, ["1"], {"a": "b"}])
    elif x < .06:
        j.pop(rng.choice(list(j)))
    elif x < .08:
        j["tick"] = rng.choice(["abc", "abcde", ""])
    text = json.dumps(j, ensure_ascii=rng.random() < .5)
    if rng.random() < .05:
        text = text[:-1] + ', "amt": "10"}'            # the same field twice
    if rng.random() < .03:
        text = rng.choice([text[:-1], text + "x", "[" + text + "]", text.replace('"', "'")])
    return (" " * max(0, 41 - len(text.encode())) + text if rng.random() < .9 else text).encode()


def dune_script(rng, known, outs):
    tag = lambda k, v: leb(k) + leb(v)  # noqa: E731
    m = b""
    x = rng.random()
    if x < .3:                                          # a new Dune
        flags = 1 | rng.choice([0, 2, 2, 2]) | rng.choice([0, 0, 4]) | (rng.random() < .03) * 8
        m += tag(2, flags)
        if rng.random() < .9:
            m += tag(4, rng.choice([rng.randrange(26**6), rng.randrange(26**6), 5, RESERVED, 26**5]))
        for k, vs, p in ((1, [0, 2, 38, 39], .5), (3, [1, 5, 2**27], .3), (5, [0x1f415, 0xd800, 65], .3), (6, [100, 1000, 2**70], .8), (20, [1, 3, 50, 2**120], .5), (22, [0, 500, 2**127], .4),
                         (14, [6_582_850], .1), (18, [6_582_880], .1), (16, [0, 3], .1), (8, [4, 30], .1)):
            if rng.random() < p:
                m += tag(k, rng.choice(vs))
    if rng.random() < .15:
        m += tag(12, rng.choice([0, 1, 2, 9, 2**40]))
    if rng.random() < .06:
        m += tag(rng.choice([254, 10, 255, 77]), 1)
    if x > .1:                                          # mint and send
        ids = sorted(rng.choice(known[-6:] or [0]) | (CLAIM if rng.random() < .6 else 0) if rng.random() < .9 else rng.choice([0, 0, 3, 2**90]) for _ in range(rng.randint(1, 3)))
        m += b"\0"
        at = 0
        for i in ids:
            m += leb(i - at) + leb(rng.choice([0, 1, 30, 100, 5000, 2**128 - 1])) + leb(rng.choice([0, 0, 1, 2, outs, outs + 1] if rng.random() < .1 else [0, 0, 1]))
            at = i
        m += b"\5" * (rng.random() < .1)
    s = b"\x6a" + push(b"D")
    if len(m) > 40 and rng.random() < .5:
        s += push(m[:30]) + b"\x51" * (rng.random() < .3) + push(m[30:])
    else:
        s += push(m)
    return s + b"\5" * (rng.random() < .03)


# ---------- random chains ----------
def random_block(rng, height, prev, coins, hot, opens, count, salt=0, dunes=None):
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
            if rng.random() < .75:
                body = drc20_body(rng)
                n = take = 1
            script = push(b"ord") + (num(n) if rng.random() < .97 else b"\0") + push(rng.choice([b"text/plain", b"text/plain;charset=utf-8", b"application/json", b"image/png"][:rng.choice([2, 4])])) + b"".join(num(n - 1 - i) + push(body) for i in range(take))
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
            outs.append((v, rng.choice(PEOPLE) if rng.random() < .8 else b"\x76\xa9\x14" + rng.randbytes(20) + b"\x88\xac")); left -= v
        outs.append((left, rng.choice(PEOPLE + [b"\xa9\x14" + rng.randbytes(20) + b"\x87", b"\x6a\x01x", b"", b"\x05ab"[:rng.choice([1, 0, 3])]])))
        if dunes is not None and rng.random() < .4:
            outs.insert(rng.randint(0, len(outs)), (0, dune_script(rng, dunes, len(outs) + 1)))
            dunes.append(height * 65536 + len(txs) + 1)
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
    if dunes is not None:
        del dunes[:-12]
    return Block(prev, height, [cb] + txs, merged=rng.random() < .5, salt=salt)


# ---------- the pretend node ----------
class Node:
    def __init__(self):
        self.lock, self.blocks, self.first, self.calls, self.lie = threading.RLock(), [], 0, {}, None
        self.mempool, self.no_mempool = [], False          # transactions no block holds yet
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

    def save(self, folder, rng, extra=(), room=40):
        """Writes blocks the way Core does: several files, slightly out of order, some that lost out, unused space at the end."""
        folder.mkdir(parents=True, exist_ok=True)
        done = getattr(self, "saved", set())
        new = [b for b in [*self.blocks, *extra] if b.hash not in done]
        self.saved = done | {b.hash for b in new}
        order = sorted(range(len(new)), key=lambda i: new[i].height + rng.random() * 12)
        size = room
        n, room = getattr(self, "at", (0, size))
        for i in order:
            p = folder / f"blk{n:05}.dat"
            with open(p, "r+b" if p.exists() else "w+b") as f:
                f.seek(getattr(self, "end", 0))
                f.write(b"\xc0" * 4 + struct.pack("<I", len(new[i].raw)) + new[i].raw)
                self.end = f.tell()
                f.write(b"\0" * 500)
            room -= 1
            if not room:
                n, room, self.end = n + 1, size, 0
        self.at = (n, room)

    def answer(self, m, p):
        with self.lock:
            self.calls[m] = self.calls.get(m, 0) + 1
            if m == "getblockchaininfo":
                b = self.blocks[-1]
                return {"chain": "main", "blocks": b.height, "bestblockhash": b.hash[::-1].hex()}
            if m == "sendrawtransaction":
                raw = bytes.fromhex(p[0])
                t = next((t for t in getattr(self, "pending", []) if t.raw == raw), None)
                if t is None:
                    raise LookupError("TX decode failed")
                self.mempool.append(t)
                return t.txid[::-1].hex()
            if m == "getrawmempool":
                if self.no_mempool:
                    raise LookupError("getrawmempool")
                return [t.txid[::-1].hex() for t in self.mempool]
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
                return b.raw.hex() if m == "getblock" else {"height": b.height, "time": b.time, "confirmations": self.blocks[-1].height - b.height + 1}
            if m == "getrawtransaction" and h not in self.txs and any(t.txid == h for t in self.mempool):
                t = next(t for t in self.mempool if t.txid == h)
                return t.raw.hex() if not p[1] else {"hex": t.raw.hex()}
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
