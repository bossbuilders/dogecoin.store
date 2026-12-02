# Dogecoin.Store — BossOS Fallback Marketplace

Status: v2 built (BossOS-native signed listings + BossPay intents). Phases 3–5 proposed.
Updated: 2026-12-01

## 1. Why

BossOS (`bossbuilders-source`) is one Flask app (gunicorn on 127.0.0.1:5050)
with about 40 blueprints, SQLite/JSON under `data/`, and a local Dogecoin Core
node. If that box, its node or its disk goes down, everything goes with it.
The ROADMAP's own goal is that *Dogecoin.Store is not dependent on one server,
one node, one host, or one operator.*

Dogecoin.Store is the part of BossOS that can't go down: a static site with no
server, no database and no keys, which still **speaks BossOS's protocols**, so
whatever happens on it can be verified and recorded by BossOS later.

## 2. How Dogecoin.Store uses BossOS

The guiding rules come from `NewFeaturesReadMe.md`: reuse, connect, compose; private keys stay
client-side; payments go through Payment Intents; OP_RETURN proofs use `ACTION|H:<hash>`.

| BossOS building block | Where it lives in BossOS | How Dogecoin.Store uses it |
|---|---|---|
| **DogeKey / OG Wallet signing** | `static/js/dogekey/signing.js` | Merchants sign their listing with their own wallet. Tested by running BossOS's `signDogeMessage` **unchanged** in Chrome and verifying the result here. |
| **DOGE-ACTION:v1** | `utils/doge_action_auth.py` `build_action_message` | Listing = `DOGE-ACTION:v1\n{canonical JSON}` with action `marketplace.listing.publish`; byte-identical builders in `assets/verify.js` and `scripts/doge_crypto.py`. |
| **Vendored crypto** | `static/js/vendor/noble-secp256k1.esm.js`, `ripemd160.js` | Copied unchanged to `assets/vendor/` for in-browser signature recovery. |
| **BossPay Payment Intents** | `static/js/pay.bind.js`, intent shape in NewFeaturesReadMe | Every checkout builds a BUY or TIP intent with the same fields (`amount_doge`, `amount_sats`, `recipient_address`, `op_return_text`, `resume_body_key`, `metadata`). |
| **OP_RETURN proofs** | `ACTION|H:<hash>` rule | `BUY|H:<sha256d(order)>` / `TIP|H:…` (70 bytes, under the 80-byte limit). |
| **ShopBuilder DogEnterprise** | `utils/shopbuilder_store.py`, `shopbuilder_foundations.py` | Catalog merchants carry `enterprise_id`, `controller_address` and `foundation{dogenterprise_nft_id, dogexecutive_nft_id, dao_id}`. Controller (signer) is kept separate from the pay-to address, matching ShopBuilder's "controller ≠ owner" rule. |
| **DOGExecutive / DAO treasuries** | NewFeaturesReadMe §26, multisig P2SH | Pay-to may be a `9…`/`A…` P2SH treasury; validation accepts both 0x1e and 0x16. |
| **ÐTag resolver** | `routes/dtag_routes.py` `/tag/<DTAG-…>` | Listings with a `dtag` link to BossOS when it's online. |
| **DogeExplorer** | `routes/dogemints_routes.py` `/explorer/nft/<id>` | NFT listings with an `nft_id` link to the explorer when BossOS is online. |
| **Health probe** | `app.py` `/healthz` | Status banner: BossOS online, or fallback mode. |
| **Brand** | `static/css/brand.css`, `static/img/dogexecutive*.png` | Same palette and DOGExecutive art. |

## 3. What's built

**Shoppers**
- A marketplace with search and categories. Each card shows whether the listing is signed by the owner wallet, unsigned, or has an invalid signature.
- **Invalid signature → payments blocked.** If anyone edits a signed listing (price, pay-to address, name) without re-signing, the page refuses to take payment.
- Pay by QR / `dogecoin:` link from any wallet. The page shows the BossPay proof and can copy the full payment intent.
- An on-chain payment check (recipient + exact amount + time window), then a downloadable **v2 receipt** containing order, order hash, payment intent and txid.
- A tip jar per merchant (`TIP` intent).

**Merchants**
- "List your business": fill in the form → the page builds the exact DOGE-ACTION:v1 message → sign it in OG Wallet or Dogecoin Core (`signmessage`) → paste the signature → the page verifies it and outputs the catalog entry.

**Pipeline**
- `scripts/validate_catalog.py` fails the deploy on bad addresses, ids, prices or **invalid signatures**, and warns on unsigned listings that take payment.
- `tests/test_doge_crypto.py` replays a signature made by BossOS's OG Wallet signer, so CI breaks if the message format ever drifts.
- `.github/workflows/pages.yml` runs the tests, validates the catalog, then deploys only the public files.

### Verified
- BossOS `signing.js` → Dogecoin.Store JS verifier and Python verifier: pass for 3 keys, including Unicode names.
- Tampered price, address, name or controller: rejected in both.
- Pure-Python RIPEMD-160 fallback matches OpenSSL (GitHub runners may lack ripemd160).
- Payment intent / QR / proof rendering tested in Chrome on desktop and mobile; no console errors.

### Known limits
- **External wallets can't add OP_RETURN**, so QR payments are matched by exact amount. Two buyers paying the same amount in the same window can't be told apart. Fixed in Phase 4 (wallet pay) or with per-order addresses.
- The listing signature isn't time-limited. BossOS's 300-second TTL is for live actions, and a listing is a standing attestation. Re-signing replaces it.
- `marketplace.listing.publish` is not yet in `utils/bossos/action_registry.py`. NewFeaturesReadMe allows "a signed marketplace intent", but BossOS should register it (Phase 3) before its executor relies on it.
- The health probe can't see a 502 behind CORS (see Phase 3).

## 4. Next phases

### Phase 3 — BossOS reads Dogecoin.Store (small BossOS patch, follow NewFeaturesReadMe §18 backups)
- Register `marketplace.listing.publish` (requires_signature, permission tied to the ShopBuilder controller).
- `POST /api/dogestore/receipts/verify`: reuse `utils/bossos/doge_tx_verify.py` to check txid → recipient → amount (and OP_RETURN when present), reject reused txids, record a BossLedger event, then fulfil (NFT via existing `NFT_MINT_REQUEST` + To Sign; OG Points via `DOGEQUEST_COMPLETE`).
- ShopBuilder exports signed enterprises into `data/catalog.json` (PR to this repo), so the fallback catalog always matches BossOS.
- `/healthz`: add `Access-Control-Allow-Origin: https://dogecoin.store`.

### Phase 4 — OG Wallet pay without BossOS
Load DogeKey (`dogekey.js`, `signing.js`) and the **protected** `tx-lite.js` unchanged. Feed BossPay's UTXO/broadcast steps from public APIs instead of `/api/tx/utxos` and `/api/tx/broadcast`. Users import their encrypted OG Wallet backup (wallet storage is per-site, so BossOS's wallet isn't visible on dogecoin.store). Payments then carry the real `BUY|H:` OP_RETURN and match exactly. This moves money, so it needs testnet runs and review against the frozen-infrastructure rules before shipping.

### Phase 5 — No single host
- IPFS pin of every deploy plus DNSLink.
- Second explorer API with agreement check.
- Automatic failover: nginx `error_page 502 503 504` → `https://dogecoin.store/?from=bossos`, or a DNS health check.

## 5. Findings from the BossOS review (bossbuilders-source, not changed)

1. **`app.py` `auto_anchor`** calls `anchor_metadata_to_dogecoin(wallet_wif, note)`, but the function takes one argument. It raises `TypeError` every time and is silently printed. It also expects a WIF on the server, against the "keys never leave DogeKey" rule.
2. **Two DogeAction formats**: `utils/doge_action.py` builds `"DogeAction:v1:" + json` (fields nested under `payload`), while `utils/doge_action_auth.py` builds `"DOGE-ACTION:v1\n" + json` (payload flattened). Signatures from one won't verify in the other. Pick one; Dogecoin.Store follows `doge_action_auth.py` (the documented protocol).
3. **`utils/doge_signing.py` fallback** hashes with `\x18` prefix length (the correct value is `\x19`, which is what OG Wallet uses) and returns False whenever `dogecoin-cli` is missing. Signed actions silently fail if the node binary isn't present. A pure-Python verifier like `scripts/doge_crypto.py` here would remove that dependency.
4. **`pay.bind.js` `BossPay.payFeeBump`** hard-codes one parent txid, owner address and input amount inside the reusable payment library. This looks like a one-off recovery tool; move it out of the shared file.
5. **`routes/trade_routes.py`** (`/marketplace`) accepts unsigned listings for any `seller` and simulates buys. It isn't registered in `app.py`, and should be retired in favour of signed listings.
6. Single point of failure: one gunicorn, local SQLite/JSON, local node cookie auth, in-memory rate limiter. That's why this fallback exists.

## 6. Going live

1. Merge the PR into `main`.
2. GitHub → Settings → Pages → Source: **GitHub Actions** (private repos need a paid plan; otherwise make the repo public. It contains no secrets).
3. DNS for `dogecoin.store`:
   - A `@` → 185.199.108.153, 185.199.109.153, 185.199.110.153, 185.199.111.153
   - AAAA `@` → 2606:50c0:8000::153, 2606:50c0:8001::153, 2606:50c0:8002::153, 2606:50c0:8003::153
   - CNAME `www` → bossbuilders.github.io
4. Pages → Custom domain `dogecoin.store` → Enforce HTTPS.
5. For each merchant: fill in "List your business" with the real controller wallet, sign, and put the output in `data/catalog.json`.
