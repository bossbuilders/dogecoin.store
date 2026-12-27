-- Which indexer program a node runs ('dawg', 'ord', or '' if it didn't say). ÐAWG isn't asked until the owner allows it.
ALTER TABLE network_nodes ADD COLUMN software TEXT NOT NULL DEFAULT '';
