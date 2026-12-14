CREATE TABLE studio_projects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    public_id TEXT NOT NULL UNIQUE,
    user_id INTEGER NOT NULL REFERENCES users(id),
    name TEXT NOT NULL,
    size INTEGER NOT NULL DEFAULT 32,
    layers TEXT NOT NULL DEFAULT '[]',
    export_token TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE TABLE studio_items (
    project_id INTEGER NOT NULL REFERENCES studio_projects(id) ON DELETE CASCADE,
    n INTEGER NOT NULL,
    traits TEXT NOT NULL,
    png BLOB NOT NULL,
    inscription_id TEXT,
    PRIMARY KEY (project_id, n)
);
