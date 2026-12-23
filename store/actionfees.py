"""Platform fees on actions: nothing in DogeWorld building is free.

Flow (non-custodial): the store makes a fee request with a token. The user's ÐWallet pays the platform fee address
with an OP_RETURN "DSF:<token>". When ÐWallet sends that transaction through the store, the store reads it, checks it
pays at least the fee to the right address, and marks the request paid. The action then runs once; if it fails
(for example the plot changed hands), the paid fee stays usable for a retry of the same action.
"""
import json
import secrets

from . import money, settings
from .db import get_db, now, query, transaction
from .doge import is_address

KINDS = {"city": "fee_city_doge", "build": "fee_build_doge", "place": "fee_place_doge", "inscribe": "fee_inscribe_doge"}
PREFIX = b"DSF:"
TTL = 3600


class FeeError(Exception):
    pass


def address():
    for k in ("fee_address", "market_fee_address"):
        a = (settings.get(k) or "").strip()
        if a and is_address(a):
            return a
    return None


def fee_koinu(kind):
    try:
        v = money.parse_doge(str(settings.get(KINDS[kind]) or "0").strip() or "0")
    except Exception:
        v = 100_000_000
    return max(0, int(v))


def required(kind):
    """(koinu, address) when this action costs a fee, else None (fee 0 or no fee address set)."""
    k, a = fee_koinu(kind), address()
    return (k, a) if k > 0 and a else None


def create(user, kind, payload):
    req = required(kind)
    if not req:
        return None
    token = secrets.token_hex(8)
    get_db().execute("INSERT INTO action_fees(token, kind, user_id, payload, fee_koinu, address, created_at) VALUES (?,?,?,?,?,?,?)",
                     (token, kind, user["id"], json.dumps(payload, sort_keys=True), req[0], req[1], now()))
    return {"token": token, "to": req[1], "koinu": str(req[0]), "op_return": "DSF:" + token,
            "doge": money.doge_str(req[0])}


def observe(tx, txid):
    """Called with every transaction ÐWallet sends through the store. Marks matching fee requests paid."""
    tokens = []
    for o in tx["vout"]:
        s = o["script"]
        if s[:1] == b"\x6a" and len(s) >= 2:
            data = s[2:2 + s[1]] if s[1] < 0x4c else s[3:3 + s[2]] if s[1] == 0x4c else b""
            if data.startswith(PREFIX):
                tokens.append(data[len(PREFIX):].decode("ascii", "ignore"))
    if not tokens:
        return 0
    from .wallet import address_of_script
    paid = {}
    for o in tx["vout"]:
        a = address_of_script(o["script"])
        if a:
            paid[a] = paid.get(a, 0) + o["value"]
    n = 0
    for t in tokens:
        r = query("SELECT * FROM action_fees WHERE token=? AND status='pending'", (t,), one=True)
        if r and paid.get(r["address"], 0) >= r["fee_koinu"]:
            get_db().execute("UPDATE action_fees SET status='paid', txid=?, paid_at=? WHERE id=? AND status='pending'", (txid, now(), r["id"]))
            n += 1
    return n


def claim(user, kind, token):
    """The paid request's payload, if this user paid this kind of fee and hasn't used it yet."""
    r = query("SELECT * FROM action_fees WHERE token=? AND user_id=? AND kind=?", (str(token or ""), user["id"], kind), one=True)
    if not r:
        raise FeeError("That fee request isn't yours.")
    if r["status"] == "used":
        raise FeeError("That fee was already used.")
    if r["status"] != "paid":
        raise FeeError("The fee payment hasn't arrived yet. Approve it in ÐWallet, then try again.")
    return r, json.loads(r["payload"])


def use(r):
    con = get_db()
    with transaction(con):
        cur = con.execute("UPDATE action_fees SET status='used', used_at=? WHERE id=? AND status='paid'", (now(), r["id"]))
        if cur.rowcount != 1:
            raise FeeError("That fee was already used.")


def collected(limit=200):
    return query("SELECT f.*, u.wallet_address FROM action_fees f LEFT JOIN users u ON u.id=f.user_id "
                 "WHERE f.status IN ('paid','used') ORDER BY f.paid_at DESC LIMIT ?", (limit,))
