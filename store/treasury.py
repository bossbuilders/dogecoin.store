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
    """ÐWallet's canon(): sorted keys, no spaces, text as it is (JSON.stringify escaping), so names with accents or
    other non-English letters check out. Keys are sorted by UTF-16 code units, as JavaScript does."""
    if isinstance(obj, dict):
        return "{" + ",".join(json.dumps(k, ensure_ascii=False) + ":" + _canon(obj[k]) for k in sorted(obj, key=lambda k: k.encode("utf-16-be"))) + "}"
    if isinstance(obj, list):
        return "[" + ",".join(_canon(x) for x in obj) + "]"
    return json.dumps(obj, ensure_ascii=False)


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


MAX_KEYS, MAX_KEYS_WITH_RECOVERY = 15, 13
LOCKTIME_THRESHOLD = 500_000_000
PURPOSES = ("shared", "dao", "business", "executive", "escrow", "daily")


def _num(n):
    out = []
    while n:
        out.append(n & 0xFF)
        n >>= 8
    if out[-1] & 0x80:
        out.append(0)
    return bytes(out)


def _push(b):
    return bytes([len(b)]) + b


def build_redeem(m, pubs, recovery=None):
    """The one shared-wallet script ÐWallet and OG Wallet both make (docs/protocol/SHARED-WALLETS.md)."""
    pubs = sorted(set(p.lower() for p in pubs))
    multi = bytes([0x50 + m]) + b"".join(_push(bytes.fromhex(p)) for p in pubs) + bytes([0x50 + len(pubs), 0xAE])
    if not recovery:
        return multi
    rp, after = recovery
    return b"\x63" + multi + b"\x67" + _push(_num(after)) + b"\xb1\x75" + _push(bytes.fromhex(rp)) + b"\xac\x68"


def _check_pub(p):
    if len(p) != 66 or p[:2] not in ("02", "03"):
        raise TreasuryError("Shared wallets use compressed public keys.")
    try:
        _pub_point(bytes.fromhex(p))
    except (MarketError, ValueError):
        raise TreasuryError("One of the keys isn't valid.")


def read_shared(redeem_hex):
    """{m, n, pubs, recovery: (pub, after) | None, legacy} for any shared wallet ÐWallet or OG Wallet made.
    legacy = an older BossOS treasury whose keys weren't sorted; it is read and spent as it is."""
    try:
        r = bytes.fromhex(redeem_hex)
    except (TypeError, ValueError):
        raise TreasuryError("That isn't a shared-wallet script.")
    if not 37 <= len(r) <= 520:
        raise TreasuryError("That isn't a shared-wallet script.")
    recovery, start, end = None, 0, len(r)
    if r[0] == 0x63:
        k = 2
        while k < len(r) and r[k] == 33:
            k += 34
        if k + 2 >= len(r) or r[k + 1] != 0xAE or r[k + 2] != 0x67:
            raise TreasuryError("That isn't a shared-wallet script.")
        start, end = 1, k + 2
        o = end + 1
        nl = r[o]
        if not 1 <= nl <= 5:
            raise TreasuryError("That isn't a shared-wallet script.")
        after = int.from_bytes(r[o + 1:o + 1 + nl], "little")
        rp = r[o + 1 + nl + 3:o + 1 + nl + 36].hex()
        recovery = (rp, after)
    m, n, pubs, o = r[start] - 0x50, r[end - 2] - 0x50, [], start + 1
    while o < end - 2:
        ln = r[o]
        if ln != 33:
            raise TreasuryError("Shared wallets use compressed public keys.")
        pubs.append(r[o + 1:o + 1 + ln].hex())
        o += 1 + ln
    if o != end - 2 or r[end - 1] != 0xAE or len(pubs) != n or not 1 <= m <= n or len(set(pubs)) != n:
        raise TreasuryError("That isn't a shared-wallet script.")
    if n > (MAX_KEYS_WITH_RECOVERY if recovery else MAX_KEYS):
        raise TreasuryError("Too many people for one shared wallet.")
    for p in pubs + ([recovery[0]] if recovery else []):
        _check_pub(p)
    if recovery:
        if recovery[0] in pubs or not 1 <= recovery[1] <= 0xFFFFFFFF or build_redeem(m, pubs, recovery) != r:
            raise TreasuryError("That isn't a shared-wallet script.")
    return {"m": m, "n": n, "pubs": pubs, "recovery": recovery, "legacy": pubs != sorted(pubs)}


def read_redeem(redeem_hex):
    d = read_shared(redeem_hex)
    return d["m"], d["n"], d["pubs"]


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
    d = read_shared(redeem)
    purpose = body.get("purpose") if body.get("purpose") in PURPOSES else "shared"
    execute("INSERT INTO treasuries(id, address, redeem_hex, m, n, name, created_by, created_at, purpose, recovery_pub, recovery_after) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)", (tid, address, redeem, m, n, str(body.get("name") or "Shared wallet").strip()[:60] or "Shared wallet", pub, now(),
                                              purpose, d["recovery"][0] if d["recovery"] else None, d["recovery"][1] if d["recovery"] else None))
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


def _mine(body):
    """The key asking, once it has signed for it. A public key alone isn't enough: those can be read on the blockchain, and the
    ids listed here open a shared wallet's page (its members, notes and plans)."""
    pub = str(body.get("pub") or "").lower()
    if len(pub) != 66:
        raise TreasuryError("Couldn't confirm it's you.")
    try:
        _auth(pub, {"action": "treasury.list", "pub": pub}, body.get("ts"), body.get("sig"))
    except ValueError:
        raise TreasuryError("Couldn't confirm it's you.")
    return [pub]


def list_mine(body):
    return [{"id": t["id"], "name": t["name"], "address": t["address"], "m": t["m"], "n": t["n"],
             "purpose": t["purpose"], "moved": bool(t["moved_to"])} for t in of_pubs(_mine(body))]


def waiting_mine(body):
    return waiting(_mine(body))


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
                    "txid": p["txid"], "created_at": p["created_at"], "sigs": sigs, "kind": p["kind"],
                    "needs": signers_needed(t, p)})
    d = read_shared(t["redeem_hex"])
    nxt = successor(t)
    daily = query("SELECT * FROM treasuries WHERE daily_of=? AND moved_to IS NULL ORDER BY created_at DESC LIMIT 1", (t["id"],), one=True)
    return {"id": t["id"], "name": t["name"], "address": t["address"], "redeem": t["redeem_hex"], "m": t["m"], "n": t["n"],
            "purpose": t["purpose"], "edit_m": t["edit_m"] or t["m"], "legacy": d["legacy"],
            "recovery": {"pub": t["recovery_pub"], "after": t["recovery_after"]} if t["recovery_pub"] else None,
            "parent": t["parent_id"], "moved_to": t["moved_to"],
            "next": {"id": nxt["id"], "address": nxt["address"], "name": nxt["name"], "m": nxt["m"], "n": nxt["n"]} if nxt and not t["moved_to"] else None,
            "members": [dict(r) for r in members], "proposals": out, "plans": plans(t),
            "daily": {"id": daily["id"], "address": daily["address"], "limit_koinu": daily["daily_limit"], "name": daily["name"]} if daily else None,
            "vault": t["daily_of"], "daily_limit_koinu": t["daily_limit"]}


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
    kind = body.get("kind") if body.get("kind") in ("move", "recover") else "pay"
    backup = kind == "recover" and t["recovery_pub"] and pub == t["recovery_pub"]
    if not backup and not query("SELECT 1 FROM treasury_members WHERE treasury_id=? AND pub=?", (t["id"], pub), one=True):
        raise TreasuryError("Only members can propose payments." if kind != "recover" else "Only the backup key can use the backup.")
    unsigned = str(body.get("unsigned") or "").lower()
    claim = {"action": "treasury.propose", "treasury": t["address"], "unsigned": unsigned}
    if kind != "pay":
        claim["kind"] = kind
    _auth(pub, claim, body.get("ts"), body.get("sig"))
    if (query("SELECT COUNT(*) c FROM treasury_proposals WHERE treasury_id=? AND status='open'", (t["id"],), one=True)["c"] or 0) >= MAX_OPEN:
        raise TreasuryError("Too many open proposals. Send or cancel some first.")
    if t["moved_to"]:
        raise TreasuryError("This shared wallet has moved. Use its new form.")
    tx = _parse_unsigned(t, unsigned)
    if kind == "recover" and (tx["locktime"] < t["recovery_after"] or (t["recovery_after"] < LOCKTIME_THRESHOLD) != (tx["locktime"] < LOCKTIME_THRESHOLD)):
        raise TreasuryError("A backup-key payment must carry the unlock time.")
    if kind == "move":
        nxt = successor(t)
        if not nxt:
            raise TreasuryError("Finish the new form of the shared wallet first (everyone joins), then move.")
        if any(W.address_of_script(o["script"]) != nxt["address"] for o in tx["vout"]):
            raise TreasuryError("A move may only pay the shared wallet's new address.")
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
    plan_id, period = None, None
    if body.get("plan") is not None and kind == "pay":
        pl = query("SELECT * FROM treasury_plans WHERE id=? AND treasury_id=? AND active=1", (_int(body.get("plan"), "Plan"), t["id"]), one=True)
        if not pl:
            raise TreasuryError("That planned payment isn't active.")
        if pays != [{"address": pl["to_address"], "koinu": pl["koinu"]}]:
            raise TreasuryError("This payment isn't the planned one.")
        plan_id, period = pl["id"], period_of(now(), pl["every"])
        if query("SELECT 1 FROM treasury_proposals WHERE plan_id=? AND period=? AND status IN ('open','sent')", (plan_id, period), one=True):
            raise TreasuryError("This period's payment is already proposed.")
    return execute("INSERT INTO treasury_proposals(treasury_id, unsigned_hex, out_koinu, fee_koinu, pays, memo, created_by, created_at, kind, plan_id, period) "
                  "VALUES (?,?,?,?,?,?,?,?,?,?,?)", (t["id"], unsigned, out, max(0, fee), json.dumps(pays), str(body.get("memo") or "")[:140], pub, now(), kind,
                                                     plan_id, period)).lastrowid


def proposal(t, pid):
    return query("SELECT * FROM treasury_proposals WHERE id=? AND treasury_id=?", (int(pid), t["id"]), one=True)


def add_sigs(t, p, body):
    """A member's signature for every input. Checked against the redeem script; a valid signature proves membership."""
    if p["status"] != "open":
        raise TreasuryError("That proposal is closed.")
    pub = str(body.get("pub") or "").lower()
    d = read_shared(t["redeem_hex"])
    if pub not in d["pubs"] and not (d["recovery"] and pub == d["recovery"][0]):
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
    signed = query("SELECT pub FROM treasury_sigs WHERE proposal_id=?", (p["id"],))
    members = set(read_shared(t["redeem_hex"])["pubs"])
    if p["kind"] == "move" and len({r["pub"] for r in signed} & members) < signers_needed(t, p):
        raise TreasuryError(f"Changing this shared wallet needs {signers_needed(t, p)} members' signatures.")
    if p["kind"] == "recover" and t["recovery_pub"] not in {r["pub"] for r in signed}:
        raise TreasuryError("A backup-key payment needs the backup key's signature.")
    return raw


def mark_sent(p, txid):
    execute("UPDATE treasury_proposals SET status='sent', txid=? WHERE id=?", (txid, p["id"]))
    if p["kind"] == "move":
        t = get(p["treasury_id"])
        nxt = successor(t)
        if nxt:
            execute("UPDATE treasuries SET moved_to=? WHERE id=?", (nxt["id"], t["id"]))
            execute("UPDATE treasuries SET daily_of=? WHERE daily_of=?", (nxt["id"], t["id"]))     # the daily wallet follows its vault
    # Other open proposals spending the same coins can no longer go through.
    spent = {(i["txid"], i["vout"]) for i in W.parse_tx(bytes.fromhex(p["unsigned_hex"]))["vin"]}
    for o in query("SELECT id, unsigned_hex FROM treasury_proposals WHERE treasury_id=? AND status='open' AND id<>?", (p["treasury_id"], p["id"])):
        if spent & {(i["txid"], i["vout"]) for i in W.parse_tx(bytes.fromhex(o["unsigned_hex"]))["vin"]}:
            execute("UPDATE treasury_proposals SET status='spent' WHERE id=?", (o["id"],))


# ---------- invites: each person joins from their own wallet, proving the key is theirs ----------
INVITE_DAYS = 14


def _int(v, name):
    try:
        return int(v)
    except (TypeError, ValueError):
        raise TreasuryError(f"{name} must be a whole number.")


def invite(body):
    """A new shared wallet (or the new form of one, for an edit). The creator joins it at once.
    body: name, purpose, m, n, edit_m?, recovery?{pub, after}, parent? (an edit), pub, ts, sig."""
    pub = str(body.get("pub") or "").lower()
    _check_pub(pub)
    m, n = _int(body.get("m"), "Signatures needed"), _int(body.get("n"), "Number of people")
    rec = body.get("recovery") if isinstance(body.get("recovery"), dict) else None
    recovery = None
    if rec:
        rp, after = str(rec.get("pub") or "").lower(), _int(rec.get("after"), "Unlock time")
        _check_pub(rp)
        if not 1 <= after <= 0xFFFFFFFF:
            raise TreasuryError("That unlock time isn't valid.")
        recovery = (rp, after)
    most = MAX_KEYS_WITH_RECOVERY if recovery else MAX_KEYS
    if not 1 <= n <= most or not 1 <= m <= n:
        raise TreasuryError(f"A shared wallet has 1 to {most} people, and needs 1 to all of their signatures.")
    edit_m = body.get("edit_m")
    edit_m = _int(edit_m, "Signatures for changes") if edit_m not in (None, "") else None
    if edit_m is not None and not m <= edit_m <= n:
        raise TreasuryError("Changes need at least as many signatures as payments, and at most everyone's.")
    purpose = str(body.get("purpose") or "shared")
    if purpose not in PURPOSES:
        raise TreasuryError("Unknown kind of shared wallet.")
    parent = None
    if body.get("parent"):
        parent = get(body.get("parent"))
        if not parent or parent["moved_to"]:
            raise TreasuryError("That shared wallet can't be changed (it has already moved).")
        if not query("SELECT 1 FROM treasury_members WHERE treasury_id=? AND pub=?", (parent["id"], pub), one=True):
            raise TreasuryError("Only members can propose a change.")
    vault, daily_limit = None, None
    if body.get("daily_of"):
        # a daily wallet: any one member pays from it; its vault tops it up to the limit
        vault = get(body.get("daily_of"))
        if not vault or vault["moved_to"] or vault["daily_of"]:
            raise TreasuryError("That vault can't have a daily wallet.")
        if not query("SELECT 1 FROM treasury_members WHERE treasury_id=? AND pub=?", (vault["id"], pub), one=True):
            raise TreasuryError("Only the vault's members can make its daily wallet.")
        daily_limit = _int(body.get("daily_limit"), "Daily limit")
        if purpose != "daily" or m != 1 or parent or not 1_000_000 <= daily_limit <= 10**17:
            raise TreasuryError("A daily wallet needs one signature and a limit of at least 0.01 DOGE.")
    elif purpose == "daily":
        raise TreasuryError("A daily wallet belongs to a vault.")
    name = str(body.get("name") or (parent["name"] if parent else "") or "Shared wallet").strip()[:60]
    claim = {"action": "treasury.invite", "name": name, "purpose": purpose, "m": m, "n": n, "edit_m": edit_m,
             "recovery": {"pub": recovery[0], "after": recovery[1]} if recovery else None, "parent": parent["id"] if parent else None}
    if vault:
        claim.update(daily_of=vault["id"], daily_limit=str(daily_limit))
    _auth(pub, claim, body.get("ts"), body.get("sig"))
    if (query("SELECT COUNT(*) c FROM treasury_invites WHERE created_by=? AND treasury_id IS NULL AND expires_at>?", (pub, now()), one=True)["c"] or 0) >= MAX_PER_PUB:
        raise TreasuryError("That key has too many open invites.")
    iid = secrets.token_urlsafe(12)
    execute("INSERT INTO treasury_invites(id, name, purpose, m, n, edit_m, recovery_pub, recovery_after, parent_id, created_by, created_at, expires_at, daily_of, daily_limit) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (iid, name, purpose, m, n, edit_m, recovery[0] if recovery else None,
                                                      recovery[1] if recovery else None, parent["id"] if parent else None, pub, now(), now() + INVITE_DAYS * 86400,
                                                      vault["id"] if vault else None, daily_limit))
    # Signing the invite's terms already proves the creator's key, so that signature is their join.
    execute("INSERT INTO treasury_invite_members(invite_id, pub, name, sig, ts) VALUES (?,?,?,?,?)",
            (iid, pub, str(body.get("member_name") or "")[:40], str(body.get("sig")), _int(body.get("ts"), "Time")))
    return iid


def get_invite(iid):
    return query("SELECT * FROM treasury_invites WHERE id=?", (str(iid),), one=True)


def join(inv, body):
    """`sig` is the person's own wallet signing DOGE-ACTION {action: treasury.join, invite, pub}: proof that the key
    is real and theirs. Nobody, the creator included, ever sees another member's private key."""
    if not inv or inv["expires_at"] < now() or inv["treasury_id"]:
        raise TreasuryError("That invite has expired or is already finished.")
    pub = str(body.get("pub") or "").lower()
    _check_pub(pub)
    if inv["recovery_pub"] == pub:
        raise TreasuryError("The backup key can't also be a member.")
    _auth(pub, {"action": "treasury.join", "invite": inv["id"], "pub": pub}, body.get("ts"), body.get("sig"))
    if inv["daily_of"] and not query("SELECT 1 FROM treasury_members WHERE treasury_id=? AND pub=?", (inv["daily_of"], pub), one=True):
        raise TreasuryError("Only the vault's members can join its daily wallet.")
    have = query("SELECT pub FROM treasury_invite_members WHERE invite_id=?", (inv["id"],))
    if pub not in [r["pub"] for r in have] and len(have) >= inv["n"]:
        raise TreasuryError("Everyone has already joined.")
    execute("INSERT OR REPLACE INTO treasury_invite_members(invite_id, pub, name, sig, ts) VALUES (?,?,?,?,?)",
            (inv["id"], pub, str(body.get("name") or "")[:40], str(body.get("sig")), int(body.get("ts"))))


def leave(inv, body):
    pub = str(body.get("pub") or "").lower()
    _auth(pub, {"action": "treasury.leave", "invite": inv["id"], "pub": pub}, body.get("ts"), body.get("sig"))
    if inv["treasury_id"]:
        raise TreasuryError("That shared wallet is already made.")
    execute("DELETE FROM treasury_invite_members WHERE invite_id=? AND pub=?", (inv["id"], pub))


def public_invite(inv):
    members = query("SELECT pub, name, sig, ts FROM treasury_invite_members WHERE invite_id=? ORDER BY ts", (inv["id"],))
    out = {"id": inv["id"], "name": inv["name"], "purpose": inv["purpose"], "m": inv["m"], "n": inv["n"], "edit_m": inv["edit_m"],
           "recovery": {"pub": inv["recovery_pub"], "after": inv["recovery_after"]} if inv["recovery_pub"] else None,
           "parent": inv["parent_id"], "created_by": inv["created_by"], "expires_at": inv["expires_at"],
           "daily_of": inv["daily_of"], "daily_limit": inv["daily_limit"],
           "members": [dict(r) for r in members], "treasury": inv["treasury_id"], "address": None, "redeem": None}
    if len(members) == inv["n"]:
        rec = (inv["recovery_pub"], inv["recovery_after"]) if inv["recovery_pub"] else None
        r = build_redeem(inv["m"], [x["pub"] for x in members], rec)
        out["redeem"], out["address"] = r.hex(), address_of(r.hex())
    return out


def finish(inv, body):
    """Everyone has joined: the shared wallet exists. Any member may finish it; every member's wallet rebuilds the
    address from the keys itself, so nobody has to trust the server for it."""
    pub = str(body.get("pub") or "").lower()
    view = public_invite(inv)
    if not view["redeem"]:
        raise TreasuryError(f"{len(view['members'])} of {inv['n']} people have joined so far.")
    if pub not in [x["pub"] for x in view["members"]]:
        raise TreasuryError("Only people who joined can finish it.")
    _auth(pub, {"action": "treasury.finish", "invite": inv["id"], "address": view["address"]}, body.get("ts"), body.get("sig"))
    if inv["treasury_id"]:
        return inv["treasury_id"]
    old = by_address(view["address"])
    if old:
        raise TreasuryError("A shared wallet with exactly these people and rules already exists.")
    tid = secrets.token_urlsafe(9)
    if inv["daily_of"]:
        vault = get(inv["daily_of"])
        if not vault or vault["moved_to"] or query("SELECT 1 FROM treasuries WHERE daily_of=? AND moved_to IS NULL", (vault["id"],), one=True):
            raise TreasuryError("That vault already has a daily wallet (or has moved).")
    execute("INSERT INTO treasuries(id, address, redeem_hex, m, n, name, created_by, created_at, purpose, recovery_pub, recovery_after, edit_m, parent_id, daily_of, daily_limit) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (tid, view["address"], view["redeem"], inv["m"], inv["n"], inv["name"], inv["created_by"], now(),
                                                       inv["purpose"], inv["recovery_pub"], inv["recovery_after"], inv["edit_m"], inv["parent_id"],
                                                       inv["daily_of"], inv["daily_limit"]))
    for x in view["members"]:
        execute("INSERT INTO treasury_members(treasury_id, pub, name) VALUES (?,?,?)", (tid, x["pub"], x["name"]))
    execute("UPDATE treasury_invites SET treasury_id=? WHERE id=?", (tid, inv["id"]))
    return tid


def successor(t):
    """The finished new form of this shared wallet (an edit waiting to move), if any."""
    return query("SELECT * FROM treasuries WHERE parent_id=? ORDER BY created_at DESC LIMIT 1", (t["id"],), one=True)


def signers_needed(t, p):
    if p["kind"] == "recover":
        return 1
    return (t["edit_m"] or t["m"]) if p["kind"] == "move" else t["m"]


def follow(t):
    """Where this shared wallet lives now, following its moves."""
    seen = set()
    while t and t["moved_to"] and t["id"] not in seen:
        seen.add(t["id"])
        t = get(t["moved_to"])
    return t


def waiting(pubs):
    """Open proposals in the shared wallets of these keys that still need that key's signature."""
    pubs = [p.lower() for p in pubs if isinstance(p, str) and len(p) == 66][:8]
    out = []
    for t in of_pubs(pubs):
        if t["moved_to"]:
            continue
        mine = [r["pub"] for r in query("SELECT pub FROM treasury_members WHERE treasury_id=?", (t["id"],)) if r["pub"] in pubs]
        for p in query("SELECT * FROM treasury_proposals WHERE treasury_id=? AND status='open' ORDER BY id DESC LIMIT 30", (t["id"],)):
            signed = {r["pub"] for r in query("SELECT pub FROM treasury_sigs WHERE proposal_id=?", (p["id"],))}
            need = signers_needed(t, p)
            ready = len(signed) >= need             # enough signatures: someone just has to send it
            for me in mine:
                if me not in signed or ready:
                    out.append({"treasury": t["id"], "name": t["name"], "proposal": p["id"], "kind": p["kind"], "memo": p["memo"],
                                "out_koinu": p["out_koinu"], "signed": len(signed), "needs": need, "ready": ready, "pub": me})
                    break
    return out


# ---------- planned payments: they come up each period; members still approve each one ----------
MAX_PLANS = 20


def period_of(ts, every):
    import datetime
    d = datetime.datetime.fromtimestamp(int(ts), datetime.timezone.utc)
    if every == "month":
        return f"{d.year:04d}-{d.month:02d}"
    y, w, _ = d.isocalendar()
    return f"{y:04d}-W{w:02d}"


def plan(t, body):
    from .doge import is_address
    pub = str(body.get("pub") or "").lower()
    if t["moved_to"] or not query("SELECT 1 FROM treasury_members WHERE treasury_id=? AND pub=?", (t["id"], pub), one=True):
        raise TreasuryError("Only members can plan payments.")
    to, every, memo = str(body.get("to") or ""), str(body.get("every") or ""), str(body.get("memo") or "").strip()[:140]
    koinu = _int(body.get("koinu"), "Amount")
    if not is_address(to) or to == t["address"]:
        raise TreasuryError("That isn't a Dogecoin address to pay.")
    if every not in ("month", "week") or not 1_000_000 <= koinu <= 10**17:
        raise TreasuryError("A planned payment is at least 0.01 DOGE, every month or every week.")
    claim = {"action": "treasury.plan", "treasury": t["address"], "to": to, "koinu": str(koinu), "every": every, "memo": memo}
    _auth(pub, claim, body.get("ts"), body.get("sig"))
    if (query("SELECT COUNT(*) c FROM treasury_plans WHERE treasury_id=? AND active=1", (t["id"],), one=True)["c"] or 0) >= MAX_PLANS:
        raise TreasuryError("Too many planned payments. Stop some first.")
    return execute("INSERT INTO treasury_plans(treasury_id, to_address, koinu, every, memo, start_period, created_by, created_at) VALUES (?,?,?,?,?,?,?,?)",
                   (t["id"], to, koinu, every, memo, period_of(now(), every), pub, now())).lastrowid


def unplan(t, body):
    pub = str(body.get("pub") or "").lower()
    if not query("SELECT 1 FROM treasury_members WHERE treasury_id=? AND pub=?", (t["id"], pub), one=True):
        raise TreasuryError("Only members can stop planned payments.")
    pid = _int(body.get("plan"), "Plan")
    _auth(pub, {"action": "treasury.unplan", "treasury": t["address"], "plan": pid}, body.get("ts"), body.get("sig"))
    execute("UPDATE treasury_plans SET active=0 WHERE id=? AND treasury_id=?", (pid, t["id"]))


def plans(t):
    out = []
    for p in query("SELECT * FROM treasury_plans WHERE treasury_id=? AND active=1 ORDER BY id", (t["id"],)):
        period = period_of(now(), p["every"])
        done = query("SELECT status FROM treasury_proposals WHERE plan_id=? AND period=? AND status IN ('open','sent')", (p["id"], period), one=True)
        out.append({"id": p["id"], "to": p["to_address"], "koinu": p["koinu"], "every": p["every"], "memo": p["memo"], "period": period,
                    "due": not done and period >= p["start_period"], "status": done["status"] if done else None})
    return out


# ---------- a shop's sales paid straight into its business's shared wallet ----------
def seller_payout(body):
    """The seller signs, with the key of the wallet they sign in with, that their sales go to a shared wallet they are a
    member of. A changed account password alone can't move a shop's money: it needs that key."""
    import hashlib
    from .dogecrypto import b58check as _b58, ripemd160 as _rmd
    pub, address = str(body.get("pub") or "").lower(), str(body.get("address") or "")
    _check_pub(pub)
    signer = _b58(b"\x1e" + _rmd(hashlib.sha256(bytes.fromhex(pub)).digest()))
    users = query("SELECT id FROM users WHERE wallet_address=?", (signer,))
    sellers = [s for u in users for s in query("SELECT * FROM sellers WHERE owner_user_id=? AND is_house=0", (u["id"],))]
    if not sellers:
        raise TreasuryError("No shop signs in with this wallet.")
    t = by_address(address) if address != signer else None
    if address != signer:
        if not t or t["moved_to"] or t["purpose"] in ("escrow", "daily"):
            raise TreasuryError("That isn't one of your shared wallets.")
        if not query("SELECT 1 FROM treasury_members WHERE treasury_id=? AND pub=?", (t["id"], pub), one=True):
            raise TreasuryError("You must be a member of that shared wallet.")
    _auth(pub, {"action": "seller.payout", "address": address}, body.get("ts"), body.get("sig"))
    for s in sellers:
        execute("UPDATE sellers SET receiving_address=? WHERE id=?", (address, s["id"]))
    return [s["name"] for s in sellers]

