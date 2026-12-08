#!/usr/bin/env bash
# Fetch the pinned three.js build into store/static/dogeworld/vendor/ (served from our own origin,
# so the strict CSP stays 'self'-only). npm verifies the package integrity from the registry.
# Run once per deploy (or after changing THREE_VERSION). Needs npm and network access.
set -euo pipefail
THREE_VERSION="${THREE_VERSION:-0.168.0}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DEST="$ROOT/store/static/dogeworld/vendor"
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
cd "$TMP"
npm pack "three@${THREE_VERSION}" --silent >/dev/null
tar -xzf three-*.tgz
mkdir -p "$DEST"
cp package/build/three.module.min.js "$DEST/"
# Newer three.js releases split the core into a second file; copy it when present.
[ -f package/build/three.core.min.js ] && cp package/build/three.core.min.js "$DEST/"
cp package/LICENSE "$DEST/three.LICENSE.txt"
echo "$THREE_VERSION" > "$DEST/three.VERSION"
sha256sum "$DEST"/three*.min.js
echo "three.js ${THREE_VERSION} installed in ${DEST}"
