"""A second, independent implementation of the phase 1 ÐWorld rules, in Python.

Written from docs/protocol/DAWG-1.md, not translated from the Rust: if the two ever disagree on a state root, one of
them (or the document) is wrong. Signatures are checked with store/dogecrypto.py, a separate secp256k1 implementation.

    python3 world/tests/reference.py <genesis.json> <blocks.jsonl>      prints {"root": ..., "rejected": n, ...}
"""
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from store.dogecrypto import b58check, ripemd160, verify_message  # noqa: E402
P_FIELD = 2**256 - 2**32 - 977


def _on_curve(k):
    """A compressed key of a point on secp256k1: 02/03, x below p, and x^3 + 7 a square."""
    if len(k) != 33 or k[0] not in (2, 3):
        return False
    x = int.from_bytes(k[1:], "big")
    if x >= P_FIELD:
        return False
    a = (pow(x, 3, P_FIELD) + 7) % P_FIELD
    return pow(pow(a, (P_FIELD + 1) // 4, P_FIELD), 2, P_FIELD) == a

MAX_SAFE = 2 ** 53 - 1
LEVELS = ["world", "nation", "region", "city", "district"]
B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


class Bad(Exception):
    pass


# ---------- strict JSON ----------
def _pairs(p):
    keys = [k for k, _ in p]
    if len(set(keys)) != len(keys):
        raise Bad("repeated key")
    return {"__obj__": p}


def _int(t):
    digits = t.lstrip("-")
    if len(digits) > 16 or abs(int(t)) > MAX_SAFE:
        raise Bad("number too large")
    return int(t)


def _no_float(t):
    raise Bad("only whole numbers")


def _no_const(t):
    raise Bad("not JSON")


def _check(v, depth):
    if depth == 0:
        raise Bad("too deep")
    if isinstance(v, dict):
        for k, x in v["__obj__"]:
            k.encode("utf-8")
            _check(x, depth - 1)
    elif isinstance(v, list):
        for x in v:
            _check(x, depth - 1)
    elif isinstance(v, str):
        v.encode("utf-8")  # a lone surrogate can't be encoded


def parse(text):
    try:
        v = json.loads(text, object_pairs_hook=_pairs, parse_int=_int, parse_float=_no_float, parse_constant=_no_const)
        _check(v, 32)
    except (ValueError, UnicodeEncodeError, RecursionError) as e:
        raise Bad(str(e))
    return v


def get(v, k):
    if isinstance(v, dict):
        for n, x in v["__obj__"]:
            if n == k:
                return x
    return None


def gstr(v, k):
    x = get(v, k)
    return x if isinstance(x, str) else None


def gint(v, k):
    x = get(v, k)
    return x if isinstance(x, int) and not isinstance(x, bool) else None


def garr(v, k):
    x = get(v, k)
    return x if isinstance(x, list) else None


def without(v, *ks):
    return {"__obj__": [(n, x) for n, x in v["__obj__"] if n not in ks]}


def O(*pairs):
    return {"__obj__": list(pairs)}


def canon(v):
    if isinstance(v, dict):
        items = sorted(v["__obj__"], key=lambda p: p[0].encode("utf-16-be"))
        return "{" + ",".join(json.dumps(k, ensure_ascii=False) + ":" + canon(x) for k, x in items) + "}"
    if isinstance(v, list):
        return "[" + ",".join(canon(x) for x in v) + "]"
    if v is True:
        return "true"
    if v is False:
        return "false"
    if v is None:
        return "null"
    if isinstance(v, int):
        return str(v)
    return json.dumps(v, ensure_ascii=False)


# ---------- small helpers ----------
def sha(b):
    return hashlib.sha256(b).digest()


def is_address(a):
    if not isinstance(a, str) or not a:
        return False
    n = 0
    for c in a:
        if c not in B58:
            return False
        n = n * 58 + B58.index(c)
    lead = len(a) - len(a.lstrip("1"))
    raw = b"\0" * lead + (n.to_bytes((n.bit_length() + 7) // 8, "big") if n else b"")
    if len(raw) != 25 or sha(sha(raw[:21]))[:4] != raw[21:]:
        return False
    return raw[0] in (30, 22)


def is_ins(s):
    if not isinstance(s, str) or "i" not in s:
        return False
    t, n = s.split("i", 1)
    return (len(t) == 64 and all(c in "0123456789abcdef" for c in t) and 0 < len(n) <= 6 and n.isdigit()
            and n.isascii() and (n == "0" or not n.startswith("0")))


def is_slug(s):
    return isinstance(s, str) and 0 < len(s) <= 40 and all(c in "abcdefghijklmnopqrstuvwxyz0123456789-" for c in s)


def nchars(s):
    return len(s)  # Python counts characters as Rust's chars().count() does


def leaf(k, v):
    return sha(b"\0" + k.encode() + b"\0" + v.encode())


def merkle_root(leaves):
    level = [leaf(k, leaves[k]) for k in sorted(leaves)]
    if not level:
        return sha(b"")
    while len(level) > 1:
        level = [sha(b"\x01" + level[i] + level[i + 1]) if i + 1 < len(level) else level[i] for i in range(0, len(level), 2)]
    return level[0]


# ---------- the world ----------
class World:
    def __init__(self, gtext):
        g = parse(gtext)
        if gstr(g, "p") != "dawg" or gstr(g, "op") != "genesis" or gint(g, "v") != 1:
            raise Bad("not a genesis record")
        for k in ("issuer", "fee_address"):
            if not is_address(gstr(g, k)):
                raise Bad(k)
        self.gen = g
        self.world = gstr(g, "world")
        self.issuer = gstr(g, "issuer")
        self.fee_address = gstr(g, "fee_address")
        self.start = gint(g, "start_height")
        self.day_blocks = gint(g, "day_blocks")
        fees = get(g, "fees")
        self.fees = {k: x for k, x in fees["__obj__"] if k != "default"}
        self.default_fee = gint(fees, "default")
        self.industries = {gstr(i, "code"): gstr(i, "name") for i in garr(g, "industries")}
        self.genesis_hash = sha(canon(g).encode()).hex()
        self.height = None
        self.holders, self.execs, self.exec_by_card, self.cols = {}, {}, {}, {}
        self.ents, self.ent_nums, self.cits, self.places, self.nonces = {}, {}, {}, {}, {}
        self.fees_paid, self.count = 0, 0
        self.events = sha(self.genesis_hash.encode())
        self.rejected, self.days = [], []
        for p in garr(g, "geography") or []:
            self.add_place(p, self.start)

    def event(self, e):
        self.events = sha(self.events + canon(e).encode())
        self.count += 1

    def reject(self, why):
        self.rejected.append(why)

    def apply(self, b):
        h = gint(b, "h")
        want = self.start if self.height is None else self.height + 1
        if h != want:
            raise Bad("block out of order")
        t = gint(b, "t")
        for it in garr(b, "items"):
            iid, to = gstr(it, "id"), gstr(it, "to") or ""
            if gstr(it, "k") == "ins":
                if iid in self.holders:
                    self.reject("seen before")
                    continue
                self.holders[iid] = to
                outs = [(o[0], o[1]) for o in (garr(it, "outs") or [])]
                self.record(h, t, iid, gstr(it, "ct") or "", bytes.fromhex(gstr(it, "data")), to, outs)
            else:
                self.moved(h, iid, to)
        self.height = h
        if (h - self.start + 1) % self.day_blocks == 0:
            self.days.append((h, self.root()))

    def moved(self, h, iid, to):
        old = self.holders.get(iid)
        if old is None or old == to:
            return
        self.holders[iid] = to
        if iid in self.exec_by_card:
            n = self.exec_by_card[iid]
            e = O(("h", h), ("e", "moved"), ("to", to))
            self.execs[n]["history"].append(e)
            self.event(O(("exec", n), ("ev", e)))
        if iid in self.ents:
            e = O(("h", h), ("e", "moved"), ("to", to))
            self.ents[iid]["history"].append(e)
            self.event(O(("ent", iid), ("ev", e)))

    def record(self, h, t, iid, ct, data, to, outs):
        if ct.split(";")[0].strip() not in ("application/json", "text/plain") or len(data) > 30000:
            return
        try:
            v = parse(data.decode("utf-8"))
        except (Bad, UnicodeDecodeError):
            return
        if gstr(v, "p") != "dawg":
            return
        if gint(v, "v") != 1:
            return self.reject("version")
        op = gstr(v, "op") or ""
        try:
            if op in ("col", "key", "geo", "ent"):
                sig = gstr(v, "sig")
                if sig is None or not verify_message(self.issuer, "DAWG-1\n" + canon(without(v, "sig")), sig):
                    raise Bad("not the issuer")
                if gstr(v, "world") != self.world:
                    raise Bad("another world")
                if op == "key":
                    new = gstr(v, "new")
                    if not is_address(new):
                        raise Bad("key")
                    self.issuer = new
                    self.event(O(("op", "key"), ("id", iid), ("new", new)))
                elif op == "geo":
                    self.add_place(v, h)
                elif op == "col":
                    self.collection(h, iid, v)
                else:
                    self.charter(h, iid, v, to)
            elif op == "act":
                self.actions(h, t, iid, v, outs)
            else:
                raise Bad("op")
        except Bad as e:
            self.reject(str(e))

    def add_place(self, v, h):
        level = gstr(v, "level")
        if level not in LEVELS:
            raise Bad("level")
        d = LEVELS.index(level)
        pid = gstr(v, "id")
        if not is_slug(pid) or pid in self.places:
            raise Bad("place id")
        name = gstr(v, "name")
        if not name or nchars(name) > 60:
            raise Bad("place name")
        parent = gstr(v, "parent")
        if d == 0:
            if get(v, "parent") is not None and gstr(v, "parent") is not None:
                raise Bad("world parent")
            parent = None
        else:
            if parent is None or parent not in self.places or self.places[parent]["level"] != LEVELS[d - 1]:
                raise Bad("parent")
        if d == 0 and pid != self.world:
            raise Bad("world id")
        parcels = []
        for p in garr(v, "parcels") or []:
            if not is_ins(p):
                raise Bad("parcel")
            if d != 4:
                raise Bad("districts only")
            if any(p in x["parcels"] for x in self.places.values()) or p in parcels:
                raise Bad("parcel twice")
            parcels.append(p)
        place = {"level": level, "id": pid, "name": name, "parent": parent, "parcels": parcels, "since": h}
        self.event(O(("op", "geo"), ("place", self.place_json(place))))
        self.places[pid] = place

    def collection(self, h, iid, v):
        if gstr(v, "kind") != "exec":
            raise Bad("kind")
        name = gstr(v, "name")
        if name is None or nchars(name) > 60:
            raise Bad("name")
        items = garr(v, "items")
        if items is None:
            raise Bad("items")
        added = 0
        for it in items:
            n, card = gint(it, "n"), gstr(it, "id")
            if n is None or not 1 <= n <= 99999 or not is_ins(card):
                self.reject("item")
                continue
            if card not in self.holders:
                self.reject("not inscribed")
                continue
            if n in self.execs or card in self.exec_by_card:
                self.reject("already")
                continue
            ex = {"n": n, "card": card, "collection": iid, "record": without(it, "n", "id"),
                  "history": [O(("h", h), ("e", "registered"), ("collection", iid))]}
            self.event(O(("op", "col"), ("exec", self.exec_json(ex))))
            self.exec_by_card[card] = n
            self.execs[n] = ex
            added += 1
        self.cols[iid] = O(("name", name), ("kind", "exec"), ("h", h), ("added", added))

    def charter(self, h, iid, v, to):
        n = gint(v, "n")
        if n is None or n < 1 or n in self.ent_nums:
            raise Bad("number")
        ind = gstr(v, "industry")
        if ind not in self.industries:
            raise Bad("industry")
        name = gstr(v, "name")
        if not name or nchars(name) > 60:
            raise Bad("name")
        for f in garr(v, "founders") or []:
            if not isinstance(f, str) or f not in self.exec_by_card:
                raise Bad("founder")
        plot = gstr(v, "plot")
        if plot is not None and not any(plot in x["parcels"] for x in self.places.values()):
            raise Bad("plot")
        e = {"n": n, "charter": iid, "industry": ind, "name": name, "record": without(v, "sig", "p", "v", "op", "world"),
             "registered": None, "history": [O(("h", h), ("e", "chartered"), ("to", to))]}
        self.event(O(("op", "ent"), ("ent", self.ent_json(e))))
        self.ent_nums[n] = iid
        self.ents[iid] = e

    def actions(self, h, t, iid, v, outs):
        paid = sum(k for a, k in outs if a == self.fee_address)
        acts = garr(v, "acts")
        if acts is None:
            return self.reject("acts")
        used = 0
        for a in acts:
            try:
                fee = self.action(h, t, a, paid - min(used, paid))
                used += fee
                self.fees_paid += fee
            except Bad as e:
                self.reject(str(e))

    def action(self, h, t, a, left):
        name, by, nonce, ts, sig = gstr(a, "action"), gstr(a, "by"), gint(a, "nonce"), gint(a, "ts"), gstr(a, "sig")
        if name is None or not is_address(by) or nonce is None or nonce < 1 or ts is None:
            raise Bad("fields")
        if ts > t + 7200 or ts < t - 3 * 86400:
            raise Bad("time")
        if self.p2sh(by):
            if get(a, "sig") is not None:
                raise Bad("sig on a shared wallet")
            self.shared_signed(by, a)
        else:
            if get(a, "redeem") is not None or get(a, "sigs") is not None:
                raise Bad("redeem/sigs on a person")
            if sig is None or not verify_message(by, "DOGE-ACTION:v1\n" + canon(without(a, "sig")), sig):
                raise Bad("signature")
        if by in self.nonces and nonce <= self.nonces[by]:
            raise Bad("nonce")
        fee = self.fees.get(name, self.default_fee)
        if fee > left:
            raise Bad("fee")
        if name == "citizen.register":
            if by in self.cits:
                raise Bad("citizen")
            cname = gstr(a, "name") or ""
            if nchars(cname) > 40:
                raise Bad("name")
            c = {"address": by, "name": cname, "since": h}
            self.event(O(("act", name), ("cit", self.cit_json(c))))
            self.cits[by] = c
        elif name == "ent.register":
            ch = gstr(a, "charter")
            if ch is None or ch not in self.ents or self.ents[ch]["registered"] is not None:
                raise Bad("charter")
            if self.holders.get(ch) != by:
                raise Bad("holder")
            e = self.ents[ch]
            e["registered"] = h
            ev = O(("h", h), ("e", "registered"), ("by", by))
            e["history"].append(ev)
            self.event(O(("act", name), ("ent", ch), ("ev", ev)))
        elif name == "ent.wallet":
            ch, w = gstr(a, "charter"), gstr(a, "wallet")
            if not is_address(w) or ch is None or ch not in self.ents or self.ents[ch]["registered"] is None:
                raise Bad("charter")
            if self.holders.get(ch) != by:
                raise Bad("holder")
            e = self.ents[ch]
            if e.get("wallet") == w:
                raise Bad("same")
            e["wallet"] = w
            ev = O(("h", h), ("e", "wallet"), ("wallet", w))
            e["history"].append(ev)
            self.event(O(("act", name), ("ent", ch), ("ev", ev)))
        elif name == "exec.wallet":
            n, w = gint(a, "n"), gstr(a, "wallet")
            if not is_address(w) or n not in self.execs:
                raise Bad("exec")
            e = self.execs[n]
            if self.holders.get(e["card"]) != by:
                raise Bad("holder")
            if e.get("wallet") == w:
                raise Bad("same")
            e["wallet"] = w
            ev = O(("h", h), ("e", "wallet"), ("wallet", w))
            e["history"].append(ev)
            self.event(O(("act", name), ("exec", n), ("ev", ev)))
        else:
            raise Bad("unknown action")
        self.nonces[by] = nonce
        return fee

    @staticmethod
    def p2sh(a):
        n = 0
        for c in a:
            n = n * 58 + B58.index(c)
        return n.to_bytes(25, "big")[0] == 22

    @staticmethod
    def read_shared(r):
        """(m, member keys) of a shared-wallet script (SHARED-WALLETS.md), written here from the spec; None otherwise."""
        if not 37 <= len(r) <= 520:
            return None
        backup = None
        if r[0] == 0x63:
            k = 2
            while k < len(r) and r[k] == 33:
                k += 34
            if k + 2 >= len(r) or r[k + 1] != 0xAE or r[k + 2] != 0x67:
                return None
            start, end, o = 1, k + 2, k + 3
            nl = r[o]
            if not 1 <= nl <= 5:
                return None
            num = r[o + 1:o + 1 + nl]
            after = int.from_bytes(num, "little")
            if num[-1] & 0x80 or (num[-1] == 0 and (nl == 1 or not num[-2] & 0x80)) or not 1 <= after <= 0xFFFFFFFF:
                return None
            o += 1 + nl
            if r[o:o + 3] != b"\xb1\x75\x21" or len(r) != o + 38 or r[o + 36:] != b"\xac\x68":
                return None
            backup = r[o + 3:o + 36]
        else:
            start, end = 0, len(r)
        m, n = r[start] - 0x50, r[end - 2] - 0x50
        if r[end - 1] != 0xAE:
            return None
        keys, o = [], start + 1
        while o < end - 2:
            if r[o] != 33 or o + 34 > end - 2:
                return None
            keys.append(r[o + 1:o + 34])
            o += 34
        if o != end - 2 or len(keys) != n or not 1 <= m <= n <= 15 or len(set(keys)) != n:
            return None
        if not all(_on_curve(k) for k in keys + ([backup] if backup else [])):
            return None
        if backup is not None and (backup in keys or n > 13 or keys != sorted(keys)):
            return None
        return m, [k.hex() for k in keys]

    @staticmethod
    def shared_signed(by, a):
        redeem, sigs = gstr(a, "redeem"), get(a, "sigs")
        if redeem is None or not isinstance(sigs, dict) or len(sigs["__obj__"]) > 15:
            raise Bad("shared fields")
        if redeem != redeem.lower() or len(redeem) % 2 or any(c not in "0123456789abcdef" for c in redeem):
            raise Bad("script")
        if b58check(b"\x16" + ripemd160(sha(bytes.fromhex(redeem)))) != by:
            raise Bad("script address")
        got = World.read_shared(bytes.fromhex(redeem))
        if got is None:
            raise Bad("script")
        d = {"m": got[0], "pubs": got[1]}
        msg = "DOGE-ACTION:v1\n" + canon(without(a, "sigs"))
        good = set()
        for pub, sig in sigs["__obj__"]:
            if pub not in d["pubs"] or not isinstance(sig, str):
                raise Bad("not a member")
            if not verify_message(b58check(b"\x1e" + ripemd160(sha(bytes.fromhex(pub)))), msg, sig):
                raise Bad("member signature")
            good.add(pub)
        if len(good) < d["m"]:
            raise Bad("not enough members")

    @staticmethod
    def exec_json(e):
        v = O(("n", e["n"]), ("card", e["card"]), ("collection", e["collection"]), ("record", e["record"]), ("history", list(e["history"])))
        if e.get("wallet"):
            v["__obj__"].append(("wallet", e["wallet"]))
        return v

    @staticmethod
    def ent_json(e):
        v = O(("n", e["n"]), ("charter", e["charter"]), ("industry", e["industry"]), ("name", e["name"]), ("record", e["record"]),
                 ("registered", e["registered"]), ("history", list(e["history"])))
        if e.get("wallet"):
            v["__obj__"].append(("wallet", e["wallet"]))
        return v

    @staticmethod
    def cit_json(c):
        return O(("address", c["address"]), ("name", c["name"]), ("since", c["since"]), ("kind", "player"))

    @staticmethod
    def place_json(p):
        return O(("level", p["level"]), ("id", p["id"]), ("name", p["name"]), ("parent", p["parent"]), ("parcels", list(p["parcels"])), ("since", p["since"]))

    def leaves(self):
        L = {"meta/genesis": self.genesis_hash, "meta/issuer": self.issuer,
             "meta/height": "none" if self.height is None else str(self.height),
             "meta/events": "%d:%s" % (self.count, self.events.hex()), "meta/fees": str(self.fees_paid)}
        for n, e in self.execs.items():
            j = self.exec_json(e)
            j["__obj__"].append(("holder", self.holders.get(e["card"], "")))
            L["exec/%06d" % n] = canon(j)
        for k, c in self.cols.items():
            L["col/" + k] = canon(c)
        for k, e in self.ents.items():
            j = self.ent_json(e)
            j["__obj__"].append(("holder", self.holders.get(k, "")))
            L["ent/" + k] = canon(j)
        for a, c in self.cits.items():
            L["cit/" + a] = canon(self.cit_json(c))
        for k, p in self.places.items():
            L["geo/" + k] = canon(self.place_json(p))
        for a, n in self.nonces.items():
            L["nonce/" + a] = str(n)
        return L

    def root(self):
        return merkle_root(self.leaves()).hex()


def run(gtext, btext):
    w = World(gtext)
    for line in btext.splitlines():
        if line.strip():
            w.apply(parse(line))
    return w


if __name__ == "__main__":
    w = run(open(sys.argv[1]).read(), open(sys.argv[2]).read())
    print(json.dumps({"root": w.root(), "rejected": len(w.rejected), "height": w.height, "days": [r for _, r in w.days]}))
