"""Runs the real Ðnode installer in a pretend home folder. Git, the compiler and the service manager are stand-ins; the
rest (choices, files, ports, running it twice) is the installer itself, and the stand-in ÐAWG really runs."""
import hashlib
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

NODE = Path(__file__).resolve().parents[2] / "deploy/node"
pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux") or not shutil.which("cc"), reason="Linux stand-ins")
TOOLS = {
    "dogecoind": "exit 0", "pgrep": "exit 0", "lsof": "exit 1", "pkg-config": "exit 0", "cc": "exit 0", "loginctl": "echo Linger=yes",
    "git": 'echo "git $*" >> "$HOME/calls"; case "$1" in clone) mkdir -p "$4/.git"; echo {} > "$4/subsidies.json"; echo {} > "$4/starting_sats.json";; init) mkdir -p "$3/.git" "$3/dawg" "$3/world";; esac',
    "cargo": 'case "$PWD" in */dawg) mkdir -p target/release; cp "$HOME/fake-dawg" target/release/dawg;; */world) mkdir -p target/release; printf "#!/bin/sh\\n# dworld\\n" > target/release/dworld; chmod +x target/release/dworld;; *) mkdir -p target/release; printf "#!/bin/sh\\n" > target/release/ord; chmod +x target/release/ord;; esac',
    "systemctl": 'echo "systemctl $*" >> "$HOME/calls"',
    "curl": 'for a; do u="$a"; done; case "$*" in *dnode.py*) cp "$AGENT" "$4";; *world/genesis.json*) [ -f "$HOME/genesis.json" ] && cp "$HOME/genesis.json" "$4" || exit 22;; *) exec "$REAL_CURL" "$@";; esac',
}
FAKE = '''#!%s
import http.server, sys
a = sys.argv
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *x): pass
    def do_GET(self):
        b = {"/status": b'{"service":"dawg","height":41}', "/block-count": b"42"}.get(self.path)
        self.send_response(200 if b else 404); self.end_headers(); self.wfile.write(b or b"")
open(a[a.index("--data") + 1] + "/args", "w").write(" ".join(a[1:]))
http.server.HTTPServer(("127.0.0.1", int(a[a.index("--port") + 1])), H).serve_forever()
'''


class Core(BaseHTTPRequestHandler):
    """Dogecoin Core's answer about how far it is."""
    def log_message(self, *a):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        b = json.dumps({"result": {"blocks": self.server.at[0], "headers": self.server.at[1]}}).encode()
        self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)


@pytest.fixture
def box(tmp_path):
    core = HTTPServer(("127.0.0.1", 0), Core)
    core.at = (6_515_000, 6_515_001)
    threading.Thread(target=core.serve_forever, daemon=True).start()
    home, bin_ = tmp_path / "home", tmp_path / "bin"
    data = tmp_path / "drive"
    for d in (home / ".dnode", bin_, data):
        d.mkdir(parents=True)
    for n, body in TOOLS.items():
        (bin_ / n).write_text(f"#!/bin/bash\n{body}\n"); (bin_ / n).chmod(0o755)
    (home / "fake-dawg").write_text(FAKE % sys.executable); (home / "fake-dawg").chmod(0o755)
    conf = data / "dogecoin.conf"
    conf.write_text("server=1\ntxindex=1\nrpcuser=u\nrpcpassword=hunter2\nrpcport=%d\n" % core.server_port)
    (home / ".dnode/config.json").write_text(json.dumps({"signed": True, "node": "n1", "owner": "D", "hub": "h"}))
    agent = NODE / "dnode.py"
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]
    text = (NODE / "install.sh").read_text().replace("__STORE__", "http://store").replace("__AGENT_SHA256__", hashlib.sha256(agent.read_bytes()).hexdigest()).replace("DPORT=8090", f"DPORT={port}").replace("sleep 300", "sleep .2")
    (tmp_path / "install.sh").write_text(text)
    env = {"HOME": str(home), "PATH": f"{bin_}:/usr/bin:/bin:{os.path.dirname(sys.executable)}", "AGENT": str(agent), "REAL_CURL": shutil.which("curl") or "false", "USER": "x"}

    class Box:
        dn, drive, conf_file, dport = home / ".dnode", data, conf, port
        started = []
        env = None

        def run(self, *a, ok=True):
            (home / "calls").write_text("")
            r = subprocess.run(["bash", str(tmp_path / "install.sh"), *map(str, a)], env=env, capture_output=True, text=True, timeout=60)
            assert (r.returncode == 0) == ok, r.stdout + r.stderr
            assert "hunter2" not in r.stdout + r.stderr
            return r.stdout

        def calls(self):
            return (home / "calls").read_text()

        def cfg(self):
            return json.loads((home / ".dnode/config.json").read_text())

        def start(self):
            p = subprocess.Popen(["bash", str(home / ".dnode/run-dawg.sh")], env=env, start_new_session=True)
            self.started.append(p)
            for _ in range(100):
                try:
                    socket.create_connection(("127.0.0.1", port), 1).close(); return
                except OSError:
                    time.sleep(.05)
            raise AssertionError("didn't start")

        def status(self):
            return subprocess.run([sys.executable, str(home / ".dnode/dnode.py"), "status"], env=env, capture_output=True, text=True).stdout
    b = Box(); b.started = []; b.core = core; b.env = env
    yield b
    core.shutdown()
    for p in b.started:
        os.killpg(p.pid, signal.SIGKILL)


def test_nothing_chosen_means_just_the_node(box):
    out = box.run("--conf", box.conf_file)
    assert not (box.dn / "run-indexer.sh").exists() and not (box.dn / "run-dawg.sh").exists() and "git" not in box.calls()
    assert box.cfg()["no_indexer"] is True and "--indexer dawg" in out and "none (node only)" in box.status()
    out = box.run("--indexer", "dawg")                                            # and one can be added later
    assert (box.dn / "run-dawg.sh").is_file() and box.cfg()["no_indexer"] is False


def test_finds_a_node_that_is_only_running(box):
    """Dogecoin Core doesn't have to be in the usual place: the owner's Mac runs it from another folder."""
    bin_ = box.dn.parents[1] / "bin"
    (bin_ / "dogecoind").unlink()
    assert "isn't installed" in box.run("--conf", box.conf_file, ok=False)
    mac, app = bin_ / "uname", box.drive / "My Apps/Dogecoin-Qt.app/Contents/MacOS/Dogecoin-Qt"
    app.parent.mkdir(parents=True); app.write_text("#!/bin/sh\n"); app.chmod(0o755)
    for n, body in (("uname", "echo Darwin"), ("ps", f'echo /sbin/launchd; echo "{app}"'), ("launchctl", "exit 0")):
        (bin_ / n).write_text(f"#!/bin/bash\n{body}\n"); (bin_ / n).chmod(0o755)
    assert mac.is_file() and f"Found: {app}" in box.run("--conf", box.conf_file)


def test_the_indexer_waits_for_the_node(box):
    out = box.run("--conf", box.conf_file, "--indexer", "dawg")
    assert "starts by itself" in out
    listening = lambda: socket.socket().connect_ex(("127.0.0.1", box.dport)) == 0  # noqa: E731
    for at in ((5_446_708, 6_515_001), (0, 0), (2_000, 2_000), (6_514_900, 6_515_001)):       # behind, just begun, doesn't know better, nearly
        box.core.at = at
        p = subprocess.Popen(["bash", str(box.dn / "run-dawg.sh")], env=box.env, start_new_session=True, stdout=subprocess.PIPE, text=True)
        box.started.append(p); time.sleep(.9)
        assert not listening(), at
        os.killpg(p.pid, signal.SIGKILL); assert "Waiting for Dogecoin Core: block" in p.stdout.read(); box.started.remove(p)
    assert "when Dogecoin Core has finished" in box.status()
    box.core.at = (6_515_001, 6_515_001)
    box.start()
    box.run("--now")
    assert "core-ready" not in (box.dn / "run-dawg.sh").read_text()


def test_a_computer_that_had_ord_keeps_it(box):
    box.run("--conf", box.conf_file, "--indexer", "ord")
    out = box.run()
    assert "core-ready" in (box.dn / "run-indexer.sh").read_text() and not (box.dn / "run-dawg.sh").exists() and "ÐAWG" not in out
    c = box.cfg()
    assert c["indexer"] == "http://127.0.0.1:8080" and "dawg" not in c and c["no_indexer"] is False


def test_dawg_only(box):
    out = box.run("--conf", box.conf_file, "--indexer", "dawg", "--dawg-data", box.drive / "old data")
    assert not (box.dn / "run-indexer.sh").exists() and "won't use ÐAWG's answers" in out
    assert "--depth 1 https://github.com/bossbuilders/dogecoin.store" in box.calls() and "ord-dogecoin" not in box.calls()
    assert re.search(r"enable --now dnode-dawg", box.calls())
    assert box.cfg()["indexer"] == f"http://127.0.0.1:{box.dport}"
    script = (box.dn / "run-dawg.sh").read_text()
    assert "hunter2" not in script
    box.start()
    assert (box.drive / "old data/args").read_text() == f"run --conf {box.conf_file} --data {box.drive}/old data --port {box.dport} --addresses no"
    s = box.status()
    assert "Indexer height: 41" in s and "on trial" in s
    # again, with nothing said: same choice, same places, and no needless restart
    out = box.run()
    assert (box.dn / "run-dawg.sh").read_text() == script and not (box.dn / "run-indexer.sh").exists()
    assert "restart dnode-dawg" not in box.calls() and "from a Terminal" not in out
    # a new version is put in place and restarted
    p = box.dn.parent / "fake-dawg"; p.write_text(p.read_text() + "# newer\n")
    assert "Restarted ÐAWG" in box.run() and "restart dnode-dawg" in box.calls()


def test_address_index_and_sending(box):
    box.run("--conf", box.conf_file, "--indexer", "dawg", "--dawg-data", box.drive / "old data")
    assert "--addresses no" in (box.dn / "run-dawg.sh").read_text() and not box.cfg().get("send_tx")
    out = box.run("--addresses", "yes", "--send-tx", "yes")
    assert "--addresses yes" in (box.dn / "run-dawg.sh").read_text() and "address index" in out
    assert "Restarted ÐAWG" in out                                              # new options: restarted with them
    assert box.cfg()["send_tx"] is True
    out = box.run()                                                             # again, nothing said: the choices stay
    assert "--addresses yes" in (box.dn / "run-dawg.sh").read_text() and box.cfg()["send_tx"] is True
    assert "restart dnode-dawg" not in box.calls()                              # and no needless restart
    box.run("--addresses", "no", "--send-tx", "no")
    assert "--addresses no" in (box.dn / "run-dawg.sh").read_text() and box.cfg()["send_tx"] is False
    assert "takes yes or no" in box.run("--addresses", "maybe", ok=False)


def test_both_side_by_side(box):
    out = box.run("--conf", box.conf_file, "--data", box.drive / "dnode", "--indexer", "both")
    c = box.cfg()
    assert c["indexer"] == "http://127.0.0.1:8080" and c["dawg"] == f"http://127.0.0.1:{box.dport}"       # ord keeps answering
    assert "compare --data" in out and str(box.drive / "dnode/dawg/data") in out
    box.start()
    assert "ÐAWG (on trial): 41" in box.status()
    before = [(box.dn / f).read_text() for f in ("run-indexer.sh", "run-dawg.sh")]
    # The second run, plain, with the first indexer already listening on its port.
    lsof = Path(box.dn).parents[1] / "bin/lsof"; lsof.write_text("#!/bin/bash\nexit 0\n")
    box.run()
    assert [(box.dn / f).read_text() for f in ("run-indexer.sh", "run-dawg.sh")] == before and box.cfg()["indexer"] == c["indexer"]


def test_adding_dawg_to_a_node_leaves_the_indexer_alone(box):
    box.run("--conf", box.conf_file, "--data", box.drive / "dnode", "--indexer", "ord")
    ord_ = (box.dn / "run-indexer.sh").read_text()
    # ÐAWG already runs by hand, as on the first node
    (box.drive / "mine").mkdir()
    p = subprocess.Popen([sys.executable, str(box.dn.parent / "fake-dawg"), "run", "--data", str(box.drive / "mine"), "--port", str(box.dport)], start_new_session=True)
    box.started.append(p); time.sleep(.5)
    out = box.run("--indexer", "both", "--dawg-data", box.drive / "mine")
    assert "already running from a Terminal" in out and (box.dn / "run-indexer.sh").read_text() == ord_
    assert f'--port {box.dport}' in (box.dn / "run-dawg.sh").read_text()


def test_a_core_with_a_wallet(box):
    asked = json.dumps({"signed": False})
    C = ("--conf", box.conf_file)
    before = box.conf_file.read_text()
    out = box.run(*C)                                                          # already connected: only told
    assert "The wallet inside this Dogecoin Core is on" in out and box.conf_file.read_text() == before
    good = (box.dn / "config.json").read_text()
    (box.dn / "config.json").write_text(asked)                               # a new node: it stops, before touching anything
    for a in ((), ("--yes",)):
        assert "--keep-wallet" in box.run(*C, *a, ok=False) and box.conf_file.read_text() == before and not (box.dn / "dnode.py.old").exists()
    assert "Nothing was changed" in box.run(*C, "--no-wallet", ok=False) and box.conf_file.read_text() == before
    (box.dn / "config.json").write_text(good)
    box.run(*C, "--no-wallet", "--yes")
    assert "disablewallet=1" in box.conf_file.read_text() and [p.read_text() for p in box.drive.glob("*.bak-*")] == [before]
    assert "The wallet inside" not in box.run(*C)


def test_bad_choices(box):
    for a in (("--indexer", "other"), ("--indexer",), ("--dawg-data", "relative"), ("--indexer", "dawg", "--dawg-data", "/Volumes/NotThere/x")):
        box.run("--conf", box.conf_file, *a, ok=False)
    assert not (box.dn / "run-dawg.sh").exists() and not (box.dn / "run-indexer.sh").exists()


def test_the_dawg_version_is_pinned():
    s = (NODE / "install.sh").read_text()
    assert re.search(r'^DAWG_REF="[0-9a-f]{40}"', s, re.M) and "--locked --offline" in s


def genesis(box, start, **more):
    (box.dn.parent / "genesis.json").write_text(json.dumps({"p": "dawg", "v": 1, "op": "genesis", "world": "dogeworld", "start_height": start, **more}))


def test_dogeworld(box):
    assert "needs ÐAWG" in box.run("--conf", box.conf_file, "--indexer", "ord", "--world", "yes", ok=False)
    assert "hasn't published" in box.run("--conf", box.conf_file, "--indexer", "dawg", "--world", "yes", ok=False)
    genesis(box, 100)                                                           # ÐAWG is at block 41: in time
    out = box.run("--conf", box.conf_file, "--indexer", "dawg", "--world", "yes")
    assert "--world-from 100" in (box.dn / "run-dawg.sh").read_text() and "feed from block 100" in out
    w = (box.dn / "run-world.sh").read_text()
    assert "dworld\" follow --genesis" in w and f"--dawg \"http://127.0.0.1:{box.dport}\"" in w and "--port 8095" in w
    assert "enable --now dnode-world" in box.calls() and box.cfg()["world"] == "http://127.0.0.1:8095"
    assert json.loads((box.dn / "world-genesis.json").read_text())["start_height"] == 100
    out = box.run()                                                             # again, nothing said: same, no restarts
    assert (box.dn / "run-world.sh").read_text() == w and "restart dnode-world" not in box.calls() and "restart dnode-dawg" not in box.calls()
    genesis(box, 100, fees={"default": 5})                                      # the store's record changed: refused, nothing touched
    assert "is different from the one this node follows" in box.run(ok=False)
    assert json.loads((box.dn / "world-genesis.json").read_text()).get("fees") is None
    genesis(box, 100)
    out = box.run("--world", "no")
    assert "DogeWorld stopped" in out and "disable --now dnode-world" in box.calls() and box.cfg()["world"] == ""
    assert "--world-from 100" in (box.dn / "run-dawg.sh").read_text()          # the feed itself carries on


def test_dogeworld_too_late(box):
    box.run("--conf", box.conf_file, "--indexer", "dawg", "--dawg-data", box.drive / "d")
    box.start()                                                                 # ÐAWG running, at block 41
    genesis(box, 30)
    assert "already read block 30" in box.run("--world", "yes", ok=False)
    assert "--world-from" not in (box.dn / "run-dawg.sh").read_text() and not (box.dn / "run-world.sh").exists()
    assert not (box.dn / "world-genesis.json").exists()                         # nothing kept from a refused try
    genesis(box, 41)
    assert "already read block 41" in box.run("--world", "yes", ok=False)


def test_media_is_an_install_option(box):
    """--media yes: the notice first, then the agent's one-step setup. A problem there never breaks the rest of the install."""
    assert "goes with --media yes" in box.run("--conf", box.conf_file, "--media-domain", "calls.example.net", ok=False)
    out = box.run("--conf", box.conf_file, "--media", "yes")
    assert "needs Node.js 20" in out and "media" not in box.cfg()                  # no Node.js here (and no Homebrew): says so
    bin_ = box.dn.parents[1] / "bin"
    (bin_ / "node").write_text('#!/bin/bash\n[ "$1" = --version ] && echo v22.13.0\nexit 0\n'); (bin_ / "node").chmod(0o755)
    out = box.run("--conf", box.conf_file, "--media", "yes")
    assert "internet address" in out and "not turned on" in out and "media" not in box.cfg()   # no terminal to say yes in
    out = box.run("--conf", box.conf_file, "--media", "yes", "--accept-media-notice")
    assert "wasn't set up" in out and "Done" in out                                # the store (a stand-in here) didn't answer
    cfg = box.cfg()
    cfg["media"] = {"auto": True, "upnp": False}
    (box.dn / "config.json").write_text(json.dumps(cfg))
    box.run("--conf", box.conf_file, "--media", "no")
    assert "media" not in box.cfg()
