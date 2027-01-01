-- A ÐTag claim a shared wallet's members are still signing waits here, so it never touches the name's current owner.
-- Older rows with active=0 stay in pay_tags (going back to an earlier release still finds them); nothing reads them any more.
CREATE TABLE pay_tag_claims (
    tag TEXT NOT NULL,
    address TEXT NOT NULL,
    redeem_hex TEXT NOT NULL,
    sigs TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    PRIMARY KEY (tag, address)
);
CREATE INDEX pay_tag_claims_address ON pay_tag_claims(address);
INSERT INTO pay_tag_claims(tag, address, redeem_hex, sigs, created_at) SELECT tag, address, redeem_hex, sigs, created_at FROM pay_tags WHERE active=0 AND redeem_hex IS NOT NULL;
