#!/usr/bin/env bash
# Run in Google Cloud Shell:  bash create-staging.sh <PROJECT_ID> [REGION]
# Creates the Dogecoin.Store STAGING server only. It does not touch dogecoin.store,
# bossbuilders.ca or BossOS. Free-tier shaped: e2-micro, 30 GB standard disk, US region.
set -euo pipefail
PROJECT="${1:?usage: bash create-staging.sh <PROJECT_ID> [REGION]}"
REGION="${2:-us-east1}"
ZONE="${REGION}-b"
NAME=dogecoin-store-staging
BRANCH="${DSTORE_SETUP_BRANCH:-main}"

# What the server runs at every start. With `release` set in its metadata (production), the setup script comes from
# that approved release, never from a branch. Without it (staging), it comes from the branch staging follows.
STARTUP="$(mktemp)"
trap 'rm -f "$STARTUP"' EXIT
cat > "$STARTUP" <<'BOOT'
#!/bin/bash
set -euo pipefail
md() { curl -fsS -H 'Metadata-Flavor: Google' "http://metadata.google.internal/computeMetadata/v1/instance/attributes/$1" 2>/dev/null || true; }
RELEASE="$(md release)"; BRANCH="$(md setup-branch)"
if [ -n "$RELEASE" ]; then REF="refs/tags/$RELEASE"
elif [ "$(md store-env)" = "production" ]; then echo "production needs an approved release in metadata 'release'; not running setup" >&2; exit 1
else REF="refs/heads/${BRANCH:-main}"; fi
curl -fsSL "https://raw.githubusercontent.com/bossbuilders/dogecoin.store/$REF/deploy/gce/vm-setup.sh" -o /root/vm-setup.sh
bash /root/vm-setup.sh
BOOT

gcloud config set project "$PROJECT" >/dev/null
echo "Enabling Compute Engine (can take a minute)..."
gcloud services enable compute.googleapis.com

if ! gcloud compute addresses describe "$NAME-ip" --region "$REGION" >/dev/null 2>&1; then
  gcloud compute addresses create "$NAME-ip" --region "$REGION"
fi
IP=$(gcloud compute addresses describe "$NAME-ip" --region "$REGION" --format='value(address)')

if ! gcloud compute firewall-rules describe dogecoin-store-web >/dev/null 2>&1; then
  gcloud compute firewall-rules create dogecoin-store-web \
    --allow tcp:80,tcp:443 --target-tags dogecoin-store --description "Dogecoin.Store web"
fi

if ! gcloud compute instances describe "$NAME" --zone "$ZONE" >/dev/null 2>&1; then
  gcloud compute instances create "$NAME" --zone "$ZONE" \
    --machine-type e2-micro \
    --image-family ubuntu-2404-lts-amd64 --image-project ubuntu-os-cloud \
    --boot-disk-size 30GB --boot-disk-type pd-standard \
    --address "$IP" --tags dogecoin-store \
    --metadata "store-host=staging.dogecoin.store,setup-branch=${BRANCH}" \
    --metadata-from-file "startup-script=${STARTUP}"
fi

cat <<MSG

Done. Staging server: $NAME ($ZONE), IP $IP

Next, in GoDaddy DNS for dogecoin.store, ADD one record (change nothing else):
  Type A   Name staging   Value $IP   TTL 600

The server installs itself (about 10 minutes) and turns on HTTPS as soon as
staging.dogecoin.store points at $IP. Then open https://staging.dogecoin.store
MSG
