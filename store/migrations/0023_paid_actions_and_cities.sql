-- Platform fees for actions (found a city, build, place): the user's ÐWallet pays the fee address with an OP_RETURN
-- "DSF:<token>". The store sees the transaction when ÐWallet sends it, marks the fee paid, then runs the action once.
CREATE TABLE action_fees (
  id INTEGER PRIMARY KEY,
  token TEXT NOT NULL UNIQUE,
  kind TEXT NOT NULL,
  user_id INTEGER NOT NULL REFERENCES users(id),
  payload TEXT NOT NULL,
  fee_koinu INTEGER NOT NULL,
  address TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','paid','used')),
  txid TEXT,
  created_at INTEGER NOT NULL,
  paid_at INTEGER,
  used_at INTEGER
);
CREATE INDEX action_fees_user ON action_fees(user_id, created_at);

-- DogeWorld cities. A city is founded once; only its founder's address can drop land parcels for it.
-- 'doge-city' belongs to the house (admins).
CREATE TABLE cities (
  id INTEGER PRIMARY KEY,
  slug TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  founder_address TEXT,
  founder_user_id INTEGER REFERENCES users(id),
  is_house INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','hidden')),
  fee_txid TEXT,
  snapshot_iid TEXT,
  created_at INTEGER NOT NULL
);
INSERT INTO cities(slug, name, description, is_house, created_at)
VALUES ('doge-city', 'Doge City', 'The first city in DogeWorld.', 1, CAST(strftime('%s','now') AS INTEGER));
