# Dogecoin.Store indexer

Our own Dogecoin Core node (`-txindex`) and Doginals indexer (an open-source ord-dogecoin build), on a private VM.
ÐWallet asks it which coins carry Doginals (`GET /output/<txid>:<vout>`, JSON), so wallets never spend them, and later
the marketplace and DogeWorld use it to show what each address holds.

- **Create:** in Google Cloud Shell, `bash deploy/indexer/create-indexer.sh long-chariot-515915-n1`
  (e2-standard-4, 500 GB balanced disk, no public web port). It also sets the store VM's `doginals-indexer-url`.
- **First run:** the node syncs the blockchain (1-3 days), then the indexer builds its index (can take days more).
  The indexer's command line is set with VM metadata `indexer-ord-args` after the first build: the setup log prints
  the indexer's `--help` so the exact flags for the chosen build can be filled in. `{RPC_USER}`, `{RPC_PASSWORD}` and
  `{DATA}` are replaced automatically. The JSON API must listen on 127.0.0.1:8080.
- **Security:** RPC and the indexer listen on localhost only; nginx answers GET requests from the store VM's internal IP
  and nobody else. No keys, no wallet, no funds on this server.
- **Reorgs:** Dogecoin has more short reorgs than Bitcoin, so the index is copied daily (two copies kept).
- **Until it's ready** ÐWallet runs in safe mode: coins under 1 DOGE are never spent.
