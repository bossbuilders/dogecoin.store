-- Dogecoin.Store Wallet: the server never holds keys. It only passes signed transactions to the network,
-- and keeps this log so the owner's per-payment and daily limits can be enforced.
CREATE TABLE wallet_sends (
  id INTEGER PRIMARY KEY,
  txid TEXT NOT NULL,
  from_address TEXT NOT NULL,
  out_koinu INTEGER NOT NULL,          -- paid to other addresses (not change)
  created_at INTEGER NOT NULL
);
CREATE INDEX idx_wallet_sends_from ON wallet_sends(from_address, created_at);
