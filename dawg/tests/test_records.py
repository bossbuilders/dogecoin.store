"""ÐSocial recovery records, checked against a second, plain reading of the rules, on random chains with replaced blocks and
sudden stops, and with the signed records of dsocial/spec/vectors.jsonl."""
import json
import random
import re
import sqlite3
import subprocess
import sys

import pytest

from sim import Block, Checker, Node, Tx, num, push, pushes, random_block
from test_dawg import HERE, START, Dawg, exe, same  # noqa: F401

sys.path.insert(0, str(HERE.parent / "dsocial/rules"))
import dsocial_rules  # noqa: E402

FIRST = 6_580_000
IDS = ["ds1" + c * 40 for c in "0a7"]
SEEN = {"one part": 0, "several parts": 0, "refused": 0}


# ---------- the plain checker ----------
def reading(body):
    """(identity, record) or None"""
    try:
        s = body.decode()
        o = json.loads(s)
    except ValueError:
        return None
    if not s.startswith('{"p":"dsocial","rec":{') or not s.endswith("}}") or list(o) != ["p", "rec"] or not isinstance(o["rec"], dict):
        return None
    text, rec = s[21:-1], o["rec"]
    if not isinstance(rec.get("id"), str) or not re.fullmatch("ds1[0-9a-f]{40}", rec["id"]) or len(text.encode()) > 32768:
        return None
    return (rec["id"], text) if rec.get("action") in ("social.id.recovery", "social.id.rotate", "social.id.recover") else None


class Records(Checker):
    def __init__(self):
        super().__init__()
        self.kept, self.where = [], {}

    def apply(self, blk, count):
        self.where.update({t.txid: (blk.height, i) for i, t in enumerate(blk.txs)})
        had = dict(self.open)
        n = len(self.made)
        super().apply(blk, count)
        for m in sorted(self.made[n:], key=lambda m: self.where[m["last"]]):
            h, i = self.where[m["last"]]
            parts = had.get(self.tx[m["last"]].ins[0][0], [m["id"]]) if m["parts"] > 1 else [m["id"]]
            r = reading(m["body"])
            if r and i and min(self.where[x][0] for x in parts) >= FIRST and self.opens_well(m["id"]):
                self.kept.append({"identity": r[0], "height": h, "place": i, "inscription": m["id"][::-1].hex() + "i0", "record": r[1]})
                SEEN["one part" if m["parts"] == 1 else "several parts"] += 1
            elif b'"dsocial"' in m["body"]:
                SEEN["refused"] += 1

    def opens_well(self, txid):                               # the opening words have to be whole in the first part
        return b"".join(pushes(self.tx[txid].ins[0][2])[4::2]).startswith(b'{"p":"dsocial","rec":{')


# ---------- random chains full of records ----------
def body(rng):
    rec = {"action": rng.choice(["social.id.recovery", "social.id.rotate", "social.id.recover"] * 4 + ["social.device.add", 5]), "id": rng.choice(IDS * 5 + ["ds1" + "G" * 40, None]),
           "x": rng.choice(["é\"\\", "y" * rng.randint(0, 500), {"id": "no"}, []])}
    s = json.dumps({"p": "dsocial", "rec": rec}, separators=(",", ":"), ensure_ascii=False)
    return rng.choice([s] * 12 + [s + " ", s[:-1], s.replace('"p":', '"p": '), s[:-1] + ',"y":{}}']).encode()


def split(rng, data):
    """The scripts of a Doginal: one or several parts, each in a few pushes."""
    size = rng.choice([30, 60, 75])
    bits = [data[i:i + size] for i in range(0, len(data), size)]
    left, scripts = len(bits), []
    per = rng.choice([1, 3, 100])
    for i in range(0, len(bits), per):
        s = b"" if i else push(b"ord") + num(left) + push(rng.choice([b"application/json", b"text/plain"]))
        for b in bits[i:i + per]:
            left -= 1
            s += num(left) + push(b)
        scripts.append(s + push(b"sig"))
    return scripts


class RecordChain:
    def __init__(self, seed, start=START):
        self.rng, self.start, self.blocks, self.salt, self.states = random.Random(seed), start, [], 0, [({}, [], [], [], [])]
        self.grow(25, count=False)

    def grow(self, n=1, count=True, put=()):
        rng = self.rng
        for _ in range(n):
            coins, hot, opens, dunes, going = (type(x)(x) for x in self.states[-1])
            h = self.blocks[-1].height + 1 if self.blocks else self.start - 25
            prev = self.blocks[-1].hash if self.blocks else b"\0" * 32
            txs = random_block(rng, h, prev, coins, hot, opens, count, self.salt, dunes).txs
            jobs = [(None, s) for s in put] + [(None, split(rng, body(rng))) for _ in range(rng.randint(0, 2) if count and not put else 0)]
            jobs += [g for g in going if g[0] in coins and rng.random() < .7]
            going = [g for g in going if g not in jobs]
            while jobs:
                at, scripts = jobs.pop(0)
                if at is None:                                # a coin that can't hold a Doginal
                    at = next((c for c, v in coins.items() if v > 10_000 and c not in hot and c[0] != txs[0].txid), None)
                    if at is None:
                        continue
                v = coins.pop(at)
                outs = [(v // 2, b"\x51"), (v - v // 2, b"\x52")] if at[0] in {b.txs[0].txid for b in self.blocks[:25]} else [(v, b"\x51")]
                t = Tx([(*at, scripts[0])], outs)
                coins.update({(t.txid, i): o[0] for i, o in enumerate(outs)})
                txs.append(t)
                if scripts[1:]:                               # the next part can follow in the same block or later
                    (jobs if put or rng.random() < .5 else going).append(((t.txid, 0), scripts[1:]))
            self.blocks.append(Block(prev, h, txs, salt=self.salt))
            self.states.append((coins, hot, opens, dunes, going))

    def drop(self, n):
        del self.blocks[-n:], self.states[-n:]
        self.salt += 1

    def checked(self):
        c = Records()
        for b in self.blocks:
            c.apply(b, b.height >= self.start)
        c.top = self.blocks[-1].height
        return c


def ask(d, path="", **more):
    out, cur = [], None
    while True:
        args = {"behind": "ok", "limit": 7, **(more if cur is None else {"cursor": cur})}
        code, j = d.js(f"/api/v1/social/records{path}?" + "&".join(f"{k}={v}" for k, v in args.items()))
        assert code == 200, j
        out += j["records"]
        cur = j["next_cursor"]
        if cur is None:
            return out


def same_records(d, c):
    same(d, c)
    assert ask(d) == c.kept
    for i in IDS:
        assert ask(d, "/" + i) == [r for r in c.kept if r["identity"] == i]
    late = c.top - 20
    assert ask(d, **{"from": late}) == [r for r in c.kept if r["height"] >= late]
    assert d.js("/status")[1]["records"] == len(c.kept)


@pytest.mark.parametrize("seed", range(10))
def test_records_match_a_second_reading_of_the_rules(exe, tmp_path, seed):  # noqa: F811
    ch, node = RecordChain(seed), Node()
    ch.grow(80)
    node.set(ch.blocks)
    d = Dawg(exe, node, tmp_path)
    try:
        for i in range(5):
            d.wait(ch.blocks[-1])
            same_records(d, ch.checked())
            if i % 2:
                d.kill()                                      # a sudden stop, then a different ending of the chain
            n = ch.rng.randint(1, 30)
            ch.drop(n)
            ch.grow(n + ch.rng.randint(1, 5))
            node.set(ch.blocks)
            if i % 2:
                d.start()
        assert seed < 9 or min(SEEN.values()) > 25, SEEN      # the chains really had all of it
    finally:
        d.kill()


def one(i, action="social.id.rotate", pad=0):
    return json.dumps({"p": "dsocial", "rec": {"action": action, "id": IDS[i], "x": "x" * pad}}, separators=(",", ":")).encode()


def scripts(data, parts=1):
    size = -(-len(data) // (parts * 20))
    bits = [data[i:i + size] for i in range(0, len(data), size)]
    out, per = [], -(-len(bits) // parts)
    for i in range(0, len(bits), per):
        out.append((b"" if i else push(b"ord") + num(len(bits)) + push(b"application/json")) + b"".join(num(len(bits) - 1 - j) + push(b) for j, b in enumerate(bits[i:i + per], i)))
    return out


def test_records_count_from_their_first_block(exe, tmp_path):  # noqa: F811
    ch, node = RecordChain(3, FIRST - 30), Node()
    ch.grow(29)
    two = scripts(one(0, pad=400), 2)
    assert ch.blocks[-1].height == FIRST - 2
    ch.states[-1][4].clear()
    ch.grow(put=[scripts(one(1)), two[:1]])                   # the block before the first: too early, and one begun too early
    begun = ch.blocks[-1].txs[-1]
    ch.states[-1][4].append(((begun.txid, 0), two[1:]))
    while ch.states[-1][4] and (begun.txid, 0) in ch.states[-1][0]:
        ch.grow(put=[scripts(one(2))])
    node.set(ch.blocks)
    d = Dawg(exe, node, tmp_path, **{"first-height": FIRST - 30})
    try:
        d.wait(ch.blocks[-1])
        c = ch.checked()
        same_records(d, c)
        assert c.kept and {r["identity"] for r in c.kept} == {IDS[2]}
        d.kill()
        db = sqlite3.connect(tmp_path / "data/dawg.sqlite")   # a folder ÐAWG had already filled past that block
        assert db.execute("SELECT v FROM meta WHERE k='records_from'").fetchone()[0] == 0
        db.execute("UPDATE meta SET v=? WHERE k='records_from'", (FIRST + 1,)).connection.commit()
        db.close()
        d.start()
        d.wait(ch.blocks[-1])
        assert d.js("/api/v1/social/records?behind=ok")[0] == 503 and d.js("/status")[1]["records"] is None
    finally:
        d.kill()


def node_runs():
    try:
        v = subprocess.run(["node", "--version"], capture_output=True, text=True).stdout.strip().lstrip("v").split(".")
        return (int(v[0]), int(v[1])) >= (22, 13)
    except (OSError, ValueError, IndexError):
        return False


def test_signed_records_bring_an_identity_back(exe, tmp_path):  # noqa: F811
    """Real signed records, put on the chain and read back, must name the same wallet as the rules do."""
    cases = [json.loads(x) for x in (HERE.parent / "dsocial/spec/vectors.jsonl").read_text().split("\n") if x]
    cases = [c for c in cases if c["q"].get("op") == "control" and c["q"]["entries"]]
    want = {}
    ch, node = RecordChain(5), Node()
    for c in cases:                                           # as many as fit one after another, each in its own block
        q = c["q"]
        me = dsocial_rules.identity(q["address"])
        entries = [e["rec"] for e in q["entries"] if isinstance(e["rec"], dict)]
        if me in want or not any(r.get("action") == "social.id.recover" for r in entries):
            continue
        want[me] = (q["address"], entries, c["want"]["controller"])
        for r in entries:
            ch.grow(put=[scripts(dsocial_rules.canon({"p": "dsocial", "rec": r}).encode(), 3)])
    assert want
    node.set(ch.blocks)
    d = Dawg(exe, node, tmp_path)
    try:
        d.wait(ch.blocks[-1])
        moved = 0
        for me, (address, entries, controller) in want.items():
            got = [{"height": r["height"], "rec": dsocial_rules.parse(r["record"])} for r in ask(d, "/" + me)]
            assert [g["rec"] for g in got] == [r for r in entries if r.get("id") == me and str(r.get("action", "")).startswith("social.id.")]
            now = dsocial_rules.control(address, got, ch.blocks[-1].height)
            assert now["controller"] == controller
            moved += now["controller"] != address
        assert moved
        if node_runs():                                       # and the relay, reading the same ÐAWG, comes to the same answer
            js = '''import { Relay } from "%s/dsocial/relay/relay.mjs";
                const r = new Relay({ dir: ":memory:", dawg: "%s" }); await r.chain.read();
                console.log(JSON.stringify(Object.fromEntries(r.store.all("SELECT id,controller FROM control").map((x) => [x.id, x.controller]))));'''
            out = subprocess.run(["node", "--no-warnings", "--input-type=module", "-e", js % (HERE.parent, f"http://127.0.0.1:{d.port}")], capture_output=True, text=True, timeout=60)
            assert out.returncode == 0, out.stderr
            assert json.loads(out.stdout) == {me: controller for me, (_, _, controller) in want.items()}
    finally:
        d.kill()


def test_asking_wrongly(exe, tmp_path):  # noqa: F811
    ch, node = RecordChain(1), Node()
    ch.grow(3)
    node.set(ch.blocks)
    d = Dawg(exe, node, tmp_path)
    try:
        d.wait(ch.blocks[-1])
        for path in ["/ds1", "/" + IDS[0] + "0", "/" + IDS[1].upper(), "/", "x", "?from=x", "?cursor=00", "?limit=0"]:
            assert d.js("/api/v1/social/records" + path)[0] == 400, path
    finally:
        d.kill()
