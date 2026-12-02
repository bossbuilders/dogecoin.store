# Dogecoin.Store — Strategy (CEO/CTO)

Updated: 2026-12-01

## The asset

`dogecoin.store` is a category name. Anyone searching "where can I spend
Dogecoin" should land here. BossOS is the back office; Dogecoin.Store is the
front door. Our edge over a generic crypto directory: **listings are proven by
the owner's own wallet signature**, payments go **wallet to wallet** with no
processor, and businesses can graduate into the full BossOS stack (OG Wallet,
ShopBuilder, DAO, DOGExecutive).

## Positioning

- **Shoppers:** "Spend Dogecoin at real businesses." Find a place, pay from your own wallet, get a receipt.
- **Businesses:** "Take Dogecoin at your business." Free listing, no processor, no monthly fee, plus a window sticker.
- **Community:** DOGExecutive Genesis, the founding NFT of the Dogecoin.Store DAO, which governs the marketplace.

## What's live now (v3)

- Directory of businesses that take DOGE, with search and categories.
- "Pay in DOGE" checkout (QR + wallet link + on-chain check + receipt) for any wallet-verified business.
- "List my business": a plain-language, five-minute flow. The owner signs with their wallet; the listing is submitted as a pre-filled GitHub issue.
- A downloadable "Dogecoin accepted" window sticker. The same mark is the site's identity.
- DOGExecutive Genesis section (release details pending).
- Infrastructure status moved to the footer; developer details tucked into "Order details".

Deliberately *not* live: anything that takes money for Dogecoin.Store itself
(fees, NFT sales) until the legal and treasury setup is decided.

## 90-day plan

| When | Goal | Measure |
|---|---|---|
| Weeks 1–2 | Seed supply: list Boss Builders' own services and every existing Boss Builders client that will take DOGE (Taximètre drivers first) | 10 wallet-verified businesses |
| Weeks 2–4 | Sticker program: print the sticker, hand it to every listed business, and photograph each one on a real door | 10 storefront photos on the site |
| Month 2 | French version (Quebec base), city pages ("Montréal", "Québec"), share cards for each business | 50 businesses, first organic search traffic |
| Month 2 | BossOS reads receipts: `/api/dogestore/receipts/verify` + BossLedger + OG Points for first purchase | first verified receipt end-to-end |
| Month 3 | DOGExecutive Genesis release through BossOS (NFT_MINT_REQUEST + To Sign), after legal review | holders, first DAO proposal |
| Month 3 | OG Wallet pay on Dogecoin.Store (exact OP_RETURN matching), after testnet runs | per-order matching with zero ambiguity |

## Decisions needed from the owner

1. **Contact channel** for listings and Genesis questions (email or form). GitHub issues are the stopgap.
2. **Boss Builders' receiving wallet**, signed through "List my business", so the house listings can take DOGE.
3. **Genesis terms**: supply, price, what holders vote on. Get legal review before any sale.
4. **Fee policy**: recommended free listings for the first year, revisited by DAO vote.
