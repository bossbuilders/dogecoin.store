"""ÐMedia in one step for trusted Ðnodes: the store's setup, bundle and port-check answers, and `dnode.py media --setup`."""
import base64
import hashlib
import io
import json
import tarfile
import time

import pytest
from store.ed25519 import ed_public, ed_sign
from test_dnode_identity import call, enroll
from test_network import _agent, _on

SETUP, BUNDLE, CHECK = "/network/api/v1/media/setup", "/network/api/v1/media/bundle", "/network/api/v1/media/check"
NAME = "dmedia-server-0.1.0-9e5312774277"


def bundle_bytes(name=NAME, extra=None):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for path, text in [(f"{name}/package.json", "{}"), (f"{name}/server/src/index.js", "")] + (extra or []):
            data = text.encode()
            info = tarfile.TarInfo(path)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def trust(app, pid):
    with app.app_context():
        from store.db import execute
        execute("UPDATE network_nodes SET trusted=1 WHERE public_id=?", (pid,))


def test_store_gives_media_setup_only_to_trusted_nodes(app, client, tmp_path, monkeypatch):
    _on(app)
    client.environ_base["REMOTE_ADDR"] = "8.8.4.4"
    node, seed = enroll(app, client, 0xD1)
    assert call(client, node, seed, SETUP).json == {"ok": True, "trusted": False}        # untrusted: learns only that
    assert call(client, node, seed, BUNDLE).status_code == 403
    assert call(client, node, seed, CHECK, {"ports": [40000]}).status_code == 403
    assert client.post(SETUP).status_code == 401                                     # unsigned: nothing
    trust(app, node)
    got = call(client, node, seed, SETUP).json
    assert got["trusted"] and got["your_ip"] == "8.8.4.4" and got["bundle"] is None     # no bundle configured yet
    assert call(client, node, seed, BUNDLE).status_code == 404
    for name in ("other.tgz", NAME + ".tar"):                                          # only a file named like a bundle
        (tmp_path / name).write_bytes(b"x")
        app.config["DMEDIA_BUNDLE_FILE"] = str(tmp_path / name)
        assert call(client, node, seed, SETUP).json["bundle"] is None
    data = bundle_bytes()
    (tmp_path / f"{NAME}.tgz").write_bytes(data)
    app.config["DMEDIA_BUNDLE_FILE"] = str(tmp_path / f"{NAME}.tgz")
    info = call(client, node, seed, SETUP).json["bundle"]
    assert info == {"name": NAME, "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}
    b = call(client, node, seed, BUNDLE).json
    assert base64.b64decode(b["data"]) == data and b["sha256"] == info["sha256"]
    # The port check connects back only to the caller's own address, only on the ports asked, at most 8.
    tried = []
    from store.views import network as views

    def fake_connect(addr, timeout):
        tried.append(addr)
        if addr[1] != 40000:
            raise OSError("refused")
        return io.BytesIO()
    monkeypatch.setattr(views.socket, "create_connection", fake_connect)
    r = call(client, node, seed, CHECK, {"ports": [40000, 443, 40001]}).json
    assert r["open"] == {"443": False, "40000": True, "40001": False}
    assert {a[0] for a in tried} == {"8.8.4.4"}
    for bad in ([], list(range(40000, 40009)), [22], ["40000"], "40000"):
        assert call(client, node, seed, CHECK, {"ports": bad}).status_code == 400
    client.environ_base["REMOTE_ADDR"] = "10.0.0.5"                                   # a private address: never connected to
    assert call(client, node, seed, CHECK, {"ports": [40000]}).status_code == 400
    assert call(client, node, seed, SETUP).json["your_ip"] is None


def _setup_agent(tmp_path, monkeypatch, answers):
    mod, _, srv = _agent(tmp_path, monkeypatch, {})
    srv.shutdown()
    mod.node_seed(create=True)
    monkeypatch.setattr(mod, "MEDIA_DIR", str(tmp_path / "dmedia"))
    cfg = {**mod.load(), "signed": True, "node": "n0a1b2c3d4e5f", "store": "https://dogecoin.store", "directory_key": "42" * 32}
    mod.save(cfg)
    asked = []

    def media_store(c, path, body=None):
        asked.append(path)
        return answers[path] if not callable(answers[path]) else answers[path](body)
    monkeypatch.setattr(mod, "media_store", media_store)
    monkeypatch.setattr(mod, "node_version", lambda: (22, 13))
    monkeypatch.setattr(mod, "shutil_which", lambda name: f"/opt/homebrew/bin/{name}")
    npm = []

    class Done:
        returncode = 0
    monkeypatch.setattr(mod.subprocess, "run", lambda cmd, cwd=None, timeout=None: (npm.append((cmd, cwd)), (tmp_path / cwd / "node_modules" / "mediasoup").mkdir(parents=True), Done)[2])
    return mod, asked, npm


def test_agent_media_setup_in_one_step(tmp_path, monkeypatch, capsys):
    data = bundle_bytes()
    info = {"name": NAME, "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}
    answers = {"setup": (200, {"ok": True, "trusted": True, "your_ip": "8.8.4.4", "bundle": info}),
               "bundle": (200, {"ok": True, **info, "data": base64.b64encode(data).decode()}),
               "check": lambda body: (200, {"ok": True, "open": {str(p): True for p in body["ports"]}})}
    mod, asked, npm = _setup_agent(tmp_path, monkeypatch, answers)
    mapped = []
    monkeypatch.setattr(mod, "upnp_control", lambda: ("http://192.168.1.1:5000/ctl", "urn:schemas-upnp-org:service:WANIPConnection:1", "192.168.1.20"))
    monkeypatch.setattr(mod, "upnp_call", lambda ctl, action, args, timeout=5: (mapped.append((action, dict(args))), "<NewExternalIPAddress>8.8.4.4</NewExternalIPAddress>")[1])

    def run(*argv):
        monkeypatch.setattr("sys.argv", ["dnode.py", *argv])
        mod.main()
    with pytest.raises(SystemExit, match="(?s)Ports on your router.*internet address"):           # the notice first; nothing set up
        run("media", "--setup")
    assert "media" not in mod.load() and not asked
    with pytest.raises(SystemExit, match="--domain"):
        run("media", "--setup", "--domain", "bad name", "--accept-risks")
    run("media", "--setup", "--domain", "calls.example.net", "--accept-risks")
    out = capsys.readouterr().out
    cfg = mod.load()
    m = cfg["media"]
    assert cfg["share"]["media"] is True and m["auto"] and m["notice_accepted"]
    assert m["public_url"] == "wss://calls.example.net" and m["public_ip"] == "8.8.4.4" and m["ffmpeg"].endswith("ffmpeg")
    assert m["dmedia"] == str(tmp_path / "dmedia" / NAME)
    assert m["node_bin"] == "/opt/homebrew/bin/node" and m["caddy_bin"] == "/opt/homebrew/bin/caddy"   # the service's PATH lacks Homebrew
    assert npm == [(["npm", "ci", "--omit=dev", "--no-audit", "--no-fund"], npm[0][1])]
    adds = {(a["NewProtocol"], a["NewExternalPort"], a["NewInternalPort"]) for act, a in mapped if act == "AddPortMapping"}
    assert adds == {("UDP", 40000, 40000), ("TCP", 40000, 40000), ("UDP", 40001, 40001), ("TCP", 40001, 40001), ("TCP", 80, 8080), ("TCP", 443, 8443)}
    assert all(a["NewInternalClient"] == "192.168.1.20" for act, a in mapped if act == "AddPortMapping")
    caddy = open(mod.os.path.join(mod.HOME, "Caddyfile")).read()
    assert "calls.example.net {" in caddy and "reverse_proxy 127.0.0.1:7880" in caddy and "https_port 8443" in caddy
    assert "router opened" in out and "point calls.example.net" in out and "forward UDP" not in out   # UPnP did the ports
    assert mod.media_wanted({**cfg, "signed": True})
    # A second run reuses the installed copy, and closes what the old setup opened before opening the new ports.
    mapped.clear()
    run("media", "--setup", "--accept-risks", "--no-upnp")
    assert len(npm) == 1 and not mapped and mod.load()["media"]["public_url"] == ""
    assert "forward UDP and TCP 40000-40001" in capsys.readouterr().out
    run("media", "--check")
    assert "TCP 40000: reachable" in capsys.readouterr().out


def test_agent_media_setup_refuses_what_it_should(tmp_path, monkeypatch, capsys):
    data = bundle_bytes()
    info = {"name": NAME, "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}
    answers = {"setup": (200, {"ok": True, "trusted": False}), "bundle": (200, {})}
    mod, asked, npm = _setup_agent(tmp_path, monkeypatch, answers)
    monkeypatch.setattr(mod, "upnp_control", lambda: None)

    def run(*argv):
        monkeypatch.setattr("sys.argv", ["dnode.py", *argv])
        mod.main()
    with pytest.raises(SystemExit, match="isn't trusted yet"):
        run("media", "--setup", "--accept-risks")
    answers["setup"] = (200, {"ok": True, "trusted": True, "your_ip": "8.8.4.4", "bundle": info})
    answers["bundle"] = (200, {**info, "data": base64.b64encode(data + b"x").decode()})       # changed on the way
    with pytest.raises(SystemExit, match="didn't arrive intact"):
        run("media", "--setup", "--accept-risks")
    evil = bundle_bytes(extra=[(f"{NAME}/../../escape.txt", "x")])
    answers["setup"] = (200, {"ok": True, "trusted": True, "your_ip": "8.8.4.4", "bundle": {**info, "sha256": hashlib.sha256(evil).hexdigest()}})
    answers["bundle"] = (200, {**info, "data": base64.b64encode(evil).decode()})
    with pytest.raises(SystemExit, match="holds something it shouldn't"):
        run("media", "--setup", "--accept-risks")
    assert not (tmp_path / "escape.txt").exists() and not npm and "media" not in mod.load()
    monkeypatch.setattr(mod, "node_version", lambda: (18, 0))
    with pytest.raises(SystemExit, match="Node.js 20"):
        run("media", "--setup", "--accept-risks")


def test_media_node_picks_a_coordinator_and_follows_its_address(tmp_path, monkeypatch):
    mod, _, srv = _agent(tmp_path, monkeypatch, {})
    srv.shutdown()
    seed = bytes.fromhex("42" * 32)
    a_key, b_key = ed_public(b"a" * 32).hex(), ed_public(b"b" * 32).hex()
    text = json.dumps({"v": 1, "nodes": [{"id": "na", "publicKey": a_key, "anchorUrl": "wss://a.example/v1/signal"},
                                         {"id": "nb", "publicKey": b_key, "anchorUrl": "wss://b.example"},
                                         {"id": "nc", "publicKey": a_key}]})
    members = {"directory": text, "signature": ed_sign(seed, b"Dnode-Media-Members-v1\n" + text.encode()).hex()}
    cfg = {"node": "nself", "directory_key": ed_public(seed).hex()}
    got = mod.pick_anchor(cfg, members)
    assert got in {("wss://a.example/v1/node", a_key), ("wss://b.example/v1/node", b_key)}
    assert mod.pick_anchor(cfg, members) == got                                        # the same pick every time
    assert mod.pick_anchor(cfg, {**members, "signature": ed_sign(seed, b"Dnode-Media-v1\n" + text.encode()).hex()}) is None
    assert mod.pick_anchor({**cfg, "node": "na"}, members)[0] == "wss://b.example/v1/node"   # never itself

    class Proc:
        def __init__(self, cmd, env, cwd):
            self.cmd, self.env, self.code = cmd, env, None
        def poll(self): return self.code
        def terminate(self): self.code = 0
        def wait(self, timeout=None): return 0
        @property
        def returncode(self): return self.code
    live = {"public_ip": "8.8.4.4", "anchor": "wss://a.example/v1/node", "anchor_key": a_key}
    opened = []
    role = mod.MediaRole(popen=Proc, refresh=lambda c: dict(live), upnp=lambda m: opened.append(m))
    dm = tmp_path / "dm"
    cfg = {"node": "nself", "signed": True, "store": "https://dogecoin.store", "share": {"media": True},
           "media": {"dmedia": str(dm), "auto": True, "public_ip": "8.8.4.4", "anchor": "", "anchor_key": "", "upnp": True,
                     "notice_accepted": 1, "ffmpeg": "/usr/bin/ffmpeg", "node_bin": "/opt/homebrew/bin/node"}}
    monkeypatch.setattr(mod.platform, "system", lambda: "Darwin")
    role.tick(cfg)
    first = role.proc
    assert first.cmd == ["caffeinate", "-i", "/opt/homebrew/bin/node", str(dm / "server" / "src" / "index.js")]      # no idle sleep while it runs
    assert first.env["DMEDIA_ANCHOR_URL"] == "wss://a.example/v1/node" and first.env["DMEDIA_FFMPEG"] == "/usr/bin/ffmpeg"
    assert len(opened) == 1 and role.caddy is None                                    # a media node needs no HTTPS
    role.tick(cfg)
    assert role.proc is first and len(opened) == 1                                    # nothing changed: left alone
    live["public_ip"] = "8.8.8.8"                                                      # the home address changed
    role.refreshed = 0
    role.tick(cfg)
    assert role.proc is not first and role.proc.env["DMEDIA_RTC_ANNOUNCED_ADDRESS"] == "8.8.8.8"
    live.pop("anchor")
    role2 = mod.MediaRole(popen=Proc, refresh=lambda c: {"public_ip": "8.8.4.4"}, upnp=lambda m: None)
    role2.tick(cfg)
    assert role2.proc is None                                                          # no coordinator yet: waits
    coord = {**cfg, "media": {**cfg["media"], "domain": "calls.example.net", "public_url": "wss://calls.example.net", "port": 7880}}
    role2.tick(coord)
    assert role2.proc.env["DMEDIA_MODE"] == "anchor" and role2.caddy.cmd[:2] == ["caddy", "run"]
    role2.tick({**coord, "paused": True})
    assert role2.proc is None and role2.caddy is None                                 # pause stops both


def test_upnp_requests_are_what_routers_expect(tmp_path, monkeypatch):
    """The SOAP calls, against a small stand-in router on this computer."""
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    seen = []

    class Router(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"])).decode()
            seen.append((self.headers["SOAPAction"], body))
            out = b"<r><NewExternalIPAddress>8.8.4.4</NewExternalIPAddress></r>" if "GetExternalIPAddress" in body else b"<r/>"
            self.send_response(500 if "NewExternalPort>80<" in body else 200)         # this router refuses port 80
            self.end_headers()
            self.wfile.write(out)
    srv = HTTPServer(("127.0.0.1", 0), Router)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    mod, _, agent_srv = _agent(tmp_path, monkeypatch, {})
    agent_srv.shutdown()
    ctl = (f"http://127.0.0.1:{srv.server_port}/ctl", "urn:schemas-upnp-org:service:WANIPConnection:1", "192.168.1.20")
    assert mod.upnp_outside_ip(ctl) == "8.8.4.4"
    done, refused = mod.upnp_open({"port_base": 40000, "workers": 1, "domain": "calls.example.net"}, ctl=ctl)
    assert done == ["UDP 40000", "TCP 40000", "TCP 443"] and refused == ["TCP 80"]
    action, body = seen[1]
    assert action == '"urn:schemas-upnp-org:service:WANIPConnection:1#AddPortMapping"'
    assert "<NewInternalClient>192.168.1.20</NewInternalClient>" in body and "<NewProtocol>UDP</NewProtocol>" in body
    seen.clear()
    mod.upnp_open({"port_base": 40000, "workers": 1}, remove=True, ctl=ctl)
    assert [a for a, _ in seen] == ['"urn:schemas-upnp-org:service:WANIPConnection:1#DeletePortMapping"'] * 2
    srv.shutdown()
