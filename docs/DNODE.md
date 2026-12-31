# Ðnode

Services built on it (assets, jobs, AI, business accounts): see [DNODE_SERVICES.md](DNODE_SERVICES.md).

People connect their own Dogecoin node, and optionally a Doginals indexer, to the ecosystem. Nodes back up the
store's Doginals lookups. Running a node is voluntary and isn't paid. Don't promise rewards or DOGE for it anywhere people can
see (owner's decision, 2026-12-30).

## For node owners
```
curl -fsSL https://dogecoin.store/network/install.sh | bash                              # just the node
curl -fsSL https://dogecoin.store/network/install.sh | bash -s -- --data /Volumes/MySSD/dnode
curl -fsSL https://dogecoin.store/network/install.sh | bash -s -- --indexer dawg         # and ÐAWG, our indexer, on trial
curl -fsSL https://dogecoin.store/network/install.sh | bash -s -- --indexer both         # ord-dogecoin, with ÐAWG beside it
```
The installer (macOS and Linux) needs Dogecoin Core already installed. It:
1. checks `dogecoin.conf`. An existing one is never changed unless you pass `--yes`, which backs it up first and
   only adds missing lines (`server=1`, `txindex=1`, rpc user/password). With `--data` and no conf, it makes a new
   one: no wallet, RPC on 127.0.0.1 only, uploads capped at 5 GB/day.
2. starts the node in the background if it isn't running (launchd on macOS, `systemctl --user` on Linux), waiting
   for an external drive to mount first.
3. with `--indexer`, builds that indexer (a fixed commit with locked dependencies) and runs it in the background on 127.0.0.1. It
   waits until Dogecoin Core has read the whole chain (`dnode.py core-ready`); `--now` skips the wait.
4. installs the agent (checksum-pinned), shows a link and a code, and waits while you approve with ÐWallet
   (or any wallet that signs messages). That address is the node's owner.
Existing services and files are left as they are; re-running is safe. Run again without options, it keeps the same
`dogecoin.conf`, indexer choice, data folders and ports.

**A Core with its own wallet:** Dogecoin Core has no read-only login, so whoever has `dogecoin.conf` can use its wallet too. The
installer therefore stops at a Core whose wallet is on. `--no-wallet --yes` turns it off (nothing is deleted); `--keep-wallet`
goes on anyway. Nodes already connected are only told. The agent itself refuses every question to Core that isn't on its short
list of read-only ones (`READ_ONLY`).

## Updating
`python3 ~/.dnode/dnode.py update` installs a new agent only when the store and the newest GitHub release have exactly the same
one, never an older one, and keeps the old as `dnode.py.old`. Someone would have to break into both to slip a false one through.
Agents before 1.5.0 don't have this command: run the installer once more. The first install still trusts the store. A signature
made with a key kept offline would be stronger; it needs the owner to make and keep that key.

## ÐAWG in the installer (on trial)
`--indexer` takes `none` (default the first time), `dawg`, `ord` or `both`. A computer that already had an indexer keeps it. ÐAWG is one fixed commit of this repo (`DAWG_REF`), built on the computer,
and runs as its own background service (`dnode-dawg`, port 8090), so it starts again after a restart.
- **both:** ord answers the network, ÐAWG runs beside it. `dnode.py status` shows both. This is the way to compare them.
- **dawg:** the node connects, but nothing asks it about Doginals, even if it's trusted, until **Ðnode: use answers from ÐAWG
  indexers** (`network_dawg_ok`, off) is switched on. Keep it off until `dawg compare` agrees over the whole chain, places included.
- `--dawg-data DIR` uses data ÐAWG already has, e.g. a trial started by hand. Stop that one first: `pkill -f 'target/release/dawg run'`.
- The node says which program it runs, so this protects against our mistakes, not against someone lying about it. Agents older
  than 1.3.0 don't say: don't point one at ÐAWG.
- 0.5.0 also keeps .doge and .dogecoin names, but only in a data folder it began itself. With older data everything else works.
- `DAWG_REF` is on branch `dawg-names`. Keep that branch, or the installer can't fetch it.
- Linux also needs `libsqlite3-dev`. If this repo becomes private, the installer can't fetch ÐAWG any more.

When ÐAWG becomes the default, keep ord-dogecoin on a node or two. Two different programs agreeing says more than two copies of one.

## Wallet balances and sending through nodes (off by default)

ÐAWG 0.6 can keep an **address index**: every address's unspent coins and history, read from block 0 into its own
file (`addresses.sqlite`), plus Dogecoin Core's waiting transactions. Wallets can then ask your own nodes for
balances instead of BlockCypher.

On a node (ÐAWG must be the indexer):

    curl -fsSL https://dogecoin.store/network/install.sh | bash -s -- --indexer dawg --addresses yes [--send-tx yes]

- `--addresses yes` starts the address index. Catching up takes a day or more and tens of GB. Progress:
  `curl -s http://127.0.0.1:8090/api/v1/address-index` (`height` against `core_height`).
- `--send-tx yes` lets wallets send their **signed** transactions through this node's Dogecoin Core (agent 1.6.0,
  `dnode.py set --send-tx yes|no`). It can't spend anything: the transactions are already signed, and the node has no
  wallet. Off by default.

In the store (Admin → Settings):

| Setting | What it does |
| --- | --- |
| Ðnode: wallets read balances and send through nodes | Off: BlockCypher only. On: BlockCypher first, nodes when it can't answer |
| Ðnode: ask nodes before BlockCypher | With the first on: nodes first, BlockCypher when they can't answer. One question in ten is also put to BlockCypher, and if the settled coins differ BlockCypher's answer is used and Admin → Ðnode says so |

Rules: a trusted node answers alone; otherwise community nodes must agree. A node answers only when its address index
is at Core's newest block (or one behind) and it read Core's waiting transactions in the last 30 seconds; an incomplete
list is never used to pay. A transaction Core refuses (already spent, too low a fee) is reported as refused, not tried
elsewhere. OG Wallet has the same two options in BossOS (Admin → ÐHost → Ðnode wallet data), with the BossOS server's own
node in BlockCypher's place: it asks `/network/api/v1/wallet/utxos?from=nodes` (nodes alone), checks one answer in ten
with `?from=blockcypher`, and sends through `POST /network/api/v1/wallet/pushtx` (nodes alone). These answer only
while the store's first setting is on. BossOS `WALLET_DATA_HUB` sets the relay address, `off` to never ask it.

## DogeWorld on the chain (beta, off until the admin publishes it)

The world runs from Dogecoin itself: ÐAWG keeps the world's feed from its start block (`--world-from`), the world engine
(`dworld follow`, `world/`) runs it, and the agent answers the store's questions about it (`/world/v1/...`).

1. **Admin → DogeWorld on chain**: the issuer (a ÐWallet kept offline for this), the fee address, the start block (at
   least 30 blocks ahead) and the fees. Save, check, publish. Published means fixed: every node's state depends on it.
2. **On a node** (ÐAWG must be the indexer), before the start block:

       curl -fsSL https://dogecoin.store/network/install.sh | bash -s -- --indexer dawg --world yes

   It downloads the starting record, refuses if ÐAWG has already read the start block, builds the engine from the same
   pinned source as ÐAWG and runs it as the `world` service on 127.0.0.1:8095. Check: `curl -s http://127.0.0.1:8095/world/v1/status`.
   `--world no` stops it (data kept). A changed starting record is refused rather than replaced.
3. **ÐWallet → DogeWorld**: players become citizens and register enterprises; each action is signed by the wallet's key
   and inscribed with its world fee paid to the fee address in the same transaction. The issuer's own wallet also shows
   the issuer's tools (collection list, charters, places). The store sends world actions without its inscription price
   only when they are the wallet's own signed actions (or the issuer's signed records), and refuses any other payment to
   the world's fee address.

During the beta one trusted node answers alone; anyone can recheck every day from the chain (`dworld <genesis> <blocks>`,
`world/tests/reference.py`). DOGExecutive cards count only if inscribed after the start block.

## How it works
- **Agent** (`deploy/node/dnode.py`, standard library only): long-polls the hub over HTTPS (outgoing only, no
  open ports) and answers only `/output/…`, `/inscription/…`, `/content/…` and `/blockcount` from the local indexer.
  It asks for nothing else and never touches keys. Hubs must be https; one on the same computer only counts in tests.
- **Hub** (`deploy/network/hub.mjs`, service `dnode-hub`, 127.0.0.1:5082, nginx `/network/hub/`): checks node
  tokens, relays the store's questions, and reports who's connected every 15 seconds.
- **Store** (`store/network.py`): pairing, tokens, trust and rewards. After the configured `DOGINALS_INDEXER_URL`s,
  ÐWallet's Doginal lookups go to the network:
  - a **trusted** node (Admin → Ðnode → Trust; e.g. the owner's Mac) is believed on its own;
  - otherwise `network_quorum` (default 2) community indexers must give the same answer, and the majority must agree;
  - nodes failing spot checks against a trusted node are left out;
  - an indexer more than `network_max_index_lag` blocks (default 6) behind the chain tip isn't asked, trusted or not;
  - if none of that works the answer is "unknown", and ÐWallet stays in safe mode.
- **Chain tip:** read every 5 minutes from our own node (`DOGE_RPC_URL`) or the explorer, never from the nodes being
  judged. Reported heights more than 30 blocks above it are dropped. If it's older than 30 minutes it counts as unknown:
  nobody earns points, and only trusted indexers are asked (checked against their own node's height).
- **Coins an indexer hasn't reached:** ord-dogecoin answers `inscriptions: [], spent: true` for them. The store treats
  that as "don't know", so ÐWallet stays in safe mode for that coin instead of spending a possible Doginal.
- **Rewards:** points = seconds online at the chain tip, ×2 with an up-to-date indexer, none while failing checks.
  A node can still copy the public tip and look honest, so points are not proof of work. Payouts stay off
  (`network_payouts_enabled`) until rewards are based on work the store can verify.

## Upgrading from agent 1.0.0
Run the installer again on each node; it replaces and restarts the agent, and asks you to approve the node's new key. This is needed: 1.0.0 asks the indexer for
`/blockcount`, which current ord-dogecoin calls `/block-count`, so its indexer is never counted. Until then an old node stays
connected, but its indexer isn't used.

## Rollback
Set the VM's `release` metadata to the previous tag, then Stop and Start. Migration 0024 only adds the `network_state`
table, which older versions ignore. See DNODE_SERVICES.md for agents with their own key.

## Owner setup
1. Release with this code. The VM setup creates `NETWORK_HUB_SECRET`, starts `dnode-hub` and adds the nginx location.
2. Admin → Payments and settings → **Ðnode open**.
3. On your Mac: run the installer, approve it, then Admin → Ðnode → **Trust** it.
