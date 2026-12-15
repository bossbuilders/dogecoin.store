"""Shared wallets (multisig treasuries): M-of-N P2SH addresses whose payments need several members to sign.

Non-custodial. The store keeps only public data so members can find each other's proposals and signatures: the
redeem script, the members' public keys, unsigned payments and partial signatures. Every signature is checked here
against the transaction before it is stored, and again in each member's ÐWallet before the payment is sent.
"""
import json
import secrets

from .db import execute, now, query
from .doginals import MarketError, _pub_point, ecdsa_verify, hash160, sighash_all
from .dogecrypto import b58check, verify_message
from . import wallet as W


class TreasuryError(Exception):
    pass


MAX_PER_PUB = 20
MAX_OPEN = 20


def _canon(obj):
    return json.dumps(obj, separators=(",", ":"), sort_keys=True)


def _addr_of_pub(pub_hex):
    return b58check(b"\x1e" + hash160(bytes.fromhex(pub_hex)))


def _auth(pub_hex, obj, ts, sig):
    """The member proves it's them by signing a DOGE-ACTION with the key behind `pub_hex`."""
    try:
        ts = int(ts)
    except (TypeError, ValueError):
        raise TreasuryError("Couldn't confirm it's you.")
    if abs(now() - ts) > 600 or not verify_message(_addr_of_pub(pub_hex), "DOGE-ACTION:v1\n" + _canon({**obj, "ts": ts}), str(sig or "")):
        raise TreasuryError("Couldn't confirm it's you.")


def read_redeem(redeem_hex):
    try:
        r = bytes.fromhex(redeem_hex)
    except (TypeError, ValueError):
        raise TreasuryError("That isn't a shared-wallet script.")
    if len(r) < 3 + 34 * 2 or len(r) > 520 or r[-1] != 0xAE:
        raise TreasuryError("That isn't a shared-wallet script.")
    m, n, pubs, o = r[0] - 0x50, r[-2] - 0x50, [], 1
    while o < len(r) - 2:
        ln = r[o]
        if ln != 33:
            raise TreasuryError("Shared wallets use compressed public keys.")
        pubs.append(r[o + 1:o + 1 + ln].hex())
        o += 1 + ln
    if o != len(r) - 2 or len(pubs) != n or not 1 <= m <= n or n < 2 or n > 15 or pubs != sorted(set(pubs)):
        raise TreasuryError("That isn't a shared-wallet script.")
    for p in pubs:
        try:
            _pub_point(bytes.fromhex(p))
        except MarketError:
            raise TreasuryError("One of the keys isn't valid.")
    return m, n, pubs


def address_of(redeem_hex):
    return b58check(b"\x16" + hash160(bytes.fromhex(redeem_hex)))


def create(body):
    redeem = str(body.get("redeem") or "").lower()
    m, n, pubs = read_redeem(redeem)
    pub = str(body.get("pub") or "").lower()
    if pub not in pubs:
        raise TreasuryError("Your key must be one of the shared wallet's keys.")
    _auth(pub, {"action": "treasury.create", "redeem": redeem}, body.get("ts"), body.get("sig"))
    if (query("SELECT COUNT(*) c FROM treasuries WHERE created_by=?", (pub,), one=True)["c"] or 0) >= MAX_PER_PUB:
        raise TreasuryError("That key has made too many shared wallets.")
    address = address_of(redeem)
    old = query("SELECT id FROM treasuries WHERE address=?", (address,), one=True)
    if old:
        return old["id"]
    names = body.get("names") if isinstance(body.get("names"), dict) else {}
    tid = secrets.token_urlsafe(9)
    execute("INSERT INTO treasuries(id, address, redeem_hex, m, n, name, created_by, created_at) VALUES (?,?,?,?,?,?,?,?)",
            (tid, address, redeem, m, n, str(body.get("name") or "Shared wallet").strip()[:60] or "Shared wallet", pub, now()))
    for p in pubs:
        execute("INSERT INTO treasury_members(treasury_id, pub, name) VALUES (?,?,?)", (tid, p, str(names.get(p) or "")[:40]))
    return tid


def get(tid):
    return query("SELECT * FROM treasuries WHERE id=?", (str(tid),), one=True)


def of_pubs(pubs):
    pubs = [p.lower() for p in pubs if isinstance(p, str) and len(p) == 66][:8]
    if not pubs:
        return []
    marks = ",".join("?" * len(pubs))
    return query(f"SELECT DISTINCT t.* FROM treasuries t JOIN treasury_members m ON m.treasury_id=t.id WHERE m.pub IN ({marks}) "
                 "ORDER BY t.created_at", tuple(pubs))


def by_address(address):
    return query("SELECT * FROM treasuries WHERE address=?", (address,), one=True)


def public(t):
    members = query("SELECT pub, name FROM treasury_members WHERE treasury_id=?", (t["id"],))
    props = query("SELECT * FROM treasury_proposals WHERE treasury_id=? ORDER BY id DESC LIMIT 30", (t["id"],))
    out = []
    for p in props:
        sigs = {s["pub"]: json.loads(s["sigs"]) for s in query("SELECT pub, sigs FROM treasury_sigs WHERE proposal_id=?", (p["id"],))}
        out.append({"id": p["id"], "unsigned": p["unsigned_hex"], "out_koinu": p["out_koinu"], "fee_koinu": p["fee_koinu"],
                    "pays": json.loads(p["pays"]), "memo": p["memo"], "created_by": p["created_by"], "status": p["status"],
                    "txid": p["txid"], "created_at": p["created_at"], "sigs": sigs})
    return {"id": t["id"], "name": t["name"], "address": t["address"], "redeem": t["redeem_hex"], "m": t["m"], "n": t["n"],
            "members": [dict(r) for r in members], "proposals": out}


def _parse_unsigned(t, unsigned_hex):
    try:
        raw = bytes.fromhex(unsigned_hex)
    except (TypeError, ValueError):
        raise TreasuryError("That isn't a transaction.")
    if not 60 <= len(raw) <= W.MAX_TX_BYTES:
        raise TreasuryError("That transaction is too large.")
    tx = W.parse_tx(raw)
    if any(i["script"] for i in tx["vin"]):
        raise TreasuryError("A proposal must be unsigned.")
    return tx


def propose(t, body):
    pub = str(body.get("pub") or "").lower()
    if not query("SELECT 1 FROM treasury_members WHERE treasury_id=? AND pub=?", (t["id"], pub), one=True):
        raise TreasuryError("Only members can propose payments.")
    unsigned = str(body.get("unsigned") or "").lower()
    _auth(pub, {"action": "treasury.propose", "treasury": t["address"], "unsigned": unsigned}, body.get("ts"), body.get("sig"))
    if (query("SELECT COUNT(*) c FROM treasury_proposals WHERE treasury_id=? AND status='open'", (t["id"],), one=True)["c"] or 0) >= MAX_OPEN:
        raise TreasuryError("Too many open proposals. Send or cancel some first.")
    tx = _parse_unsigned(t, unsigned)
    pays, out = [], 0
    for o in tx["vout"]:
        a = W.address_of_script(o["script"])
        if not a:
            raise TreasuryError("Shared wallets only pay to Dogecoin addresses.")
        if a != t["address"]:
            pays.append({"address": a, "koinu": o["value"]})
            out += o["value"]
    if not pays:
        raise TreasuryError("That payment doesn't pay anyone.")
    fee = int(body.get("fee_koinu") or 0)
    return execute("INSERT INTO treasury_proposals(treasury_id, unsigned_hex, out_koinu, fee_koinu, pays, memo, created_by, created_at) "
                  "VALUES (?,?,?,?,?,?,?,?)", (t["id"], unsigned, out, max(0, fee), json.dumps(pays), str(body.get("memo") or "")[:140], pub, now())).lastrowid


def proposal(t, pid):
    return query("SELECT * FROM treasury_proposals WHERE id=? AND treasury_id=?", (int(pid), t["id"]), one=True)


def add_sigs(t, p, body):
    """A member's signature for every input. Checked against the redeem script; a valid signature proves membership."""
    if p["status"] != "open":
        raise TreasuryError("That proposal is closed.")
    pub = str(body.get("pub") or "").lower()
    _, _, pubs = read_redeem(t["redeem_hex"])
    if pub not in pubs:
        raise TreasuryError("That key isn't a member.")
    sigs = body.get("sigs")
    tx = W.parse_tx(bytes.fromhex(p["unsigned_hex"]))
    if not isinstance(sigs, list) or len(sigs) != len(tx["vin"]):
        raise TreasuryError("One signature per coin is needed.")
    redeem = bytes.fromhex(t["redeem_hex"])
    for i, s in enumerate(sigs):
        try:
            b = bytes.fromhex(str(s))
            ok = b[-1] == 1 and ecdsa_verify(bytes.fromhex(pub), sighash_all(tx, i, redeem), b[:-1])
        except (ValueError, IndexError, MarketError):
            ok = False
        if not ok:
            raise TreasuryError("A signature doesn't match this payment.")
    execute("INSERT OR REPLACE INTO treasury_sigs(proposal_id, pub, sigs, created_at) VALUES (?,?,?,?)",
            (p["id"], pub, json.dumps([str(s).lower() for s in sigs]), now()))


def cancel(t, p, body):
    pub = str(body.get("pub") or "").lower()
    if not query("SELECT 1 FROM treasury_members WHERE treasury_id=? AND pub=?", (t["id"], pub), one=True):
        raise TreasuryError("Only members can cancel.")
    _auth(pub, {"action": "treasury.cancel", "treasury": t["address"], "proposal": p["id"]}, body.get("ts"), body.get("sig"))
    if p["status"] == "open":
        execute("UPDATE treasury_proposals SET status='cancelled' WHERE id=?", (p["id"],))


def check_final(t, p, signed_hex):
    """The finished transaction must be exactly the proposal, with M signatures in each input."""
    try:
        raw = bytes.fromhex(signed_hex)
    except (TypeError, ValueError):
        raise TreasuryError("That isn't a transaction.")
    tx = W.parse_tx(raw)
    bare = W.parse_tx(bytes.fromhex(p["unsigned_hex"]))
    from .doginals import serialize
    if serialize({**tx, "vin": [{**i, "script": b""} for i in tx["vin"]]}) != serialize(bare):
        raise TreasuryError("That isn't the proposed payment.")
    if p["status"] != "open":
        raise TreasuryError("That proposal is closed.")
    return raw


def mark_sent(p, txid):
    execute("UPDATE treasury_proposals SET status='sent', txid=? WHERE id=?", (txid, p["id"]))
    # Other open proposals spending the same coins can no longer go through.
