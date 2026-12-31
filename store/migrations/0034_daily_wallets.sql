-- Spending tiers: a vault (the full group signs) and its daily wallet (one member signs; the vault tops it up to a limit).
ALTER TABLE treasuries ADD COLUMN daily_of TEXT;
ALTER TABLE treasuries ADD COLUMN daily_limit INTEGER;
ALTER TABLE treasury_invites ADD COLUMN daily_of TEXT;
ALTER TABLE treasury_invites ADD COLUMN daily_limit INTEGER;
