CREATE TABLE network_pairings (
    code TEXT PRIMARY KEY,
    secret_hash TEXT NOT NULL,
    name TEXT NOT NULL,
    os TEXT NOT NULL DEFAULT '',
    version TEXT NOT NULL DEFAULT '',
    node_id INTEGER,
    claimed INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL
);
CREATE TABLE network_nodes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    public_id TEXT NOT NULL UNIQUE,
    owner_address TEXT NOT NULL,
    name TEXT NOT NULL,
    os TEXT NOT NULL DEFAULT '',
    version TEXT NOT NULL DEFAULT '',
    trusted INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'active',
    height INTEGER,
    index_height INTEGER,
    indexer INTEGER NOT NULL DEFAULT 0,
    last_seen INTEGER,
    checks_ok INTEGER NOT NULL DEFAULT 0,
    checks_bad INTEGER NOT NULL DEFAULT 0,
    points INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL
);
CREATE INDEX network_nodes_owner ON network_nodes(owner_address);
CREATE TABLE network_payouts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_address TEXT NOT NULL,
    points INTEGER NOT NULL,
    koinu INTEGER NOT NULL,
    txid TEXT,
    created_at INTEGER NOT NULL
);
