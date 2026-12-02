# Database

SQLite (WAL mode, foreign keys on) at `$STORE_DATA_DIR/store.sqlite`. The schema
is applied by versioned migrations in `store/migrations/NNNN_name.sql`, recorded in
`schema_migrations` and run automatically at start-up and by `flask init-db`.
Add a new numbered file for every change; never edit an applied migration.

**Money is always an integer:** `*_koinu` (1 DOGE = 100,000,000 koinu) or `*_cents` / `*_minor` (fiat minor units, or koinu when the row's currency is DOGE). Times are unix seconds, UTC.

## Tables

| Table | Purpose | Key rules |
|---|---|---|
| `settings` | Admin-configurable values (fee, payment window, confirmations, receiving address, …) | JSON values; defaults in `store/settings.py` |
| `users` | Customers, merchants, staff, admins | `email` and/or `wallet_address` (both unique); `role` checked; scrypt `password_hash` |
| `wallet_challenges` | One-time wallet sign-in/link messages | `nonce` PK, `expires_at`, `used_at` (single use) |
| `addresses` | Saved shipping addresses | per user |
| `categories`, `collections` | Catalog navigation, admin-managed | unique `slug` |
| `sellers` | House + approved third-party sellers | `receiving_address` per seller, `status` |
| `products` | Catalog items | `price_currency` DOGE/CAD/USD + `price_minor`; `status` draft/active/archived; `is_sample` |
| `product_variants` | Colour/size options | optional price override; `inventory` NULL = made to order |
| `product_images` | `static:` or `upload:` paths | order by `sort_order` |
| `product_collections` | many-to-many | |
| `shipping_zones`, `shipping_rates` | Admin-entered rates per zone (`*` = rest of world) | no invented rates |
| `tax_rates` | Country/region rates in basis points | admin-entered |
| `fx_rates` | Price of 1 DOGE in CAD/USD (`rate_micro`) with `source`, `fetched_at` | history kept |
| `orders` | Snapshot of the priced order | every amount itemized; FX used is stored; `public_token` for guest tracking |
| `order_items` | Snapshot of each line | title, variant, unit price in original currency and in koinu |
| `order_events` | Customer-visible timeline | status + message + actor |
| `payment_requests` | One per order | receiving `address`, unique `amount_koinu` (total + `match_code_koinu`), `op_return_text`, status, confirmations, expiry |
| `payments` | On-chain outputs matched to requests | **UNIQUE (txid, vout)**: one output pays one order |
| `refunds` | requested → approved/rejected → verified | refund `txid` unique and verified on chain |
| `audit_log` | Who did what, from where | append-only by the app |
| `rate_limits` | Fixed-window counters | shared across workers |
| `outbox_emails` | Queued notifications | sender to be connected |

## Status models

```
orders:    pending_payment → paid → processing → shipped → delivered
                  │            └──────────────→ refund_requested → refunded
                  ├→ expired → (late payment) → needs_review → paid | cancelled
                  └→ cancelled
payments:  awaiting → seen (0 < conf < required) → confirmed
               └→ expired → late (payment after window; manual review)
           manual attach: confirmed | underpaid | overpaid
```

Stock is reserved atomically when an order is placed
(`UPDATE … SET inventory = inventory - ? WHERE inventory >= ?`) and released if
the order expires or is cancelled before payment.

## Moving to Postgres

All SQL lives in `store/*.py` repository functions. SQLite-specific pieces are
`INSERT OR IGNORE/REPLACE`, `PRAGMA`s, `BEGIN IMMEDIATE`, and the partial unique
index syntax (Postgres supports it).
