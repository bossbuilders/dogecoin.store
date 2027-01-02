#!/usr/bin/env bash
# Ðnode installer (macOS and Linux). Connects your Dogecoin node to the Dogecoin.Store ecosystem.
#
#   curl -fsSL __STORE__/network/install.sh | bash
#   curl -fsSL __STORE__/network/install.sh | bash -s -- --data /Volumes/DogecoinSSD/dnode
#
# Options:
#   --data DIR     Where to keep NEW node and indexer data (an external SSD is ideal). Default: Dogecoin's usual folder.
#   --conf FILE    Your existing dogecoin.conf (default: the usual place, or DIR/dogecoin/dogecoin.conf with --data).
#   --node-only    Connect just the node, without a Doginals indexer. This is what happens the first time if you choose nothing.
#   --indexer KIND Also run a Doginals indexer: dawg (ÐAWG, our own fast one, ON TRIAL: the network doesn't use its answers yet),
#                  ord (ord-dogecoin, the one the network uses; very slow on older computers), both (ord answers, ÐAWG runs
#                  beside it so you can compare), or none. It starts reading once Dogecoin Core has finished syncing.
#   --no-wallet    Turn off the wallet inside Dogecoin Core (adds disablewallet=1 to dogecoin.conf). Nothing in it is deleted.
#   --keep-wallet  Connect a Dogecoin Core whose own wallet is on. Not advised: use a computer without a wallet.
#   --now          Let the indexer start right away instead, while Dogecoin Core is still syncing. Both get slower.
#   --dawg-data DIR  Where ÐAWG keeps its data, or already has it. Default: next to the other indexer data.
#   --addresses yes  ÐAWG also keeps every address's coins and history, so wallets can ask this node for balances. It reads
#                  from block 0 in its own file: a day or more and tens of GB. no turns it off again (the file stays).
#   --send-tx yes  Let wallets send their signed transactions through this node (it can't spend anything). Default no.
#   --world yes    Also run DogeWorld (beta): ÐAWG keeps the world's feed from its start block and the world engine follows
#                  it, so this node can answer for the world. Needs --indexer dawg. no turns it off (its data stays).
#   --media yes    Also carry ÐMedia calls (LiveÐ rooms), for TRUSTED Ðnodes only. Installs Node.js (and Caddy with
#                  --media-domain) with Homebrew on a Mac, gets ÐMedia from the store, asks your router to open its ports
#                  (UPnP) and turns it on. It shows what it means for your internet address first. no turns it off.
#   --media-domain NAME  With --media yes: also be a coordinator at NAME (a name you control; you point its DNS here).
#   --accept-media-notice  You have read the ÐMedia notice (for runs without a terminal to answer in).
#   --name NAME    A name for this node on the network page.
#   --yes          Let the installer ADD missing lines to an existing dogecoin.conf (it backs the file up first).
#
# Safe by design: it never overwrites an existing file. It only makes new files, adds lines to your dogecoin.conf
# after a backup when you pass --yes, and starts background services for your user. Nothing listens outside this
# computer: the node's RPC and the indexer stay on 127.0.0.1, and the agent only connects OUT to the hub.
set -euo pipefail
STORE="__STORE__"
AGENT_SHA="__AGENT_SHA256__"
ORD_REPO="https://github.com/bitcoinuniverseio/ord-dogecoin"
ORD_REF="94d0cc8d9af58c2fc63087893f936add6c6fdae4"   # a fixed version, so every node builds the same code; change it only after testing a newer one
DAWG_REPO="https://github.com/bossbuilders/dogecoin.store"
DAWG_REF="5e1a692b0aefff68a87fa7d6423f7397eff3bb2b"   # ÐAWG 0.7.0 (DogeWorld feed) and the DogeWorld engine 0.2.0, built from the same commit
DATA=""; CONF=""; NODE_ONLY=0; KIND=""; DAWG_DATA=""; NAME=""; YES=0; NOW=0; NOWALLET=0; KEEPWALLET=0; ADDRS=""; SENDTX=""; WORLD=""; MEDIA=""; MEDIA_DOMAIN=""; MEDIA_OK=0
while [ $# -gt 0 ]; do case "$1" in
  --data) DATA="$2"; shift 2;; --conf) CONF="$2"; shift 2;; --node-only) NODE_ONLY=1; shift;;
  --name) NAME="$2"; shift 2;; --yes) YES=1; shift;; --now) NOW=1; shift;; --no-wallet) NOWALLET=1; shift;; --keep-wallet) KEEPWALLET=1; shift;;
  --indexer) KIND="${2:-}"; shift 2;; --dawg-data) DAWG_DATA="${2:-}"; shift 2;;
  --addresses) ADDRS="${2:-}"; shift 2;; --send-tx) SENDTX="${2:-}"; shift 2;; --world) WORLD="${2:-}"; shift 2;;
  --media) MEDIA="${2:-}"; shift 2;; --media-domain) MEDIA_DOMAIN="${2:-}"; shift 2;; --accept-media-notice) MEDIA_OK=1; shift;; *) echo "Unknown option: $1"; exit 1;; esac; done
case "$ADDRS" in ""|yes|no) ;; *) echo "--addresses takes yes or no."; exit 1;; esac
case "$SENDTX" in ""|yes|no) ;; *) echo "--send-tx takes yes or no."; exit 1;; esac
case "$WORLD" in ""|yes|no) ;; *) echo "--world takes yes or no."; exit 1;; esac
case "$MEDIA" in ""|yes|no) ;; *) echo "--media takes yes or no."; exit 1;; esac
if [ -n "$MEDIA_DOMAIN" ] && [ "$MEDIA" != yes ]; then echo "--media-domain goes with --media yes."; exit 1; fi

if [ -z "$KIND" ]; then     # running it again keeps the choice made before
  KIND=none
  if [ -f "$HOME/.dnode/run-dawg.sh" ]; then if [ -f "$HOME/.dnode/run-indexer.sh" ]; then KIND=both; else KIND=dawg; fi
  elif [ -f "$HOME/.dnode/run-indexer.sh" ]; then KIND=ord; fi
fi
case "$KIND" in ord|dawg|both) ;; none) NODE_ONLY=1;; *) echo "--indexer takes dawg, ord, both or none."; exit 1;; esac
case "$DAWG_DATA" in ""|/*) ;; *) echo "--dawg-data needs a full path, starting with /."; exit 1;; esac
if [ -z "$WORLD" ]; then WORLD=no; [ -f "$HOME/.dnode/run-world.sh" ] && WORLD=yes; fi   # keep the choice made before
if [ $WORLD = yes ] && [ $KIND != dawg ] && [ $KIND != both ]; then echo "--world yes needs ÐAWG: add --indexer dawg."; exit 1; fi

say() { printf '\n== %s\n' "$*"; }
stop() { printf '\n!! %s\n' "$*"; exit 1; }
OS="$(uname -s)"
[ "$OS" = "Darwin" ] || [ "$OS" = "Linux" ] || stop "This installer supports macOS and Linux."
command -v curl >/dev/null || stop "curl is needed."
command -v python3 >/dev/null || stop "python3 is needed (macOS: run 'xcode-select --install')."
python3 -c 'import sys; sys.exit(sys.version_info < (3, 8))' || stop "python3 3.8 or newer is needed."
BN="$HOME/.dnode"; mkdir -p "$BN/logs"; chmod 700 "$BN"
# Run from a stable folder: a "curl | bash" run from a removed folder or a USB drive shouldn't break anything.
cd "$HOME"

# ---------- 1. Dogecoin Core ----------
say "Looking for Dogecoin Core"
NODE_BIN=""; QT=0
if command -v dogecoind >/dev/null; then NODE_BIN="$(command -v dogecoind)"
elif [ "$OS" = "Darwin" ]; then
  # In Applications, or wherever the one that's running now was opened from.
  for b in "/Applications/Dogecoin-Qt.app/Contents/MacOS/Dogecoin-Qt" "$HOME/Applications/Dogecoin-Qt.app/Contents/MacOS/Dogecoin-Qt" "$(ps -axo comm= 2>/dev/null | grep -E '/Dogecoin-Qt$' | head -n1 || true)"; do
    if [ -n "$b" ] && [ -x "$b" ]; then NODE_BIN="$b"; QT=1; break; fi
  done
else NODE_BIN="$(ps -axo args= 2>/dev/null | grep -oE '^/[^ ]*/dogecoind' | head -n1 || true)"
fi
[ -n "$NODE_BIN" ] || stop "Dogecoin Core isn't installed. Get it from https://github.com/dogecoin/dogecoin/releases (official), then run this again."
echo "Found: $NODE_BIN"
RUNNING=0; { pgrep -x dogecoind >/dev/null || pgrep -f "Dogecoin-Qt" >/dev/null; } && RUNNING=1
[ $RUNNING = 1 ] && echo "A Dogecoin node is already running."

# Running this again without --conf or --data: keep using the dogecoin.conf chosen last time.
if [ -z "$CONF$DATA" ] && [ -f "$BN/config.json" ]; then
  OLD="$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1])).get("conf") or "")' "$BN/config.json" 2>/dev/null || true)"
  if [ -n "$OLD" ] && [ -f "$OLD" ]; then CONF="$OLD"; echo "Using the same dogecoin.conf as last time: $CONF"; fi
fi
if [ "$OS" = "Darwin" ]; then DEF_DIR="$HOME/Library/Application Support/Dogecoin"; else DEF_DIR="$HOME/.dogecoin"; fi
if [ -n "$CONF" ]; then DATADIR="$(cd "$(dirname "$CONF")" && pwd)"
elif [ -n "$DATA" ]; then DATADIR="$DATA/dogecoin"; CONF="$DATADIR/dogecoin.conf"
else DATADIR="$DEF_DIR"; CONF="$DATADIR/dogecoin.conf"; fi
if [ -n "$DATA" ]; then
  PARENT="$(dirname "$DATA")"
  [ -d "$PARENT" ] || stop "$PARENT doesn't exist. Is the drive connected?"
fi

# ---------- 2. dogecoin.conf ----------
say "Checking $CONF"
val() { grep -E "^[[:space:]]*$1[[:space:]]*=" "$CONF" 2>/dev/null | tail -n1 | cut -d= -f2- | tr -d ' \r' || true; }
RPCPASS_NEW="$(python3 -c 'import secrets;print(secrets.token_urlsafe(24))')"
if [ -f "$CONF" ]; then
  if [ "$(val disablewallet)" != "1" ] && [ $NOWALLET = 0 ]; then
    echo "The wallet inside this Dogecoin Core is on. Ðnode only reads from Core, but Core has no such thing as a read-only"
    echo "login: whoever got hold of dogecoin.conf, or of this program, could also use the wallet. Safest is a node without one."
    echo "  - No coins in it: run this again with --no-wallet --yes. It turns the wallet off and deletes nothing."
    echo "  - Coins in it:    use another computer for the node, or move the coins out first."
    if ! grep -q '"signed": *true' "$BN/config.json" 2>/dev/null && [ $KEEPWALLET = 0 ]; then
      stop "Nothing was changed. If you understand that and want it anyway, run this again with --keep-wallet."
    fi
  fi
  MISSING=()
  [ "$(val server)" = "1" ] || MISSING+=("server=1")
  [ $NOWALLET = 0 ] || [ "$(val disablewallet)" = "1" ] || MISSING+=("disablewallet=1")
  [ $NODE_ONLY = 1 ] || [ "$(val txindex)" = "1" ] || MISSING+=("txindex=1")
  if [ -z "$(val rpcuser)" ] || [ -z "$(val rpcpassword)" ]; then
    [ -n "$(val rpcauth)" ] && stop "Your dogecoin.conf uses rpcauth. Add a separate rpcuser and rpcpassword for this computer, then run again."
    [ $NODE_ONLY = 1 ] || MISSING+=("rpcuser=dnode" "rpcpassword=$RPCPASS_NEW")
  fi
  if [ ${#MISSING[@]} -gt 0 ]; then
    echo "Your dogecoin.conf needs these lines:"; for l in "${MISSING[@]}"; do case "$l" in rpcpassword=*) echo "  rpcpassword=(a new random password)";; *) echo "  $l";; esac; done
    if [ $YES = 1 ]; then
      BAK="$CONF.bak-$(date +%Y%m%d-%H%M%S)"; cp -p "$CONF" "$BAK"; echo "Backed up to $BAK"
      { echo ""; echo "# Added by Ðnode installer $(date +%F)"; for l in "${MISSING[@]}"; do echo "$l"; done; } >> "$CONF"
      echo "Added. Restart your Dogecoin node for them to take effect."
      for l in "${MISSING[@]}"; do [ "$l" = "txindex=1" ] && echo "txindex is new: start the node ONCE with -reindex (takes many hours; the indexer waits)."; done
    else
      stop "Nothing was changed. Add those lines yourself, or run again with --yes to let the installer back up the file and add them."
    fi
  else echo "Looks good."; fi
else
  [ -e "$DATADIR" ] && [ -n "$(ls -A "$DATADIR" 2>/dev/null)" ] && [ ! -f "$CONF" ] && echo "Using the existing data in $DATADIR with a new dogecoin.conf."
  mkdir -p "$DATADIR"
  MEM_MB=$(( $( [ "$OS" = "Darwin" ] && sysctl -n hw.memsize || awk '/MemTotal/{print $2*1024}' /proc/meminfo ) / 1048576 ))
  DBCACHE=$(( MEM_MB / 6 )); [ $DBCACHE -gt 2000 ] && DBCACHE=2000; [ $DBCACHE -lt 300 ] && DBCACHE=300
  umask 077
  cat > "$CONF" <<CONF
# Made by Ðnode installer $(date +%F). Your node: no wallet, RPC only on this computer.
server=1
txindex=1
disablewallet=1
rpcbind=127.0.0.1
rpcallowip=127.0.0.1
rpcuser=dnode
rpcpassword=$RPCPASS_NEW
dbcache=$DBCACHE
maxconnections=24
maxuploadtarget=5000
CONF
  umask 022
  echo "Made a new dogecoin.conf (no wallet; RPC on this computer only; uploads capped at 5 GB a day)."
fi
RPCPORT="$(val rpcport)"; RPCPORT="${RPCPORT:-22555}"

# ---------- background services (launchd on macOS, systemd --user on Linux) ----------
service() {  # service NAME SCRIPT: run SCRIPT in the background, restart it if it stops. Never replaces an existing one.
  local name="$1" script="$2"
  if [ "$OS" = "Darwin" ]; then
    local plist="$HOME/Library/LaunchAgents/store.dogecoin.dnode.$name.plist"
    if [ -f "$plist" ]; then echo "Service $name already set up ($plist); left as is."; launchctl load -w "$plist" 2>/dev/null || true; return; fi
    mkdir -p "$HOME/Library/LaunchAgents"
    cat > "$plist" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>store.dogecoin.dnode.$name</string>
  <key>ProgramArguments</key><array><string>/bin/bash</string><string>$script</string></array>
  <key>RunAtLoad</key><true/><key>KeepAlive</key><true/><key>ThrottleInterval</key><integer>30</integer>
  <key>ProcessType</key><string>Background</string><key>LowPriorityIO</key><true/>
  <key>StandardOutPath</key><string>$BN/logs/$name.log</string><key>StandardErrorPath</key><string>$BN/logs/$name.log</string>
</dict></plist>
PL
    launchctl load -w "$plist"
  else
    local unit="$HOME/.config/systemd/user/dnode-$name.service"
    if [ -f "$unit" ]; then echo "Service $name already set up ($unit); left as is."; systemctl --user enable --now "dnode-$name" || true; return; fi
    mkdir -p "$(dirname "$unit")"
    printf '[Unit]\nDescription=Ðnode: %s\n[Service]\nExecStart=/bin/bash %s\nRestart=always\nRestartSec=30\nNice=10\n[Install]\nWantedBy=default.target\n' "$name" "$script" > "$unit"
    systemctl --user daemon-reload && systemctl --user enable --now "dnode-$name"
    loginctl show-user "${USER:-$(id -un)}" 2>/dev/null | grep -q 'Linger=yes' || echo "Tip: to keep it running after you log out: sudo loginctl enable-linger ${USER:-$(id -un)}"
  fi
}
saved() {  # saved SCRIPT SED: a setting from a script made by an earlier run, or nothing
  if [ -f "$BN/$1" ]; then sed -n "$2" "$BN/$1" | tail -n1; fi
}
core_wait() {  # the line that makes an indexer wait for Dogecoin Core: reading the chain twice at once slows both down a lot
  if [ $NOW = 1 ]; then echo "# Started with --now: it doesn't wait for Dogecoin Core to finish syncing."
  else echo "until python3 \"$BN/dnode.py\" core-ready --conf \"$CONF\"; do sleep 300; done"; fi
}
newfile() {  # newfile PATH: fail instead of overwriting something that isn't ours
  if [ -f "$1" ] && ! grep -q 'Ðnode' "$1"; then stop "$1 already exists and isn't ours; not touching it."; fi
}

if [ $RUNNING = 0 ]; then
  say "Starting your Dogecoin node in the background"
  newfile "$BN/run-node.sh"
  if [ $QT = 1 ]; then EXTRA="-min -server"; else EXTRA=""; fi
  cat > "$BN/run-node.sh" <<RUN
#!/bin/bash
# Ðnode: start the Dogecoin node once its data folder is there (an external drive may mount late).
until [ -d "$DATADIR" ]; do sleep 30; done
exec nice -n 5 "$NODE_BIN" $EXTRA -datadir="$DATADIR" -conf="$CONF"
RUN
  service node "$BN/run-node.sh"
  [ $QT = 1 ] && echo "On macOS this starts Dogecoin-Qt minimized at login. Keep the Mac awake: System Preferences > Battery > Power Adapter."
else
  echo "Leaving your running node as it is (it needs the settings above; restart it if lines were added)."
fi

# ---------- 3. Doginals indexer ----------
IDX_URL=""; DAWG_URL=""
if [ $NODE_ONLY = 0 ]; then
  if [ "$OS" = "Darwin" ]; then xcode-select -p >/dev/null 2>&1 || stop "Apple's command line tools are needed: run 'xcode-select --install', then this again."
  else
    command -v cc >/dev/null || stop "Build tools are needed: sudo apt-get install -y build-essential git   (then run this again)"
    if [ $KIND != dawg ]; then command -v pkg-config >/dev/null && pkg-config --exists openssl || stop "Build tools are needed: sudo apt-get install -y build-essential pkg-config libssl-dev git   (then run this again)"; fi
    if [ $KIND != ord ]; then echo 'int main(void){return 0;}' | cc -x c - -o /dev/null -lsqlite3 2>/dev/null || stop "SQLite is needed: sudo apt-get install -y libsqlite3-dev   (then run this again)"; fi
  fi
  command -v git >/dev/null || stop "git is needed."
  if [ ! -x "$HOME/.cargo/bin/cargo" ] && ! command -v cargo >/dev/null; then
    echo "Installing Rust for your user (rustup, official)…"
    curl -fsSL https://sh.rustup.rs | sh -s -- -y --profile minimal --no-modify-path
  fi
  CARGO="$(command -v cargo || echo "$HOME/.cargo/bin/cargo")"
fi
if [ $NODE_ONLY = 0 ] && [ $KIND != dawg ]; then
  say "Building the Doginals indexer (first time: 20-60 minutes)"
  IDX_HOME=""
  [ -n "$DATA" ] || IDX_HOME="$(saved run-indexer.sh 's|.*--data-dir="\(.*\)/data".*|\1|p')"   # same place as last time
  IDX_HOME="${IDX_HOME:-${DATA:-$BN}/ord}"; mkdir -p "$IDX_HOME"
  [ -d "$IDX_HOME/src/.git" ] || git clone -q "$ORD_REPO" "$IDX_HOME/src"
  (cd "$IDX_HOME/src" && git fetch -q origin "$ORD_REF" && git checkout -q --detach "$ORD_REF" && nice "$CARGO" build --release --locked -q)
  ORD="$(find "$IDX_HOME/src/target/release" -maxdepth 1 -type f -perm -u+x -name 'ord*' | head -n1)"
  [ -n "$ORD" ] || stop "The indexer didn't build. See the messages above."
  # The JSON data files sit at the top of ord-dogecoin's source. Don't search for "*subsid*": on macOS that can
  # match src/subcommand/subsidy.rs first, and the indexer then panics with "Unable to parse JSON".
  SUBS="$IDX_HOME/src/subsidies.json"; SATS="$IDX_HOME/src/starting_sats.json"
  [ -f "$SUBS" ] || SUBS="$(find "$IDX_HOME/src" -maxdepth 3 -type f -iname '*subsid*.json' | head -n1)"
  [ -f "$SATS" ] || SATS="$(find "$IDX_HOME/src" -maxdepth 3 -type f -iname '*starting*sat*.json' | head -n1)"
  [ -n "$SUBS" ] && [ -n "$SATS" ] || stop "Couldn't find the indexer's subsidies / starting-sats files in its source."
  # On a second run the indexer is already listening: keep its port, or the agent would look for it in the wrong place.
  PORT="$(saved run-indexer.sh 's/.*--http-port=\([0-9]*\).*/\1/p')"
  if [ -z "$PORT" ]; then PORT=8080; if (lsof -nP -iTCP:$PORT -sTCP:LISTEN >/dev/null 2>&1); then PORT=8089; fi; fi
  newfile "$BN/run-indexer.sh"
  cat > "$BN/run-indexer.sh" <<RUN
#!/bin/bash
# Ðnode: the Doginals indexer, on this computer only (127.0.0.1:$PORT).
until [ -d "$DATADIR" ] && [ -d "$IDX_HOME" ]; do sleep 30; done
U=\$(grep -E '^[[:space:]]*rpcuser[[:space:]]*=' "$CONF" | tail -n1 | cut -d= -f2- | tr -d ' \r')
P=\$(grep -E '^[[:space:]]*rpcpassword[[:space:]]*=' "$CONF" | tail -n1 | cut -d= -f2- | tr -d ' \r')
$(core_wait)
export RUST_LOG=warn SUBSIDIES_PATH="$SUBS" STARTING_SATS_PATH="$SATS"
exec nice -n 10 "$ORD" --rpc-url="http://\$U:\$P@127.0.0.1:$RPCPORT" --data-dir="$IDX_HOME/data" \\
  --first-inscription-height=4609723 --index-transactions server --http --address=127.0.0.1 --http-port=$PORT
RUN
  chmod 700 "$BN/run-indexer.sh"
  service indexer "$BN/run-indexer.sh"
  IDX_URL="http://127.0.0.1:$PORT"
fi

# ÐAWG, our own indexer. On trial, so it's only installed when asked for.
if [ $NODE_ONLY = 0 ] && [ $KIND != ord ]; then
  say "Building ÐAWG (on trial; a few minutes)"
  OLD="$(saved run-dawg.sh 's|.* --data "\([^"]*\)".*|\1|p')"
  if [ -z "$DAWG_DATA" ]; then if [ -z "$DATA" ] && [ -n "$OLD" ]; then DAWG_DATA="$OLD"; else DAWG_DATA="${DATA:-$BN}/dawg/data"; fi; fi
  case "$DAWG_DATA" in /Volumes/*/*) [ -d "/Volumes/$(echo "$DAWG_DATA" | cut -d/ -f3)" ] || stop "The drive for $DAWG_DATA isn't connected.";; esac
  DAWG_HOME="$BN/dawg"; mkdir -p "$DAWG_HOME" "$DAWG_DATA"
  # Only this one version is fetched. Its name is a fingerprint of its contents, so git refuses anything else.
  [ -d "$DAWG_HOME/src/.git" ] || git init -q "$DAWG_HOME/src"
  (cd "$DAWG_HOME/src" && git fetch -q --depth 1 "$DAWG_REPO" "$DAWG_REF" && git checkout -q --detach "$DAWG_REF" \
    && cd dawg && nice "$CARGO" build --release --locked --offline -q) \
    || stop "ÐAWG didn't build. If the messages above mention the Rust version, run: rustup update   (then this again)"
  NEW="$DAWG_HOME/src/dawg/target/release/dawg"; CHANGED=0
  if ! cmp -s "$NEW" "$DAWG_HOME/dawg"; then CHANGED=1; cp "$NEW" "$DAWG_HOME/dawg.new"; mv "$DAWG_HOME/dawg.new" "$DAWG_HOME/dawg"; fi
  is_dawg() { curl -fsS -m 5 "http://127.0.0.1:$1/status" 2>/dev/null | grep -q '"service":"dawg"'; }
  HAD=0; [ -f "$BN/run-dawg.sh" ] && HAD=1
  DPORT="$(saved run-dawg.sh 's/.* --port \([0-9]*\).*/\1/p')"
  if [ -z "$DPORT" ]; then
    DPORT=8090
    if is_dawg $DPORT; then
      echo "ÐAWG is already running from a Terminal window. Stop that one and the background service takes over within a minute:"
      echo "  pkill -f 'target/release/dawg run'"
    elif (lsof -nP -iTCP:$DPORT -sTCP:LISTEN >/dev/null 2>&1); then DPORT=8091; fi
  fi
  if [ -z "$ADDRS" ]; then ADDRS=no; grep -q -- "--addresses yes" "$BN/run-dawg.sh" 2>/dev/null && ADDRS=yes; fi   # keep the choice made before
  # DogeWorld: ÐAWG keeps the world's feed from the start block in the world's starting record (its genesis).
  WFROM="$(saved run-dawg.sh 's/.* --world-from \([0-9]*\).*/\1/p')"
  if [ $WORLD = yes ]; then
    say "DogeWorld (beta)"
    curl -fsSL "$STORE/network/world/genesis.json" -o "$BN/world-genesis.json.new" \
      || { rm -f "$BN/world-genesis.json.new"; stop "The store hasn't published DogeWorld's starting record yet. Run this again once it has, or leave out --world."; }
    START="$(python3 - "$BN/world-genesis.json.new" <<'PY'
import json, sys
g = json.load(open(sys.argv[1]))
ok = g.get("p") == "dawg" and g.get("op") == "genesis" and g.get("v") == 1 and type(g.get("start_height")) is int and g["start_height"] > 0
print(g["start_height"] if ok else "")
PY
)"
    [ -n "$START" ] || { rm -f "$BN/world-genesis.json.new"; stop "The store's DogeWorld starting record isn't one this installer can use."; }
    if [ -f "$BN/world-genesis.json" ] && ! cmp -s "$BN/world-genesis.json" "$BN/world-genesis.json.new"; then
      rm -f "$BN/world-genesis.json.new"
      stop "The store's DogeWorld starting record is different from the one this node follows ($BN/world-genesis.json). A different world needs a new start: move that file and $BN/run-world.sh aside first if you really mean it."
    fi
    if [ -n "$WFROM" ] && [ "$WFROM" != "$START" ]; then rm -f "$BN/world-genesis.json.new"; stop "ÐAWG keeps a DogeWorld feed from block $WFROM, but the world starts at $START. That needs a new ÐAWG data folder."; fi
    if [ -z "$WFROM" ] && is_dawg "$DPORT"; then
      AT="$(curl -fsS -m 5 "http://127.0.0.1:$DPORT/status" | python3 -c 'import json,sys;print(json.load(sys.stdin).get("height",0))' 2>/dev/null || echo 0)"
      [ "$AT" -lt "$START" ] || { rm -f "$BN/world-genesis.json.new"; stop "ÐAWG has already read block $START, where DogeWorld starts, so it can't keep the world's feed. The store must choose a later start block."; }
    fi
    mv "$BN/world-genesis.json.new" "$BN/world-genesis.json"     # only once everything checks out
    WFROM="$START"
    echo "ÐAWG will keep DogeWorld's feed from block $START."
  fi
  [ $ADDRS = yes ] && echo "ÐAWG will also keep an address index (from block 0, in $DAWG_DATA/addresses.sqlite)."
  newfile "$BN/run-dawg.sh"
  BEFORE="$(cat "$BN/run-dawg.sh" 2>/dev/null || true)"
  cat > "$BN/run-dawg.sh" <<RUN
#!/bin/bash
# Ðnode: ÐAWG, our own Doginals indexer (on trial), on this computer only (127.0.0.1:$DPORT).
until [ -d "$DATADIR" ] && [ -d "$DAWG_DATA" ]; do sleep 30; done
$(core_wait)
exec nice -n 10 "$DAWG_HOME/dawg" run --conf "$CONF" --data "$DAWG_DATA" --port $DPORT --addresses $ADDRS${WFROM:+ --world-from $WFROM}
RUN
  chmod 700 "$BN/run-dawg.sh"
  service dawg "$BN/run-dawg.sh"
  [ "$BEFORE" = "$(cat "$BN/run-dawg.sh")" ] || CHANGED=1      # new options mean a restart too
  if [ $HAD = 1 ] && [ $CHANGED = 1 ]; then
    if [ "$OS" = "Darwin" ]; then launchctl kickstart -k "gui/$(id -u)/store.dogecoin.dnode.dawg" || true
    else systemctl --user restart dnode-dawg || true; fi
    echo "Restarted ÐAWG with the new version."
  fi
  DAWG_URL="http://127.0.0.1:$DPORT"
  if [ $KIND = dawg ]; then
    IDX_URL="$DAWG_URL"
    echo "Your node is connected, but the network won't use ÐAWG's answers until its trial is over."
    if [ -f "$BN/run-indexer.sh" ]; then echo "The other indexer (ord) is still installed; nothing about it was changed."; fi
  else
    echo "Compare the two at any time:  \"$DAWG_HOME/dawg\" compare --data \"$DAWG_DATA\" --ord $IDX_URL"
  fi
fi

WORLD_URL=""
if [ $WORLD = yes ] && [ -n "$DAWG_URL" ]; then
  say "Building the DogeWorld engine (a minute or two)"
  (cd "$DAWG_HOME/src/world" && nice "$CARGO" build --release --locked --offline -q) || stop "The DogeWorld engine didn't build. See the messages above."
  WNEW="$DAWG_HOME/src/world/target/release/dworld"; WCHANGED=0
  if ! cmp -s "$WNEW" "$DAWG_HOME/dworld"; then WCHANGED=1; cp "$WNEW" "$DAWG_HOME/dworld.new"; mv "$DAWG_HOME/dworld.new" "$DAWG_HOME/dworld"; fi
  WPORT="$(saved run-world.sh 's/.* --port \([0-9]*\).*/\1/p')"
  if [ -z "$WPORT" ]; then WPORT=8095; if (lsof -nP -iTCP:$WPORT -sTCP:LISTEN >/dev/null 2>&1); then WPORT=8096; fi; fi
  WORLD_DATA="$(dirname "$DAWG_DATA")/world"; mkdir -p "$WORLD_DATA"
  WHAD=0; [ -f "$BN/run-world.sh" ] && WHAD=1
  newfile "$BN/run-world.sh"
  WBEFORE="$(cat "$BN/run-world.sh" 2>/dev/null || true)"
  cat > "$BN/run-world.sh" <<RUN
#!/bin/bash
# Ðnode: DogeWorld (beta), the world engine following ÐAWG's feed, on this computer only (127.0.0.1:$WPORT).
until [ -d "$WORLD_DATA" ] && curl -fsS -m 5 "$DAWG_URL/status" >/dev/null 2>&1; do sleep 30; done
exec nice -n 10 "$DAWG_HOME/dworld" follow --genesis "$BN/world-genesis.json" --dawg "$DAWG_URL" --data "$WORLD_DATA" --port $WPORT
RUN
  chmod 700 "$BN/run-world.sh"
  service world "$BN/run-world.sh"
  [ "$WBEFORE" = "$(cat "$BN/run-world.sh")" ] || WCHANGED=1
  if [ $WHAD = 1 ] && [ $WCHANGED = 1 ]; then
    if [ "$OS" = "Darwin" ]; then launchctl kickstart -k "gui/$(id -u)/store.dogecoin.dnode.world" || true
    else systemctl --user restart dnode-world || true; fi
    echo "Restarted the DogeWorld engine with the new version."
  fi
  WORLD_URL="http://127.0.0.1:$WPORT"
  echo "DogeWorld follows the chain from block $WFROM. Check it:  curl -s $WORLD_URL/world/v1/status"
elif [ $WORLD = no ] && [ -f "$BN/run-world.sh" ]; then
  if [ "$OS" = "Darwin" ]; then launchctl unload -w "$HOME/Library/LaunchAgents/store.dogecoin.dnode.world.plist" 2>/dev/null || true
  else systemctl --user disable --now dnode-world 2>/dev/null || true; fi
  echo "DogeWorld stopped on this node (its data and $BN/run-world.sh are kept; --world yes starts it again)."
fi

# ---------- 4. the agent ----------
say "Installing the Ðnode agent"
curl -fsSL "$STORE/network/dnode.py" -o "$BN/dnode.py.new"
GOT="$(python3 -c 'import hashlib,sys;print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest())' "$BN/dnode.py.new")"
[ "$GOT" = "$AGENT_SHA" ] || { rm -f "$BN/dnode.py.new"; stop "The agent download didn't match its checksum. Try again later."; }
AGENT_UPDATED=0; if [ -f "$BN/dnode.py" ] && ! cmp -s "$BN/dnode.py.new" "$BN/dnode.py"; then AGENT_UPDATED=1; fi
mv "$BN/dnode.py.new" "$BN/dnode.py"; chmod 700 "$BN/dnode.py"
A="python3 $BN/dnode.py"
$A set --conf "$CONF" --datadir "$DATADIR" ${IDX_URL:+--indexer "$IDX_URL"} ${DAWG_URL:+--dawg "$DAWG_URL"} --no-indexer $([ $NODE_ONLY = 1 ] && echo yes || echo no) ${SENDTX:+--send-tx "$SENDTX"} --world "$WORLD_URL"
# Nodes paired before agent 1.2.0 used a shared token; they pair once more to get their own key.
if ! python3 -c 'import json,os,sys;sys.exit(0 if json.load(open(os.path.expanduser("~/.dnode/config.json"))).get("signed") else 1)' 2>/dev/null; then
  $A pair --store "$STORE" ${NAME:+--name "$NAME"}
else echo "Already paired."; fi
newfile "$BN/run-agent.sh"
printf '#!/bin/bash\n# Ðnode agent\nexec python3 "%s/dnode.py" run\n' "$BN" > "$BN/run-agent.sh"
service agent "$BN/run-agent.sh"
if [ "$AGENT_UPDATED" = 1 ]; then      # an agent that was already running keeps the old version until it's restarted
  if [ "$OS" = "Darwin" ]; then launchctl kickstart -k "gui/$(id -u)/store.dogecoin.dnode.agent" || true
  else systemctl --user restart dnode-agent || true; fi
  echo "Restarted the agent with the new version."
fi

# ---------- 5. ÐMedia (optional, trusted Ðnodes only) ----------
if [ "$MEDIA" = yes ]; then
  say "ÐMedia: carrying live calls"
  BREW="$(command -v brew || true)"; [ -z "$BREW" ] && for b in /opt/homebrew/bin/brew /usr/local/bin/brew; do [ -x "$b" ] && BREW="$b"; done
  need() {  # need PROGRAM BREW-PACKAGE WHY
    command -v "$1" >/dev/null && return 0
    if [ "$OS" = "Darwin" ] && [ -n "$BREW" ]; then echo "Installing $2 with Homebrew ($3)"; "$BREW" install "$2" && { "$BREW" link --overwrite "$2" 2>/dev/null || true; } && export PATH="$("$BREW" --prefix)/bin:$("$BREW" --prefix "$2")/bin:$PATH" && command -v "$1" >/dev/null && return 0; fi
    return 1
  }
  MEDIA_READY=1
  if ! need node node@22 "ÐMedia runs on it" || ! node -e 'process.exit(+process.versions.node.split(".")[0] < 20)'; then
    echo "ÐMedia needs Node.js 20 or newer: https://nodejs.org (or install Homebrew, https://brew.sh, and run this again)."; MEDIA_READY=0
  fi
  if [ -n "$MEDIA_DOMAIN" ] && ! need caddy caddy "the coordinator's HTTPS certificate"; then
    echo "A coordinator needs Caddy: https://caddyserver.com/docs/install"; MEDIA_READY=0
  fi
  need ffmpeg ffmpeg "broadcasting rooms to OBS and HLS; calls work without it" || echo "Optional: install ffmpeg later so rooms here can be broadcast."
  if [ $MEDIA_READY = 1 ] && [ $MEDIA_OK = 0 ]; then
    $A media --setup ${MEDIA_DOMAIN:+--domain "$MEDIA_DOMAIN"} 2>&1 | sed '$d' || true       # shows the notice; sets nothing up
    if [ -r /dev/tty ] && { printf 'Type yes to turn ÐMedia on: '; read -r ANSWER </dev/tty; } && [ "$ANSWER" = yes ]; then MEDIA_OK=1
    else echo "ÐMedia was not turned on. Run this again with --accept-media-notice once you've read the above."; fi
  fi
  if [ $MEDIA_READY = 1 ] && [ $MEDIA_OK = 1 ]; then
    # The agent reads the new setting within seconds. A node that isn't trusted yet is told so; nothing else changes.
    PATH="$PATH" $A media --setup ${MEDIA_DOMAIN:+--domain "$MEDIA_DOMAIN"} --accept-risks || echo "ÐMedia wasn't set up (see above). The rest of your Ðnode is fine."
  fi
elif [ "$MEDIA" = no ] && python3 -c 'import json,os,sys;sys.exit(0 if json.load(open(os.path.expanduser("~/.dnode/config.json"))).get("media") else 1)' 2>/dev/null; then
  $A share --media no >/dev/null && $A media --off
fi

say "Done"
cat <<MSG
Your node is part of Ðnode: $STORE/network/
  Status:    python3 ~/.dnode/dnode.py status
  Logs:      ~/.dnode/logs/
  Update:    python3 ~/.dnode/dnode.py update   (checks that the store and GitHub have the same program)
The first sync of the Dogecoin chain takes from a day to a few weeks, depending on the computer.
Keep this computer awake and plugged in.
MSG
if [ $NODE_ONLY = 1 ]; then echo "You can add our Doginals indexer (on trial) later: run this again with --indexer dawg"
elif [ $NOW = 0 ]; then echo "The indexer starts by itself when that's finished."; fi
