# Security review — Dogecoin.Store app (v0.1, pre-staging)

Scope: the `store/` application in this repository. This is an internal review,
not a third-party audit. Get an external review before production launch.

## Non-custodial guarantees

| Guarantee | How it's enforced |
|---|---|
| The server never receives a private key or WIF | No form, API or model field accepts one. Wallet sign-in takes an address plus a *signature* only. The sign-in page tells users never to paste keys |
| No pooled customer funds | Customers pay a receiving address (house or approved seller) directly. The app has no send/withdraw capability and holds no keys |
| Payment truth comes from the chain | Orders are marked paid only by `payments.check()` reading the blockchain adapter(s). There is no client-side "paid" flag (BossOS BossPay rule) |
| Refunds are verified | An admin records the refund txid, and the app confirms on chain that it pays the approved amount to the customer's address |

## Payment integrity

* **Exact-amount matching:** every open request on an address has a unique amount (DB partial unique index `uq_payreq_open_amount`). Recently expired amounts aren't reused during the late-payment grace window.
* **Duplicate payments:** `payments(txid, vout)` is UNIQUE, so an output can pay one order, ever (tested).
* **Order manipulation:** prices, fees, shipping, tax and totals are computed server-side from the database at checkout and snapshotted into the order. Client-supplied amounts are ignored (tested).
* **Confirmation policy:** configurable (default 6). 0-conf shows as "received", not "paid".
* **Late / wrong payments:** never auto-accepted. They go to *Needs review*. An admin can attach a specific output, which is still verified on chain and can't be reused.
* **Chain outages:** reported as such. The store doesn't guess, and orders stay pending.
* **Cross-checking:** with `STORE_CHAIN_ADAPTERS=blockcypher,rpc`, an output only counts if both sources agree on its value.
* **Exchange rates:** stale rates are refused. Every converted order stores rate, source and timestamp.

## Application security

| Control | Implementation |
|---|---|
| Authentication | Email + scrypt password hash (Werkzeug). Wallet sign-in by challenge/response: `DOGE-ACTION:v1` message, random nonce, 10-minute expiry, single use (atomic `UPDATE … WHERE used_at IS NULL`), signature recovered and compared to the address |
| Sessions | Signed cookie, HttpOnly, SameSite=Lax, Secure outside development, 14-day lifetime. Session cleared on login (fixation) |
| Authorization | Roles customer < merchant < staff < admin. Staff: catalog + orders. Admin: money settings, refunds, manual payment attach, users, sellers, audit log (tested) |
| CSRF | Per-session token required on every non-GET request (form field or `X-CSRF-Token` header) (tested) |
| Rate limiting | SQLite-backed, shared across gunicorn workers: login, register, checkout, payment checks, wallet challenges, uploads (tested) |
| Headers | Strict CSP (`script-src 'self'`, no inline script or style), HSTS, X-Frame-Options DENY, nosniff, Referrer-Policy, Permissions-Policy. `no-store` on account, checkout, admin and API |
| Input validation | Addresses base58check-validated; money parsed with Decimal, then integers; lengths capped; country codes checked; open redirects blocked (tested) |
| Uploads | Admin-only, 12 MB cap, Pillow decode + verify, decompression-bomb limit, re-encoded to WebP (strips EXIF/GPS and appended payloads), content-hash filenames, served with `default-src 'none'` CSP (tested) |
| Audit log | Logins, registrations, orders, status changes, notes, refunds, payment attachments, product/category/settings changes (with before/after values), shipping, tax, FX, users, sellers |
| Secrets | Only in environment or `/etc/dogecoin-store/store.env` (600). `.gitignore` covers instance data and env files. App refuses to start in staging/production without `STORE_SECRET_KEY` |
| Dev data | `seed-dev` refuses to run in production (tested). Sample products are flagged `is_sample` |

## Known gaps (to close before production)

1. **Transactional email** isn't connected (outbox table only), so there are no password-reset emails yet.
2. **Admin MFA:** add wallet-signature or TOTP as a second factor for admin accounts.
3. **Login lockout** is IP-based only. Add per-account throttling.
4. **SQLite** is fine for launch volume. Plan the Postgres migration before multi-host writes.
5. **Merchant self-service** isn't built. Sellers are admin-managed, so there are no merchant permissions to escalate yet.
6. **Dependency scanning:** enable Dependabot / `pip-audit` in CI.
7. **External penetration test** before launch.

## BossOS findings that affect the store

See `docs/ASSESSMENT.md` §5. The store doesn't trust BossOS sessions and doesn't
call unauthenticated BossOS endpoints. Integration waits for authenticated,
authorized BossOS APIs.
