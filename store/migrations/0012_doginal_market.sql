-- Doginals marketplace: fixed-price listings signed in ÐWallet (non-custodial; the store keeps only the public listing).
CREATE TABLE doginal_listings (
  id INTEGER PRIMARY KEY,
  public_id TEXT NOT NULL UNIQUE,
  inscription_id TEXT NOT NULL,
  outpoint TEXT NOT NULL,                  -- txid:vout of the coin carrying the Doginal
  seller_address TEXT NOT NULL,
  price_koinu INTEGER NOT NULL,
  value_koinu INTEGER NOT NULL,            -- the Doginal coin's own value
  content_type TEXT NOT NULL DEFAULT '',
  script_sig TEXT NOT NULL,                -- seller's SINGLE|ANYONECANPAY signature + public key
  status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','sold','hidden','gone','replaced')),
  sold_txid TEXT,
  created_at INTEGER NOT NULL,
  updated_at INTEGER,
  expires_at INTEGER NOT NULL
);
CREATE INDEX idx_doginal_listings_status ON doginal_listings(status, created_at);
CREATE INDEX idx_doginal_listings_outpoint ON doginal_listings(outpoint);
