"""Makes pretend payments on the pretend chain, with real transaction bytes, so who paid can be read from them."""
from shared_signer import Key
from store.doge import _b58decode
from store.doginals import serialize
from store.wallet import txid_of

HOUSE = Key("house")                                      # an administrator's wallet: pays for the store's own products


def script_for(address):
    h = _b58decode(address)[1:21]
    return b"\xa9\x14" + h + b"\x87" if address[0] in "9A" else b"\x76\xa9\x14" + h + b"\x88\xac"


def push(*items):
    return b"".join((b"\x4c" if len(i) > 75 else b"") + bytes([len(i)]) + i for i in items)


def signed_by(key):
    return push(b"\x30" + bytes(70), bytes.fromhex(key.pub))


def paid(app, payers, to, memo="", conf=9, seen_at=0):
    """payers: keys, or ready-made input scripts. Returns the transaction id."""
    with app.app_context():
        from store.db import execute
        execute("INSERT OR IGNORE INTO users(wallet_address, role, created_at) VALUES (?, 'admin', 1)", (HOUSE.address,))
    vin = [{"txid": (memo.encode().hex() + f"{n:02x}").rjust(64, "0"), "vout": 0, "sequence": 0xFFFFFFFF,
            "script": p if isinstance(p, bytes) else signed_by(p)} for n, p in enumerate(payers)]
    raw = serialize({"version": 1, "locktime": 0, "vin": vin, "vout": [{"value": v, "script": script_for(a)} for a, v in to.items()]})
    txid = txid_of(raw)
    app.config.setdefault("FAKE_RAW_TXS", {})[txid] = raw.hex()
    for n, (a, v) in enumerate(to.items()):
        app.config["FAKE_CHAIN"].setdefault(a, []).append(dict(txid=txid, vout=n, value_koinu=v, confirmations=conf, seen_at=seen_at))
    return txid
