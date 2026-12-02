# ÐTags on Dogecoin.Store

A ÐTag is a Dogecoin QR code for one product or service. It has its own receiving
address and a signed split policy. Customers pay the address, and stakeholders are paid
from it. Everything is checked against the public blockchain.

**Design constraints:** no changes to BossOS, no server, no custody, no database.

## How it fits together

| Piece | Where | Notes |
|---|---|---|
| Catalog of ÐTags | `data/catalog.json` (v3) in this repo | Published by merging a reviewed PR/issue. Validated in CI |
| Signatures | OG Wallet **Sign Message** (`bossbuilders.ca/wallet/hub#wallet-sign`) or any Dogecoin wallet | `DOGE-ACTION:v1` messages, the same format BossOS uses. Users paste the message and paste back the signature |
| Payments | Any Dogecoin wallet; OG Wallet **Send** (`#wallet-send`) | Straight to the ÐTag's address (BIP21 QR) |
| Sales, shares, payouts | Read from the blockchain in the browser (BlockCypher public API) | `assets/ledger.js`, pure and tested |
| Hosting | GitHub Pages | Static. Works when BossOS is offline |

BossOS isn't modified and isn't required. Links to OG Wallet's screens are plain
navigation. Dogecoin.Store doesn't call BossOS APIs, because BossOS doesn't send
cross-site (CORS) headers and its To Sign create endpoint is unauthenticated.

## Signed records

Every ÐTag has three kinds of signatures:

1. **Listing:** `dtag.listing.publish`, signed by the ÐTag's own address. Covers id, address, business, category, kind, title, description, price, url and image.
2. **Split version:** `dtag.policy.publish`, signed by the ÐTag's address. Covers tag id, address, version, `effective_from` and every allocation (name, role, address, basis points; must total 10000).
3. **Acceptance:** `dtag.split.accept`, signed by each stakeholder's own address. Covers tag id, tag address, version, their basis points, and `policy_hash` = sha256d(canonical policy JSON).

The ÐTag ID is `DSTAG-` plus base32(sha256(address))[:8]. It's derived from the address, so it can't be reassigned, and it can't collide with BossOS's own `DTAG-000001` sequence.

The same checks run in the browser (`assets/verify.js`) and in CI
(`scripts/validate_catalog.py`). Both were cross-tested with signatures produced by
BossOS's own OG Wallet signer (`static/js/dogekey/signing.js`, unchanged); see
`tests/fixtures/dtag_signed_by_ogwallet.json`.

## Ledger rules

* **Sale:** any transaction paying the ÐTag's address that doesn't spend from it.
* **Split used:** the latest fully accepted version whose start ≤ sale time. A version starts at `max(effective_from, last acceptance timestamp)`, so a split never applies before everyone agreed. Past sales keep their version.
* **Shares:** integer koinu, `value × bps / 10000`, with the rounding remainder going to the first allocation (the business).
* **Payout:** any output from the ÐTag's address to a stakeholder address. Other spends are shown separately and never counted as payouts.
* **Owed:** confirmed earned minus paid (never negative; overpayment shows as "prepaid").
* Sales before any active split, and the business's own share, stay in the ÐTag's wallet.

## Publishing a ÐTag

1. The business fills in **Create a ÐTag** and signs both messages with the ÐTag's address.
2. Each stakeholder opens their acceptance link, signs, and returns the code.
3. **Send to Dogecoin.Store** opens a pre-filled GitHub issue with the ÐTag file.
4. A maintainer adds it to `data/catalog.json` in a PR. CI verifies every signature and blocks anything invalid. Merging deploys it.

## Known limits

* Payment matching on the ÐTag page uses the exact amount after the page opened, or a transaction ID. With fixed prices, two simultaneous buyers can see the same payment. The business's own view (the trace) is always exact.
* The browser reads at most 300 recent transactions per ÐTag (BlockCypher paging and rate limits).
* Settling stakeholders is one OG Wallet payment per person, because OG Wallet's Send screen has one recipient.
* Publishing goes through GitHub review. A self-serve publish flow would need a server.
