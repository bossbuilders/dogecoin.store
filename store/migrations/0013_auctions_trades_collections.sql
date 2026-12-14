-- Auctions (falling-price and bidding), trade rooms, and approved collections for DogeWorld. Non-custodial throughout:
-- the store keeps public offers and signatures only; Doginals and DOGE stay in people's wallets until a transaction is sent.
ALTER TABLE doginal_listings ADD COLUMN kind TEXT NOT NULL DEFAULT 'fixed';
ALTER TABLE doginal_listings ADD COLUMN steps TEXT;
ALTER TABLE doginal_listings ADD COLUMN reserve_koinu INTEGER;
ALTER TABLE doginal_listings ADD COLUMN ends_at INTEGER;

CREATE TABLE doginal_bids (
  id INTEGER PRIMARY KEY,
  listing_id INTEGER NOT NULL REFERENCES doginal_listings(id) ON DELETE CASCADE,
  bidder_address TEXT NOT NULL,
  amount_koinu INTEGER NOT NULL,
  tx_hex TEXT NOT NULL,                    -- the bidder's signed purchase; the seller's signature is added on acceptance
  status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','withdrawn','won','failed')),
  created_at INTEGER NOT NULL
);
CREATE INDEX idx_doginal_bids_listing ON doginal_bids(listing_id, amount_koinu);

CREATE TABLE trade_rooms (
  id INTEGER PRIMARY KEY,
  public_id TEXT NOT NULL UNIQUE,
  a_address TEXT NOT NULL,                 -- each side's spending address (signs messages)
  b_address TEXT NOT NULL,
  a_offer TEXT, b_offer TEXT,              -- JSON: what each side gives, and the coins that pay for it
  a_locked INTEGER NOT NULL DEFAULT 0, b_locked INTEGER NOT NULL DEFAULT 0,
  tx_hex TEXT,                             -- the agreed transaction, signed by whoever signed first
  status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','done','closed')),
  txid TEXT,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL
);

CREATE TABLE nft_collections (
  id INTEGER PRIMARY KEY,
  slug TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  recipe TEXT NOT NULL DEFAULT '{}',       -- how items look in DogeWorld: {fur, belly, suit, badge}
  active INTEGER NOT NULL DEFAULT 1,
  created_at INTEGER NOT NULL
);
CREATE TABLE nft_collection_items (
  inscription_id TEXT PRIMARY KEY,
  collection_id INTEGER NOT NULL REFERENCES nft_collections(id) ON DELETE CASCADE,
  name TEXT NOT NULL DEFAULT ''
);
CREATE TABLE user_linked_addresses (
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  address TEXT NOT NULL,
  created_at INTEGER NOT NULL,
  PRIMARY KEY (user_id, address)
);
ALTER TABLE dogeworld_profiles ADD COLUMN collectible TEXT;
