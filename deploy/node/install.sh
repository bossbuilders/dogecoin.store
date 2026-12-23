#!/usr/bin/env bash
# Ðnode installer (macOS and Linux). Connects your Dogecoin node to the Dogecoin.Store ecosystem.
#
#   curl -fsSL __STORE__/network/install.sh | bash
#   curl -fsSL __STORE__/network/install.sh | bash -s -- --data /Volumes/DogecoinSSD/dnode
#
# Options:
#   --data DIR     Where to keep NEW node and indexer data (an external SSD is ideal). Default: Dogecoin's usual folder.
#   --conf FILE    Your existing dogecoin.conf (default: the usual place, or DIR/dogecoin/dogecoin.conf with --data).
#   --node-only    Connect just the node, without the Doginals indexer.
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
DATA=""; CONF=""; NODE_ONLY=0; NAME=""; YES=0
while [ $# -gt 0 ]; do case "$1" in
  --data) DATA="$2"; shift 2;; --conf) CONF="$2"; shift 2;; --node-only) NODE_ONLY=1; shift;;
  --name) NAME="$2"; shift 2;; --yes) YES=1; shift;; *) echo "Unknown option: $1"; exit 1;; esac; done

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
elif [ "$OS" = "Darwin" ] && [ -x "/Applications/Dogecoin-Qt.app/Contents/MacOS/Dogecoin-Qt" ]; then NODE_BIN="/Applications/Dogecoin-Qt.app/Contents/MacOS/Dogecoin-Qt"; QT=1
fi
[ -n "$NODE_BIN" ] || stop "Dogecoin Core isn't installed. Get it from https://github.com/dogecoin/dogecoin/releases (official), then run this again."
echo "Found: $NODE_BIN"
RUNNING=0; { pgrep -x dogecoind >/dev/null || pgrep -f "Dogecoin-Qt" >/dev/null; } && RUNNING=1
[ $RUNNING = 1 ] && echo "A Dogecoin node is already running."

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
  MISSING=()
  [ "$(val server)" = "1" ] || MISSING+=("server=1")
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
IDX_URL=""
if [ $NODE_ONLY = 0 ]; then
  say "Building the Doginals indexer (first time: 20-60 minutes)"
  IDX_HOME="${DATA:-$BN}/ord"; mkdir -p "$IDX_HOME"
  if [ "$OS" = "Darwin" ]; then xcode-select -p >/dev/null 2>&1 || stop "Apple's command line tools are needed: run 'xcode-select --install', then this again."
  else command -v cc >/dev/null && command -v pkg-config >/dev/null && pkg-config --exists openssl || stop "Build tools are needed: sudo apt-get install -y build-essential pkg-config libssl-dev git   (then run this again)"; fi
  command -v git >/dev/null || stop "git is needed."
  if [ ! -x "$HOME/.cargo/bin/cargo" ] && ! command -v cargo >/dev/null; then
    echo "Installing Rust for your user (rustup, official)…"
    curl -fsSL https://sh.rustup.rs | sh -s -- -y --profile minimal --no-modify-path
  fi
  CARGO="$(command -v cargo || echo "$HOME/.cargo/bin/cargo")"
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
  PORT=8080
  if (lsof -nP -iTCP:$PORT -sTCP:LISTEN >/dev/null 2>&1); then PORT=8089; fi
  newfile "$BN/run-indexer.sh"
  cat > "$BN/run-indexer.sh" <<RUN
#!/bin/bash
# Ðnode: the Doginals indexer, on this computer only (127.0.0.1:$PORT).
until [ -d "$DATADIR" ] && [ -d "$IDX_HOME" ]; do sleep 30; done
U=\$(grep -E '^[[:space:]]*rpcuser[[:space:]]*=' "$CONF" | tail -n1 | cut -d= -f2- | tr -d ' \r')
P=\$(grep -E '^[[:space:]]*rpcpassword[[:space:]]*=' "$CONF" | tail -n1 | cut -d= -f2- | tr -d ' \r')
export RUST_LOG=warn SUBSIDIES_PATH="$SUBS" STARTING_SATS_PATH="$SATS"
exec nice -n 10 "$ORD" --rpc-url="http://\$U:\$P@127.0.0.1:$RPCPORT" --data-dir="$IDX_HOME/data" \\
  --first-inscription-height=4609723 --index-transactions server --http --address=127.0.0.1 --http-port=$PORT
RUN
  chmod 700 "$BN/run-indexer.sh"
  service indexer "$BN/run-indexer.sh"
  IDX_URL="http://127.0.0.1:$PORT"
fi

# ---------- 4. the agent ----------
say "Installing the Ðnode agent"
curl -fsSL "$STORE/network/dnode.py" -o "$BN/dnode.py.new"
GOT="$(python3 -c 'import hashlib,sys;print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest())' "$BN/dnode.py.new")"
[ "$GOT" = "$AGENT_SHA" ] || { rm -f "$BN/dnode.py.new"; stop "The agent download didn't match its checksum. Try again later."; }
AGENT_UPDATED=0; if [ -f "$BN/dnode.py" ] && ! cmp -s "$BN/dnode.py.new" "$BN/dnode.py"; then AGENT_UPDATED=1; fi
mv "$BN/dnode.py.new" "$BN/dnode.py"; chmod 700 "$BN/dnode.py"
A="python3 $BN/dnode.py"
$A set --conf "$CONF" --datadir "$DATADIR" ${IDX_URL:+--indexer "$IDX_URL"} --no-indexer $([ $NODE_ONLY = 1 ] && echo yes || echo no)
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

say "Done"
cat <<MSG
Your node is part of Ðnode: $STORE/network/
  Status:    python3 ~/.dnode/dnode.py status
  Logs:      ~/.dnode/logs/
The first sync of the Dogecoin chain takes a day or more; the indexer then catches up (can take much longer on
older computers). The network starts using your indexer once it has caught up.
Keep this computer awake and plugged in.
MSG
