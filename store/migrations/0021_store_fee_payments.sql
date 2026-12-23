-- On another seller's order the store fee is its own payment, to the store's wallet.
--   order : the products, shipping and tax (and the fee, when the store itself is the seller)
--   fee   : the store fee on another seller's order
ALTER TABLE payment_requests ADD COLUMN kind TEXT NOT NULL DEFAULT 'order' CHECK (kind IN ('order','fee'));
CREATE INDEX idx_payreq_order ON payment_requests(order_id, kind);
