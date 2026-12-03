-- Tip jar: every receipt on the dedicated tip address is a tip. Optional intents let a tipper
-- attach a name and a note: they pay a unique amount (tip + matching code under 0.001 DOGE).
CREATE TABLE tip_intents (
  id INTEGER PRIMARY KEY,
  token TEXT NOT NULL UNIQUE,
  address TEXT NOT NULL,
  amount_koinu INTEGER NOT NULL,
  name TEXT NOT NULL DEFAULT '',
  note TEXT NOT NULL DEFAULT '',
  user_id INTEGER REFERENCES users(id),
  wallet_address TEXT,
  status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','received','expired')),
  tip_id INTEGER,
  created_at INTEGER NOT NULL,
  expires_at INTEGER NOT NULL
);
CREATE INDEX tip_intents_open ON tip_intents(address, status, amount_koinu);
CREATE TABLE tips (
  id INTEGER PRIMARY KEY,
  address TEXT NOT NULL,
  txid TEXT NOT NULL,
  vout INTEGER NOT NULL,
  value_koinu INTEGER NOT NULL,
  confirmations INTEGER NOT NULL DEFAULT 0,
  seen_at INTEGER NOT NULL,
  intent_id INTEGER REFERENCES tip_intents(id),
  name TEXT NOT NULL DEFAULT '',
  note TEXT NOT NULL DEFAULT '',
  wallet_address TEXT,
  hidden INTEGER NOT NULL DEFAULT 0,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL,
  UNIQUE (txid, vout)
);
CREATE INDEX tips_by_address ON tips(address, seen_at);
CREATE TABLE tip_sync (
  address TEXT PRIMARY KEY,
  last_sync_at INTEGER NOT NULL
);
