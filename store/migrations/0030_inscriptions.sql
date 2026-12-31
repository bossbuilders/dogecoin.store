-- One row for each inscription sent through the store, written before its first step goes out: what was agreed to, and what it paid.
-- No file names and no content: only its type and size. notice '' = no warning was needed (a DRC-20 transfer).
CREATE TABLE IF NOT EXISTS inscriptions (
  id           TEXT PRIMARY KEY,             -- the inscription's id on Dogecoin
  address      TEXT NOT NULL,                -- the wallet that made it
  notice       TEXT NOT NULL DEFAULT '',     -- which version of the warning they ticked
  notice_lang  TEXT NOT NULL DEFAULT '',     -- the language it was shown in
  content_type TEXT NOT NULL,
  bytes        INTEGER NOT NULL,
  fee_koinu    INTEGER NOT NULL,             -- the store's part
  created_at   INTEGER NOT NULL,
  sent_at      INTEGER                       -- when the last step was sent; NULL = not finished
);
CREATE INDEX IF NOT EXISTS inscriptions_made ON inscriptions(created_at);
