"""Names, checked against a second, plain reading of the rules and against the open standard's own test cases
(tests/vectors, public domain, from github.com/jonheaven/dns)."""
import hashlib
import json
import random
import re
import time
from pathlib import Path

import pytest

import sim
from sim import Block, Checker, Node, Tx, SUBSIDY, name_of, num, push, random_block
from test_dawg import START, Dawg, exe, same  # noqa: F401

TEXT = (Path(__file__).parent / "vectors/names.json").read_text()
# The address in the standard's examples has a wrong check digit, and ÐAWG refuses those; a right one makes the examples count.
VEC = json.loads(TEXT.replace("D8mZsgKwmSQWYRPEMCcm8KzNFj1JVF5UpA", name_of(b"\x76\xa9\x14" + b"\x33" * 20 + b"\x88\xac")))
ID = re.compile(r"[0-9a-fA-F]{64}i(0|[1-9][0-9]{0,9})")


def h160(b):
    return hashlib.new("ripemd160", hashlib.sha256(b).digest()).digest()


class Person:
    def __init__(self, i, long=False):
        self.key = b"\4" + bytes([i]) * 64 if long else b"\2" + bytes([i]) * 32
        self.script = b"\x76\xa9\x14" + h160(self.key) + b"\x88\xac"
        self.address = name_of(self.script)


FOLK = [Person(1), Person(2), Person(3), Person(4, long=True)]
SEEN = {"names": 0, "records": 0, "by commit": 0, "moved": 0}
WORDS = ["ann", "bob", "cat-1", "dee", "eve", "fay", "gus", "hal"]


# ---------- the plain checker ----------
def plain(name):
    if "\uff0e" in name:
        return None
    s = "".join(chr(ord(c) - 0xfee0) if "\uff01" <= c <= "\uff5e" else c for c in name)
    s = "".join(c.lower() if c.isascii() else c for c in s)
    return s if re.fullmatch(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.(doge|dogecoin)", s) else None


def reading(kind, body, own):
    """(what, name, records, work) or None"""
    if kind.decode("latin1").split(";")[0].strip().lower() not in ("text/plain", "application/json"):
        return None
    try:
        s = body.decode()
    except UnicodeDecodeError:
        return None
    if not s.lstrip().startswith("{"):
        first = (s.split() or [""])[0]
        return ("reg", plain(first), {}, {}) if plain(first) else None
    try:
        o = json.loads(re.sub(r",\s*([}\]])", r"\1", s))
    except ValueError:
        return None
    if o.get("p") != "dns" or not isinstance(o.get("name"), str) or not plain(o["name"]):
        return None
    more = o["config"] if isinstance(o.get("config"), dict) and o.get("op") not in ("reg", "register") else {}
    found = lambda *ks: next((d[k] for d in (o, more) for k in ks if k in d), None)  # noqa: E731
    texts = lambda *ks: (lambda v, there: v if isinstance(v, str) or not there else "?")(found(*ks), any(k in d for d in (o, more) for k in ks))  # noqa: E731
    rec = {}
    site, url, pay = texts("site", "relay", "insc", "html"), texts("url", "website"), texts("address", "rev")
    if site is None:
        m = o.get("map", more.get("map"))
        if isinstance(m, dict) and 0 < len(m) <= 2000 and all(re.fullmatch(r"/[^\s?#\\]*", k) and not {".", ".."} & set(k.split("/")) and isinstance(v, str) and ID.fullmatch(v) for k, v in m.items()):
            rec["site"] = own
    elif site == "" or ID.fullmatch(site):
        rec["site"] = site.lower()
    if url is not None and (url == "" or re.fullmatch(r"(?i)https?://[^/\s]\S*", url)):
        rec["url"] = url
    if pay is not None and (pay == "" or good_address(pay)):
        rec["address"] = pay
    op = o.get("op")
    if "op" in o and not isinstance(op, str):
        return None
    if op is None:
        return ("config", plain(o["name"]), rec, {}) if rec else None
    what = {"reg": "reg", "register": "reg", "config": "config", "update": "config", "upd": "config"}.get(op)
    return (what, plain(o["name"]), rec, {k: o[k] for k in ("bitworkc", "bitworkr") if k in o}) if what else None


def good_address(a):
    n = 0
    for c in a:
        if c not in sim.B58:
            return False
        n = n * 58 + sim.B58.index(c)
    d = n.to_bytes(25, "big") if n < 256**25 else b""
    return len(d) == 25 and d[0] in (30, 22) and sim.dsha(d[:21])[:4] == d[21:]


def on_stack(script):
    out, i = [], 0
    while i < len(script):
        op = script[i]
        if op == 0:
            out.append(b""); i += 1
        elif op == 0x4f:
            out.append(b"\x81"); i += 1
        elif 0x51 <= op <= 0x60:
            out.append(bytes([op - 0x50])); i += 1
        else:
            h, n = {76: (2, script[i + 1:i + 2]), 77: (3, script[i + 1:i + 3])}.get(op, (1, bytes([op])))
            if op > 77:
                return None
            n = int.from_bytes(n, "little")
            out.append(script[i + h:i + h + n]); i += h + n
    return out


def small(d):
    """The shortest way to put d on the stack."""
    if len(d) == 1 and 1 <= d[0] <= 16:
        return bytes([0x50 + d[0]])
    return b"\x4f" if d == b"\x81" else push(d)


def fixed_lock(key, data):
    return push(key) + b"\xad" + b"".join(small(d) + b"\x88" if len(d) <= 20 else b"\xa9\x14" + h160(d) + b"\x88" for d in reversed(data)) + b"\x51"


def old_lock(key, data):
    return push(key) + b"\xad" + b"\x75" * len(data) + b"\x51"


class Names(Checker):
    """name -> [doginal, rank, holder script or None, since, records]"""
    def __init__(self):
        super().__init__()
        self.names, self.is_name, self.where = {}, {}, {}

    def apply(self, blk, count):
        for i, t in enumerate(blk.txs):
            self.where[t.txid] = (blk.height, i)
        super().apply(blk, count)
        if not count:
            return
        for i, t in enumerate(blk.txs):
            ops = [(n, new, went and self.script(went)) for n, new, _, went in self.ops[t.txid]]
            for n, new, to in ops:
                name = None if new else self.is_name.get(n)
                if name and self.names[name][2] != to:
                    self.names[name][2:] = [to, blk.height, {}]
            for n, new, to in ops:
                m = self.made[n]
                if new and i and m["parts"] == 1:
                    self.says(blk, i, t, n, m, to)

    def says(self, blk, i, t, n, m, to):
        r = reading(m["kind"], m["body"], t.txid[::-1].hex() + "i0")
        if not r:
            return
        what, name, rec, work = r
        prev, vout, script = t.ins[0]
        for k, txid in () if what == "config" else (("bitworkc", prev), ("bitworkr", t.txid)):
            if k in work and not (isinstance(work[k], str) and re.fullmatch("[0-9a-f]{1,64}", work[k]) and txid[::-1].hex().startswith(work[k])):
                return
        st = on_stack(script) or [b""]
        lock, data = st[-1], st[:-2]
        h, at = self.where[prev]
        in_time = self.tx[prev].outs[vout][1] == b"\xa9\x14" + h160(lock) + b"\x87" and blk.height - h <= 30
        k = lock[0] if lock else 0
        by = h160(lock[1:1 + k]) if k in (33, 65) and lock[1 + k:2 + k] == b"\xad" else None
        signed = in_time and by and to == b"\x76\xa9\x14" + by + b"\x88\xac"
        old = self.names.get(name)
        if what == "reg":
            rank = (h, at, vout) if in_time and k == 33 and lock[1] in (2, 3) and lock == fixed_lock(lock[1:34], data) else (blk.height, i, 0)
            if old and (rank >= old[1] or blk.height > old[1][0] + 30):
                return
            if old:
                del self.is_name[old[0]]
            self.names[name] = [n, rank, to, blk.height, {k: v for k, v in rec.items() if v} if signed else {}]
            self.is_name[n] = name
        elif old and signed and old[2] == to:
            old[4] = {k: v for k, v in {**old[4], **rec}.items() if v}


# ---------- random chains full of names ----------
def body(rng, about=None):
    word = about or rng.choice(WORDS) + rng.choice([".doge", ".doge", ".dogecoin"])
    word = rng.choice([word] * 6 + [word.upper(), word.replace("a", "\uff41"), word.replace(".", "\uff0e"), "-" + word, "x." + word, word + "."])
    if rng.random() < (.05 if about else .45):
        return word + rng.choice(["", "", "\n", " hello"]), b"text/plain"
    j = {"p": rng.choice(["dns"] * 9 + ["DNS", "sns"]), "op": rng.choice(["reg", "register", "config", "config", "config", "upd", "update", "Config", "transfer", None, 7]), "name": word}
    if j["op"] is None:
        del j["op"]
    rec = {}
    for k, vs in (("site", ["ab" * 32 + "i0", "", "zz", 7, None, "AB" * 32 + "i0", " " + "ab" * 32 + "i0"]), ("url", ["https://a.example/x", "HTTPS://A.b", "https:///x", "", "a.example", "http://b c"]), ("address", [p.address for p in FOLK] + ["", "D" * 34]),
                  ("map", [{"/": "cd" * 32 + "i0"}, {"x": "cd" * 32 + "i0"}, {}, {"/a/../b": "cd" * 32 + "i0"}, 5]), ("website", ["https://c.example"]), ("rev", [""])):
        if rng.random() < .4:
            rec[k] = rng.choice(vs)
    j.update({"config": rec} if rng.random() < .2 else rec)
    if rng.random() < .15:
        j[rng.choice(["bitworkc", "bitworkr"])] = rng.choice(["0", "1", "a", "", "X", 5, "00000000"])
    s = json.dumps(j)
    if rng.random() < .1:
        s = s[:-1] + ",}" if rng.random() < .7 else s[:-1]
    return s, rng.choice([b"text/plain", b"application/json", b"Text/Plain ;charset=utf-8", b"text/html"])


def reveal(coin, value, key, lock, data, to):
    return Tx([(*coin, b"".join(num(0) if d == b"" else push(d) for d in data) + push(b"sig") + push(lock))], [(value, to)])


class NameChain:
    def __init__(self, seed):
        self.rng, self.blocks, self.salt = random.Random(seed), [], 0
        self.states = [({}, [], [], [], [], [])]
        for _ in range(25):
            self.grow(count=False)

    def grow(self, n=1, count=True):
        rng = self.rng
        for _ in range(n):
            coins, hot, opens, dunes, wait, held = (type(x)(x) for x in self.states[-1])
            h = self.blocks[-1].height + 1 if self.blocks else START - 25
            prev = self.blocks[-1].hash if self.blocks else b"\0" * 32
            b = random_block(rng, h, prev, coins, hot, opens, count, self.salt, dunes)
            txs = b.txs
            for _ in range(rng.randint(0, 7) if count else 0):
                kind = rng.random()
                rich = [c for c, v in coins.items() if v > 10_000 and c[0] != txs[0].txid]
                ready = [w for w in wait if w[0] in coins]
                mine = [x for x in held if x[0] in coins]
                if kind < .45 and rich:                       # a commit
                    c, who = rng.choice(rich), rng.choice(FOLK)
                    v = coins.pop(c)
                    about = None
                    if mine and rng.random() < .65:           # the holder of a name says something about it
                        _, about, who = rng.choice(mine)
                    text, mime = body(rng, about)
                    word, text = plain(text.split()[0]) or about, text.encode()
                    data = [b"ord", b"\1", mime, b"", text]
                    lock = (fixed_lock if rng.random() < .7 else old_lock)(who.key, data)
                    outs = [(v - 5000, rng.choice(FOLK).script)] * (rng.random() < .5)
                    outs.insert(rng.randint(0, len(outs)), (5000, b"\xa9\x14" + h160(lock) + b"\x87"))
                    if len(outs) == 1:
                        outs.append((v - 5000, b"\x51"))
                    t = Tx([(*c, push(b"s"))], outs)
                    at = next(i for i, o in enumerate(outs) if o[0] == 5000)
                    wait.append(((t.txid, at), who, lock, data, word))
                elif kind < .85 and ready:                    # a reveal: sometimes changed on the way, or to someone else
                    c, who, lock, data, word = rng.choice(ready)
                    if rng.random() < .1:
                        data = data[:4] + [body(rng)[0].encode()]
                    to = who if rng.random() < .8 else rng.choice(FOLK)
                    if rng.random() < .1 and rich:            # not from its own lock at all
                        c = rng.choice(rich)
                    t = reveal(c, coins.pop(c), who.key, lock, data, to.script)
                    if word:
                        held.append(((t.txid, 0), word, to))
                elif mine and rng.random() < .5:                                    # moves, some to the same person, some as fees
                    c, word, who = rng.choice(mine)
                    v, to = coins.pop(c), rng.choice([who, rng.choice(FOLK)])
                    t = Tx([(*c, push(b"s"))], [(v, to.script)])
                    held.append(((t.txid, 0), word, to))
                else:
                    continue
                for v, o in enumerate(t.outs):
                    coins[t.txid, v] = o[0]
                txs.append(t)
            hot += [x[0] for x in held[-2:]]
            self.blocks.append(Block(prev, h, txs, salt=self.salt))
            self.states.append((coins, hot, opens, dunes, wait[-40:], held[-80:]))

    def drop(self, n):
        del self.blocks[-n:], self.states[-n:]
        self.salt += 1

    def checked(self):
        c = Names()
        for b in self.blocks:
            c.apply(b, b.height >= START)
        c.top = self.blocks[-1].height
        return c


def page(d, name):
    code, j = d.js(f"/api/v1/names/{name}?behind=ok")
    assert code == 200, j
    return j


def same_names(d, c):
    same(d, c)
    k, held = d.keys, {}
    assert {x.decode() for x in k.get(b"n", ())} == set(c.names)
    assert {int.from_bytes(x, "big") for x in k.get(b"m", ())} == set(c.is_name) == {v[0] for v in c.names.values()}
    for w in WORDS:
        for e in (".doge", ".dogecoin"):
            j, want = page(d, w + e), c.names.get(w + e)
            if not want:
                assert j["free"] is True
                continue
            n, rank, to, since, rec = want
            g = j["name"]
            assert j["free"] is False and (g["number"], g["inscription"], g["registered_height"], g["held_since"], g["holder"]) == \
                (n, c.made[n]["id"][::-1].hex() + "i0", rank[0], since, name_of(to)) if to is not None else g["holder"] is None, (g, want)
            assert {x: g[x] for x in ("site", "url", "address") if g[x]} == rec, (w + e, g, want)
            assert g["final"] is (c.top > rank[0] + 30)
            if to is not None:
                held.setdefault(name_of(to), set()).add(w + e)
    assert sum(map(len, held.values())) == len(k.get(b"h", ()))
    for who, ns in held.items():
        assert {x["name"] for x in d.js(f"/api/v1/names/addresses/{who}?behind=ok")[1]["names"]} == ns
    assert d.js("/status")[1]["names"] == len(c.names)


@pytest.fixture(autouse=True)
def neighbours(monkeypatch):
    monkeypatch.setattr(sim, "PEOPLE", sim.PEOPLE + [p.script for p in FOLK] * 2)


@pytest.mark.parametrize("seed", range(12))
def test_names_match_a_second_reading_of_the_rules(exe, tmp_path, seed):  # noqa: F811
    ch, node = NameChain(seed), Node()
    ch.grow(90)
    node.set(ch.blocks)
    d = Dawg(exe, node, tmp_path)
    seen = SEEN
    try:
        for i in range(5):
            d.wait(ch.blocks[-1])
            c = ch.checked()
            same_names(d, c)
            seen["names"] += len(c.names)
            seen["records"] += sum(bool(v[4]) for v in c.names.values())
            seen["by commit"] += sum(v[1] != (*c.where[c.made[v[0]]["id"]], 0) for v in c.names.values())
            seen["moved"] += sum(v[3] != c.made[v[0]]["height"] for v in c.names.values())
            if i % 2:
                d.kill()                                      # a sudden stop, then a different ending of the chain
            n = ch.rng.randint(1, 30)
            ch.drop(n)
            ch.grow(n + ch.rng.randint(1, 5))
            node.set(ch.blocks)
            if i % 2:
                d.start()
        assert seed < 11 or min(seen.values()) > 25, seen     # the chains really had all of it
    finally:
        d.kill()


# ---------- the standard's own cases ----------
def play(steps, start):
    """Turns a sequence into blocks starting at `start` (= its height 95). Fillers keep every transaction at its stated place."""
    base, last = 95, max(s["h"] for s in steps) + 1
    who = {"A": FOLK[0], "B": FOLK[1]}
    plan = {h: {} for h in range(base - 40, last + 1)}         # height -> place -> maker(coin) -> Tx
    fund = Tx([(b"\5" * 32, 0, b"")], [(100_000, b"\x51")] * 600)
    use = iter((fund.txid, v) for v in range(600))
    chain, name_at = [], None

    def place(h, at, t):
        while at in plan[h]:
            at += 1
        plan[h][at] = t
        return t
    todo, i = [], 0
    while i < len(steps):
        todo.append(steps[i:i + 1])
        if i + 1 < len(steps) and steps[i + 1].get("sameTxAsMove"):
            todo[-1] = steps[i:i + 2]
            i += 1
        i += 1
    for group in todo:
        s = group[-1]
        if s["op"] == "move" and len(group) == 1:
            t = place(s["h"], s.get("tx", 7), Tx([(*name_at, b"")], [(100_000, who[s["to"]].script if s["to"] else b"\x6a")]))
            name_at = (t.txid, 0)
            continue
        signer, to = who[s.get("signer", s["owner"])], who[s["owner"]]
        data = [b"ord", b"\1", b"text/plain", b"", s["body"].encode()]
        lock = (fixed_lock if s.get("committed") else old_lock)(signer.key, data)
        cm = s.get("commit", {"h": s["h"] - 1, "tx": 20, "vout": 0})
        commit = place(cm["h"], cm["tx"], Tx([(*next(use), b"")], [(100_000, b"\x51" if s.get("unlocked") else b"\xa9\x14" + h160(lock) + b"\x87")]))
        t = reveal((commit.txid, 0), 100_000, signer.key, lock, data, to.script)
        if len(group) == 2:                                    # one transaction moves the name and makes the record
            t = Tx(t.ins + [(*name_at, b"")], [(100_000, to.script), (100_000, who[group[0]["to"]].script)])
            name_at = (t.txid, 1)
        place(s["h"], s.get("tx", 7), t)
        if s["op"] == "register" and name_at is None:
            name_at = (t.txid, 0)
    prev = b"\0" * 32
    for h, txs in plan.items():
        cb = Tx([(sim.NULL, 0xffffffff, push(h.to_bytes(3, "little")))], [(SUBSIDY, b"\x51")])
        full = [txs.get(i) or Tx([(*next(use), b"")], [(100_000, b"\x51")]) for i in range(1, max(txs, default=0) + 1)]
        if h == base - 40:
            full = [fund]
        chain.append(Block(prev, start + h - base, [cb] + full))
        prev = chain[-1].hash
    return chain, fund


A = {"op": "register", "owner": "A", "body": "ann.doge", "tx": 1, "committed": True}
B = {"op": "register", "h": 100, "tx": 5, "owner": "B", "body": "ann.doge"}
SITE = "ab" * 32 + "i0"
CONFIG = {"op": "config", "body": json.dumps({"p": "dns", "op": "config", "name": "ann.doge", "site": SITE})}
LONG = "abcdefghijklmno.doge"                                  # 20 letters: the longest text a lock holds as it is
MORE = [(i, s, {"name": n, "owner": o, "records": {"site": SITE} if site else {}}) for i, s, n, o, site in [
    ("commit-30-blocks-old", [B, {**A, "h": 129, "commit": {"h": 99, "tx": 2, "vout": 0}}], "ann.doge", "A", 0),
    ("commit-31-blocks-old", [B, {**A, "h": 130, "commit": {"h": 99, "tx": 2, "vout": 0}}], "ann.doge", "B", 0),
    ("last-block-it-can-change", [B, {**A, "h": 130, "commit": {"h": 100, "tx": 2, "vout": 0}}], "ann.doge", "A", 0),
    ("one-block-too-late", [{**B, "h": 99}, {**A, "h": 130, "commit": {"h": 100, "tx": 2, "vout": 0}}], "ann.doge", "B", 0),
    ("twenty-letters", [{**B, "body": LONG}, {**A, "h": 110, "body": LONG, "commit": {"h": 99, "tx": 2, "vout": 0}}], LONG, "A", 0),
    ("buyers-first-words-in-the-sale-itself", [{**A, "h": 100}, {"op": "move", "h": 120, "to": "B"}, {**CONFIG, "h": 120, "owner": "B", "sameTxAsMove": True}], "ann.doge", "B", 1),
    ("holders-words", [{**A, "h": 100}, {**CONFIG, "h": 110, "owner": "A"}], "ann.doge", "A", 1),
    ("words-with-a-made-up-signature", [{**A, "h": 100}, {**CONFIG, "h": 110, "owner": "A", "unlocked": True}], "ann.doge", "A", 0),
    ("a-name-given-with-a-made-up-signature", [{**A, "h": 100, "unlocked": True, "body": CONFIG["body"].replace("config", "reg")}], "ann.doge", "A", 0),
    ("a-name-made-with-its-site", [{**A, "h": 100, "body": CONFIG["body"].replace("config", "reg")}], "ann.doge", "A", 1),
]]


@pytest.mark.parametrize("seq", VEC["sequences"] + [{"id": i, "steps": s, "expect": e} for i, s, e in MORE], ids=lambda s: s["id"])
def test_the_standards_sequences(exe, tmp_path, seq):  # noqa: F811
    blocks, fund = play(seq["steps"], START)
    node = Node()
    node.set(blocks)
    d = Dawg(exe, node, tmp_path, **{"first-height": START - 39})
    try:
        d.wait(blocks[-1])
        w = seq["expect"]
        j = page(d, w["name"])
        if w.get("taken") is False:
            assert j["free"] is True
            return
        g = j["name"]
        assert g["holder"] == ({"A": FOLK[0], "B": FOLK[1]}[w["owner"]].address if w["owner"] else "script-" + hashlib.sha256(b"\x6a").hexdigest()[:40])
        assert {k: g[k] for k in ("site", "url", "address") if g[k]} == {k: v for k, v in w.get("records", {}).items() if k in ("site", "url", "address")}
    finally:
        d.kill()


def test_the_standards_messages(exe, tmp_path):  # noqa: F811
    """Each message in a chain of its own would be slow, so each name is registered first by its own message or by a helper."""
    blocks, prev, want = [], b"\0" * 32, []
    fund = Tx([(b"\5" * 32, 0, b"")], [(100_000, b"\x51")] * 400)
    use = iter((fund.txid, v) for v in range(400))
    me = FOLK[0]

    def add(txs):
        nonlocal prev
        h = START - 1 + len(blocks)
        blocks.append(Block(prev, h, [Tx([(sim.NULL, 0xffffffff, push(h.to_bytes(3, "little")))], [(SUBSIDY, b"\x51")])] + txs))
        prev = blocks[-1].hash

    def say(text):
        data = [b"ord", b"\1", b"text/plain", b"", text.encode()]
        lock = old_lock(me.key, data)
        c = Tx([(*next(use), b"")], [(100_000, b"\xa9\x14" + h160(lock) + b"\x87")])
        t = reveal((c.txid, 0), 100_000, me.key, lock, data, me.script)
        add([c, t])
        return t
    add([fund])
    ours = lambda n: bool(re.fullmatch(r"[a-z0-9-]+\.(doge|dogecoin)", n or ""))  # noqa: E731
    say("jon.doge")
    for v in VEC["vectors"]:
        if v.get("carrier") == "op_return" or len(v["body"].encode()) > 1200:
            continue
        if v.get("op") == "config":
            say('{"p":"dns","op":"config","name":"jon.doge","site":""}')
            t = say(v["body"])
            if "site_is_self" in v and v is [x for x in VEC["vectors"] if "site_is_self" in x][-1]:
                want.append(("site", t.txid[::-1].hex() + "i0" if v["site_is_self"] else None))
        else:
            say(v["body"])
            if ours(v.get("name")):
                want.append(("name", v["name"]))
    node = Node()
    node.set(blocks)
    d = Dawg(exe, node, tmp_path)
    try:
        d.wait(blocks[-1])
        have = {x["name"] for x in d.js(f"/api/v1/names/addresses/{me.address}?behind=ok")[1]["names"]}
        assert have == {n for k, n in want if k == "name"}, have
        for k, v in want:
            if k == "site":
                assert page(d, "jon.doge")["name"]["site"] == v
    finally:
        d.kill()


@pytest.mark.parametrize("v", [x for x in VEC["vectors"] if "site_is_self" in x], ids=lambda v: v["id"])
def test_the_standards_site_lists(v):
    own = "ef" * 32 + "i0"
    assert (reading(b"text/plain", v["body"].encode(), own)[2].get("site") == own) is v["site_is_self"]


def test_a_fixed_lock_is_the_standards_lock():
    for v in json.loads((Path(__file__).parent / "vectors/committed-envelope.json").read_text())["vectors"]:
        r = fixed_lock(bytes.fromhex(v["pubkey"]), [bytes.fromhex(x) for x in v["pushes_hex"]])
        assert r.hex() == v["redeem_hex"] and h160(r).hex() == v["p2sh_hash160"]


def test_nothing_is_called_free_when_it_isnt_known(exe, tmp_path):  # noqa: F811
    ch, node = NameChain(50), Node()
    ch.grow(40)
    node.set(ch.blocks)
    d = Dawg(exe, node, tmp_path, **{"stop-at": ch.blocks[-10].height})
    try:
        d.wait(ch.blocks[-10])
        assert d.get("/api/v1/names/zed.doge")[0] == 503                       # behind
        assert d.get("/api/v1/names/zed.doge?behind=ok")[0] == 200
        assert d.get("/api/v1/names/a.b.doge?behind=ok")[0] == 400
        assert d.get("/api/v1/names/zed.eth?behind=ok")[0] == 400
        d.kill()
        import sqlite3
        db = sqlite3.connect(tmp_path / "data/dawg.sqlite")
        db.execute("DELETE FROM meta WHERE k='names'")
        db.commit()
        db.close()
        d.start()                                                              # a folder from before names
        for _ in range(100):
            try:
                assert d.js("/status")[1]["names"] is None
                break
            except OSError:
                time.sleep(.05)
        code, j = d.js("/api/v1/names/zed.doge?behind=ok")
        assert code == 503 and "new data folder" in j["error"]
    finally:
        d.kill()
