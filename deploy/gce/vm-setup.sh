#!/usr/bin/env bash
# Runs on the VM at every boot (as root). Safe to re-run.
set -euo pipefail
exec >>/var/log/dogecoin-store-setup.log 2>&1
echo "=== $(date -Is) setup start"
md() { curl -fsS -H 'Metadata-Flavor: Google' "http://metadata.google.internal/computeMetadata/v1/instance/$1" 2>/dev/null || true; }
HOST="$(md attributes/store-host)"; HOST="${HOST:-staging.dogecoin.store}"
BRANCH="$(md attributes/setup-branch)"; BRANCH="${BRANCH:-main}"
APP=/opt/dogecoin-store DATA=/var/lib/dogecoin-store ETC=/etc/dogecoin-store

if [ ! -f "$DATA/.installed" ]; then
  # 1 GB swap: e2-micro has 1 GB RAM
  if [ ! -f /swapfile ]; then fallocate -l 1G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile && echo '/swapfile none swap sw 0 0' >> /etc/fstab; fi
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -q
  apt-get install -yq python3-venv git nginx certbot python3-certbot-nginx dnsutils sqlite3 unattended-upgrades
  id dogestore >/dev/null 2>&1 || adduser --system --group --home "$APP" dogestore
  mkdir -p "$DATA" "$ETC" && chown dogestore: "$DATA"
  [ -d "$APP/.git" ] || sudo -u dogestore git clone -q https://github.com/bossbuilders/dogecoin.store "$APP"
  # nginx (www-data) serves /static straight from the checkout; the system user's home is 0750 by default
  chmod 755 "$APP"
  if [ ! -f "$ETC/store.env" ]; then
    umask 077
    cat > "$ETC/store.env" <<ENV
STORE_ENV=staging
STORE_SECRET_KEY=$(python3 -c 'import secrets;print(secrets.token_urlsafe(64))')
STORE_DATA_DIR=$DATA
STORE_PUBLIC_URL=https://$HOST
STORE_BEHIND_PROXY=1
STORE_CHAIN_ADAPTERS=blockcypher
ENV
    umask 022
  fi
fi

# Code: staging tracks the chosen branch (production uses approved tags only)
cd "$APP"
sudo -u dogestore git fetch -q origin && sudo -u dogestore git checkout -q "$BRANCH" && sudo -u dogestore git reset -q --hard "origin/$BRANCH"
[ -x .venv/bin/python ] || sudo -u dogestore python3 -m venv .venv
sudo -u dogestore .venv/bin/pip install -q -r requirements.txt
sudo -u dogestore env $(grep -v '^#' "$ETC/store.env" | xargs) .venv/bin/flask --app store.app init-db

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
systemctl start dogecoin-store-payments.timer dogecoin-store-backup.timer

# nginx (HTTP first; certbot adds HTTPS once DNS points here)
if [ ! -f /etc/nginx/sites-available/dogecoin-store ]; then
  cat > /etc/nginx/sites-available/dogecoin-store <<NGX
server {
    listen 80;
    server_name $HOST;
    client_max_body_size 13m;
    add_header X-Robots-Tag "noindex, nofollow" always;
    location /static/ { alias $APP/store/static/; expires 30d; }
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
  ln -sf ../sites-available/dogecoin-store /etc/nginx/sites-enabled/dogecoin-store
  rm -f /etc/nginx/sites-enabled/default
fi
nginx -t && systemctl reload nginx
touch "$DATA/.installed"

# Staging only: pull the staging branch every 5 minutes so updates don't need a manual step.
# (Production never auto-updates; it runs approved release tags only.)
if [ "$(grep -E '^STORE_ENV=' "$ETC/store.env" | cut -d= -f2)" = "staging" ]; then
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
fi

# HTTPS: wait (up to 24 h) for DNS, then get a Let's Encrypt certificate
if [ ! -d "/etc/letsencrypt/live/$HOST" ]; then
  IP="$(md network-interfaces/0/access-configs/0/external-ip)"
  systemctl stop dstore-cert 2>/dev/null || true
  systemd-run --unit=dstore-cert --collect bash -c "
    for i in \$(seq 1 1440); do
      if [ \"\$(dig +short A $HOST @8.8.8.8 | tail -n1)\" = \"$IP\" ]; then
        certbot --nginx -n --agree-tos --register-unsafely-without-email --redirect -d $HOST && exit 0
      fi
      sleep 60
    done"
fi
echo "=== $(date -Is) setup done"
