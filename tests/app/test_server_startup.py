"""The text a store server runs at every start, taken from create-staging.sh and run for real with a stand-in curl.
Production must take its setup script from the approved release, never from a branch."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

GCE = Path(__file__).resolve().parents[2] / "deploy/gce"
pytestmark = pytest.mark.skipif(not shutil.which("bash"), reason="needs bash")
CURL = '''#!/bin/bash
for a; do case "$a" in http*) u="$a";; esac; done
case "$u" in
  *metadata.google.internal*) f="$HOME/md/${u##*/}"; [ -f "$f" ] && cat "$f" || exit 22;;
  *) echo "$u" > "$HOME/fetched"; [ ! -f "$HOME/offline" ] || exit 22
     while [ $# -gt 0 ]; do [ "$1" = "-o" ] && printf 'echo ran > "$HOME/ran"\\n' > "$2"; shift; done;;
esac
'''


def boot(tmp_path, offline=False, **metadata):
    script = re.search(r"<<'BOOT'\n(.*?)\nBOOT\n", (GCE / "create-staging.sh").read_text(), re.S)[1]
    (tmp_path / "md").mkdir()
    for k, v in metadata.items():
        (tmp_path / "md" / k.replace("_", "-")).write_text(v)
    if offline:
        (tmp_path / "offline").touch()
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin/curl").write_text(CURL)
    (tmp_path / "bin/curl").chmod(0o755)
    r = subprocess.run(["bash", "-c", script.replace("/root/", f"{tmp_path}/")], capture_output=True, text=True,
                       env={"HOME": str(tmp_path), "PATH": f"{tmp_path}/bin:/usr/bin:/bin"})
    fetched = tmp_path / "fetched"
    return r.returncode, fetched.read_text().strip() if fetched.exists() else None, (tmp_path / "ran").exists()


def test_production_uses_the_approved_release(tmp_path):
    code, url, ran = boot(tmp_path, release="v1.2.3", store_env="production", setup_branch="some-branch")
    assert code == 0 and ran and "/refs/tags/v1.2.3/deploy/gce/vm-setup.sh" in url and "some-branch" not in url


def test_production_without_a_release_runs_nothing(tmp_path):
    code, url, ran = boot(tmp_path, store_env="production", setup_branch="some-branch")
    assert code != 0 and url is None and not ran


def test_staging_follows_its_branch(tmp_path):
    code, url, ran = boot(tmp_path, setup_branch="try-this")
    assert code == 0 and ran and "/refs/heads/try-this/" in url


def test_staging_defaults_to_main(tmp_path):
    assert "/refs/heads/main/" in boot(tmp_path)[1]


def test_a_failed_download_runs_nothing(tmp_path):
    code, _, ran = boot(tmp_path, offline=True, release="v1.2.3", store_env="production")
    assert code != 0 and not ran


def test_the_script_that_creates_servers_is_valid():
    assert subprocess.run(["bash", "-n", str(GCE / "create-staging.sh")]).returncode == 0
