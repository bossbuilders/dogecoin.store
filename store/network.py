"""Boss Node Network, phase 1: people connect their own Dogecoin node (and Doginals indexer) to the ecosystem.

How it fits together
  * A node runs the agent (deploy/node/boss_node.py). The agent only makes OUTGOING connections to the hub, so the
    owner never opens a port on their router.
  * Pairing: the agent asks for a pairing code, the owner approves it on /network/join by signing with their
    Dogecoin address (ÐWallet or any wallet that signs messages). That address is the node's owner and reward address.
    The agent then claims a node token (HMAC, signed with NETWORK_HUB_SECRET) with a secret only it knows.
  * The hub (deploy/network/hub.mjs) holds the agents' long-polls. The store asks nodes through it.
  * Trust: nodes the admin marks "trusted" (the owner's own Mac, for example) are believed on their own. Community
    nodes are only believed when `network_quorum` of them give the same answer, and nodes that fail spot checks
    are left out. If that doesn't happen, the store answers "don't know" and ÐWallet stays in safe mode.
  * Rewards (phase 1): points = seconds online, double with a working indexer; DOGE payouts are recorded by an admin.
"""
import base64
import hashlib
import hmac
import json
import re
import secrets
import time
from collections import deque

import requests
from flask import current_app

from . import settings
from .db import execute, now, query
from .doge import is_p2pkh
from .dogecrypto import verify_message

ONLINE_SECS = 180
PAIR_SECS = 3600
TOKEN_DAYS = 365
NAME_RE = re.compile(r"[^\w .\-']")
PATH_RE = re.compile(r"^/(output/[0-9a-f]{64}:\d{1,5}|inscription/[0-9a-f]{64}i\d{1,6}|content/[0-9a-f]{64}i\d{1,6}|blockcount)$")
_recent_paths = deque(maxlen=50)          # recent questions, reused for spot checks


class NetworkError(Exception):
    pass


def enabled():
    return bool(settings.get("network_enabled")) and bool(current_app.config.get("NETWORK_HUB_SECRET"))


def _secret():
    s = current_app.config.get("NETWORK_HUB_SECRET")
    if not s:
        raise NetworkError("The node network isn't set up on this server yet.")
    return s.encode()


# ---------- tokens ----------
def _b64(b):
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def issue_token(public_id, days=TOKEN_DAYS):
    body = f"{public_id}.{int(time.time()) + days * 86400}"
    return body + "." + _b64(hmac.new(_secret(), body.encode(), hashlib.sha256).digest())


def check_token(token):
    try:
        pid, exp, sig = str(token).split(".")
    except ValueError:
        return None
    want = _b64(hmac.new(_secret(), f"{pid}.{exp}".encode(), hashlib.sha256).digest())
    if not hmac.compare_digest(sig, want) or int(exp) < time.time():
        return None
    return pid


# ---------- pairing ----------
def join_message(name, code):
    return f"Add my node to the Boss Node Network.\nNode: {name}\nCode: {code}\nRewards go to this address."


def clean_name(name):
    return NAME_RE.sub("", str(name or ""))[:40].strip() or "Doge node"


def start_pairing(name, secret_hash, os_name="", version=""):
    if not re.fullmatch(r"[0-9a-f]{64}", str(secret_hash or "")):
        raise NetworkError("Bad pairing request.")
    code = "-".join(secrets.token_hex(2).upper() for _ in range(3))
    execute("INSERT INTO network_pairings(code, secret_hash, name, os, version, created_at, expires_at) VALUES (?,?,?,?,?,?,?)",
            (code, secret_hash, clean_name(name), str(os_name)[:20], str(version)[:20], now(), now() + PAIR_SECS))
    return code


def pairing(code):
    r = query("SELECT * FROM network_pairings WHERE code=?", (str(code or "").upper(),), one=True)
    if not r or r["expires_at"] < now():
        return None
    return r


def approve(code, address, signature):
    """The owner signed the join message: create the node. Returns its public id."""
    p = pairing(code)
    if not p:
        raise NetworkError("That code has expired. Run the installer again for a new one.")
    if p["node_id"]:
        raise NetworkError("That node is already added.")
    address = str(address or "").strip()
    if not is_p2pkh(address) or not verify_message(address, join_message(p["name"], p["code"]), str(signature or "").strip()):
        raise NetworkError("That signature doesn't match. Sign the exact message with your Dogecoin address.")
    pid = "n" + secrets.token_hex(6)
    nid = execute("INSERT INTO network_nodes(public_id, owner_address, name, os, version, created_at) VALUES (?,?,?,?,?,?)",
                  (pid, address, p["name"], p["os"], p["version"], now())).lastrowid
    execute("UPDATE network_pairings SET node_id=? WHERE code=?", (nid, p["code"]))
    return pid


def claim(code, secret):
    """Agent: once approved, swap the pairing secret for the node token (once)."""
    p = pairing(code)
    if not p or not hmac.compare_digest(hashlib.sha256(str(secret or "").encode()).hexdigest(), p["secret_hash"]):
        raise NetworkError("Unknown pairing.")
    if not p["node_id"]:
        return None                                   # not approved yet: keep waiting
    if p["claimed"]:
        raise NetworkError("This pairing was already used.")
    execute("UPDATE network_pairings SET claimed=1 WHERE code=?", (p["code"],))
    n = query("SELECT * FROM network_nodes WHERE id=?", (p["node_id"],), one=True)
    return {"node": n["public_id"], "token": issue_token(n["public_id"]), "owner": n["owner_address"]}


# ---------- nodes ----------
def online(r, at=None):
    return r["status"] == "active" and r["last_seen"] is not None and (at or now()) - r["last_seen"] < ONLINE_SECS


def reliable(r):
    """Leave out community nodes that fail spot checks (needs a few checks before judging)."""
    total = r["checks_ok"] + r["checks_bad"]
    return r["trusted"] or total < 5 or r["checks_bad"] / total < 0.1


def public_node(r):
    return {"id": r["public_id"], "name": r["name"], "os": r["os"], "online": online(r), "height": r["height"],
            "indexer": bool(r["indexer"]), "trusted": bool(r["trusted"]), "since": r["created_at"],
            "owner": r["owner_address"][:6] + "…" + r["owner_address"][-4:]}


def nodes(active_only=True):
    sql = "SELECT * FROM network_nodes" + (" WHERE status='active'" if active_only else "") + " ORDER BY trusted DESC, points DESC"
    return query(sql)


def stats():
    rows = nodes()
    on = [r for r in rows if online(r)]
    return {"nodes": len(rows), "online": len(on), "indexers": sum(1 for r in on if r["indexer"]),
            "height": max((r["height"] or 0 for r in on), default=None)}


def sync(report):
    """Hub -> store: who is connected and what they report. Returns the ids of removed nodes (the hub refuses them)."""
    t = now()
    for pid, info in (report or {}).items():
        r = query("SELECT * FROM network_nodes WHERE public_id=? AND status='active'", (str(pid),), one=True)
        if not r or not isinstance(info, dict):
            continue
        gap = t - r["last_seen"] if r["last_seen"] else 0
        idx = bool(info.get("indexer"))
        # points = seconds online (x2 with a working indexer), only while the node was seen recently and passes checks
        earned = gap * (2 if idx else 1) if 0 < gap < ONLINE_SECS and reliable(r) else 0
        h = info.get("height") if isinstance(info.get("height"), int) else None
        execute("UPDATE network_nodes SET last_seen=?, height=?, indexer=?, version=?, points=points+? WHERE id=?",
                (t, h, int(idx), str(info.get("version") or r["version"])[:20], earned, r["id"]))
    return [r["public_id"] for r in query("SELECT public_id FROM network_nodes WHERE status!='active'")]


# ---------- asking nodes ----------
def _hub_ask(node_ids, path, timeout_ms=4000):
    body = json.dumps({"nodes": node_ids, "path": path, "timeout_ms": timeout_ms}).encode()
    sig = hmac.new(_secret(), body, hashlib.sha256).hexdigest()
    try:
        r = requests.post(current_app.config["NETWORK_HUB_URL"] + "/internal/ask", data=body, timeout=timeout_ms / 1000 + 2,
                          headers={"Content-Type": "application/json", "X-Hub-Signature": sig})
        return r.json().get("replies", {}) if r.status_code == 200 else {}
    except (requests.RequestException, ValueError):
        return {}


def _decode(rep):
    """A node's reply -> (status, content_type, bytes) or None."""
    if not isinstance(rep, dict) or not isinstance(rep.get("status"), int):
        return None
    try:
        body = base64.b64decode(rep.get("body") or "")
    except ValueError:
        return None
    return rep["status"], str(rep.get("ctype") or "").split(";")[0].strip().lower(), body


def ask(path):
    """Ask the network. Returns (status, content_type, bytes) that a trusted node gave, or that enough community nodes
    agree on; None otherwise."""
    if not PATH_RE.match(path) or not current_app.config.get("NETWORK_HUB_SECRET"):
        return None
    _recent_paths.append(path)
    rows = [r for r in nodes() if online(r) and r["indexer"]]
    trusted = [r["public_id"] for r in rows if r["trusted"]]
    if trusted:
        replies = _hub_ask(trusted, path)
        for pid in trusted:
            got = _decode(replies.get(pid))
            if got and got[0] in (200, 404):
                return got
    community = [r["public_id"] for r in rows if not r["trusted"] and reliable(r)]
    need = max(2, settings.get("network_quorum"))
    if len(community) < need:
        return None
    secrets.SystemRandom().shuffle(community)
    replies = _hub_ask(community[:max(need + 2, 5)], path)
    votes = {}
    for rep in replies.values():
        got = _decode(rep)
        if got and got[0] in (200, 404):
            key = (got[0], got[1], hashlib.sha256(got[2]).hexdigest())
            votes.setdefault(key, []).append(got)
    best = max(votes.values(), key=len, default=[])
    return best[0] if len(best) >= need and len(best) > sum(len(v) for v in votes.values()) / 2 else None


def check_nodes():
    """Spot checks: ask every community indexer a recent question and compare with a trusted node's answer."""
    rows = [r for r in nodes() if online(r) and r["indexer"]]
    trusted = [r["public_id"] for r in rows if r["trusted"]]
    community = [r for r in rows if not r["trusted"]]
    if not trusted or not community or not _recent_paths:
        return 0
    path = secrets.choice(list(_recent_paths))
    ref = None
    for pid, rep in _hub_ask(trusted, path).items():
        ref = _decode(rep)
        if ref:
            break
    if not ref:
        return 0
    want = (ref[0], hashlib.sha256(ref[2]).hexdigest())
    replies = _hub_ask([r["public_id"] for r in community], path)
    for r in community:
        got = _decode(replies.get(r["public_id"]))
        ok = bool(got) and (got[0], hashlib.sha256(got[2]).hexdigest()) == want
        execute(f"UPDATE network_nodes SET {'checks_ok' if ok else 'checks_bad'} = {'checks_ok' if ok else 'checks_bad'} + 1 WHERE id=?", (r["id"],))
    return len(community)


# ---------- rewards ----------
def reward_table():
    """Points per owner since their last recorded payout."""
    out = {}
    for r in nodes(active_only=False):
        o = out.setdefault(r["owner_address"], {"owner": r["owner_address"], "points": 0, "nodes": 0})
        o["points"] += r["points"]
        o["nodes"] += 1
    paid = {p["owner_address"]: p["s"] for p in query("SELECT owner_address, SUM(points) s FROM network_payouts GROUP BY owner_address")}
    rows = []
    for o in out.values():
        o["unpaid"] = max(0, o["points"] - (paid.get(o["owner"]) or 0))
        rows.append(o)
    return sorted(rows, key=lambda o: -o["unpaid"])


def split_pool(pool_koinu):
    """How a DOGE reward pool would split over unpaid points (shown to the admin before paying)."""
    rows = [r for r in reward_table() if r["unpaid"] > 0]
    total = sum(r["unpaid"] for r in rows)
    if not total:
        return []
    return [{**r, "koinu": pool_koinu * r["unpaid"] // total} for r in rows]


def record_payout(owner, points, koinu, txid=None):
    execute("INSERT INTO network_payouts(owner_address, points, koinu, txid, created_at) VALUES (?,?,?,?,?)",
            (owner, int(points), int(koinu), txid, now()))
