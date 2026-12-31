"""Chain data for the Dogecoin.Store Wallet: unspent coins, Doginal checks, and sending signed transactions.

The wallet signs in the browser; the server never sees a key. It only looks up public chain data and passes
already-signed transactions to the network, after checking them against the owner's limits.
"""
import json
import time

import requests
from flask import current_app

from .chain import ChainError

BC = "https://api.blockcypher.com/v1/doge/main"
_cache = {}                       # (txid, vout) -> (expires, what output_info() says)
_disputed = {}                             # coin -> until when


def _get(url, **params):
    tok = current_app.config.get("BLOCKCYPHER_TOKEN")
    if tok:
        params["token"] = tok
    try:
        r = requests.get(url, params=params, timeout=current_app.config["CHAIN_TIMEOUT"])
    except requests.RequestException as e:
        raise ChainError(f"chain unreachable: {e.__class__.__name__}")
    if r.status_code != 200:
        raise ChainError(f"chain HTTP {r.status_code}")
    return r.json()


# ---------- where wallets get coins and history: BlockCypher, Ðnodes (ÐAWG's address index), in the order set ----------
def _node_json(path):
    """A node's answer as JSON, or None. Only used when the owner switched wallet data from nodes on."""
    from . import settings
    if not settings.get("network_wallet_data") or not settings.get("network_enabled"):
        return None
    try:
        from . import network
        got = network.ask_wallet(path)
        return json.loads(got[2]) if got and got[0] == 200 else None
    except Exception:
        current_app.logger.exception("asking nodes for %s", path)
        return None


def _node_utxos(address):
    d = _node_json(f"/api/v1/address/{address}/utxos?limit=2000")
    if not isinstance(d, dict) or d.get("address") != address or d.get("more") or d.get("mempool") is not True or not isinstance(d.get("utxos"), list):
        return None                      # incomplete, or couldn't see waiting payments: not good enough to pay from
    out = []
    for u in d["utxos"]:
        if not (isinstance(u.get("txid"), str) and len(u["txid"]) == 64 and isinstance(u.get("vout"), int) and isinstance(u.get("value"), int) and u["value"] >= 0):
            return None
        out.append({"txid": u["txid"], "vout": u["vout"], "koinu": u["value"], "confirmations": int(u.get("confirmations") or 0)})
    return out


def _node_history(address, limit):
    import datetime
    d = _node_json(f"/api/v1/address/{address}/history?limit={min(max(limit, 1), 500)}")
    if not isinstance(d, dict) or d.get("address") != address or not isinstance(d.get("history"), list):
        return None
    out = []
    for x in d["history"]:
        if not (isinstance(x.get("txid"), str) and isinstance(x.get("delta"), int)):
            return None
        t = x.get("time")
        out.append({"txid": x["txid"], "delta_koinu": x["delta"], "confirmations": int(x.get("confirmations") or 0),
                    "time": datetime.datetime.fromtimestamp(t, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if isinstance(t, int) else None})
    return out


_checks = {"n": 0}


def _nodes_first():
    from . import settings
    return bool(settings.get("network_wallet_data") and settings.get("network_wallet_first"))


def _second_look(address, from_node):
    """Now and then, compare a node's coins with BlockCypher's (only coins both should know: 3+ confirmations)."""
    _checks["n"] += 1
    if _checks["n"] % 10:
        return True
    try:
        bc = _bc_utxos(address)
    except ChainError:
        return True
    settled = lambda us: sorted((u["txid"], u["vout"], u["koinu"]) for u in us if u["confirmations"] >= 3)  # noqa: E731
    if settled(bc) != settled(from_node):
        current_app.logger.error("a node and BlockCypher list different coins for %s", address)
        try:
            from . import network
            network._set_state("wallet_disagree", None)
        except Exception:
            pass
        return False
    return True


def utxos(address):
    """[{txid, vout, koinu, confirmations}] for one address: BlockCypher or Ðnodes, in the order the owner set."""
    if current_app.config["CHAIN_ADAPTERS"] == "fake" and not current_app.config.get("FAKE_NODE_WALLET"):
        if current_app.config.get("FAKE_CHAIN_DOWN"):
            raise ChainError("fake chain down")
        return [dict(u) for u in current_app.config.setdefault("FAKE_UTXOS", {}).get(address, [])]
    if _nodes_first():
        got = _node_utxos(address)
        if got is not None and _second_look(address, got):
            return got
        return _bc_utxos(address)
    try:
        return _bc_utxos(address)
    except ChainError:
        got = _node_utxos(address)
        if got is None:
            raise
        return got


def _bc_utxos(address):
    if current_app.config["CHAIN_ADAPTERS"] == "fake":
        if current_app.config.get("FAKE_CHAIN_DOWN"):
            raise ChainError("fake chain down")
        return [dict(u) for u in current_app.config.setdefault("FAKE_UTXOS", {}).get(address, [])]
    d = _get(f"{BC}/addrs/{address}", unspentOnly="true", includeScript="false", limit=200)
    out, seen = [], set()
    for t in (d.get("unconfirmed_txrefs") or []) + (d.get("txrefs") or []):
        if t.get("tx_output_n", -1) < 0 or t.get("spent"):
            continue
        key = (t["tx_hash"], int(t["tx_output_n"]))
        if key in seen:
            continue
        seen.add(key)
        out.append({"txid": key[0], "vout": key[1], "koinu": int(t["value"]), "confirmations": int(t.get("confirmations") or 0)})
    return out


def history(address, limit=50):
    """Recent transactions touching one address: [{txid, delta_koinu, confirmations, time}] (newest first).
    delta = what this address received minus what it spent in that transaction."""
    if current_app.config["CHAIN_ADAPTERS"] == "fake" and not current_app.config.get("FAKE_NODE_WALLET"):
        if current_app.config.get("FAKE_CHAIN_DOWN"):
            raise ChainError("fake chain down")
        return [dict(t) for t in current_app.config.setdefault("FAKE_HISTORY", {}).get(address, [])]
    if _nodes_first():
        got = _node_history(address, limit)
        if got is not None:
            return got
        return _bc_history(address, limit)
    try:
        return _bc_history(address, limit)
    except ChainError:
        got = _node_history(address, limit)
        if got is None:
            raise
        return got


def _bc_history(address, limit=50):
    if current_app.config["CHAIN_ADAPTERS"] == "fake":
        if current_app.config.get("FAKE_CHAIN_DOWN"):
            raise ChainError("fake chain down")
        return [dict(t) for t in current_app.config.setdefault("FAKE_HISTORY", {}).get(address, [])]
    d = _get(f"{BC}/addrs/{address}", limit=limit, includeScript="false")
    txs = {}
    for t in (d.get("unconfirmed_txrefs") or []) + (d.get("txrefs") or []):
        h = t.get("tx_hash")
        if not h:
            continue
        e = txs.setdefault(h, {"txid": h, "delta_koinu": 0, "confirmations": int(t.get("confirmations") or 0),
                               "time": t.get("confirmed") or t.get("received")})
        v = int(t.get("value") or 0)
        e["delta_koinu"] += v if int(t.get("tx_input_n", -1)) < 0 else -v
    return sorted(txs.values(), key=lambda e: (e["confirmations"] > 0, -(e["confirmations"] or 0)))[:limit]


def indexers():
    """Doginals indexers to ask, in order (DOGINALS_INDEXER_URL may list several, comma-separated)."""
    return [u.strip().rstrip("/") for u in (current_app.config.get("DOGINALS_INDEXER_URL") or "").split(",") if u.strip()]


def _answers(path):
    """Each usable answer in turn, as (data, status): our own indexers first, then Ðnode (a trusted node, or a quorum)."""
    headers = {"Accept": "application/json"}
    tok = current_app.config.get("DOGINALS_INDEXER_TOKEN")
    if tok:
        headers["X-Indexer-Key"] = tok
    for url in indexers():
        try:
            r = requests.get(f"{url}{path}", headers=headers, timeout=current_app.config["CHAIN_TIMEOUT"])
        except requests.RequestException:
            continue
        if r.status_code == 404:
            yield None, 404
        if r.status_code != 200:
            continue
        try:
            data = r.json()
        except ValueError:
            continue
        yield data, 200
    got = _network(path)
    if got:
        if got[0] == 404:
            yield None, 404
            return
        try:
            data = json.loads(got[2])
        except ValueError:
            return
        yield data, 200


def _get_json(path):
    """The first usable answer: (data, status), or (None, None)."""
    return next(_answers(path), (None, None))


def ask_one(url, path):
    """One indexer's answer as JSON (a bare number counts), or None."""
    tok = current_app.config.get("DOGINALS_INDEXER_TOKEN")
    try:
        r = requests.get(f"{url}{path}", headers={"Accept": "application/json", **({"X-Indexer-Key": tok} if tok else {})}, timeout=current_app.config["CHAIN_TIMEOUT"])
        return r.json() if r.status_code == 200 else None
    except (requests.RequestException, ValueError):
        return None


def two_must_agree():
    from . import settings
    return bool(settings.get("indexer_two_must_agree"))


def agreed(path, view):
    """An answer to rely on, or None. view(data) picks out the part that matters (None = this indexer can't tell).
    With "two indexers must agree" on, two different ones have to say the same."""
    first = None
    for data, status in _answers(path):
        seen = view(data) if status == 200 and isinstance(data, dict) else None
        if seen is None:
            continue
        if not two_must_agree():
            return data
        if first is None:
            first = (data, seen)
        else:
            if seen != first[1]:
                # The same moment, a different answer. (Different blocks just means one is a step ahead.)
                if data.get("block_count") == first[0].get("block_count"):
                    _disagreed(path)
                return None
            return data
    return None


def _network(path):
    try:
        from . import network
        return network.ask(path) if network.enabled() else None
    except Exception:
        return None


def _faked():
    c = current_app.config
    return c["CHAIN_ADAPTERS"] == "fake" and not c.get("FAKE_BUT_REAL_INDEXER")


def _on_coin(d):
    """What an indexer's /output answer says is on a coin, in a form two answers can be compared in; None if it can't tell.
    Only ÐAWG's answers have `drc20_transfers`; without it we don't know that tokens were even looked at."""
    ins, dunes = d.get("inscriptions"), d.get("runes")
    if not isinstance(ins, list) or not ins and d.get("spent") is not False:
        # An indexer that hasn't reached this coin's block yet answers "no Doginals, spent". The coins we ask about are
        # unspent, so that isn't a "no": it's "don't know" (and isn't remembered, so it's asked again).
        return None
    aware = isinstance(d.get("drc20_transfers"), list) and isinstance(dunes, dict)
    return {"ids": sorted(str(i) for i in ins if isinstance(i, str)),
            "dunes": {str(n): str(p.get("amount")) for n, p in dunes.items() if isinstance(p, dict)} if aware else None,
            "transfers": sorted((str(t.get("id")), str(t.get("ticker")), str(t.get("amount"))) for t in d["drc20_transfers"] if isinstance(t, dict)) if aware else None}


def output_info(txid, vout):
    """Everything on one coin: {ids, dunes, transfers}, or None if no indexer could tell. `dunes` and `transfers` are None
    when the indexer doesn't follow tokens."""
    c = current_app.config
    if _faked():
        key = f"{txid}:{vout}"
        if key in c.setdefault("FAKE_INSCRIPTIONS", {}):
            ids = list(c["FAKE_INSCRIPTIONS"][key])
        else:
            v = c.setdefault("FAKE_INSCRIBED", {}).get(key)
            if v is None:
                return None
            ids = ["fake" + "0" * 60 + "i0"] if v else []
        return {"ids": ids, "dunes": c.setdefault("FAKE_DUNES", {}).get(key, {}), "transfers": []}
    hit = _cache.get((txid, vout))
    if hit and hit[0] > time.time():
        return hit[1]
    path, seen, first = f"/output/{txid}:{vout}", None, None
    for d, status in _answers(path):
        if status == 404:
            return None                             # Core doesn't know this transaction
        got = _on_coin(d) if isinstance(d, dict) else None
        if got is None:
            continue
        if not two_must_agree():
            seen = got
            break
        if first is None:
            first = got
            continue
        if got["ids"] != first["ids"] or None not in (got["dunes"], first["dunes"]) and (got["dunes"], got["transfers"]) != (first["dunes"], first["transfers"]):
            _disagreed(path)
            _disputed[(txid, vout)] = time.time() + 600
            return None
        seen = got if got["dunes"] is not None else first
        break
    if seen is None:
        return None
    seen = {**seen, "ids": seen["ids"][:50]}
    if len(_cache) > 20000:
        _cache.clear()
        _disputed.clear()
    _cache[(txid, vout)] = (time.time() + (3600 if seen["ids"] or seen["dunes"] else 600), seen)
    return seen


def _disagreed(path):
    current_app.logger.error("two indexers disagree about %s", path)
    try:
        from . import network
        network._set_state("disagree", None)                # so ÐWallet stops saying "checked by two indexers"
    except Exception:
        current_app.logger.exception("couldn't note the disagreement")


def disputed(txid, vout):
    """Two indexers gave different answers about this coin a moment ago, so one of them saw something on it: never spend it."""
    return _disputed.get((txid, vout), 0) > time.time()


def known_dunes(txid, vout):
    """Dunes on a coin we looked at a moment ago (nothing is asked): {} or None if there's nothing on record."""
    if _faked():
        return current_app.config.setdefault("FAKE_DUNES", {}).get(f"{txid}:{vout}")
    hit = _cache.get((txid, vout))
    return hit[1]["dunes"] if hit else None


def output_ids(txid, vout):
    """Inscription ids on one coin: a list (maybe empty), or None if no indexer could tell."""
    i = output_info(txid, vout)
    return None if i is None else i["ids"]


def inscribed(txid, vout):
    """True if the coin carries a Doginal, False if an indexer says it carries none, None if none could tell.
    With several indexers the first one that answers decides; if none answers, the wallet stays in safe mode."""
    ids = output_ids(txid, vout)
    return None if ids is None else bool(ids)


def output_state(txid, vout):
    """{'spent': bool, 'inscriptions': [...], 'address': str, 'value': koinu or None} from the indexer, or None."""
    c = current_app.config
    if _faked():
        key = f"{txid}:{vout}"
        return {"spent": key in c.setdefault("FAKE_SPENT", set()), "inscriptions": output_ids(txid, vout) or [],
                "address": c.setdefault("FAKE_OUTPUT_ADDRESS", {}).get(key), "value": c.setdefault("FAKE_OUTPUT_VALUE", {}).get(key)}
    d, _ = _get_json(f"/output/{txid}:{vout}")
    if not isinstance(d, dict):
        return None
    return {"spent": bool(d.get("spent")), "inscriptions": [i for i in (d.get("inscriptions") or []) if isinstance(i, str)],
            "address": d.get("address") if isinstance(d.get("address"), str) else None,
            "value": d["value"] if isinstance(d.get("value"), int) and not isinstance(d.get("value"), bool) else None}


def inscription(iid):
    """Public details of one Doginal: number, content type, where it sits (satpoint) and its coin's value."""
    c = current_app.config
    if _faked():
        return c.setdefault("FAKE_INSCRIPTION_META", {}).get(iid)
    d, _ = _get_json(f"/inscription/{iid}")
    if not isinstance(d, dict):
        return None
    keep = ("id", "number", "content_type", "content_length", "satpoint", "output", "value", "address", "height", "timestamp")
    return {k: d.get(k) for k in keep if k in d}


CONTENT_TYPES = ("image/png", "image/jpeg", "image/gif", "image/webp", "image/avif", "image/svg+xml", "text/plain",
                 "application/json", "model/gltf-binary")
CONTENT_MAX = 4 * 1024 * 1024


def content(iid):
    """(content_type, bytes) of a Doginal for display, only for safe types and sizes; None otherwise."""
    c = current_app.config
    if _faked():
        return c.setdefault("FAKE_CONTENT", {}).get(iid)
    headers = {}
    if c.get("DOGINALS_INDEXER_TOKEN"):
        headers["X-Indexer-Key"] = c["DOGINALS_INDEXER_TOKEN"]
    for url in indexers():
        try:
            r = requests.get(f"{url}/content/{iid}", headers=headers, timeout=c["CHAIN_TIMEOUT"] + 7, stream=True)
        except requests.RequestException:
            continue
        if r.status_code != 200:
            continue
        ctype = (r.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype not in CONTENT_TYPES:
            return None
        body = r.raw.read(CONTENT_MAX + 1, decode_content=True)
        return None if len(body) > CONTENT_MAX else (ctype, body)
    got = _network(f"/content/{iid}")
    if got and got[0] == 200 and got[1] in CONTENT_TYPES and len(got[2]) <= CONTENT_MAX:
        return got[1], got[2]
    return None


def broadcast(raw_hex):
    """Send a signed transaction. Returns the txid. Uses the store's own node when one is configured."""
    c = current_app.config
    if c["CHAIN_ADAPTERS"] == "fake" and not c.get("FAKE_NODE_WALLET"):
        if c.get("FAKE_CHAIN_DOWN"):
            raise ChainError("fake chain down")
        c.setdefault("FAKE_BROADCASTS", []).append(raw_hex)
        return c.get("FAKE_TXID", "f" * 64)
    errors = []
    if "rpc" in c["CHAIN_ADAPTERS"] and c.get("DOGE_RPC_URL"):
        try:
            from .chain import DogecoinRPC
            return DogecoinRPC()._call("sendrawtransaction", [raw_hex])
        except ChainError as e:
            errors.append(str(e))
    from . import settings
    via_nodes = settings.get("network_wallet_data") and settings.get("network_enabled")
    if via_nodes and settings.get("network_wallet_first"):
        got = _node_push(raw_hex)
        if got:
            return got
    try:
        return _bc_push(raw_hex, errors)
    except ChainError:
        if via_nodes and not settings.get("network_wallet_first"):
            got = _node_push(raw_hex)
            if got:
                return got
        raise


def _node_push(raw_hex):
    """A node's txid, or None. A node's Dogecoin Core refusing it (spent coins, too low a fee) is final: no point asking
    elsewhere."""
    try:
        from . import network
        got = network.push(raw_hex)
    except Exception:
        current_app.logger.exception("sending through nodes")
        return None
    if got and got[0] == "sent":
        return got[1]
    if got and got[0] == "refused":
        raise ChainError(f"the Dogecoin network refused it: {got[1]}")
    return None


def _bc_push(raw_hex, errors):
    c = current_app.config
    if c["CHAIN_ADAPTERS"] == "fake":
        if c.get("FAKE_CHAIN_DOWN"):
            raise ChainError("fake chain down")
        c.setdefault("FAKE_BROADCASTS", []).append(raw_hex)
        return c.get("FAKE_TXID", "f" * 64)
    params = {"token": c["BLOCKCYPHER_TOKEN"]} if c.get("BLOCKCYPHER_TOKEN") else {}
    try:
        r = requests.post(f"{BC}/txs/push", params=params, json={"tx": raw_hex}, timeout=c["CHAIN_TIMEOUT"] + 7)
    except requests.RequestException as e:
        errors.append(f"network unreachable: {e.__class__.__name__}")
        raise ChainError("; ".join(errors))
    try:
        d = r.json()
    except ValueError:
        d = {}
    if r.status_code in (200, 201) and d.get("tx", {}).get("hash"):
        return d["tx"]["hash"]
    errors.append(str(d.get("error") or f"HTTP {r.status_code}")[:300])
    raise ChainError("; ".join(errors))


def mark(coins):
    """Say on each coin whether it holds a Doginal (`inscriptions`) or Dunes (`dunes`): True, False or None (nobody
    could tell). The first 120 are asked about; the rest are "don't know"."""
    for c in coins[:120]:
        on = output_info(c["txid"], c["vout"])
        c["inscriptions"] = None if on is None else bool(on["ids"])
        c["dunes"] = None if on is None or on["dunes"] is None else bool(on["dunes"])
        if on is None and disputed(c["txid"], c["vout"]):
            c["disputed"] = True
    for c in coins[120:]:
        c["inscriptions"] = c["dunes"] = None
    return coins

