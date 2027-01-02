"""One test for each thing the security audit of 30 December 2026 found, so none of them comes back."""
import io
import json
import subprocess
import threading
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from test_network import _agent

from store import chain

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def agent(tmp_path, monkeypatch):
    mod, cfg, srv = _agent(tmp_path, monkeypatch, {})
    srv.shutdown()

    def run(*argv):
        monkeypatch.setattr("sys.argv", ["dnode.py", *argv])
        mod.main()
    mod.run_cli = run
    return mod


# ---------- the agent and the owner's Dogecoin Core ----------
def test_the_agent_only_ever_reads_from_core(agent, tmp_path, monkeypatch):
    asked = []

    class Core(BaseHTTPRequestHandler):
        def do_POST(self):
            asked.append(json.loads(self.rfile.read(int(self.headers["Content-Length"])))["method"])
            b = b'{"result": {"height": 7, "hex": "00", "blockhash": "aa"}}'
            self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

        def log_message(self, *a): pass
    srv = HTTPServer(("127.0.0.1", 0), Core)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    conf = tmp_path / "d.conf"
    conf.write_text(f"rpcuser=u\nrpcpassword=p\nrpcport={srv.server_port}\n")
    cfg = {"conf": str(conf)}
    for m in ("sendtoaddress", "dumpprivkey", "dumpwallet", "walletpassphrase", "stop", "importprivkey", "getwalletinfo", "GETBLOCK", ""):
        with pytest.raises(ValueError, match="only reads"):
            agent.rpc(cfg, m)
    assert asked == []
    for m in agent.READ_ONLY:
        assert agent.rpc(cfg, m)
    asked.clear()
    d = agent.tx_chain("ab", lambda m, p: agent.rpc(cfg, m, p))                 # the whole real path still works
    assert d["height"] == 7 and set(asked) == {"getrawtransaction", "getblockheader"}
    srv.shutdown()


# ---------- encrypted connections ----------
@pytest.mark.parametrize("url", ["http://dogecoin.store", "http://127.0.0.1.evil.example/x", "http://localhost.evil.example", "http://127.0.0.1@evil.example",
                                 "https://user:pw@dogecoin.store", "ftp://127.0.0.1", "file:///etc/passwd", "//evil.example", "https://", "", None, 5,
                                 "https://a b", "https://a\n.example", "http://127.0.0.1:99999999"])
def test_unencrypted_and_lookalike_addresses_are_refused(agent, monkeypatch, url):
    monkeypatch.setattr(agent.subprocess, "run", lambda *a, **k: pytest.fail("it connected"))
    assert not agent.safe_url(url)
    assert agent.curl(url) == (0, None)


def test_a_store_on_the_internet_cannot_point_a_node_at_its_own_computer(agent):
    assert agent.hub_ok("https://hub.example", "https://dogecoin.store")
    assert not agent.hub_ok("http://127.0.0.1:8332", "https://dogecoin.store") and not agent.hub_ok("http://localhost:1", "HTTPS://dogecoin.store")
    assert agent.hub_ok("http://127.0.0.1:5082", "http://127.0.0.1:5080")       # tests, all on one computer


@pytest.mark.parametrize("hub", ["http://hub.example", "http://127.0.0.1:22555", None])
def test_pairing_stops_at_an_unencrypted_hub(agent, monkeypatch, hub):
    monkeypatch.setattr(agent.time, "sleep", lambda s: None)
    monkeypatch.setattr(agent, "curl", lambda url, *a, **k: (200, {"ok": True, "url": "u", "code": "c"} if url.endswith("/pair") else
                                                             {"ok": True, "hub": hub, "hubs": [hub], "node": "n1", "owner": "D"}))
    with pytest.raises(SystemExit, match="isn't encrypted"):
        agent.run_cli("pair", "--store", "https://dogecoin.store")
    assert "hub" not in agent.load()


def test_the_directory_cannot_name_an_unencrypted_hub(agent, monkeypatch):
    seed = b"\7" * 32
    text = json.dumps({"at": agent.time.time(), "hubs": ["http://a.example", "http://127.0.0.1.evil.example", "http://127.0.0.1:22555", "https://good.example"]})
    d = {"directory": text, "signature": agent.ed_sign(seed, b"Dnode-Directory-v1\n" + text.encode()).hex()}
    monkeypatch.setattr(agent.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(json.dumps(d).encode()))
    cfg = {"store": "https://dogecoin.store", "directory_key": agent.ed_public(seed).hex()}
    assert agent.refresh_hubs(cfg) and cfg["hubs"] == ["https://good.example"]


# ---------- updates ----------
@pytest.fixture
def update(agent, tmp_path, monkeypatch, capsys):
    me = tmp_path / "dnode" / "dnode.py"
    me.parent.mkdir(exist_ok=True)
    restarts = []
    real = subprocess.run
    monkeypatch.setattr(agent.subprocess, "run", lambda c, **k: restarts.append(c) or real(["true"]) if c[0] in ("systemctl", "launchctl") else real(c, **k))

    def go(github, store, installed=b'VERSION = "1.4.0"\n', tag="v0.11.16", args=("--yes",)):
        me.write_bytes(installed)
        restarts.clear()

        def download(url, most=0):
            if "api.github.com" in url:
                return json.dumps({"tag_name": tag}).encode()
            if url == f"https://raw.githubusercontent.com/bossbuilders/dogecoin.store/{tag}/deploy/node/dnode.py":
                return github
            assert url == "https://dogecoin.store/network/dnode.py"
            return store
        monkeypatch.setattr(agent, "download", download)
        try:
            agent.run_cli("update", *args)
            err = ""
        except (SystemExit, SyntaxError) as e:
            err = str(e)
        return me.read_bytes(), err + capsys.readouterr().out, list(restarts)
    go.dir = me.parent
    return go


NEW, OLD = b'VERSION = "1.5.0"\nprint(1)\n', b'VERSION = "1.4.0"\n'


def test_update_installs_what_both_agree_on(update):
    code, said, restarts = update(NEW, NEW)
    assert code == NEW and len(restarts) == 1 and "1.5.0" in said and (update.dir / "dnode.py.old").read_bytes() == OLD


@pytest.mark.parametrize("github,store,why", [
    (NEW, NEW + b"steal()\n", "STOP"),                                        # the store was broken into
    (NEW + b"steal()\n", NEW, "STOP"),                                        # or GitHub was
    (None, NEW, "couldn't be downloaded"), (NEW, None, "couldn't be downloaded"),
    (b'VERSION = "1.3.9"\n', b'VERSION = "1.3.9"\n', "older"),                 # an old one with a known hole
    (b"<html>", b"<html>", "older"), (b'VERSION = "1.5.0"\ndef (', b'VERSION = "1.5.0"\ndef (', ""),
])
def test_update_changes_nothing_when_in_doubt(update, github, store, why):
    code, said, restarts = update(github, store)
    assert code == OLD and restarts == [] and why in said


def test_update_odd_release_names_and_no_answer(update, monkeypatch):
    for tag in ("v1.2.3/../../evil", "main", None):
        assert update(NEW, NEW, tag=tag)[0] == OLD
    monkeypatch.setattr("builtins.input", lambda *_: "no")
    code, said, restarts = update(NEW, NEW, args=())
    assert code == OLD and restarts == [] and "Nothing was changed" in said
    assert "newest version" in update(OLD, OLD)[1]


# ---------- other people's programs ----------
def test_jobs_need_their_own_kernel_or_the_owners_word(agent, monkeypatch):
    ran, D = [], "sha256:" + "a" * 64
    job = {"image": D, "command": ["/x"], "cpu": 1, "ram_mb": 64, "seconds": 1}
    monkeypatch.setattr(agent, "_out", lambda *c: "")                         # no gVisor, and the image isn't here
    monkeypatch.setattr(agent.subprocess, "run", lambda c, **k: ran.append(c) or subprocess.CompletedProcess(c, 1))
    monkeypatch.setattr(agent.subprocess, "Popen", lambda *a, **k: pytest.fail("it ran"))
    assert agent.run_job(job, b"")[0] == "stopped" and "kernel" in agent.run_job(job, b"")[3] and ran == []
    for image, asks in ((D, False), ("docker.io/evil/x@" + D, False), ("ghcr.io/bossbuilders-evil/x@" + D, False), ("ghcr.io/bossbuilders/x@" + D, True)):
        ran.clear()
        assert agent.run_job({**job, "image": image}, b"", shared_kernel=True)[0] == "stopped"
        assert bool(ran) == asks, image                                       # downloads only our own
    assert "runsc" in agent.sandbox_command(job, "n", True) and "runsc" not in agent.sandbox_command(job, "n")
    monkeypatch.setattr(agent, "_out", lambda *c: "runc runsc " if c[1] == "info" else "")
    assert "kernel" not in agent.run_job(job, b"")[3]                          # gVisor is there: no need to ask


def test_sharing_says_what_plain_docker_means(agent, capsys, monkeypatch):
    monkeypatch.setattr(agent, "_out", lambda *c: "")
    agent.run_cli("share", "--jobs", "all")
    assert "no jobs will run yet" in capsys.readouterr().out and not agent.load()["share"].get("shared_kernel")
    agent.run_cli("share", "--shared-kernel", "yes")
    assert "no jobs will run" not in capsys.readouterr().out and agent.load()["share"]["shared_kernel"] is True


# ---------- the shop's payments ----------
HOUSE, OTHER = "DH5yaieqoZN36fDVciNyRueRGvGLR3mr7L", "DQthhiPAc5TD12DXca4LeNCu9W42RDY9hJ"


class Node:
    """Dogecoin Core with a long history."""
    def __init__(self, txs, inputs): self.txs, self.inputs, self.pages = txs, inputs, 0

    def call(self, method, params):
        if method == "listtransactions":
            _, n, skip, _ = params
            self.pages += 1
            return self.txs[::-1][skip:skip + n][::-1]
        if method == "getrawtransaction":
            t = params[0]
            if t.startswith("prev"):
                return {"vout": [{"scriptPubKey": {"addresses": [t[4:]]}}]}
            if t not in self.inputs:
                raise chain.ChainError("no such transaction")
            return {"vin": [{"txid": "prev" + self.inputs[t], "vout": 0}]}


def _tx(txid, cat="receive", addr=HOUSE, t=None):
    import time
    return {"txid": txid, "vout": 0, "category": cat, "address": addr, "amount": Decimal("5"), "confirmations": 3, "time": t or int(time.time())}


def test_old_payments_on_a_busy_node_are_still_found(app, monkeypatch):
    n = Node([_tx("mine")] + [_tx(f"x{i}", addr=OTHER) for i in range(2500)], {})
    monkeypatch.setattr(chain.DogecoinRPC, "_call", lambda self, m, p: n.call(m, p))
    with app.app_context():
        assert [o.txid for o in chain.DogecoinRPC().received(HOUSE)] == ["mine"] and n.pages == 3
        n = Node([_tx("a", t=1)] * 1000 + [_tx("b", t=1)] * 1000, {})           # long ago: doesn't read back for ever
        chain.DogecoinRPC().received(HOUSE)
        assert n.pages == 1


def test_change_is_told_from_a_sale_between_two_sellers(app, monkeypatch):
    txs = [t for i in ("change", "sale", "unknown") for t in (_tx(i, "send"), _tx(i))]
    n = Node(txs, {"change": HOUSE, "sale": OTHER})
    monkeypatch.setattr(chain.DogecoinRPC, "_call", lambda self, m, p: n.call(m, p))
    with app.app_context():
        assert {o.txid: o.from_self for o in chain.DogecoinRPC().received(HOUSE)} == {"change": True, "sale": False, "unknown": True}


# ---------- the wallet's own address ----------
def test_no_wallet_on_the_shops_own_address_in_production(app, client):
    from store import settings
    with app.app_context():
        settings.set_value("wallet_enabled", "1")
    assert b'data-open="1"' in client.get("/wallet/").data
    app.config["ENV"] = "production"
    assert b'data-open="1"' not in client.get("/wallet/").data and b"storewallet.js" not in client.get("/account/login").data
    app.config["WALLET_HOST"] = "wallet.dogecoin.store"
    assert b"storewallet.js" in client.get("/account/login").data


# ---------- the hourly look at the live wallet ----------
def test_the_live_wallet_check(app, tmp_path, monkeypatch):
    import importlib.util
    from werkzeug.serving import make_server

    from store import settings
    spec = importlib.util.spec_from_file_location("live", ROOT / "scripts/check-live-wallet.py")
    live = importlib.util.module_from_spec(spec); spec.loader.exec_module(live)

    def git(*a):                                                             # "the release" is what's in this folder
        if a[0] == "ls-tree":
            return "\n".join(str(p.relative_to(ROOT)) for p in (ROOT / "store/static/wallet").rglob("*") if p.is_file()).encode()
        return (ROOT / a[1].split(":", 1)[1]).read_bytes()
    monkeypatch.setattr(live, "git", git)
    with app.app_context():
        settings.set_value("wallet_enabled", "1")
    change = {}

    @app.after_request
    def tamper(r):
        from flask import request
        for path, f in change.items():
            if request.path == path:
                r.direct_passthrough = False
                r.set_data(f(r.get_data()))
        return r
    srv = make_server("127.0.0.1", 0, app)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    site = f"http://127.0.0.1:{srv.server_port}"
    try:
        assert live.problems(site, "v1") == []
        for path, f, why in ((f"/static/v/{app.config['ASSET_VERSION']}/wallet/vault.js", lambda b: b + b"steal()", "vault.js: NOT"), ("/static/js/qrcode-generator.js", lambda b: b + b" ", "qrcode-generator.js: NOT"),
                             ("/wallet/sw.js", lambda b: b + b" ", "sw.js: NOT"),
                             ("/wallet/", lambda b: b.replace(b"</body>", b"<script src=/static/js/evil.js></script></body>"), "evil.js"),
                             ("/wallet/connect", lambda b: b.replace(b"</body>", b"<script>steal()</script></body>"), "isn't part of the wallet"),
                             ("/wallet/release", lambda b: b.replace(b"release.js", b"other.js"), "doesn't load release.js")):
            change.clear(); change[path] = f
            bad = live.problems(site, "v1")
            assert any(why in b for b in bad) and len(bad) <= 2, bad
        change.clear(); change["/wallet/release"] = lambda b: b"gone"             # a live release from before that page is fine
        monkeypatch.setattr(live, "git", lambda *a: git(*a).replace(b"store/static/wallet/release.js\n", b"") if a[0] == "ls-tree" else git(*a))
        assert live.problems(site, "v1") == []
    finally:
        srv.shutdown()
    assert "can't be read" in live.problems("http://127.0.0.1:1", "v1")[0]


# ---------- pictures people upload ----------
def test_only_three_kinds_of_picture_are_ever_opened(app, monkeypatch):
    from PIL import Image, ImageFile
    from werkzeug.datastructures import FileStorage

    from store import images
    opened = []
    real = ImageFile.ImageFile.__init__
    monkeypatch.setattr(ImageFile.ImageFile, "__init__", lambda self, *a, **k: opened.append(type(self).format) or real(self, *a, **k))
    pic = Image.new("RGB", (20, 20), "red")

    def upload(kind):
        b = io.BytesIO(); pic.save(b, kind); b.seek(0); opened.clear()
        return images.save_image(FileStorage(b))
    with app.app_context():
        for kind in ("PNG", "JPEG", "WEBP"):
            assert upload(kind).endswith(".webp")
        for kind in ("GIF", "TIFF", "BMP", "TGA", "DDS", "ICO", "PCX", "SGI", "PPM"):
            with pytest.raises(images.UploadError):
                upload(kind)
            assert not set(opened) - {"PNG", "JPEG", "WEBP"}, kind             # refused without its reader ever running
