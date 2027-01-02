"""The DogeWorld feed (`--world-from BLOCK`): every Doginal made or moved from the world's start block, in order, with the
content and fee outputs of ÐAWG Protocol records. Checked against the plain checker in sim.py, through replaced blocks
and restarts."""
import hashlib
import json
import time
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).parent))
from sim import Checker  # noqa: E402
from test_dawg import START, Chain, Dawg, exe  # noqa: E402,F401
from test_addresses import b58check  # noqa: E402

FROM = START + 6


def oname(script):
    if len(script) == 25 and script[:3] == b"\x76\xa9\x14" and script[23:] == b"\x88\xac":
        return b58check(30, script[3:23])
    if len(script) == 23 and script[:2] == b"\xa9\x14" and script[22:] == b"\x87":
        return b58check(22, script[2:22])
    return "script-" + hashlib.sha256(script).digest()[:20].hex()


class InOrder(Checker):
    """The plain checker, also noting every placement in the order it happens (one sent to the miner lands with the
    block's first transaction, after the others)."""
    def put(self, f, where):
        super().put(f, where)
        self.seq.append(self.ops[f[2]][-1])


def expected(chain, start=FROM):
    """{height: [items]} from the plain checker."""
    c, out = InOrder(), {}
    for b in chain.blocks:
        c.seq = []
        c.apply(b, b.height >= START)
        if b.height < start:
            continue
        items = []
        if True:
            for n, new, _left, where in c.seq:
                to = oname(c.script(where)) if where else ""
                if not new:
                    items.append({"k": "mv", "id": c.made[n]["id"][::-1].hex() + "i0", "to": to})
                    continue
                m = c.made[n]
                kind = m["kind"].decode("latin-1")
                base = kind.split(";")[0].strip().lower()
                data, outs = "", []
                if base in ("application/json", "text/plain") and len(m["body"]) <= 30_000:
                    data = m["body"].hex()
                    parts, at = [], m["last"]
                    for _ in range(m["parts"]):
                        parts.append(c.tx[at])
                        if at == m["id"]:
                            break
                        at = c.tx[at].ins[0][0]
                    commit = c.tx[c.tx[m["id"]].ins[0][0]]
                    for t2 in [commit] + parts[::-1]:
                        outs += [[oname(s), v] for v, s in t2.outs]
                items.append({"k": "ins", "id": m["id"][::-1].hex() + "i0", "ct": kind, "data": data, "to": to, "outs": outs})
        out[b.height] = {"h": b.height, "hash": b.hash[::-1].hex(), "t": b.time, "items": items}
    return out


def check(d, chain, start=FROM):
    want = expected(chain, start)
    seen = 0
    for h, w in want.items():
        code, got = d.js(f"/api/v1/world/block/{h}")
        assert code == 200, got
        prev = chain.blocks[h - chain.blocks[0].height - 1].hash[::-1].hex()
        assert got.pop("prev") == prev
        assert got == w, (h, got, w)
        seen += len(w["items"])
    return seen


def test_feed_matches_the_checker(exe, tmp_path):
    from sim import Node
    chain = Chain(41)
    chain.grow(40)
    node = Node()
    node.set(chain.blocks)
    d = Dawg(exe, node, tmp_path, **{"world-from": FROM})
    try:
        d.wait(chain.blocks[-1])
        assert check(d, chain) > 30                                             # plenty made and moved
        want = expected(chain)
        assert any(i["k"] == "ins" and i["data"] and len(i["outs"]) > 2 for w in want.values() for i in w["items"])   # several parts
        assert any(i["k"] == "mv" for w in want.values() for i in w["items"])
        assert d.js("/api/v1/world/status")[1] == {"from": FROM, "height": chain.blocks[-1].height, "core_height": chain.blocks[-1].height}
        assert d.js(f"/api/v1/world/block/{FROM - 1}")[0] == 404
        assert d.js(f"/api/v1/world/block/{chain.blocks[-1].height + 1}")[0] == 503

        for drop, grow in ((3, 5), (1, 1), (6, 7)):                             # the network replaces blocks
            chain.drop(drop)
            chain.grow(grow)
            node.set(chain.blocks)
            d.wait(chain.blocks[-1])
            check(d, chain)
            assert d.js(f"/api/v1/world/block/{chain.blocks[-1].height + 1}")[0] == 503

        d.kill()                                                                # a sudden stop, then more blocks
        chain.grow(4)
        node.set(chain.blocks)
        d.start()
        d.wait(chain.blocks[-1])
        check(d, chain)
    finally:
        d.kill()


def test_start_block_is_fixed_and_never_in_the_past(exe, tmp_path):
    from sim import Node
    chain = Chain(7)
    chain.grow(12)
    node = Node()
    node.set(chain.blocks)
    d = Dawg(exe, node, tmp_path)
    try:
        d.wait(chain.blocks[-1])
        assert d.js("/api/v1/world/status")[0] == 404                          # off unless asked for
        assert d.js(f"/api/v1/world/block/{FROM}")[0] == 404
        d.kill()
        d.start(**{"world-from": FROM})                                         # already read: refused, nothing changed
        d.p.wait(timeout=20)
        assert "can't start there" in (tmp_path / "log").read_text()
        top = chain.blocks[-1].height
        d.start(**{"world-from": top + 3})
        chain.grow(6)
        node.set(chain.blocks)
        d.wait(chain.blocks[-1])
        check(d, chain, top + 3)
        d.kill()
        d.start(**{"world-from": top + 4})                                      # a different start: refused
        d.p.wait(timeout=20)
        assert "not " + str(top + 4) in (tmp_path / "log").read_text()
        d.start()                                                               # without the option the feed carries on
        chain.grow(2)
        node.set(chain.blocks)
        d.wait(chain.blocks[-1])
        check(d, chain, top + 3)
    finally:
        if d.p.poll() is None:
            d.kill()
