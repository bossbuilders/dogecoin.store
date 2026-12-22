-- Each seller sets their own shipping and taxes. NULL = the store's own (house) products.
ALTER TABLE shipping_zones ADD COLUMN seller_id INTEGER REFERENCES sellers(id) ON DELETE CASCADE;
ALTER TABLE tax_rates ADD COLUMN seller_id INTEGER REFERENCES sellers(id) ON DELETE CASCADE;
CREATE INDEX idx_shipping_zones_seller ON shipping_zones(seller_id);
CREATE INDEX idx_tax_rates_seller ON tax_rates(seller_id);

-- The ShopBuilder (BossOS) business this shop belongs to. One business, one shop.
ALTER TABLE sellers ADD COLUMN enterprise_id TEXT;
CREATE UNIQUE INDEX idx_sellers_enterprise ON sellers(enterprise_id);
