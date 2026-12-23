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
import time
from pathlib import Path

import pytest

NODE = Path(__file__).resolve().parents[2] / "deploy/node"
pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux") or not shutil.which("cc"), reason="Linux stand-ins")
TOOLS = {
    "dogecoind": "exit 0", "pgrep": "exit 0", "lsof": "exit 1", "pkg-config": "exit 0", "cc": "exit 0", "loginctl": "echo Linger=yes",
    "git": 'echo "git $*" >> "$HOME/calls"; case "$1" in clone) mkdir -p "$4/.git"; echo {} > "$4/subsidies.json"; echo {} > "$4/starting_sats.json";; init) mkdir -p "$3/.git" "$3/dawg";; esac',
    "cargo": 'case "$PWD" in */dawg) mkdir -p target/release; cp "$HOME/fake-dawg" target/release/dawg;; *) mkdir -p target/release; printf "#!/bin/sh\\n" > target/release/ord; chmod +x target/release/ord;; esac',
    "systemctl": 'echo "systemctl $*" >> "$HOME/calls"',
    "curl": 'for a; do u="$a"; done; case "$*" in *dnode.py*) cp "$AGENT" "$4";; *) exec "$REAL_CURL" "$@";; esac',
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


@pytest.fixture
def box(tmp_path):
    home, bin_ = tmp_path / "home", tmp_path / "bin"
    data = tmp_path / "drive"
    for d in (home / ".dnode", bin_, data):
        d.mkdir(parents=True)
    for n, body in TOOLS.items():
        (bin_ / n).write_text(f"#!/bin/bash\n{body}\n"); (bin_ / n).chmod(0o755)
    (home / "fake-dawg").write_text(FAKE % sys.executable); (home / "fake-dawg").chmod(0o755)
    conf = data / "dogecoin.conf"
    conf.write_text("server=1\ntxindex=1\nrpcuser=u\nrpcpassword=hunter2\n")
    (home / ".dnode/config.json").write_text(json.dumps({"signed": True, "node": "n1", "owner": "D", "hub": "h"}))
    agent = NODE / "dnode.py"
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]
    text = (NODE / "install.sh").read_text().replace("__STORE__", "http://store").replace("__AGENT_SHA256__", hashlib.sha256(agent.read_bytes()).hexdigest()).replace("DPORT=8090", f"DPORT={port}")
    (tmp_path / "install.sh").write_text(text)
    env = {"HOME": str(home), "PATH": f"{bin_}:/usr/bin:/bin:{os.path.dirname(sys.executable)}", "AGENT": str(agent), "REAL_CURL": shutil.which("curl") or "false", "USER": "x"}

    class Box:
        dn, drive, conf_file, dport = home / ".dnode", data, conf, port
        started = []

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
    b = Box(); b.started = []
    yield b
    for p in b.started:
        os.killpg(p.pid, signal.SIGKILL)


def test_the_usual_install_is_unchanged(box):
    out = box.run("--conf", box.conf_file)
    assert (box.dn / "run-indexer.sh").is_file() and not (box.dn / "run-dawg.sh").exists() and "ÐAWG" not in out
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
    assert (box.drive / "old data/args").read_text() == f"run --conf {box.conf_file} --data {box.drive}/old data --port {box.dport}"
    s = box.status()
    assert "Indexer height: 41" in s and "on trial" in s
    # again, with nothing said: same choice, same places, and no needless restart
    out = box.run()
    assert (box.dn / "run-dawg.sh").read_text() == script and not (box.dn / "run-indexer.sh").exists()
    assert "restart dnode-dawg" not in box.calls() and "from a Terminal" not in out
    # a new version is put in place and restarted
    p = box.dn.parent / "fake-dawg"; p.write_text(p.read_text() + "# newer\n")
    assert "Restarted ÐAWG" in box.run() and "restart dnode-dawg" in box.calls()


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
    box.run("--conf", box.conf_file, "--data", box.drive / "dnode")
    ord_ = (box.dn / "run-indexer.sh").read_text()
    # ÐAWG already runs by hand, as on the first node
    (box.drive / "mine").mkdir()
    p = subprocess.Popen([sys.executable, str(box.dn.parent / "fake-dawg"), "run", "--data", str(box.drive / "mine"), "--port", str(box.dport)], start_new_session=True)
    box.started.append(p); time.sleep(.5)
    out = box.run("--indexer", "both", "--dawg-data", box.drive / "mine")
    assert "already running from a Terminal" in out and (box.dn / "run-indexer.sh").read_text() == ord_
    assert f'--port {box.dport}' in (box.dn / "run-dawg.sh").read_text()


def test_bad_choices(box):
    for a in (("--indexer", "other"), ("--indexer",), ("--dawg-data", "relative"), ("--indexer", "dawg", "--dawg-data", "/Volumes/NotThere/x")):
        box.run("--conf", box.conf_file, *a, ok=False)
    assert not (box.dn / "run-dawg.sh").exists() and not (box.dn / "run-indexer.sh").exists()


def test_the_dawg_version_is_pinned():
    s = (NODE / "install.sh").read_text()
    assert re.search(r'^DAWG_REF="[0-9a-f]{40}"$', s, re.M) and "--locked --offline" in s
