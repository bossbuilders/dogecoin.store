-- OG Wallet To Sign request linked to a wallet challenge
ALTER TABLE wallet_challenges ADD COLUMN ogw_request_id TEXT;
