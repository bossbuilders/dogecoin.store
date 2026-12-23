#!/usr/bin/env bash
# Runs on the VM at every boot (as root), and on staging every time the staging branch changes.
# Safe to re-run. Behaviour comes from instance metadata:
#   store-env     staging (default) | production
#   store-host    staging.dogecoin.store (default) | dogecoin.store
#   setup-branch  branch staging tracks (default main)
#   release       production only: the approved release tag to run (e.g. v0.2.0)
set -euo pipefail
exec > >(tee -a /var/log/dogecoin-store-setup.log) 2>&1   # also to the serial console (Cloud Console "Serial port 1" and Logs)
echo "=== $(date -Is) setup start"
md() { curl -fsS -H 'Metadata-Flavor: Google' "http://metadata.google.internal/computeMetadata/v1/instance/$1" 2>/dev/null || true; }
ENVN="$(md attributes/store-env)"; ENVN="${ENVN:-staging}"
HOST="$(md attributes/store-host)"; HOST="${HOST:-staging.dogecoin.store}"
BRANCH="$(md attributes/setup-branch)"; BRANCH="${BRANCH:-main}"
RELEASE="$(md attributes/release)"
SETUP_COPY=/root/vm-setup.sh
APP=/opt/dogecoin-store DATA=/var/lib/dogecoin-store ETC=/etc/dogecoin-store
if [ "$ENVN" = "production" ] && [ -z "$RELEASE" ]; then
  echo "production needs an approved release tag in metadata 'release'; refusing to deploy"; exit 1
fi
echo "env=$ENVN host=$HOST branch=$BRANCH release=${RELEASE:-none}"

if [ ! -f "$DATA/.installed" ]; then
  # 1 GB swap: e2-micro has 1 GB RAM
  if [ ! -f /swapfile ]; then fallocate -l 1G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile && echo '/swapfile none swap sw 0 0' >> /etc/fstab; fi
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -q
  apt-get install -yq python3-venv git nginx certbot python3-certbot-nginx dnsutils sqlite3 unattended-upgrades
  id dogestore >/dev/null 2>&1 || adduser --system --group --home "$APP" dogestore
  mkdir -p "$DATA" "$ETC" && chown dogestore: "$DATA"
  [ -d "$APP/.git" ] || sudo -u dogestore git clone -q https://github.com/bossbuilders/dogecoin.store "$APP"
fi
chmod 755 "$APP"   # nginx (www-data) serves /static straight from the checkout

# Secrets live only on this machine. Environment and public URL follow the metadata.
if [ ! -f "$ETC/store.env" ]; then
  umask 077
  cat > "$ETC/store.env" <<ENV
STORE_ENV=$ENVN
STORE_SECRET_KEY=$(python3 -c 'import secrets;print(secrets.token_urlsafe(64))')
STORE_DATA_DIR=$DATA
STORE_PUBLIC_URL=https://$HOST
STORE_BEHIND_PROXY=1
STORE_CHAIN_ADAPTERS=blockcypher
ENV
  umask 022
fi
sed -i "s|^STORE_ENV=.*|STORE_ENV=$ENVN|; s|^STORE_PUBLIC_URL=.*|STORE_PUBLIC_URL=https://$HOST|" "$ETC/store.env"
flask_() { (cd "$APP" && sudo -u dogestore env $(grep -v '^#' "$ETC/store.env" | xargs) .venv/bin/flask --app store.app "$@"); }

# Back up the database before any code change
cd "$APP"
if [ -f "$DATA/store.sqlite" ] && [ -x .venv/bin/flask ]; then flask_ backup || echo "backup failed (continuing)"; fi

# --- GitHub access (tests/app/test_server_access.py runs this block)
# The repository can be private. This machine makes its own key; only the public half is ever shown.
# Add that public half on GitHub (repo Settings > Deploy keys, write access OFF). Until GitHub accepts it,
# the public https address keeps being used, so nothing changes for a public repository.
KEY="$ETC/github_deploy_key"
KNOWN="$ETC/github_known_hosts"
if [ ! -f "$KEY" ]; then
  ssh-keygen -q -t ed25519 -N '' -C "$(hostname) read-only" -f "$KEY" || echo "could not make a GitHub key (continuing)"
fi
if [ -f "$KEY" ]; then chown dogestore: "$KEY"; chmod 600 "$KEY"; chmod 644 "$KEY.pub"; fi
# GitHub's own server key, as published at https://api.github.com/meta
echo "github.com ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl" > "$KNOWN"
chmod 644 "$KNOWN"
sudo -u dogestore git config core.sshCommand "ssh -F /dev/null -i $KEY -o IdentitiesOnly=yes -o BatchMode=yes -o ConnectTimeout=20 -o StrictHostKeyChecking=yes -o UserKnownHostsFile=$KNOWN"
if sudo -u dogestore git ls-remote -q git@github.com:bossbuilders/dogecoin.store.git HEAD >/dev/null 2>&1; then
  sudo -u dogestore git remote set-url origin git@github.com:bossbuilders/dogecoin.store.git
  echo "GITHUB ACCESS: OK, this server can read the code with its own key"
else
  echo "GITHUB ACCESS: NOT SET UP. Add this as a read-only deploy key on GitHub:"
  echo "    $(cat "$KEY.pub" 2>/dev/null || echo "(no key on this server yet)")"
fi

# Boot command that also works with a private repository. VM metadata startup-script:
#   #!/bin/bash
#   bash /usr/local/sbin/dogecoin-store-update
cat > "${UPDATER:=/usr/local/sbin/dogecoin-store-update}" <<UPD
#!/usr/bin/env bash
# Written by deploy/gce/vm-setup.sh. Gets the newest setup script with this server's own key, then runs it.
# If GitHub can't be reached, the last good setup script runs instead.
B="\$(curl -fsS -H 'Metadata-Flavor: Google' http://metadata.google.internal/computeMetadata/v1/instance/attributes/setup-branch 2>/dev/null || true)"
B="\${B:-gce-staging}"
cd "$APP" || exit 1
if sudo -u dogestore env GIT_TERMINAL_PROMPT=0 git fetch -q origin "+refs/heads/\$B:refs/remotes/origin/\$B" &&
   sudo -u dogestore git show "origin/\$B:deploy/gce/vm-setup.sh" > "$SETUP_COPY.new" &&
   [ -s "$SETUP_COPY.new" ] && bash -n "$SETUP_COPY.new"; then
  mv "$SETUP_COPY.new" "$SETUP_COPY"
else
  rm -f "$SETUP_COPY.new"
  echo "could not get a new setup script from GitHub; using the last one"
fi
exec bash "$SETUP_COPY"
UPD
chmod 755 "$UPDATER"

# Code: staging tracks its branch; production runs one approved release tag
FETCHED=1
sudo -u dogestore env GIT_TERMINAL_PROMPT=0 git fetch -q --tags origin || { FETCHED=0; echo "GITHUB ACCESS: could not download updates"; }
if [ "$FETCHED" = 0 ] && [ "$ENVN" = "production" ] && ! sudo -u dogestore git rev-parse -q --verify "refs/tags/$RELEASE" >/dev/null; then
  echo "release $RELEASE is not on this server and could not be downloaded; leaving the current version running"; exit 1
fi
# --- end GitHub access
if [ "$ENVN" = "production" ]; then
  sudo -u dogestore git checkout -q "refs/tags/$RELEASE"
else
  sudo -u dogestore git checkout -q -B "$BRANCH" "origin/$BRANCH"
fi
echo "code at $(sudo -u dogestore git rev-parse --short HEAD)"
[ -x .venv/bin/python ] || sudo -u dogestore python3 -m venv .venv
sudo -u dogestore .venv/bin/pip install -q -r requirements.txt
flask_ init-db

# DogeWorld: Node for the live server, the pinned three.js build, and the ticket secret that the
# store and the live server share (generated here, never leaves this machine).
# Never fatal: right after a reboot Ubuntu's automatic updates hold the apt lock, so wait for it (up to 10 min),
# and if Node still can't be installed, the store update goes ahead and live play stays off until the next run.
if ! command -v node >/dev/null; then
  { DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=600 update -q &&
    DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=600 install -yq nodejs; } || echo "Node install failed; DogeWorld live play stays off until the next setup run"
fi
grep -q '^DOGEWORLD_TICKET_SECRET=' "$ETC/store.env" || echo "DOGEWORLD_TICKET_SECRET=$(python3 -c 'import secrets;print(secrets.token_urlsafe(48))')" >> "$ETC/store.env"
# Ðnode: the store and the hub share this secret (it signs node tokens). Generated here, never leaves the VM.
grep -q '^NETWORK_HUB_SECRET=' "$ETC/store.env" || echo "NETWORK_HUB_SECRET=$(python3 -c 'import secrets;print(secrets.token_urlsafe(48))')" >> "$ETC/store.env"
# DogeAI: AI keys can be pasted into the VM's metadata (handy from a phone):
#   dogeai-openai-key  -> DOGEAI_OPENAI_API_KEY   (OpenAI)
#   dogeai-api-key     -> DOGEAI_API_KEY          (Anthropic)
#   dogeai-provider    -> DOGEAI_PROVIDER         (optional: openai | anthropic; default = whichever key is set)
# They're copied into store.env (root-only). Anyone with access to the Google Cloud project can read metadata,
# so you can delete the metadata keys after a successful start; store.env keeps them.
set_env() {  # set_env NAME VALUE: replace or add one line in store.env without printing the value
  grep -v "^$1=" "$ETC/store.env" > "$ETC/store.env.tmp" || true
  printf '%s=%s\n' "$1" "$2" >> "$ETC/store.env.tmp"
  chmod 600 "$ETC/store.env.tmp" && mv "$ETC/store.env.tmp" "$ETC/store.env"
}
for pair in "dogeai-openai-key:DOGEAI_OPENAI_API_KEY" "dogeai-api-key:DOGEAI_API_KEY" "dogeai-provider:DOGEAI_PROVIDER"; do
  VAL="$(md "attributes/${pair%%:*}")"
  if [ -n "$VAL" ]; then set_env "${pair#*:}" "$VAL"; echo "DogeAI: ${pair#*:} set from metadata"; fi
done
unset VAL
# Dogecoin.Store Wallet on its own host (metadata wallet-host, e.g. wallet.dogecoin.store; DNS A record -> this VM).
# Blank = the wallet runs at /wallet/ on the main host. Optional: doginals-indexer-url (ord-style indexer).
WHOST="$(md attributes/wallet-host)"
set_env STORE_WALLET_HOST "$WHOST"
IDX="$(md attributes/doginals-indexer-url)"; [ -n "$IDX" ] && set_env DOGINALS_INDEXER_URL "$IDX"
IDXK="$(md attributes/doginals-indexer-token)"; [ -n "$IDXK" ] && set_env DOGINALS_INDEXER_TOKEN "$IDXK"
ORIGINS="https://$HOST"; [ "$ENVN" = "production" ] && ORIGINS="https://$HOST,https://www.$HOST"
grep -q '^DOGEWORLD_ALLOWED_ORIGINS=' "$ETC/store.env" || echo "DOGEWORLD_ALLOWED_ORIGINS=$ORIGINS" >> "$ETC/store.env"
sed -i "s|^DOGEWORLD_ALLOWED_ORIGINS=.*|DOGEWORLD_ALLOWED_ORIGINS=$ORIGINS|" "$ETC/store.env"
if [ -f scripts/vendor_three.sh ] && { [ ! -f store/static/dogeworld/vendor/three.module.min.js ] || [ ! -f store/static/dogeworld/vendor/GLTFLoader.js ]; }; then
  sudo -u dogestore bash scripts/vendor_three.sh || echo "three.js download failed; /dogeworld shows 'being set up' until the next run"
fi

cp deploy/systemd/* /etc/systemd/system/
mkdir -p /etc/systemd/system/dogecoin-store.service.d
cat > /etc/systemd/system/dogecoin-store.service.d/micro.conf <<'UNIT'
[Service]
ExecStart=
ExecStart=/opt/dogecoin-store/.venv/bin/gunicorn -w 2 -b 127.0.0.1:5080 --access-logfile - --error-logfile - 'store.app:create_app()'
UNIT
systemctl daemon-reload
systemctl enable dogecoin-store dogecoin-store-payments.timer dogecoin-store-backup.timer
systemctl restart dogecoin-store
if [ -f /etc/systemd/system/dogeworld-realtime.service ] && command -v node >/dev/null; then
  systemctl enable dogeworld-realtime && systemctl restart dogeworld-realtime || echo "DogeWorld live server did not start (see: journalctl -u dogeworld-realtime)"
fi
if [ -f /etc/systemd/system/dnode-hub.service ] && command -v node >/dev/null; then
  systemctl enable dnode-hub && systemctl restart dnode-hub || echo "Node network hub did not start (see: journalctl -u dnode-hub)"
fi
systemctl start dogecoin-store-payments.timer dogecoin-store-backup.timer

# nginx: one site per host name; only the current one is enabled. certbot adds HTTPS later.
if [ "$ENVN" = "production" ]; then NAMES="$HOST www.$HOST"; ROBOTS=""; FALLBACK='error_page 502 503 504 = @fallback; location @fallback { return 302 https://fallback.dogecoin.store/; }'
else NAMES="$HOST"; ROBOTS='add_header X-Robots-Tag "noindex, nofollow" always;'; FALLBACK=""; fi
SITE=/etc/nginx/sites-available/dogecoin-store-$HOST
# First version kept the staging site (with its certbot HTTPS lines) under a different name.
if [ -f /etc/nginx/sites-available/dogecoin-store ] && [ ! -f /etc/nginx/sites-available/dogecoin-store-staging.dogecoin.store ]; then
  mv /etc/nginx/sites-available/dogecoin-store /etc/nginx/sites-available/dogecoin-store-staging.dogecoin.store
fi
if [ ! -f "$SITE" ]; then
  cat > "$SITE" <<NGX
server {
    listen 80;
    server_name $NAMES;
    client_max_body_size 13m;
    $ROBOTS
    location /static/ { alias $APP/store/static/; expires 7d; }
    location / {
        proxy_pass http://127.0.0.1:5080;
        proxy_set_header Host \$host;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_set_header X-Forwarded-Host \$host;
        proxy_read_timeout 30s;
    }
    $FALLBACK
}
NGX
fi
rm -f /etc/nginx/sites-enabled/default /etc/nginx/sites-enabled/dogecoin-store /etc/nginx/sites-enabled/dogecoin-store-*
ln -sf "$SITE" "/etc/nginx/sites-enabled/dogecoin-store-$HOST"
# DogeWorld live server: WebSocket on the same host (works on sites certbot already edited).
python3 "$APP/deploy/gce/nginx_add_dogeworld.py" "$SITE" || echo "could not add the DogeWorld location to nginx"
if [ -n "$WHOST" ]; then
  WSITE=/etc/nginx/sites-available/dogecoin-store-wallet-$WHOST
  if [ ! -f "$WSITE" ]; then
    cat > "$WSITE" <<NGX
server {
    listen 80;
    server_name $WHOST;
    client_max_body_size 1m;
    add_header X-Robots-Tag "noindex, nofollow" always;
    location ~ ^/static/v/[0-9a-f]+/(.+)\$ { alias $APP/store/static/\$1; expires 365d; add_header Cache-Control "public, immutable"; }
    location /static/ { alias $APP/store/static/; expires 7d; }
    location / {
        proxy_pass http://127.0.0.1:5080;
        proxy_set_header Host \$host;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_set_header X-Forwarded-Host \$host;
        proxy_read_timeout 30s;
    }
}
NGX
  fi
  ln -sf "$WSITE" "/etc/nginx/sites-enabled/dogecoin-store-wallet-$WHOST"
fi
nginx -t && systemctl reload nginx
touch "$DATA/.installed"

# Staging pulls its branch every 5 minutes. Production never auto-updates.
if [ "$ENVN" = "staging" ]; then
  cat > /etc/systemd/system/dogecoin-store-autoupdate.service <<UNIT
[Unit]
Description=Dogecoin.Store staging auto-update
[Service]
Type=oneshot
ExecStart=/bin/bash -c 'cd $APP && sudo -u dogestore git fetch -q origin $BRANCH && [ "\$(sudo -u dogestore git rev-parse HEAD)" != "\$(sudo -u dogestore git rev-parse origin/$BRANCH)" ] && google_metadata_script_runner startup || true'
UNIT
  cat > /etc/systemd/system/dogecoin-store-autoupdate.timer <<'UNIT'
[Unit]
Description=Check for Dogecoin.Store staging updates every 5 minutes
[Timer]
OnBootSec=3min
OnUnitActiveSec=5min
[Install]
WantedBy=timers.target
UNIT
  systemctl daemon-reload
  systemctl enable --now dogecoin-store-autoupdate.timer
else
  systemctl disable --now dogecoin-store-autoupdate.timer 2>/dev/null || true
fi

# HTTPS: wait (up to 24 h) for DNS to point here, then get a Let's Encrypt certificate
if ! grep -q ssl_certificate "$SITE"; then
  IP="$(md network-interfaces/0/access-configs/0/external-ip)"
  systemctl stop dstore-cert 2>/dev/null || true
  systemd-run --unit=dstore-cert --collect bash -c "
    for i in \$(seq 1 1440); do
      if [ \"\$(dig +short A $HOST @8.8.8.8 | tail -n1)\" = \"$IP\" ]; then
        DOMS='-d $HOST'
        for extra in $NAMES; do
          [ \"\$extra\" = \"$HOST\" ] && continue
          [ \"\$(dig +short A \$extra @8.8.8.8 | tail -n1)\" = \"$IP\" ] && DOMS=\"\$DOMS -d \$extra\"
        done
        certbot --nginx -n --agree-tos --register-unsafely-without-email --redirect --expand --cert-name $HOST \$DOMS && exit 0
      fi
      sleep 60
    done"
fi
# HTTPS for the wallet's host, once its DNS points here
if [ -n "$WHOST" ] && ! grep -q ssl_certificate "/etc/nginx/sites-available/dogecoin-store-wallet-$WHOST"; then
  IP="$(md network-interfaces/0/access-configs/0/external-ip)"
  systemctl stop dstore-wallet-cert 2>/dev/null || true
  systemd-run --unit=dstore-wallet-cert --collect bash -c "
    for i in \$(seq 1 1440); do
      if [ \"\$(dig +short A $WHOST @8.8.8.8 | tail -n1)\" = \"$IP\" ]; then
        certbot --nginx -n --agree-tos --register-unsafely-without-email --redirect --cert-name $WHOST -d $WHOST && exit 0
      fi
      sleep 60
    done"
fi
echo "=== $(date -Is) setup done ($ENVN)"
