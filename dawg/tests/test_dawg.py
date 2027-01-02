import json
import os
import random
import shutil
import signal
import sqlite3
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

import sys
sys.path.insert(0, str(Path(__file__).parent))
from sim import Block, Checker, Node, Tx, SUBSIDY, leb, letters, name_of, num, push, random_block  # noqa: E402

HERE = Path(__file__).resolve().parents[1]
if not shutil.which("cargo"):
    pytest.skip("needs Rust", allow_module_level=True)
START = 6_582_800           # so the chain passes block 6,582,895, whose number spells "ord" in the miner's own script


@pytest.fixture(scope="session")
def exe():
    subprocess.run(["cargo", "build", "--release", "--offline", "-q"], cwd=HERE, check=True)
    return HERE / "target/release/dawg"


def free_port():
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Dawg:
    def __init__(self, exe, node, tmp, **opts):
        self.conf = tmp / "dogecoin.conf"
        self.conf.write_text(f"rpcuser=u\nrpcpassword=p # note\nrpcport={node.port}\n")
        self.exe, self.tmp, self.opts, self.port = exe, tmp, opts, free_port()
        self.start()

    def start(self, **more):
        a = {"conf": self.conf, "data": self.tmp / "data", "port": self.port, "first-height": START, "poll": 0, "lookups-from": 1, **self.opts, **more}
        self.out = open(self.tmp / "log", "a")
        self.p = subprocess.Popen([self.exe, "run"] + [str(x) for k, v in a.items() for x in ("--" + k, v)], stdout=self.out, stderr=self.out)

    def kill(self):
        self.p.send_signal(signal.SIGKILL)
        self.p.wait()

    def get(self, path):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=20) as r:
                return r.status, r.read(), r.headers
        except urllib.error.HTTPError as e:
            return e.code, e.read(), e.headers

    def js(self, path):
        c, b, _ = self.get(path)
        return c, json.loads(b)

    def wait(self, block, secs=40):
        end = time.time() + secs
        while time.time() < end:
            assert self.p.poll() is None, (self.tmp / "log").read_text()
            try:
                if self.js("/status")[1].get("hash") == block.hash[::-1].hex():
                    return
            except OSError:
                pass
            time.sleep(.03)
        raise AssertionError("didn't get there:\n" + (self.tmp / "log").read_text()[-1500:])

    def table(self):
        db = sqlite3.connect(self.tmp / "data/dawg.sqlite")
        rows = db.execute("SELECT num, txid, ifnull(last, txid), height, parts, body, ifnull(at, ifnull(last, txid)), vout, off, value, lost FROM doginals ORDER BY num").fetchall()
        coins = db.execute("SELECT count(*) FROM coins").fetchone()[0]
        ids = db.execute("SELECT count(*) FROM ids").fetchone()[0]
        opens = {bytes(r[0]) for r in db.execute("SELECT txid FROM partials")}
        self.keys = {}
        for (k,) in db.execute("SELECT k FROM tokens"):
            self.keys.setdefault(k[:1], set()).add(bytes(k[1:]))
        db.close()
        return rows, coins, ids, opens


class Chain:
    """Grows random chains and can throw away the newest blocks and grow different ones."""
    def __init__(self, seed):
        self.rng, self.blocks, self.states, self.salt = random.Random(seed), [], [({}, [], [], [])], 0
        for h in range(START - 25, START):
            self.grow(count=False)

    def grow(self, n=1, count=True):
        for _ in range(n):
            coins, hot, opens, dunes = self.states[-1]
            coins, hot, opens, dunes = dict(coins), list(hot), list(opens), list(dunes)
            h = self.blocks[-1].height + 1 if self.blocks else START - 25
            self.blocks.append(random_block(self.rng, h, self.blocks[-1].hash if self.blocks else b"\0" * 32, coins, hot, opens, count, self.salt, dunes))
            self.states.append((coins, hot, opens, dunes))

    def drop(self, n):
        del self.blocks[-n:], self.states[-n:]
        self.salt += 1

    def checked(self):
        c = Checker()
        for b in self.blocks:
            c.apply(b, b.height >= START)
        c.top = self.blocks[-1].height
        return c


def same(d, c):
    rows, coins, ids, opens = d.table()
    where = {n: (coin, o) for coin, v in c.at.items() for o, n in v}
    want = [(n, m["id"], m["last"], m["height"], m["parts"], len(m["body"]), *((where[n][0][0], where[n][0][1], where[n][1], c.value[where[n][0]], 0)
             if n in where else (b"\0" * 32, 0xffffffff, 0, 0, 1))) for n, m in enumerate(c.made)]
    got = [tuple(bytes(x) if isinstance(x, bytes) else x for x in r) for r in rows]
    assert len(got) == len(want)
    for g, w in zip(got, want):
        assert g == w
    assert coins == len(where) and ids == len(want) and opens == set(c.open)
    same_tokens(d, c)


def pages(d, path, name):
    out, cur = [], None
    while cur is not None or not out:
        code, j = d.js(f"/api/v1/{path}?behind=ok&limit=7" + (f"&cursor={cur}" if cur else ""))
        assert code == 200, j
        out += j[name]
        cur = j["next_cursor"]
        if cur is None:
            return out


def same_tokens(d, c):
    """Every token, every balance, every holder and every coin."""
    ident = lambda n: c.made[n]["id"][::-1].hex() + "i0"  # noqa: E731
    toks = {t["ticker"].lower(): t for t in pages(d, "drc20/tokens", "tokens")}
    assert set(toks) == set(c.drc.tokens)
    held = {k: v for k, v in c.drc.held.items() if v[0]}
    for k, w in c.drc.tokens.items():
        t = toks[k]
        assert (t["ticker"], t["deploy_inscription_id"], t["decimals"], t["max_atomic"], t["limit_atomic"], t["minted_atomic"], t["deployed_by"], t["deployed_height"], t["latest_mint_number"]) == \
            (w["shown"], ident(w["n"]), w["dec"], str(w["max"]), str(w["lim"]), str(w["minted"]), w["by"], w["height"], str(w["last"]))
        got = {h["address"]: (h["overall_atomic"], h["transferable_atomic"]) for h in pages(d, f"drc20/tokens/{urllib.request.quote(k)}/holders", "holders")}
        assert got == {o: (str(v[0]), str(v[1])) for (o, x), v in held.items() if x == k}
        assert sum(int(v[0]) for v in got.values()) == w["minted"]                    # nothing appears or disappears
    for who in {o for o, _ in held}:
        assert {b["ticker"].lower(): b["overall_atomic"] for b in pages(d, f"drc20/addresses/{who}", "balances")} == {x: str(v[0]) for (o, x), v in held.items() if o == who}
        assert {(t["transfer_inscription_id"], t["ticker"].lower(), t["amount_atomic"]) for t in pages(d, f"drc20/transfers/{who}", "transfers")} == \
            {(ident(n), x, str(a)) for n, (o, x, a) in c.drc.waiting.items() if o == who}
    k = d.keys
    assert {(x[:21], x[21:]) for x in k.get(b"B", ())} == {(x[-21:], x[1:-21]) for x in k.get(b"H", ())}
    assert {x for x in k.get(b"X", ())} == {x[21:] for x in k.get(b"Y", ())} and len(k.get(b"X", ())) == len(c.drc.waiting)
    assert {x for x in k.get(b"C", ())} == {x[21:] for x in k.get(b"A", ())} == {t + v.to_bytes(4, "big") for t, v in c.dune.coins}
    got = {t["dune_id"]: t for t in pages(d, "dunes/tokens", "tokens")}
    tag = lambda i: f"{i >> 16}:{i & 65535}"  # noqa: E731
    assert set(got) == {tag(i) for i in c.dune.all}
    for i, w in c.dune.all.items():
        t = got[tag(i)]
        name = letters(w["name"])
        name = "".join(ch + "•" * (w["spacers"] >> x & 1 and x < len(name) - 1) for x, ch in enumerate(name))
        assert (t["dune"], t["number"], t["divisibility"], t["symbol"], t["supply_atomic"], t["premine_atomic"], t["mints_atomic"], t["burned_atomic"], t["etching_txid"], t["mintable"]) == \
            (name, str(w["n"]), w["places"], None if w["symbol"] is None else chr(w["symbol"]), str(w["supply"]), str(w["premine"]), str(w["mints"]), str(w["burned"]), w["etching"][::-1].hex(),
             c.dune.open(i, c.top + 1) is not None)
    coins = {}
    for (t, v), g in c.dune.coins.items():
        coins.setdefault(name_of(c.script((t, v))), {})[f"{t[::-1].hex()}:{v}"] = {tag(i): str(n) for i, n in g.items()}
    for who, want in coins.items():
        assert {x["output"]: {y["dune_id"]: y["amount_atomic"] for y in x["dunes"]} for x in pages(d, f"dunes/addresses/{who}", "coins")} == want


@pytest.mark.parametrize("seed", range(int(os.environ.get("DAWG_SEEDS", "10"))))
def test_matches_a_checker_that_follows_every_coin(exe, tmp_path, seed):
    ch, node = Chain(seed), Node()
    ch.grow(130)
    node.set(ch.blocks)
    d = Dawg(exe, node, tmp_path, threads=1 + seed % 4)
    try:
        d.wait(ch.blocks[-1])
        c = ch.checked()
        assert len(c.made) > 100 and any(m["parts"] > 1 for m in c.made)
        assert c.drc.tokens and c.dune.all
        same(d, c)
        for _ in range(4):                    # the network replaces blocks, again and again
            n = ch.rng.randint(1, 25)
            ch.drop(n)
            ch.grow(n + ch.rng.randint(1, 4))
            node.set(ch.blocks)
            d.wait(ch.blocks[-1])
            same(d, ch.checked())
    finally:
        d.kill()


def test_survives_sudden_stops(exe, tmp_path):
    ch, node = Chain(99), Node()
    ch.grow(20)
    node.set(ch.blocks)
    d = Dawg(exe, node, tmp_path)
    try:
        for i in range(12):
            if i % 3 == 2:
                ch.drop(5)
            ch.grow(12)
            node.set(ch.blocks)
            time.sleep(ch.rng.random() * .25)
            d.kill()
            d.start()
        d.wait(ch.blocks[-1])
        same(d, ch.checked())
    finally:
        d.kill()


def test_answers_match_for_every_coin_and_doginal(exe, tmp_path):
    ch, node = Chain(5), Node()
    ch.grow(120)
    node.set(ch.blocks)
    d = Dawg(exe, node, tmp_path)
    try:
        d.wait(ch.blocks[-1])
        c = ch.checked()
        held = {}
        for coin, v in c.at.items():
            held[coin] = sorted(c.made[n]["id"][::-1].hex() + "i0" for _, n in v)
        coins = list(c.value)
        for t, v in ch.rng.sample(coins, min(400, len(coins))) + list(held)[:200]:
            code, j = d.js(f"/output/{t[::-1].hex()}:{v}")
            assert code == 200 and sorted(j["inscriptions"]) == held.get((t, v), []) and j["spent"] is False and j["value"] == c.value[t, v], j
            assert sorted(x["amount"] for x in j["runes"].values()) == sorted(c.dune.coins.get((t, v), {}).values())
            assert {x["id"] for x in j["drc20_transfers"]} == {c.made[n]["id"][::-1].hex() + "i0" for _, n in c.at.get((t, v), []) if n in c.drc.waiting}
        where = {n: (coin, o) for coin, v in c.at.items() for o, n in v}
        for n, m in enumerate(c.made):
            i = m["id"][::-1].hex() + "i0"
            code, j = d.js(f"/inscription/{i}")
            assert code == 200 and (j["number"], j["height"], j["content_length"], j["parts"]) == (n, m["height"], len(m["body"]), m["parts"])
            assert j["content_type"] == m["kind"].decode()
            if n in where:
                (t, v), o = where[n]
                assert j["satpoint"] == f"{t[::-1].hex()}:{v}:{o}"
            else:
                assert j["lost"] is True and j["address"] is None
            code, body, h = d.get(f"/content/{i}")
            if code == 200:
                assert body == m["body"] and "sandbox" in h["Content-Security-Policy"] and h["X-Content-Type-Options"] == "nosniff"
            else:
                assert code == 404                                   # it points at a Doginal that doesn't exist
        assert d.get("/block-count")[1] == d.get("/blockcount")[1] == str(ch.blocks[-1].height + 1).encode()
    finally:
        d.kill()


def one(script, coin, value, fee=0):
    return Tx([(coin[0], coin[1], script)], [(value - fee, b"\x76\xa9\x14" + b"\1" * 20 + b"\x88\xac")])


def test_never_says_no_doginals_when_it_isnt_sure(exe, tmp_path):
    ch, node = Chain(7), Node()
    ch.grow(30)
    node.set(ch.blocks)
    d = Dawg(exe, node, tmp_path, **{"stop-at": ch.blocks[-1].height})
    try:
        d.wait(ch.blocks[-1])
        old = ch.blocks[:]
        coins = ch.states[-1][0]
        coin = next(c for c, v in coins.items() if v > 1000 and c not in ch.checked().at)
        path = lambda t, v=0: f"/output/{t.txid[::-1].hex()}:{v}"  # noqa: E731
        t = one(push(b"ord") + num(1) + push(b"text/plain") + num(0) + push(b"hello"), coin, coins[coin])
        # 1. in a block ÐAWG hasn't read
        cb = Tx([(b"\0" * 32, 0xffffffff, push(b"zzz"))], [(SUBSIDY, b"\x51")])
        node.set(old + [Block(old[-1].hash, old[-1].height + 1, [cb, t])])
        assert d.get(path(t))[0] == 503
        assert d.get(f"/inscription/{t.txid[::-1].hex()}i0")[0] == 503
        assert d.js(f"/output/{coin[0][::-1].hex()}:{coin[1]}")[1]["spent"] is True
        # 2. not in any block yet
        node.set(old)
        node.txs[t.txid] = (t, None)
        assert d.get(path(t))[0] == 503
        # 3. unknown to Core
        node.set(old)
        assert d.get(path(t))[0] == 404
        # 4. the network has just replaced the block ÐAWG is on
        ch.drop(2)
        ch.grow(2)
        real = node.answer
        node.set(ch.blocks)
        safe = old[3].txs[0]
        code, j = d.js(path(safe))
        assert code in (200, 503)            # either still sorting it out, or done
        # 5. Core stops answering, or answers with the wrong transaction
        node.answer = lambda m, p: (_ for _ in ()).throw(LookupError("x")) if m == "getblockhash" else real(m, p)
        assert d.get(path(safe))[0] == 503
        node.answer = real
        node.lie = old[4].txs[0]
        assert d.get(path(safe))[0] == 503
        node.lie = None
        node.http.shutdown()
        node.http.server_close()
        assert d.get(path(safe))[0] == 503
    finally:
        d.kill()


def test_a_false_block_is_refused(exe, tmp_path):
    ch, node = Chain(8), Node()
    ch.grow(10)
    bad = ch.blocks[-1]
    good = bad.raw
    bad.raw = good[:-6] + bytes([good[-6] ^ 1]) + good[-5:]           # one changed bit
    node.set(ch.blocks)
    d = Dawg(exe, node, tmp_path)
    try:
        time.sleep(2)
        assert "don't match" in (tmp_path / "log").read_text()
        assert sqlite3.connect(tmp_path / "data/dawg.sqlite").execute("SELECT ifnull(max(height), 0) FROM blocks").fetchone()[0] < bad.height
        bad.raw = good
        d.wait(bad)
        same(d, ch.checked())
    finally:
        d.kill()


def test_junk_requests_and_a_second_copy(exe, tmp_path):
    ch, node = Chain(9), Node()
    ch.grow(5)
    node.set(ch.blocks)
    d = Dawg(exe, node, tmp_path)
    try:
        d.wait(ch.blocks[-1])
        for p in ("/", "/output/", "/output/zz:0", "/output/" + "0" * 64 + ":-1", "/output/" + "0" * 64 + ":99999999999", "/inscription/x", "/content/../../etc/passwd",
                  "/inscription/" + "é" * 3, "/" + "a" * 9000):
            assert d.get(urllib.request.quote(p))[0] in (404, 503)
        req = urllib.request.Request(f"http://127.0.0.1:{d.port}/status", data=b"x")
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req)
        assert e.value.code == 405
        r = subprocess.run([exe, "run", "--conf", d.conf, "--data", tmp_path / "data", "--port", str(d.port)], capture_output=True, text=True, timeout=20)
        assert r.returncode == 1 and "already running" in r.stderr
        assert "rpcpassword" not in (tmp_path / "log").read_text() and "dTpw" not in (tmp_path / "log").read_text()
    finally:
        d.kill()


class FakeOrd:
    """Answers like ord-dogecoin, from the checker, for a chain that may be shorter or longer than ÐAWG's."""
    def __init__(self, d):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        import threading
        self.lie, ord_ = {}, self

        class Ord(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                lie = ord_.lie
                if self.path.startswith("/api/"):
                    if not lie.get("tokens"):
                        self.send_response(400); self.end_headers(); return
                    b = urllib.request.urlopen(f"http://127.0.0.1:{d.port}{self.path}").read().decode().replace(*lie["tokens"])
                elif self.path == "/block-count":
                    b = str(ord_.top + 1)
                else:
                    n = ord_.byid[self.path.split("/")[-1]]
                    m = ord_.c.made[n]
                    (t, v), o = ord_.where.get(n, ((b"\0" * 32, 0), 0))
                    b = json.dumps({"number": n, "height": m["height"], "content_length": len(m["body"]), "satpoint": f"{t[::-1].hex()}:{v}:{o}", **(lie.get("say", {}) if n in lie.get("about", [n]) else {})})
                self.send_response(200); self.end_headers(); self.wfile.write(b.encode())
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Ord)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def at(self, blocks):
        self.c = Checker()
        for b in blocks:
            self.c.apply(b, b.height >= START)
        self.top = blocks[-1].height
        self.where = {n: (coin, o) for coin, v in self.c.at.items() for o, n in v}
        self.byid = {m["id"][::-1].hex() + "i0": n for n, m in enumerate(self.c.made)}


def comparer(exe, tmp_path, o):
    def run(*more, sample=60):
        return subprocess.run([exe, "compare", "--data", tmp_path / "data", "--ord", f"http://127.0.0.1:{o.http.server_port}", "--sample", str(sample), *more], capture_output=True, text=True, timeout=60)
    return run


def test_compare_finds_agreement_and_every_kind_of_difference(exe, tmp_path):
    ch, node = Chain(11), Node()
    ch.grow(60)
    node.set(ch.blocks)
    d = Dawg(exe, node, tmp_path)
    o = FakeOrd(d)
    o.at(ch.blocks)
    run, lie = comparer(exe, tmp_path, o), o.lie
    try:
        d.wait(ch.blocks[-1])
        r = run()
        assert r.returncode == 0 and "60 the same, 0 different" in r.stdout and "Tokens NOT checked" in r.stdout, r.stdout
        lie["tokens"] = ("", "")
        r = run()
        assert r.returncode == 0 and "Tokens: " in r.stdout and " 0 different.\n" in r.stdout.split("Tokens: ")[1], r.stdout
        lie["tokens"] = ('"mints_atomic":"', '"mints_atomic":"9')
        r = run()
        assert r.returncode == 1 and "DIFFERENT Dune" in r.stdout
        lie.pop("tokens")
        for k, v in (("number", 10**6), ("height", 1), ("content_length", 10**6), ("satpoint", "x")):
            lie["say"] = {k: v}
            r = run()
            assert r.returncode == 1 and "DIFFERENT" in r.stdout and "disagree" in r.stderr
    finally:
        d.kill()
        o.http.shutdown()


@pytest.mark.parametrize("ahead", ["dawg", "ord"])
def test_compare_checks_places_at_different_blocks(exe, tmp_path, ahead):
    import re
    ch, node = Chain(41), Node()
    ch.grow(110)
    node.set(ch.blocks)
    cut = ch.blocks[:-25]
    d = Dawg(exe, node, tmp_path, **({"stop-at": cut[-1].height} if ahead == "ord" else {}))
    o = FakeOrd(d)
    o.at(cut if ahead == "dawg" else ch.blocks)
    run = comparer(exe, tmp_path, o)
    both, late = Checker(), Checker()
    for b in cut:
        both.apply(b, b.height >= START)
    for b in ch.blocks:
        late.apply(b, b.height >= START)
    place = lambda c: {n: (coin, off) for coin, v in c.at.items() for off, n in v}  # noqa: E731
    p1, p2 = place(both), place(late)
    still = [n for n in range(len(both.made)) if n in p1 and p1[n] == p2.get(n)]
    gone = [n for n in p1 if p1[n] != p2.get(n)]
    assert len(still) > 20 and len(gone) > 5
    try:
        d.wait(ch.blocks[-1] if ahead == "dawg" else cut[-1])
        conf = ("--conf", tmp_path / "dogecoin.conf")
        r = run(*conf, sample=400)
        n, m, later = map(int, re.search(r"checked for (\d+), of which (\d+) had moved .*?; (\d+) not checked", r.stdout).groups())
        assert r.returncode == 0 and "400 the same, 0 different" in r.stdout and n > 100 and m > 20 and later > 0, r.stdout
        r = run(sample=400)                            # without Core it can't tell a later move from a mistake, so it doesn't guess
        assert r.returncode == 0 and "add --conf" in r.stdout, r.stdout
        t = lambda n, by=0: f"{p1[n][0][0][::-1].hex()}:{p1[n][0][1]}:{p1[n][1] + by}"  # noqa: E731
        elsewhere = next(b.txs[0].txid[::-1].hex() for b in cut) + ":0:0"
        # A wrong place for one that hasn't moved is found, whether it's another payment or another spot in the same one ...
        for say in (elsewhere, t(still[5], 1), "nothing"):
            o.lie.update(say={"satpoint": say}, about=[still[5]])
            r = run(*conf, sample=3000)
            assert r.returncode == 1 and f"DIFFERENT #{still[5]} " in r.stdout and "place: ord" in r.stdout, (say, r.stdout)
            assert len(set(re.findall(r"DIFFERENT #(\d+)", r.stdout))) == 1
    finally:
        d.kill()
        o.http.shutdown()


def test_balances_are_refused_while_behind(exe, tmp_path):
    ch, node = Chain(12), Node()
    ch.grow(60)
    node.set(ch.blocks)
    d = Dawg(exe, node, tmp_path, **{"stop-at": ch.blocks[-10].height})
    try:
        d.wait(ch.blocks[-10])
        for p in ("drc20/tokens", "dunes/tokens", "drc20/addresses/" + name_of(b"\x51")):
            assert d.get("/api/v1/" + p)[0] == 503
            code, j = d.js(f"/api/v1/{p}?behind=ok")
            assert code == 200 and j["block_count"] == ch.blocks[-10].height + 1
        for p, want in (("drc20/addresses/nobody", 404), ("drc20/tokens/zzzz", 404), ("dunes/tokens/ZZZZZZZZZZ", 404), ("dunes/tokens/1:1", 404), ("nothing", 404),
                        ("drc20/tokens", 200), ("drc20/tokens%2F%zz", 404)):
            assert d.get(f"/api/v1/{p}?behind=ok")[0] == want, p
        for q in ("limit=0", "limit=1001", "limit=x", "cursor=zz", "cursor=44"):
            assert d.get(f"/api/v1/drc20/tokens?behind=ok&{q}")[0] == 400, q
    finally:
        d.kill()


@pytest.mark.parametrize("seed", range(3))
def test_reads_cores_block_files(exe, tmp_path, seed):
    ch, node = Chain(20 + seed), Node()
    ch.grow(90)
    lost = ch.blocks[-4:]                              # blocks that lost out stay in Core's files
    ch.drop(4)
    ch.grow(60)
    node.set(ch.blocks)
    node.save(tmp_path / "blocks", ch.rng, lost)
    d = Dawg(exe, node, tmp_path, threads=1 + seed)
    try:
        d.wait(ch.blocks[-1])
        assert "getblock" not in node.calls and node.calls["getblockhash"] < 40       # Core only named the ends
        same(d, ch.checked())
        d.kill()                                       # catches up later, after some of what it had was replaced
        ch.drop(3)
        ch.grow(80)
        node.set(ch.blocks)
        node.save(tmp_path / "blocks", ch.rng)
        d.start()
        d.wait(ch.blocks[-1])
        assert "getblock" not in node.calls
        same(d, ch.checked())
    finally:
        d.kill()


def test_block_files_that_are_damaged_or_incomplete(exe, tmp_path):
    ch, node = Chain(30), Node()
    ch.grow(100)
    node.set(ch.blocks)
    node.save(tmp_path / "blocks", ch.rng)
    last = sorted((tmp_path / "blocks").iterdir())[-1]
    whole = last.read_bytes()
    last.write_bytes(whole[: len(whole) // 2])         # Core hasn't finished writing it: Core is asked instead
    d = Dawg(exe, node, tmp_path)
    try:
        d.wait(ch.blocks[-1])
        assert node.calls["getblock"] and "asking Core" in (tmp_path / "log").read_text()
        same(d, ch.checked())
        d.kill()
        shutil.rmtree(tmp_path / "data")
        last.write_bytes(whole)
        victim = ch.blocks[80].raw                     # one changed bit inside a block
        for f in (tmp_path / "blocks").iterdir():
            b = f.read_bytes()
            if victim in b:
                i = b.index(victim) + len(victim) - 6
                f.write_bytes(b[:i] + bytes([b[i] ^ 1]) + b[i + 1:])
        d.start()
        d.wait(ch.blocks[-1])                          # noticed, and asked for again
        assert "Asking Core for it" in (tmp_path / "log").read_text()
        same(d, ch.checked())
    finally:
        d.kill()


@pytest.mark.parametrize("seed", range(int(os.environ.get("DAWG_SEEDS", "10")) // 2))
def test_restart_then_the_network_takes_blocks_back(exe, tmp_path, seed):
    """What a taken-back block had spent must be noticed when it's spent again, also after a restart."""
    ch, node = Chain(200 + seed), Node()
    ch.grow(70)
    node.set(ch.blocks)
    d = Dawg(exe, node, tmp_path)
    try:
        d.wait(ch.blocks[-1])
        for _ in range(5):
            d.kill()
            d.start()
            n = ch.rng.randint(2, 12)
            ch.drop(n)
            ch.grow(n + 1)
            node.set(ch.blocks)
            d.wait(ch.blocks[-1])
            same(d, ch.checked())
    finally:
        d.kill()


def notes_done(d, secs=30):
    end = time.time() + secs
    while "notes about old coins are complete" not in (d.tmp / "log").read_text():
        assert time.time() < end and d.p.poll() is None, (d.tmp / "log").read_text()
        time.sleep(.05)


@pytest.mark.parametrize("seed", range(int(os.environ.get("DAWG_SEEDS", "10")) // 3))
def test_notes_answer_instead_of_core(exe, tmp_path, seed):
    ch, node = Chain(300 + seed), Node()
    ch.grow(80)
    lost = ch.blocks[-3:]
    ch.drop(3)
    ch.grow(60)
    node.set(ch.blocks)
    node.save(tmp_path / "blocks", ch.rng, lost, room=6)
    d = Dawg(exe, node, tmp_path, recent=0, notes="no")
    again = lambda: ((tmp_path / "data/dawg.sqlite").unlink(), node.calls.clear(), (tmp_path / "log").write_text(""), d.start(), d.wait(ch.blocks[-1]), same(d, ch.checked()))  # noqa: E731
    try:
        d.wait(ch.blocks[-1])
        same(d, ch.checked())
        before = node.calls["getrawtransaction"]
        assert before > 30 and not (tmp_path / "data/notes").exists()
        d.kill()
        d.opts["notes"] = "yes"
        again()                                        # made while blocks are being read
        notes_done(d)
        d.kill()
        again()                                        # and used from the start: Core is only asked about the newest file
        assert node.calls.get("getrawtransaction", 0) < before / 4, (before, node.calls)
        assert "making notes" not in (tmp_path / "log").read_text()                       # it remembered what was done
        assert len(list((tmp_path / "data/notes").glob("*.list"))) < 24                   # joined together
        for _ in range(2):                             # new files are added, and replaced blocks are no trouble
            ch.drop(3)
            ch.grow(20)
            node.set(ch.blocks)
            node.save(tmp_path / "blocks", ch.rng, room=6)
            d.wait(ch.blocks[-1])
            same(d, ch.checked())
    finally:
        d.kill()


def busy_chain(rng, coins=6000, blocks=20):
    """Many old coins, a third of them holding a Doginal, then transactions that sweep them up far from where they were made."""
    from sim import NULL, SUBSIDY, Block, Tx, num, push
    chain, prev, made, h = [], b"\0" * 32, [], START - 30

    def block(txs):
        nonlocal prev, h
        chain.append(Block(prev, h, [Tx([(NULL, 0xffffffff, push(h.to_bytes(4, "little")))], [(SUBSIDY, b"\x51")])] + txs))
        prev, h = chain[-1].hash, h + 1
        return chain[-1].txs[0].txid, 0
    plain = [block([]) for _ in range(30)]
    for c in plain[:29]:                                                # split into many coins, each from its own transaction
        t = Tx([(*c, b"")], [(SUBSIDY // 300, b"\x51")] * 300)
        block([t])
        made += [(t.txid, v) for v in range(300)]
    singles = []
    for i in range(0, min(coins, len(made)), 300):
        txs = [Tx([(*c, push(b"ord") + num(1) + push(b"text/plain") + num(0) + push(b"%d" % rng.getrandbits(40)) if rng.random() < .33 else b"")],
                  [(SUBSIDY // 300 - 5, b"\x51")]) for c in made[i:i + 300]]
        block(txs)
        singles += [(t.txid, 0) for t in txs]
    rng.shuffle(singles)
    each = len(singles) // blocks // 4
    for b in range(blocks):
        txs = []
        for k in range(4):
            part = singles[(b * 4 + k) * each:(b * 4 + k + 1) * each]
            total = len(part) * (SUBSIDY // 300 - 5)
            txs.append(Tx([(*c, b"") for c in part], [(total // 2, b"\x51"), (total // 3, b"\x52")]))      # the rest, with its Doginals, is a fee
        block(txs)
    return chain


def test_looking_up_many_at_once_changes_nothing(exe, tmp_path):
    chain, node = busy_chain(random.Random(7), 1500, 6), Node()
    node.set(chain)
    node.save(tmp_path / "blocks", random.Random(8), room=6)
    c = Checker()
    for b in chain:
        c.apply(b, b.height >= START)
    c.top, seen = chain[-1].height, []
    d = Dawg(exe, node, tmp_path, recent=100, lookups=1)
    try:
        for n in (1, 2, 16, 64):
            d.wait(chain[-1])
            same(d, c)
            notes_done(d)
            d.kill()
            seen.append(d.table())
            (tmp_path / "data/dawg.sqlite").unlink()
            d.opts["lookups"] = {1: 2, 2: 16, 16: 64}.get(n, 1)
            d.start()
        assert all(s == seen[0] for s in seen) and len(seen[0][0]) > 300
    finally:
        d.kill()


def test_bad_notes_never_change_an_answer(exe, tmp_path):
    ch, node = Chain(320), Node()
    ch.grow(120)
    node.set(ch.blocks)
    node.save(tmp_path / "blocks", ch.rng, room=6)
    d = Dawg(exe, node, tmp_path, recent=0)
    notes, rng = tmp_path / "data/notes", random.Random(5)

    def swap_places(f):                                # every id points at some other transaction
        b = bytearray(f.read_bytes())
        n = len(b) // 16 * 16 // 2 // 16 * 16
        for i in range(0, n - 16, 16):
            b[i + 8:i + 16], b[i + 24:i + 32] = b[i + 24:i + 32], b[i + 8:i + 16]
        f.write_bytes(b)

    def noise(f):
        b = bytearray(f.read_bytes())
        for _ in range(len(b) // 20):
            b[rng.randrange(len(b))] = rng.randrange(256)
        f.write_bytes(b)
    lists = lambda f: [f(x) for x in notes.glob("*.list")]  # noqa: E731
    book = notes / "notes.txt"
    harm = [lambda: lists(swap_places), lambda: lists(noise), lambda: lists(lambda f: f.write_bytes(f.read_bytes()[:-9])), lambda: lists(lambda f: f.unlink()),
            lambda: book.write_text(book.read_text()[:-30]), lambda: book.write_text("junk"), lambda: book.write_bytes(b"\xff\xfe"),
            lambda: book.write_text(book.read_text().replace("list ", "list ../")), lambda: book.unlink(),
            lambda: (notes / "999.list").write_bytes(b"x"), lambda: (tmp_path / "blocks/blk00003.dat").unlink()]
    try:
        d.wait(ch.blocks[-1])
        notes_done(d)
        for i, h in enumerate(harm):
            d.kill()
            h()
            (tmp_path / "data/dawg.sqlite").unlink()
            (tmp_path / "log").write_text("")
            d.start()
            d.wait(ch.blocks[-1])
            same(d, ch.checked())
            if i == len(harm) - 2:
                assert not (notes / "999.list").exists()
            if i != len(harm) - 1:
                d.kill()
                shutil.rmtree(notes)
                (tmp_path / "log").write_text("")
                d.start()
                notes_done(d)
    finally:
        d.kill()


def test_notes_survive_sudden_stops(exe, tmp_path):
    ch, node = Chain(330), Node()
    ch.grow(150)
    node.set(ch.blocks)
    node.save(tmp_path / "blocks", ch.rng, room=2)
    d = Dawg(exe, node, tmp_path, recent=0)
    try:
        for i in range(25):
            time.sleep(ch.rng.random() * .12)
            d.kill()
            d.start()
        d.wait(ch.blocks[-1])
        notes_done(d)
        text = (tmp_path / "data/notes/notes.txt").read_text()
        assert "can't be used" not in (tmp_path / "log").read_text()
        files = len(list((tmp_path / "blocks").iterdir())) - 1
        assert [f"file {n}" in text.split("\n") for n in range(files)] == [True] * files
        # every transaction in the finished files is noted exactly once
        noted = sum(int(x.split()[2]) for x in text.split("\n") if x.startswith("list "))
        last = sorted((tmp_path / "blocks").iterdir())[-1].read_bytes()
        assert noted == sum(len(b.txs) for b in ch.blocks if b.raw not in last)
        same(d, ch.checked())
    finally:
        d.kill()
