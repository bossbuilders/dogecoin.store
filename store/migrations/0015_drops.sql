CREATE TABLE drops (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    slug TEXT NOT NULL UNIQUE,
    creator_address TEXT NOT NULL,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    cover_iid TEXT,
    kind TEXT NOT NULL DEFAULT 'fixed',
    draw TEXT NOT NULL DEFAULT 'random',
    price_koinu INTEGER NOT NULL,
    duration_secs INTEGER NOT NULL DEFAULT 172800,
    per_wallet INTEGER NOT NULL DEFAULT 0,
    starts_at INTEGER NOT NULL,
    utility TEXT NOT NULL DEFAULT 'art',
    status TEXT NOT NULL DEFAULT 'draft',
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE TABLE drop_items (
    drop_id INTEGER NOT NULL REFERENCES drops(id) ON DELETE CASCADE,
    inscription_id TEXT NOT NULL,
    outpoint TEXT NOT NULL,
    number INTEGER NOT NULL,
    attrs TEXT NOT NULL DEFAULT '{}',
    listing_id INTEGER,
    PRIMARY KEY (drop_id, inscription_id)
);
ALTER TABLE doginal_listings ADD COLUMN drop_id INTEGER;
ALTER TABLE doginal_listings ADD COLUMN starts_at INTEGER;
ALTER TABLE doginal_listings ADD COLUMN buyer_address TEXT;
CREATE INDEX idx_doginal_listings_drop ON doginal_listings(drop_id, status);
