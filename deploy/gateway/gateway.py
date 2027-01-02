#!/usr/bin/env python3
"""ÐWeb gateway: shows websites written on Dogecoin in any ordinary browser. One file, Python 3.9+, nothing to install.

    python3 gateway.py --conf ~/.dogecoin/dogecoin.conf --base sites.example --port 8095

It reads from YOUR Dogecoin node (txindex=1). Other ÐWeb gateways can be named with --peer as a backup: they're never
trusted, because every transaction must hash to its id and every file to the hash in the site's own list. No other service
is used. It holds no keys, and it can't change a site or move coins.

A site's address is its code: the last transaction id of its file list, written in base32.
    https://CODE.sites.example/       with a wildcard name and certificate: every site has its own web address
    https://sites.example/s/CODE/     without one: only links that are relative work
With --names, the address of YOUR ÐAWG (0.5 or newer), .doge and .dogecoin names open too:
    https://maria.doge.sites.example/ and https://sites.example/s/maria.doge/
(the first form also needs wildcard certificates for *.doge.sites.example and *.dogecoin.sites.example.)
With --orders FOLDER it also takes orders for shops written on Dogecoin. They're locked by the customer's browser and only the
shop's owner can read them; this computer keeps them for 60 days and passes a copy to each --peer.
Put a normal web server (nginx, Caddy) in front of it for HTTPS. By itself it listens on this computer only.
"""
import argparse
import base64
import collections
import http.client
import http.server
import json
import os
import re
import threading
import time
import urllib.parse
# --- onchain (identical in store/onchain.py and deploy/node/dnode.py; a test compares them) ---
import hashlib as _h

ASSET_MAX_CHUNKS = 200


def dsha(b):
    return _h.sha256(_h.sha256(b).digest()).digest()


def _varint(b, i):
    if i >= len(b):
        raise ValueError("cut short")
    n = b[i]
    if n < 253:
        return n, i + 1
    size = {253: 2, 254: 4, 255: 8}[n]
    if i + 1 + size > len(b):
        raise ValueError("cut short")
    return int.from_bytes(b[i + 1:i + 1 + size], "little"), i + 1 + size


def parse_tx(b, i=0, witness=False):
    """One transaction at offset i. Returns (inputs [(txid, vout, script)], number of outputs, end)."""
    start = i
    i += 4
    n, i = _varint(b, i)
    wit = False
    if n == 0 and witness:                       # only a merge-mined parent coinbase can look like this
        if b[i:i + 1] != b"\x01":
            raise ValueError("bad transaction")
        wit, (n, i) = True, _varint(b, i + 1)
    if not 0 < n <= 20000:
        raise ValueError("bad transaction")
    vin = []
    for _ in range(n):
        txid, vout = b[i:i + 32][::-1].hex(), int.from_bytes(b[i + 32:i + 36], "little")
        size, i = _varint(b, i + 36)
        vin.append((txid, vout, b[i:i + size]))
        i += size + 4
    outs, i = _varint(b, i)
    if not 0 < outs <= 20000:
        raise ValueError("bad transaction")
    for _ in range(outs):
        size, i = _varint(b, i + 8)
        i += size
    if wit:
        for _ in range(n):
            items, i = _varint(b, i)
            for _ in range(min(items, 20000)):
                size, i = _varint(b, i)
                i += size
    i += 4
    if i > len(b) or i - start < 60:
        raise ValueError("cut short")
    return vin, outs, i


def read_block(raw, want_hash):
    """The transaction ids of a raw block, after checking the header hashes to `want_hash` and commits to every one of
    them. Merge-mining data is skipped, not judged: proof of work is the Dogecoin node's job."""
    if len(raw) < 141 or dsha(raw[:80])[::-1].hex() != want_hash:
        raise ValueError("not that block")
    i = 80
    if int.from_bytes(raw[:4], "little") & 0x100:
        _, _, i = parse_tx(raw, i, witness=True)
        i += 32
        for _ in range(2):
            n, i = _varint(raw, i)
            i += 32 * n + 4
        i += 80
    n, i = _varint(raw, i)
    if not 0 < n <= 20000:
        raise ValueError("bad block")
    ids = []
    for _ in range(n):
        _, _, end = parse_tx(raw, i)
        ids.append(dsha(raw[i:end]))
        i = end
    if i != len(raw) or len(set(ids)) != len(ids):
        raise ValueError("bad block")
    level = ids
    while len(level) > 1:
        if len(level) % 2:
            level = level + [level[-1]]
        level = [dsha(level[k] + level[k + 1]) for k in range(0, len(level), 2)]
    if level[0] != raw[36:68]:
        raise ValueError("transactions don't match the header")
    return [t[::-1].hex() for t in ids]


def _pushes(s):
    out, i = [], 0
    while i < len(s):
        op, i = s[i], i + 1
        if op == 0:
            size = 0
        elif 0x51 <= op <= 0x60:
            out.append(bytes([op - 0x50]))
            continue
        elif op < 0x4c:
            size = op
        elif op in (0x4c, 0x4d):
            w = op - 0x4b
            size, i = int.from_bytes(s[i:i + w], "little"), i + w
        else:
            raise ValueError("not an inscription")
        if i + size > len(s):
            raise ValueError("not an inscription")
        out.append(s[i:i + size])
        i += size
    return out


def read_inscription(iid, get_raw, max_txs=420):
    """Rebuild one inscription from raw transactions. get_raw(txid) may be anyone: each answer is hashed.
    Returns (content type, bytes, [txids, first to last])."""
    m = re.fullmatch(r"([0-9a-f]{64})i0", str(iid))
    if not m:
        raise ValueError("not an inscription id")
    txid, parts, ids = m[1], [], []
    while True:
        raw = get_raw(txid)
        if not raw or dsha(raw)[::-1].hex() != txid:
            raise ValueError(f"transaction {txid[:12]} is missing or wrong")
        vin, _, end = parse_tx(raw)
        if end != len(raw):
            raise ValueError("bad transaction")
        items = _pushes(vin[0][2])[:-2]            # the last two are the signature and the lock script
        parts.insert(0, items)
        ids.insert(0, txid)
        if items and items[0] == b"ord":
            break
        if not items or len(ids) > max_txs:
            raise ValueError("not an inscription")
        txid = vin[0][0]
    flat = [p for piece in parts for p in piece]
    if len(flat) < 5 or len(flat) % 2 == 0:
        raise ValueError("not an inscription")
    count, body = int.from_bytes(flat[1], "little"), flat[3:]
    if count != len(body) // 2 or [int.from_bytes(x, "little") for x in body[::2]] != list(range(count - 1, -1, -1)):
        raise ValueError("parts are missing or out of order")
    return flat[2].decode("utf-8", "replace"), b"".join(body[1::2]), ids


def asset_root(hashes):
    """Merkle root over the parts' SHA-256 hashes (an odd one moves up unchanged)."""
    level = [bytes.fromhex(x) for x in hashes]
    while len(level) > 1:
        level = [_h.sha256(b"\x01" + level[k] + level[k + 1]).digest() if k + 1 < len(level) else level[k] for k in range(0, len(level), 2)]
    return level[0].hex()


def read_manifest(data):
    """Check an asset manifest (version 1) and return it. Raises ValueError with the reason."""
    if len(data) > 100_000:
        raise ValueError("manifest too big")
    m = json.loads(data)
    hx = lambda v: isinstance(v, str) and re.fullmatch(r"[0-9a-f]{64}", v)
    num = lambda v: isinstance(v, int) and not isinstance(v, bool) and v > 0
    if not isinstance(m, dict) or m.get("p") != "dnode" or m.get("op") != "asset" or m.get("v") != 1 or m.get("network") != "dogecoin":
        raise ValueError("not a Dnode asset manifest")
    chunks = m.get("chunks")
    if not isinstance(chunks, list) or not 0 < len(chunks) <= ASSET_MAX_CHUNKS or not num(m.get("size")) or not hx(m.get("sha256")):
        raise ValueError("bad manifest")
    for c in chunks:
        if not isinstance(c, dict) or not re.fullmatch(r"[0-9a-f]{64}i0", str(c.get("id"))) or not hx(c.get("sha256")) or not num(c.get("size")):
            raise ValueError("bad manifest")
    if len({c["id"] for c in chunks}) != len(chunks) or sum(c["size"] for c in chunks) != m["size"] or m.get("root") != asset_root([c["sha256"] for c in chunks]):
        raise ValueError("the manifest doesn't add up")
    if not all(isinstance(m.get(k, ""), str) and len(m.get(k, "")) <= 200 for k in ("name", "type", "mime")):
        raise ValueError("bad manifest")
    return m


def rebuild_asset(manifest_id, get_raw, progress=lambda done, total: None):
    """The whole file, from transactions alone: manifest, then every part in order, each checked, then the full hash.
    Returns (manifest, bytes)."""
    _, data, _ = read_inscription(manifest_id, get_raw)
    m = read_manifest(data)
    out = []
    for k, c in enumerate(m["chunks"]):
        _, part, _ = read_inscription(c["id"], get_raw)
        if len(part) != c["size"] or _h.sha256(part).hexdigest() != c["sha256"]:
            raise ValueError(f"part {k + 1} doesn't match its hash")
        out.append(part)
        progress(k + 1, len(m["chunks"]))
    whole = b"".join(out)
    if _h.sha256(whole).hexdigest() != m["sha256"]:
        raise ValueError("the file doesn't match its hash")
    return m, whole

def tx_chain(txid, rpc, most=420):
    """An inscription's raw transactions, last to first, read from a Dogecoin node (txindex=1). None if it has none."""
    out, size, height, t = [], 0, None, txid
    while len(out) <= most and size < 3_000_000:
        d = rpc("getrawtransaction", [t, 1])
        if not isinstance(d, dict) or not isinstance(d.get("hex"), str):
            return None
        if not out and d.get("blockhash"):
            b = rpc("getblockheader", [d["blockhash"]])
            height = b.get("height") if isinstance(b, dict) else None
        out.append(d["hex"])
        size += len(d["hex"])
        try:
            vin, _, _ = parse_tx(bytes.fromhex(d["hex"]))
            items = _pushes(vin[0][2])[:-2]
        except (ValueError, IndexError):
            break
        if not items or items[0] == b"ord":
            break
        t = vin[0][0]
    return {"txs": out, "height": height}
# --- end onchain ---

VERSION = "0.1.0"
FILES_MOST, SITE_MOST = 500, 20_000_000
CODE = r"[a-z2-7]{52}"
TYPES = re.compile(r"(text/(html|css|javascript|plain|markdown|csv|xml)|application/(javascript|json|manifest\+json|pdf|wasm|xml|rss\+xml|atom\+xml)"
                   r"|image/(png|jpeg|gif|webp|avif|svg\+xml|x-icon|vnd\.microsoft\.icon)|font/(woff2?|ttf|otf)|audio/[a-z0-9.+-]{1,40}|video/[a-z0-9.+-]{1,40}"
                   r"|model/(gltf-binary|gltf\+json))(; ?charset=utf-8)?", re.I)


# --- dweb format (the same rules as store/static/wallet/dweb.js; tests/vectors/dweb.json checks both) ---
def path_ok(p):
    return (isinstance(p, str) and p.startswith("/") and len(p.encode("utf-8", "surrogatepass")) <= 256
            and not re.search(r"[\s?#%\\\x00-\x20\x7f-\x9f\ud800-\udfff]", p) and not any(x in (".", "..") for x in p.split("/")) and "//" not in p)


def read_site(data):
    """A site's file list (ÐWeb version 1), checked. Raises ValueError with the reason."""
    if len(data) > 200_000:
        raise ValueError("the file list is too big")
    try:
        m = json.loads(data.decode("utf-8"), object_pairs_hook=_once)
    except (UnicodeDecodeError, RecursionError, json.JSONDecodeError):
        raise ValueError("not a site")
    if not isinstance(m, dict) or m.get("p") != "dweb":
        raise ValueError("not a site")
    if type(m.get("v")) is not int or m["v"] != 1:
        raise ValueError("a newer kind of site than this gateway knows")
    files, sums = m.get("map"), m.get("sha256")
    if not isinstance(files, dict) or not 0 < len(files) <= FILES_MOST or not isinstance(sums, dict) or set(sums) != set(files):
        raise ValueError("bad file list")
    for p, i in files.items():
        if not path_ok(p) or not isinstance(i, str) or not re.fullmatch(r"[0-9a-f]{64}i0", i) or not isinstance(sums[p], str) or not re.fullmatch(r"[0-9a-f]{64}", sums[p]):
            raise ValueError("bad file list")
    if not path_ok(m.get("entry")) or m["entry"] not in files:
        raise ValueError("no first page")
    if "title" in m and not (isinstance(m["title"], str) and len(m["title"]) <= 100):
        raise ValueError("bad title")
    if "prev" in m and not (isinstance(m["prev"], str) and re.fullmatch(r"[0-9a-f]{64}i0", m["prev"])):
        raise ValueError("bad earlier version")
    return m


def _once(pairs):
    d = dict(pairs)
    if len(d) != len(pairs):
        raise ValueError("a name is in the file list twice")
    return d


def find(m, path):
    """(the file that answers a path, or None; where to send the visitor instead, or None)."""
    files = m["map"]
    if path == "/":
        return m["entry"], None
    bare = path.rstrip("/")
    if path in files:
        return path, None
    if bare + "/index.html" in files:
        return (bare + "/index.html", None) if path.endswith("/") else (None, bare + "/")
    if path.endswith("/") and (bare in files or bare + ".html" in files):
        return None, bare
    return (bare + ".html", None) if bare + ".html" in files else (None, None)


def to_code(iid):
    return base64.b32encode(bytes.fromhex(iid[:64])).decode().rstrip("=").lower()


def from_code(code):
    raw = base64.b32decode(code.upper() + "====")
    if to_code(raw.hex()) != code:                 # one site, one address
        raise ValueError("not a site code")
    return raw.hex() + "i0"
# --- end dweb format ---


class NotFound(Exception):
    pass


class Down(Exception):
    """Can't tell right now. Never shown as "no such site"."""


class Node:
    """The owner's own Dogecoin node."""
    def __init__(self, conf):
        c = {}
        for line in open(conf, encoding="utf-8"):
            k, eq, v = line.split("#")[0].strip().partition("=")
            if eq:
                c.setdefault(k.strip(), v.strip())
        self.host, _, port = (c.get("rpcconnect") or "127.0.0.1").partition(":")
        self.port = int(c.get("rpcport") or port or 22555)
        user, pw = c.get("rpcuser"), c.get("rpcpassword")
        self.cookie = None if user else os.path.join(c.get("datadir") or os.path.dirname(os.path.abspath(conf)), ".cookie")
        self.auth = f"{user}:{pw}" if user else None
        self.gate = threading.Semaphore(3)

    def call(self, method, params):
        try:
            auth = self.auth or open(self.cookie, encoding="utf-8").read().strip()
            with self.gate:
                h = http.client.HTTPConnection(self.host, self.port, timeout=30)
                try:
                    h.request("POST", "/", json.dumps({"id": 1, "method": method, "params": params}),
                              {"Authorization": "Basic " + base64.b64encode(auth.encode()).decode(), "Content-Type": "application/json"})
                    r = h.getresponse()
                    body = r.read(40_000_000)
                finally:
                    h.close()
            d = json.loads(body)
        except (OSError, ValueError, http.client.HTTPException) as e:
            raise Down(f"the Dogecoin node isn't answering ({e.__class__.__name__})")
        if d.get("error"):
            if d["error"].get("code") == -5:
                raise NotFound()
            raise Down("the Dogecoin node isn't ready")
        return d["result"]


class Chain:
    """Raw transactions, from the own node first and then from other gateways. Whoever answers, the hash decides."""
    def __init__(self, node, peers):
        self.node, self.peers = node, peers

    def tx(self, txid, ask_peers=True):
        """(raw bytes, confirmed: True / False / None when only a peer said so)."""
        why = Down("no source answered")
        if self.node:
            try:
                d = self.node.call("getrawtransaction", [txid, 1])
                raw = bytes.fromhex(d["hex"])
                if dsha(raw)[::-1].hex() == txid:
                    return raw, (d.get("confirmations") or 0) > 0
            except (NotFound, Down) as e:
                why = e
            except (KeyError, TypeError, ValueError):
                pass
        missing = 0
        for url in self.peers if ask_peers else ():
            u = urllib.parse.urlsplit(url)
            try:
                kind = http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection
                h = kind(u.hostname, u.port, timeout=15)
                try:
                    h.request("GET", f"{u.path.rstrip('/')}/.dweb/tx/{txid}")
                    r = h.getresponse()
                    raw = r.read(400_001)
                finally:
                    h.close()
                if r.status == 200 and dsha(raw)[::-1].hex() == txid:
                    return raw, None
                missing += r.status == 404
            except (OSError, http.client.HTTPException):
                pass
        if isinstance(why, NotFound) and self.peers and ask_peers and missing < len(self.peers):
            why = Down("not every source answered")
        raise why


class Store:
    """Finished files, kept on disk by id so a site opens fast and still opens when the node is away. Checked when read."""
    def __init__(self, folder, most):
        self.dir, self.most, self.lock = folder, most, threading.Lock()
        os.makedirs(folder, exist_ok=True)

    def get(self, iid):
        try:
            with open(os.path.join(self.dir, iid), "rb") as f:
                head, _, data = f.read().partition(b"\n")
            ctype, sha = json.loads(head)
        except (OSError, ValueError, TypeError):
            return None
        if _h.sha256(data).hexdigest() != sha:
            return None
        try:
            os.utime(os.path.join(self.dir, iid))
        except OSError:
            pass
        return ctype, data

    def put(self, iid, ctype, data):
        try:
            with self.lock:
                tmp = os.path.join(self.dir, f"new-{threading.get_ident()}")
                with open(tmp, "wb") as f:
                    f.write(json.dumps([ctype, _h.sha256(data).hexdigest()]).encode() + b"\n" + data)
                os.replace(tmp, os.path.join(self.dir, iid))
                have = [(e.stat().st_mtime, e.stat().st_size, e.path) for e in os.scandir(self.dir)]
                total = sum(x[1] for x in have)
                for _, size, path in sorted(have):
                    if total <= self.most:
                        break
                    os.remove(path)
                    total -= size
        except OSError:
            pass                                   # a full disk only makes it slower


NAME = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.(?:doge|dogecoin)"
ADDRESS = r"[1-9A-HJ-NP-Za-km-z]{25,40}"


class Names:
    """Asks the owner's own ÐAWG who holds a name and what it opens. Without a sure answer nothing is shown."""
    def __init__(self, url):
        self.url, self.known, self.lock = urllib.parse.urlsplit(url), {}, threading.Lock()

    def get(self, name):
        """{"site", "pay", "holder"}, or NotFound (nobody has it) or Down."""
        t = time.time()
        with self.lock:
            at, got = self.known.get(name, (0, None))
        if t - at > 20:
            got = self.ask(name)
            with self.lock:
                if len(self.known) > 20_000:
                    self.known.clear()
                self.known[name] = (t, got)
        if got is False:
            raise NotFound()
        return got

    def ask(self, name):
        try:
            cls = http.client.HTTPSConnection if self.url.scheme == "https" else http.client.HTTPConnection
            c = cls(self.url.hostname, self.url.port, timeout=10)
            try:
                c.request("GET", f"{self.url.path.rstrip('/')}/api/v1/names/{name}")
                r = c.getresponse()
                d = json.loads(r.read(100_000)) if r.status == 200 else None
            finally:
                c.close()
            if d["free"] is True and d["name"]["name"] == name:
                return False
            n = d["name"]
            if d["free"] is not False or n["name"] != name:
                raise ValueError()
            good = lambda v, p: v if isinstance(v, str) and re.fullmatch(p, v) else None  # noqa: E731
            holder = good(n["holder"], ADDRESS)
            pay = good(n["address"], ADDRESS) if n["address"] is not None else holder
            return {"site": good(n["site"], r"[0-9a-f]{64}i0"), "holder": holder, "pay": pay if holder else None, "sure": n["final"] is True}
        except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError):
            raise Down("names can't be looked up at the moment")


class Orders:
    """Locked orders waiting for a shop's owner. One small file each, in a folder per shop. Nobody here can read them.
    A shop's `box` is the hash of a secret only its owner's wallet knows; showing the secret opens the box."""
    KEEP, BOX_MOST, ALL_MOST, SIZE = 60 * 86400, 2000, 50_000, 6000

    def __init__(self, folder):
        self.folder, self.lock = folder, threading.Lock()
        os.makedirs(folder, mode=0o700, exist_ok=True)
        self.count, self.swept = 0, 0

    @staticmethod
    def check(b):
        """The order as it will be kept, or ValueError."""
        if len(b) > Orders.SIZE:
            raise ValueError()
        o = json.loads(b)
        b64 = lambda k, lo, hi: isinstance(o[k], str) and re.fullmatch(r"[A-Za-z0-9_-]{%d,%d}" % (lo, hi), o[k])  # noqa: E731
        if not isinstance(o, dict) or set(o) != {"v", "box", "e", "iv", "c"} or o["v"] != 1 or not re.fullmatch(r"[0-9a-f]{64}", str(o["box"])) or not (b64("e", 87, 87) and b64("iv", 16, 16) and b64("c", 30, 5800)):
            raise ValueError()
        return {k: o[k] for k in ("v", "box", "e", "iv", "c")}

    def sweep(self):
        """Forgets orders older than 60 days, and counts the rest. At most once an hour."""
        if time.time() - self.swept < 3600:
            return
        self.swept, n = time.time(), 0
        for box in os.scandir(self.folder):
            if box.is_dir():
                for f in os.scandir(box.path):
                    if int(f.name.split("-")[0]) < (time.time() - self.KEEP) * 1000:
                        os.remove(f.path)
                    else:
                        n += 1
                if not os.listdir(box.path):
                    os.rmdir(box.path)
        self.count = n

    def add(self, o):
        data = json.dumps(o, separators=(",", ":")).encode()
        oid = _h.sha256(data).hexdigest()[:32]
        with self.lock:
            self.sweep()
            box = os.path.join(self.folder, o["box"])
            os.makedirs(box, mode=0o700, exist_ok=True)
            have = os.listdir(box)
            if any(f.endswith(oid) for f in have):
                return oid                              # the same order again, for example from another gateway
            if len(have) >= self.BOX_MOST or self.count >= self.ALL_MOST:
                raise Down("full")
            tmp = os.path.join(self.folder, f".{oid}")
            with open(tmp, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())                    # the customer pays only after this
            os.replace(tmp, os.path.join(box, f"{int(time.time() * 1000):013}-{oid}"))
            self.count += 1
        return oid

    def of(self, secret, after):
        box = os.path.join(self.folder, _h.sha256(secret.encode()).hexdigest())
        try:
            names = sorted(f for f in os.listdir(box) if f > after)
        except FileNotFoundError:
            return [], False
        out = []
        for f in names[:200]:
            try:
                with open(os.path.join(box, f), "rb") as h:
                    out.append({"at": f, "id": f.split("-")[1], "order": json.loads(h.read())})
            except (OSError, ValueError):
                continue
        return out, len(names) > 200

    def done(self, secret, ids):
        box, n = os.path.join(self.folder, _h.sha256(secret.encode()).hexdigest()), 0
        with self.lock:
            for f in os.listdir(box) if os.path.isdir(box) else []:
                if f.split("-")[1] in ids:
                    os.remove(os.path.join(box, f))
                    n += 1
            self.count = max(0, self.count - n)
        return n


class Gateway:
    def __init__(self, a):
        self.orders = Orders(a.orders) if a.orders else None
        self.names = Names(a.names) if a.names else None
        self.wallet = a.wallet.rstrip("/") + "/" if a.wallet else ""
        self.base = a.base.lower().rstrip(".") if a.base else ""
        self.https = a.https
        self.chain = Chain(Node(a.conf) if a.conf else None, a.peer)
        self.store = Store(a.cache, a.cache_mb * 1_000_000)
        self.refuse_file, self.refused, self.refuse_at = a.refuse, set(), None
        self.busy, self.lock, self.missing = {}, threading.Lock(), {}
        self.seen = collections.OrderedDict()

    def is_refused(self, iid):
        """The owner's own list of things this gateway won't show: one site code or inscription id a line."""
        if self.refuse_file:
            try:
                t = os.stat(self.refuse_file).st_mtime_ns
                if t != self.refuse_at:
                    out = set()
                    for line in open(self.refuse_file, encoding="utf-8"):
                        w = line.split("#")[0].strip().lower()
                        out.add(from_code(w) if re.fullmatch(CODE, w) else w)
                    self.refused, self.refuse_at = out, t
            except (OSError, ValueError):
                pass                               # keep the last good list
        return iid in self.refused

    def content(self, iid):
        """(type, bytes) of one inscription, from disk or rebuilt from its transactions. Raises NotFound or Down."""
        got = self.store.get(iid)
        if got:
            return got
        with self.lock:
            if self.missing.get(iid, 0) > time.time():
                raise NotFound()
            gate = self.busy.setdefault(iid, [threading.Lock(), 0])
            gate[1] += 1
        try:
            with gate[0]:                          # ten visitors at once are one rebuild
                got = self.store.get(iid)
                if got:
                    return got
                sure = []

                def raw(txid):
                    b, confirmed = self.chain.tx(txid)
                    sure.append(confirmed)
                    if confirmed is False:
                        raise Down("still being written to Dogecoin")
                    return b
                try:
                    ctype, data, _ = read_inscription(iid, raw)
                except (NotFound, ValueError, IndexError):
                    with self.lock:
                        if len(self.missing) > 5000:
                            self.missing.clear()
                        self.missing[iid] = time.time() + 5
                    raise NotFound()
                self.store.put(iid, ctype, data)
                return ctype, data
        finally:
            with self.lock:
                gate[1] -= 1
                if not gate[1]:
                    self.busy.pop(iid, None)

    def site(self, iid):
        ctype, data = self.content(iid)
        try:
            if not ctype.lower().startswith("application/json"):
                raise ValueError("not a site")
            return read_site(data)
        except ValueError:
            raise NotFound()

    def file(self, m, path):
        iid = m["map"][path]
        if self.is_refused(iid):
            raise PermissionError()
        ctype, data = self.content(iid)
        if _h.sha256(data).hexdigest() != m["sha256"][path]:
            raise ValueError("a file doesn't match the site's own list")
        return iid, ctype, data

    def shop_box(self, iid):
        """The order box of the shop in this site, or NotFound."""
        if self.is_refused(iid):
            raise NotFound()
        site = self.site(iid)
        if "/shop.json" not in site["map"]:
            raise NotFound()
        try:
            s = json.loads(self.file(site, "/shop.json")[2])
            if s["p"] == "dweb-shop" and re.fullmatch(r"[0-9a-f]{64}", s["box"]):
                return s["box"]
        except (ValueError, KeyError, TypeError, PermissionError):
            pass
        raise NotFound()

    def pass_on(self, iid, order):
        """A copy for every other gateway, so the owner still gets the order when this computer is off."""
        def one(peer):
            u = urllib.parse.urlsplit(peer)
            try:
                c = (http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection)(u.hostname, u.port, timeout=20)
                try:
                    c.request("POST", u.path.rstrip("/") + "/.dweb/orders/pass", json.dumps({"site": iid, "order": order}).encode())
                    c.getresponse().read(1000)
                finally:
                    c.close()
            except (OSError, http.client.HTTPException, ValueError):
                pass
        for p in self.chain.peers:
            threading.Thread(target=one, args=(p,), daemon=True).start()

    def slow_down(self, who, cost=1):
        """At most about 30 file requests a second from one visitor, in bursts of 300."""
        t = time.time()
        with self.lock:
            left, at = self.seen.pop(who, (300.0, t))
            left = min(300.0, left + (t - at) * 30) - cost
            self.seen[who] = (max(left, 0.0), t)
            while len(self.seen) > 20_000:
                self.seen.popitem(last=False)
        return left < 0


PAGE = """<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>%s</title>
<style>body{font:17px/1.5 system-ui,sans-serif;margin:12vh auto;max-width:32rem;padding:0 1.2rem;color:#222;background:#fffdf6}h1{font-size:1.5rem;overflow-wrap:anywhere}code{overflow-wrap:anywhere}.b{display:block;margin:.8rem 0;padding:.8rem 1rem;border-radius:12px;background:#ffd257;color:#231f17;font-weight:600;text-align:center;text-decoration:none}@media(prefers-color-scheme:dark){body{background:#111;color:#eee}}</style>
<h1>%s</h1><p>%s</p>"""


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version, server_version, sys_version, timeout = "HTTP/1.1", "dweb", "", 30
    gw = None

    def log_message(self, *a):
        pass                                       # visitors aren't logged

    def do_HEAD(self):
        self.do_GET()

    def do_POST(self):
        self.close_connection = True               # whatever happens, nothing of this request is left on the line
        try:
            self.post()
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass

    def post(self):
        """Orders: from a shop's page, from another gateway, and to the shop's owner."""
        gw = self.gw
        no = lambda code, why: self.js({"ok": False, "error": why}, code)  # noqa: E731
        size = self.headers.get("Content-Length") or ""
        if not re.fullmatch(r"\d{1,7}", size) or int(size) > 40_000:
            return no(413, "too big")
        body = self.rfile.read(int(size))
        if not gw.orders:
            return no(501, "this gateway doesn't take orders")
        iid, path, who = self.place()
        try:
            if path == "/.dweb/order":
                if gw.slow_down("order " + who, 30):
                    return no(429, "slow down")
                if not iid:
                    return no(404, "no shop here")
                o = Orders.check(body)
                if o["box"] != gw.shop_box(iid):
                    return no(400, "not for this shop")
                oid = gw.orders.add(o)
                gw.pass_on(iid, o)
                return self.js({"ok": True, "id": oid})
            if gw.slow_down("orders " + who, 3):
                return no(429, "slow down")
            d = json.loads(body)
            if path == "/.dweb/orders/pass":
                if not re.fullmatch(r"[0-9a-f]{64}i0", str(d["site"])):
                    raise ValueError()
                o = Orders.check(json.dumps(d["order"]).encode())
                if o["box"] != gw.shop_box(d["site"]):
                    return no(400, "not for this shop")
                return self.js({"ok": True, "id": gw.orders.add(o)})
            if path in ("/.dweb/orders", "/.dweb/orders/done"):
                if not re.fullmatch(r"[0-9a-f]{64}", str(d["secret"])):
                    raise ValueError()
                if path.endswith("done"):
                    return self.js({"ok": True, "gone": gw.orders.done(d["secret"], {str(i) for i in d["ids"][:500]})})
                got, more = gw.orders.of(d["secret"], str(d.get("after") or ""))
                return self.js({"ok": True, "orders": got, "more": more})
            return no(404, "not found")
        except NotFound:
            return no(404, "no shop here")
        except Down:
            return no(503, "not ready")
        except (ValueError, KeyError, TypeError, AttributeError):
            return no(400, "not an order")

    def place(self):
        """(the site a request is for, or None; the path in it; the visitor)"""
        gw, host, who = self.gw, (self.headers.get("Host") or "").lower().split(":")[0], self.client_address[0]
        if who in ("127.0.0.1", "::1"):
            who = (self.headers.get("X-Real-IP") or who)[:64]
        path, which = urllib.parse.urlsplit("http://x" + self.path if self.path.startswith("/") else "").path, f"{CODE}|{NAME}" if gw.names else CODE
        m = re.fullmatch(rf"({which})\.{re.escape(gw.base)}", host) if gw.base else None
        if not m:
            m = re.match(rf"/s/({which})(?=/)", path)
            path = path[m.end():] if m else path
        try:
            return (gw.names.get(m[1])["site"] if "." in m[1] else from_code(m[1])) if m else None, path, who
        except (NotFound, Down, ValueError):
            return None, path, who

    def do_GET(self):
        try:
            self.answer()
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            self.close_connection = True

    def say(self, code, title, text, **head):
        self.out(code, "text/html; charset=utf-8", (PAGE % (title, title, text)).encode(), {"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'", "Cache-Control": "no-store", **head})

    def js(self, d, code=200):
        self.out(code, "application/json", json.dumps(d, ensure_ascii=False).encode(), {"Cache-Control": "no-store"})

    def out(self, code, ctype, data, head):
        self.send_response(code)
        for k, v in {"Content-Type": ctype, "Content-Length": str(len(data)), "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
                     "Access-Control-Allow-Origin": "*", **head}.items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def answer(self):
        gw, host = self.gw, (self.headers.get("Host") or "").lower()
        if not re.fullmatch(r"[a-z0-9.-]{1,253}(:\d{1,5})?", host):
            return self.say(400, "Bad address", "That web address can't be read.")
        who = self.client_address[0]
        if who in ("127.0.0.1", "::1"):            # behind the owner's own web server
            who = (self.headers.get("X-Real-IP") or who)[:64]
        try:
            path = urllib.parse.unquote(urllib.parse.urlsplit("http://x" + self.path if self.path.startswith("/") else "").path, errors="strict")
        except (UnicodeDecodeError, ValueError):
            return self.say(400, "Bad address", "That web address can't be read.")
        name = host.split(":")[0]
        which = f"{CODE}|{NAME}" if gw.names else CODE
        m = re.fullmatch(rf"({which})\.{re.escape(gw.base)}", name) if gw.base else None
        own = bool(m)
        prefix = ""
        if not m:
            if path.startswith("/.dweb/"):
                return self.tools(path, who)
            m = re.match(rf"/s/({which})(?=/|$)", path)
            if not m:
                if path == "/":
                    return self.say(200, "ÐWeb gateway", "This computer shows websites that are written on Dogecoin. Open one with its full address.")
                return self.say(404, "Not found", "There's no site at this address.")
            prefix, path = m[0], path[m.end():]
            if not path:
                return self.move(prefix + "/")
        if gw.slow_down(who):
            return self.say(429, "Too many requests", "Wait a few seconds, then try again.", **{"Retry-After": "5"})
        called = m[1] if "." in m[1] else None
        try:
            if called:
                n = gw.names.get(called)
                if path == "/.dweb/pay":
                    return self.pay(called, n, prefix)
                if not n["site"]:
                    return self.say(404, f"{called} has no website yet", f'The name has a holder. <a href="{prefix}/.dweb/pay">Pay {called}</a>')
                iid = n["site"]
            else:
                iid = from_code(m[1])
        except ValueError:
            return self.say(404, "Not found", "There's no site at this address.")
        except NotFound:
            return self.say(404, f"Nobody has {called}", "The name is still free. Check the spelling, or get it in ÐWallet.")
        except Down as e:
            return self.say(503, "Not ready yet", f"This can't be opened right now: {e}. Try again in a minute.", **{"Retry-After": "60"})
        refused = lambda: self.say(451, "Not shown here", "This gateway's owner has chosen not to show this. It may still open through another gateway.")  # noqa: E731
        if gw.is_refused(iid):
            return refused()
        try:
            site = gw.site(iid)
            if path == "/.dweb/site.json":
                return self.js({"id": iid, "code": to_code(iid), **({"name": called} if called else {}), **site})
            at, move = find(site, path) if path_ok(path) else (None, None)
            if move:
                return self.move(prefix + move)
            code = 200
            if not at:
                if "/404.html" not in site["map"]:
                    return self.say(404, "Page not found", "This site has no page at that address.")
                at, code = "/404.html", 404
            fid, ctype, data = gw.file(site, at)
        except PermissionError:
            return refused()
        except NotFound:
            return self.say(404, "No site here", "Nothing on Dogecoin at this address is a ÐWeb site. Just published? Wait for the next block, then try again. Otherwise check the address, letter by letter.")
        except Down as e:
            return self.say(503, "Not ready yet", f"This site can't be opened right now: {e}. Try again in a minute.", **{"Retry-After": "60"})
        except ValueError:
            return self.say(502, "This site is damaged", "A file doesn't match the site's own list, so it isn't shown.")
        self.file(host, own, fid, ctype, data, code, bool(called))

    def pay(self, name, n, prefix):
        """What a scanned code opens: this name's website, and a way to pay it. Made by the gateway, not by the site."""
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get("amount", [""])[0]
        amount = q if re.fullmatch(r"\d{1,9}(\.\d{1,8})?", q) and float(q) > 0 else ""
        tail = f"?amount={amount}" if amount else ""
        site = f'<a class="b" href="{prefix}/">Open the website</a>' if n["site"] else ""
        if not n["pay"]:
            return self.say(200, name, f"This name can't be paid right now.{site}")
        wallet = f'<a class="b" href="{self.gw.wallet}#pay={name}{urllib.parse.quote(tail)}">Pay with ÐWallet</a>' if self.gw.wallet else ""
        new = "" if n["sure"] else "<p><b>Careful:</b> this name is less than an hour old and could still go to someone else.</p>"
        ask = f"asks for <b>{amount} DOGE</b>" if amount else "can be paid in Dogecoin"
        self.say(200, name, f"""{name} {ask}.{new}{site}{wallet}<a class="b" href="dogecoin:{n["pay"]}{tail}">Pay with another wallet</a>
<p>Or send it yourself to<br><code>{n["pay"]}</code></p><p>Check the name letter by letter. Dogecoin payments can't be taken back.</p>""")

    def move(self, to):
        self.out(301, "text/plain", b"", {"Location": urllib.parse.quote(to, safe="/-._~!$&'()*+,;=:@"), "Cache-Control": "max-age=300"})

    def file(self, host, own, fid, ctype, data, code, named=False):
        if not TYPES.fullmatch(ctype):
            ctype = "application/octet-stream"
        # Sites are strangers' code. Each runs in a box of its own: no cookies, no storage, nothing of this gateway or of
        # another site, and nothing loaded from or sent to anywhere else. Links to other websites still work.
        here = f"https://{host}" if self.gw.https else f"http://{host}"
        head = {"ETag": f'"{fid}"', "Cache-Control": "no-cache" if named else "public, max-age=600", "Accept-Ranges": "bytes", "Cross-Origin-Resource-Policy": "cross-origin",
                "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=(), serial=(), bluetooth=()",
                "Content-Security-Policy": f"default-src {here} data: blob: 'unsafe-inline'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'; "
                                           "sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox allow-modals allow-downloads allow-top-navigation-by-user-activation"}
        if self.headers.get("If-None-Match") == head["ETag"] and code == 200:
            self.send_response(304)
            for k in ("ETag", "Cache-Control", "Content-Security-Policy"):
                self.send_header(k, head[k])
            self.end_headers()
            return
        # iPhones only play sound and video from servers that can send a piece of a file.
        r = re.fullmatch(r"bytes=(\d{0,12})-(\d{0,12})", self.headers.get("Range") or "")
        if r and (r[1] or r[2]) and code == 200:
            a = int(r[1]) if r[1] else max(0, len(data) - int(r[2]))
            z = min(int(r[2]), len(data) - 1) if r[1] and r[2] else len(data) - 1
            if a > z:
                return self.out(416, "text/plain", b"", {"Content-Range": f"bytes */{len(data)}"})
            head["Content-Range"] = f"bytes {a}-{z}/{len(data)}"
            return self.out(206, ctype, data[a:z + 1], head)
        self.out(code, ctype, data, head)

    def tools(self, path, who):
        gw = self.gw
        if path == "/.dweb/health":
            height = None
            if gw.chain.node:
                try:
                    height = gw.chain.node.call("getblockcount", [])
                except (Down, NotFound):
                    pass
            return self.js({"service": "dweb-gateway", "version": VERSION, "node": height is not None, "height": height, "peers": len(gw.chain.peers), "names": bool(gw.names), "orders": bool(gw.orders)}, 200)
        m = re.fullmatch(r"/\.dweb/tx/([0-9a-f]{64})", path)
        if not m:
            return self.say(404, "Not found", "There's nothing at this address.")
        if gw.slow_down("tx " + who):
            return self.js({"error": "slow down"}, 429)
        try:
            raw, _ = gw.chain.tx(m[1], ask_peers=False)      # only from the own node, so gateways never ask in a circle
        except NotFound:
            return self.js({"error": "unknown transaction"}, 404)
        except Down:
            return self.js({"error": "not ready"}, 503)
        self.out(200, "application/octet-stream", raw, {"Cache-Control": "no-store"})


def server(a):
    h = type("H", (Handler,), {"gw": Gateway(a)})
    s = http.server.ThreadingHTTPServer((a.listen, a.port), h)
    s.daemon_threads = True
    return s


def args(argv=None):
    p = argparse.ArgumentParser(description="ÐWeb gateway: shows websites written on Dogecoin.")
    p.add_argument("--conf", help="your dogecoin.conf (the node needs txindex=1)")
    p.add_argument("--peer", action="append", default=[], help="another gateway to ask when your node can't answer, such as https://sites.example")
    p.add_argument("--base", default="", help="your web address for sites; each opens at CODE.BASE")
    p.add_argument("--https", action="store_true", help="visitors reach it through HTTPS (your web server adds that)")
    p.add_argument("--listen", default="127.0.0.1"); p.add_argument("--port", type=int, default=8095)
    p.add_argument("--cache", default=os.path.expanduser("~/.dweb/files")); p.add_argument("--cache-mb", type=int, default=2000)
    p.add_argument("--names", help="your own ÐAWG, such as http://127.0.0.1:8090: opens .doge and .dogecoin names")
    p.add_argument("--wallet", help="ÐWallet's address, for the pay button of a name")
    p.add_argument("--orders", metavar="FOLDER", help="take orders for shops written on Dogecoin, and keep them here (locked) until the owner collects them")
    p.add_argument("--refuse", help="a text file of site codes or inscription ids this gateway won't show")
    a = p.parse_args(argv)
    if not a.conf and not a.peer:
        p.error("give --conf, --peer or both")
    if any(urllib.parse.urlsplit(u).scheme not in ("http", "https") or not urllib.parse.urlsplit(u).hostname for u in a.peer):
        p.error("--peer needs a full address, starting with https://")
    for u in filter(None, (a.names, a.wallet)):
        if not re.fullmatch(r"https?://[A-Za-z0-9.:\[\]-]+(/[A-Za-z0-9._/-]*)?", u):
            p.error("--names and --wallet need a full address, such as http://127.0.0.1:8090")
    return a


if __name__ == "__main__":
    a = args()
    print(f"ÐWeb gateway {VERSION} on http://{a.listen}:{a.port}", flush=True)
    server(a).serve_forever()
