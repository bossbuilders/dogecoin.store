"""Doginals marketplace (non-custodial): fixed-price listings signed in ÐWallet.

A listing is the seller's signature over ONE input (their Doginal's coin) and ONE output (their price), made with
SIGHASH_SINGLE|ANYONECANPAY. Any buyer can complete it by adding their own coins and outputs; nobody can change
the price or where the money goes, and the Doginal never leaves the seller's wallet until someone pays.

Layout of a purchase (same as Ordinals marketplaces, so the Doginal lands on the buyer's side):
  inputs:  0 buyer's prep coin · 1 seller's Doginal (listing signature) · 2.. buyer's coins
  outputs: 0 buyer's vault (prep + Doginal value) · 1 seller's price · 2 marketplace fee · 3 buyer's new prep coin · 4 change
"""
import hashlib
import json
import secrets

from . import settings, walletchain
from .db import execute, now, query
from .doge import _b58decode, is_p2pkh
from .dogecrypto import G, N, P, _add, _mul, verify_message
from .wallet import address_of_script, parse_tx

ACTION = "market.doginal.list"
LISTING_DAYS = 30
SIGHASH_SINGLE_ACP = 0x83


class MarketError(Exception):
    pass


# ---------- crypto checks (verification only: no keys here) ----------
def _pub_point(pub):
    if len(pub) == 33 and pub[0] in (2, 3):
        x = int.from_bytes(pub[1:], "big")
        y = pow((x * x * x + 7) % P, (P + 1) // 4, P)
        if (y * y - (x * x * x + 7)) % P:
            raise MarketError("bad public key")
        if (y & 1) != (pub[0] & 1):
            y = P - y
        return (x, y)
    if len(pub) == 65 and pub[0] == 4:
        return (int.from_bytes(pub[1:33], "big"), int.from_bytes(pub[33:], "big"))
    raise MarketError("bad public key")


def _der(sig):
    if len(sig) < 8 or sig[0] != 0x30 or sig[1] != len(sig) - 2 or sig[2] != 2:
        raise MarketError("bad signature")
    lr = sig[3]
    r = int.from_bytes(sig[4:4 + lr], "big")
    if sig[4 + lr] != 2:
        raise MarketError("bad signature")
    ls = sig[5 + lr]
    s = int.from_bytes(sig[6 + lr:6 + lr + ls], "big")
    if 6 + lr + ls != len(sig):
        raise MarketError("bad signature")
    return r, s


def ecdsa_verify(pub, digest, der):
    r, s = _der(der)
    if not (0 < r < N and 0 < s < N):
        return False
    q = _pub_point(pub)
    e = int.from_bytes(digest, "big") % N
    w = pow(s, -1, N)
    pt = _add(_mul(e * w % N, G), _mul(r * w % N, q))
    return pt is not None and pt[0] % N == r


def _vi(n):
    return bytes([n]) if n < 0xfd else b"\xfd" + n.to_bytes(2, "little")


def _p2pkh(address):
    return b"\x76\xa9\x14" + _b58decode(address)[1:21] + b"\x88\xac"


def sighash_single_acp(txid, vout, prev_script, price_koinu, seller_address):
    """What the seller signs: their input (at index 1) and their payment output (at index 1); everything else is open."""
    out_script = _p2pkh(seller_address)
    raw = ((1).to_bytes(4, "little") + _vi(1) + bytes.fromhex(txid)[::-1] + vout.to_bytes(4, "little")
           + _vi(len(prev_script)) + prev_script + b"\xff\xff\xff\xff"
           + _vi(2) + (2**64 - 1).to_bytes(8, "little") + _vi(0)
           + int(price_koinu).to_bytes(8, "little") + _vi(len(out_script)) + out_script
           + (0).to_bytes(4, "little") + SIGHASH_SINGLE_ACP.to_bytes(4, "little"))
    return hashlib.sha256(hashlib.sha256(raw).digest()).digest()


def _split_script_sig(hexs):
    b = bytes.fromhex(hexs)
    n = b[0]
    sig, rest = b[1:1 + n], b[1 + n:]
    m = rest[0]
    pub = rest[1:1 + m]
    if len(rest) != 1 + m or not sig or sig[-1] != SIGHASH_SINGLE_ACP:
        raise MarketError("The listing signature isn't a sale signature.")
    return sig[:-1], pub


def hash160(b):
    from .dogecrypto import ripemd160
    return ripemd160(hashlib.sha256(b).digest())


# ---------- settings ----------
def fee_bps():
    return max(0, min(2000, settings.get("market_fee_bps")))


def fee_address():
    a = (settings.get("market_fee_address") or "").strip()
    return a if is_p2pkh(a) else None


def fee_for(price_koinu):
    if not fee_address() or not fee_bps():
        return 0
    return max(1_000_000, price_koinu * fee_bps() // 10000)       # at least 0.01 DOGE so the output isn't dust


def listing_message(inscription_id, outpoint, price_koinu, seller, ts):
    body = json.dumps({"action": ACTION, "inscription": inscription_id, "outpoint": outpoint, "price_koinu": int(price_koinu),
                       "seller": seller, "ts": int(ts)}, separators=(",", ":"), sort_keys=True)
    return "DOGE-ACTION:v1\n" + body


# ---------- listings ----------
def create_listing(body):
    iid = str(body.get("inscription") or "")
    outpoint = str(body.get("outpoint") or "")
    seller = str(body.get("seller") or "")
    try:
        price = int(body.get("price_koinu"))
        ts = int(body.get("ts"))
    except (TypeError, ValueError):
        raise MarketError("Missing price.")
    if not is_p2pkh(seller):
        raise MarketError("Bad seller address.")
    if not (1_000_000 <= price <= 10_000_000 * 100_000_000):
        raise MarketError("Prices go from 0.01 DOGE to 10,000,000 DOGE.")
    if abs(now() - ts) > 600:
        raise MarketError("That listing is too old. Try again.")
    try:
        txid, vout = outpoint.split(":")
        vout = int(vout)
        bytes.fromhex(txid)
        assert len(txid) == 64
    except (ValueError, AssertionError):
        raise MarketError("Bad coin reference.")
    if not verify_message(seller, listing_message(iid, outpoint, price, seller, ts), str(body.get("message_sig") or "")):
        raise MarketError("The listing isn't signed by that address.")
    st = walletchain.output_state(txid, vout)
    if st is None:
        raise MarketError("The Doginals indexer isn't answering, so listings are paused. Try again later.")
    if st["spent"] or iid not in st["inscriptions"]:
        raise MarketError("That Doginal isn't on that coin any more.")
    if st["address"] and st["address"] != seller:
        raise MarketError("That Doginal belongs to another address.")
    meta = walletchain.inscription(iid) or {}
    try:
        value = int(body.get("value_koinu") or meta.get("value") or 0)
    except (TypeError, ValueError):
        value = 0
    if value <= 0:
        raise MarketError("Couldn't read the Doginal's coin value.")
    try:
        der, pub = _split_script_sig(str(body.get("script_sig") or ""))
    except (ValueError, IndexError):
        raise MarketError("Bad listing signature.")
    if hash160(pub) != _b58decode(seller)[1:21]:
        raise MarketError("The sale signature is from another key.")
    h = sighash_single_acp(txid, vout, _p2pkh(seller), price, seller)
    if not ecdsa_verify(pub, h, der):
        raise MarketError("The sale signature doesn't check out.")
    execute("UPDATE doginal_listings SET status='replaced' WHERE outpoint=? AND status='active'", (outpoint,))
    pid = secrets.token_urlsafe(9)
    execute("INSERT INTO doginal_listings(public_id, inscription_id, outpoint, seller_address, price_koinu, value_koinu, "
            "content_type, script_sig, status, created_at, expires_at) VALUES (?,?,?,?,?,?,?,?, 'active', ?, ?)",
            (pid, iid, outpoint, seller, price, value, str(meta.get("content_type") or "")[:80], body["script_sig"],
             now(), now() + LISTING_DAYS * 86400))
    return pid


def public(row):
    return {"id": row["public_id"], "inscription": row["inscription_id"], "outpoint": row["outpoint"], "seller": row["seller_address"],
            "price_koinu": row["price_koinu"], "value_koinu": row["value_koinu"], "content_type": row["content_type"],
            "script_sig": row["script_sig"], "status": row["status"], "fee_koinu": fee_for(row["price_koinu"]),
            "fee_address": fee_address(), "created_at": row["created_at"], "expires_at": row["expires_at"], "txid": row["sold_txid"]}


def get(pid):
    r = query("SELECT * FROM doginal_listings WHERE public_id=?", (pid,), one=True)
    return public(r) if r else None


def active(limit=60):
    rows = query("SELECT * FROM doginal_listings WHERE status='active' AND expires_at>? ORDER BY created_at DESC LIMIT ?", (now(), limit))
    return [public(r) for r in rows]


def refresh(pid):
    """Close a listing whose coin has moved (sold elsewhere, or the seller moved it)."""
    r = query("SELECT * FROM doginal_listings WHERE public_id=?", (pid,), one=True)
    if not r or r["status"] != "active":
        return
    txid, vout = r["outpoint"].split(":")
    st = walletchain.output_state(txid, int(vout))
    if st and (st["spent"] or r["inscription_id"] not in st["inscriptions"]):
        execute("UPDATE doginal_listings SET status='gone', updated_at=? WHERE id=?", (now(), r["id"]))


def hide(pid, seller, ts, sig):
    r = query("SELECT * FROM doginal_listings WHERE public_id=?", (pid,), one=True)
    if not r or r["seller_address"] != seller:
        raise MarketError("Not your listing.")
    msg = "DOGE-ACTION:v1\n" + json.dumps({"action": "market.doginal.hide", "listing": pid, "ts": int(ts)}, separators=(",", ":"), sort_keys=True)
    if abs(now() - int(ts)) > 600 or not verify_message(seller, msg, sig):
        raise MarketError("Couldn't confirm it's you.")
    execute("UPDATE doginal_listings SET status='hidden', updated_at=? WHERE id=?", (now(), r["id"]))


def check_purchase(raw_hex):
    """If a transaction buys a listing, make sure it pays the seller and the marketplace fee. Returns the listing row or None."""
    tx = parse_tx(bytes.fromhex(raw_hex))
    for i, vin in enumerate(tx["vin"]):
        r = query("SELECT * FROM doginal_listings WHERE outpoint=? AND status='active'", (f"{vin['txid']}:{vin['vout']}",), one=True)
        if not r:
            continue
        if i != 1 or len(tx["vout"]) < 2:
            raise MarketError("That purchase isn't put together the right way.")
        o = tx["vout"][1]
        if address_of_script(o["script"]) != r["seller_address"] or o["value"] != r["price_koinu"]:
            raise MarketError("That purchase doesn't pay the seller their price.")
        fee, addr = fee_for(r["price_koinu"]), fee_address()
        if fee and not any(address_of_script(x["script"]) == addr and x["value"] >= fee for x in tx["vout"][2:]):
            raise MarketError("That purchase is missing the marketplace fee.")
        if tx["vout"][0]["value"] < r["value_koinu"]:
            raise MarketError("That purchase wouldn't deliver the Doginal.")
        return r
    return None


def mark_sold(row, txid):
    execute("UPDATE doginal_listings SET status='sold', sold_txid=?, updated_at=? WHERE id=?", (txid, now(), row["id"]))
