-- Doge Fight Club: Fight Passes (game credits bought with DOGE through normal checkout), fight records, rankings.
-- Credits are a game record only: never withdrawn, transferred or paid out. Winners earn ranking, not money.

ALTER TABLE products ADD COLUMN fight_credits INTEGER CHECK (fight_credits IS NULL OR fight_credits BETWEEN 1 AND 1000);

CREATE TABLE fight_credit_ledger (
  id INTEGER PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  delta INTEGER NOT NULL,
  reason TEXT NOT NULL CHECK (reason IN ('purchase','refund','fight','fight_refund','grant')),
  order_id INTEGER REFERENCES orders(id) ON DELETE SET NULL,
  fight_id INTEGER REFERENCES fights(id) ON DELETE SET NULL,
  created_at INTEGER NOT NULL
);
CREATE INDEX idx_fight_credit_user ON fight_credit_ledger(user_id);

CREATE TABLE fights (
  id INTEGER PRIMARY KEY,
  public_id TEXT NOT NULL UNIQUE,
  a_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
  b_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,   -- NULL = sparring with DogeAI
  ranked INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'started' CHECK (status IN ('started','finished','void')),
  winner_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
  method TEXT NOT NULL DEFAULT '' ,             -- ko, points, forfeit, draw
  rounds INTEGER NOT NULL DEFAULT 0,
  detail TEXT NOT NULL DEFAULT '{}',
  started_at INTEGER NOT NULL,
  ended_at INTEGER
);
CREATE INDEX idx_fights_users ON fights(a_user_id, b_user_id, started_at);

CREATE TABLE fighter_stats (
  user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
  wins INTEGER NOT NULL DEFAULT 0,
  losses INTEGER NOT NULL DEFAULT 0,
  draws INTEGER NOT NULL DEFAULT 0,
  kos INTEGER NOT NULL DEFAULT 0,
  rating INTEGER NOT NULL DEFAULT 1000,
  streak INTEGER NOT NULL DEFAULT 0,
  best_streak INTEGER NOT NULL DEFAULT 0,
  updated_at INTEGER NOT NULL
);

INSERT OR IGNORE INTO products(slug, title, subtitle, description, category_id, seller_id, price_currency, price_minor, requires_shipping, status, is_featured, is_sample, fight_credits, created_at, updated_at)
SELECT 'fight-pass-10', 'Doge Fight Club Fight Pass (10 fights)', 'DogeWorld · Fight Club',
 'Ten ranked fights in the Doge Fight Club octagon. Each ranked fight uses one fight from your pass when the bell rings. '
 || 'Sparring is always free. Wins earn ranking points, streaks and the champion title: there are no cash prizes. '
 || 'Fights are game credits on your DogeWorld account: they can''t be withdrawn, sold or transferred, and used fights aren''t refundable.',
 (SELECT id FROM categories WHERE slug='dogeworld'), (SELECT id FROM sellers WHERE slug='dogecoin-store'),
 'DOGE', 0, 0, 'draft', 0, 0, 10, CAST(strftime('%s','now') AS INTEGER), CAST(strftime('%s','now') AS INTEGER);
INSERT INTO product_variants(product_id, sku, inventory, sort_order)
SELECT p.id, 'DW-FIGHT-PASS-10', NULL, 0 FROM products p WHERE p.slug='fight-pass-10' AND NOT EXISTS (SELECT 1 FROM product_variants v WHERE v.product_id=p.id);
