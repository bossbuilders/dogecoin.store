"""Wallet-signed actions through OG Wallet's To Sign queue.

Any important step on the store (apply to sell, approve a seller, book an ad, change an ad's
image, approve or reject anything) is turned into a DOGE-ACTION message that the person signs
in OG Wallet. The store then verifies the signature itself and only then runs the action.

* The message names the action and its details in plain JSON, so the wallet shows what is signed.
* It is bound to this domain, to the signed-in account and its wallet address, expires in
  5 minutes and can run once.
* Nothing returned by BossOS is trusted except the signature bytes.
"""
import json
import secrets

from flask import request

from . import ogwallet
from .db import get_db, now, query, transaction
from .doge import build_action_message, canonical_json, verify_message

TTL = 300
HANDLERS = {}


class ActionError(Exception):
    pass


def handler(kind):
    """Register fn(payload, user, action) -> redirect URL. Raise ActionError to fail cleanly."""
    def deco(fn):
        HANDLERS[kind] = fn
        return fn
    return deco


def start(kind, user, payload, title, summary):
    if kind not in HANDLERS:
        raise ActionError("unknown action")
    if not user or not user["wallet_address"]:
        raise ActionError("Sign in with OG Wallet first. This step is signed by your wallet.")
    addr = user["wallet_address"]
    nonce, t = secrets.token_hex(16), now()
    action = "store." + kind
    message = build_action_message(action, addr, nonce, t, domain=request.host, details=payload)
    rid = None
    try:
        rid = ogwallet.create_request(addr, message, action, title=title, summary=summary, minutes=TTL // 60)
    except ogwallet.OGWalletUnavailable:
        rid = None
    token = secrets.token_urlsafe(18)
    get_db().execute(
        "INSERT INTO wallet_actions(token, kind, user_id, address, message, payload, title, ogw_request_id, created_at, expires_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?)",
        (token, kind, user["id"], addr, message, canonical_json(payload), title, rid, t, t + TTL))
    return token


def get(token, user):
    if not user:
        return None
    return query("SELECT * FROM wallet_actions WHERE token=? AND user_id=?", (token, user["id"]), one=True)


def _run(a, user, sig):
    """Verify, consume and execute. Returns (state, url_or_error)."""
    if a["status"] == "done":
        return "done", a["result_url"]
    if a["status"] != "pending":
        return a["status"], a["error"] or "This request can't be used any more."
    if a["expires_at"] < now():
        get_db().execute("UPDATE wallet_actions SET status='expired' WHERE id=?", (a["id"],))
        return "expired", "The request expired. Start again."
    if user["wallet_address"] != a["address"]:
        return "failed", "Signed in with a different wallet than the one that started this."
    if not verify_message(a["address"], a["message"], sig):
        return "error", "That signature doesn't match this request."
    con = get_db()
    with transaction(con):
        cur = con.execute("UPDATE wallet_actions SET status='done', done_at=? WHERE id=? AND status='pending'", (now(), a["id"]))
        if cur.rowcount != 1:
            return "failed", "This request was already used."
    try:
        url = HANDLERS[a["kind"]](json.loads(a["payload"]), user, a)
    except ActionError as e:
        con.execute("UPDATE wallet_actions SET status='failed', error=? WHERE id=?", (str(e), a["id"]))
        return "failed", str(e)
    con.execute("UPDATE wallet_actions SET result_url=? WHERE id=?", (url, a["id"]))
    from .security import audit
    audit("wallet_action." + a["kind"], "wallet_action", a["id"], address=a["address"])
    return "done", url


def poll(a, user):
    """Called by the waiting page. Checks OG Wallet for the signature and runs the action."""
    if a["status"] != "pending" or a["expires_at"] < now():
        return _run(a, user, "")
    if not a["ogw_request_id"]:
        return "manual", None
    try:
        item = ogwallet.fetch(a["ogw_request_id"])
    except ogwallet.OGWalletUnavailable:
        return "pending", None
    status = str(item.get("status") or "").upper()
    if status in ("REJECTED", "EXPIRED"):
        get_db().execute("UPDATE wallet_actions SET status='expired', error=? WHERE id=?",
                         ("Declined in OG Wallet." if status == "REJECTED" else "Expired in OG Wallet.", a["id"]))
        return status.lower(), None
    if status not in ("SIGNED", "EXECUTED"):
        return "pending", None
    if (item.get("signed_address") or a["address"]) != a["address"] or item.get("message") != a["message"]:
        return "error", "OG Wallet returned a different request."
    return _run(a, user, item.get("signature") or "")


def manual(a, user, sig):
    return _run(a, user, (sig or "").strip())
