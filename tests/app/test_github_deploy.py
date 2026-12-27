"""Deploys from GitHub: what the server's deploy key may ask for, and what starts a deploy."""
import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]
SHA = "a" * 40


def gate(tmp_path, command):
    sudo = tmp_path / "sudo"
    sudo.write_text('#!/bin/sh\necho "ran $*"\n')
    sudo.chmod(0o755)
    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "SSH_ORIGINAL_COMMAND": command}
    return subprocess.run(["bash", str(ROOT / "deploy/server/dogestore-deploy-gate")], env=env, capture_output=True, text=True)


def test_key_can_release_and_ask_status(tmp_path):
    assert gate(tmp_path, f"release v1.2.3 {SHA}").stdout.strip().endswith(f"dogestore-deploy release v1.2.3 {SHA}")
    assert gate(tmp_path, "status").stdout.strip().endswith("dogestore-deploy status")


@pytest.mark.parametrize("command", ["", "bash -i", "rollback", "boot", "release v1.2.3", f"release main {SHA}", "status now",
                                     f"release v1.2.3;id {SHA}", f"release v1.2.3 {SHA} x", f"release $(id) {SHA}", f"release ../v1.2.3 {SHA}"])
def test_key_can_do_nothing_else(tmp_path, command):
    r = gate(tmp_path, command)
    assert r.returncode == 2 and "ran" not in r.stdout


def test_only_a_published_release_deploys_and_it_waits_for_approval():
    w = (ROOT / ".github/workflows/deploy.yml").read_text()
    assert "types: [published]" in w and "environment: production" in w and "needs: [approval-is-set-up, test]" in w
    assert "\n  push:" not in w and "pull_request" not in w


def test_scripts_are_valid_shell():
    for f in ("dogestore-deploy", "dogestore-deploy-gate", "setup-github-deploy.sh"):
        assert subprocess.run(["bash", "-n", str(ROOT / "deploy/server" / f)]).returncode == 0
