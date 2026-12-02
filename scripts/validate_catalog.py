#!/usr/bin/env python3
"""Validate data/catalog.json before it is published.

Checks structure, unique ids, prices and Dogecoin address checksums
(P2PKH 0x1e 'D...' and P2SH 0x16 '9.../A...'). Standard library only.
Usage: python3 scripts/validate_catalog.py [path]
"""
import hashlib
import json
import re
import sys
from decimal import Decimal, InvalidOperation

from doge_crypto import check_merchant_signature

B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def b58decode(s):
    n = 0
    for c in s:
        i = B58.find(c)
        if i < 0:
            return None
        n = n * 58 + i
    raw = n.to_bytes((n.bit_length() + 7) // 8, "big") if n else b""
    pad = len(s) - len(s.lstrip("1"))
    return b"\x00" * pad + raw


def is_doge_address(addr):
    if not isinstance(addr, str) or not re.fullmatch(r"[DA9][1-9A-HJ-NP-Za-km-z]{25,34}", addr):
        return False
    raw = b58decode(addr)
    if raw is None or len(raw) != 25 or raw[0] not in (0x1E, 0x16):
        return False
    chk = hashlib.sha256(hashlib.sha256(raw[:21]).digest()).digest()[:4]
    return chk == raw[21:]


def valid_price(p):
    if p is None:
        return True
    try:
        d = Decimal(str(p))
    except InvalidOperation:
        return False
    return d > 0 and -d.as_tuple().exponent <= 8


def validate(cat, warnings=None):
    errors = []
    warnings = warnings if warnings is not None else []
    for key in ("version", "primary", "explorer", "merchants"):
        if key not in cat:
            errors.append(f"missing top-level '{key}'")
    for key in ("url", "health"):
        if not str(cat.get("primary", {}).get(key, "")).startswith("https://"):
            errors.append(f"primary.{key} must be https")
    seen_m, seen_l = set(), set()
    for m in cat.get("merchants", []):
        mid = m.get("id")
        if not mid or not re.fullmatch(r"[a-z0-9-]{1,40}", mid):
            errors.append(f"merchant id invalid: {mid!r}")
        if mid in seen_m:
            errors.append(f"duplicate merchant id: {mid}")
        seen_m.add(mid)
        if not m.get("name"):
            errors.append(f"{mid}: missing name")
        addr = m.get("address", "")
        if addr and not is_doge_address(addr):
            errors.append(f"{mid}: invalid Dogecoin address {addr!r}")
        ctrl = m.get("controller_address", "")
        if ctrl and not (is_doge_address(ctrl) and ctrl.startswith("D")):
            errors.append(f"{mid}: controller_address must be a valid D... address")
        status, reason = check_merchant_signature(m)
        if status == "invalid":
            errors.append(f"{mid}: listing signature invalid ({reason})")
        elif status == "unsigned" and addr:
            warnings.append(f"{mid}: takes payments but is not signed by its controller wallet")
        for url_key in ("url", "image"):
            u = m.get(url_key)
            if u and not (u.startswith("https://") or u.startswith("assets/")):
                errors.append(f"{mid}: {url_key} must be https or a local asset")
        for l in m.get("listings", []):
            lid = l.get("id")
            if not lid or lid in seen_l:
                errors.append(f"{mid}: missing or duplicate listing id {lid!r}")
            seen_l.add(lid)
            if not l.get("title"):
                errors.append(f"{mid}/{lid}: missing title")
            if not valid_price(l.get("price_doge")):
                errors.append(f"{mid}/{lid}: bad price_doge {l.get('price_doge')!r}")
    return errors


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else "data/catalog.json"
    with open(path, encoding="utf-8") as f:
        cat = json.load(f)
    warnings = []
    errors = validate(cat, warnings)
    for w in warnings:
        print("WARNING:", w)
    for e in errors:
        print("ERROR:", e)
    n = sum(len(m.get("listings", [])) for m in cat.get("merchants", []))
    print(f"{len(cat.get('merchants', []))} merchants, {n} listings, {len(errors)} errors")
    sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main()
