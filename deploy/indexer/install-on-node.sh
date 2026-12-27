#!/usr/bin/env bash
# Install the Doginals indexer on a server that ALREADY runs a Dogecoin node (for example BossOS's server),
# so we reuse that node instead of paying for another one. Run as root (e.g. from Termius):
#
#   curl -fsSL https://raw.githubusercontent.com/bossbuilders/dogecoin.store/gce-staging/deploy/indexer/install-on-node.sh -o install-on-node.sh
#   sudo bash install-on-node.sh --conf /path/to/dogecoin.conf --domain indexer.dogecoin.store --allow 35.231.228.240
#
# It never touches the node's wallet or funds: it only reads the chain over RPC on this machine.
# It adds: the indexer (localhost:8080), and nginx on --domain with HTTPS, answering GET requests only from the
# --allow IP(s) and only with the access key it prints at the end (put that key in the store VM's metadata).
set -euo pipefail
CONF=""; DOMAIN=""; ALLOW=""; REPO="https://github.com/bitcoinuniverseio/ord-dogecoin"; REF="94d0cc8d9af58c2fc63087893f936add6c6fdae4"; ORD_ARGS=""
while [ $# -gt 0 ]; do case "$1" in
  --conf) CONF="$2"; shift 2;; --domain) DOMAIN="$2"; shift 2;; --allow) ALLOW="$2"; shift 2;;
  --repo) REPO="$2"; shift 2;; --ref) REF="$2"; shift 2;; --ord-args) ORD_ARGS="$2"; shift 2;;
  *) echo "unknown option $1"; exit 1;; esac; done
[ -n "$CONF" ] && [ -f "$CONF" ] || { echo "Give --conf with the node's dogecoin.conf"; exit 1; }
[ -n "$DOMAIN" ] && [ -n "$ALLOW" ] || { echo "Give --domain and --allow"; exit 1; }
DATADIR=$(dirname "$CONF")
val() { grep -E "^\s*$1\s*=" "$CONF" | tail -n1 | cut -d= -f2- | tr -d ' \r'; }
RPC_USER=$(val rpcuser); RPC_PASSWORD=$(val rpcpassword); RPC_PORT=$(val rpcport); RPC_PORT=${RPC_PORT:-22555}
CLI=$(command -v dogecoin-cli || echo /usr/local/bin/dogecoin-cli)
call() { "$CLI" -conf="$CONF" -datadir="$DATADIR" "$@"; }

echo "== checking the node"
call getblockcount >/dev/null || { echo "Can't talk to the node with $CONF"; exit 1; }
if [ "$(val txindex)" != "1" ]; then
  echo "!! This node runs without txindex=1. The indexer needs it."
  echo "   Add txindex=1 to $CONF and restart the node with -reindex (takes many hours), then run this again."
  exit 1
fi
H1=$(call getblockhash 1); TX1=$(call getblock "$H1" | grep -m1 -A1 '"tx"' | tail -n1 | tr -dc '0-9a-f')
call getrawtransaction "$TX1" >/dev/null || { echo "!! txindex isn't built yet (getrawtransaction failed). Let the node finish reindexing."; exit 1; }
DISK=$(df -BG --output=avail "$DATADIR" | tail -n1 | tr -dc 0-9)
echo "node OK at block $(call getblockcount); free disk ${DISK} GB"
[ "$DISK" -ge 150 ] || echo "!! Less than 150 GB free: the Doginals index may not fit. Add disk before indexing."

echo "== installing build tools and the indexer (10-30 minutes)"
export DEBIAN_FRONTEND=noninteractive
apt-get update -q && apt-get install -yq build-essential pkg-config libssl-dev git curl nginx certbot python3-certbot-nginx >/dev/null
id doge-ord >/dev/null 2>&1 || useradd --system --create-home --home /srv/doge-ord --shell /usr/sbin/nologin doge-ord
H=/srv/doge-ord
[ -x "$H/.cargo/bin/cargo" ] || sudo -u doge-ord -H bash -c "curl -fsSL https://sh.rustup.rs | sh -s -- -y --profile minimal"
[ -d "$H/src/.git" ] || sudo -u doge-ord -H git clone -q "$REPO" "$H/src"
sudo -u doge-ord -H bash -c "cd $H/src && git fetch -q origin $REF && git checkout -q --detach FETCH_HEAD && $H/.cargo/bin/cargo build --release --locked -q"
BIN=$(find "$H/src/target/release" -maxdepth 1 -type f -perm -u+x -name 'ord*' | head -n1)
install -m 755 "$BIN" /usr/local/bin/doge-ord
mkdir -p /etc/doge-indexer
printf 'RPC_USER=%s\nRPC_PASSWORD=%s\nRPC_URL=http://127.0.0.1:%s\n' "$RPC_USER" "$RPC_PASSWORD" "$RPC_PORT" > /etc/doge-indexer/rpc.env
[ -n "$ORD_ARGS" ] && printf '%s' "$ORD_ARGS" > /etc/doge-indexer/ord-args
chown root:doge-ord /etc/doge-indexer/*; chmod 640 /etc/doge-indexer/*
cat > /usr/local/bin/doge-ord-run <<'RUN'
#!/bin/bash
. /etc/doge-indexer/rpc.env
ARGS="$(cat /etc/doge-indexer/ord-args 2>/dev/null)"
[ -n "$ARGS" ] || { echo "Set the indexer's options in /etc/doge-indexer/ord-args"; sleep 3600; exit 1; }
ARGS="${ARGS//\{RPC_USER\}/$RPC_USER}"; ARGS="${ARGS//\{RPC_PASSWORD\}/$RPC_PASSWORD}"; ARGS="${ARGS//\{RPC_URL\}/$RPC_URL}"; ARGS="${ARGS//\{DATA\}//srv/doge-ord/data}"
mkdir -p /srv/doge-ord/data
exec nice -n 10 /usr/local/bin/doge-ord $ARGS
RUN
chmod 755 /usr/local/bin/doge-ord-run
cat > /etc/systemd/system/doge-ord.service <<'UNIT'
[Unit]
Description=Doginals indexer (Dogecoin.Store)
After=network-online.target
[Service]
User=doge-ord
ExecStart=/usr/local/bin/doge-ord-run
Restart=always
RestartSec=60
[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload && systemctl enable doge-ord && systemctl restart doge-ord

echo "== nginx on $DOMAIN (HTTPS, allow-list, access key)"
KEYF=/etc/doge-indexer/access-key
[ -s "$KEYF" ] || head -c 32 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 40 > "$KEYF"
KEY=$(cat "$KEYF"); chmod 600 "$KEYF"
ALLOWS=$(for ip in ${ALLOW//,/ }; do echo "    allow $ip;"; done)
cat > /etc/nginx/sites-available/doge-indexer <<NGX
server {
    listen 80;
    server_name $DOMAIN;
$ALLOWS
    deny all;
    location / {
        limit_except GET { deny all; }
        if (\$http_x_indexer_key != "$KEY") { return 403; }
        proxy_pass http://127.0.0.1:8080;
        proxy_set_header Accept "application/json";
        proxy_read_timeout 15s;
    }
}
NGX
ln -sf /etc/nginx/sites-available/doge-indexer /etc/nginx/sites-enabled/doge-indexer
nginx -t && systemctl reload nginx
certbot --nginx -n --agree-tos --register-unsafely-without-email --redirect -d "$DOMAIN" || echo "!! HTTPS not issued yet: point $DOMAIN's DNS at this server and run: certbot --nginx -d $DOMAIN"

cat <<MSG

== Done.
Indexer options: set them in /etc/doge-indexer/ord-args, then: systemctl restart doge-ord
  (see: doge-ord --help ; placeholders {RPC_URL} {RPC_USER} {RPC_PASSWORD} {DATA}; the JSON API must listen on 127.0.0.1:8080)

On the dogecoin.store VM, add metadata:
  doginals-indexer-url   = https://$DOMAIN
  doginals-indexer-token = (the access key below)
Access key: $KEY
MSG
