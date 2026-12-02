"""Dogecoin primitives the store needs: address validation, payment URIs, proofs.

Verification only — no key handling anywhere in this module or app.
"""
import hashlib
import json
from urllib.parse import quote

from .dogecrypto import B58, ACTION_PREFIX, build_action_message, verify_message  # noqa: F401
from .money import doge_exact

P2PKH, P2SH = 0x1E, 0x16


def _b58decode(s):
    n = 0
    for c in s:
        i = B58.find(c)
        if i < 0:
            return None
        n = n * 58 + i
    raw = n.to_bytes((n.bit_length() + 7) // 8, "big") if n else b""
    return b"\x00" * (len(s) - len(s.lstrip("1"))) + raw


def address_version(addr):
    if not isinstance(addr, str) or not 26 <= len(addr) <= 35 or addr[0] not in "DA9":
        return None
    raw = _b58decode(addr)
    if raw is None or len(raw) != 25 or raw[0] not in (P2PKH, P2SH):
        return None
    if hashlib.sha256(hashlib.sha256(raw[:21]).digest()).digest()[:4] != raw[21:]:
        return None
    return raw[0]


def is_address(addr):
    return address_version(addr) is not None


def is_p2pkh(addr):
    return address_version(addr) == P2PKH


def payment_uri(address, amount_koinu, label="", message=""):
    """BIP21-style URI understood by Dogecoin wallets."""
    q = [f"amount={doge_exact(amount_koinu)}"]
    if label:
        q.append("label=" + quote(label, safe=""))
    if message:
        q.append("message=" + quote(message, safe=""))
    return f"dogecoin:{address}?" + "&".join(q)


def canonical_json(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def order_proof(order_fields):
    """BossPay-compatible OP_RETURN proof text: 'BUY|H:' + sha256d(canonical order)."""
    h = hashlib.sha256(hashlib.sha256(canonical_json(order_fields).encode()).digest()).hexdigest()
    return f"BUY|H:{h}"
