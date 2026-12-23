"""The server's GitHub access block in deploy/gce/vm-setup.sh, run for real against local repositories.

`ssh`, `sudo`, `chown` and `curl` are stand-ins; git, ssh-keygen and the script itself are real."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = (ROOT / "deploy/gce/vm-setup.sh").read_text()
BLOCK = SCRIPT.split("# --- GitHub access", 1)[1].split("\n", 1)[1].split("# --- end GitHub access", 1)[0]

# Used only where OpenSSH isn't installed; GitHub's test machines run the real ssh-keygen.
KEYGEN = """#!/bin/bash
while [ $# -gt 0 ]; do [ "$1" = -f ] && F="$2"; shift; done
S=$(head -c 40 /dev/urandom | base64 -w0)
printf -- '-----BEGIN OPENSSH PRIVATE KEY-----\\n%s\\n-----END OPENSSH PRIVATE KEY-----\\n' "$S" > "$F"
echo "ssh-ed25519 $(head -c 32 /dev/urandom | base64 -w0) test" > "$F.pub"
"""


def sh(cmd, cwd=None, env=None):
    return subprocess.run(["bash", "-c", cmd], cwd=cwd, env=env, capture_output=True, text=True, timeout=60)


@pytest.fixture
def vm(tmp_path):
    work, hub, app, etc, bin_ = (tmp_path / n for n in ("work", "hub.git", "app", "etc", "bin"))
    etc.mkdir(), bin_.mkdir()
    env = {"PATH": f"{bin_}:{os.environ['PATH']}", "HOME": str(tmp_path), "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    r = sh(f"""set -e; git init -q -b main {work}; cd {work}; mkdir -p deploy/gce
        echo 'echo SETUP-ONE' > deploy/gce/vm-setup.sh; git add .; git commit -qm one; git tag v1; git branch gce-staging
        git clone -q --bare {work} {hub}; git clone -q {hub} {app}""", env=env)
    assert r.returncode == 0, r.stderr
    (bin_ / "sudo").write_text('#!/bin/bash\nshift 2\nexec "$@"\n')
    (bin_ / "chown").write_text("#!/bin/bash\n")
    (bin_ / "curl").write_text("#!/bin/bash\necho gce-staging\n")
    # GitHub over ssh: answers only once the deploy key has been "added"
    (bin_ / "ssh").write_text(f'#!/bin/bash\n[ -f {tmp_path}/key-added ] || exit 255\nexec git-upload-pack {hub}\n')
    if not shutil.which("ssh-keygen"):
        (bin_ / "ssh-keygen").write_text(KEYGEN)
    for f in bin_.iterdir():
        f.chmod(0o755)

    class VM:
        path, setup, updater = tmp_path, tmp_path / "setup.sh", tmp_path / "update"

        def run(self, release="v1", envn="production"):
            return sh(f"set -euo pipefail; APP={app} ETC={etc} ENVN={envn} RELEASE={release} "
                      f"SETUP_COPY={self.setup} UPDATER={self.updater}; cd {app}\n{BLOCK}\necho CONTINUED", env=env)

        def update(self):
            return sh(f"bash {self.updater}", env=env)

        def origin(self):
            return sh("git remote get-url origin", cwd=app, env=env).stdout.strip()

        def add_key(self):
            (tmp_path / "key-added").touch()

        def make_private(self):   # the address used without a key stops answering
            sh(f"git config remote.origin.url {tmp_path}/gone.git", cwd=app, env=env)

        def publish(self, tag):
            r = sh(f"""set -e; cd {work}; echo 'echo SETUP-TWO' > deploy/gce/vm-setup.sh; git commit -qam two; git tag {tag}
                git branch -f gce-staging; git push -q {hub} main gce-staging {tag}""", env=env)
            assert r.returncode == 0, r.stderr
    return VM()


def test_public_repository_keeps_working_and_shows_only_the_public_key(vm):
    before = vm.origin()
    r = vm.run()
    assert "CONTINUED" in r.stdout, r.stderr
    assert "NOT SET UP" in r.stdout and "ssh-ed25519 " in r.stdout
    assert vm.origin() == before
    key = vm.path / "etc/github_deploy_key"
    assert key.stat().st_mode & 0o777 == 0o600
    assert "PRIVATE KEY" not in r.stdout + r.stderr
    assert not any(line in r.stdout + r.stderr for line in key.read_text().splitlines()[1:-1])


def test_a_server_that_cannot_make_a_key_still_starts(vm):
    (vm.path / "bin/ssh-keygen").write_text("#!/bin/bash\nexit 1\n")
    (vm.path / "bin/ssh-keygen").chmod(0o755)
    r = vm.run()
    assert r.returncode == 0 and "CONTINUED" in r.stdout, r.stderr


def test_the_key_is_kept_between_starts(vm):
    vm.run()
    first = (vm.path / "etc/github_deploy_key.pub").read_text()
    vm.run()
    assert (vm.path / "etc/github_deploy_key.pub").read_text() == first


def test_private_repository_releases_install_with_the_key(vm):
    vm.run()
    vm.add_key()
    r = vm.run()
    assert "GITHUB ACCESS: OK" in r.stdout and vm.origin().startswith("git@github.com:")
    vm.publish("v2")
    r = vm.run(release="v2")
    assert "CONTINUED" in r.stdout and "could not download" not in r.stdout, r.stderr
    r = vm.update()
    assert "SETUP-TWO" in r.stdout, r.stdout + r.stderr


def test_without_access_the_installed_release_still_starts_and_an_unknown_one_is_refused(vm):
    vm.run()
    vm.make_private()
    r = vm.run()
    assert r.returncode == 0 and "could not download updates" in r.stdout and "CONTINUED" in r.stdout
    r = vm.run(release="v9")
    assert r.returncode == 1 and "leaving the current version running" in r.stdout and "CONTINUED" not in r.stdout


def test_updater_uses_the_last_good_script_when_github_is_unreachable(vm):
    vm.run()
    vm.setup.write_text("echo LAST-GOOD\n")
    vm.make_private()
    r = vm.update()
    assert "LAST-GOOD" in r.stdout and "using the last one" in r.stdout


def test_updater_ignores_a_broken_setup_script(vm):
    vm.run()
    vm.setup.write_text("echo LAST-GOOD\n")
    work = vm.path / "work"
    sh(f"echo 'if then (' > deploy/gce/vm-setup.sh; git -c user.name=t -c user.email=t@t commit -qam bad; git branch -f gce-staging; git push -q {vm.path}/hub.git gce-staging", cwd=work)
    assert "LAST-GOOD" in vm.update().stdout
