-- Ðnode 2: proven node classes and multi-part Dogecoin assets. Only new tables.
CREATE TABLE dnode_capabilities (
    node_id INTEGER NOT NULL,
    capability TEXT NOT NULL,
    ok INTEGER NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    checked_at INTEGER NOT NULL,
    PRIMARY KEY (node_id, capability)
);
CREATE TABLE dnode_blocks (
    height INTEGER PRIMARY KEY,
    hash TEXT NOT NULL
);
CREATE TABLE dnode_assets (
    manifest_id TEXT PRIMARY KEY,
    name TEXT NOT NULL DEFAULT '',
    type TEXT NOT NULL DEFAULT '',
    mime TEXT NOT NULL DEFAULT '',
    size INTEGER NOT NULL DEFAULT 0,
    sha256 TEXT,
    encrypted INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'checking',
    detail TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL,
    checked_at INTEGER
);
CREATE TABLE dnode_asset_chunks (
    manifest_id TEXT NOT NULL,
    position INTEGER NOT NULL,
    inscription_id TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    size INTEGER NOT NULL,
    height INTEGER,
    PRIMARY KEY (manifest_id, position)
);
