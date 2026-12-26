"""DRC-20 and Dunes for ÐWallet: what an address holds, and how sure we are.

Balances come only from an indexer that follows tokens (ÐAWG). The rule throughout: when nobody can say for certain, the
answer is "don't know", never zero.
"""
import re
import time

from flask import current_app

from . import settings, walletchain

PAGE, MOST = 200, 5                       # rows a page, pages at most
READY_LAG = 2                             # blocks an indexer may be behind and still count as up to date
_status = {"at": 0, "value": None}
_int = re.compile(r"\d{1,39}")


def enabled():
    return bool(settings.get("tokens_enabled"))


def _rows(path, name, keep):
    """Every row of a list, checked, or None if it can't be relied on. Returns (rows, block count, more left)."""
    rows, cur, block = [], "", None
    for _ in range(MOST):
        d = walletchain.agreed(f"{path}?limit={PAGE}" + (f"&cursor={cur}" if cur else ""),
                               lambda d: (d.get("block_count"), d.get(name)) if isinstance(d.get(name), list) and isinstance(d.get("block_count"), int) else None)
        if d is None or block not in (None, d["block_count"]):      # a new block arrived between pages: ask again later
            return None
        block = d["block_count"]
        for r in d[name]:
            r = keep(r) if isinstance(r, dict) else None
            if r is None:
                return None
            rows.append(r)
        cur = d.get("next_cursor") or ""
        if not cur:
            return rows, block, False
        if not re.fullmatch(r"[0-9a-f]{1,240}", cur):
            return None
    return rows, block, True


def _n(v):
    return int(v) if isinstance(v, str) and _int.fullmatch(v) else None


def _balance(r):
    t, d, total, wait = r.get("ticker"), r.get("decimals"), _n(r.get("overall_atomic")), _n(r.get("transferable_atomic"))
    if not isinstance(t, str) or not 1 <= len(t) <= 16 or not isinstance(d, int) or not 0 <= d <= 18 or total is None or wait is None or wait > total:
        return None
    return {"ticker": t, "decimals": d, "total": str(total), "waiting": str(wait), "available": str(total - wait)}


def _transfer(r):
    m = re.fullmatch(r"([0-9a-f]{64}):(\d{1,5})", str(r.get("output")))
    if not m or not re.fullmatch(r"[0-9a-f]{64}i0", str(r.get("transfer_inscription_id"))) or not isinstance(r.get("ticker"), str) or _n(r.get("amount_atomic")) is None:
        return None
    return {"ticker": r["ticker"], "amount": r["amount_atomic"], "id": r["transfer_inscription_id"], "txid": m[1], "vout": int(m[2])}


def _dune_coin(r):
    m = re.fullmatch(r"([0-9a-f]{64}):(\d{1,5})", str(r.get("output")))
    held = []
    for x in r.get("dunes") if m and isinstance(r.get("dunes"), list) else []:
        if not isinstance(x, dict) or not isinstance(x.get("dune"), str) or not re.fullmatch(r"\d{1,10}:\d{1,5}", str(x.get("dune_id"))) or _n(x.get("amount_atomic")) is None or \
                not isinstance(x.get("divisibility"), int) or not 0 <= x["divisibility"] <= 38:
            return None
        held.append({"dune": x["dune"][:80], "id": x["dune_id"], "amount": x["amount_atomic"], "decimals": x["divisibility"]})
    return {"txid": m[1], "vout": int(m[2]), "dunes": held} if held else None


def of(address):
    """{block, drc20, transfers, dune_coins, more} for one address, or None when we can't be sure."""
    c = current_app.config
    if walletchain._faked():
        return c.setdefault("FAKE_TOKENS", {}).get(address)
    out, blocks, more = {}, set(), False
    for key, path, name, keep in (("drc20", "drc20/addresses", "balances", _balance), ("transfers", "drc20/transfers", "transfers", _transfer), ("dune_coins", "dunes/addresses", "coins", _dune_coin)):
        got = _rows(f"/api/v1/{path}/{address}", name, keep)
        if got is None:
            return None
        out[key], block, m = got
        blocks.add(block)
        more |= m
    # All three have to be from the same moment, or a token on the move could be counted twice or not at all.
    return {**out, "block": blocks.pop() - 1, "more": more} if len(blocks) == 1 else None


def status():
    """measure(), unless two indexers contradicted each other in the last ten minutes."""
    from . import network
    out = _measure()
    d = network._state("disagree") if walletchain.two_must_agree() else None
    return {**out, "state": "disagree", "both": False} if d and time.time() - d["updated_at"] < 600 else out


def _measure():
    """How far the indexers are, for the line in ÐWallet: {state: ready|behind|off|disagree, block, behind, indexers, both}."""
    if _status["value"] and time.time() - _status["at"] < 15 and not current_app.testing:
        return _status["value"]
    from . import network
    if walletchain._faked():
        return current_app.config.get("FAKE_INDEXER_STATUS") or {"state": "off", "block": None, "behind": None, "indexers": 0, "both": False}
    network.refresh_tip()
    tip, seen = network.chain_tip(), []       # `tip` is read from a separate source, so an indexer can't vouch for itself
    for url in walletchain.indexers():
        d = walletchain.ask_one(url, "/status")
        if isinstance(d, dict) and isinstance(d.get("height"), int) and not isinstance(d["height"], bool):
            seen.append((d["height"], max(tip or 0, d["core_height"] if isinstance(d.get("core_height"), int) else 0)))
        else:
            n = walletchain.ask_one(url, "/block-count")
            if isinstance(n, int) and tip:
                seen.append((n - 1, tip))
    if network.enabled():
        for r in network.nodes():
            if network.online(r) and r["trusted"] and r["indexer"] and network.kind_allowed(r) and r["index_height"] is not None:
                seen.append((r["index_height"], max(tip or 0, r["height"] or 0)))
    if not seen:
        out = {"state": "off", "block": None, "behind": None, "indexers": 0, "both": False}
    else:
        lags = sorted(max(0, t - h) for h, t in seen)
        need = 2 if walletchain.two_must_agree() else 1
        lag = lags[need - 1] if len(lags) >= need else None
        state = "off" if lag is None else "ready" if lag <= READY_LAG else "behind"
        out = {"state": state, "block": max(h for h, _ in seen), "behind": lag, "indexers": len(seen), "both": need == 2 and state == "ready"}
    _status.update(at=time.time(), value=out)
    return out
