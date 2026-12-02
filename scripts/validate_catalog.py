#!/usr/bin/env python3
"""Validate data/catalog.json (v3, ÐTags) before it is published. Standard library only.

Every ÐTag must have: an ID derived from its address, a listing signed by the tag's
wallet, and split-policy versions signed by the tag's wallet. Stakeholders who haven't
signed their acceptance yet leave that version 'pending' (allowed, but it won't be used).
Usage: python3 scripts/validate_catalog.py [path]
"""
import base64
import hashlib
import json
import re
import sys
from decimal import Decimal, InvalidOperation

from doge_crypto import build_action_message, verify_message

B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
LISTING_FIELDS = ["id", "address", "business", "category", "kind", "title", "description", "price_doge", "url", "image"]
KINDS = {"product", "service", "event", "reward", "referral", "donation"}


def b58decode(s):
    n = 0
    for c in s:
        i = B58.find(c)
        if i < 0:
            return None
        n = n * 58 + i
    raw = n.to_bytes((n.bit_length() + 7) // 8, "big") if n else b""
    return b"\x00" * (len(s) - len(s.lstrip("1"))) + raw


def is_doge_address(addr, p2pkh_only=False):
    if not isinstance(addr, str) or not re.fullmatch(r"[DA9][1-9A-HJ-NP-Za-km-z]{25,34}", addr):
        return False
    raw = b58decode(addr)
    if raw is None or len(raw) != 25 or raw[0] not in ((0x1E,) if p2pkh_only else (0x1E, 0x16)):
        return False
    return hashlib.sha256(hashlib.sha256(raw[:21]).digest()).digest()[:4] == raw[21:]


def canonical(o):
    return json.dumps(o, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def tag_id_for(address):
    return "DSTAG-" + base64.b32encode(hashlib.sha256(address.encode()).digest()[:5]).decode()


def listing_core(tag):
    return {k: tag[k] for k in LISTING_FIELDS if tag.get(k) not in (None, "")}


def policy_core(tag, v):
    return {"tag_id": tag["id"], "address": tag["address"], "version": v["version"], "effective_from": v["effective_from"],
            "allocations": [{"name": a["name"], "role": a["role"], "address": a["address"], "bps": a["bps"]} for a in v["allocations"]]}


def policy_hash(tag, v):
    return hashlib.sha256(hashlib.sha256(canonical(policy_core(tag, v)).encode()).digest()).hexdigest()


def _sig_ok(address, message, s):
    return bool(s) and all(s.get(k) for k in ("nonce", "timestamp", "sig")) and verify_message(address, message, s["sig"])


def check_tag(tag):
    """Returns (errors, warnings, version_status)."""
    errors, warnings, status = [], [], {}
    tid = tag.get("id", "?")
    addr = tag.get("address", "")
    if not is_doge_address(addr, p2pkh_only=True):
        return [f"{tid}: address must be a valid D… wallet address"], [], {}
    if tid != tag_id_for(addr):
        errors.append(f"{tid}: ID doesn't match its address (expected {tag_id_for(addr)})")
    if tag.get("kind") not in KINDS:
        errors.append(f"{tid}: kind must be one of {sorted(KINDS)}")
    if not tag.get("title"):
        errors.append(f"{tid}: missing title")
    p = tag.get("price_doge")
    if p is not None:
        try:
            d = Decimal(str(p))
            if d <= 0 or -d.as_tuple().exponent > 8:
                raise InvalidOperation
        except InvalidOperation:
            errors.append(f"{tid}: bad price_doge {p!r}")
    for k in ("url", "image"):
        v = tag.get(k)
        if v and not (v.startswith("https://") or v.startswith("assets/")):
            errors.append(f"{tid}: {k} must be https or a local asset")
    ls = tag.get("listing_signature") or {}
    msg = build_action_message("dtag.listing.publish", addr, ls.get("nonce", ""), ls.get("timestamp", 0), listing=listing_core(tag))
    if not _sig_ok(addr, msg, ls):
        errors.append(f"{tid}: listing isn't signed by the tag's wallet")
    last = -1
    for v in tag.get("versions") or []:
        ver = v.get("version")
        allocs = v.get("allocations") or []
        problems = []
        if sum(a.get("bps", 0) for a in allocs) != 10000 or any(not isinstance(a.get("bps"), int) or a["bps"] <= 0 for a in allocs):
            problems.append("shares must be positive whole basis points totalling 10000")
        if len({a.get("address") for a in allocs}) != len(allocs):
            problems.append("duplicate stakeholder")
        for a in allocs:
            if not is_doge_address(a.get("address", "")) or not a.get("name") or not a.get("role"):
                problems.append(f"bad stakeholder {a.get('name')!r}")
        if v.get("effective_from", -1) <= last:
            problems.append("versions must start in order")
        last = v.get("effective_from", last)
        ps = v.get("signature") or {}
        if not problems:
            pmsg = build_action_message("dtag.policy.publish", addr, ps.get("nonce", ""), ps.get("timestamp", 0), policy=policy_core(tag, v))
            if not _sig_ok(addr, pmsg, ps):
                problems.append("split isn't signed by the tag's wallet")
            elif v["effective_from"] < int(ps["timestamp"]):
                problems.append("split starts before it was signed")
        waiting = []
        if not problems:
            h = policy_hash(tag, v)
            for a in allocs:
                if a["address"] == addr:
                    continue
                acc = next((x for x in v.get("accepts") or [] if x.get("address") == a["address"]), {})
                amsg = build_action_message("dtag.split.accept", a["address"], acc.get("nonce", ""), acc.get("timestamp", 0),
                                            accept={"tag_id": tag["id"], "tag_address": addr, "version": ver, "bps": a["bps"], "policy_hash": h})
                if not _sig_ok(a["address"], amsg, acc):
                    waiting.append(a["name"])
        if problems:
            errors.append(f"{tid} v{ver}: " + "; ".join(problems))
            status[ver] = "invalid"
        elif waiting:
            warnings.append(f"{tid} v{ver}: waiting for acceptance from {', '.join(waiting)} (not used until then)")
            status[ver] = "pending"
        else:
            status[ver] = "active"
    if not tag.get("versions"):
        warnings.append(f"{tid}: no split policy yet; all sales stay with the business")
    return errors, warnings, status


def validate(cat):
    errors, warnings = [], []
    if cat.get("version") != 3:
        errors.append("catalog version must be 3")
    seen = set()
    for t in cat.get("tags", []):
        if t.get("id") in seen:
            errors.append(f"duplicate tag {t.get('id')}")
        seen.add(t.get("id"))
        e, w, _ = check_tag(t)
        errors += e
        warnings += w
    return errors, warnings


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else "data/catalog.json"
    with open(path, encoding="utf-8") as f:
        cat = json.load(f)
    errors, warnings = validate(cat)
    for w in warnings:
        print("WARNING:", w)
    for e in errors:
        print("ERROR:", e)
    print(f"{len(cat.get('tags', []))} ÐTags, {len(errors)} errors, {len(warnings)} warnings")
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()
