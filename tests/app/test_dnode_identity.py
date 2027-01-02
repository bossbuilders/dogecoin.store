"""Ðnode 1B/1C: node keys, signed requests, contributed resources, pause and withdraw, backup hubs."""
import base64
import hashlib
import json
import time
from pathlib import Path

import pytest
from signer import address, sign
from store import dnode_auth
from store.ed25519 import ed_public, ed_sign, ed_verify
from test_network import _agent, _on

ROOT = Path(__file__).resolve().parents[2]
BASE = "http://127.0.0.1:5080"


def test_ed25519_matches_rfc8032_and_a_real_library():
    # RFC 8032, section 7.1, test 3
    seed = bytes.fromhex("c5aa8df43f9f837bedb7442f31dcb7b166d38535076f094b85ce3a2e0b4458f7")
    assert ed_public(seed).hex() == "fc51cd8e6218a1a38da47ed00230f0580816ed13ba3303ac5deb911548908025"
    assert ed_sign(seed, b"\xaf\x82").hex() == ("6291d657deec24024827e69c3abe01a30ce548a284743a445e3680d7db5ac3ac"
                                                "18ff9b538d16f290ae67f760984dc6594a7c15e9716ed28dc027beceea1ec40a")
    lib = pytest.importorskip("cryptography.hazmat.primitives.asymmetric.ed25519")
    import os
    for i in range(20):
        s, m = os.urandom(32), os.urandom(i * 7)
        k = lib.Ed25519PrivateKey.from_private_bytes(s)
        assert k.public_key().public_bytes_raw() == ed_public(s) and k.sign(m) == ed_sign(s, m)
        assert ed_verify(ed_public(s), m, k.sign(m)) and not ed_verify(ed_public(s), m + b"x", k.sign(m))
    # a key of tiny order, and a signature with a too-large s, are refused
    assert not ed_verify((1).to_bytes(32, "little"), b"x", (1).to_bytes(32, "little") + bytes(32))
    sig = ed_sign(seed, b"x")
    L = 2 ** 252 + 27742317777372353535851937790883648493
    assert not ed_verify(ed_public(seed), b"x", sig[:32] + (int.from_bytes(sig[32:], "little") + L).to_bytes(32, "little"))


def test_agent_carries_the_same_ed25519():
    cut = lambda p: (ROOT / p).read_text().split("# --- ed25519")[1].split("# --- end ed25519")[0]
    assert cut("store/ed25519.py") == cut("deploy/node/dnode.py")


def enroll(app, client, priv=0xB1, seed=None, name="Key node"):
    seed = seed or hashlib.sha256(b"seed%d" % priv).digest()
    app.config["PUBLIC_BASE_URL"] = BASE
    sh = hashlib.sha256(b"sec").hexdigest()
    r = client.post("/network/api/pair", json={"name": name, "os": "linux", "version": "1.2.0", "secret_hash": sh, "public_key": ed_public(seed).hex(),
                                               "proof": base64.b64encode(ed_sign(seed, f"Dnode-Enroll-v1\n{sh}".encode())).decode()})
    if r.status_code != 200:
        return None, r
    code = r.json["code"]
    with app.app_context():
        from store import network
        pid = network.approve(code, address(priv), sign(priv, network.join_message(name, code, ed_public(seed).hex())))
    c = client.post("/network/api/claim", json={"code": code, "secret": "sec"}).json
    assert c["node"] == pid and c["token"] is None                 # its key is its identity: no shared token
    return pid, seed


def call(client, pid, seed, path, body=None, aud=BASE, ts=None, nonce=None, sent=None, tail="0"):
    raw = json.dumps(body or {}).encode()
    ts, nonce = str(ts or int(time.time())), nonce or hashlib.sha256(f"{time.time_ns()}{tail}".encode()).hexdigest()[:32]
    sig = ed_sign(seed, dnode_auth.message(aud, pid, path, ts, nonce, raw))
    return client.post(path, data=raw if sent is None else sent, headers={
        "Content-Type": "application/json", "X-Dnode-Node": pid, "X-Dnode-Ts": ts, "X-Dnode-Nonce": nonce,
        "X-Dnode-Sig": base64.b64encode(sig).decode()})


OFFER = "/network/api/v1/offer"


def test_enrolling_needs_the_key_and_the_wallet(app, client):
    _on(app)
    pid, seed = enroll(app, client)
    assert pid
    assert enroll(app, client, 0xB2, seed)[0] is None                          # one key, one node
    sh = hashlib.sha256(b"sec").hexdigest()
    bad = client.post("/network/api/pair", json={"name": "x", "secret_hash": sh, "public_key": ed_public(b"1" * 32).hex(),
                                                 "proof": base64.b64encode(ed_sign(b"2" * 32, b"x")).decode()})
    assert bad.status_code == 400
    # the owner signs a message that names the node's key; signing one without it isn't enough
    s2 = b"3" * 32
    code = client.post("/network/api/pair", json={"name": "y", "secret_hash": sh, "public_key": ed_public(s2).hex(),
                       "proof": base64.b64encode(ed_sign(s2, f"Dnode-Enroll-v1\n{sh}".encode())).decode()}).json["code"]
    assert dnode_auth.fingerprint(ed_public(s2).hex()) in client.get(f"/network/join?code={code}").data.decode()
    with app.app_context():
        from store import network
        with pytest.raises(network.NetworkError):
            network.approve(code, address(1), sign(1, network.join_message("y", code)))


def test_signed_requests(app, client):
    _on(app)
    pid, seed = enroll(app, client)
    assert call(client, pid, seed, OFFER).status_code == 200
    n = "cd" * 16
    assert call(client, pid, seed, OFFER, nonce=n).status_code == 200
    assert call(client, pid, seed, OFFER, nonce=n).status_code == 401                         # replay
    assert call(client, pid, b"9" * 32, OFFER).status_code == 401                             # wrong key
    assert call(client, pid, seed, OFFER, aud="https://evil.example").status_code == 401       # signed for another site
    assert call(client, pid, seed, OFFER, sent=b'{"offer":{"cpu":9}}').status_code == 401      # changed on the way
    late = call(client, pid, seed, OFFER, ts=int(time.time()) - 500)
    assert late.status_code == 401 and abs(late.json["time"] - time.time()) < 5
    assert call(client, "nnope", seed, OFFER).status_code == 401
    assert client.post(OFFER, json={}).status_code == 401


def test_offer_is_never_more_than_the_machine_has(app, client):
    _on(app)
    pid, seed = enroll(app, client)
    r = call(client, pid, seed, OFFER, {"hardware": {"cpu": 4, "ram_mb": 8000, "gpus": []},
                                        "offer": {"cpu": 64, "ram_mb": 4000, "gpu": 8, "storage_gb": -5, "bandwidth_gb_day": True, "kinds": ["b", "a", 3]}})
    assert r.json["offer"] == {"cpu": 4, "ram_mb": 4000, "gpu": 0, "storage_gb": 0, "bandwidth_gb_day": 0, "media": False, "kinds": ["a", "b"]}
    pid2, seed2 = enroll(app, client, 0xB9)
    with app.app_context():
        from store import network
        from store.db import query
        assert network.offer(query("SELECT id FROM network_nodes WHERE public_id=?", (pid2,), one=True)["id"]) == {}   # nothing by default


def test_withdraw_ends_everything(app, client):
    _on(app)
    pid, seed = enroll(app, client)
    assert call(client, pid, seed, "/network/api/v1/withdraw").status_code == 200
    assert call(client, pid, seed, OFFER).status_code == 401
    with app.app_context():
        from store import network
        assert pid in network.sync({}) and pid not in network.node_keys()


def test_paused_nodes_are_not_used_and_earn_nothing(app, client, monkeypatch):
    _on(app)
    import store.network as N
    t = {"v": 3_000_000}
    monkeypatch.setattr(N, "now", lambda: t["v"])
    app.config["FAKE_TIP"] = 100
    pid, _ = enroll(app, client)
    with app.app_context():
        from store.db import query
        for _ in range(3):
            N.sync({pid: {"height": 100, "indexer": True, "index_height": 100, "paused": True}})
            t["v"] += 60
        r = query("SELECT * FROM network_nodes WHERE public_id=?", (pid,), one=True)
        assert r["points"] == 0 and not N.index_ready(r)


def test_backup_hubs_use_their_own_secret(app, client):
    import hmac
    _on(app)
    app.config["NETWORK_EXTRA_HUBS"] = "https://hub2.example/network/hub|second-hub-secret-1234, http://plain.example|second-hub-secret-1234, https://x.example|short"
    pid, _ = enroll(app, client)
    raw = json.dumps({"ts": int(time.time()), "online": {pid: {"height": 5}}}).encode()

    def go(hub, secret, ip="203.0.113.9"):
        return client.post("/network/internal/sync", data=raw, environ_base={"REMOTE_ADDR": ip}, headers={
            "X-Hub-Id": hub, "X-Hub-Signature": hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest(), "Content-Type": "application/json"})
    ok = go("hub2", "second-hub-secret-1234")
    assert ok.status_code == 200 and ok.json["audience"] == "https://hub2.example/network/hub" and pid in ok.json["keys"]
    assert go("hub2", "test-network-hub-secret").status_code == 403           # one hub's secret is no use for another
    assert go("main", "test-network-hub-secret").status_code == 404           # the main hub only talks from this server
    assert go("hub3", "second-hub-secret-1234").status_code == 404            # plain http and short secrets are ignored
    with app.app_context():
        import store.network as N
        asked = []

        class R:
            status_code = 200
            def json(self): return {"replies": {pid: {"status": 200}, "nother": {"status": 200}}}
        orig, N.requests.post = N.requests.post, lambda url, **k: asked.append(url) or R()
        try:
            assert N._hub_ask([pid], "/blockcount") == {pid: {"status": 200}}  # answers for nodes we didn't ask are dropped
        finally:
            N.requests.post = orig
        assert asked == ["https://hub2.example/network/hub/internal/ask"]


def test_signed_directory(app, client, tmp_path, monkeypatch):
    _on(app)
    app.config.update(NETWORK_DIRECTORY_KEY="42" * 32, PUBLIC_BASE_URL=BASE, NETWORK_EXTRA_HUBS="https://hub2.example/network/hub|second-hub-secret-1234")
    pid, _ = enroll(app, client)
    d = client.get("/network/api/v1/directory").json
    body = json.loads(d["directory"])
    assert body["hubs"] == [BASE + "/network/hub", "https://hub2.example/network/hub"] and body["nodes"][0]["id"] == pid
    assert address(0xB1) not in d["directory"]                                 # owners stay shortened
    pages = {"/network/api/v1/directory": json.dumps(d)}
    mod, cfg, srv = _agent(tmp_path, monkeypatch, pages)
    try:
        me = {"store": cfg["indexer"], "directory_key": d["key"], "hubs": ["https://old"]}
        assert mod.refresh_hubs(me) and me["hubs"] == body["hubs"]
        for bad in ({**d, "directory": d["directory"].replace("hub2.example", "evil.example")}, {**d, "signature": None}, {}):
            pages["/network/api/v1/directory"] = json.dumps(bad)
            me["hubs"] = ["https://old"]
            assert not mod.refresh_hubs(me) and me["hubs"] == ["https://old"]
    finally:
        srv.shutdown()


# ---------- the owner's controls, on their own computer ----------
def test_agent_key_and_controls(tmp_path, monkeypatch, capsys):
    import os
    mod, _, srv = _agent(tmp_path, monkeypatch, {})
    srv.shutdown()
    seed = mod.node_seed(create=True)
    assert mod.node_seed(create=True) == seed and os.stat(mod.KEYFILE).st_mode & 0o777 == 0o600
    os.chmod(mod.KEYFILE, 0o644)
    with pytest.raises(SystemExit):
        mod.node_seed()
    os.chmod(mod.KEYFILE, 0o600)
    monkeypatch.setattr(mod, "hardware", lambda: {"cpu": 4, "ram_mb": 8192, "disk_free_gb": 100, "gpus": []})

    def run(*argv):
        monkeypatch.setattr("sys.argv", ["dnode.py", *argv])
        mod.main()
    ac, batt = {"on_ac": True, "battery": 80}, {"on_ac": False, "battery": 80}
    at = lambda h: time.struct_time((2026, 1, 1, h, 0, 0, 0, 1, 0))
    assert not mod.may_work(mod.load(), at(12), ac)                            # nothing is shared by default
    run("share", "--cpu", "2", "--ram", "4", "--hours", "22-7")
    c = mod.load()
    assert c["share"] == {"cpu": 2, "ram_mb": 4096, "hours": [22, 7]}
    assert mod.may_work(c, at(23), ac) and mod.may_work(c, at(3), ac) and not mod.may_work(c, at(12), ac)
    assert not mod.may_work(c, at(23), batt)                                   # not on battery unless allowed
    run("share", "--on-battery", "yes", "--min-battery", "70", "--hours", "always")
    c = mod.load()
    assert mod.may_work(c, at(12), batt) and not mod.may_work(c, at(12), {"on_ac": False, "battery": 60})
    for bad in (["--cpu", "5"], ["--gpu", "1"], ["--hours", "25-3"], ["--storage", "101"]):
        with pytest.raises(SystemExit):
            run("share", *bad)
    run("pause"); assert not mod.may_work(mod.load(), at(12), ac)
    run("resume"); assert mod.may_work(mod.load(), at(12), ac)
    run("share", "--off"); assert "share" not in mod.load() and not mod.may_work(mod.load(), at(12), ac)


# ---------- ÐMedia: the media role ----------
MEDIA = "/network/api/v1/media-nodes"


def test_media_node_list_is_trusted_opted_in_and_signed(app, client):
    _on(app)
    app.config.update(NETWORK_DIRECTORY_KEY="42" * 32)
    hw = {"cpu": 4, "ram_mb": 8000, "gpus": []}
    mac, mac_seed = enroll(app, client, 0xB1)                   # trusted, media on, may hold private rooms
    peer, peer_seed = enroll(app, client, 0xB2)                 # trusted, media on
    quiet, quiet_seed = enroll(app, client, 0xB3)               # trusted, media off
    stranger, stranger_seed = enroll(app, client, 0xB4)         # media on, not trusted
    for pid, seed, media in ((mac, mac_seed, True), (peer, peer_seed, True), (quiet, quiet_seed, False), (stranger, stranger_seed, True)):
        assert call(client, pid, seed, OFFER, {"hardware": hw, "offer": {"media": media}}).json["offer"]["media"] is media
    with app.app_context():
        from store.db import execute
        for pid in (mac, peer, quiet):
            execute("UPDATE network_nodes SET trusted=1 WHERE public_id=?", (pid,))
    app.config["NETWORK_MEDIA_PRIVATE_NODES"] = mac
    d = client.get(MEDIA).json
    assert ed_verify(bytes.fromhex(d["key"]), b"Dnode-Media-v1\n" + d["directory"].encode(), bytes.fromhex(d["signature"]))
    assert d["key"] == ed_public(bytes.fromhex("42" * 32)).hex()
    got = {n["id"]: n for n in json.loads(d["directory"])["nodes"]}
    assert set(got) == {mac, peer}                             # not the one that didn't opt in, not the untrusted one
    assert got[mac] == {"id": mac, "publicKey": ed_public(mac_seed).hex(), "privateRooms": True}
    assert got[peer]["privateRooms"] is False
    assert "owner" not in d["directory"] and address(0xB1) not in d["directory"]
    assert call(client, peer, peer_seed, "/network/api/v1/withdraw").status_code == 200
    assert {n["id"] for n in json.loads(client.get(MEDIA).json["directory"])["nodes"]} == {mac}


def test_agent_media_role(tmp_path, monkeypatch, capsys):
    mod, _, srv = _agent(tmp_path, monkeypatch, {})
    srv.shutdown()
    mod.node_seed(create=True)
    monkeypatch.setattr(mod, "hardware", lambda: {"cpu": 4, "ram_mb": 8192, "disk_free_gb": 100, "gpus": []})
    dm = tmp_path / "dmedia"
    (dm / "server" / "src").mkdir(parents=True)
    (dm / "server" / "src" / "index.js").write_text("")

    def run(*argv):
        monkeypatch.setattr("sys.argv", ["dnode.py", *argv])
        mod.main()
    good = ["media", "--dmedia", str(dm), "--anchor", "wss://media.example/v1/node", "--anchor-key", "A" * 43, "--public-ip", "203.0.113.7"]
    with pytest.raises(SystemExit, match="(?s)could read your files.*internet address"):    # says what it means first, and sets nothing up
        run(*good)
    assert "media" not in mod.load()
    good.append("--accept-risks")
    for i, bad in ((4, "ws://media.example"), (6, "short"), (8, "not an ip"), (2, str(tmp_path))):
        args = list(good)
        args[i] = bad
        with pytest.raises(SystemExit):
            run(*args)
    run(*good)
    assert "40000-40001" in capsys.readouterr().out                # tells the owner which ports to forward

    class Proc:
        def __init__(self, cmd, env, cwd):
            self.cmd, self.env, self.code, Proc.last = cmd, env, None, self
        def poll(self): return self.code
        def terminate(self): self.code = 0
        def wait(self, timeout=None): return 0
        @property
        def returncode(self): return self.code
    monkeypatch.setenv("SOME_SECRET", "x")
    role = mod.MediaRole(popen=Proc)
    cfg = {**mod.load(), "node": "n0a1b2c3d4e5f", "signed": True}
    role.tick(cfg)
    assert role.proc is None                                      # set up, but not turned on
    run("share", "--media", "yes")
    cfg = {**mod.load(), "node": "n0a1b2c3d4e5f", "signed": True}
    role.tick(cfg)
    env = role.proc.env
    assert "SOME_SECRET" not in env                              # nothing of the owner's own settings goes along
    assert env["DMEDIA_MODE"] == "node" and env["DMEDIA_NODE_ID"] == "n0a1b2c3d4e5f"
    assert env["DMEDIA_NODE_PRIVATE_KEY_FILE"] == mod.KEYFILE      # its paired key, used where it is: never copied
    assert env["DMEDIA_ANCHOR_URL"] == "wss://media.example/v1/node" and env["DMEDIA_RTC_ANNOUNCED_ADDRESS"] == "203.0.113.7"
    assert env["DMEDIA_ENV"] == "production" and env["DMEDIA_SERVE_DEMO"] == "0"
    assert Proc.last.cmd == ["node", str(dm / "server" / "src" / "index.js")]
    first = role.proc
    first.code = 1                                                # it crashed: restarted after a wait
    role.tick(cfg)
    assert role.proc is None and role.started > time.time()
    role.started = 0
    role.tick(cfg)
    assert role.proc is not None and role.proc is not first
    role.tick({**cfg, "paused": True})                            # pause stops it
    assert role.proc is None
    role.tick({**cfg, "withdrawn": True})
    assert role.proc is None
    run("share", "--media", "no")
    role.tick({**mod.load(), "node": "n0a1b2c3d4e5f", "signed": True})
    assert role.proc is None
    run("media", "--off")
    assert "media" not in mod.load()


def test_agent_media_coordinator(tmp_path, monkeypatch, capsys):
    mod, _, srv = _agent(tmp_path, monkeypatch, {})
    srv.shutdown()
    mod.node_seed(create=True)
    dm = tmp_path / "dmedia"
    (dm / "server" / "src").mkdir(parents=True)
    (dm / "server" / "src" / "index.js").write_text("")

    def run(*argv):
        monkeypatch.setattr("sys.argv", ["dnode.py", *argv])
        mod.main()
    base = ["media", "--dmedia", str(dm), "--public-ip", "203.0.113.7", "--accept-risks"]
    cfg = mod.load()
    cfg.pop("directory_key", None)
    mod.save(cfg)
    with pytest.raises(SystemExit):
        run(*base, "--public-url", "wss://m1.example.net")        # needs the store's directory key to check the list
    cfg = {**mod.load(), "directory_key": "ab" * 32}
    mod.save(cfg)
    for bad in ("https://m1.example.net", "wss://m1 example", "wss://"):
        with pytest.raises(SystemExit):
            run(*base, "--public-url", bad)
    run(*base, "--public-url", "wss://m1.example.net/v1/signal")
    assert "HTTPS proxy" in capsys.readouterr().out
    cfg = {**mod.load(), "node": "n0a1b2c3d4e5f", "signed": True, "store": "https://dogecoin.store", "share": {"media": True}}
    env = mod.media_env(cfg)
    assert env["DMEDIA_MODE"] == "anchor" and env["DMEDIA_MESH"] == "1" and env["DMEDIA_ANCHOR_PRIVATE_KEY_FILE"] == mod.KEYFILE
    assert env["DMEDIA_NODE_ID"] == "n0a1b2c3d4e5f" and env["DMEDIA_ANCHOR_LOCAL_MEDIA"] == "all"
    assert env["DMEDIA_NODES_URL"] == "https://dogecoin.store/network/api/v1/media-nodes/members"
    assert env["DMEDIA_NODES_DIRECTORY_KEY"] == "ab" * 32 and env["DMEDIA_NODES_CACHE_FILE"].startswith(mod.HOME)
    assert env["DMEDIA_HOST"] == "127.0.0.1" and "DMEDIA_ANCHOR_URL" not in env
    assert not any("SECRET" in k for k in env if k.startswith("DMEDIA_"))                  # no webhook secret: apps come from the signed list
    assert mod.media_wanted(cfg)
    old = {**cfg, "media": {k: v for k, v in cfg["media"].items() if k != "notice_accepted"}}
    assert not mod.media_wanted(old)                              # set up before the notice: must set up again
    sent = {}
    monkeypatch.setattr(mod, "call", lambda c, base, path, body: (sent.update(body), (200, {}))[1])
    monkeypatch.setattr(mod, "hardware", lambda: {"cpu": 4, "ram_mb": 8192, "disk_free_gb": 100, "gpus": []})
    assert mod.send_offer(cfg)
    assert sent["offer"]["media"] is True and sent["offer"]["media_url"] == "wss://m1.example.net/v1/signal"
    assert mod.send_offer({**cfg, "share": {"media": False}}) and "media_url" not in sent["offer"]


def test_media_members_list_needs_a_trusted_node_or_an_app(app, client):
    _on(app)
    app.config.update(NETWORK_DIRECTORY_KEY="42" * 32)
    hw = {"cpu": 4, "ram_mb": 8000, "gpus": []}
    mac, mac_seed = enroll(app, client, 0xC1)
    peer, peer_seed = enroll(app, client, 0xC2)
    stranger, stranger_seed = enroll(app, client, 0xC3)
    url = "wss://m1.example.net/v1/signal"
    r = call(client, mac, mac_seed, OFFER, {"hardware": hw, "offer": {"media": True, "media_url": url}})
    assert r.json["offer"]["media_url"] == url
    assert "media_url" not in call(client, peer, peer_seed, OFFER, {"hardware": hw, "offer": {"media": True, "media_url": "http://x"}}).json["offer"]
    assert "media_url" not in call(client, stranger, stranger_seed, OFFER, {"hardware": hw, "offer": {"media": False, "media_url": url}}).json["offer"]
    call(client, stranger, stranger_seed, OFFER, {"hardware": hw, "offer": {"media": True}})
    with app.app_context():
        from store.db import execute
        for pid in (mac, peer):
            execute("UPDATE network_nodes SET trusted=1 WHERE public_id=?", (pid,))
    app_seed = bytes(range(32))
    app.config["NETWORK_MEDIA_APPS"] = "lived:" + ed_public(app_seed).hex() + ",bad id:zz"
    # The public list never carries the address.
    d = client.get(MEDIA).json
    assert "m1.example.net" not in json.dumps(d) and "anchorUrl" not in d["directory"]
    MEMBERS = MEDIA + "/members"
    assert client.post(MEMBERS).status_code == 401                # nobody unsigned
    assert call(client, stranger, stranger_seed, MEMBERS).status_code == 401   # not an untrusted node
    d = call(client, peer, peer_seed, MEMBERS).json               # a trusted node gets it
    assert ed_verify(bytes.fromhex(d["key"]), b"Dnode-Media-Members-v1\n" + d["directory"].encode(), bytes.fromhex(d["signature"]))
    assert not ed_verify(bytes.fromhex(d["key"]), b"Dnode-Media-v1\n" + d["directory"].encode(), bytes.fromhex(d["signature"]))
    body = json.loads(d["directory"])
    got = {n["id"]: n for n in body["nodes"]}
    assert got[mac]["anchorUrl"] == url and "anchorUrl" not in got[peer]
    assert body["apps"] == [{"id": "lived", "publicKey": ed_public(app_seed).hex()}]
    assert client.get(MEMBERS).status_code == 405

    def app_call(app_id, seed, path=MEMBERS, aud=BASE, nonce=None, ts=None):
        import os
        ts = str(ts or int(time.time()))
        nonce = nonce or os.urandom(16).hex()
        msg = dnode_auth.app_message(aud, app_id, path, ts, nonce, b"")
        return client.post(path, headers={"X-Dmedia-App": app_id, "X-Dmedia-Ts": ts, "X-Dmedia-Nonce": nonce,
                                          "X-Dmedia-Sig": base64.b64encode(ed_sign(seed, msg)).decode()})
    r = app_call("lived", app_seed)
    assert r.status_code == 200 and json.loads(r.json["directory"])["nodes"]
    assert app_call("lived", bytes(32)).status_code == 401        # wrong key
    assert app_call("other", app_seed).status_code == 401         # unknown app
    assert app_call("lived", app_seed, aud="https://elsewhere.example").status_code == 401
    assert app_call("lived", app_seed, ts=int(time.time()) - 600).status_code == 401
    n = "ab" * 16
    assert app_call("lived", app_seed, nonce=n).status_code == 200
    assert app_call("lived", app_seed, nonce=n).status_code == 401   # no replay


def test_agent_relay_role(tmp_path, monkeypatch, capsys):
    mod, _, srv = _agent(tmp_path, monkeypatch, {})
    srv.shutdown()
    monkeypatch.setattr(mod, "hardware", lambda: {"cpu": 4, "ram_mb": 8192, "disk_free_gb": 100, "gpus": []})
    root = str(Path(__file__).resolve().parents[2])

    def run(*argv):
        monkeypatch.setattr("sys.argv", ["dnode.py", *argv])
        mod.main()
    good = ["relay", "--code", root, "--peer", "wss://relay.example/dsocial"]
    with pytest.raises(SystemExit, match="only connects outward"):    # says what it means first, and sets nothing up
        run(*good)
    assert "relay" not in mod.load()
    good.append("--accept-risks")
    for bad in (["--peer", "ws://relay.example/x"], ["--peer", "wss://x/;rm"], ["--url", "https://x"], ["--copy", "some"], ["--port", "80"], ["--code", str(tmp_path)]):
        with pytest.raises(SystemExit):
            run(*good, *bad)
    with pytest.raises(SystemExit):
        run("relay", "--code", root, "--accept-risks")                # a home node with nobody to talk to
    run(*good)

    class Proc:
        returncode = None
        def __init__(self, cmd, env, cwd): self.cmd, self.env = cmd, env
        def poll(self): return self.returncode
        def terminate(self): self.returncode = 0
        def wait(self, timeout=None): return 0
    monkeypatch.setenv("SOME_SECRET", "x")
    role = mod.RelayRole(popen=Proc)
    role.tick(mod.load())
    assert role.proc is None                                      # set up, but not turned on
    run("share", "--relay", "yes", "--storage", "7")
    role.tick(mod.load())
    first, cmd = role.proc, role.proc.cmd
    assert cmd[cmd.index("--storage") + 1] == "7" and "--url" not in cmd
    assert mod.KEYFILE not in " ".join(cmd) + " ".join(first.env.values()) and "SOME_SECRET" not in first.env
    first.returncode = 1                                          # it crashed: restarted after a wait
    role.tick(mod.load())
    assert role.proc is None and role.at > time.time()
    role.at = 0
    role.tick(mod.load())
    second = role.proc
    run("share", "--storage", "9")                                # a changed setting takes effect
    role.tick(mod.load())
    assert role.proc is not second and "9" in role.proc.cmd
    run("pause")
    role.tick(mod.load())
    assert role.proc is None
    run("resume")
    run("relay", "--off")
    role.tick(mod.load())
    assert role.proc is None and "relay" not in mod.load()
