-- ÐTag v2: a product's revenue is split into percentage groups.
--  team    : a fixed group (printer, artist, partners). Members can be added any time; the
--            group's share is divided among its current members by weight.
--  sharers : whoever's share link made the sale. A sharers group with members only pays its
--            members; one with no members pays anyone who shares.
-- Whatever isn't allocated stays with the seller. The store never holds the money: the seller
-- is paid, and pays stakeholders out from their wallet; payouts are verified on chain.
ALTER TABLE users ADD COLUMN ref_code TEXT;
CREATE UNIQUE INDEX users_ref_code ON users(ref_code);
ALTER TABLE orders ADD COLUMN ref_user_id INTEGER REFERENCES users(id);

CREATE TABLE split_groups (
  id INTEGER PRIMARY KEY,
  product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('team','sharers')),
  bps INTEGER NOT NULL CHECK (bps BETWEEN 1 AND 10000),
  sort_order INTEGER NOT NULL DEFAULT 0,
  created_at INTEGER NOT NULL
);
CREATE INDEX split_groups_product ON split_groups(product_id);

CREATE TABLE split_members (
  id INTEGER PRIMARY KEY,
  group_id INTEGER NOT NULL REFERENCES split_groups(id) ON DELETE CASCADE,
  address TEXT NOT NULL,
  label TEXT NOT NULL DEFAULT '',
  weight INTEGER NOT NULL DEFAULT 1 CHECK (weight BETWEEN 1 AND 1000),
  added_at INTEGER NOT NULL,
  UNIQUE (group_id, address)
);

CREATE TABLE split_allocations (
  id INTEGER PRIMARY KEY,
  order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
  order_item_id INTEGER NOT NULL REFERENCES order_items(id) ON DELETE CASCADE,
  seller_id INTEGER REFERENCES sellers(id),
  product_id INTEGER REFERENCES products(id) ON DELETE SET NULL,
  group_id INTEGER REFERENCES split_groups(id) ON DELETE SET NULL,
  group_name TEXT NOT NULL,
  kind TEXT NOT NULL,
  address TEXT,            -- sharers: the referrer's wallet. team: NULL (divided among members)
  amount_koinu INTEGER NOT NULL CHECK (amount_koinu >= 0),
  status TEXT NOT NULL DEFAULT 'earned' CHECK (status IN ('earned','void')),
  created_at INTEGER NOT NULL
);
CREATE INDEX split_alloc_seller ON split_allocations(seller_id, status);
CREATE INDEX split_alloc_address ON split_allocations(address, status);

CREATE TABLE split_payouts (
  id INTEGER PRIMARY KEY,
  seller_id INTEGER REFERENCES sellers(id),
  address TEXT NOT NULL,
  amount_koinu INTEGER NOT NULL CHECK (amount_koinu > 0),
  txid TEXT NOT NULL,
  recorded_by INTEGER REFERENCES users(id),
  created_at INTEGER NOT NULL,
  UNIQUE (txid, address)
);
