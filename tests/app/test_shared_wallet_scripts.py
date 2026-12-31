"""Shared-wallet spends made by ÐWallet (tests/js/make_shared_fixtures.mjs), checked by a small Dogecoin script
interpreter written here from the consensus rules, not from the wallet's code: P2SH, IF/ELSE, CHECKMULTISIG with the
empty dummy, CHECKLOCKTIMEVERIFY, and the transaction-level lock time rule."""
import hashlib
import json
import os

import pytest

from store.doginals import MarketError, ecdsa_verify, sighash_all
from store.wallet import parse_tx

FIX = json.load(open(os.path.join(os.path.dirname(__file__), "..", "fixtures", "shared_wallets.json")))["cases"]
LOCKTIME_THRESHOLD = 500_000_000


class Fail(Exception):
    pass


def h160(b):
    return hashlib.new("ripemd160", hashlib.sha256(b).digest()).digest()


def ops(script):
    o, out = 0, []
    while o < len(script):
        op = script[o]; o += 1
        if 1 <= op <= 75:
            out.append(("push", script[o:o + op])); o += op
        elif op == 0x4C:
            n = script[o]; out.append(("push", script[o + 1:o + 1 + n])); o += 1 + n
        elif op == 0x4D:
            n = script[o] | script[o + 1] << 8; out.append(("push", script[o + 2:o + 2 + n])); o += 2 + n
        elif op == 0:
            out.append(("push", b""))
        elif 0x51 <= op <= 0x60:
            out.append(("push", bytes([op - 0x50])))
        else:
            out.append(("op", op))
        if o > len(script):
            raise Fail("truncated push")
    return out


def num(b, most=4):
    if len(b) > most:
        raise Fail("number too long")
    if not b:
        return 0
    v = int.from_bytes(b, "little")
    if b[-1] & 0x80:
        return -(v & ~(0x80 << 8 * (len(b) - 1)))
    return v


def truthy(b):
    return any(b[:-1]) or (bool(b) and b[-1] not in (0, 0x80))


def check_sig(tx, i, redeem, sig, pub):
    if not sig or sig[-1] != 1:
        return False
    try:
        return ecdsa_verify(pub, sighash_all(tx, i, redeem), sig[:-1])
    except (MarketError, ValueError, IndexError):
        return False


def run(script, stack, tx, i, redeem):
    exec_stack = []
    for kind, v in ops(script):
        live = all(exec_stack)
        if kind == "op" and v in (0x63, 0x67, 0x68):
            if v == 0x63:
                exec_stack.append(truthy(stack.pop()) if live else False)
            elif v == 0x67:
                if not exec_stack:
                    raise Fail("ELSE without IF")
                exec_stack[-1] = not exec_stack[-1]
            else:
                if not exec_stack:
                    raise Fail("ENDIF without IF")
                exec_stack.pop()
            continue
        if not live:
            continue
        if kind == "push":
            stack.append(v)
        elif v == 0x75:                       # DROP
            stack.pop()
        elif v == 0xB1:                       # CHECKLOCKTIMEVERIFY (BIP65)
            want = num(stack[-1], 5)
            if want < 0:
                raise Fail("negative lock time")
            if (want < LOCKTIME_THRESHOLD) != (tx["locktime"] < LOCKTIME_THRESHOLD):
                raise Fail("lock time kinds differ")
            if want > tx["locktime"]:
                raise Fail("lock time not reached")
            if tx["vin"][i]["sequence"] == 0xFFFFFFFF:
                raise Fail("input is final, lock time ignored")
        elif v == 0xAC:                       # CHECKSIG
            pub, sig = stack.pop(), stack.pop()
            stack.append(b"\x01" if check_sig(tx, i, redeem, sig, pub) else b"")
        elif v == 0xAE:                       # CHECKMULTISIG
            n = num(stack.pop()); pubs = [stack.pop() for _ in range(n)]
            m = num(stack.pop()); sigs = [stack.pop() for _ in range(m)]
            if stack.pop() != b"":
                raise Fail("dummy must be empty")
            ok, k = True, 0
            for s in sigs:                    # signatures in key order, as consensus walks them
                while k < len(pubs) and not check_sig(tx, i, redeem, s, pubs[k]):
                    k += 1
                if k == len(pubs):
                    ok = False
                    break
                k += 1
            stack.append(b"\x01" if ok else b"")
        else:
            raise Fail(f"opcode {v:#x} not expected here")
    if exec_stack:
        raise Fail("unbalanced IF")
    return stack


def valid(case):
    if not case["final"]:
        return False
    tx = parse_tx(bytes.fromhex(case["final"]))
    redeem = bytes.fromhex(case["redeem"])
    lock = tx["locktime"]
    if lock and any(x["sequence"] != 0xFFFFFFFF for x in tx["vin"]):
        if lock < LOCKTIME_THRESHOLD and not lock < case.get("height", 10**9):
            return False
        if lock >= LOCKTIME_THRESHOLD and not lock < case.get("mtp", 0):
            return False
    for i, x in enumerate(tx["vin"]):
        try:
            sig_ops = ops(x["script"])
            if any(k != "push" for k, _ in sig_ops):
                return False
            stack = [v for _, v in sig_ops]
            if not stack or stack[-1] != redeem or h160(redeem) != h160(bytes.fromhex(case["redeem"])):
                return False
            if len(redeem) > 520 or len(x["script"]) > 1650:
                return False
            out = run(redeem, stack[:-1], tx, i, redeem)
            if not out or not truthy(out[-1]):
                return False
        except (Fail, IndexError):
            return False
    return True


@pytest.mark.parametrize("case", FIX, ids=[c["name"] for c in FIX])
def test_case(case):
    assert valid(case) is case["expect"], case.get("error")


def test_the_edit_keeps_every_doginal_on_its_own_coin():
    case = next(c for c in FIX if "migration" in c)
    unsigned = parse_tx(bytes.fromhex(case["unsigned"]))
    dest = b"\xa9\x14" + h160(bytes.fromhex(case["migration"]["to"])) + b"\x87"
    assert all(o["script"] == dest for o in unsigned["vout"])
    # The three coins that hold, or may hold, something come first, each paid exactly its own amount.
    assert [o["value"] for o in unsigned["vout"][:3]] == [100_000, 1_000_000, 500_000]
    assert len(unsigned["vout"]) == 4 and unsigned["vout"][3]["value"] < 300_000_000
    # Doginals follow the coins in order: input k's coins land on output k only if they are the same size.
    held = case["migration"]["coins"]
    for k in range(3):
        assert int(held[f"{unsigned['vin'][k]['txid']}:{unsigned['vin'][k]['vout']}"]) == unsigned["vout"][k]["value"]


def test_a_tampered_signature_is_caught():
    case = dict(next(c for c in FIX if c["name"] == "2 of 3"))
    raw = bytearray(bytes.fromhex(case["final"]))
    raw[60] ^= 1
    case["final"] = raw.hex()
    assert valid(case) is False
