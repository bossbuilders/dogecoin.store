"""Signed node requests: who a node is, without any secret the store could leak.

Every request from a node carries X-Dnode-Node, -Ts, -Nonce and -Sig. The signature covers a fixed prefix, the
audience (which service it's meant for), the node, the path, the time, a one-time nonce and the body's hash, so a
message can't be replayed, changed, or used somewhere else. The hub checks the same format (deploy/network/hub.mjs).
"""
import base64
import hashlib
import json
import re

from flask import request

from .db import execute, get_db, now, query
from .ed25519 import ed_verify

PREFIX = "Dnode-Signed-v1"
MAX_AGE, MAX_AHEAD = 120, 30


class AuthError(Exception):
    pass


def message(audience, node, path, ts, nonce, body):
    return "\n".join([PREFIX, audience, node, path, str(ts), nonce, hashlib.sha256(body).hexdigest()]).encode()


def fingerprint(public_key):
    """Short form a person can compare."""
    h = hashlib.sha256(bytes.fromhex(public_key)).hexdigest()[:16].upper()
    return "-".join(h[i:i + 4] for i in range(0, 16, 4))


def valid_public_key(k):
    return isinstance(k, str) and bool(re.fullmatch(r"[0-9a-f]{64}", k))


def identity(node_id):
    r = query("SELECT public_key FROM dnode_identities WHERE node_id=?", (node_id,), one=True)
    return r["public_key"] if r else None


def verify(public_key, audience, node, path, headers, body, at=None):
    """Checks one signed message (not the nonce). Returns (ts, nonce) or raises AuthError."""
    ts, nonce, sig = headers.get("X-Dnode-Ts", ""), headers.get("X-Dnode-Nonce", ""), headers.get("X-Dnode-Sig", "")
    if not re.fullmatch(r"\d{1,12}", ts) or not re.fullmatch(r"[0-9a-f]{32}", nonce):
        raise AuthError("Unsigned request.")
    age = (at or now()) - int(ts)
    if age > MAX_AGE or age < -MAX_AHEAD:
        raise AuthError("This computer's clock is wrong, or the message is old.")
    try:
        raw = base64.b64decode(sig, validate=True)
    except ValueError:
        raise AuthError("Bad signature.")
    if not ed_verify(bytes.fromhex(public_key), message(audience, node, path, ts, nonce, body), raw):
        raise AuthError("Bad signature.")
    return int(ts), nonce


def require_node(audience):
    """The node that signed this request (a network_nodes row) and its JSON body."""
    pid = request.headers.get("X-Dnode-Node", "")
    n = query("SELECT * FROM network_nodes WHERE public_id=? AND status='active'", (pid,), one=True)
    key = identity(n["id"]) if n else None
    if not key:
        raise AuthError("Unknown node.")
    body = request.get_data(cache=True) or b""
    _, nonce = verify(key, audience, pid, request.path, request.headers, body)
    t = now()
    execute("DELETE FROM dnode_nonces WHERE at<?", (t - 2 * (MAX_AGE + MAX_AHEAD),))
    if get_db().execute("INSERT OR IGNORE INTO dnode_nonces(node_id, nonce, at) VALUES (?,?,?)", (n["id"], nonce, t)).rowcount != 1:
        raise AuthError("That message was already used.")
    try:
        b = json.loads(body or b"{}")
    except ValueError:
        raise AuthError("Bad request.")
    if not isinstance(b, dict):
        raise AuthError("Bad request.")
    return n, b


APP_PREFIX = "Dmedia-App-v1"


def app_message(audience, app, path, ts, nonce, body):
    return "\n".join([APP_PREFIX, audience, app, path, str(ts), nonce, hashlib.sha256(body).hexdigest()]).encode()


def require_app(audience, apps):
    """A request signed by a registered ÐMedia app (LiveÐ) with its pass-signing key: X-Dmedia-App, -Ts, -Nonce, -Sig."""
    app_id = request.headers.get("X-Dmedia-App", "")
    key = next((a["publicKey"] for a in apps if a["id"] == app_id), None)
    if not key:
        raise AuthError("Unknown app.")
    h = request.headers
    ts, nonce, sig = h.get("X-Dmedia-Ts", ""), h.get("X-Dmedia-Nonce", ""), h.get("X-Dmedia-Sig", "")
    if not re.fullmatch(r"\d{1,12}", ts) or not re.fullmatch(r"[0-9a-f]{32}", nonce):
        raise AuthError("Unsigned request.")
    age = now() - int(ts)
    if age > MAX_AGE or age < -MAX_AHEAD:
        raise AuthError("The clock is wrong, or the message is old.")
    try:
        raw = base64.b64decode(sig, validate=True)
    except ValueError:
        raise AuthError("Bad signature.")
    body = request.get_data(cache=True) or b""
    if not ed_verify(bytes.fromhex(key), app_message(audience, app_id, request.path, ts, nonce, body), raw):
        raise AuthError("Bad signature.")
    t = now()
    execute("DELETE FROM dnode_nonces WHERE at<?", (t - 2 * (MAX_AGE + MAX_AHEAD),))
    if get_db().execute("INSERT OR IGNORE INTO dnode_nonces(node_id, nonce, at) VALUES (?,?,?)", ("app:" + app_id, nonce, t)).rowcount != 1:
        raise AuthError("That message was already used.")
