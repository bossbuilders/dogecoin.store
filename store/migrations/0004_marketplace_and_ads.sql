-- Wallet-signed actions: every important step (seller application, approvals, ad bookings,
-- creative changes) is a DOGE-ACTION signed in OG Wallet's To Sign queue and verified here.
CREATE TABLE wallet_actions (
  id INTEGER PRIMARY KEY,
  token TEXT NOT NULL UNIQUE,
  kind TEXT NOT NULL,
  user_id INTEGER NOT NULL REFERENCES users(id),
  address TEXT NOT NULL,
  message TEXT NOT NULL,
  payload TEXT NOT NULL,
  title TEXT NOT NULL,
  ogw_request_id TEXT,
  status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','done','failed','expired')),
  result_url TEXT,
  error TEXT,
  created_at INTEGER NOT NULL,
  expires_at INTEGER NOT NULL,
  done_at INTEGER
);
CREATE INDEX wallet_actions_user ON wallet_actions(user_id, created_at);

-- Seller applications and product review
ALTER TABLE sellers ADD COLUMN website TEXT NOT NULL DEFAULT '';
ALTER TABLE sellers ADD COLUMN applied_at INTEGER;
ALTER TABLE sellers ADD COLUMN reviewed_at INTEGER;
ALTER TABLE sellers ADD COLUMN review_note TEXT NOT NULL DEFAULT '';
ALTER TABLE products ADD COLUMN review_requested_at INTEGER;
ALTER TABLE products ADD COLUMN review_note TEXT NOT NULL DEFAULT '';

-- Advertising
CREATE TABLE ad_slots (
  id INTEGER PRIMARY KEY,
  key TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  width INTEGER NOT NULL,
  height INTEGER NOT NULL,
  price_koinu_week INTEGER NOT NULL CHECK (price_koinu_week >= 0),
  is_active INTEGER NOT NULL DEFAULT 1
);
INSERT INTO ad_slots(key, name, description, width, height, price_koinu_week) VALUES
  ('home', 'Home page banner', 'Wide banner under the home page hero. Seen by every visitor.', 1200, 300, 50000000000),
  ('shop', 'Shop banner', 'Banner at the top of Shop all, categories and search.', 1200, 200, 25000000000),
  ('tipjar', 'Tip jar banner', 'Banner on the tip jar page, next to the live tip wall.', 600, 300, 10000000000);

CREATE TABLE ads (
  id INTEGER PRIMARY KEY,
  slot_id INTEGER NOT NULL REFERENCES ad_slots(id),
  user_id INTEGER NOT NULL REFERENCES users(id),
  wallet_address TEXT NOT NULL,
  title TEXT NOT NULL,
  link_url TEXT NOT NULL,
  image_path TEXT NOT NULL,
  alt TEXT NOT NULL DEFAULT '',
  weeks INTEGER NOT NULL CHECK (weeks BETWEEN 1 AND 12),
  starts_at INTEGER NOT NULL,
  ends_at INTEGER NOT NULL,
  price_koinu INTEGER NOT NULL,
  pay_address TEXT,
  pay_amount_koinu INTEGER,
  pay_expires_at INTEGER,
  txid TEXT,
  vout INTEGER,
  confirmations INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'awaiting_payment'
    CHECK (status IN ('awaiting_payment','in_review','approved','rejected','expired','cancelled')),
  review_note TEXT NOT NULL DEFAULT '',
  -- a new image or link waiting for approval; the approved one stays live meanwhile
  pending_image_path TEXT,
  pending_link_url TEXT,
  pending_alt TEXT,
  pending_title TEXT,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL,
  UNIQUE (txid, vout)
);
CREATE INDEX ads_live ON ads(slot_id, status, starts_at, ends_at);
