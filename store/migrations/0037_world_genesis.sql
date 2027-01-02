-- DogeWorld's starting record (the ÐAWG Protocol genesis). Written once by the admin; after publishing it never changes,
-- because every node's state roots depend on it. Published = served at /network/world/genesis.json for Ðnodes.
-- "IF NOT EXISTS": a test site that ran this from its branch, as 0035_world_genesis, already has the table.
CREATE TABLE IF NOT EXISTS world_genesis (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    body TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    created_by INTEGER,
    updated_at INTEGER NOT NULL,
    published_at INTEGER,
    withdrawn_at INTEGER
);
