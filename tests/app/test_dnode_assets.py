"""Ðnode phase 2: proven node classes and assets rebuilt from Dogecoin data alone (simulated chain, real formats)."""
import base64
import hashlib
import json
import os
import struct
from pathlib import Path

import pytest
from store import onchain
from store.onchain import dsha
from test_dnode_identity import enroll
from test_network import _agent, _node, _on

ROOT = Path(__file__).resolve().parents[2]
FX = json.loads((ROOT / "tests/fixtures/dnode_asset.json").read_text())


def _merkle(ids):
    while len(ids) > 1:
        ids = ids + [ids[-1]] if len(ids) % 2 else ids
        ids = [dsha(ids[i] + ids[i + 1]) for i in range(0, len(ids), 2)]
    return ids[0]


def _coinbase(n):
    s = b"\x04" + struct.pack("<I", n) + b"\x04test"
    return b"\x01\0\0\0\x01" + bytes(32) + b"\xff" * 4 + bytes([len(s)]) + s + b"\xff" * 4 + b"\x01" + bytes(8) + b"\x01\x51" + bytes(4)


class Chain:
    """Blocks that hold real transactions. Every other block is merge-mined, as on Dogecoin."""
    def __init__(self, height=5000):
        self.raw, self.hash, self.tx, self.where, self.height = {}, {}, {}, {}, 0
        self.pruned_below = 0
        self.special = {}
        self.tip = height

    def mine(self, height, txs=()):
        txs = [_coinbase(height)] + [bytes.fromhex(t) for t in txs]
        aux = height % 2 == 0
        head = struct.pack("<I", 0x620104 if aux else 0x620004) + bytes(32) + _merkle([dsha(t) for t in txs]) + struct.pack("<III", height, 0, height)
        extra = b""
        if aux:                                        # parent coinbase with witness data, two branches, parent header
            cb = _coinbase(7)
            wit = cb[:4] + b"\0\x01" + cb[4:-4] + b"\x01\x20" + bytes(32) + cb[-4:]
            extra = wit + bytes(32) + b"\x02" + bytes(64) + bytes(4) + b"\0" + bytes(4) + bytes(80)
        self.raw[height] = head + extra + bytes([len(txs)]) + b"".join(txs)
        self.hash[height] = dsha(head)[::-1].hex()
        for t in txs:
            i = dsha(t)[::-1].hex()
            self.tx[i], self.where[i] = t, height
        return self

    def rpc(self, method, params):
        if method == "getblockcount": return self.tip
        if method == "getblockhash":
            if params[0] not in self.hash: self.mine(params[0])
            return self.hash[params[0]]
        h = {v: k for k, v in self.hash.items()}
        if method == "getblockheader": return {"height": h[params[0]]}
        if method == "getblock": return self.raw[h[params[0]]].hex() if h[params[0]] >= self.pruned_below else None
        if method == "getrawtransaction":
            t = self.tx.get(params[0])
            if t is None or self.where[params[0]] < self.pruned_below: return None
            return {"hex": t.hex(), "blockhash": self.hash[self.where[params[0]]]}


def test_agent_carries_the_same_code():
    cut = lambda p: (ROOT / p).read_text().split("# --- onchain")[1].split("# --- end onchain")[0]
    assert cut("store/onchain.py") == cut("deploy/node/dnode.py")


def test_blocks_check_themselves():
    c = Chain().mine(10, FX["public"]["txs"]).mine(11)
    assert len(onchain.read_block(c.raw[10], c.hash[10])) == 1 + len(FX["public"]["txs"]) and len(onchain.read_block(c.raw[11], c.hash[11])) == 1
    raw = c.raw[10]
    for bad in (raw[:-1], raw + b"\0", raw[:-30] + bytes([raw[-30] ^ 1]) + raw[-29:], b"", raw[:80]):
        with pytest.raises(ValueError):
            onchain.read_block(bad, c.hash[10])
    with pytest.raises(ValueError):
        onchain.read_block(raw, c.hash[11])


def test_random_bytes_never_crash_the_parsers():
    import random
    rnd = random.Random(1)
    c = Chain().mine(10, FX["public"]["txs"][:4])
    for _ in range(3000):
        raw = bytearray(c.raw[10])
        for _ in range(rnd.randrange(1, 4)):
            raw[rnd.randrange(80, len(raw))] = rnd.randrange(256)
        for f in (lambda: onchain.read_block(bytes(raw), c.hash[10]), lambda: onchain.parse_tx(bytes(raw), rnd.randrange(len(raw))), lambda: onchain._pushes(bytes(raw[:200]))):
            try:
                f()
            except ValueError:
                pass


def test_rebuild_and_every_way_it_can_be_wrong():
    txs = {dsha(bytes.fromhex(t))[::-1].hex(): bytes.fromhex(t) for t in FX["public"]["txs"]}
    m, data = onchain.rebuild_asset(FX["public"]["id"], txs.get)
    assert data == bytes.fromhex(FX["file"]) and m["name"] == "doge.bin"
    used = []
    onchain.rebuild_asset(FX["public"]["id"], lambda t: used.append(t) or txs[t])
    for missing in used:                               # (each inscription's first transaction only funds it: no content)
        with pytest.raises(ValueError):
            onchain.rebuild_asset(FX["public"]["id"], {k: v for k, v in txs.items() if k != missing}.get)
    k = used[2]
    with pytest.raises(ValueError):
        onchain.rebuild_asset(FX["public"]["id"], {**txs, k: txs[k][:-1] + b"\x01"}.get)
    good = json.dumps(m)
    h = m["chunks"][0]
    for f in (lambda x: x.update(size=x["size"] + 1), lambda x: x.update(root="0" * 64), lambda x: x["chunks"].reverse(), lambda x: x["chunks"].pop(),
              lambda x: x["chunks"].append(h), lambda x: x.update(network="bitcoin"), lambda x: x.update(v=2), lambda x: x.update(name=5), lambda x: x.update(chunks=[]),
              lambda x: x["chunks"][0].update(size=True)):
        x = json.loads(good)
        f(x)
        with pytest.raises(ValueError):
            onchain.read_manifest(json.dumps(x))


def _wire(app, monkeypatch, tmp_path, chain, nodes):
    """Real agents' answers over the simulated chain: {node id: chain}."""
    import store.network as N
    mod, _, srv = _agent(tmp_path, monkeypatch, {})
    srv.shutdown()
    app.config.update(FAKE_TIP=chain.tip, FAKE_HASHES=type("H", (dict,), {"get": lambda s, k, d=None: chain.rpc("getblockhash", [k])})())
    asked = []

    def hub(ids, path, timeout_ms=4000):
        out = {}
        for i in ids:
            if i not in nodes:
                continue
            asked.append((i, path))
            mod.rpc = lambda cfg, m, p=None: nodes[i].rpc(m, p or [])
            st, ct, body = mod.from_node({}, path)
            out[i] = {"status": st, "ctype": ct, "body": base64.b64encode(body).decode()}
        return out
    monkeypatch.setattr(N, "_hub_ask", hub)
    with app.app_context():
        N.sync({i: {"height": chain.tip} for i in nodes})
    return mod, asked


def test_archival_and_pruned_are_proven_not_claimed(app, client, monkeypatch, tmp_path):
    _on(app)
    full, pruned, liar = Chain(), Chain(), Chain()
    pruned.pruned_below = 4000
    a, b, c = _node(app, client, 0x11), enroll(app, client, 0x12)[0], _node(app, client, 0x13)
    _wire(app, monkeypatch, tmp_path, full, {a: full, b: pruned, c: liar})
    liar.rpc = lambda m, p: "00" * 200 if m == "getblock" else Chain.rpc(liar, m, p)
    with app.app_context():
        from store import assets
        from store.db import query
        assets.check_history(pick=1234)
        ids = {r["public_id"]: r for r in query("SELECT * FROM network_nodes")}
        assert [assets.node_class(ids[n]["id"]) for n in (a, b, c)] == ["archival", "pruned", "unproven"]
        assert ids[c]["checks_bad"] == 2 and ids[a]["checks_bad"] == 0
        assert assets.check_history(pick=1234) == {}                          # not asked again right away


def test_asset_is_published_only_when_proven(app, client, monkeypatch, tmp_path):
    _on(app)
    A = FX["public"]
    chain = Chain()
    n1, n2 = _node(app, client, 0x21), _node(app, client, 0x22)
    bad = Chain()
    nodes = {n1: bad, n2: chain}
    mod, asked = _wire(app, monkeypatch, tmp_path, chain, nodes)
    assert client.post("/network/api/v1/assets", json={"id": "nope"}).status_code == 400
    url = client.post("/network/api/v1/assets", json={"id": A["id"]}).json["url"]
    st = lambda: client.get(f"/network/api/v1/assets/{A['id']}").json["asset"]
    with app.app_context():
        from store import assets
        from store.db import query
        assert assets.check(A["id"]) == "checking"                            # nobody has it yet
        assert client.get(f"/network/api/v1/assets/{A['id']}/content").status_code == 404
        # sent but still waiting for a block
        for t in A["txs"]:
            r = bytes.fromhex(t)
            chain.tx[dsha(r)[::-1].hex()] = r
        chain.where = {**{k: 0 for k in chain.tx}, **chain.where}
        chain.hash[0] = "0" * 64
        orig = Chain.rpc
        chain.rpc = lambda m, p: {k: v for k, v in orig(chain, m, p).items() if k != "blockhash"} if m == "getrawtransaction" and p[0] in chain.tx else orig(chain, m, p)
        assert assets.check(A["id"]) == "confirming" and "Not published yet" in client.get(url).data.decode()
        del chain.rpc
        # the parts are in, and the manifest is only 3 blocks deep
        cut = next(i for i, t in enumerate(A["txs"]) if dsha(bytes.fromhex(t))[::-1].hex() == A["parts"][-1][:64]) + 1
        chain.mine(4000, A["txs"][:cut]).mine(4998, A["txs"][cut:])
        assert assets.check(A["id"]) == "confirming" and st()["detail"] == "3 of 6 confirmations."
        # a node that lies about the height proves nothing
        bad.tx, bad.where, bad.raw, bad.hash = chain.tx, {k: 4000 for k in chain.tx}, chain.raw, chain.hash
        app.config["FAKE_TIP"] = 5010
        from store import network
        monkeypatch.setattr(network, "chain_tip", lambda: 5010)
        assert assets.check(A["id"]) == "confirming"
        nodes.pop(n1)
        assert assets.check(A["id"]) == "published"
        assert all(c["height"] == 4000 for c in st()["chunks"])
        assert assets.content(A["id"]) == bytes.fromhex(FX["file"])
        # the cache is only a cache: damaged or deleted, the file comes back from Dogecoin
        f = assets._cache(A["sha256"])
        f.write_bytes(b"tampered")
        assert assets.content(A["id"]) == bytes.fromhex(FX["file"])
        f.unlink()
        assert assets.content(A["id"]) == bytes.fromhex(FX["file"])
        # nodes going away doesn't unpublish it
        nodes.clear()
        assert assets.check(A["id"]) == "published"
    r = client.get(f"/network/api/v1/assets/{A['id']}/content")
    assert r.data == bytes.fromhex(FX["file"]) and "attachment" in r.headers["Content-Disposition"] and "sandbox" in r.headers["Content-Security-Policy"]
    assert "Published" in client.get(url).data.decode()


def test_too_big_or_fake_assets_are_refused(app, client, monkeypatch, tmp_path):
    _on(app)
    chain = Chain().mine(4000, FX["public"]["txs"])
    n = _node(app, client, 0x31)
    _wire(app, monkeypatch, tmp_path, chain, {n: chain})
    with app.app_context():
        from store import assets, settings
        part = FX["public"]["parts"][0]                                       # a real inscription, but not a manifest
        assets.register(part)
        assert assets.check(part) == "invalid"
        settings.set_value("dnode_asset_max_mb", "0")
        assets.register(FX["public"]["id"])
        assert assets.check(FX["public"]["id"]) == "invalid"


def test_rebuild_with_only_a_dogecoin_node(tmp_path, monkeypatch, capsys):
    """The store, hub and indexer don't exist here: one person, one Dogecoin node."""
    chain = Chain().mine(4000, FX["public"]["txs"] + FX["private"]["txs"])
    mod, _, srv = _agent(tmp_path, monkeypatch, {})
    srv.shutdown()
    monkeypatch.setattr(mod, "rpc", lambda cfg, m, p=None: chain.rpc(m, p or []))

    def run(mid, out):
        monkeypatch.setattr("sys.argv", ["dnode.py", "rebuild", mid, "--out", str(out)])
        mod.main()
    run(FX["public"]["id"], tmp_path / "a")
    assert (tmp_path / "a").read_bytes() == bytes.fromhex(FX["file"])
    with pytest.raises(SystemExit):
        run(FX["public"]["id"], tmp_path / "a")                               # never overwrites
    run(FX["private"]["id"], tmp_path / "b")
    got = (tmp_path / "b").read_bytes()
    assert got.startswith(b"DENC1\n") and b"secret" not in got and b"plan.txt" not in got and "encrypted" in capsys.readouterr().out
    everything = b"".join(bytes.fromhex(t) for t in FX["private"]["txs"])
    assert b"much secret" not in everything and b"plan.txt" not in everything and FX["code"].encode() not in everything
    chain.pruned_below = 4500
    with pytest.raises(SystemExit):
        run(FX["public"]["id"], tmp_path / "c")
    assert not os.path.exists(tmp_path / "c")
