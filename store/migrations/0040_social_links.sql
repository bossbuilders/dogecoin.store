-- The ÐSocial identity a person connected to their store account. One each way.
CREATE TABLE social_links (
  social_id TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
  created_at INTEGER NOT NULL
);
