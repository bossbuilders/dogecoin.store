#!/bin/bash
# Dogecoin.Store indexer VM (startup script). Runs our own:
#   1. Dogecoin Core full node with -txindex (no wallet), RPC on localhost only.
#   2. Doginals indexer (an ord-dogecoin build) once the node has caught up, HTTP on localhost only.
#   3. nginx on port 80 that answers ONLY the Dogecoin.Store VM's internal IP, read-only (GET), JSON API.
# Nothing here holds keys or funds. Safe to re-run at every boot.
#
# VM metadata:
#   indexer-allow       internal IP of the Dogecoin.Store VM (required for nginx to answer anyone)
#   dogecoin-version    default 1.14.9
#   indexer-repo        default https://github.com/bitcoinuniverseio/ord-dogecoin
#   indexer-ref         default a fixed commit (see REF below)
#   indexer-ord-args    the indexer's command line (see the setup log: it prints `ord --help` after building)
set -uo pipefail
exec > >(tee -a /var/log/doge-indexer-setup.log) 2>&1
echo "=== $(date -Is) indexer setup"
md() { curl -fsS -H 'Metadata-Flavor: Google' "http://metadata.google.internal/computeMetadata/v1/instance/$1" 2>/dev/null || true; }
VER="$(md attributes/dogecoin-version)"; VER="${VER:-1.14.9}"
REPO="$(md attributes/indexer-repo)"; REPO="${REPO:-https://github.com/bitcoinuniverseio/ord-dogecoin}"
REF="$(md attributes/indexer-ref)"; REF="${REF:-94d0cc8d9af58c2fc63087893f936add6c6fdae4}"
ALLOW="$(md attributes/indexer-allow)"
ORD_ARGS="$(md attributes/indexer-ord-args)"
ETC=/etc/doge-indexer; DATA=/srv/doge; mkdir -p "$ETC" "$DATA"

for i in $(seq 1 60); do fuser /var/lib/dpkg/lock-frontend >/dev/null 2>&1 || break; sleep 5; done
if [ ! -f "$ETC/.packages" ]; then
  apt-get update -q && DEBIAN_FRONTEND=noninteractive apt-get install -yq build-essential pkg-config libssl-dev git curl jq nginx unattended-upgrades \
    && touch "$ETC/.packages"
fi
id dogecoin >/dev/null 2>&1 || useradd --system --home "$DATA" --shell /usr/sbin/nologin dogecoin
chown dogecoin:dogecoin "$DATA"

# ---- 1. Dogecoin Core ----
if [ "$(cat "$ETC/dogecoin-version" 2>/dev/null)" != "$VER" ]; then
  T=$(mktemp -d); cd "$T"
  BASE="https://github.com/dogecoin/dogecoin/releases/download/v$VER"
  F="dogecoin-$VER-x86_64-linux-gnu.tar.gz"
  if curl -fsSLO "$BASE/$F" && curl -fsSLO "$BASE/SHA256SUMS.asc" && grep " $F\$" SHA256SUMS.asc | sha256sum -c -; then
    tar xzf "$F" && install -m 755 dogecoin-"$VER"/bin/dogecoind dogecoin-"$VER"/bin/dogecoin-cli /usr/local/bin/ && echo "$VER" > "$ETC/dogecoin-version"
    echo "Dogecoin Core $VER installed (checksum matches the release's SHA256SUMS)"
  else
    echo "!! Dogecoin Core download or checksum failed; not installed"
  fi
  cd /; rm -rf "$T"
fi
if [ ! -f "$ETC/rpc.env" ]; then
  PW=$(head -c 32 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 40)
  printf 'RPC_USER=indexer\nRPC_PASSWORD=%s\n' "$PW" > "$ETC/rpc.env"; chmod 600 "$ETC/rpc.env"
fi
. "$ETC/rpc.env"
mkdir -p "$DATA/node"; chown dogecoin:dogecoin "$DATA/node"
cat > "$DATA/node/dogecoin.conf" <<CONF
server=1
txindex=1
disablewallet=1
listen=1
rpcbind=127.0.0.1
rpcallowip=127.0.0.1
rpcuser=$RPC_USER
rpcpassword=$RPC_PASSWORD
dbcache=3000
maxconnections=40
CONF
chown dogecoin:dogecoin "$DATA/node/dogecoin.conf"; chmod 600 "$DATA/node/dogecoin.conf"
cat > /etc/systemd/system/dogecoind.service <<UNIT
[Unit]
Description=Dogecoin Core node (Dogecoin.Store indexer)
After=network-online.target
[Service]
User=dogecoin
ExecStart=/usr/local/bin/dogecoind -datadir=$DATA/node -printtoconsole=0
ExecStop=/usr/local/bin/dogecoin-cli -datadir=$DATA/node stop
Restart=on-failure
TimeoutStopSec=600
[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
[ -x /usr/local/bin/dogecoind ] && systemctl enable --now dogecoind

# ---- 2. Doginals indexer (built from source) ----
if [ ! -x "$DATA/.cargo/bin/cargo" ]; then
  sudo -u dogecoin -H bash -c "cd $DATA && curl -fsSL https://sh.rustup.rs | sh -s -- -y --profile minimal" || echo "!! Rust install failed"
fi
SRC="$DATA/ord-src"
if [ ! -d "$SRC/.git" ]; then sudo -u dogecoin -H git clone -q "$REPO" "$SRC" || echo "!! could not clone $REPO"; fi
if [ -d "$SRC/.git" ]; then
  cd "$SRC"
  sudo -u dogecoin -H git remote set-url origin "$REPO"
  sudo -u dogecoin -H git fetch -q origin "$REF" && sudo -u dogecoin -H git checkout -q --detach FETCH_HEAD
  HEAD=$(sudo -u dogecoin -H git rev-parse HEAD)
  if [ "$(cat "$ETC/ord-built" 2>/dev/null)" != "$HEAD" ]; then
    echo "building indexer $REPO @ $HEAD (takes 10-30 minutes)"
    if sudo -u dogecoin -H bash -c "cd $SRC && $DATA/.cargo/bin/cargo build --release --locked -q"; then
      BIN=$(find "$SRC/target/release" -maxdepth 1 -type f -perm -u+x -name 'ord*' | head -n1)
      install -m 755 "$BIN" /usr/local/bin/doge-ord && echo "$HEAD" > "$ETC/ord-built"
      echo "---- doge-ord --help (use this to set indexer-ord-args) ----"; /usr/local/bin/doge-ord --help 2>&1 | head -80
      echo "---- doge-ord server --help ----"; /usr/local/bin/doge-ord server --help 2>&1 | head -60
    else echo "!! indexer build failed"; fi
  fi
  cd /
fi
# The indexer starts once the node has caught up. RPC details come from rpc.env (never printed).
cat > /usr/local/bin/doge-ord-run <<'RUN'
#!/bin/bash
. /etc/doge-indexer/rpc.env
until /usr/local/bin/dogecoin-cli -datadir=/srv/doge/node getblockchaininfo 2>/dev/null | jq -e '.verificationprogress > 0.9999' >/dev/null; do sleep 120; done
ARGS="$(cat /etc/doge-indexer/ord-args 2>/dev/null)"
[ -n "$ARGS" ] || { echo "indexer-ord-args is not set yet"; sleep 3600; exit 1; }
ARGS="${ARGS//\{RPC_USER\}/$RPC_USER}"; ARGS="${ARGS//\{RPC_PASSWORD\}/$RPC_PASSWORD}"; ARGS="${ARGS//\{DATA\}//srv/doge/ord}"
mkdir -p /srv/doge/ord
exec /usr/local/bin/doge-ord $ARGS
RUN
chmod 755 /usr/local/bin/doge-ord-run
printf '%s' "$ORD_ARGS" > "$ETC/ord-args"; chown root:dogecoin "$ETC/ord-args" "$ETC/rpc.env"; chmod 640 "$ETC/ord-args" "$ETC/rpc.env"
cat > /etc/systemd/system/doge-ord.service <<UNIT
[Unit]
Description=Doginals indexer (Dogecoin.Store)
After=dogecoind.service
Requires=dogecoind.service
[Service]
User=dogecoin
Environment=RUST_LOG=info
ExecStart=/usr/local/bin/doge-ord-run
Restart=always
RestartSec=60
[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
[ -x /usr/local/bin/doge-ord ] && systemctl enable doge-ord && systemctl restart doge-ord

# Daily backup copy of the index (Dogecoin reorgs more often than Bitcoin; ord can't always undo a deep one).
cat > /usr/local/bin/doge-ord-backup <<'RUN'
#!/bin/bash
f=$(find /srv/doge/ord -name index.redb | head -n1); [ -n "$f" ] || exit 0
systemctl stop doge-ord; cp --reflink=auto "$f" "$f.bak-$(date +%F)"; systemctl start doge-ord
ls -1t "$f".bak-* | tail -n +3 | xargs -r rm -f
RUN
chmod 755 /usr/local/bin/doge-ord-backup
cat > /etc/systemd/system/doge-ord-backup.service <<'UNIT'
[Unit]
Description=Copy the Doginals index (keeps 2)
[Service]
Type=oneshot
ExecStart=/usr/local/bin/doge-ord-backup
UNIT
cat > /etc/systemd/system/doge-ord-backup.timer <<'UNIT'
[Unit]
Description=Daily Doginals index backup
[Timer]
OnCalendar=*-*-* 04:30:00
Persistent=true
[Install]
WantedBy=timers.target
UNIT
systemctl daemon-reload; systemctl enable --now doge-ord-backup.timer

# ---- 3. nginx: read-only, only for the Dogecoin.Store VM ----
cat > /etc/nginx/sites-available/doge-indexer <<NGX
server {
    listen 80 default_server;
    server_name _;
    $( [ -n "$ALLOW" ] && echo "allow $ALLOW;" )
    deny all;
    location / {
        limit_except GET { deny all; }
        proxy_pass http://127.0.0.1:8080;
        proxy_set_header Accept "application/json";
        proxy_read_timeout 15s;
    }
}
NGX
rm -f /etc/nginx/sites-enabled/default; ln -sf /etc/nginx/sites-available/doge-indexer /etc/nginx/sites-enabled/doge-indexer
nginx -t && systemctl reload nginx
echo "=== $(date -Is) indexer setup done. Node: $(/usr/local/bin/dogecoin-cli -datadir=$DATA/node getblockcount 2>/dev/null || echo starting) blocks"
