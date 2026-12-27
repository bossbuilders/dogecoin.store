-- Ðnode: small shared facts about the network (e.g. the chain tip read from a source that isn't a node being judged).
CREATE TABLE network_state (
    key TEXT PRIMARY KEY,
    value INTEGER,
    updated_at INTEGER NOT NULL
);
