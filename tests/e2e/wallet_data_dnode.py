"""ÐWallet's coins, history and sending through a Ðnode, end to end: a real ÐAWG 0.6 with its address index on a
pretend Dogecoin chain, the real Ðnode agent code in front of it, and the store's own wallet code asking through them
(only the hub's network hop is replaced by a direct call). BlockCypher is switched off for the whole test.

    python3 tests/e2e/wallet_data_dnode.py PATH_TO_dawg_FOLDER        (needs Rust)
"""
import base64
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = Path(sys.argv[1]).resolve()
sys.path[:0] = [str(ROOT), str(ROOT / "tests/app"), str(SRC / "tests")]
os.environ.pop("STORE_ENV", None)
from sim import Tx, push  # noqa: E402
import test_dawg  # noqa: E402
from test_dawg import START, Chain, Dawg  # noqa: E402
from test_addresses import Plain, addr, wait_addrs  # noqa: E402

from store import settings  # noqa: E402
from store.app import create_app  # noqa: E402
from store.chain import ChainError  # noqa: E402
from store.db import execute, migrate  # noqa: E402

BAD = []


def ok(name, good, more=""):
    print(("PASS " if good else "FAIL ") + name + (f"  [{more}]" if more and not good else ""), flush=True)
    if not good:
        BAD.append(name)


subprocess.run(["cargo", "build", "--release", "--offline", "-q"], cwd=SRC, check=True)
exe = SRC / "target/release/dawg"
tmp = Path(tempfile.mkdtemp())
ch, node = Chain(950), test_dawg.Node()
ch.grow(60)
node.set(ch.blocks)
d = Dawg(exe, node, tmp, addresses="yes", **{"address-first-height": START - 25})

spec = importlib.util.spec_from_file_location("dnode_agent", ROOT / "deploy/node/dnode.py")
os.environ["DNODE_HOME"] = str(tmp / "dnode")
agent = importlib.util.module_from_spec(spec)
spec.loader.exec_module(agent)
cfg = {"indexer": f"http://127.0.0.1:{d.port}", "conf": str(d.conf), "send_tx": True}

app = create_app("testing", {"DATA_DIR": str(tmp / "store"), "DATABASE": None, "UPLOAD_DIR": None})
migrate(app.config["DATABASE"])
app.config.update(FAKE_NODE_WALLET=True, FAKE_CHAIN_DOWN=True, NETWORK_HUB_SECRET="x")   # BlockCypher is down all along
with app.app_context():
    for k in ("network_enabled", "network_wallet_data", "network_wallet_first"):
        settings.set_value(k, "1")
    execute("INSERT INTO network_nodes(public_id, name, os, version, owner_address, status, trusted, indexer, last_seen, created_at, height, index_height, software) "
            "VALUES ('nmac','Boss Mac','darwin','1.6.0','DGingPxmC8CpXMiZGXun6feyHsPyBvmp2y','active',1,1,?,?,1,1,'dawg')", (int(time.time()), int(time.time())))

from store import network as N  # noqa: E402
from store import walletchain as WC  # noqa: E402


def hub(ids, path, timeout_ms=4000):
    """What the hub and the agent on the node do, minus the network in between."""
    out = {}
    for i in ids:
        if path.startswith("/pushtx/"):
            st, body = agent.send_tx(cfg, path[len("/pushtx/"):])
            st, ct, raw = st, "application/json", json.dumps(body).encode()
        else:
            st, ct, raw = agent.local_get(cfg, path)
        out[i] = {"status": st, "ctype": ct, "body": base64.b64encode(raw).decode()}
    return out


N._hub_ask = hub
try:
    wait_addrs(d, ch.blocks[-1])
    time.sleep(4)                                     # the waiting-transactions reader has looked at Core once
    p = Plain(ch.blocks)
    rich = sorted(p.addresses(), key=lambda a: -sum(c[2] for c in p.coins(a)))[:3]
    with app.test_request_context():
        for a in rich:
            got = sorted((u["txid"], u["vout"], u["koinu"]) for u in WC.utxos(a))
            ok(f"coins of {a[:8]}… come from the node and match a checker that follows every coin", got == sorted((t, v, val) for t, v, val, _ in p.coins(a)))
            h = WC.history(a, limit=500)
            ok(f"history of {a[:8]}… too", [(x["txid"], x["delta_koinu"]) for x in h] == [(t, dl) for _, t, dl in p.history(a)])
        # pay from the richest address: the store's broadcast goes through the node's Dogecoin Core
        a = rich[0]
        coin = max(p.coins(a), key=lambda c: c[2])
        to = b"\x76\xa9\x14" + b"\x44" * 20 + b"\x88\xac"
        t = Tx([(bytes.fromhex(coin[0])[::-1], coin[1], push(b"sig"))], [(coin[2] - 10**6, to)])
        node.pending = [t]
        txid = WC.broadcast(t.raw.hex())
        ok("a payment is sent through the node", txid == t.txid[::-1].hex() and node.mempool == [t])
        time.sleep(4)
        ok("…and shows at once, before any block holds it", [(u["txid"], u["confirmations"]) for u in WC.utxos(addr(to))] == [(txid, 0)])
        ok("the coin it spent is gone from the payer's list", (coin[0], coin[1]) not in {(u["txid"], u["vout"]) for u in WC.utxos(a)})
        try:
            WC.broadcast("01" * 100)
            ok("something Core can't read is refused", False)
        except ChainError as e:
            ok("something Core can't read is refused, with Core's reason", "decode" in str(e).lower(), str(e))
        # the node falls behind: it says so, and with BlockCypher down too the wallet says it can't check
        d.kill()
        try:
            WC.utxos(a)
            ok("with the node off and BlockCypher down, nothing is made up", False)
        except ChainError:
            ok("with the node off and BlockCypher down, nothing is made up", True)
finally:
    d.kill() if d.p.poll() is None else None

print(f"\n{'ALL PASSED' if not BAD else str(len(BAD)) + ' FAILED: ' + ', '.join(BAD)}")
sys.exit(1 if BAD else 0)
