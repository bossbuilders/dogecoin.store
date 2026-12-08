-- DogeWorld on Dogecoin.Store: world items (characters, wearables, emotes), what each player owns,
-- and what each player has equipped. Items are sold as ordinary store products: a product with a
-- dogeworld_item_key grants that item to the buyer's account when the order is PAID (confirmed on
-- the Dogecoin blockchain by store/payments.py). A refund revokes it. Nothing here holds DOGE.

CREATE TABLE dogeworld_items (
  key TEXT PRIMARY KEY CHECK (length(key) BETWEEN 3 AND 40),
  name TEXT NOT NULL,
  slot TEXT NOT NULL CHECK (slot IN ('character','hat','top','accessory','emote')),
  spec TEXT NOT NULL DEFAULT '{}',          -- JSON read by the 3D client (model + colours); never trusted from a browser
  rarity TEXT NOT NULL DEFAULT 'common' CHECK (rarity IN ('common','rare','epic','legendary','genesis')),
  is_starter INTEGER NOT NULL DEFAULT 0,     -- every player has it, free
  is_active INTEGER NOT NULL DEFAULT 1,
  sort_order INTEGER NOT NULL DEFAULT 0,
  created_at INTEGER NOT NULL
);

ALTER TABLE products ADD COLUMN dogeworld_item_key TEXT REFERENCES dogeworld_items(key) ON DELETE SET NULL;
CREATE INDEX idx_products_dogeworld_item ON products(dogeworld_item_key);

CREATE TABLE dogeworld_inventory (
  id INTEGER PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  item_key TEXT NOT NULL REFERENCES dogeworld_items(key),
  source TEXT NOT NULL CHECK (source IN ('order','grant')),
  order_id INTEGER REFERENCES orders(id) ON DELETE SET NULL,
  granted_by INTEGER REFERENCES users(id),
  acquired_at INTEGER NOT NULL,
  revoked_at INTEGER,                        -- set on refund/cancel; row kept for the audit trail
  UNIQUE (user_id, item_key)
);
CREATE INDEX idx_dw_inventory_order ON dogeworld_inventory(order_id);

CREATE TABLE dogeworld_profiles (
  user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
  display_name TEXT NOT NULL DEFAULT '',
  equipped TEXT NOT NULL DEFAULT '{}',       -- {"character": key, "hat": key, ...}; validated against inventory on save
  updated_at INTEGER NOT NULL
);

INSERT OR IGNORE INTO categories(slug, name, sort_order) VALUES ('dogeworld', 'DogeWorld items', 20);

-- Starter items: free for every player.
INSERT OR IGNORE INTO dogeworld_items(key, name, slot, spec, rarity, is_starter, sort_order, created_at) VALUES
 ('shiba-classic', 'Classic Shiba', 'character', '{"fur":"#d9a441","belly":"#f6ead2"}', 'common', 1, 0, CAST(strftime('%s','now') AS INTEGER)),
 ('exec-suit', 'Executive Suit', 'top', '{"model":"suit","color":"#141414","tie":"#f5c242"}', 'common', 1, 0, CAST(strftime('%s','now') AS INTEGER)),
 ('emote-wave', 'Wave', 'emote', '{"anim":"wave"}', 'common', 1, 0, CAST(strftime('%s','now') AS INTEGER)),
 ('emote-highfive', 'High five', 'emote', '{"anim":"highfive"}', 'common', 1, 1, CAST(strftime('%s','now') AS INTEGER)),
 ('emote-sit', 'Sit', 'emote', '{"anim":"sit"}', 'common', 1, 2, CAST(strftime('%s','now') AS INTEGER));

-- Items for sale. Linked to DRAFT products with no price: the owner sets the DOGE price and publishes in Admin.
INSERT OR IGNORE INTO dogeworld_items(key, name, slot, spec, rarity, sort_order, created_at) VALUES
 ('shiba-gold', 'Golden Shiba', 'character', '{"fur":"#f5c242","belly":"#fff4d6","glow":true}', 'epic', 1, CAST(strftime('%s','now') AS INTEGER)),
 ('shiba-midnight', 'Midnight Shiba', 'character', '{"fur":"#2a2a2e","belly":"#d9a441"}', 'rare', 2, CAST(strftime('%s','now') AS INTEGER)),
 ('drip-cap', 'ÐRIP Cap', 'hat', '{"model":"cap","color":"#111111","trim":"#f5c242","logo":"drip"}', 'common', 1, CAST(strftime('%s','now') AS INTEGER)),
 ('drip-tuque', 'ÐRIP Tuque', 'hat', '{"model":"tuque","color":"#1b1b1b","trim":"#f5c242"}', 'common', 2, CAST(strftime('%s','now') AS INTEGER)),
 ('gold-crown', 'Gold Crown', 'hat', '{"model":"crown","color":"#f5c242"}', 'legendary', 3, CAST(strftime('%s','now') AS INTEGER)),
 ('drip-hoodie', 'ÐRIP Hoodie', 'top', '{"model":"hoodie","color":"#111111","print":"#f5c242"}', 'rare', 1, CAST(strftime('%s','now') AS INTEGER)),
 ('gold-suit', 'Gold Suit', 'top', '{"model":"suit","color":"#c89d1f","tie":"#111111"}', 'epic', 2, CAST(strftime('%s','now') AS INTEGER)),
 ('gold-chain', 'Ð Gold Chain', 'accessory', '{"model":"chain","color":"#f5c242"}', 'rare', 1, CAST(strftime('%s','now') AS INTEGER)),
 ('shades', 'Boss Shades', 'accessory', '{"model":"shades","color":"#050505"}', 'common', 2, CAST(strftime('%s','now') AS INTEGER)),
 ('emote-dance', 'Doge Dance', 'emote', '{"anim":"dance"}', 'rare', 3, CAST(strftime('%s','now') AS INTEGER)),
 ('emote-moon', 'To the Moon', 'emote', '{"anim":"moon"}', 'epic', 4, CAST(strftime('%s','now') AS INTEGER));

INSERT OR IGNORE INTO products(slug, title, subtitle, description, category_id, seller_id, price_currency, price_minor, requires_shipping, status, is_featured, is_sample, dogeworld_item_key, created_at, updated_at) SELECT 'dw-' || i.key, i.name, 'DogeWorld ' || i.slot, 'A digital item for your DogeWorld character. Delivered to your account as soon as your Dogecoin payment confirms on the blockchain. It is a game item: it is not an investment, it is not a token, and it has no cash value.', (SELECT id FROM categories WHERE slug='dogeworld'), (SELECT id FROM sellers WHERE slug='dogecoin-store'), 'DOGE', 0, 0, 'draft', 0, 0, i.key, CAST(strftime('%s','now') AS INTEGER), CAST(strftime('%s','now') AS INTEGER) FROM dogeworld_items i WHERE i.is_starter=0;
INSERT INTO product_variants(product_id, sku, inventory, sort_order) SELECT p.id, 'DW-' || upper(p.dogeworld_item_key), NULL, 0 FROM products p WHERE p.dogeworld_item_key IS NOT NULL AND NOT EXISTS (SELECT 1 FROM product_variants v WHERE v.product_id=p.id);
