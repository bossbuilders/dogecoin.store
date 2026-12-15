CREATE TABLE treasuries (
    id TEXT PRIMARY KEY,
    address TEXT NOT NULL UNIQUE,
    redeem_hex TEXT NOT NULL,
    m INTEGER NOT NULL,
    n INTEGER NOT NULL,
    name TEXT NOT NULL,
    created_by TEXT NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE TABLE treasury_members (
    treasury_id TEXT NOT NULL REFERENCES treasuries(id) ON DELETE CASCADE,
    pub TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (treasury_id, pub)
);
CREATE INDEX treasury_members_pub ON treasury_members(pub);
CREATE TABLE treasury_proposals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    treasury_id TEXT NOT NULL REFERENCES treasuries(id) ON DELETE CASCADE,
    unsigned_hex TEXT NOT NULL,
    out_koinu INTEGER NOT NULL,
    fee_koinu INTEGER NOT NULL,
    pays TEXT NOT NULL,
    memo TEXT NOT NULL DEFAULT '',
    created_by TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',
    txid TEXT,
    created_at INTEGER NOT NULL
);
CREATE INDEX treasury_proposals_t ON treasury_proposals(treasury_id, status);
CREATE TABLE treasury_sigs (
    proposal_id INTEGER NOT NULL REFERENCES treasury_proposals(id) ON DELETE CASCADE,
    pub TEXT NOT NULL,
    sigs TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    PRIMARY KEY (proposal_id, pub)
);
