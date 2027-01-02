# Ðnode services: assets, jobs, AI and business accounts

Everything here is **off until you open it** (Admin → Payments and settings). Format of signed node messages:
`store/dnode_auth.py`. The tests named below are the proof for each claim.

| Part | Code | Tests |
|---|---|---|
| Node keys, signed messages, sharing, hubs | `store/dnode_auth.py`, `store/network.py`, `deploy/network/hub.mjs`, `deploy/node/dnode.py` | `test_dnode_identity.py`, `network_hub.test.mjs` |
| Blocks, manifests, rebuild | `store/onchain.py`, `store/assets.py`, `store/static/wallet/asset.js` | `test_dnode_assets.py`, `dnode_asset.test.mjs`, `dnode_lite.test.mjs` |
| Jobs | `store/compute.py`, sandbox in `dnode.py` | `test_dnode_compute.py`, `test_dnode_sandbox.py` (needs Docker) |
| AI | `store/aimodels.py` | `test_dnode_compute.py` |
| Accounts and money | `store/cloud.py` | `test_dnode_compute.py` |
| ÐMedia media role | `store/network.py` (`media_nodes`), `MediaRole` in `dnode.py` | `test_dnode_identity.py` |
| ÐSocial relay role | `dsocial/relay/`, `RelayRole` in `dnode.py` | `dsocial_relay.test.mjs`, `test_dnode_identity.py` |

## Node owners
```
python3 ~/.dnode/dnode.py share --cpu 2 --ram 4 --hours 22-7 --jobs all    # nothing is shared by default
python3 ~/.dnode/dnode.py pause | resume | withdraw | status
python3 ~/.dnode/dnode.py rebuild <asset id> --out file                    # uses only your own Dogecoin node
```
- The node's key (`~/.dnode/node.key`) is made on the computer and never leaves it. It isn't a wallet key.
- Nodes paired before 1.2.0 pair once more to get a key. Trust the new entry in Admin → Ðnode and remove the old one.
- Jobs need Docker. They run without network, files, privileges or root, with limits on time, memory, processes and output.

## ÐMedia media role
A trusted node can carry ÐMedia live calls (code: the private `bossbuilders/dmedia` repo). It's off by default and unpaid.
```
python3 ~/.dnode/dnode.py media --dmedia ~/dmedia --anchor wss://<anchor>/v1/node --anchor-key <key> --public-ip <ip>     # says what it means
#   the same line again with --accept-risks sets it up
python3 ~/.dnode/dnode.py share --media yes      # the agent then starts and watches the ÐMedia node
```
- The ÐMedia node signs in to the anchor with this Ðnode's own `node.key`, read where it is. No new key or pairing.
- Calls need open ports (UDP and TCP `port-base`… on the router). It's the only Ðnode feature that does.
- `/network/api/v1/media-nodes` lists **trusted**, active, unpaused nodes with the role on, signed with the directory
  key (`Dnode-Media-v1\n` + text). The anchor reads it every minute (`DMEDIA_NODES_URL`, `DMEDIA_NODES_DIRECTORY_KEY`).
- Private (end-to-end encrypted) rooms go only to nodes in `NETWORK_MEDIA_PRIVATE_NODES`. Keep that to the owner's own
  Mac until the encryption has been proven in real use.
- Setting up first says what it means for the owner's computer and internet address, and nothing runs until they accept
  it (`--accept-risks`). Calls connect straight to the computer: anyone admitted to a room it holds (in a public
  room, anyone) can find the address with browser tools. Roles set up with an agent before 1.8.0 must be set up again.

### Coordinators (takeover)
```
python3 ~/.dnode/dnode.py media --dmedia ~/dmedia --public-url wss://<name>/v1/signal --public-ip <ip> --accept-risks
```
- With `--public-url` the node is a **coordinator**: it holds rooms itself and takes over for coordinators that go down
  (ÐMedia `DMEDIA_MODE=anchor`, `DMEDIA_MESH=1`, signing in with `node.key`). The owner puts an HTTPS proxy for that name
  in front of `127.0.0.1:7880` (`--port`) and forwards TCP 443 as well as the media ports.
- The address goes to the store in the offer (`media_url`, `wss://` only, kept only while media is on). It is **never**
  in a public list. `POST /network/api/v1/media-nodes/members` returns it, with the apps' public keys
  (`NETWORK_MEDIA_APPS` = `id:hexkey,…`), only for a request signed by a trusted node (Dnode-Signed-v1) or by a
  registered app (`X-Dmedia-App`, `-Ts`, `-Nonce`, `-Sig` over `Dmedia-App-v1\naudience\napp\npath\nts\nnonce\nsha256(body)`).
  It is signed with `Dnode-Media-Members-v1\n` + text, so the public list can't stand in for it.
- Coordinators keep the last good list on disk (`~/.dnode/media-nodes.json`), so a takeover works while the store is offline.
- HTTPS certificates are in public logs: use a host name that doesn't point back to the owner, on a wildcard certificate.

## ÐSocial relay role
A node can run an ÐSocial relay (`dsocial/relay/README.md`). It's off by default, unpaid, and needs Node.js 22.13 or newer.
```
python3 ~/.dnode/dnode.py relay --code ~/dogecoin.store --peer wss://<relay>/dsocial     # a home node. Says what it means
#   the same line again with --accept-risks sets it up. Add --url wss://<your domain>/dsocial for a public relay
python3 ~/.dnode/dnode.py share --relay yes --storage 20 --bandwidth 50                   # then the agent starts and watches it
```
- The relay makes its own key in `~/.dnode/relay`. It doesn't get `node.key`, and never asks for a wallet key.
- It keeps its copy in that folder, at most `--storage` GB (5 if not set), and sends at most `--bandwidth` GB a day (20).

## More hubs
On another server run `deploy/network/hub.mjs` behind HTTPS with `NETWORK_HUB_ID=hub2`, `NETWORK_HUB_REMOTE=1`,
`NETWORK_STORE_URL=https://dogecoin.store` and its own `NETWORK_HUB_SECRET` (16+ characters). On the store VM add metadata
`network-extra-hubs` = `https://that-server/network/hub|its-secret`. Ids follow the list's order: hub2, hub3, …
Nodes learn about it from the signed directory and switch by themselves. The store itself is still one server.

## Multi-part assets
- A manifest (JSON inscription) lists each part's inscription id, size and SHA-256, their Merkle root, and the whole file's
  size and SHA-256. Parts are inscribed first, the manifest last.
- **Published** means: rebuilt from raw transactions, every hash right, and every part plus the manifest in a real block with
  `dnode_asset_confirmations` confirmations. Block hashes come from our node or the explorer, never from the node that answered.
- Private files: AES-256-GCM on the device. The file's key is locked by a random recovery code (not a chosen password) and,
  optionally, other people's P-256 keys. Lost code = lost file. Someone who already opened a file keeps their copy.

## Jobs
Runner = container image named by digest + command + limits + price. Customers send input, never code.
A node must solve a test job before real work, gets surprise tests later, and is taken off a runner for a wrong one.
A job is done when `agree` nodes with different owner addresses return the same bytes (or a trusted node answers).

**Limits you should know**
- Programs must give the same output every time. AI runners need fixed settings (temperature 0, one thread or a fixed seed).
- One person can use two wallets. Owner addresses are not proof of different people, so keep prices small, raise `agree`, and
  use your own trusted nodes for anything that matters.
- Whoever runs a job can read its input. Private jobs go only to nodes you trust.
- Input and output are up to 2 MB each. Training is therefore for small models and datasets.
- Plain Docker shares the computer's kernel. So jobs run only with gVisor (`runsc`, used by itself when Docker has it), or after
  the owner says `dnode.py share --shared-kernel yes`.
- Programs are only downloaded from `ghcr.io/bossbuilders/`, by digest, whatever the store asks for (`OUR_IMAGES`).
- On Linux, being allowed to use Docker is as good as being root. Give the agent its own user, or its own computer.

## Money
Use first, pay after: no balances are held. Each account has a credit limit. Invoices are paid to `dnode_billing_address` with
an exact amount and matched on Dogecoin. Node owners are paid from your own wallet 7 days after the work, and a payout is
recorded only when its transaction is found on Dogecoin. Admin → Ðnode services → Books rechecks every total.

## For developers
`sdk/dnode_client.py` and `sdk/dnode-client.mjs`: one file each, no dependencies. Keys come from `/infrastructure`.

| Request (under `/network/api/v1`) | Key scope |
|---|---|
| `POST /services/jobs` {runner, input or input_base64, private, request_key} · `GET /services/jobs/{id}` | jobs:write · jobs:read |
| `POST /services/jobs/{id}/cancel` · `/dispute` {reason} | jobs:write |
| `GET /services/models` · `POST /services/ai` {model, prompt, private, request_key} | ai |
| `POST /services/datasets` · `/datasets/{id}/consent` {training, public_models} · `/train` · `/models` | datasets |
| `POST /assets` {id} · `GET /assets/{id}` · `/assets/{id}/content` · `/txchain/{txid}` · `/directory` | none |

## Rollback
Migrations 0024 to 0027 only add tables. Set the VM's `release` back to the previous tag, then Stop and Start. Agents 1.2.0
that have their own key can't talk to an older hub: they wait and reconnect when the new version returns.
