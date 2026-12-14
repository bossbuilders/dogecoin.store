CREATE TABLE land_builds (
    inscription_id TEXT PRIMARY KEY,
    style TEXT NOT NULL DEFAULT 'cottage',
    color TEXT NOT NULL DEFAULT '#c98a3a',
    title TEXT NOT NULL DEFAULT '',
    user_id INTEGER,
    updated_at INTEGER NOT NULL
);
