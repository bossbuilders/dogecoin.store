-- DogeAI: the CEO's AI executive. Conversations, editable memory, proposed tasks that need approval,
-- and token usage. DogeAI can read business data and propose; it cannot spend, publish, or change
-- production on its own (see store/dogeai.py).

CREATE TABLE dogeai_messages (
  id INTEGER PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  channel TEXT NOT NULL CHECK (channel IN ('console','world')),
  role TEXT NOT NULL CHECK (role IN ('user','assistant')),
  content TEXT NOT NULL,
  created_at INTEGER NOT NULL
);
CREATE INDEX idx_dogeai_messages_user ON dogeai_messages(user_id, id);

CREATE TABLE dogeai_memory (
  id INTEGER PRIMARY KEY,
  kind TEXT NOT NULL CHECK (kind IN ('objective','decision','policy','note')),
  text TEXT NOT NULL,
  source TEXT NOT NULL CHECK (source IN ('ceo','dogeai')),
  created_by INTEGER REFERENCES users(id),
  archived INTEGER NOT NULL DEFAULT 0,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL
);

CREATE TABLE dogeai_tasks (
  id INTEGER PRIMARY KEY,
  title TEXT NOT NULL,
  why TEXT NOT NULL DEFAULT '',
  plan TEXT NOT NULL DEFAULT '',
  area TEXT NOT NULL DEFAULT 'business' CHECK (area IN ('business','commerce','marketing','content','development','dogeworld','finance','other')),
  status TEXT NOT NULL DEFAULT 'proposed' CHECK (status IN ('proposed','approved','rejected','in_progress','done','cancelled')),
  proposed_by TEXT NOT NULL CHECK (proposed_by IN ('ceo','dogeai')),
  decided_by INTEGER REFERENCES users(id),
  decided_at INTEGER,
  result TEXT NOT NULL DEFAULT '',
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL
);
CREATE INDEX idx_dogeai_tasks_status ON dogeai_tasks(status, created_at);

CREATE TABLE dogeai_usage (
  id INTEGER PRIMARY KEY,
  at INTEGER NOT NULL,
  user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
  mode TEXT NOT NULL CHECK (mode IN ('executive','guide')),
  model TEXT NOT NULL,
  input_tokens INTEGER NOT NULL DEFAULT 0,
  output_tokens INTEGER NOT NULL DEFAULT 0,
  tool_calls INTEGER NOT NULL DEFAULT 0,
  ok INTEGER NOT NULL DEFAULT 1,
  error TEXT NOT NULL DEFAULT ''
);
CREATE INDEX idx_dogeai_usage_at ON dogeai_usage(at);
