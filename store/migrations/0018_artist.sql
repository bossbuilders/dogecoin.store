ALTER TABLE products ADD COLUMN artist_credits INTEGER;
CREATE TABLE artist_credit_ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id),
    delta INTEGER NOT NULL,
    reason TEXT NOT NULL,
    order_id INTEGER,
    job_id INTEGER,
    created_at INTEGER NOT NULL
);
CREATE INDEX artist_credit_ledger_user ON artist_credit_ledger(user_id);
CREATE TABLE artist_jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    public_id TEXT NOT NULL UNIQUE,
    user_id INTEGER NOT NULL REFERENCES users(id),
    project_id INTEGER NOT NULL REFERENCES studio_projects(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    layer TEXT NOT NULL DEFAULT '',
    prompt TEXT NOT NULL,
    cost INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'running',
    result TEXT,
    error TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);
ALTER TABLE studio_projects ADD COLUMN base_image BLOB;
