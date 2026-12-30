"""The real agent running real (hostile) programs in the real sandbox. Needs Docker and gcc; skipped without them.
Set DNODE_SANDBOX_TESTS=1 to make a missing Docker a failure instead of a skip."""
import os
import shutil
import socket
import subprocess
import time
from pathlib import Path

import pytest
from test_network import _agent

SRC = Path(__file__).resolve().parents[1] / "sandbox" / "probe.c"


@pytest.fixture(scope="module")
def image(tmp_path_factory):
    up = shutil.which("docker") and shutil.which("gcc") and subprocess.run(["docker", "info"], capture_output=True).returncode == 0
    if not up:
        if os.environ.get("DNODE_SANDBOX_TESTS") == "1":
            pytest.fail("Docker and gcc are needed for the sandbox tests")
        pytest.skip("no Docker here")
    d = tmp_path_factory.mktemp("img")
    subprocess.run(["gcc", "-static", "-O1", "-w", "-o", d / "probe", SRC], check=True)
    subprocess.run(["tar", "-C", d, "-cf", d / "i.tar", "probe"], check=True)
    out = subprocess.run(["docker", "import", d / "i.tar", "dnode-probe:test"], capture_output=True, text=True, check=True).stdout.strip()
    assert out.startswith("sha256:")
    yield out
    subprocess.run(["docker", "rmi", "-f", out], capture_output=True)


@pytest.fixture
def run(image, tmp_path, monkeypatch):
    mod, _, srv = _agent(tmp_path, monkeypatch, {})
    srv.shutdown()

    def go(args, data=b"", seconds=20, ram=64, keep=lambda: True, img=None):
        return mod.run_job({"image": img or image, "command": ["/probe", *args], "cpu": 1, "ram_mb": ram, "gpu": 0, "seconds": seconds}, data, keep, shared_kernel=True)
    go.mod = mod
    return go


def test_a_normal_program_gets_its_input_and_returns_output(run):
    assert run(["sum"], b"2 40\n")[:2] == ("done", b"42")


def test_it_cannot_reach_anything_of_ours(run, tmp_path, monkeypatch):
    secret = tmp_path / "wallet.key"
    secret.write_text("private")
    monkeypatch.setenv("MY_SECRET", "x")
    s = socket.socket()
    s.bind(("0.0.0.0", 0))
    s.listen()
    st, out, _, _ = run(["escape", str(secret), str(s.getsockname()[1])])
    s.close()
    assert st == "done"
    assert out.decode() == "uid=65534 secret=0 root_write=0 etc_write=0 net_out=0 net_host=0 mount=0 docker=0 scratch=1"


def test_limits_hold(run):
    st, _, secs, why = run(["sleep"], seconds=2)
    assert st == "failed" and why == "ran out of time" and secs < 15
    assert run(["memory"])[0] == "failed"
    assert run(["flood"])[::3] == ("failed", "too much output")
    assert run(["crash"])[::3] == ("failed", "exit code 3")
    st, out, _, _ = run(["forks"])
    assert st == "failed" or int(out or 0) < 128


def test_the_owner_can_stop_it(run):
    t = time.time()
    st, out, _, _ = run(["sleep"], seconds=600, keep=lambda: False)
    assert st == "stopped" and time.time() - t < 30
    left = subprocess.run(["docker", "ps", "-q", "--filter", "name=dnode-"], capture_output=True, text=True).stdout
    assert left.strip() == ""


def test_only_programs_named_by_digest(run):
    for bad in ("dnode-probe:test", "dnode-probe", "--privileged", "x@sha256:12"):
        st, _, _, why = run(["sum"], img=bad)
        assert st == "failed" and "digest" in why
    assert run(["sum"], img="sha256:" + "0" * 64)[0] == "stopped"
