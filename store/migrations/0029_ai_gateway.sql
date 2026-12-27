-- Provider gateway: which AI company answered each call, and its estimated cost in millionths of a US dollar.
-- Blank provider = a call from before the gateway. NULL cost = the model's price wasn't known.
ALTER TABLE dogeai_usage ADD COLUMN provider TEXT NOT NULL DEFAULT '';
ALTER TABLE dogeai_usage ADD COLUMN cost_microusd INTEGER;
