#!/bin/bash
# Mac fallback: runs the store on 127.0.0.1:5080 and checks payments every minute.
# Expose publicly with a tunnel you control (e.g. Cloudflare Tunnel) and point DNS at it only during failover.
set -euo pipefail
cd "$(dirname "$0")/../.."
set -a; source "$HOME/Library/Application Support/DogecoinStore/store.env"; set +a
source .venv/bin/activate
( while true; do flask --app store.app check-payments || true; sleep 60; done ) &
exec gunicorn -w 2 -b 127.0.0.1:5080 'store.app:create_app()'
