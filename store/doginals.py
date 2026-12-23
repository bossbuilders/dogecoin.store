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
import re
import secrets

from . import chain, settings, walletchain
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
    if 6 + lr > len(sig):
        raise MarketError("bad signature")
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


# ---------- listings ----------
def _coin(outpoint):
    try:
        txid, vout = outpoint.split(":")
    except ValueError:
        raise MarketError("Bad coin reference.")
    # one way to write each coin: later checks look it up by this exact text
    if not re.fullmatch(r"[0-9a-f]{64}", txid) or not re.fullmatch(r"0|[1-9]\d{0,8}", vout):
        raise MarketError("Bad coin reference.")
    return txid, int(vout)


def _coin_value(st, iid, outpoint):
    """The coin's real value in koinu, from the indexer; None if it doesn't say. Never the seller's word: a purchase is
    laid out by this number, and a wrong one can send the Doginal to the seller's own output."""
    if st.get("value"):
        return st["value"]
    meta = walletchain.inscription(iid) or {}
    v = meta.get("value")
    return v if isinstance(v, int) and v > 0 and meta.get("output") in (None, outpoint) else None


def _check_owner(iid, outpoint, seller):
    txid, vout = _coin(outpoint)
    st = walletchain.output_state(txid, vout)
    if st is None:
        raise MarketError("The Doginals indexer isn't answering, so listings are paused. Try again later.")
    if st["spent"] or iid not in st["inscriptions"]:
        raise MarketError("That Doginal isn't on that coin any more.")
    if st["address"] and st["address"] != seller:
        raise MarketError("That Doginal belongs to another address.")
    if walletchain.known_dunes(txid, vout):
        raise MarketError("That Doginal's coin also holds Dunes tokens, which would go to the buyer. Send the Dunes away first.")
    return txid, vout, _coin_value(st, iid, outpoint)


def _check_sale_sig(script_sig, txid, vout, seller, price):
    try:
        der, pub = _split_script_sig(str(script_sig or ""))
    except (ValueError, IndexError):
        raise MarketError("Bad listing signature.")
    if hash160(pub) != _b58decode(seller)[1:21]:
        raise MarketError("The sale signature is from another key.")
    if not ecdsa_verify(pub, sighash_single_acp(txid, vout, _p2pkh(seller), price, seller), der):
        raise MarketError("The sale signature doesn't check out.")


def listing_message(inscription_id, outpoint, price_koinu, seller, ts, kind="fixed", extra=None):
    body = {"action": ACTION, "inscription": inscription_id, "outpoint": outpoint, "price_koinu": int(price_koinu),
            "seller": seller, "ts": int(ts)}
    if kind != "fixed":
        body["kind"] = kind
        body.update(extra or {})
    return "DOGE-ACTION:v1\n" + json.dumps(body, separators=(",", ":"), sort_keys=True)


def create_listing(body, drop=None):
    kind = str(body.get("kind") or "fixed")
    if kind not in ("fixed", "dutch", "english"):
        raise MarketError("Unknown sale type.")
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
    extra, steps, reserve, ends = {}, None, None, None
    if kind == "dutch":
        raw = body.get("steps")
        if not isinstance(raw, list) or not 2 <= len(raw) <= 48:
            raise MarketError("A falling-price sale has 2 to 48 price steps.")
        steps = []
        for st in raw:
            try:
                steps.append({"price_koinu": int(st["price_koinu"]), "starts_at": int(st["starts_at"]), "script_sig": str(st["script_sig"])})
            except (KeyError, TypeError, ValueError):
                raise MarketError("Bad price step.")
        if steps[0]["price_koinu"] != price or any(b["price_koinu"] >= a["price_koinu"] or b["starts_at"] <= a["starts_at"] for a, b in zip(steps, steps[1:])):
            raise MarketError("Steps must start at the price and go down over time.")
        if steps[-1]["price_koinu"] < 1_000_000 or steps[-1]["starts_at"] - steps[0]["starts_at"] > 14 * 86400:
            raise MarketError("A falling-price sale lasts up to 14 days and ends at 0.01 DOGE or more.")
        ends = steps[-1]["starts_at"] + 86400
        extra = {"steps": [[st["price_koinu"], st["starts_at"]] for st in steps]}
    elif kind == "english":
        try:
            ends = int(body.get("ends_at"))
        except (TypeError, ValueError):
            raise MarketError("Missing end time.")
        if not now() + 600 <= ends <= now() + 14 * 86400:
            raise MarketError("Auctions run from 10 minutes to 14 days.")
        reserve = price
        extra = {"ends_at": ends}
    if not verify_message(seller, listing_message(iid, outpoint, price, seller, ts, kind, extra), str(body.get("message_sig") or "")):
        raise MarketError("The listing isn't signed by that address.")
    txid, vout, value = _check_owner(iid, outpoint, seller)
    meta = walletchain.inscription(iid) or {}
    if not value:
        raise MarketError("Couldn't read the Doginal's coin value. Try again later.")
    if body.get("value_koinu") not in (None, value, str(value)):
        raise MarketError("That isn't the coin's real value. Refresh your wallet and try again.")
    if kind == "fixed":
        _check_sale_sig(body.get("script_sig"), txid, vout, seller, price)
        sig = body["script_sig"]
    elif kind == "dutch":
        for st in steps:
            _check_sale_sig(st["script_sig"], txid, vout, seller, st["price_koinu"])
        sig = ""                                    # step signatures are revealed one at a time, when each step starts
    else:
        sig = ""                                    # bidding: the seller signs the winning bid at the end
    if drop is not None:
        _check_drop_listing(drop, kind, price, ends, iid, outpoint)
    execute("UPDATE doginal_listings SET status='replaced' WHERE outpoint=? AND status='active'", (outpoint,))
    pid = secrets.token_urlsafe(9)
    execute("INSERT INTO doginal_listings(public_id, inscription_id, outpoint, seller_address, price_koinu, value_koinu, "
            "content_type, script_sig, status, created_at, expires_at, kind, steps, reserve_koinu, ends_at) "
            "VALUES (?,?,?,?,?,?,?,?, 'active', ?, ?, ?, ?, ?, ?)",
            (pid, iid, outpoint, seller, price, value, str(meta.get("content_type") or "")[:80], sig, now(),
             (ends or now() + LISTING_DAYS * 86400) + (7 * 86400 if kind == "english" else 0), kind,
             json.dumps(steps) if steps else None, reserve, ends))
    if drop is not None:
        execute("UPDATE doginal_listings SET drop_id=?, starts_at=? WHERE public_id=?", (drop["id"], drop["starts_at"], pid))
    return pid


def _check_drop_listing(drop, kind, price, ends, iid, outpoint):
    """A drop's listings must match its spec exactly, so buyers get what the drop page says."""
    item = query("SELECT * FROM drop_items WHERE drop_id=? AND inscription_id=?", (drop["id"], iid), one=True)
    if not item or item["outpoint"] != outpoint:
        raise MarketError("That Doginal isn't part of this drop.")
    if drop["status"] not in ("draft", "live"):
        raise MarketError("This drop is closed.")
    if kind != drop["kind"] or price != drop["price_koinu"]:
        raise MarketError("The listing doesn't match the drop's price or sale type.")
    if kind == "english" and ends != drop["starts_at"] + drop["duration_secs"]:
        raise MarketError("The auction end doesn't match the drop.")


def current_step(row, at=None):
    """Dutch auction: the step whose time has come (the lowest price so far)."""
    at = at or now()
    steps = json.loads(row["steps"] or "[]")
    live = [s for s in steps if s["starts_at"] <= at]
    nxt = [s for s in steps if s["starts_at"] > at]
    return (live[-1] if live else None), (nxt[0] if nxt else None)


def public(row):
    out = {"id": row["public_id"], "kind": row["kind"], "inscription": row["inscription_id"], "outpoint": row["outpoint"],
           "seller": row["seller_address"], "price_koinu": row["price_koinu"], "value_koinu": row["value_koinu"],
           "content_type": row["content_type"], "script_sig": row["script_sig"], "status": row["status"],
           "fee_koinu": fee_for(row["price_koinu"]), "fee_address": fee_address(), "fee_bps": fee_bps(), "created_at": row["created_at"],
           "expires_at": row["expires_at"], "ends_at": row["ends_at"], "txid": row["sold_txid"],
           "starts_at": row["starts_at"], "drop": _drop_slug(row["drop_id"])}
    if row["kind"] == "dutch":
        cur, nxt = current_step(row)
        out["price_koinu"] = cur["price_koinu"] if cur else row["price_koinu"]
        out["script_sig"] = cur["script_sig"] if cur else ""          # later (lower) prices stay sealed until their time
        out["fee_koinu"] = fee_for(out["price_koinu"])
        out["next"] = {"price_koinu": nxt["price_koinu"], "at": nxt["starts_at"]} if nxt else None
        out["floor_koinu"] = json.loads(row["steps"])[-1]["price_koinu"]
    if row["kind"] == "english":
        top = query("SELECT amount_koinu, bidder_address, created_at FROM doginal_bids WHERE listing_id=? AND status='active' "
                    "ORDER BY amount_koinu DESC LIMIT 1", (row["id"],), one=True)
        out["reserve_koinu"] = row["reserve_koinu"]
        out["top_bid_koinu"] = top["amount_koinu"] if top else None
        out["min_bid_koinu"] = next_min_bid(row, top["amount_koinu"] if top else None)
        out["bids"] = query("SELECT COUNT(*) n FROM doginal_bids WHERE listing_id=? AND status='active'", (row["id"],), one=True)["n"]
        out["ended"] = now() >= row["ends_at"]
    return out


def _drop_slug(drop_id):
    if not drop_id:
        return None
    r = query("SELECT slug FROM drops WHERE id=?", (drop_id,), one=True)
    return r["slug"] if r else None


def _not_started(r):
    if r["starts_at"] and now() < r["starts_at"]:
        raise MarketError("This drop hasn't started yet.")


def _per_wallet(r, tx):
    if not r["drop_id"]:
        return
    d = query("SELECT per_wallet FROM drops WHERE id=?", (r["drop_id"],), one=True)
    if not d or not d["per_wallet"]:
        return
    buyer = address_of_script(tx["vout"][0]["script"])
    n = query("SELECT COUNT(*) n FROM doginal_listings WHERE drop_id=? AND status='sold' AND buyer_address=?", (r["drop_id"], buyer), one=True)["n"]
    if n >= d["per_wallet"]:
        raise MarketError(f"This drop allows {d['per_wallet']} per wallet.")


def get(pid):
    r = query("SELECT * FROM doginal_listings WHERE public_id=?", (pid,), one=True)
    return public(r) if r else None


def active(limit=60):
    rows = query("SELECT * FROM doginal_listings WHERE status='active' AND expires_at>? ORDER BY created_at DESC LIMIT ?", (now(), limit))
    return [public(r) for r in rows]


def refresh(pid):
    """Close a listing whose coin has moved (sold elsewhere, or the seller moved it), or whose value was misstated."""
    r = query("SELECT * FROM doginal_listings WHERE public_id=?", (pid,), one=True)
    if not r or r["status"] != "active":
        return
    txid, vout = r["outpoint"].split(":")
    st = walletchain.output_state(txid, int(vout))
    if not st:
        return
    if st["spent"] or r["inscription_id"] not in st["inscriptions"]:
        # an indexer that is behind says "spent" too, so end the sale only if the coin is really gone from the seller
        try:
            if any(u["txid"] == txid and u["vout"] == int(vout) for u in walletchain.utxos(r["seller_address"])):
                return
        except chain.ChainError:
            return
        gone = True
    else:
        value = _coin_value(st, r["inscription_id"], r["outpoint"])
        gone = value is not None and value != r["value_koinu"]
    if gone:
        execute("UPDATE doginal_listings SET status='gone', updated_at=? WHERE id=?", (now(), r["id"]))


def hide(pid, seller, ts, sig):
    r = query("SELECT * FROM doginal_listings WHERE public_id=?", (pid,), one=True)
    if not r or r["seller_address"] != seller:
        raise MarketError("Not your listing.")
    msg = "DOGE-ACTION:v1\n" + json.dumps({"action": "market.doginal.hide", "listing": pid, "ts": int(ts)}, separators=(",", ":"), sort_keys=True)
    if abs(now() - int(ts)) > 600 or not verify_message(seller, msg, sig):
        raise MarketError("Couldn't confirm it's you.")
    execute("UPDATE doginal_listings SET status='hidden', updated_at=? WHERE id=?", (now(), r["id"]))


# ---------- transactions (read-only checks) ----------
def serialize(tx):
    out = tx["version"].to_bytes(4, "little") + _vi(len(tx["vin"]))
    for i in tx["vin"]:
        out += bytes.fromhex(i["txid"])[::-1] + i["vout"].to_bytes(4, "little") + _vi(len(i["script"])) + i["script"] + i["sequence"].to_bytes(4, "little")
    out += _vi(len(tx["vout"]))
    for o in tx["vout"]:
        out += (o["value"] % 2**64).to_bytes(8, "little") + _vi(len(o["script"])) + o["script"]
    return out + tx["locktime"].to_bytes(4, "little")


def sighash_all(tx, i, prev_script):
    vin = [{**x, "script": prev_script if k == i else b""} for k, x in enumerate(tx["vin"])]
    raw = serialize({**tx, "vin": vin}) + (1).to_bytes(4, "little")
    return hashlib.sha256(hashlib.sha256(raw).digest()).digest()


def p2pkh_signer(script_sig):
    """(der, hashtype, pubkey, address) of a standard P2PKH input signature, or None."""
    try:
        n = script_sig[0]
        sig = script_sig[1:1 + n]
        m = script_sig[1 + n]
        pub = script_sig[2 + n:2 + n + m]
        if len(script_sig) != 2 + n + m or not sig:
            return None
        from .dogecrypto import b58check
        return sig[:-1], sig[-1], pub, b58check(b"\x1e" + hash160(pub))
    except IndexError:
        return None


def _pays_seller_and_fee(tx, row, amount):
    o = tx["vout"][1]
    if address_of_script(o["script"]) != row["seller_address"] or o["value"] < amount:
        raise MarketError("That purchase doesn't pay the seller their price.")
    fee, addr = fee_for(amount), fee_address()
    if fee and not any(address_of_script(x["script"]) == addr and x["value"] >= fee for x in tx["vout"][2:]):
        raise MarketError("That purchase is missing the marketplace fee.")
    if tx["vout"][0]["value"] < row["value_koinu"]:
        raise MarketError("That purchase wouldn't deliver the Doginal.")


def _sale_sigs(r):
    if r["kind"] == "dutch":
        return {s["script_sig"] for s in json.loads(r["steps"] or "[]")}
    return {r["script_sig"]} if r["script_sig"] else set()


def check_purchase(raw_hex):
    """If a transaction spends a listed Doginal: either it's a fair purchase of that listing (returns (row, 'sold')),
    or the owner is moving it with their own signature, which ends the listing (returns (row, 'gone')). None otherwise.
    A sale that was cancelled, replaced or has expired can't be completed here with its old signature."""
    tx = parse_tx(bytes.fromhex(raw_hex))
    sold = gone = None
    for i, vin in enumerate(tx["vin"]):
        rows = query("SELECT * FROM doginal_listings WHERE outpoint=?", (f"{vin['txid']}:{vin['vout']}",))
        r = next((x for x in rows if x["status"] == "active"), None)
        script = vin["script"].hex()
        uses_listing = bool(r) and (i == 1 and _matching_bid(r, tx) is not None if r["kind"] == "english" else script in _sale_sigs(r))
        if uses_listing and r["expires_at"] <= now() or not uses_listing and any(
                script in _sale_sigs(x) or (x["kind"] == "english" and i == 1 and _matching_bid(x, tx, live=False) is not None) for x in rows):
            raise MarketError("That Doginal is no longer for sale on those terms. Refresh and look again.")
        if not r:
            continue
        if not uses_listing:
            sg = p2pkh_signer(vin["script"])
            if sg and sg[3] == r["seller_address"] and sg[1] == 1:
                gone = gone or r                      # the owner moving their own Doginal
                continue
            if r["kind"] == "english":
                raise MarketError("That isn't one of this auction's bids.")
            raise MarketError("That purchase isn't put together the right way.")
        if i != 1 or len(tx["vout"]) < 2:
            raise MarketError("That purchase isn't put together the right way.")
        if r["kind"] != "english":
            _not_started(r)
        _per_wallet(r, tx)
        if r["kind"] == "fixed":
            if tx["vout"][1]["value"] != r["price_koinu"]:
                raise MarketError("That purchase doesn't pay the seller their price.")
            _pays_seller_and_fee(tx, r, r["price_koinu"])
        elif r["kind"] == "dutch":
            cur, _ = current_step(r)
            if not cur or tx["vout"][1]["value"] != cur["price_koinu"]:
                raise MarketError("The price has changed. Refresh and try again.")
            _pays_seller_and_fee(tx, r, cur["price_koinu"])
        else:                                        # bidding: only the seller sending an accepted bid
            bid = _matching_bid(r, tx)
            if not bid:
                raise MarketError("That isn't one of this auction's bids.")
            _pays_seller_and_fee(tx, r, bid["amount_koinu"])
        sold = r
    return (sold, "sold") if sold else (gone, "gone") if gone else None


def end_moved(raw_hex):
    """After a transaction was sent: every other active listing whose coin it spent is over."""
    for vin in parse_tx(bytes.fromhex(raw_hex))["vin"]:
        execute("UPDATE doginal_listings SET status='gone', updated_at=? WHERE outpoint=? AND status='active'", (now(), f"{vin['txid']}:{vin['vout']}"))


# ---------- bidding auctions ----------
MIN_RAISE_BPS = 500                                 # each bid at least 5% above the last
SNIPE_WINDOW = 300                                  # a bid in the last 5 minutes extends the auction by 5 minutes


def next_min_bid(row, top):
    if not top:
        return row["reserve_koinu"] or row["price_koinu"]
    return top + max(1_000_000, top * MIN_RAISE_BPS // 10000)


def _strip_seller(tx):
    return serialize({**tx, "vin": [{**x, "script": b""} if k == 1 else x for k, x in enumerate(tx["vin"])]}).hex()


def _matching_bid(row, tx, live=True):
    """The live bid this transaction completes (live=False: a bid that was withdrawn, or any bid of an ended sale)."""
    if len(tx["vin"]) < 2:
        return None
    key = _strip_seller(tx)
    for b in query(f"SELECT * FROM doginal_bids WHERE listing_id=? AND {'' if live else 'NOT '}(status='active' AND {int(row['status'] == 'active')}) ORDER BY amount_koinu DESC", (row["id"],)):
        if b["tx_hex"] == key:
            return b
    return None


def place_bid(pid, raw_hex):
    row = query("SELECT * FROM doginal_listings WHERE public_id=? AND kind='english' AND status='active'", (pid,), one=True)
    if not row:
        raise MarketError("That auction isn't taking bids.")
    if now() >= row["ends_at"]:
        raise MarketError("This auction has ended.")
    _not_started(row)
    try:
        tx = parse_tx(bytes.fromhex(raw_hex))
    except Exception:
        raise MarketError("That isn't a bid.")
    if len(tx["vin"]) < 3 or len(tx["vout"]) < 3 or f"{tx['vin'][1]['txid']}:{tx['vin'][1]['vout']}" != row["outpoint"] or tx["vin"][1]["script"]:
        raise MarketError("That bid isn't put together the right way.")
    amount = tx["vout"][1]["value"]
    top = query("SELECT MAX(amount_koinu) m FROM doginal_bids WHERE listing_id=? AND status='active'", (row["id"],), one=True)["m"]
    if amount < next_min_bid(row, top):
        raise MarketError(f"Bids must be at least {next_min_bid(row, top) / 100_000_000:,.8f}".rstrip("0").rstrip(".") + " DOGE now.")
    _pays_seller_and_fee(tx, row, amount)
    bidder = None
    coins = {}
    for k, vin in enumerate(tx["vin"]):
        if k == 1:
            continue
        sg = p2pkh_signer(vin["script"])
        if not sg or sg[1] != 1:
            raise MarketError("Every coin in a bid must be signed by the bidder.")
        der, _, pub, addr = sg
        if bidder and addr != bidder:
            raise MarketError("A bid's coins must all come from one address.")
        bidder = addr
        try:
            ok = ecdsa_verify(pub, sighash_all(tx, k, _p2pkh(addr)), der)
        except MarketError:
            ok = False
        if not ok:
            raise MarketError("A bid signature doesn't check out.")
        coins[f"{vin['txid']}:{vin['vout']}"] = True
    if bidder == row["seller_address"]:
        raise MarketError("You can't bid on your own auction.")
    try:
        have = {f"{u['txid']}:{u['vout']}" for u in walletchain.utxos(bidder)}
    except Exception:
        raise MarketError("Couldn't check the bid's coins right now. Try again.")
    if not set(coins) <= have:
        raise MarketError("Some of the bid's coins are already spent.")
    bid_id = execute("INSERT INTO doginal_bids(listing_id, bidder_address, amount_koinu, tx_hex, created_at) VALUES (?,?,?,?,?)",
                     (row["id"], bidder, amount, _strip_seller(tx), now())).lastrowid
    if row["ends_at"] - now() < SNIPE_WINDOW:
        execute("UPDATE doginal_listings SET ends_at=?, expires_at=? WHERE id=?", (now() + SNIPE_WINDOW, now() + SNIPE_WINDOW + 7 * 86400, row["id"]))
    return amount, bid_id


def bids_for_seller(pid, seller, ts, sig):
    """The seller's view: every live bid, best first, with the transaction to sign."""
    row = query("SELECT * FROM doginal_listings WHERE public_id=? AND kind='english'", (pid,), one=True)
    if not row or row["seller_address"] != seller:
        raise MarketError("Not your auction.")
    msg = "DOGE-ACTION:v1\n" + json.dumps({"action": "market.auction.bids", "listing": pid, "ts": int(ts)}, separators=(",", ":"), sort_keys=True)
    if abs(now() - int(ts)) > 600 or not verify_message(seller, msg, sig):
        raise MarketError("Couldn't confirm it's you.")
    return [{"id": b["id"], "amount_koinu": b["amount_koinu"], "bidder": b["bidder_address"], "tx_hex": b["tx_hex"], "at": b["created_at"]}
            for b in query("SELECT * FROM doginal_bids WHERE listing_id=? AND status='active' ORDER BY amount_koinu DESC, created_at", (row["id"],))]


def withdraw_bid(bid_id, bidder, ts, sig):
    b = query("SELECT * FROM doginal_bids WHERE id=? AND status='active'", (bid_id,), one=True)
    msg = "DOGE-ACTION:v1\n" + json.dumps({"action": "market.bid.withdraw", "bid": int(bid_id), "ts": int(ts)}, separators=(",", ":"), sort_keys=True)
    if not b or b["bidder_address"] != bidder or abs(now() - int(ts)) > 600 or not verify_message(bidder, msg, sig):
        raise MarketError("Couldn't withdraw that bid.")
    execute("UPDATE doginal_bids SET status='withdrawn' WHERE id=?", (bid_id,))


def mark_gone(row):
    execute("UPDATE doginal_listings SET status='gone', updated_at=? WHERE id=?", (now(), row["id"]))


def mark_sold(row, txid, raw_hex=None):
    buyer = None
    if raw_hex:
        try:
            buyer = address_of_script(parse_tx(bytes.fromhex(raw_hex))["vout"][0]["script"])
        except Exception:
            buyer = None
    execute("UPDATE doginal_listings SET status='sold', sold_txid=?, updated_at=?, buyer_address=? WHERE id=?", (txid, now(), buyer, row["id"]))
    if row["kind"] == "english" and raw_hex:
        bid = _matching_bid(row, parse_tx(bytes.fromhex(raw_hex)))
        if bid:
            execute("UPDATE doginal_bids SET status='won' WHERE id=?", (bid["id"],))
