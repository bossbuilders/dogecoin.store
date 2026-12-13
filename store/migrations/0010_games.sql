-- DogeWorld games: one Game Pass for every game. A pass product grants N game entries (N set per product in Admin);
-- one ranked match in ANY enabled game uses one entry from each player. Casual play is free.
-- Games are rows, not code constants: Admin can switch a game (or its ranked mode) on and off, rename it and reorder it.
-- Entries are a game record only: never withdrawn, transferred or paid out. Winners earn rating and titles, not money.

ALTER TABLE products RENAME COLUMN fight_credits TO game_entries;

CREATE TABLE games (
  key TEXT PRIMARY KEY,                       -- the live server's game module: fight, chess, blocks, poker, ...
  name TEXT NOT NULL,
  tagline TEXT NOT NULL DEFAULT '',
  enabled INTEGER NOT NULL DEFAULT 1,
  ranked_enabled INTEGER NOT NULL DEFAULT 1,
  board TEXT NOT NULL DEFAULT 'rating' CHECK (board IN ('rating','score')),   -- what the leaderboard ranks by
  min_players INTEGER NOT NULL DEFAULT 2,
  max_players INTEGER NOT NULL DEFAULT 2,
  sort_order INTEGER NOT NULL DEFAULT 0,
  updated_at INTEGER NOT NULL
);
INSERT INTO games(key, name, tagline, board, min_players, max_players, sort_order, updated_at) VALUES
 ('fight',  'Doge Fight Club', 'MMA in the octagon. Jab, cross, kick, takedown.', 'rating', 2, 2, 10, CAST(strftime('%s','now') AS INTEGER)),
 ('chess',  'Doge Chess',      'Classic chess in gold and black. 10-minute clocks.', 'rating', 2, 2, 20, CAST(strftime('%s','now') AS INTEGER)),
 ('blocks', 'Doge Blocks',     'Stack falling Ð blocks. Clear lines to bury your rival.', 'score', 1, 2, 30, CAST(strftime('%s','now') AS INTEGER)),
 ('poker',  'Doge Poker',      'Texas Hold''em with free table chips. No cash value.', 'rating', 2, 6, 40, CAST(strftime('%s','now') AS INTEGER));

CREATE TABLE game_entry_ledger (
  id INTEGER PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  delta INTEGER NOT NULL,
  reason TEXT NOT NULL CHECK (reason IN ('purchase','refund','match','match_refund','grant')),
  order_id INTEGER REFERENCES orders(id) ON DELETE SET NULL,
  match_id INTEGER REFERENCES matches(id) ON DELETE SET NULL,
  created_at INTEGER NOT NULL
);
CREATE INDEX idx_game_entry_user ON game_entry_ledger(user_id);

CREATE TABLE matches (
  id INTEGER PRIMARY KEY,
  public_id TEXT NOT NULL UNIQUE,
  game TEXT NOT NULL REFERENCES games(key),
  ranked INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'started' CHECK (status IN ('started','finished','void')),
  method TEXT NOT NULL DEFAULT '',
  detail TEXT NOT NULL DEFAULT '{}',
  started_at INTEGER NOT NULL,
  ended_at INTEGER
);
CREATE INDEX idx_matches_game ON matches(game, started_at);

CREATE TABLE match_players (
  match_id INTEGER NOT NULL REFERENCES matches(id) ON DELETE CASCADE,
  seat INTEGER NOT NULL,
  user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,     -- NULL = DogeAI
  place INTEGER,                                               -- 1 = winner; equal places = draw
  score INTEGER,
  PRIMARY KEY (match_id, seat)
);
CREATE INDEX idx_match_players_user ON match_players(user_id);

CREATE TABLE game_stats (
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  game TEXT NOT NULL REFERENCES games(key),
  played INTEGER NOT NULL DEFAULT 0,
  wins INTEGER NOT NULL DEFAULT 0,
  losses INTEGER NOT NULL DEFAULT 0,
  draws INTEGER NOT NULL DEFAULT 0,
  kos INTEGER NOT NULL DEFAULT 0,
  rating INTEGER NOT NULL DEFAULT 1000,
  streak INTEGER NOT NULL DEFAULT 0,
  best_streak INTEGER NOT NULL DEFAULT 0,
  best_score INTEGER NOT NULL DEFAULT 0,
  updated_at INTEGER NOT NULL,
  PRIMARY KEY (user_id, game)
);
CREATE INDEX idx_game_stats_board ON game_stats(game, rating);

-- Carry over Fight Club history from 0009.
INSERT INTO matches(public_id, game, ranked, status, method, detail, started_at, ended_at)
SELECT public_id, 'fight', ranked, status, method, detail, started_at, ended_at FROM fights;
INSERT INTO match_players(match_id, seat, user_id, place)
SELECT m.id, 0, f.a_user_id, CASE WHEN f.status<>'finished' THEN NULL WHEN f.winner_user_id IS NULL THEN 1 WHEN f.winner_user_id=f.a_user_id THEN 1 ELSE 2 END
FROM fights f JOIN matches m ON m.public_id=f.public_id;
INSERT INTO match_players(match_id, seat, user_id, place)
SELECT m.id, 1, f.b_user_id, CASE WHEN f.status<>'finished' THEN NULL WHEN f.winner_user_id IS NULL THEN 1 WHEN f.winner_user_id=f.b_user_id THEN 1 ELSE 2 END
FROM fights f JOIN matches m ON m.public_id=f.public_id;
INSERT INTO game_stats(user_id, game, played, wins, losses, draws, kos, rating, streak, best_streak, updated_at)
SELECT user_id, 'fight', wins+losses+draws, wins, losses, draws, kos, rating, streak, best_streak, updated_at FROM fighter_stats;
INSERT INTO game_entry_ledger(user_id, delta, reason, order_id, match_id, created_at)
SELECT l.user_id, l.delta, CASE l.reason WHEN 'fight' THEN 'match' WHEN 'fight_refund' THEN 'match_refund' ELSE l.reason END,
       l.order_id, (SELECT m.id FROM fights f JOIN matches m ON m.public_id=f.public_id WHERE f.id=l.fight_id), l.created_at
FROM fight_credit_ledger l ORDER BY l.id;

-- The Fight Pass becomes the Game Pass (only if the owner hasn't renamed it).
UPDATE products SET title='DogeWorld Game Pass (10 entries)', subtitle='DogeWorld · All games',
 description='Ten ranked entries for any DogeWorld game: Doge Fight Club, Doge Chess, Doge Blocks, Doge Poker and every game we add. '
 || 'Each ranked match uses one entry. Casual play is always free. Wins earn ratings, streaks and titles: there are no cash prizes, '
 || 'and poker chips are free table chips with no value. Entries are game credits on your DogeWorld account: they can''t be '
 || 'withdrawn, sold or transferred, and used entries aren''t refundable.'
WHERE slug='fight-pass-10' AND title='Doge Fight Club Fight Pass (10 fights)';
