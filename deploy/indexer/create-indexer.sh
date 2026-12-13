#!/usr/bin/env bash
# Run in Google Cloud Shell:  bash create-indexer.sh <PROJECT_ID> [ZONE]
# Creates the Dogecoin.Store indexer server: our own Dogecoin Core node + Doginals indexer.
# Private: no public web port. Only the Dogecoin.Store VM can query it, over Google's internal network.
set -euo pipefail
PROJECT="${1:?usage: bash create-indexer.sh <PROJECT_ID> [ZONE]}"
ZONE="${2:-us-east1-b}"
STORE_VM="${STORE_VM:-dogecoin-store-staging}"          # the VM that runs dogecoin.store
NAME=dogecoin-indexer
BRANCH="${DSTORE_SETUP_BRANCH:-gce-staging}"
SETUP_URL="https://raw.githubusercontent.com/bossbuilders/dogecoin.store/${BRANCH}/deploy/indexer/vm-setup.sh"

gcloud config set project "$PROJECT" >/dev/null
STORE_IP=$(gcloud compute instances describe "$STORE_VM" --zone "$ZONE" --format='value(networkInterfaces[0].networkIP)')
echo "Dogecoin.Store VM internal IP: $STORE_IP"

if ! gcloud compute instances describe "$NAME" --zone "$ZONE" >/dev/null 2>&1; then
  gcloud compute instances create "$NAME" --zone "$ZONE" \
    --machine-type e2-standard-4 \
    --image-family ubuntu-2404-lts-amd64 --image-project ubuntu-os-cloud \
    --boot-disk-size 500GB --boot-disk-type pd-balanced \
    --metadata "indexer-allow=${STORE_IP},startup-script=#!/bin/bash
curl -fsSL ${SETUP_URL} -o /root/indexer-setup.sh && bash /root/indexer-setup.sh"
fi
IDX_IP=$(gcloud compute instances describe "$NAME" --zone "$ZONE" --format='value(networkInterfaces[0].networkIP)')

# Internal traffic from the store VM to the indexer on port 80 (the default network usually allows this already).
if ! gcloud compute firewall-rules describe dogecoin-indexer-internal >/dev/null 2>&1; then
  gcloud compute firewall-rules create dogecoin-indexer-internal --allow tcp:80 --source-ranges "${STORE_IP}/32" \
    --description "Dogecoin.Store VM -> indexer" || true
fi

# Tell the store where its indexer is (takes effect at the store's next Stop/Start).
gcloud compute instances add-metadata "$STORE_VM" --zone "$ZONE" --metadata "doginals-indexer-url=http://${IDX_IP}"

cat <<MSG

Done. Indexer server: $NAME ($ZONE), internal IP $IDX_IP

It now downloads and checks the whole Dogecoin blockchain (typically 1-3 days), then builds the Doginals index.
Progress: Compute Engine -> $NAME -> Logs -> Serial port 1, or /var/log/doge-indexer-setup.log.
The store keeps using its safe mode until the index is ready.
MSG
