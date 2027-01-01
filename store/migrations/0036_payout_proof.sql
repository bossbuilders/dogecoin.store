-- How we know a recorded payout came from the seller: 'proven' (every coin was spent by the seller's own wallet),
-- 'unproven' (real money to the earner, sender not shown to be the seller: not counted as paid), 'confirmed' (unproven, and the
-- earner says it's this payout), 'earlier' (recorded before this was checked: still counted).
ALTER TABLE split_payouts ADD COLUMN proof TEXT NOT NULL DEFAULT 'earlier';
ALTER TABLE split_payouts ADD COLUMN payer TEXT;
ALTER TABLE split_payouts ADD COLUMN confirmed_at INTEGER;
