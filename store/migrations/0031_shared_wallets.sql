-- Shared wallets: 1 to 15 people, a backup key, invites with proof of each key, edits by agreement.
ALTER TABLE treasuries ADD COLUMN purpose TEXT NOT NULL DEFAULT 'shared';
ALTER TABLE treasuries ADD COLUMN recovery_pub TEXT;
ALTER TABLE treasuries ADD COLUMN recovery_after INTEGER;
ALTER TABLE treasuries ADD COLUMN edit_m INTEGER;
ALTER TABLE treasuries ADD COLUMN parent_id TEXT;
ALTER TABLE treasuries ADD COLUMN moved_to TEXT;
ALTER TABLE treasury_proposals ADD COLUMN kind TEXT NOT NULL DEFAULT 'pay';
CREATE TABLE treasury_invites (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    purpose TEXT NOT NULL DEFAULT 'shared',
    m INTEGER NOT NULL,
    n INTEGER NOT NULL,
    edit_m INTEGER,
    recovery_pub TEXT,
    recovery_after INTEGER,
    parent_id TEXT,
    created_by TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL,
    treasury_id TEXT
);
CREATE TABLE treasury_invite_members (
    invite_id TEXT NOT NULL REFERENCES treasury_invites(id) ON DELETE CASCADE,
    pub TEXT NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    sig TEXT NOT NULL,
    ts INTEGER NOT NULL,
    PRIMARY KEY (invite_id, pub)
);
