# Ðnode (phase 1)

People connect their own Dogecoin node, and optionally a Doginals indexer, to the ecosystem. Nodes back up the
store's Doginals lookups, and owners earn points paid in DOGE.

## For node owners
```
curl -fsSL https://dogecoin.store/network/install.sh | bash                              # node + indexer
curl -fsSL https://dogecoin.store/network/install.sh | bash -s -- --data /Volumes/MySSD/dnode
curl -fsSL https://dogecoin.store/network/install.sh | bash -s -- --node-only
```
The installer (macOS and Linux) needs Dogecoin Core already installed. It:
1. checks `dogecoin.conf`. An existing one is never changed unless you pass `--yes`, which backs it up first and
   only adds missing lines (`server=1`, `txindex=1`, rpc user/password). With `--data` and no conf, it makes a new
   one: no wallet, RPC on 127.0.0.1 only, uploads capped at 5 GB/day.
2. starts the node in the background if it isn't running (launchd on macOS, `systemctl --user` on Linux), waiting
   for an external drive to mount first.
3. builds the Doginals indexer (ord-dogecoin) on 127.0.0.1 and runs it in the background.
4. installs the agent (checksum-pinned), shows a link and a code, and waits while you approve with ÐWallet
   (or any wallet that signs messages). That address is the node's owner and receives rewards.
Existing services and files are left as they are; re-running is safe.

More options:
- `--node PATH`: Dogecoin Core in an unusual place (e.g. `~/Desktop/Dogecoin-Qt.app`). A running node is found automatically.
- `--conf FILE`: reuse an existing data folder (its blockchain is kept). If that folder has no `dogecoin.conf`, a new one is made;
  turning on `txindex` for an existing chain restarts the node once with `-reindex` (rebuilds from the blocks on disk, no download).
- `--tokens`: the indexer also tracks DRC-20 and Dunes. Decide before the first build; adding it later means indexing from the start.
- A running node is never reconfigured: the installer stops with "quit it first" and changes nothing.
- On macOS the services run in the logged-in user's session (needed for Dogecoin-Qt), also when installed over SSH.
- From GitHub before a store release: `curl -fsSL https://raw.githubusercontent.com/bossbuilders/dogecoin.store/<commit>/deploy/node/install.sh | DNODE_REF=<commit> bash -s -- …`

## How it works
- **Agent** (`deploy/node/dnode.py`, standard library only): long-polls the hub over HTTPS (outgoing only, no
  open ports) and answers only `/output/…`, `/inscription/…`, `/content/…` and `/blockcount` from the local indexer.
  It can't reach anything else and never touches keys.
- **Hub** (`deploy/network/hub.mjs`, service `dnode-hub`, 127.0.0.1:5082, nginx `/network/hub/`): checks node
  tokens, relays the store's questions, and reports who's connected every 15 seconds.
- **Store** (`store/network.py`): pairing, tokens, trust and rewards. After the configured `DOGINALS_INDEXER_URL`s,
  ÐWallet's Doginal lookups go to the network:
  - a **trusted** node (Admin → Ðnode → Trust; e.g. the owner's Mac) is believed on its own;
  - otherwise `network_quorum` (default 2) community indexers must give the same answer, and the majority must agree;
  - nodes failing spot checks against a trusted node are left out;
  - if none of that works the answer is "unknown", and ÐWallet stays in safe mode.
- **Rewards:** points = seconds online, ×2 with a working indexer, none while failing checks. Admin → Ðnode
  splits a DOGE pool over unpaid points; pay from your wallet and record each payout.

## Owner setup
1. Release with this code. The VM setup creates `NETWORK_HUB_SECRET`, starts `dnode-hub` and adds the nginx location.
2. Admin → Payments and settings → **Ðnode open**.
3. On your Mac: run the installer, approve it, then Admin → Ðnode → **Trust** it.
