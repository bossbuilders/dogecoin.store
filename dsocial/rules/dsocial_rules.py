"""ÐSocial rules, version 1 (dsocial/spec/DSOCIAL-1.md). The Python checker.

The same rules as rules.mjs and rust/, written separately. All three must give the same answer for every line of
dsocial/spec/vectors.jsonl. Change none of them alone.

Standard library only, plus the store's own Dogecoin signature check (store/dogecrypto.py). It only checks signatures
and never holds a private key, so nothing here needs to run in constant time.

As a program it answers questions, one JSON object per line in, one line out:  python3 dsocial/rules/dsocial_rules.py
"""
import base64
import binascii
import hashlib
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
from store import dogecrypto  # noqa: E402

MAX_BYTES, AHEAD, MAX_DEVICE, MAX_DROP, RECOVERY_WAIT = 32768, 600, 31536000, 2592000, 10080
MAX_KEEP, MAX_SIGS, DEPTH, MAX_SAFE = 16, 15, 32, 2 ** 53 - 1
KEY = re.compile(r"[a-z][a-z0-9_]{0,31}")
HASH = re.compile(r"[0-9a-f]{64}")
ID = re.compile(r"ds1[0-9a-f]{40}")
NAME = re.compile(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.(doge|dogecoin)")
CARD = re.compile(r"[0-9a-f]{64}i(0|[1-9][0-9]{0,8})")
PUB = re.compile(r"0[23][0-9a-f]{64}")


class Refused(Exception):
    """why = json, size, shape, time, body or signature"""

    def __init__(self, why, detail=""):
        super().__init__(detail or why)
        self.why = why


def _need(ok, detail="", why="shape"):
    if not ok:
        raise Refused(why, detail)


def _is(rx, v):
    return isinstance(v, str) and rx.fullmatch(v) is not None


def _int(v, least=1):
    return type(v) is int and least <= v <= MAX_SAFE


# ---------- strict JSON ----------
def _pairs(pairs):
    out = {}
    for k, v in pairs:
        _need(KEY.fullmatch(k), "bad key", "json")
        _need(k not in out, "a key appears twice", "json")
        out[k] = v
    return out


def _whole(s):
    _need(len(s.lstrip("-")) <= 16 and abs(int(s)) <= MAX_SAFE, "number too large", "json")
    return int(s)


def _never(s):
    raise Refused("json", "whole numbers only")


def parse(text):
    try:
        v = json.loads(text, object_pairs_hook=_pairs, parse_int=_whole, parse_float=_never, parse_constant=_never)
    except (ValueError, RecursionError) as e:
        raise Refused("json", str(e)) from None
    canon(v)  # broken text and deep nesting
    return v


def canon(v, depth=DEPTH):
    """The one way to write a value as text, which signatures and hashes cover."""
    _need(depth, "nested too deeply", "json")
    if v is None or isinstance(v, bool):
        return {None: "null", True: "true", False: "false"}[v]
    if isinstance(v, int):
        _need(abs(v) <= MAX_SAFE, "number too large", "json")
        return str(v)
    if isinstance(v, str):
        _need(not re.search("[\ud800-\udfff]", v), "broken text", "json")
        return json.dumps(v, ensure_ascii=False)
    if isinstance(v, list):
        return "[" + ",".join(canon(x, depth - 1) for x in v) + "]"
    _need(isinstance(v, dict) and all(_is(KEY, k) for k in v), "bad key", "json")
    return "{" + ",".join(f'"{k}":{canon(v[k], depth - 1)}' for k in sorted(v)) + "}"


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


# ---------- base64 and addresses ----------
def _un64(s, url):
    """The bytes, or None unless this is their one proper spelling."""
    if not isinstance(s, str) or not s or not s.isascii():
        return None
    if url:
        if not re.fullmatch(r"[A-Za-z0-9_-]+", s):
            return None
        s = s.replace("-", "+").replace("_", "/") + "=" * (-len(s) % 4)
    try:
        b = base64.b64decode(s, validate=True)
    except (binascii.Error, ValueError):
        return None
    return b if base64.b64encode(b).decode() == s else None


def _bytes(s, n):
    b = _un64(s, True)
    return b if b is not None and len(b) == n else None


def _address(a):
    """30 for an ordinary address, 22 for a shared wallet, None for anything else."""
    if not isinstance(a, str) or len(a) != 34 or any(c not in dogecrypto.B58 for c in a):
        return None
    n = 0
    for c in a:
        n = n * 58 + dogecrypto.B58.index(c)
    try:
        raw = n.to_bytes(25, "big")
    except OverflowError:
        return None
    return raw[0] if raw[0] in (30, 22) and dogecrypto.sha256d(raw[:21])[:4] == raw[21:] else None


def _hash_address(version, data):
    return dogecrypto.b58check(bytes([version]) + dogecrypto.ripemd160(hashlib.sha256(data).digest()))


# ---------- P-256, for device keys ----------
_P = 2 ** 256 - 2 ** 224 + 2 ** 192 + 2 ** 96 - 1
_N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
_B = 0x5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B
_G = (0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296,
      0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5)


def _add(a, b):
    if a is None or b is None:
        return a or b
    if a[0] == b[0] and (a[1] + b[1]) % _P == 0:
        return None
    if a == b:
        m = (3 * a[0] * a[0] - 3) * pow(2 * a[1], -1, _P) % _P
    else:
        m = (b[1] - a[1]) * pow(b[0] - a[0], -1, _P) % _P
    x = (m * m - a[0] - b[0]) % _P
    return x, (m * (a[0] - x) - a[1]) % _P


def _mul(k, pt):
    out = None
    while k:
        if k & 1:
            out = _add(out, pt)
        pt, k = _add(pt, pt), k >> 1
    return out


def _device(s):
    """The point of a device key, or None when it isn't one."""
    raw = _bytes(s, 65)
    if not raw or raw[0] != 4:
        return None
    x, y = int.from_bytes(raw[1:33], "big"), int.from_bytes(raw[33:], "big")
    return (x, y) if x < _P and y < _P and (y * y - x * x * x + 3 * x - _B) % _P == 0 else None


def _device_signed(pt, text, sig):
    r, s = int.from_bytes(sig[:32], "big"), int.from_bytes(sig[32:], "big")
    if not (0 < r < _N and 0 < s < _N):
        return False
    w, e = pow(s, -1, _N), int.from_bytes(hashlib.sha256(text.encode()).digest(), "big")
    q = _add(_mul(e * w % _N, _G), _mul(r * w % _N, pt))
    return q is not None and q[0] % _N == r


# ---------- shared wallets, by the same rules as world/src/shared.rs ----------
def _on_curve(k):
    x = int.from_bytes(k[1:], "big")
    return len(k) == 33 and k[0] in (2, 3) and x < dogecrypto.P and pow(x ** 3 + 7, (dogecrypto.P - 1) // 2, dogecrypto.P) == 1


def _members(r):
    """(m, [keys]) or None"""
    backup = None
    if r[0] == 0x63:
        k = 2
        while k < len(r) and r[k] == 33:
            k += 34
        end, tail = k + 2, r[k + 2:]
        if len(tail) < 2 or tail[0] != 0x67 or not 1 <= tail[1] <= 5:
            return None
        num, rest = tail[2:2 + tail[1]], tail[2 + tail[1]:]
        if len(rest) != 38 or rest[:3] != b"\xb1\x75\x21" or rest[36:] != b"\xac\x68":
            return None
        after, backup = int.from_bytes(num, "little"), rest[3:36]
        size = (after.bit_length() + 8) // 8  # one spare bit for the sign
        if not 0 < after <= 0xFFFFFFFF or len(num) != size or not _on_curve(backup):
            return None
        r = r[1:end]
    if len(r) < 37 or (len(r) - 3) % 34 or r[-1] != 0xAE:
        return None
    m, n = r[0] - 0x50, r[-2] - 0x50
    parts = [r[o:o + 34] for o in range(1, len(r) - 2, 34)]
    keys = [p[1:] for p in parts]
    if any(p[0] != 33 for p in parts) or len(keys) != n or not 1 <= m <= n <= 15 or len(set(keys)) != n or not all(map(_on_curve, keys)):
        return None
    if backup and (n > 13 or backup in keys or keys != sorted(keys)):
        return None
    return m, [k.hex() for k in keys]


# ---------- one item at a time ----------
def identity(origin):
    card = _is(CARD, origin)
    _need(card or _address(origin), "not an address or an inscription")
    return "ds1" + sha(f"DSOCIAL-ID:v1\n{'card' if card else 'addr'}:{origin}")[:40]


RECORDS = {
    "social.device.add": {"dev", "msg", "exp"},
    "social.device.revoke": {"dev", "last"},
    "social.name.bind": {"name"},
    "social.id.recovery": {"seq", "prev", "addresses", "need"},
    "social.id.rotate": {"seq", "prev", "to", "keep"},
    "social.id.recover": {"seq", "prev", "to", "keep"},
}


def record_text(r):
    return "DOGE-ACTION:v1\n" + canon({k: v for k, v in r.items() if k not in ("sig", "sigs")})


def event_text(head):
    return "DSOCIAL-EVENT:v1\n" + canon(head)


def _rising(items):
    return all(a < b for a, b in zip(items, items[1:]))


def _place(o):
    """seq and prev: the first has no previous one"""
    return _int(o["seq"]) and (o["seq"] == 1 if o["prev"] is None else _is(HASH, o["prev"]) and o["seq"] > 1)


def _wallet_sig(s):
    return isinstance(s, str) and len(s) == 88 and len(_un64(s, False) or b"") == 65


def _record(r, now):
    action = r["action"]
    _need(isinstance(action, str) and action in RECORDS, "unknown action")
    own, many = RECORDS[action], action == "social.id.recover"
    kind = None if many else _address(r.get("by"))
    _need(many or kind, "by")
    proof = {"sigs"} if many else {"by", "redeem", "sigs"} if kind == 22 else {"by", "sig"}
    _need(set(r) == {"v", "action", "id", "ts"} | own | proof, "fields")
    _need(_int(r["v"]) and r["v"] == 1 and _is(ID, r["id"]) and _int(r["ts"]), "v, id or ts")
    if "dev" in own:
        _need(_device(r["dev"]), "dev")
    if "msg" in own:
        _need(_bytes(r["msg"], 32), "msg")
        _need(_int(r["exp"]) and 0 < r["exp"] - r["ts"] <= MAX_DEVICE, "exp")
    if "last" in own:
        _need(r["last"] is None or _is(HASH, r["last"]), "last")
    if "name" in own:
        _need(_is(NAME, r["name"]), "name")
    if "seq" in own:
        _need(_place(r), "seq or prev")
    if "need" in own:
        a = r["addresses"]
        _need(isinstance(a, list) and len(a) <= MAX_SIGS and all(_address(x) == 30 for x in a) and _rising(a), "addresses")
        _need(_int(r["need"], 1 if a else 0) and r["need"] <= len(a), "need")
    if "to" in own:
        _need(_address(r["to"]) and r["to"] != r.get("by"), "to")
        keep = r["keep"]
        _need(isinstance(keep, list) and len(keep) <= MAX_KEEP, "keep")
        _need(all(isinstance(k, dict) and set(k) == {"dev", "last"} and _is(HASH, k["last"]) and _device(k["dev"]) for k in keep), "keep")
        _need(_rising([k["dev"] for k in keep]), "keep")
    if "sigs" in proof:
        who, sigs = "by" if many else "pub", r["sigs"]
        _need(isinstance(sigs, list) and 1 <= len(sigs) <= MAX_SIGS, "sigs")
        for s in sigs:
            _need(isinstance(s, dict) and set(s) == {who, "sig"} and _wallet_sig(s["sig"]), "sigs")
            _need(_address(s["by"]) == 30 if many else _is(PUB, s["pub"]), "sigs")
        _need(_rising([s[who] for s in sigs]), "sigs")
        if not many:
            _need(isinstance(r["redeem"], str) and re.fullmatch(r"([0-9a-f]{2}){37,520}", r["redeem"]), "redeem")
    else:
        _need(_wallet_sig(r["sig"]), "sig")
    _need(now is None or r["ts"] <= now + AHEAD, why="time")

    text = record_text(r)
    if many:
        signers = [(s["by"], s["sig"]) for s in r["sigs"]]
    elif kind == 22:
        script = bytes.fromhex(r["redeem"])
        w = _members(script)
        _need(w and _hash_address(22, script) == r["by"] and len(r["sigs"]) >= w[0] and all(s["pub"] in w[1] for s in r["sigs"]), why="signature")
        signers = [(_hash_address(30, bytes.fromhex(s["pub"])), s["sig"]) for s in r["sigs"]]
    else:
        signers = [(r["by"], r["sig"])]
    _need(all(dogecrypto.verify_message(a, text, s) for a, s in signers), why="signature")
    return {"type": "record", "id": sha(text)}


def _event(e, now):
    h = e["head"]
    _need(set(e) in ({"head", "sig"}, {"head", "body", "sig"}), "fields")
    _need(isinstance(h, dict) and set(h) == {"v", "id", "dev", "seq", "prev", "kind", "ts", "body_hash"}, "head")
    _need(_int(h["v"]) and h["v"] == 1 and _is(ID, h["id"]) and _int(h["ts"]) and _is(HASH, h["body_hash"]) and _is(KEY, h["kind"]), "head")
    _need(_place(h), "seq or prev")
    key, sig = _device(h["dev"]), _bytes(e["sig"], 64)
    _need(key and sig, "dev or sig")
    if "body" in e:
        _need(isinstance(e["body"], dict) and _bytes(e["body"].get("r"), 16), "body")
    _need(now is None or h["ts"] <= now + AHEAD, why="time")
    _need("body" not in e or sha(canon(e["body"])) == h["body_hash"], why="body")
    text = event_text(h)
    _need(_device_signed(key, text, sig), why="signature")
    return {"type": "event", "id": sha(text)}


def _drop(d, now):
    _need(set(d) == {"v", "to", "exp", "ct"} and _int(d["v"]) and d["v"] == 1 and _is(HASH, d["to"]) and _int(d["exp"]) and _un64(d["ct"], True))
    _need(now is None or now < d["exp"] <= now + MAX_DROP, why="time")
    return {"type": "drop", "id": sha("DSOCIAL-DROP:v1\n" + canon(d))}


def check_value(v, now=None):
    """Checks one record, event or drop on its own. Gives {type, id} or raises Refused. Leave `now` out to skip the clock."""
    _need(len(canon(v).encode()) <= MAX_BYTES, why="size")
    _need(isinstance(v, dict))
    return (_event if "head" in v else _record if "action" in v else _drop)(v, now)


def check(text, now=None):
    return check_value(parse(text), now)


def _tried(v, kind):
    try:
        ok = check_value(v)
    except Refused:
        return None
    return ok["id"] if ok["type"] == kind else None


# ---------- who controls an identity, and which events count ----------
def control(address, entries, at):
    """From the identity's records on Dogecoin in chain order, [{height, rec}], up to block `at`."""
    me = identity(address)
    controller, tip, seq, recovery, pending, kept = address, None, 0, None, None, []
    past, recovered = {None: (0, 0, [])}, 0  # record id: (place, seq, kept)

    def settle(height):
        nonlocal recovery, pending
        if pending and height >= pending["from"]:
            recovery = {"addresses": pending["addresses"], "need": pending["need"]} if pending["addresses"] else None
            pending = None

    for entry in entries:
        height, rec = entry["height"], entry["rec"]
        if height > at:
            break
        rid = _tried(rec, "record")
        if rid is None or rec["id"] != me or rid in past:
            continue
        settle(height)
        follows = rec.get("by") == controller and "seq" in rec and rec["prev"] == tip and rec["seq"] == seq + 1
        if rec["action"] == "social.id.recovery" and follows:
            new = {"addresses": rec["addresses"], "need": rec["need"]}
            if recovery:
                pending = {**new, "from": height + RECOVERY_WAIT}
            elif new["addresses"]:
                recovery = new
        elif rec["action"] == "social.id.rotate" and follows:
            controller, kept = rec["to"], kept + rec["keep"]
        elif rec["action"] == "social.id.recover" and recovery and rec["prev"] in past:
            place, before, had = past[rec["prev"]]
            by = [s["by"] for s in rec["sigs"]]
            if place < recovered or rec["seq"] != before + 1 or len(by) < recovery["need"] or not set(by) <= set(recovery["addresses"]):
                continue
            controller, kept, pending, recovered = rec["to"], had + rec["keep"], None, len(past)
        else:
            continue
        tip, seq = rid, rec["seq"]
        past[rid] = (len(past), seq, kept)
    settle(at)
    return {"id": me, "controller": controller, "tip": tip, "seq": seq, "recovery": recovery, "pending": pending, "kept": kept}


REPLACED = {"profile": "id", "relays": "id", "follow": "id", "keys": "dev", "relay": "dev"}


def history(id, controller, kept, records, events):
    """The IDs of the events that count for an identity, and which of them are current."""
    mine = [r for r in records if _tried(r, "record") and r["id"] == id and r.get("by") == controller]
    adds = [r for r in mine if r["action"] == "social.device.add"]
    ends = [r for r in mine if r["action"] == "social.device.revoke"]
    known = {}
    for e in events:
        eid = _tried(e, "event")
        if eid and e["head"]["id"] == id:
            known[eid] = e["head"]

    def up_to(dev, last):
        out, want = set(), None
        while last in known and known[last]["dev"] == dev and want in (None, known[last]["seq"]):
            out.add(last)
            last, want = known[last]["prev"], known[last]["seq"] - 1
        return out

    keep = set().union(*(up_to(k["dev"], k["last"]) for k in kept))
    stops = [(r["dev"], up_to(r["dev"], r["last"])) for r in ends]
    counted = sorted(
        i for i, h in known.items()
        if (i in keep or any(a["dev"] == h["dev"] and a["ts"] - AHEAD <= h["ts"] <= a["exp"] for a in adds))
        and all(i in ok for dev, ok in stops if dev == h["dev"]))
    best = {}
    for i in counted:  # lowest ID first, so an equal time keeps the lower ID
        h = known[i]
        if h["kind"] in REPLACED:
            slot = (h["kind"], h[REPLACED[h["kind"]]])
            if slot not in best or h["ts"] > known[best[slot]]["ts"]:
                best[slot] = i
    return {"counted": counted, "current": sorted(best.values())}


def answer(q):
    try:
        op = q["op"]
        if op == "canon":
            return {"canon": canon(parse(q["text"]))}
        if op == "identity":
            return {"id": identity(q["origin"])}
        if op == "check":
            return check(q["text"], q.get("now"))
        if op == "control":
            return control(q["address"], q["entries"], q["at"])
        if op == "history":
            return history(q["id"], q["controller"], q["kept"], q["records"], q["events"])
    except Refused as e:
        return {"refused": e.why}
    raise ValueError("unknown question")


if __name__ == "__main__":
    for line in sys.stdin.buffer:
        sys.stdout.buffer.write(canon(answer(json.loads(line))).encode() + b"\n")
