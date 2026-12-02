-- Dogecoin.Store schema v1. Money is stored as integers:
--   *_koinu : DOGE in koinu (1 DOGE = 100,000,000 koinu)
--   *_cents : fiat minor units in the row's currency
-- Timestamps are unix seconds (UTC).

CREATE TABLE settings (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL,
  updated_at INTEGER NOT NULL,
  updated_by INTEGER
);

CREATE TABLE users (
  id INTEGER PRIMARY KEY,
  email TEXT UNIQUE COLLATE NOCASE,
  password_hash TEXT,
  name TEXT NOT NULL DEFAULT '',
  wallet_address TEXT UNIQUE,
  role TEXT NOT NULL DEFAULT 'customer' CHECK (role IN ('customer','merchant','staff','admin')),
  is_active INTEGER NOT NULL DEFAULT 1,
  created_at INTEGER NOT NULL,
  last_login_at INTEGER,
  CHECK (email IS NOT NULL OR wallet_address IS NOT NULL)
);

CREATE TABLE wallet_challenges (
  nonce TEXT PRIMARY KEY,
  address TEXT NOT NULL,
  message TEXT NOT NULL,
  purpose TEXT NOT NULL,
  created_at INTEGER NOT NULL,
  expires_at INTEGER NOT NULL,
  used_at INTEGER
);

CREATE TABLE addresses (
  id INTEGER PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  line1 TEXT NOT NULL,
  line2 TEXT NOT NULL DEFAULT '',
  city TEXT NOT NULL,
  region TEXT NOT NULL DEFAULT '',
  postal_code TEXT NOT NULL DEFAULT '',
  country TEXT NOT NULL,
  phone TEXT NOT NULL DEFAULT '',
  created_at INTEGER NOT NULL
);

CREATE TABLE categories (
  id INTEGER PRIMARY KEY,
  slug TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  parent_id INTEGER REFERENCES categories(id) ON DELETE SET NULL,
  sort_order INTEGER NOT NULL DEFAULT 0,
  is_active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE collections (
  id INTEGER PRIMARY KEY,
  slug TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  sort_order INTEGER NOT NULL DEFAULT 0,
  is_active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE sellers (
  id INTEGER PRIMARY KEY,
  slug TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  receiving_address TEXT,
  owner_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
  status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved','suspended')),
  is_house INTEGER NOT NULL DEFAULT 0,
  created_at INTEGER NOT NULL
);

CREATE TABLE products (
  id INTEGER PRIMARY KEY,
  slug TEXT NOT NULL UNIQUE,
  title TEXT NOT NULL,
  subtitle TEXT NOT NULL DEFAULT '',
  description TEXT NOT NULL DEFAULT '',
  category_id INTEGER REFERENCES categories(id) ON DELETE SET NULL,
  seller_id INTEGER REFERENCES sellers(id) ON DELETE SET NULL,
  price_currency TEXT NOT NULL DEFAULT 'DOGE' CHECK (price_currency IN ('DOGE','CAD','USD')),
  price_minor INTEGER NOT NULL DEFAULT 0 CHECK (price_minor >= 0),   -- koinu if DOGE, cents otherwise
  compare_at_minor INTEGER,
  requires_shipping INTEGER NOT NULL DEFAULT 1,
  is_customizable INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','active','archived')),
  is_featured INTEGER NOT NULL DEFAULT 0,
  is_sample INTEGER NOT NULL DEFAULT 0,          -- development seed data, never in production
  weight_grams INTEGER,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL
);
CREATE INDEX idx_products_status ON products(status, created_at);
CREATE INDEX idx_products_category ON products(category_id);

CREATE TABLE product_collections (
  product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
  collection_id INTEGER NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
  PRIMARY KEY (product_id, collection_id)
);

CREATE TABLE product_variants (
  id INTEGER PRIMARY KEY,
  product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
  sku TEXT UNIQUE,
  color TEXT NOT NULL DEFAULT '',
  size TEXT NOT NULL DEFAULT '',
  price_minor_override INTEGER CHECK (price_minor_override IS NULL OR price_minor_override >= 0),
  inventory INTEGER,                    -- NULL = not tracked (made to order)
  is_active INTEGER NOT NULL DEFAULT 1,
  sort_order INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX idx_variants_product ON product_variants(product_id);

CREATE TABLE product_images (
  id INTEGER PRIMARY KEY,
  product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
  path TEXT NOT NULL,                   -- "static:img/..." or "upload:<file>"
  alt TEXT NOT NULL DEFAULT '',
  sort_order INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE shipping_zones (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  countries TEXT NOT NULL,              -- comma-separated ISO codes, or '*' for rest of world
  sort_order INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE shipping_rates (
  id INTEGER PRIMARY KEY,
  zone_id INTEGER NOT NULL REFERENCES shipping_zones(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  currency TEXT NOT NULL DEFAULT 'DOGE' CHECK (currency IN ('DOGE','CAD','USD')),
  price_minor INTEGER NOT NULL CHECK (price_minor >= 0),
  carrier_note TEXT NOT NULL DEFAULT '',
  is_active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE tax_rates (
  id INTEGER PRIMARY KEY,
  country TEXT NOT NULL,
  region TEXT NOT NULL DEFAULT '',      -- '' = whole country
  name TEXT NOT NULL,
  rate_bp INTEGER NOT NULL CHECK (rate_bp >= 0 AND rate_bp <= 10000),  -- basis points, 500 = 5%
  applies_to_shipping INTEGER NOT NULL DEFAULT 1,
  is_active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE fx_rates (
  id INTEGER PRIMARY KEY,
  currency TEXT NOT NULL,               -- price of 1 DOGE in this currency
  rate_micro INTEGER NOT NULL CHECK (rate_micro > 0),   -- currency units * 1e6 per 1 DOGE
  source TEXT NOT NULL,
  fetched_at INTEGER NOT NULL
);
CREATE INDEX idx_fx ON fx_rates(currency, fetched_at);

CREATE TABLE orders (
  id INTEGER PRIMARY KEY,
  number TEXT NOT NULL UNIQUE,
  public_token TEXT NOT NULL UNIQUE,    -- lets guests track the order
  user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
  email TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('pending_payment','paid','processing','shipped','delivered','cancelled','expired','refund_requested','refunded','needs_review')),
  ship_name TEXT, ship_line1 TEXT, ship_line2 TEXT, ship_city TEXT, ship_region TEXT,
  ship_postal TEXT, ship_country TEXT, ship_phone TEXT,
  shipping_rate_name TEXT,
  subtotal_koinu INTEGER NOT NULL,
  shipping_koinu INTEGER NOT NULL,
  tax_koinu INTEGER NOT NULL,
  discount_koinu INTEGER NOT NULL DEFAULT 0,
  ecosystem_fee_koinu INTEGER NOT NULL,
  total_koinu INTEGER NOT NULL,         -- what the customer owes, before the matching code
  fx_currency TEXT, fx_rate_micro INTEGER, fx_source TEXT, fx_fetched_at INTEGER,
  note TEXT NOT NULL DEFAULT '',
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL
);
CREATE INDEX idx_orders_user ON orders(user_id, created_at);
CREATE INDEX idx_orders_status ON orders(status, created_at);

CREATE TABLE order_items (
  id INTEGER PRIMARY KEY,
  order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
  product_id INTEGER REFERENCES products(id) ON DELETE SET NULL,
  variant_id INTEGER REFERENCES product_variants(id) ON DELETE SET NULL,
  seller_id INTEGER REFERENCES sellers(id) ON DELETE SET NULL,
  title TEXT NOT NULL,
  variant_label TEXT NOT NULL DEFAULT '',
  quantity INTEGER NOT NULL CHECK (quantity > 0),
  unit_price_currency TEXT NOT NULL,
  unit_price_minor INTEGER NOT NULL,
  unit_koinu INTEGER NOT NULL,
  line_koinu INTEGER NOT NULL,
  design_id INTEGER
);

CREATE TABLE order_events (
  id INTEGER PRIMARY KEY,
  order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
  at INTEGER NOT NULL,
  status TEXT NOT NULL,
  message TEXT NOT NULL DEFAULT '',
  actor_user_id INTEGER
);

CREATE TABLE payment_requests (
  id INTEGER PRIMARY KEY,
  order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
  address TEXT NOT NULL,                -- receiving address (store/merchant, never customer)
  amount_koinu INTEGER NOT NULL,        -- total + matching code; what the customer must send
  match_code_koinu INTEGER NOT NULL,
  op_return_text TEXT NOT NULL,         -- BossPay-compatible proof "BUY|H:<hash>"
  status TEXT NOT NULL CHECK (status IN ('awaiting','seen','confirmed','expired','underpaid','overpaid','late','cancelled')),
  received_koinu INTEGER NOT NULL DEFAULT 0,
  confirmations INTEGER NOT NULL DEFAULT 0,
  required_confirmations INTEGER NOT NULL,
  created_at INTEGER NOT NULL,
  expires_at INTEGER NOT NULL,
  last_checked_at INTEGER,
  confirmed_at INTEGER
);
CREATE INDEX idx_payreq_open ON payment_requests(status, address);
-- Two open requests on one address must never share an amount.
CREATE UNIQUE INDEX uq_payreq_open_amount ON payment_requests(address, amount_koinu) WHERE status IN ('awaiting','seen');

CREATE TABLE payments (
  id INTEGER PRIMARY KEY,
  payment_request_id INTEGER NOT NULL REFERENCES payment_requests(id) ON DELETE CASCADE,
  txid TEXT NOT NULL,
  vout INTEGER NOT NULL,
  value_koinu INTEGER NOT NULL,
  confirmations INTEGER NOT NULL DEFAULT 0,
  source TEXT NOT NULL,
  first_seen_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL,
  UNIQUE (txid, vout)                   -- an output can only ever pay one order
);

CREATE TABLE refunds (
  id INTEGER PRIMARY KEY,
  order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
  status TEXT NOT NULL CHECK (status IN ('requested','approved','rejected','sent','verified')),
  reason TEXT NOT NULL DEFAULT '',
  refund_address TEXT,
  amount_koinu INTEGER,
  txid TEXT UNIQUE,
  requested_by INTEGER, decided_by INTEGER,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL
);

CREATE TABLE audit_log (
  id INTEGER PRIMARY KEY,
  at INTEGER NOT NULL,
  actor_user_id INTEGER,
  actor_ip TEXT,
  action TEXT NOT NULL,
  entity TEXT NOT NULL DEFAULT '',
  entity_id TEXT NOT NULL DEFAULT '',
  detail TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX idx_audit_at ON audit_log(at);

CREATE TABLE rate_limits (
  key TEXT PRIMARY KEY,
  window_start INTEGER NOT NULL,
  count INTEGER NOT NULL
);

CREATE TABLE outbox_emails (
  id INTEGER PRIMARY KEY,
  to_email TEXT NOT NULL,
  subject TEXT NOT NULL,
  body TEXT NOT NULL,
  created_at INTEGER NOT NULL,
  sent_at INTEGER
);
