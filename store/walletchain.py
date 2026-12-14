"""Chain data for the Dogecoin.Store Wallet: unspent coins, Doginal checks, and sending signed transactions.

The wallet signs in the browser; the server never sees a key. It only looks up public chain data and passes
already-signed transactions to the network, after checking them against the owner's limits.
"""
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


def indexers():
    """Doginals indexers to ask, in order (DOGINALS_INDEXER_URL may list several, comma-separated)."""
    return [u.strip().rstrip("/") for u in (current_app.config.get("DOGINALS_INDEXER_URL") or "").split(",") if u.strip()]


def _ask(url, txid, vout):
    headers = {"Accept": "application/json"}
    tok = current_app.config.get("DOGINALS_INDEXER_TOKEN")
    if tok:
        headers["X-Indexer-Key"] = tok
    try:
        r = requests.get(f"{url}/output/{txid}:{vout}", headers=headers, timeout=current_app.config["CHAIN_TIMEOUT"])
        if r.status_code != 200:
            return None
        ins = r.json().get("inscriptions")
    except (requests.RequestException, ValueError, AttributeError):
        return None
    return (len(ins) > 0) if isinstance(ins, list) else None


def inscribed(txid, vout):
    """True if the coin carries a Doginal, False if an indexer says it carries none, None if none could tell.
    With several indexers the first one that answers decides; if none answers, the wallet stays in safe mode."""
    if current_app.config["CHAIN_ADAPTERS"] == "fake":
        return current_app.config.setdefault("FAKE_INSCRIBED", {}).get(f"{txid}:{vout}")
    urls = indexers()
    if not urls:
        return None
    hit = _cache.get((txid, vout))
    if hit and hit[0] > time.time():
        return hit[1]
    val = None
    for url in urls:
        val = _ask(url, txid, vout)
        if val is not None:
            break
    if val is None:
        return None
    if len(_cache) > 20000:
        _cache.clear()
    _cache[(txid, vout)] = (time.time() + (3600 if val else 600), val)
    return val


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
