"""Trade rooms: two people swap Doginals and/or DOGE in ONE transaction that both sign in ÐWallet.

The store only relays: who's in the room, what each side offers, each side's "agree", and the transaction signed by
whoever signs first. Each wallet rebuilds the transaction from the two offers itself and checks it before signing,
so neither side (nor the store) can slip anything in. Nothing moves until both have signed and it's sent.
"""
import hashlib
import json
import secrets

from . import chain, walletchain
from .db import execute, now, query
from .doge import is_p2pkh
from .dogecrypto import verify_message
from .wallet import parse_tx

MAX_ITEMS = 10


class TradeError(Exception):
    pass


def _msg(obj):
    return "DOGE-ACTION:v1\n" + json.dumps(obj, separators=(",", ":"), sort_keys=True)


def _auth(address, obj, ts, sig):
    if abs(now() - int(ts)) > 600 or not verify_message(address, _msg({**obj, "ts": int(ts)}), str(sig or "")):
        raise TradeError("Couldn't confirm it's you.")


def offer_hash(offer):
    return hashlib.sha256(json.dumps(offer or {}, separators=(",", ":"), sort_keys=True).encode()).hexdigest()


def _row(pid):
    r = query("SELECT * FROM trade_rooms WHERE public_id=?", (pid,), one=True)
    if not r:
        raise TradeError("That trade room doesn't exist.")
    return r


def _side(r, address):
    if address == r["a_address"]:
        return "a"
    if address == r["b_address"]:
        return "b"
    raise TradeError("You're not in this trade.")


def public(r):
    a = json.loads(r["a_offer"]) if r["a_offer"] else None
    b = json.loads(r["b_offer"]) if r["b_offer"] else None
    return {"id": r["public_id"], "a": r["a_address"], "b": r["b_address"], "a_offer": a, "b_offer": b,
            "a_hash": offer_hash(a) if a else None, "b_hash": offer_hash(b) if b else None,
            "a_locked": bool(r["a_locked"]), "b_locked": bool(r["b_locked"]), "tx_hex": r["tx_hex"],
            "status": r["status"], "txid": r["txid"], "updated_at": r["updated_at"]}


def create(a, b, ts, sig):
    if not (is_p2pkh(a) and is_p2pkh(b)) or a == b:
        raise TradeError("Enter the other person's ÐWallet address.")
    _auth(a, {"action": "trade.open", "with": b}, ts, sig)
    pid = secrets.token_urlsafe(9)
    execute("INSERT INTO trade_rooms(public_id, a_address, b_address, created_at, updated_at) VALUES (?,?,?,?,?)", (pid, a, b, now(), now()))
    return pid


def _coins(o):
    return o["doginals"] + o["funding"]


def _clean(o):
    if not isinstance(o, dict):
        raise TradeError("Bad offer.")
    items = o.get("doginals") or []
    funding = o.get("funding") or []
    if not isinstance(items, list) or not isinstance(funding, list) or len(items) > MAX_ITEMS or not 1 <= len(funding) <= 20:
        raise TradeError("An offer gives up to 10 Doginals and needs at least one DOGE coin for its share of the network fee.")
    for c in items + funding:
        if not (isinstance(c, dict) and isinstance(c.get("txid"), str) and len(c["txid"]) == 64 and isinstance(c.get("vout"), int)
                and isinstance(c.get("koinu"), int) and c["koinu"] > 0 and is_p2pkh(str(c.get("address") or ""))):
            raise TradeError("Bad coin in the offer.")
    for k in ("vault", "change"):
        if not is_p2pkh(str(o.get(k) or "")):
            raise TradeError("Bad address in the offer.")
    if not isinstance(o.get("doge_koinu", 0), int) or o.get("doge_koinu", 0) < 0:
        raise TradeError("Bad DOGE amount.")
    return {"doginals": [{k: it[k] for k in ("id", "txid", "vout", "koinu", "address", "content_type") if k in it} for it in items],
            "funding": [{k: c[k] for k in ("txid", "vout", "koinu", "address")} for c in funding],
            "doge_koinu": int(o.get("doge_koinu") or 0), "vault": o["vault"], "change": o["change"]}


def _check_coins(o, address):
    """An offer may only hold its owner's own coins, unspent, at their real value, with the Doginals really on them.
      * Someone else's coin in an offer would be signed by that person's wallet and paid to the offer's owner.
      * Doginals are delivered by position, so one wrong value shifts the next Doginal into the wrong hands.
      * If the indexer can't confirm a Doginal, nobody should agree to pay for it."""
    if any(c["address"] != address for c in o["funding"]) or any(c["address"] not in (address, o["vault"]) for c in o["doginals"]) or o["change"] != address:
        raise TradeError("An offer can only use your own coins.")
    refs = [(c["txid"], c["vout"]) for c in _coins(o)]
    if len(set(refs)) != len(refs):
        raise TradeError("The same coin is in the offer twice.")
    try:
        have = {(u["txid"], u["vout"], a): int(u["koinu"]) for a in {c["address"] for c in _coins(o)} for u in walletchain.utxos(a)}
    except chain.ChainError:
        raise TradeError("Couldn't check the coins on Dogecoin right now. Try again in a minute.")
    for c in _coins(o):
        if have.get((c["txid"], c["vout"], c["address"])) != c["koinu"]:
            raise TradeError("One of the coins was spent or isn't what the offer says. Refresh and set the offer again.")
    for it in o["doginals"]:
        ids = walletchain.output_ids(it["txid"], it["vout"])
        if ids is None:
            raise TradeError("Couldn't check that Doginal with the indexer right now, so it can't be traded yet. Try again later.")
        if it.get("id") not in ids:
            raise TradeError("One of those Doginals isn't on that coin.")
        if walletchain.known_dunes(it["txid"], it["vout"]):
            raise TradeError("One of those Doginals shares its coin with Dunes tokens. Send the Dunes away first.")
    for f in o["funding"]:
        on = walletchain.output_info(f["txid"], f["vout"])
        if on and on["dunes"]:
            raise TradeError("One of the DOGE coins in the offer holds Dunes tokens. Refresh and set the offer again.")


def set_offer(pid, address, offer, ts, sig):
    r = _row(pid)
    if r["status"] != "open":
        raise TradeError("This trade is finished.")
    side = _side(r, address)
    clean = _clean(offer)
    if clean["vault"] == r["b_address" if side == "a" else "a_address"]:
        raise TradeError("Bad address in the offer.")
    _auth(address, {"action": "trade.offer", "room": pid, "offer": offer_hash(clean)}, ts, sig)
    _check_coins(clean, address)
    execute(f"UPDATE trade_rooms SET {side}_offer=?, a_locked=0, b_locked=0, tx_hex=NULL, updated_at=? WHERE id=?",
            (json.dumps(clean, sort_keys=True), now(), r["id"]))


def lock(pid, address, a_hash, b_hash, ts, sig):
    r = _row(pid)
    side = _side(r, address)
    pub = public(r)
    if r["status"] != "open" or not pub["a_offer"] or not pub["b_offer"]:
        raise TradeError("Both sides need an offer first.")
    if a_hash != pub["a_hash"] or b_hash != pub["b_hash"]:
        raise TradeError("The offers changed. Look again before agreeing.")
    a, b = pub["a_offer"], pub["b_offer"]
    if {c["address"] for c in _coins(a)} & {c["address"] for c in _coins(b)} or a["vault"] == b["vault"]:
        raise TradeError("Both offers use the same address. Don't continue with this trade.")
    _auth(address, {"action": "trade.agree", "room": pid, "a": a_hash, "b": b_hash}, ts, sig)
    _check_coins(a, r["a_address"])                      # again: a coin may have moved since the offer was made
    _check_coins(b, r["b_address"])
    done = execute(f"UPDATE trade_rooms SET {side}_locked=1, updated_at=? WHERE id=? AND status='open' AND a_offer=? AND b_offer=?",
                   (now(), r["id"], r["a_offer"], r["b_offer"])).rowcount
    if done != 1:
        raise TradeError("The offers changed. Look again before agreeing.")


def coin_set(pub):
    return sorted(f"{c['txid']}:{c['vout']}" for side in ("a_offer", "b_offer") for c in (pub[side]["doginals"] + pub[side]["funding"]))


def post_signed(pid, address, tx_hex, ts, sig):
    r = _row(pid)
    _side(r, address)
    pub = public(r)
    if r["status"] != "open":
        raise TradeError("This trade is finished.")
    if not (pub["a_locked"] and pub["b_locked"]):
        raise TradeError("Both sides must agree first.")
    try:
        tx = parse_tx(bytes.fromhex(tx_hex))
    except Exception:
        raise TradeError("That isn't a transaction.")
    if sorted(f"{v['txid']}:{v['vout']}" for v in tx["vin"]) != coin_set(pub):
        raise TradeError("That transaction doesn't match the agreed offers.")
    _auth(address, {"action": "trade.sign", "room": pid, "tx": hashlib.sha256(bytes.fromhex(tx_hex)).hexdigest()}, ts, sig)
    execute("UPDATE trade_rooms SET tx_hex=?, updated_at=? WHERE id=?", (tx_hex, now(), r["id"]))


def close(pid, address, ts, sig):
    r = _row(pid)
    _side(r, address)
    _auth(address, {"action": "trade.close", "room": pid}, ts, sig)
    execute("UPDATE trade_rooms SET status='closed', updated_at=? WHERE id=? AND status='open'", (now(), r["id"]))


def match_completion(raw_hex):
    """If a transaction completes an agreed trade, return the room (to mark it done after sending)."""
    tx = parse_tx(bytes.fromhex(raw_hex))
    coins = sorted(f"{v['txid']}:{v['vout']}" for v in tx["vin"])
    for r in query("SELECT * FROM trade_rooms WHERE status='open' AND a_locked=1 AND b_locked=1"):
        if coin_set(public(r)) == coins:
            return r
    return None


def mark_done(r, txid):
    execute("UPDATE trade_rooms SET status='done', txid=?, updated_at=? WHERE id=?", (txid, now(), r["id"]))


def given_by(r, own):
    """What the wallet with these addresses gives away in this trade (for the wallet's send limits)."""
    pub = public(r)
    for side in ("a", "b"):
        o = pub[side + "_offer"] or {}
        if pub[side] in own or o.get("change") in own or o.get("vault") in own:
            return sum(c["koinu"] for c in o.get("doginals") or []) + int(o.get("doge_koinu") or 0)
    return None
