-- Pay by name: a ÐTag (@name) points at an address. Its owner signed the claim; for a shared wallet, enough members did.
CREATE TABLE pay_tags (
    tag TEXT PRIMARY KEY,
    address TEXT NOT NULL,
    redeem_hex TEXT,
    sigs TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL
);
CREATE INDEX pay_tags_address ON pay_tags(address);
