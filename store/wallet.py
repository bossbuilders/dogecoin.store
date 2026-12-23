"""Server-side checks for the Dogecoin.Store Wallet (non-custodial: the browser holds and uses the keys).

Before passing a signed transaction to the network the server reads it and checks the owner's limits:
a cap per payment and per address per day, counted on what goes to OTHER addresses (change back to the
wallet doesn't count). It can't make a transaction send more than the user signed; it can only refuse.
"""
import hashlib

from . import settings
from .db import execute, now, query
from .doge import is_address, is_p2pkh
from .dogecrypto import b58check

KOINU = 100_000_000
MAX_TX_BYTES = 100_000


class WalletError(Exception):
    pass


def parse_tx(raw):
    b, o = raw, 0

    def rd(n):
        nonlocal o
        s = b[o:o + n]
        if len(s) != n:
            raise WalletError("That transaction is cut short.")
        o += n
        return s

    def u32():
        return int.from_bytes(rd(4), "little")

    def vi():
        f = rd(1)[0]
        if f < 0xfd:
            return f
        return int.from_bytes(rd(2 if f == 0xfd else 4 if f == 0xfe else 8), "little")

    version = u32()
    vin = []
    for _ in range(vi()):
        txid = rd(32)[::-1].hex()
        vout = u32()
        script = rd(vi())
        vin.append({"txid": txid, "vout": vout, "script": script, "sequence": u32()})
    vout = []
    for _ in range(vi()):
        value = int.from_bytes(rd(8), "little")
        vout.append({"value": value, "script": rd(vi())})
    locktime = u32()
    if o != len(b):
        raise WalletError("That transaction has extra bytes.")
    if not vin or not vout:
        raise WalletError("That transaction has no inputs or no outputs.")
    return {"version": version, "vin": vin, "vout": vout, "locktime": locktime}


def address_of_script(s):
    if len(s) == 25 and s[:3] == b"\x76\xa9\x14" and s[23:] == b"\x88\xac":
        return b58check(b"\x1e" + s[3:23])
    if len(s) == 23 and s[:2] == b"\xa9\x14" and s[22:] == b"\x87":
        return b58check(b"\x16" + s[2:22])
    return None


def txid_of(raw):
    return hashlib.sha256(hashlib.sha256(raw).digest()).digest()[::-1].hex()


def limits():
    return {"max_send_koinu": max(0, settings.get("wallet_max_send_doge")) * KOINU,
            "daily_koinu": max(0, settings.get("wallet_daily_send_doge")) * KOINU}


def sent_today(address):
    r = query("SELECT COALESCE(SUM(out_koinu),0) s FROM wallet_sends WHERE from_address=? AND created_at>?",
              (address, now() - 86400), one=True)
    return r["s"]


def check(raw_hex, own, counted=None):
    """Read a signed transaction and apply the limits. own: the wallet's own addresses (change goes there)."""
    try:
        raw = bytes.fromhex(raw_hex)
    except (ValueError, TypeError):
        raise WalletError("That isn't a transaction.")
    if not 60 <= len(raw) <= MAX_TX_BYTES:
        raise WalletError("That transaction is too large.")
    own = [a for a in (own or []) if isinstance(a, str) and is_address(a)][:4]
    if not own:
        raise WalletError("Missing the wallet's address.")
    tx = parse_tx(raw)
    if len(tx["vin"]) > 200:
        raise WalletError("Too many coins in one payment.")
    out = 0
    for o in tx["vout"]:
        if o["script"][:1] == b"\x6a":                     # OP_RETURN proof
            if o["value"]:
                raise WalletError("A proof output can't carry DOGE.")
            continue
        a = address_of_script(o["script"])
        if not a:
            raise WalletError("This wallet only pays to Dogecoin addresses.")
        if a not in own:
            out += o["value"]
    if counted is not None:                                # auctions and trades: only what this wallet itself gives
        out = counted
    lim = limits()
    if lim["max_send_koinu"] and out > lim["max_send_koinu"]:
        raise WalletError(f"Payments are limited to {lim['max_send_koinu'] // KOINU:,} DOGE each for now.")
    if lim["daily_koinu"] and sent_today(own[0]) + out > lim["daily_koinu"]:
        raise WalletError(f"This wallet can send up to {lim['daily_koinu'] // KOINU:,} DOGE per day for now.")
    return {"txid": txid_of(raw), "out_koinu": out, "tx": tx, "from": own[0]}


def record(txid, from_address, out_koinu):
    execute("INSERT INTO wallet_sends(txid, from_address, out_koinu, created_at) VALUES (?,?,?,?)",
            (txid, from_address, out_koinu, now()))
