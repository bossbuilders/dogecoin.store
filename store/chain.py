"""Blockchain read adapters for payment verification.

Each adapter answers one question: which outputs has this address received?
Configure with STORE_CHAIN_ADAPTERS ("blockcypher", "rpc", or "blockcypher,rpc").
With two adapters, an output only counts when both report it with the same
value, and the lower confirmation count wins.

The admin settings "Ðnode: wallets and payments use nodes" and "Ðnode: ask nodes before
BlockCypher" bring the owner's trusted nodes in, before or after the adapters above.
"""
import datetime as dt
import json
import time
from dataclasses import dataclass
from decimal import Decimal

import requests
from flask import current_app

from .money import KOINU


@dataclass(frozen=True)
class Output:
    txid: str
    vout: int
    value_koinu: int
    confirmations: int
    seen_at: int          # unix seconds the tx was first seen/confirmed (best effort)
    from_self: bool = False  # tx also spends from this address (i.e. change), not money from someone else


class ChainError(Exception):
    pass


def _iso(ts):
    if not ts:
        return 0
    try:
        return int(dt.datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp())
    except ValueError:
        return 0


class BlockCypher:
    name = "blockcypher"
    URL = "https://api.blockcypher.com/v1/doge/main/addrs/{addr}"

    def received(self, address):
        params = {"limit": 200}
        tok = current_app.config.get("BLOCKCYPHER_TOKEN")
        if tok:
            params["token"] = tok
        try:
            r = requests.get(self.URL.format(addr=address), params=params, timeout=current_app.config["CHAIN_TIMEOUT"])
        except requests.RequestException as e:
            raise ChainError(f"blockcypher unreachable: {e.__class__.__name__}")
        if r.status_code != 200:
            raise ChainError(f"blockcypher HTTP {r.status_code}")
        d = r.json()
        out = []
        refs = (d.get("unconfirmed_txrefs") or []) + (d.get("txrefs") or [])
        spent_in = {t["tx_hash"] for t in refs if t.get("tx_input_n") != -1}
        for t in refs:
            if t.get("tx_input_n") != -1:
                continue  # spends from this address, not receipts
            out.append(Output(t["tx_hash"], int(t["tx_output_n"]), int(t["value"]), int(t.get("confirmations") or 0),
                              _iso(t.get("received") or t.get("confirmed")), t["tx_hash"] in spent_in))
        return out


class DogecoinRPC:
    """Own Dogecoin Core node. The receiving address must be imported watch-only:
    `dogecoin-cli importaddress <address> "dogecoin.store" false` (then rescan once)."""
    name = "rpc"

    def _call(self, method, params):
        c = current_app.config
        if not c.get("DOGE_RPC_URL"):
            raise ChainError("rpc not configured")
        try:
            r = requests.post(c["DOGE_RPC_URL"], auth=(c.get("DOGE_RPC_USER") or "", c.get("DOGE_RPC_PASSWORD") or ""),
                              json={"jsonrpc": "1.0", "id": "store", "method": method, "params": params},
                              timeout=c["CHAIN_TIMEOUT"])
        except requests.RequestException as e:
            raise ChainError(f"rpc unreachable: {e.__class__.__name__}")
        d = json.loads(r.text, parse_float=Decimal)
        if d.get("error"):
            raise ChainError(f"rpc error: {d['error'].get('message')}")
        return d["result"]

    def received(self, address):
        out = []
        txs = []
        for page in range(20):                            # newest first in pages of 1000, back two months: a busy shop has many
            more = self._call("listtransactions", ["*", 1000, page * 1000, True])
            txs += more
            if len(more) < 1000 or min(int(t.get("time") or 0) for t in more) < time.time() - 60 * 86400:
                break
        sent = {t["txid"] for t in txs if t.get("category") == "send"}
        seen = set()
        for t in txs:
            if t.get("category") != "receive" or t.get("address") != address or (t["txid"], t["vout"]) in seen:
                continue
            seen.add((t["txid"], t["vout"]))              # a payment arriving between two pages shows up twice
            out.append(Output(t["txid"], int(t["vout"]), int(Decimal(t["amount"]) * KOINU),
                              int(t.get("confirmations") or 0), int(t.get("timereceived") or t.get("time") or 0),
                              t["txid"] in sent and self._spends_from(t["txid"], address)))
        return out

    def _spends_from(self, txid, address):
        """"send" only says that some address in Core's wallet paid. A seller buying from another seller isn't change, so look."""
        try:
            for i in self._call("getrawtransaction", [txid, 1])["vin"]:
                o = self._call("getrawtransaction", [i["txid"], 1])["vout"][i["vout"]]
                if address in (o["scriptPubKey"].get("addresses") or []):
                    return True
            return False
        except (ChainError, KeyError, IndexError, TypeError):
            return True                                   # can't tell: never take change for a payment


def tip_height():
    """The chain's height from our own node, else the explorer. Raises ChainError if neither answers."""
    c = current_app.config
    if c["CHAIN_ADAPTERS"] == "fake":
        if c.get("FAKE_TIP") is None:
            raise ChainError("no fake tip")
        return c["FAKE_TIP"]
    errors = []
    if c.get("DOGE_RPC_URL"):
        try:
            return int(DogecoinRPC()._call("getblockcount", []))
        except (ChainError, ValueError, TypeError) as e:
            errors.append(str(e))
    tok = c.get("BLOCKCYPHER_TOKEN")
    try:
        r = requests.get("https://api.blockcypher.com/v1/doge/main", params={"token": tok} if tok else {}, timeout=c["CHAIN_TIMEOUT"])
        if r.status_code == 200:
            return int(r.json()["height"])
        errors.append(f"blockcypher HTTP {r.status_code}")
    except (requests.RequestException, ValueError, KeyError, TypeError) as e:
        errors.append(f"blockcypher: {e.__class__.__name__}")
    raise ChainError("; ".join(errors))


def block_hash(height):
    """The block hash at a height, from our own node or the explorer."""
    c = current_app.config
    if c["CHAIN_ADAPTERS"] == "fake":
        h = c.get("FAKE_HASHES", {}).get(height)
        if not h:
            raise ChainError("no fake block")
        return h
    if c.get("DOGE_RPC_URL"):
        try:
            return str(DogecoinRPC()._call("getblockhash", [height]))
        except (ChainError, ValueError):
            pass
    tok = c.get("BLOCKCYPHER_TOKEN")
    try:
        r = requests.get(f"https://api.blockcypher.com/v1/doge/main/blocks/{int(height)}", timeout=c["CHAIN_TIMEOUT"],
                         params={"limit": 1, "txstart": 0, **({"token": tok} if tok else {})})
        d = r.json() if r.status_code == 200 else {}
        if d.get("height") == height and isinstance(d.get("hash"), str) and len(d["hash"]) == 64:
            return d["hash"]
    except (requests.RequestException, ValueError):
        pass
    raise ChainError("block hash unavailable")


def raw_block(hash_):
    c = current_app.config
    if c["CHAIN_ADAPTERS"] == "fake" or not c.get("DOGE_RPC_URL"):
        raise ChainError("no node of our own")
    try:
        return bytes.fromhex(DogecoinRPC()._call("getblock", [hash_, False]))
    except (TypeError, ValueError) as e:
        raise ChainError(str(e))


def tx_chain(txid):
    """{'txs': [raw hex, last first], 'height'}: an inscription's transactions, from our own node."""
    from .onchain import tx_chain as walk
    c = current_app.config
    if c["CHAIN_ADAPTERS"] == "fake" or not c.get("DOGE_RPC_URL"):
        raise ChainError("no node of our own")

    def ask(method, params):
        try:
            return DogecoinRPC()._call(method, params)
        except ChainError:
            return None
    d = walk(txid, ask)
    if not d:
        raise ChainError("transaction not found")
    return d


def raw_tx(txid, nodes_only=False):
    """One transaction's bytes: from our own node, then Ðnodes and the explorer as the admin settings say. Hashed here, so none
    of them can alter it."""
    from .onchain import dsha
    c = current_app.config

    def good(raw):
        return raw if raw and dsha(raw)[::-1].hex() == txid else None
    if c["CHAIN_ADAPTERS"] == "fake" and not c.get("FAKE_NODE_WALLET"):
        raw = good(bytes.fromhex(c.get("FAKE_RAW_TXS", {}).get(txid, "")))
        if not raw:
            raise ChainError("no fake transaction")
        return raw
    if c.get("DOGE_RPC_URL"):
        try:
            raw = good(bytes.fromhex(DogecoinRPC()._call("getrawtransaction", [txid])))
            if raw:
                return raw
        except (ChainError, TypeError, ValueError):
            pass
    order = _node_order()
    ways = {"first": (_raw_from_nodes, _raw_from_explorer), "after": (_raw_from_explorer, _raw_from_nodes), "": (_raw_from_explorer,)}[order]
    for way in (_raw_from_nodes,) if nodes_only else ways:
        raw = good(way(txid))
        if raw:
            return raw
    raise ChainError("Couldn't read that transaction right now. Try again in a minute.")


def _raw_from_nodes(txid):
    from . import assets
    try:
        return assets._Txs()(txid)
    except (assets.AssetError, ChainError):
        return None


def _raw_from_explorer(txid):
    c = current_app.config
    if c["CHAIN_ADAPTERS"] == "fake":
        return None
    tok = c.get("BLOCKCYPHER_TOKEN")
    try:
        r = requests.get(f"https://api.blockcypher.com/v1/doge/main/txs/{txid}", timeout=c["CHAIN_TIMEOUT"],
                         params={"includeHex": "true", "limit": 1, **({"token": tok} if tok else {})})
        return bytes.fromhex(r.json()["hex"]) if r.status_code == 200 else None
    except (requests.RequestException, ValueError, KeyError, TypeError):
        return None


def _node_order():
    """'' (nodes off), 'first' or 'after': the admin settings that also decide for wallets."""
    from . import network, settings
    if not settings.get("network_wallet_data") or not network.enabled():
        return ""
    return "first" if settings.get("network_wallet_first") else "after"


_receipts = {}                          # (address, txid) -> ([(vout, koinu)], spends from the address too). A transaction never changes.


class TrustedNode:
    """The owner's trusted Ðnodes (ÐAWG's address index). Community nodes are never asked about payments: several of them
    could be one person's. Each transaction's bytes are hashed and read here; the node's word is only taken for which
    transactions there are, when, and how deep."""
    name = "dnode"
    LIMIT, DAYS = 100, 60

    def received(self, address):
        from . import network
        from .payoutproof import read
        got = network.ask_wallet(f"/api/v1/address/{address}/history?limit={self.LIMIT}", trusted_only=True)
        try:
            d = json.loads(got[2]) if got else None
            if not isinstance(d, dict) or d["address"] != address or d["mempool"] is not True:
                raise ChainError("no trusted node could answer")
            tip = network.chain_tip()
            if tip and tip - int(d["core_height"]) > 6:
                raise ChainError("the trusted node is behind")
            rows = [(x["txid"], int(x["delta"]), int(x["confirmations"]), int(x["time"] or 0)) for x in d["history"]]
        except (ValueError, KeyError, TypeError):
            raise ChainError("the trusted node's answer can't be read")
        out = []
        for txid, delta, conf, at in rows:
            if delta <= 0 or at and at < time.time() - self.DAYS * 86400:
                continue                                  # not money coming in, or long settled
            k = (address, txid)
            if k not in _receipts:
                _paid, senders, outs = read(txid, nodes_only=True)
                if len(_receipts) > 20000:
                    _receipts.clear()
                _receipts[k] = [(n, v) for n, a, v in outs if a == address], address in senders
            pays, own = _receipts[k]
            if not own and sum(v for _, v in pays) != delta:
                raise ChainError("the trusted node's answer doesn't add up")
            out += [Output(txid, n, v, conf, _first_seen(txid, n, at), own) for n, v in pays]
        return out


def _first_seen(txid, vout, at):
    """A node gives a mined transaction its block's time. If we saw it waiting before that, it was sent by then."""
    from .db import query
    r = query("SELECT first_seen_at FROM payments WHERE txid=? AND vout=?", (txid, vout), one=True)
    return min(at, r["first_seen_at"]) if r and at else at


class FakeChain:
    """Test adapter: outputs come from app.config['FAKE_CHAIN'][address]."""
    name = "fake"

    def received(self, address):
        if current_app.config.get("FAKE_CHAIN_DOWN"):
            raise ChainError("fake chain down")
        return [Output(**o) for o in current_app.config.setdefault("FAKE_CHAIN", {}).get(address, [])]


ADAPTERS = {"blockcypher": BlockCypher, "rpc": DogecoinRPC, "fake": FakeChain}


def received(address):
    """Returns (outputs, sources). Raises ChainError only if nobody could answer. Every payment check in the store comes through
    here: orders, tips, ads, refunds, payouts and Ðnode invoices."""
    order = _node_order()
    if order == "first" and "," not in current_app.config["CHAIN_ADAPTERS"]:      # a cross-check of two adapters is never skipped
        try:
            return TrustedNode().received(address), ["dnode"]
        except ChainError:
            return _adapters(address)
    try:
        return _adapters(address)
    except ChainError:
        if not order:
            raise
        return TrustedNode().received(address), ["dnode"]


def _adapters(address):
    names = [n.strip() for n in current_app.config["CHAIN_ADAPTERS"].split(",") if n.strip()]
    results, errors = {}, []
    for n in names:
        try:
            results[n] = {(o.txid, o.vout): o for o in ADAPTERS[n]().received(address)}
        except ChainError as e:
            errors.append(str(e))
    if not results:
        raise ChainError("; ".join(errors) or "no chain adapter configured")
    if len(results) == 1:
        (src, outs), = results.items()
        return list(outs.values()), [src]
    # Cross-check: keep outputs every responding adapter agrees on.
    sets = list(results.values())
    agreed = []
    for key, o in sets[0].items():
        others = [s.get(key) for s in sets[1:]]
        if all(x is not None and x.value_koinu == o.value_koinu for x in others):
            agreed.append(Output(o.txid, o.vout, o.value_koinu, min([o.confirmations] + [x.confirmations for x in others]),
                                 min([o.seen_at] + [x.seen_at for x in others if x.seen_at]) or o.seen_at,
                                 o.from_self or any(x.from_self for x in others)))
    return agreed, list(results)
