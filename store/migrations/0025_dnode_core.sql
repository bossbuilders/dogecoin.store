-- Ðnode 1B: node keys, contributed resources and one-time nonces. Only new tables.
CREATE TABLE dnode_enrollments (
    code TEXT PRIMARY KEY,
    public_key TEXT NOT NULL
);
CREATE TABLE dnode_identities (
    node_id INTEGER PRIMARY KEY,
    public_key TEXT NOT NULL UNIQUE,
    created_at INTEGER NOT NULL
);
CREATE TABLE dnode_nonces (
    node_id INTEGER NOT NULL,
    nonce TEXT NOT NULL,
    at INTEGER NOT NULL,
    PRIMARY KEY (node_id, nonce)
);
CREATE INDEX dnode_nonces_at ON dnode_nonces(at);
CREATE TABLE dnode_offers (
    node_id INTEGER PRIMARY KEY,
    offer TEXT NOT NULL,
    hardware TEXT NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE TABLE dnode_presence (
    node_id INTEGER PRIMARY KEY,
    hub TEXT NOT NULL,
    paused INTEGER NOT NULL DEFAULT 0,
    at INTEGER NOT NULL
);
