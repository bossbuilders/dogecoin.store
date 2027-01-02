"""Ðnode, phase 1: people connect their own Dogecoin node (and Doginals indexer) to the ecosystem.

How it fits together
  * A node runs the agent (deploy/node/dnode.py). The agent only makes OUTGOING connections to the hub, so the
    owner never opens a port on their router.
  * Pairing: the agent asks for a pairing code, the owner approves it on /network/join by signing with their
    Dogecoin address (ÐWallet or any wallet that signs messages). That address is the node's owner.
    The agent then claims a node token (HMAC, signed with NETWORK_HUB_SECRET) with a secret only it knows.
  * The hub (deploy/network/hub.mjs) holds the agents' long-polls. The store asks nodes through it.
  * Trust: nodes the admin marks "trusted" (the owner's own Mac, for example) are believed on their own. Community
    nodes are only believed when `network_quorum` of them give the same answer, and nodes that fail spot checks
    are left out. If that doesn't happen, the store answers "don't know" and ÐWallet stays in safe mode.
  * Heights: what a node reports is compared with the chain tip from our own node or the explorer (chain.tip_height).
    Impossible heights are dropped, and an indexer that is too far behind isn't asked about Doginals.
  * Points = seconds online at the tip, double with an up-to-date indexer. They measure uptime, not verified work, so
    payouts are paused (`network_payouts_enabled`) until rewards are based on work the store can check.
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

from . import chain, dnode_auth, settings
from .db import execute, now, query
from .doge import is_p2pkh
from .dogecrypto import verify_message

ONLINE_SECS = 180
TIP_REFRESH = 300         # how often the independent chain tip is read (the explorer allows few calls per hour)
TIP_MAX_AGE = 1800        # older than this, the tip is treated as unknown
AHEAD_OK = 30             # blocks a node may be ahead of that tip (it can be a few minutes old) before it's a false report
NODE_LAG_OK = 30          # blocks a node may be behind and still count as synced
PAIR_SECS = 3600
TOKEN_DAYS = 365
NAME_RE = re.compile(r"[^\w .\-']")
PATH_RE = re.compile(r"^/(output/[0-9a-f]{64}:\d{1,5}|inscription/[0-9a-f]{64}i\d{1,6}|content/[0-9a-f]{64}i\d{1,6}|api/v1/(?:drc20/(?:addresses|transfers)|dunes/addresses)/[1-9A-HJ-NP-Za-km-z]{25,40}\?limit=\d{1,4}(?:&cursor=[0-9a-f]{1,240})?|api/v1/address/[1-9A-HJ-NP-Za-km-z]{25,40}/(?:utxos|history)(?:\?limit=\d{1,4})?|api/v1/address-index|pushtx/[0-9a-f]{120,200000}|api/v1/names/(?:addresses/[1-9A-HJ-NP-Za-km-z]{25,40}\?limit=\d{1,4}|[a-z0-9-]{1,63}\.(?:doge|dogecoin))|status|block/\d{1,9}|txchain/[0-9a-f]{64}|blockcount|world/v1/(?:status|places|enterprises|days(?:\?from=\d{1,9})?|address/[1-9A-HJ-NP-Za-km-z]{25,40}|rejected/[0-9a-f]{64}i\d{1,6}|state/(?:meta|exec|col|ent|cit|geo|nonce)/[0-9A-Za-z-]{1,80}))$")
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
def join_message(name, code, public_key=None):
    key = f"\nNode key: {dnode_auth.fingerprint(public_key)}" if public_key else ""
    return f"Add my node to Ðnode.\nNode: {name}\nCode: {code}{key}\nThis address owns the node."


def pairing_key(code):
    r = query("SELECT public_key FROM dnode_enrollments WHERE code=?", (code,), one=True)
    return r["public_key"] if r else None


# ---------- hubs ----------
def hubs():
    """[{id, url (where nodes connect), ask (where the store asks), secret}], this server's own hub first."""
    c = current_app.config
    base = (c.get("PUBLIC_BASE_URL") or "").rstrip("/")
    out = [{"id": "main", "url": (c.get("NETWORK_PUBLIC_HUB_URL") or f"{base}/network/hub").rstrip("/"),
            "ask": c["NETWORK_HUB_URL"] + "/internal/ask", "secret": c.get("NETWORK_HUB_SECRET") or ""}]
    for i, item in enumerate(x.strip() for x in (c.get("NETWORK_EXTRA_HUBS") or "").split(",") if x.strip()):
        url, _, secret = item.partition("|")
        if url.startswith(("https://", "http://127.0.0.1")) and len(secret) >= 16:
            out.append({"id": f"hub{i + 2}", "url": url.rstrip("/"), "ask": url.rstrip("/") + "/internal/ask", "secret": secret})
    return out


def node_keys():
    """Public keys of active nodes, for the hubs."""
    return {r["public_id"]: r["public_key"] for r in query(
        "SELECT n.public_id, i.public_key FROM network_nodes n JOIN dnode_identities i ON i.node_id=n.id WHERE n.status='active'")}


def directory():
    """The public list of hubs and nodes, signed so an agent can trust a copy from anywhere."""
    from .ed25519 import ed_sign
    body = {"v": 1, "at": now(), "hubs": [h["url"] for h in hubs()], "nodes": [public_node(r) for r in nodes()][:500]}
    text = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    seed = current_app.config.get("NETWORK_DIRECTORY_KEY") or ""
    sig = ed_sign(bytes.fromhex(seed), b"Dnode-Directory-v1\n" + text.encode()).hex() if re.fullmatch(r"[0-9a-f]{64}", seed) else None
    return {"directory": text, "signature": sig, "key": directory_key()}


def directory_key():
    from .ed25519 import ed_public
    seed = current_app.config.get("NETWORK_DIRECTORY_KEY") or ""
    return ed_public(bytes.fromhex(seed)).hex() if re.fullmatch(r"[0-9a-f]{64}", seed) else None


# ---------- contributed resources ----------
OFFER = {"cpu": (0, 1024), "ram_mb": (0, 4_194_304), "storage_gb": (0, 1_000_000), "bandwidth_gb_day": (0, 100_000), "gpu": (0, 64)}


MEDIA_URL_RE = re.compile(r"wss://[A-Za-z0-9.-]{1,190}(:\d{2,5})?(/[A-Za-z0-9/_-]{0,60})?")


def save_offer(node, offer, hardware):
    """What the operator chose to share. Never more than the machine says it has; nothing is shared by default."""
    offer, hardware = offer if isinstance(offer, dict) else {}, hardware if isinstance(hardware, dict) else {}
    num = lambda v: v if isinstance(v, int) and not isinstance(v, bool) else 0
    clean = {k: min(max(num(offer.get(k)), lo), hi) for k, (lo, hi) in OFFER.items()}
    has = {"cpu": num(hardware.get("cpu")), "ram_mb": num(hardware.get("ram_mb")), "gpu": len(hardware.get("gpus") or []) if isinstance(hardware.get("gpus"), list) else 0}
    for k, v in has.items():
        clean[k] = min(clean[k], max(v, 0))
    clean["media"] = offer.get("media") is True                    # carries ÐMedia calls; used only if the node is trusted
    # Where the node answers as a ÐMedia coordinator (optional). Leads to the owner's computer, so it only ever goes in
    # the members list (trusted Ðnodes and LiveÐ), never in a public one.
    url = offer.get("media_url")
    if clean["media"] and isinstance(url, str) and MEDIA_URL_RE.fullmatch(url):
        clean["media_url"] = url
    clean["kinds"] = sorted({str(k)[:40] for k in offer.get("kinds") or [] if isinstance(k, str)})[:20] if isinstance(offer.get("kinds"), list) else []
    hw = json.dumps(hardware)[:4000]
    execute("INSERT INTO dnode_offers(node_id, offer, hardware, updated_at) VALUES (?,?,?,?) "
            "ON CONFLICT(node_id) DO UPDATE SET offer=excluded.offer, hardware=excluded.hardware, updated_at=excluded.updated_at",
            (node["id"], json.dumps(clean), hw if len(json.dumps(hardware)) <= 4000 else "{}", now()))
    return clean


def offer(node_id):
    r = query("SELECT offer FROM dnode_offers WHERE node_id=?", (node_id,), one=True)
    return json.loads(r["offer"]) if r else {}


def media_nodes(members=False):
    """Trusted, active nodes whose owner turned on the media role, for ÐMedia coordinators.
    privateRooms only for nodes listed in NETWORK_MEDIA_PRIVATE_NODES (for now: the owner's own Mac).
    members=True adds anchorUrl, where a node answers as a coordinator. That address leads to the owner's own
    computer, so it is never in the public list: only trusted Ðnodes and registered apps (LiveÐ) get it."""
    allowed = {x.strip() for x in (current_app.config.get("NETWORK_MEDIA_PRIVATE_NODES") or "").split(",") if x.strip()}
    rows = query("SELECT n.id, n.public_id, i.public_key FROM network_nodes n JOIN dnode_identities i ON i.node_id=n.id "
                 "WHERE n.status='active' AND n.trusted=1 ORDER BY n.public_id")
    out = []
    for r in rows:
        o = offer(r["id"])
        if not o.get("media") or paused(r):
            continue
        item = {"id": r["public_id"], "publicKey": r["public_key"], "privateRooms": r["public_id"] in allowed}
        if members and o.get("media_url"):
            item["anchorUrl"] = o["media_url"]
        out.append(item)
    return out[:500]


def media_apps():
    """Apps whose passes ÐMedia honours (public keys only), and that may fetch the members list:
    NETWORK_MEDIA_APPS = "id:hexkey,id:hexkey". No webhook secret ever goes in here."""
    out = []
    for item in (current_app.config.get("NETWORK_MEDIA_APPS") or "").split(","):
        app_id, _, key = item.strip().partition(":")
        if re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,31}", app_id) and re.fullmatch(r"[0-9a-f]{64}", key):
            out.append({"id": app_id, "publicKey": key})
    return out


def _signed(prefix, body):
    from .ed25519 import ed_sign
    text = json.dumps(body, sort_keys=True, separators=(",", ":"))
    seed = current_app.config.get("NETWORK_DIRECTORY_KEY") or ""
    sig = ed_sign(bytes.fromhex(seed), prefix.encode() + text.encode()).hex() if re.fullmatch(r"[0-9a-f]{64}", seed) else None
    return {"directory": text, "signature": sig, "key": directory_key()}


def media_directory():
    """The public media node list, signed with the directory key ("Dnode-Media-v1\n" + text). No addresses."""
    return _signed("Dnode-Media-v1\n", {"v": 1, "at": now(), "nodes": media_nodes()})


def media_members_directory():
    """The members list: also coordinator addresses and app keys. Signed with a different prefix
    ("Dnode-Media-Members-v1\n"), so the public list can never be passed off as this one."""
    return _signed("Dnode-Media-Members-v1\n", {"v": 1, "at": now(), "nodes": media_nodes(members=True), "apps": media_apps()})


def withdraw(node):
    """The operator leaves: the hubs drop the node within 15 seconds and its key stops working."""
    execute("UPDATE network_nodes SET status='withdrawn', trusted=0 WHERE id=?", (node["id"],))
    execute("DELETE FROM dnode_offers WHERE node_id=?", (node["id"],))


def clean_name(name):
    return NAME_RE.sub("", str(name or ""))[:40].strip() or "Doge node"


def start_pairing(name, secret_hash, os_name="", version="", public_key=None, proof=None):
    if public_key is not None:
        from .ed25519 import ed_verify
        try:
            ok = dnode_auth.valid_public_key(public_key) and ed_verify(
                bytes.fromhex(public_key), f"Dnode-Enroll-v1\n{secret_hash}".encode(), base64.b64decode(str(proof or ""), validate=True))
        except ValueError:
            ok = False
        if not ok:
            raise NetworkError("The node couldn't prove it holds its key.")
        if query("SELECT 1 FROM dnode_identities WHERE public_key=?", (public_key,), one=True):
            raise NetworkError("That node key is already in use.")
    if not re.fullmatch(r"[0-9a-f]{64}", str(secret_hash or "")):
        raise NetworkError("Bad pairing request.")
    code = "-".join(secrets.token_hex(2).upper() for _ in range(3))
    execute("INSERT INTO network_pairings(code, secret_hash, name, os, version, created_at, expires_at) VALUES (?,?,?,?,?,?,?)",
            (code, secret_hash, clean_name(name), str(os_name)[:20], str(version)[:20], now(), now() + PAIR_SECS))
    if public_key:
        execute("INSERT INTO dnode_enrollments(code, public_key) VALUES (?,?)", (code, public_key))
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
    key = pairing_key(p["code"])
    if not is_p2pkh(address) or not verify_message(address, join_message(p["name"], p["code"], key), str(signature or "").strip()):
        raise NetworkError("That signature doesn't match. Sign the exact message with your Dogecoin address.")
    if key and query("SELECT 1 FROM dnode_identities WHERE public_key=?", (key,), one=True):
        raise NetworkError("That node key is already in use.")
    pid = "n" + secrets.token_hex(6)
    nid = execute("INSERT INTO network_nodes(public_id, owner_address, name, os, version, created_at) VALUES (?,?,?,?,?,?)",
                  (pid, address, p["name"], p["os"], p["version"], now())).lastrowid
    if key:
        execute("INSERT INTO dnode_identities(node_id, public_key, created_at) VALUES (?,?,?)", (nid, key, now()))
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
    # a node with its own key signs its messages and never gets a token
    token = None if pairing_key(p["code"]) else issue_token(n["public_id"])
    return {"node": n["public_id"], "token": token, "owner": n["owner_address"], "directory_key": directory_key()}


# ---------- chain tip ----------
def _state(key):
    return query("SELECT value, updated_at FROM network_state WHERE key=?", (key,), one=True)


def _set_state(key, value):
    execute("INSERT INTO network_state(key, value, updated_at) VALUES (?,?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at", (key, value, now()))


def chain_tip():
    """The last independently read chain height, or None if it's missing or too old."""
    r = _state("tip")
    return r["value"] if r and now() - r["updated_at"] <= TIP_MAX_AGE else None


def refresh_tip():
    """Read the tip at most every TIP_REFRESH seconds, whether or not the last try worked."""
    last = _state("tip_tried")
    if last and 0 <= now() - last["updated_at"] < TIP_REFRESH:      # (a clock set back doesn't block it)
        return
    _set_state("tip_tried", None)
    try:
        h = chain.tip_height()
    except chain.ChainError as e:
        current_app.logger.warning("Ðnode: chain tip unknown (%s)", e)
        return
    if h > 0:
        _set_state("tip", h)


def _height(v, tip):
    """A reported height, or None if it isn't a number or can't be true."""
    if isinstance(v, bool) or not isinstance(v, int) or v < 0 or (tip is not None and v > tip + AHEAD_OK):
        return None
    return v


def index_lag(r):
    """Blocks this node's indexer is behind, or None if we can't tell. Without an independent tip, only a trusted
    node's own Dogecoin node may say where the tip is."""
    tip = chain_tip()
    if r["index_height"] is None or (tip is None and not (r["trusted"] and r["height"] is not None)):
        return None
    return max(0, max(tip or 0, r["height"] or 0) - r["index_height"])


def kind_allowed(r):
    """ÐAWG is on trial: its answers aren't used, not even from a trusted node, until the owner switches them on."""
    return r["software"] != "dawg" or settings.get("network_dawg_ok")


def index_ready(r):
    """This node's indexer answers, is a kind we rely on, and is close enough to the tip to be asked about Doginals."""
    lag = index_lag(r) if r["indexer"] and kind_allowed(r) else None
    return lag is not None and lag <= settings.get("network_max_index_lag")


# ---------- nodes ----------
def online(r, at=None):
    return r["status"] == "active" and r["last_seen"] is not None and (at or now()) - r["last_seen"] < ONLINE_SECS


def paused(r):
    p = query("SELECT paused FROM dnode_presence WHERE node_id=?", (r["id"],), one=True)
    return bool(p and p["paused"])


def reliable(r):
    """Leave out community nodes that fail spot checks (needs a few checks before judging)."""
    total = r["checks_ok"] + r["checks_bad"]
    return r["trusted"] or total < 5 or r["checks_bad"] / total < 0.1


HOME_NAME = re.compile(r"\.(local|lan|home|internal|localdomain)$", re.I)


def public_node(r):
    """What anyone may see. Not the owner's address, not even shortened (its ends are enough to find it on the blockchain), and
    not a computer's own name, which agents before 1.6.1 sent when nobody picked one."""
    return {"id": r["public_id"], "name": "Doge node" if HOME_NAME.search(r["name"] or "") else r["name"], "os": r["os"], "online": online(r), "height": r["height"],
            "indexer": index_ready(r), "trusted": bool(r["trusted"]), "since": r["created_at"]}


def nodes(active_only=True):
    sql = "SELECT * FROM network_nodes" + (" WHERE status='active'" if active_only else "") + " ORDER BY trusted DESC, points DESC"
    return query(sql)


def stats():
    rows = nodes()
    on = [r for r in rows if online(r)]
    return {"nodes": len(rows), "online": len(on), "indexers": sum(1 for r in on if index_ready(r)),
            "height": max((r["height"] or 0 for r in on), default=None)}


def sync(report, hub="main"):
    """Hub -> store: who is connected and what they report. Returns the ids of removed nodes (the hub refuses them)."""
    t = now()
    refresh_tip()
    tip = chain_tip()
    for pid, info in (report or {}).items():
        r = query("SELECT * FROM network_nodes WHERE public_id=? AND status='active'", (str(pid),), one=True)
        if not r or not isinstance(info, dict):
            continue
        gap = t - r["last_seen"] if r["last_seen"] else 0
        h, ih = _height(info.get("height"), tip), _height(info.get("index_height"), tip)
        paused = info.get("paused") is True
        idx = bool(info.get("indexer")) and not paused
        kind = info.get("software") if info.get("software") in ("dawg", "ord") else ""
        execute("INSERT INTO dnode_presence(node_id, hub, paused, at) VALUES (?,?,?,?) ON CONFLICT(node_id) DO UPDATE SET "
                "hub=excluded.hub, paused=excluded.paused, at=excluded.at", (r["id"], hub, int(paused), t))
        new = {**dict(r), "height": h, "index_height": ih, "indexer": int(idx), "software": kind}
        # points = seconds online at the tip (x2 with an up-to-date indexer). No independent tip = nothing to compare with = no points.
        synced = tip is not None and h is not None and tip - h <= NODE_LAG_OK
        earned = gap * (2 if index_ready(new) else 1) if synced and not paused and 0 < gap < ONLINE_SECS and reliable(r) else 0
        execute("UPDATE network_nodes SET last_seen=?, height=?, index_height=?, indexer=?, software=?, version=?, points=points+? WHERE id=?",
                (t, h, ih, int(idx), kind, str(info.get("version") or r["version"])[:20], earned, r["id"]))
    return [r["public_id"] for r in query("SELECT public_id FROM network_nodes WHERE status!='active'")]


# ---------- asking nodes ----------
def _hub_ask(node_ids, path, timeout_ms=4000):
    """Ask each node through the hub it was last seen on."""
    at = {r["public_id"]: r["hub"] for r in query("SELECT n.public_id, p.hub FROM dnode_presence p JOIN network_nodes n ON n.id=p.node_id")}
    out = {}
    for h in hubs():
        mine = [n for n in node_ids if at.get(n, "main") == h["id"]]
        if not mine:
            continue
        body = json.dumps({"nodes": mine, "path": path, "timeout_ms": timeout_ms, "ts": int(time.time())}).encode()
        sig = hmac.new(h["secret"].encode(), body, hashlib.sha256).hexdigest()
        try:
            r = requests.post(h["ask"], data=body, timeout=timeout_ms / 1000 + 2, allow_redirects=False,
                              headers={"Content-Type": "application/json", "X-Hub-Signature": sig})
            got = r.json().get("replies", {}) if r.status_code == 200 else {}
        except (requests.RequestException, ValueError, AttributeError):
            continue
        out.update({k: v for k, v in got.items() if k in mine} if isinstance(got, dict) else {})
    return out


def _decode(rep):
    """A node's reply -> (status, content_type, bytes) or None."""
    if not isinstance(rep, dict) or not isinstance(rep.get("status"), int):
        return None
    try:
        body = base64.b64decode(rep.get("body") or "")
    except ValueError:
        return None
    return rep["status"], str(rep.get("ctype") or "").split(";")[0].strip().lower(), body


def _meaning(path, got, tokens=True):
    """What an answer says, so different indexers that agree count as agreeing. With tokens=False, only what every kind of
    indexer knows about a coin."""
    if got[0] == 200 and path.startswith(("/output/", "/inscription/")):
        try:
            d = json.loads(got[2])
            if path.startswith("/output/"):
                said = [sorted(d["inscriptions"]), d.get("value"), d.get("spent")]
                if tokens:
                    said += [d.get("runes"), d["drc20_transfers"]] if "drc20_transfers" in d else ["tokens not followed"]
            else:
                said = [d.get("id"), d.get("number"), d.get("satpoint"), d.get("value"), d.get("content_type")]
            return json.dumps([200, said], sort_keys=True)
        except (ValueError, KeyError, TypeError):
            pass
    return f"{got[0]} {got[1]} {hashlib.sha256(got[2]).hexdigest()}"


def _elect(path, answers, need):
    """The answer at least `need` nodes, and more than half, agree on; None otherwise."""
    for tokens in (True, False):
        votes = {}
        for got in answers:
            votes.setdefault(_meaning(path, got, tokens), []).append(got)
        best = max(votes.values(), key=len, default=[])
        if len(best) >= need and len(best) > len(answers) / 2:
            if tokens:
                return best[0]
            # They agree on the Doginals but not on tokens: pass on an answer that doesn't claim to know about tokens.
            plain = [g for g in best if b"drc20_transfers" not in g[2]]
            return plain[0] if plain else None
    return None


def ask(path):
    """Ask the network. Returns (status, content_type, bytes) that a trusted node gave, or that enough community nodes
    agree on; None otherwise."""
    if not PATH_RE.match(path) or path.startswith(("/block/", "/txchain/")) or not current_app.config.get("NETWORK_HUB_SECRET"):
        return None
    if not path.startswith(("/api/", "/status")):   # those change with every block, so honest nodes can differ for a moment
        _recent_paths.append(path)
    rows = [r for r in nodes() if online(r) and index_ready(r)]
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
    return _elect(path, [g for g in map(_decode, replies.values()) if g and g[0] in (200, 404)], need)


# ---------- wallet data: an address's coins and history, and sending signed payments (ÐAWG's address index) ----------
def _wallet_meaning(got):
    """Two nodes agree on an address when they list the same coins (or the same history), whatever the moment's
    confirmation counts."""
    try:
        d = json.loads(got[2])
        if "utxos" in d:
            return json.dumps([got[0], sorted((u["txid"], u["vout"], u["value"], u["height"]) for u in d["utxos"]), d.get("more")])
        if "history" in d:
            return json.dumps([got[0], [(x["txid"], x["height"], x["delta"]) for x in d["history"]]])
    except (ValueError, KeyError, TypeError):
        pass
    return f"{got[0]} {hashlib.sha256(got[2]).hexdigest()}"


def ask_wallet(path, trusted_only=False):
    """An address's coins or history from the network: a trusted node's answer, or what enough community nodes agree on.
    (status, content_type, bytes) or None. Nodes refuse by themselves while their address index is behind."""
    if not PATH_RE.match(path) or not path.startswith("/api/v1/address/") or not current_app.config.get("NETWORK_HUB_SECRET"):
        return None
    rows = [r for r in nodes() if online(r) and r["indexer"]]
    trusted = [r["public_id"] for r in rows if r["trusted"]]
    if trusted:
        replies = _hub_ask(trusted, path, timeout_ms=6000)
        for pid in trusted:
            got = _decode(replies.get(pid))
            if got and got[0] == 200:
                return got
    if trusted_only:
        return None
    community = [r["public_id"] for r in rows if not r["trusted"] and reliable(r)]
    need = max(2, settings.get("network_quorum"))
    if len(community) < need:
        return None
    secrets.SystemRandom().shuffle(community)
    answers = [g for g in map(_decode, _hub_ask(community[:max(need + 2, 5)], path, timeout_ms=6000).values()) if g and g[0] == 200]
    votes = {}
    for g in answers:
        votes.setdefault(_wallet_meaning(g), []).append(g)
    best = max(votes.values(), key=len, default=[])
    return best[0] if len(best) >= need and len(best) > len(answers) / 2 else None


def push(raw_hex):
    """Send a signed transaction through nodes whose owners allow it (trusted ones first). Returns ("sent", txid),
    ("refused", Core's reason) or None when no node could take it."""
    path = "/pushtx/" + raw_hex.lower()
    if not PATH_RE.match(path) or not current_app.config.get("NETWORK_HUB_SECRET"):
        return None
    rows = [r for r in nodes() if online(r)]
    order = [r["public_id"] for r in rows if r["trusted"]] + [r["public_id"] for r in rows if not r["trusted"] and reliable(r)][:5]
    refused = None
    for pid in order:
        got = _decode(_hub_ask([pid], path, timeout_ms=8000).get(pid))
        if not got:
            continue
        try:
            d = json.loads(got[2])
        except ValueError:
            continue
        if got[0] == 200 and isinstance(d.get("txid"), str) and re.fullmatch(r"[0-9a-f]{64}", d["txid"]):
            return "sent", d["txid"]
        if got[0] == 400:
            refused = str(d.get("error") or "refused")[:300]
    return ("refused", refused) if refused else None


def check_nodes():
    """Spot checks: ask every community indexer a recent question and compare with a trusted node's answer."""
    rows = [r for r in nodes() if online(r) and index_ready(r)]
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
    want = _meaning(path, ref, tokens=False)
    replies = _hub_ask([r["public_id"] for r in community], path)
    for r in community:
        got = _decode(replies.get(r["public_id"]))
        ok = bool(got) and _meaning(path, got, tokens=False) == want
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
    if not settings.get("network_payouts_enabled"):
        raise NetworkError("Payouts are paused until rewards are based on verified work.")
    execute("INSERT INTO network_payouts(owner_address, points, koinu, txid, created_at) VALUES (?,?,?,?,?)",
            (owner, int(points), int(koinu), txid, now()))
