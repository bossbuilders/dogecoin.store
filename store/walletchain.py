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
_cache = {}                       # (txid, vout) -> (expires, True/False)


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


def utxos(address):
    """[{txid, vout, koinu, confirmations}] for one address."""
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


def _get_json(path):
    """GET path from the first indexer that answers with JSON. Returns (data, status) or (None, None)."""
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
            return None, 404
        if r.status_code != 200:
            continue
        try:
            return r.json(), 200
        except ValueError:
            continue
    got = _network(path)                       # then Ðnode (trusted nodes, or community quorum)
    if got:
        if got[0] == 404:
            return None, 404
        try:
            return json.loads(got[2]), 200
        except ValueError:
            pass
    return None, None


def _network(path):
    try:
        from . import network
        return network.ask(path) if network.enabled() else None
    except Exception:
        return None


def output_ids(txid, vout):
    """Inscription ids on one coin: a list (maybe empty), or None if no indexer could tell."""
    c = current_app.config
    if c["CHAIN_ADAPTERS"] == "fake":
        key = f"{txid}:{vout}"
        if key in c.setdefault("FAKE_INSCRIPTIONS", {}):
            return list(c["FAKE_INSCRIPTIONS"][key])
        v = c.setdefault("FAKE_INSCRIBED", {}).get(key)
        return None if v is None else (["fake" + "0" * 60 + "i0"] if v else [])
    hit = _cache.get((txid, vout))
    if hit and hit[0] > time.time():
        return hit[1]
    d, status = _get_json(f"/output/{txid}:{vout}")
    if status == 404:
        return None
    ins = d.get("inscriptions") if isinstance(d, dict) else None
    if not isinstance(ins, list):
        return None
    if not ins and d.get("spent") is not False:
        # An indexer that hasn't reached this coin's block yet answers "no Doginals, spent". The coins we ask about are
        # unspent, so that isn't a "no": it's "don't know" (and isn't remembered, so it's asked again).
        return None
    ids = [str(i) for i in ins if isinstance(i, str)][:50]
    if len(_cache) > 20000:
        _cache.clear()
    _cache[(txid, vout)] = (time.time() + (3600 if ids else 600), ids)
    return ids


def inscribed(txid, vout):
    """True if the coin carries a Doginal, False if an indexer says it carries none, None if none could tell.
    With several indexers the first one that answers decides; if none answers, the wallet stays in safe mode."""
    ids = output_ids(txid, vout)
    return None if ids is None else bool(ids)


def output_state(txid, vout):
    """{'spent': bool, 'inscriptions': [...], 'address': str, 'value': koinu or None} from the indexer, or None."""
    c = current_app.config
    if c["CHAIN_ADAPTERS"] == "fake":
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
    if c["CHAIN_ADAPTERS"] == "fake":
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
    if c["CHAIN_ADAPTERS"] == "fake":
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
    if c["CHAIN_ADAPTERS"] == "fake":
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
