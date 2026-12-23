#!/usr/bin/env python3
"""Ðnode agent: connects your Dogecoin node (and Doginals indexer) to the Dogecoin.Store ecosystem.

  dnode.py pair --store https://dogecoin.store --name "My node"   # shows a code; approve it with ÐWallet
  dnode.py run                                                     # keep connected (the installer makes this a service)
  dnode.py status

What it does and doesn't do
  * It only makes OUTGOING HTTPS connections to the store's hub (no open ports, no inbound connections).
  * It answers a short list of read-only questions about the chain from your local Doginals indexer
    (a coin's Doginals, a Doginal's details and picture, the block count). Nothing else is reachable.
  * It never sees keys or wallets and can't move coins. Your node runs with its wallet turned off.
Standard library only (Python 3.8+); uses the system `curl` for HTTPS.
"""
import argparse
import base64
import hashlib
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

VERSION = "1.1.0"
HOME = os.path.expanduser(os.environ.get("DNODE_HOME", "~/.dnode"))
CONFIG = os.path.join(HOME, "config.json")
PATH_RE = re.compile(r"^/(output/[0-9a-f]{64}:\d{1,5}|inscription/[0-9a-f]{64}i\d{1,6}|content/[0-9a-f]{64}i\d{1,6}|blockcount)$")
MAX_BODY = 4 * 1024 * 1024


def log(msg):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), msg, flush=True)


def load():
    try:
        with open(CONFIG) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save(cfg):
    os.makedirs(HOME, mode=0o700, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=HOME)
    with os.fdopen(fd, "w") as f:
        json.dump(cfg, f, indent=2)
    os.chmod(tmp, 0o600)
    os.replace(tmp, CONFIG)


def curl(url, body=None, token=None, timeout=40):
    """POST JSON with the system curl (it uses the system's certificates). Returns (http_status, parsed_json_or_None)."""
    cmd = ["curl", "-sS", "--max-time", str(timeout), "-X", "POST", "-H", "Content-Type: application/json",
           "-w", "\n%{http_code}", "--data-binary", "@-"]
    hdr = None
    if token:                                   # header from a private file, so the token never shows in `ps`
        fd, hdr = tempfile.mkstemp(dir=HOME)
        with os.fdopen(fd, "w") as f:
            f.write(f"Authorization: Bearer {token}\n")
        cmd += ["-H", "@" + hdr]
    try:
        p = subprocess.run(cmd + [url], input=json.dumps(body or {}).encode(), capture_output=True, timeout=timeout + 5)
    except subprocess.TimeoutExpired:
        return 0, None
    finally:
        if hdr:
            os.unlink(hdr)
    out = p.stdout.decode("utf-8", "replace")
    text, _, code = out.rpartition("\n")
    try:
        status = int(code)
    except ValueError:
        return 0, None
    try:
        return status, json.loads(text) if text.strip() else None
    except ValueError:
        return status, None


# ---------- pairing ----------
def cmd_pair(a):
    store = a.store.rstrip("/")
    secret = secrets.token_urlsafe(32)
    st, j = curl(store + "/network/api/pair", {"name": a.name or socket.gethostname(), "os": sys.platform,
                                               "version": VERSION, "secret_hash": hashlib.sha256(secret.encode()).hexdigest()})
    if st != 200 or not j or not j.get("ok"):
        sys.exit("Couldn't start pairing: " + ((j or {}).get("error") or f"HTTP {st}"))
    print("\n  Approve this node with your Dogecoin address (ÐWallet):\n")
    print("     " + j["url"])
    print("\n  Code: " + j["code"] + "   (check it matches on the page)\n")
    print("  Waiting for approval… (Ctrl+C to stop; codes last an hour)")
    deadline = time.time() + int(j.get("expires_in") or 3600)
    while time.time() < deadline:
        time.sleep(4)
        st, c = curl(store + "/network/api/claim", {"code": j["code"], "secret": secret}, timeout=20)
        if st == 200 and c and c.get("ok") and not c.get("waiting"):
            cfg = load()
            cfg.update({"store": store, "hub": c["hub"], "node": c["node"], "token": c["token"], "owner": c["owner"]})
            save(cfg)
            print(f"\n  Approved. Node {c['node']}; rewards go to {c['owner']}.\n")
            return
        if st not in (200, 0, 429) or (c and not c.get("ok")):
            sys.exit("Pairing failed: " + ((c or {}).get("error") or f"HTTP {st}"))
    sys.exit("The code expired. Run pairing again.")


# ---------- local node and indexer ----------
_height = {"v": None, "t": 0}
_indexer = {"v": None, "t": 0}


def _conf_values(path):
    out = {}
    try:
        with open(path) as f:
            for line in f:
                line = line.split("#", 1)[0].strip()
                if "=" in line:
                    k, v = line.split("=", 1)
                    out[k.strip()] = v.strip()
    except OSError:
        pass
    return out


def rpc(cfg, method, params=None):
    """Ask the local Dogecoin node (JSON-RPC on this machine only), using the credentials in its dogecoin.conf."""
    conf = _conf_values(cfg.get("conf") or "")
    user, pw = conf.get("rpcuser"), conf.get("rpcpassword")
    if not (user and pw) and cfg.get("datadir"):
        try:
            with open(os.path.join(cfg["datadir"], ".cookie")) as f:
                user, pw = f.read().strip().split(":", 1)
        except (OSError, ValueError):
            return None
    port = conf.get("rpcport") or "22555"
    req = urllib.request.Request(f"http://127.0.0.1:{port}/", data=json.dumps({"id": 1, "method": method, "params": params or []}).encode(),
                                 headers={"Content-Type": "application/json",
                                          "Authorization": "Basic " + base64.b64encode(f"{user}:{pw}".encode()).decode()})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read()).get("result")
    except (urllib.error.URLError, OSError, ValueError):
        return None


def node_height(cfg):
    if time.time() - _height["t"] < 30:
        return _height["v"]
    v = rpc(cfg, "getblockcount")
    _height["v"] = v if isinstance(v, int) else None
    _height["t"] = time.time()
    return _height["v"]


def local_get(cfg, path, timeout=20):
    base = (cfg.get("indexer") or "http://127.0.0.1:8080").rstrip("/")
    req = urllib.request.Request(base + path, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:      # only ever this machine (see install.sh)
            body = r.read(MAX_BODY + 1)
            if len(body) > MAX_BODY:
                return 413, "", b""
            return r.status, r.headers.get("Content-Type", ""), body
    except urllib.error.HTTPError as e:
        return e.code, "", b""
    except (urllib.error.URLError, OSError, ValueError):
        return 503, "", b""


def _read_index_height(cfg):
    st, _, body = local_get(cfg, "/status", timeout=5)
    if st == 200:
        try:
            s = json.loads(body)
        except ValueError:
            s = None                            # older indexers have a plain-text status page
        if isinstance(s, dict) and s.get("unrecoverably_reorged") is True:
            return None                         # its data can't be trusted any more: it has to be rebuilt
    for path in ("/block-count", "/blockcount"):    # the name changed between indexer versions
        st, _, body = local_get(cfg, path, timeout=5)
        if st == 200 and body.strip().isdigit() and int(body) > 0:
            return int(body) - 1                # a count of blocks starting at block 0
    return None


def index_height(cfg):
    """The last block the local indexer has processed, or None if there's no working indexer."""
    if cfg.get("no_indexer"):
        return None
    if time.time() - _indexer["t"] > 30:
        _indexer["v"] = _read_index_height(cfg)
        _indexer["t"] = time.time()
    return _indexer["v"]


def answer(cfg, job):
    path = str(job.get("path") or "")
    if not PATH_RE.match(path) or cfg.get("no_indexer"):
        st, ct, body = 400, "", b""
    else:
        st, ct, body = local_get(cfg, path)
    curl(cfg["hub"] + "/reply", {"id": job.get("id"), "status": st, "ctype": ct, "body": base64.b64encode(body).decode()},
         token=cfg["token"], timeout=60)


def cmd_run(a):
    cfg = load()
    if not cfg.get("token"):
        sys.exit("Not paired yet. Run: dnode.py pair --store https://dogecoin.store")
    log(f"Ðnode {cfg['node']} v{VERSION} connecting to {cfg['hub']}")
    pool = ThreadPoolExecutor(max_workers=4)
    wait = 2
    while True:
        idx = index_height(cfg)
        st, j = curl(cfg["hub"] + "/poll", {"height": node_height(cfg), "indexer": idx is not None, "index_height": idx, "version": VERSION},
                     token=cfg["token"], timeout=40)
        if st == 200 and j is not None:
            wait = 2
            for job in (j.get("jobs") or [])[:20]:
                pool.submit(answer, cfg, job)
            continue
        if st in (401, 403):
            log((j or {}).get("error") or "The network refused this node. Pair again with the installer.")
            time.sleep(600)
            continue
        log(f"hub not reachable (HTTP {st}); retrying in {wait}s")
        time.sleep(wait)
        wait = min(wait * 2, 120)


def cmd_status(a):
    cfg = load()
    if not cfg.get("token"):
        print("Not paired.")
        return
    print(f"Node {cfg['node']} · owner {cfg['owner']} · hub {cfg['hub']}")
    print(f"Dogecoin node height: {node_height(cfg)}")
    node, idx = node_height(cfg), index_height(cfg)
    if cfg.get("no_indexer"):
        print("Indexer: none (node only)")
    elif idx is None:
        print("Indexer: not answering")
    else:
        print(f"Indexer height: {idx}" + (f" ({max(0, node - idx)} blocks behind your node)" if node is not None else ""))


def cmd_set(a):
    cfg = load()
    for k in ("conf", "datadir", "indexer"):
        v = getattr(a, k)
        if v is not None:
            cfg[k] = v
    if a.no_indexer is not None:
        cfg["no_indexer"] = a.no_indexer == "yes"
    save(cfg)


def main():
    ap = argparse.ArgumentParser(description="Ðnode agent")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("pair"); p.add_argument("--store", default="https://dogecoin.store"); p.add_argument("--name")
    sub.add_parser("run"); sub.add_parser("status")
    s = sub.add_parser("set")
    for k in ("conf", "datadir", "indexer"):
        s.add_argument("--" + k)
    s.add_argument("--no-indexer", choices=("yes", "no"))
    a = ap.parse_args()
    {"pair": cmd_pair, "run": cmd_run, "status": cmd_status, "set": cmd_set}[a.cmd](a)


if __name__ == "__main__":
    main()
