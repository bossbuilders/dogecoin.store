# Dogecoin.Store indexer

ÐWallet asks a Doginals indexer which coins carry Doginals (`GET /output/<txid>:<vout>`, JSON) so wallets never spend
them; later the marketplace and DogeWorld use it to show what each address holds. The indexer is an open-source
ord-dogecoin build and needs a Dogecoin node with `txindex=1`. **Reuse a node we already run whenever possible.**

## Option 1 (preferred): next to a node we already have, e.g. BossOS's server
On that server (Termius, as root):
```
curl -fsSL https://raw.githubusercontent.com/bossbuilders/dogecoin.store/gce-staging/deploy/indexer/install-on-node.sh -o install-on-node.sh
sudo bash install-on-node.sh --conf /path/to/dogecoin.conf --domain indexer.dogecoin.store --allow 35.231.228.240
```
It checks the node (txindex, disk), builds the indexer, and puts it behind HTTPS on `--domain`, answering only the
store's IP and only with an access key. DNS: GoDaddy A record `indexer` → that server's IP. Then on the store VM add
metadata `doginals-indexer-url` = `https://indexer.dogecoin.store` and `doginals-indexer-token` = the printed key.
Nothing on that server's node, wallet or funds is changed.

## Option 2: a new private Google Cloud VM with its own node
`bash deploy/indexer/create-indexer.sh long-chariot-515915-n1` in Cloud Shell (e2-standard-4, 500 GB, no public web
port; separate Google Cloud bill). It sets the store's `doginals-indexer-url` itself.

## Several indexers
`doginals-indexer-url` can list several, comma-separated: the store asks them in order and uses the first answer.
If none answers, ÐWallet stays in safe mode (coins under 1 DOGE are never spent).

## Notes
- The indexer's exact options depend on the build: after building, `doge-ord --help` shows them. Put them in
  `/etc/doge-indexer/ord-args` (Option 1) or VM metadata `indexer-ord-args` (Option 2), with placeholders `{RPC_URL}`,
  `{RPC_USER}`, `{RPC_PASSWORD}`, `{DATA}`. The JSON API must listen on 127.0.0.1:8080.
- Dogecoin has more short reorgs than Bitcoin; Option 2 copies the index daily.
