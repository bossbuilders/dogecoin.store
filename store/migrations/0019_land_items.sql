ALTER TABLE nft_collections ADD COLUMN use TEXT NOT NULL DEFAULT 'wear';
CREATE TABLE land_items (
    parcel_id TEXT NOT NULL,
    slot INTEGER NOT NULL,
    item_id TEXT NOT NULL UNIQUE,
    size TEXT NOT NULL DEFAULT 'medium',
    rot INTEGER NOT NULL DEFAULT 0,
    user_id INTEGER,
    updated_at INTEGER NOT NULL,
    PRIMARY KEY (parcel_id, slot)
);
