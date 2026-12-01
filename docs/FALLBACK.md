# Dogecoin.Store — BossOS Fallback Design

Status: v1 built (static marketplace). Phases 2–4 proposed.
Date: 2026-12-01

## 1. Why a fallback

BossOS (`bossbuilders-source`) is one Flask app (gunicorn on 127.0.0.1:5050)
with ~40 blueprints, SQLite/JSON files under `data/`, and a local Dogecoin Core
node over RPC. If that box, its node or its disk goes down, every module goes
down with it: wallet, NFTs, DAO, ShopBuilder, Live, ÐHost.

The ROADMAP already says the goal: *"Dogecoin.Store is not dependent on one
server, one node, one host, or one operator."* Dogecoin.Store becomes the part
of the ecosystem that can't go down, because it has nothing to go down: no
server, no database, no keys.

## 2. Principles

1. **Static only.** HTML/CSS/JS + JSON on GitHub Pages (later mirrored to IPFS).
2. **Non-custodial.** Buyers pay merchants' own addresses. No WIF, seed or
   wallet blob ever touches Dogecoin.Store.
3. **Chain is the database.** Payment confirmation is read from the public
   Dogecoin blockchain; receipts carry the txid.
4. **BossOS reconciles later.** Anything that needs BossOS (NFT minting, DAO
   votes, OG Points) is recorded as a receipt and fulfilled when BossOS is back.
5. **Reuse BossOS conventions** (brand, DOGExecutive assets, DOGE-ACTION
   signing format) so the two sides feel like one product.

## 3. v1 — what's built (this repo)

| Piece | File | Notes |
|---|---|---|
| Marketplace UI | `index.html`, `assets/app.js`, `assets/style.css` | Search, categories, merchant cards, DOGExecutive NFT card |
| Catalog | `data/catalog.json` | Merchants, listings, receiving addresses, explorer config |
| Payment | `app.js` | BIP21-style `dogecoin:` URI + QR (vendored qrcode-generator, MIT), order ref `DS-XXXXXXXX` |
| Payment check | `app.js` | Reads BlockCypher public API, matches exact amount received after checkout opened |
| Receipt | `app.js` | Downloadable JSON: ref, merchant, item, amount, txid |
| BossOS status | `app.js` | Probes `https://bossbuilders.ca/healthz`; banner switches between "online" and "fallback mode" |
| Merchant onboarding | `index.html#merchants` | Generates a catalog entry; validates the address checksum in-browser |
| CI | `scripts/validate_catalog.py`, `.github/workflows/pages.yml` | Rejects bad addresses/prices before deploy |
| Security | CSP meta tag | `script-src 'self'`, connect only to explorer + bossbuilders.ca |

**To turn payments on:** put each merchant's Dogecoin address into
`data/catalog.json` (`address`) and optionally a `price_doge`. CI validates it.

### Known v1 limits
- Two buyers paying the identical amount at the same time can't be told apart
  by amount alone. Phase 2 fixes this with per-order addresses.
- Health probe: `/healthz` has no CORS header, so the page can only tell
  "host answered" vs "host unreachable". A 502 from nginx counts as answered.
  Fix: in BossOS, add `Access-Control-Allow-Origin: https://dogecoin.store`
  to `/healthz` only.
- Relies on one public explorer API. Phase 2 adds a second.

## 4. Proposed phases

### Phase 2 — Trustless orders (2–3 weeks)
- **Per-order addresses** from merchant xpub (watch-only, derived client-side)
  so every order has its own address. Removes amount collisions.
- **Signed catalog entries:** merchant signs the canonical listing JSON with
  their Dogecoin key (`signmessage`, same as DOGE-ACTION:v1). CI verifies with
  secp256k1 recovery; the UI shows "signed by address owner".
- **Explorer redundancy:** BlockCypher + Blockchair, majority result.
- **IPFS mirror:** CI pins `_site` to IPFS and records the CID; publish
  `dogecoin.store` DNSLink so the site survives GitHub too.

### Phase 3 — BossOS reconciliation (1–2 weeks, touches BossOS)
- New BossOS endpoint `POST /api/dogestore/receipts/import`: takes receipt
  JSON, verifies txid/amount/address against the local node
  (`utils/bossos/doge_tx_verify.py` already does this), writes a BossLedger
  event, and triggers fulfilment (NFT mint via existing To Sign, OG Points).
- BossOS publishes `catalog.json` to this repo on change (ShopBuilder
  enterprises → merchants), so the fallback catalog is never stale.
- Add CORS on `/healthz` (above).

### Phase 4 — Automatic failover
- DNS/CDN health check (e.g. Cloudflare load balancer or a 1-minute uptime
  monitor) on `bossbuilders.ca/healthz`.
- Nginx on the BossOS box:
  `error_page 502 503 504 = @dogestore;` →
  `location @dogestore { return 302 https://dogecoin.store/?from=bossos; }`
  so `/shop` traffic lands on the fallback when gunicorn dies.
- `bossbuilders.ca/shop` links to Dogecoin.Store as the marketplace of record.

## 5. Findings from the BossOS review (to fix in bossbuilders-source)

1. `app.py` `auto_anchor` calls `anchor_metadata_to_dogecoin(wallet_wif, note)`
   but `utils/anchor_utils.py` defines `anchor_metadata_to_dogecoin(note)`.
   Every anchor attempt raises `TypeError` and is silently printed. It also
   expects a WIF on the response object, which conflicts with the
   "keys never leave the browser" principle. Recommend removing it or moving
   anchoring behind To Sign.
2. `routes/trade_routes.py` (`/marketplace`) lets anyone list with any
   `seller` address, no signature, and `buy` only simulates. It isn't
   registered in `app.py`. Retire it in favour of this design.
3. Single point of failure: one gunicorn (2 workers), local SQLite/JSON,
   local Dogecoin Core cookie auth, in-memory rate limiter. That's fine for one
   box but is exactly why the fallback is needed.

## 6. Going live checklist

1. Merge `fallback-v1` into `main`.
2. GitHub → Settings → Pages → Source: **GitHub Actions**. (Private repos need
   a paid plan; otherwise make the repo public. It contains no secrets.)
3. DNS for `dogecoin.store`:
   - A `@` → 185.199.108.153, 185.199.109.153, 185.199.110.153, 185.199.111.153
   - AAAA `@` → 2606:50c0:8000::153, 2606:50c0:8001::153, 2606:50c0:8002::153, 2606:50c0:8003::153
   - CNAME `www` → bossbuilders.github.io
4. Pages → Custom domain `dogecoin.store` → Enforce HTTPS.
5. Add real merchant addresses to `data/catalog.json`.
