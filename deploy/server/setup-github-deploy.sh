#!/usr/bin/env bash
# One-time setup on the production server, so GitHub can install approved releases. Run with sudo.
# It doesn't change the store, its database or its settings, and restarts nothing.
# It adds: the user storedeploy (its key can only start a deploy), /usr/local/sbin/dogestore-deploy{,-gate},
# one sudo rule, and a start-up step that uses the installed release instead of the one in the VM's metadata.
# Undo: rm /etc/sudoers.d/dogestore-deploy /etc/systemd/system/google-startup-scripts.service.d/dogestore.conf;
#       userdel -r storedeploy; systemctl daemon-reload
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "run it with sudo"; exit 1; }
REF="${REF:?set REF to the commit to install from}"; [[ "$REF" =~ ^[0-9a-f]{40}$ ]] || { echo "REF must be a full commit"; exit 1; }
grep -q '^STORE_ENV=production' /etc/dogecoin-store/store.env || { echo "STOP: this isn't the store's production server. Nothing changed."; exit 1; }
TAG="$(sudo -u dogestore git -C /opt/dogecoin-store describe --tags --exact-match HEAD)" || { echo "STOP: the store isn't on a release. Nothing changed."; exit 1; }
systemctl cat google-startup-scripts.service >/dev/null || { echo "STOP: no Google startup service here. Nothing changed."; exit 1; }
T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
for f in dogestore-deploy dogestore-deploy-gate; do
  curl -fsSL "https://raw.githubusercontent.com/bossbuilders/dogecoin.store/$REF/deploy/server/$f" -o "$T/$f"; bash -n "$T/$f"
done
echo 'storedeploy ALL=(root) NOPASSWD: /usr/local/sbin/dogestore-deploy release *, /usr/local/sbin/dogestore-deploy status' > "$T/sudoers"
visudo -cf "$T/sudoers" >/dev/null

install -o root -g root -m 0755 "$T/dogestore-deploy" "$T/dogestore-deploy-gate" /usr/local/sbin/
install -o root -g root -m 0440 "$T/sudoers" /etc/sudoers.d/dogestore-deploy
id storedeploy >/dev/null 2>&1 || useradd --system --create-home --shell /bin/bash storedeploy
install -d -o storedeploy -g storedeploy -m 0700 /home/storedeploy/.ssh
ssh-keygen -q -t ed25519 -N '' -C github-dogestore-deploy -f "$T/key"
printf 'restrict,command="/usr/local/sbin/dogestore-deploy-gate" %s\n' "$(cat "$T/key.pub")" > /home/storedeploy/.ssh/authorized_keys
chown storedeploy: /home/storedeploy/.ssh/authorized_keys; chmod 0600 /home/storedeploy/.ssh/authorized_keys
install -d -m 0755 /var/lib/dogestore-deploy; echo "$TAG" > /var/lib/dogestore-deploy/release
install -d -m 0755 /etc/systemd/system/google-startup-scripts.service.d
printf '[Service]\nExecStart=\nExecStart=/usr/local/sbin/dogestore-deploy boot\n' > /etc/systemd/system/google-startup-scripts.service.d/dogestore.conf
systemctl daemon-reload

IP="$(curl -fsS -H 'Metadata-Flavor: Google' http://metadata.google.internal/computeMetadata/v1/instance/network-interfaces/0/access-configs/0/external-ip)"
{ echo "$IP"; echo "$IP $(cut -d' ' -f1,2 /etc/ssh/ssh_host_ed25519_key.pub)"; cat "$T/key"; } | base64 -w0 > "$T/access"
echo "OK. The store is still on $TAG and wasn't restarted."
echo
echo "Copy the line between the marks into GitHub as the secret STORE_DEPLOY_ACCESS."
echo "It's a key to this server's deploys: never paste it into a chat. It isn't kept here; run this again for a new one."
echo "-----8<-----"; cat "$T/access"; echo; echo "----->8-----"
