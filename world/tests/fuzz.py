"""Random worlds, run by both implementations: the Rust engine and the Python reference must agree on every state
root, every closed day and the number of refusals. Each world mixes valid records with broken, forged, replayed,
unpaid and malformed ones.

    python3 world/tests/fuzz.py [worlds=150] [seed=1]
"""
import base64
import hashlib
import json
import os
import random
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", ".."))
sys.path.insert(0, HERE)
from store.dogecrypto import G, N, _mul, b58check, doge_message_hash, ripemd160  # noqa: E402
import reference  # noqa: E402


class SW:
    """Shared-wallet scripts as ÐWallet makes them (sorted keys), built here for the test."""
    @staticmethod
    def build_redeem(m, pubs, rec=None):
        pubs = sorted(pubs)
        multi = bytes([0x50 + m]) + b"".join(bytes([33]) + bytes.fromhex(p) for p in pubs) + bytes([0x50 + len(pubs), 0xAE])
        if not rec:
            return multi
        n, out = rec[1], []
        while n:
            out.append(n & 0xFF)
            n >>= 8
        if out[-1] & 0x80:
            out.append(0)
        return b"\x63" + multi + b"\x67" + bytes([len(out)]) + bytes(out) + b"\xb1\x75\x21" + bytes.fromhex(rec[0]) + b"\xac\x68"


class Shared:
    """A shared wallet of some of the people; sometimes a broken script whose address still matches it."""
    def __init__(self, rnd, members, m, backup=None, odd=None):
        self.members, self.m = members, m
        rec = (backup.pub, rnd.choice([9, 5_300_000, 1_900_000_000])) if backup else None
        r = SW.build_redeem(m, [k.pub for k in members], rec)
        if odd == "unsorted-backup":           # keys out of order in a script with a backup key: not a wallet either side makes
            keys = [k.pub for k in members]
            keys.sort(reverse=True)
            multi = bytes([0x50 + m]) + b"".join(bytes([33]) + bytes.fromhex(k) for k in keys) + bytes([0x50 + len(keys), 0xAE])
            r = b"\x63" + multi + r[1 + len(multi):]
        elif odd == "off-curve":               # a key that isn't a point
            r = r.replace(bytes.fromhex(members[0].pub)[1:5], b"\xff\xff\xff\xff", 1)
        elif odd == "big-after" and rec:       # an unlock time over 32 bits
            multi = SW.build_redeem(m, [k.pub for k in members])
            r = b"\x63" + multi + b"\x67" + bytes([5]) + (1 << 33).to_bytes(5, "little") + b"\xb1\x75\x21" + bytes.fromhex(backup.pub) + b"\xac\x68"
        self.redeem = r.hex()
        self.address = b58check(b"\x16" + ripemd160(hashlib.sha256(r).digest()))
        self.backup = backup


def shared_act(rnd, w, a, people):
    """Sign an action as the shared wallet w: usually enough members, sometimes too few, an outsider, a twice-counted
    member, a stray `sig`, or a change after signing."""
    a = {**a, "by": w.address, "redeem": w.redeem}
    msg = "DOGE-ACTION:v1\n" + canon(a)
    pool = list(w.members)
    if w.backup and rnd.random() < 0.15:
        pool.append(w.backup)
    if rnd.random() < 0.1:
        pool.append(rnd.choice(people))
    k = rnd.choice([w.m, w.m, w.m, max(0, w.m - 1), min(len(pool), w.m + 1)])
    chosen = rnd.sample(pool, min(k, len(pool)))
    a["sigs"] = {x.pub: (x.sign(msg) if rnd.random() < 0.95 else x.sign("x")) for x in chosen}
    if rnd.random() < 0.04:
        a["sig"] = "x"
    if rnd.random() < 0.04:
        a["nonce"] += 1
    return a

BIN = os.path.join(HERE, "..", "target", "release", "dworld")


class Key:
    def __init__(self, rnd):
        self.d = rnd.randrange(1, N)
        Q = _mul(self.d, G)
        pub = bytes([2 + (Q[1] & 1)]) + Q[0].to_bytes(32, "big")
        self.pub = pub.hex()
        self.address = b58check(b"\x1e" + ripemd160(hashlib.sha256(pub).digest()))
        self.rnd = rnd

    def sign(self, message):
        z = int.from_bytes(doge_message_hash(message), "big") % N
        while True:
            k = self.rnd.randrange(1, N)
            R = _mul(k, G)
            r = R[0] % N
            s = pow(k, -1, N) * (z + r * self.d) % N
            if r and s:
                break
        recid = (R[1] & 1) | (2 if R[0] >= N else 0)
        if s > N // 2:
            s, recid = N - s, recid ^ 1
        return base64.b64encode(bytes([27 + recid + 4]) + r.to_bytes(32, "big") + s.to_bytes(32, "big")).decode()


def canon(o):
    if isinstance(o, dict):
        return "{" + ",".join(json.dumps(k, ensure_ascii=False) + ":" + canon(o[k]) for k in sorted(o, key=lambda k: k.encode("utf-16-be"))) + "}"
    if isinstance(o, list):
        return "[" + ",".join(canon(x) for x in o) + "]"
    return json.dumps(o, ensure_ascii=False)


def world(seed):
    rnd = random.Random(seed)
    issuer, fee = Key(rnd), Key(rnd)
    people = [Key(rnd) for _ in range(4)]
    others = [Key(rnd) for _ in range(2)]
    wallets = [Shared(rnd, rnd.sample(people, 2), rnd.choice([1, 2])), Shared(rnd, rnd.sample(people, 3), 2, backup=rnd.choice(others)),
               Shared(rnd, people[:1], 1)]
    if rnd.random() < 0.3:
        wallets.append(Shared(rnd, rnd.sample(people, 2), 1, backup=others[0], odd=rnd.choice(["unsorted-backup", "off-curve", "big-after"])))
    D = rnd.choice([3, 5, 7])
    start = rnd.randrange(0, 1000)
    inds = [{"code": c, "name": "Ð" + c.title()} for c in ["FOOD", "TECH", "RIDE"]]
    g = {"p": "dawg", "v": 1, "op": "genesis", "world": "w", "issuer": issuer.address, "fee_address": fee.address, "start_height": start,
         "day_blocks": D, "fees": {"default": rnd.choice([0, 1000, 1000000]), "citizen.register": rnd.choice([0, 100, 100000000])},
         "industries": inds, "geography": [{"level": "world", "id": "w", "name": "W"}, {"level": "nation", "id": "n1", "parent": "w", "name": "N"}]}
    ids = []
    newid = lambda: "%064xi%d" % (rnd.getrandbits(256), rnd.choice([0, 0, 0, 1, 12]))
    T = 1_800_000_000
    blocks = []
    nonce = {p.address: 0 for p in people + wallets}
    places = ["w", "n1"]
    land, charters, last_mv, holder = [], [], {}, {}
    for bi in range(rnd.randrange(D, 5 * D + 1)):
        h, t = start + bi, T + bi * 60
        items = []
        for _ in range(rnd.randrange(0, 6)):
            r = rnd.random()
            if r < 0.04 and ids:  # the same inscription id again: must be ignored the second time
                i = rnd.choice(charters or ids)
                items.append({"k": "ins", "id": i, "ct": "application/json", "data": json.dumps({"p": "dawg", "v": 1, "op": "x"}).encode().hex(), "to": rnd.choice(people).address, "outs": []})
                continue
            if r < 0.15 or not ids:  # a plain inscription (a card, a parcel, anything)
                i = newid()
                ids.append(i)
                if rnd.random() < 0.4:
                    land.append(i)
                items.append({"k": "ins", "id": i, "ct": rnd.choice(["image/png", "application/json", "text/plain"]), "data": os.urandom(4).hex(), "to": rnd.choice(people + [issuer]).address, "outs": []})
            elif r < 0.3:
                mid = rnd.choice(charters + ids + [newid()]) if charters and rnd.random() < 0.3 else rnd.choice(ids + [newid()])
                to = last_mv.get(mid) if mid in last_mv and rnd.random() < 0.3 else rnd.choice(people + others + wallets).address
                last_mv[mid] = to
                if mid in holder:
                    holder[mid] = to
                items.append({"k": "mv", "id": mid, "to": to})
                if rnd.random() < 0.2:
                    items.append({"k": "mv", "id": mid, "to": to})  # moved to the holder it already has
            else:
                signer = issuer if rnd.random() < 0.85 else rnd.choice(others)
                kind = rnd.choice(["col", "geo", "ent", "act", "act", "act", "junk", "key"])
                if kind == "col":
                    rec = {"p": "dawg", "v": 1, "op": "col", "world": rnd.choice(["w", "w", "w", "x"]), "kind": rnd.choice(["exec", "exec", "item"]), "name": "C",
                           "items": [{"n": rnd.randrange(0, 12), "id": rnd.choice(ids + [newid(), "bad"]), "traits": {"fur": rnd.choice(["gold", "é", "😀"])}, "base": {"lead": rnd.randrange(1, 11)}} for _ in range(rnd.randrange(0, 5))]}
                elif kind == "geo":
                    if rnd.random() < 0.7:  # mostly a sensible tree: region r1, city c1, districts d1 to d3
                        lvl, pid, par = rnd.choice([("region", "r1", "n1"), ("city", "c1", "r1"), ("district", "d1", "c1"), ("district", "d2", "c1"), ("district", "d3", "c1")])
                    else:
                        lvl, pid, par = rnd.choice(["region", "city", "district", "world", "planet"]), rnd.choice(["r1", "c1", "d1", "d2", "w", "Bad", "x" * 41]), rnd.choice(places + ["zz"])
                    rec = {"p": "dawg", "v": 1, "op": "geo", "world": "w", "level": lvl, "id": pid, "name": rnd.choice(["P", "P", "", "y" * 61]), "parent": par}
                    if rnd.random() < 0.5:
                        rec["parcels"] = [rnd.choice((land[:4] or ids) + ["nope"]) for _ in range(rnd.randrange(0, 3))]
                    places.append(pid)
                elif kind == "ent":
                    rec = {"p": "dawg", "v": 1, "op": "ent", "world": "w", "n": rnd.randrange(0, 6), "industry": rnd.choice(["FOOD", "TECH", "FOOD", "MOON"]), "name": rnd.choice(["E", "E", "", "Ent ñ"]), "t": t}
                    if rnd.random() < 0.5:
                        rec["founders"] = [rnd.choice(ids)]
                    if rnd.random() < 0.3:
                        rec["plot"] = rnd.choice(land or ids)
                elif kind == "key":
                    rec = {"p": "dawg", "v": 1, "op": "key", "world": "w", "new": rnd.choice([issuer.address, rnd.choice(others).address, "nope"])}
                elif kind == "junk":
                    text = rnd.choice(['{"p":"dawg","v":1,"op":"col","n":1.5}', '{"p":"dawg","p":"dawg"}', '{"p":"dawg","v":2,"op":"col"}', '[' * 40 + ']' * 40,
                                       '{"p":"dawg","v":1,"op":"act","acts":"no"}', '{"p":"other"}', '{"p":"dawg","v":1,"op":"act","acts":[{"action":"x","s":"\\ud800"}]}', 'not json', '{"p":"dawg","v":1,"op":"what"}'])
                    i = newid()
                    ids.append(i)
                    items.append({"k": "ins", "id": i, "ct": "application/json", "data": text.encode().hex(), "to": issuer.address, "outs": []})
                    continue
                else:
                    acts = []
                    pick = None
                    for _ in range(rnd.randrange(1, 5)):
                        p = rnd.choice(people + wallets)
                        held = [c for c in charters if holder.get(c) in [q.address for q in people + wallets]]
                        if held and rnd.random() < 0.4:
                            pick = rnd.choice(held)
                            p = next(q for q in people + wallets if q.address == holder[pick])
                        if rnd.random() < 0.8:
                            nonce[p.address] += 1
                        choices = ["ent.register", "ent.wallet", "ent.wallet"] if held and pick and p.address == holder.get(pick) and rnd.random() < 0.8 else \
                            ["citizen.register", "ent.register", "ent.register", "ent.wallet", "exec.wallet", "fly"]
                        a = {"action": rnd.choice(choices), "by": p.address, "nonce": max(1, nonce[p.address] - (rnd.random() < 0.1)), "ts": t + rnd.choice([0, 0, -300, 10000, -400000])}
                        if a["action"] in ("ent.register", "ent.wallet"):
                            a["charter"] = pick if held and pick and rnd.random() < 0.9 else (rnd.choice(charters) if charters and rnd.random() < 0.8 else rnd.choice(ids))
                        elif a["action"] == "exec.wallet":
                            a["n"] = rnd.randrange(0, 12)
                        else:
                            a["name"] = rnd.choice(["", "Al", "z" * 41])
                        if a["action"].endswith(".wallet"):
                            a["wallet"] = rnd.choice([w.address for w in wallets] + [rnd.choice(people).address, "nope"])
                        if isinstance(p, Shared):
                            a = shared_act(rnd, p, a, people)
                        else:
                            a["sig"] = p.sign("DOGE-ACTION:v1\n" + canon(a)) if rnd.random() < 0.9 else rnd.choice(people).sign("x")
                            if rnd.random() < 0.03:
                                a["redeem"] = wallets[0].redeem
                        if rnd.random() < 0.05:
                            a["name"] = "changed after signing"
                        acts.append(a)
                    i = newid()
                    ids.append(i)
                    pad = {"pad": "x" * 30001} if rnd.random() < 0.05 else {}
                    outs = [[fee.address, rnd.choice([0, 100, 1000000, 100000000, 300000000])]] if rnd.random() < 0.8 else [[rnd.choice(people).address, 1]]
                    items.append({"k": "ins", "id": i, "ct": "application/json", "data": json.dumps({"p": "dawg", "v": 1, "op": "act", "acts": acts, **pad}, ensure_ascii=rnd.random() < 0.5).encode().hex(),
                                  "to": rnd.choice(people).address, "outs": outs})
                    continue
                rec["sig"] = signer.sign("DAWG-1\n" + canon(rec))
                i = newid()
                ids.append(i)
                to = rnd.choice(people + [issuer]).address
                if kind == "ent":
                    charters.append(i)
                    holder[i] = to
                items.append({"k": "ins", "id": i, "ct": "application/json; charset=utf-8", "data": json.dumps(rec, ensure_ascii=rnd.random() < 0.5).encode().hex(), "to": to, "outs": []})
        blocks.append({"h": h, "hash": "%064x" % rnd.getrandbits(256), "t": t, "items": items})
    return json.dumps(g), "\n".join(json.dumps(b) for b in blocks) + "\n"


def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 150
    seed0 = int(sys.argv[2]) if len(sys.argv) > 2 else 1
    totals = {"rejected": 0, "execs": 0, "ents": 0, "cits": 0}
    for s in range(seed0, seed0 + n):
        g, b = world(s)
        with tempfile.TemporaryDirectory() as d:
            gp, bp = os.path.join(d, "g.json"), os.path.join(d, "b.jsonl")
            open(gp, "w").write(g)
            open(bp, "w").write(b)
            rust = json.loads(subprocess.run([BIN, gp, bp], capture_output=True, text=True, check=True).stdout)
        ref = reference.run(g, b)
        days_ref = [r for _, r in ref.days]
        days_rust = [x["root"] for x in rust["days"]]
        if (rust["root"], rust["rejected"], days_rust) != (ref.root(), len(ref.rejected), days_ref):
            print("MISMATCH in world", s, rust["root"], ref.root(), rust["rejected"], len(ref.rejected))
            sys.exit(1)
        totals["rejected"] += rust["rejected"]
        totals["execs"] += rust["executives"]
        totals["ents"] += rust["enterprises"]
        totals["cits"] += rust["citizens"]
    print(f"{n} random worlds: same roots, days and refusals in both implementations; totals {totals}")


if __name__ == "__main__":
    main()
