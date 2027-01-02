"""Platform fees on actions: nothing in DogeWorld building is free.

Flow (non-custodial): the store makes a fee request with a token. The user's ÐWallet pays the platform fee address
with an OP_RETURN "DSF:<token>". When ÐWallet sends that transaction through the store, the store reads it, checks it
pays at least the fee to the right address, and marks the request paid. The action then runs once; if it fails
(for example the plot changed hands), the paid fee stays usable for a retry of the same action.
"""
import json
import re
import secrets

from . import money, settings
from .db import get_db, now, query, transaction
from .doge import is_address

KINDS = {"city": "fee_city_doge", "build": "fee_build_doge", "place": "fee_place_doge", "inscribe": "fee_inscribe_doge"}
PREFIX = b"DSF:"
INSCRIBE_TIERS = ((30_000, "inscribe_30_doge"), (100_000, "inscribe_100_doge"), (250_000, "inscribe_250_doge"), (500_000, "inscribe_500_doge"))
INSCRIBE_COIN = 100_000            # the 0.001 DOGE coin that carries the new asset
INSCRIBE_NOTICE = "2026-12-30"     # the version of the warning in templates/wallet/_inscribe_notice.html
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


def inscribe_prices():
    """[[up to this many bytes, koinu], ...]: one price each, network cost included. Empty while no fee address is set."""
    if not address():
        return []
    out = []
    for most, key in INSCRIBE_TIERS:
        try:
            k = int(money.parse_doge(str(settings.get(key) or "0")))
        except ValueError:
            k = int(money.parse_doge(settings.DEFAULTS[key][1]))
        out.append([most, k])
    return out


def inscribe_least(content_type, data, chain_bytes):
    """The least an inscription must pay the platform fee address. The rest of the flat price is the network's cost, which the
    wallet knows exactly and we only nearly, so it gets some room. Parts of bigger files, and the manifest that lists them, pay per part."""
    if not address():
        return 0
    if is_social_record(content_type, data):
        return 0
    if is_part(content_type, data):
        return fee_koinu("inscribe")
    price = next((k for most, k in inscribe_prices() if len(data) <= most), 0)
    least = price - INSCRIBE_COIN - chain_bytes * 1100 - 3_000_000     # 0.01 DOGE per kB, a tenth more, and the small first and last steps
    return least if least >= 1_000_000 else 0


def is_part(content_type, data):
    if content_type == "application/octet-stream":
        return True
    j = _json(data) if content_type == "application/json" else None
    return bool(j) and j.get("p") == "dnode" and j.get("op") == "asset"


def is_token_transfer(content_type, data):
    j = _json(data) if content_type.startswith("text/plain") else None
    return bool(j) and j.get("p") == "drc-20" and j.get("op") == "transfer"


def is_social_record(content_type, data):
    """Who may bring a ÐSocial identity back, or which wallet it moved to (dsocial/spec/DSOCIAL-1.md). Only the network's own fee: people
    must be able to get their identity back. Nothing a person wrote is in it, so the inscription warning doesn't apply either."""
    j = _json(data) if content_type == "application/json" and len(data) <= 12_000 else None
    rec = j.get("rec") if j and j.keys() == {"p", "rec"} and j["p"] == "dsocial" else None
    return isinstance(rec, dict) and rec.keys() == SOCIAL.get(rec.get("action") if isinstance(rec.get("action"), str) else None) and all(
        _plain(v) for v in rec.values())


_ID = {"v", "action", "id", "ts", "seq", "prev"}
SOCIAL = {"social.id.recovery": _ID | {"by", "sig", "addresses", "need"}, "social.id.rotate": _ID | {"by", "sig", "to", "keep"}, "social.id.recover": _ID | {"sigs", "to", "keep"}}


def _plain(v, deep=2):
    if isinstance(v, str):
        return len(v) <= 90 and re.fullmatch(r"[A-Za-z0-9+/=_.-]*", v) is not None
    if isinstance(v, list):
        return deep > 0 and len(v) <= 16 and all(_plain(x, deep - 1) for x in v)
    if isinstance(v, dict):
        return deep > 0 and v.keys() in ({"dev", "last"}, {"by", "sig"}) and all(_plain(x, 0) for x in v.values())
    return v is None or type(v) is int


def _json(data):
    try:
        j = json.loads(data) if len(data) <= 200_000 else None
    except ValueError:
        return None
    return j if isinstance(j, dict) else None


def inscriptions(limit=50):
    return query("SELECT * FROM inscriptions ORDER BY created_at DESC, id LIMIT ?", (limit,))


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


def give_back(r):
    """The action failed, so the paid fee can be used for another try."""
    get_db().execute("UPDATE action_fees SET status='paid', used_at=NULL WHERE id=? AND status='used'", (r["id"],))


def use(r):
    con = get_db()
    with transaction(con):
        cur = con.execute("UPDATE action_fees SET status='used', used_at=? WHERE id=? AND status='paid'", (now(), r["id"]))
        if cur.rowcount != 1:
            raise FeeError("That fee was already used.")


def collected(limit=200):
    return query("SELECT f.*, u.wallet_address FROM action_fees f LEFT JOIN users u ON u.id=f.user_id "
                 "WHERE f.status IN ('paid','used') ORDER BY f.paid_at DESC LIMIT ?", (limit,))
