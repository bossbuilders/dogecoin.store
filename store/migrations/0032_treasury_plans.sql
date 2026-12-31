-- Planned payments in shared wallets: a regular payment that comes up each period for the members to approve.
CREATE TABLE treasury_plans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    treasury_id TEXT NOT NULL REFERENCES treasuries(id) ON DELETE CASCADE,
    to_address TEXT NOT NULL,
    koinu INTEGER NOT NULL,
    every TEXT NOT NULL,
    memo TEXT NOT NULL DEFAULT '',
    start_period TEXT NOT NULL,
    created_by TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    active INTEGER NOT NULL DEFAULT 1
);
ALTER TABLE treasury_proposals ADD COLUMN plan_id INTEGER;
ALTER TABLE treasury_proposals ADD COLUMN period TEXT;
