# Dogecoin.Store — Phase 0 Assessment & Development Plan

Date: 2026-12-02
Scope: inspection of `bossbuilders/bossbuilders-source` (BossOS, read-only, commit `930195e`)
and `bossbuilders/dogecoin.store`, against the Dogecoin.Store product brief.

Nothing in BossOS was modified. The BossOS changes recommended below need explicit
authorization before anyone makes them.

---

## 1. Existing architecture (BossOS)

| Area | What exists | Notes |
|---|---|---|
| App | One Flask app (`app.py`), about 40 blueprints, gunicorn on 127.0.0.1:5050 | `flask_limiter` is used |
| Data | Many separate SQLite files (`enterprises.sqlite`, `dquests.sqlite`, `dlink.sqlite`, `signed_actions.sqlite`, `live.sqlite`, …) under `/mnt/dogestoredata/dstore/data` | **"dstore" is BossOS's own install root.** Dogecoin.Store must use different paths and names to avoid confusion |
| Chain | Local Dogecoin Core over RPC (`utils/doge_rpc.py`), `/tx/utxos`, `/tx/broadcast` relay, `utils/bossos/doge_tx_verify.py` | Relay is non-custodial (raw signed hex only) |
| OG Wallet | Browser wallet product on bossbuilders.ca: `og_wallet_screens.js`, hub, **To Sign** inbox (`/wallet/to-sign`, `/api/signed-actions/*`), BossPay (`pay.bind.js`) | Signs and broadcasts locally in the browser |
| DogeKey | Key/signing engine used by OG Wallet: `static/js/dogekey/` (`dogekey.js`, `signing.js`, protected `tx-lite.js`, `multisig.js`) | A separate product. The store doesn't merge or replace either one |
| Signed actions | `DOGE-ACTION:v1` (`utils/doge_action_auth.py`), action registry + executor, nonce DB | A second, incompatible format exists in `utils/doge_action.py` |
| BossPay | Payment Intent shape + `BossPay.openIntent()` (JS, BossOS pages only) | No URL or API for opening an intent from another site |
| ShopBuilder | DogEnterprise records (`enterprises.sqlite`), foundations (DOGEnterprise/DOGExecutive/DAO) | No products, cart, orders or inventory |
| ÐTag / ÐQuests / ÐLink / WorldDAO / OG Points | Each has its own store + routes | Server-side APIs, same-origin |
| Auth | Wallet-signature verification helpers; admin login through signed action → `session["bossos_admin_wallet"]` | See security findings |
| Design | `static/css/brand.css`: `--bg:#0b0b0b`, `--gold:#f5c242`, `--gold-2:#c89d1f`, system fonts | Black-and-gold identity |
| Deploy | `deploy/gunicorn.service.example`, no Docker, no staging config | Single server |
| Tests | DGit, DogeWorld, multisig, DogeAI lab | None for payments or commerce |

## 2. What Dogecoin.Store can reuse

| Reuse | How |
|---|---|
| **Stack:** Flask + Jinja + SQLite + gunicorn | Same stack, so the same team and servers can run it. Runs as its own app |
| **Brand tokens** from `brand.css` | Same black, gold and gold-2 values; premium type added on top |
| **Dogecoin message verification** (Dogecoin Core / OG Wallet format) | Already ported and tested in `scripts/doge_crypto.py` against OG Wallet's real signer |
| **`DOGE-ACTION:v1` message format** | Wallet sign-in and admin authorization use the same format, so OG Wallet signatures verify |
| **BossPay Payment Intent shape + `ACTION|H:<hash>` OP_RETURN proofs** | Store payment requests use the same shape, so BossOS can verify them later |
| **Non-custodial rules** (NewFeaturesReadMe §13, BossPay "Private Key Rule") | Adopted as hard rules: the server never receives a WIF or private key |
| **Tx verification approach** (`doge_tx_verify.py`: txid → recipient → amount → reuse) | Re-implemented behind a chain-adapter interface (own node *or* public explorer), so the store works when BossOS is down |
| **Static fallback site** already live on dogecoin.store | Kept as the public fallback until a production release of the app is approved |

## 3. What must be built (no existing equivalent)

Product catalog, variants, inventory · cart · checkout · orders · customer accounts ·
guest checkout · order tracking · pricing engine (DOGE/CAD/display currencies,
configurable ecosystem fee, tax, discounts) · payment requests with expiry ·
unique-amount payment matching · confirmation policy · duplicate-payment protection ·
refund workflow · shipping zones/rates · fulfillment provider abstraction ·
custom merchandise studio (uploads, mockups, print areas) · merchant accounts ·
admin dashboard with RBAC + audit log · CSRF · rate limiting · secure uploads ·
backups · multi-host deployment configs · automated tests.

## 4. What needs additional services or decisions (not invented)

| Need | Why | Options |
|---|---|---|
| **OG Wallet checkout from dogecoin.store** | OG Wallet keys live on bossbuilders.ca (per-origin storage), and no cross-site intent API exists | **Recommended BossOS change (needs authorization):** an authenticated `store.order.pay` action. The store creates it server-to-server, the customer approves it in OG Wallet To Sign, OG Wallet pays with a `BUY|H:` OP_RETURN, and the store verifies on chain. Until then, OG Wallet users pay by QR/address like any other wallet |
| **Blockchain data** | Payment verification | (a) own Dogecoin Core node (preferred; BossOS already runs one), (b) public explorer API (BlockCypher is wired as the default adapter), (c) both, cross-checked |
| **DOGE/CAD exchange rate** | CAD pricing, display currencies | BossOS has no price feed. Adapters: *manual* (admin-entered, timestamped, the default) and a CoinGecko adapter (enable only after reviewing their terms) |
| **Print-on-demand / local printers** | Custom merch fulfillment | No supplier chosen. Built as adapters (`manual` first). Printful/Printify-style APIs and Walmart/Target sourcing need accounts, contracts and API approval |
| **Shipping rates & tracking** | International shipping | Rates are admin-entered per zone (none invented). Carrier APIs (Canada Post, UPS, …) need business accounts |
| **Sales tax** | CAD sales (GST/QST/HST) | Configurable tax table. Registration status and rates need an accountant's sign-off |
| **Transactional email** | Order confirmations, password resets | Needs an SMTP provider. Until then, an order-lookup link plus an outbox table |
| **Legal** | Terms, refunds policy, privacy, DOGExecutive / ecosystem rewards | No compliance claims made. Needs legal review |

## 5. Security findings in BossOS (report only, nothing changed)

1. **Unsigned session identity.** `/wallet/hub?address=X` writes `session["wallet_address"]=X` without a signature, and `contact_routes`, `nft_routes`, `activity_routes`, `vault_routes` and `game_routes` read it. Anyone can act as any address in those routes.
2. **Unauthenticated To Sign requests.** `POST /api/signed-actions/create` takes any `action_type`, `title`, `message`, `requested_address` and `return_url` from anyone. That allows phishing (a convincing request pushed into someone's OG Wallet inbox) and open redirects.
3. **Replayable login.** `routes/dogecoin_login.py /authenticate` verifies any caller-supplied message with no nonce or expiry. `auth_routes` keeps challenges in process memory and issues no session.
4. **Server-side DAO wallet files** (`utils/dao_wallet_manager.py`, `/mnt/secrets/wallets`) conflict with the non-custodial model and should be reviewed.
5. Previously reported: `auto_anchor` signature bug; two DogeAction formats; the `doge_signing.py` fallback uses the `\x18` prefix byte (correct: `\x19`); the hard-coded `payFeeBump` in `pay.bind.js`; the unsigned `/marketplace` routes.

**Consequence for the store:** it does **not** share BossOS sessions. It has its own
authentication (email/password and challenge-based wallet sign-in) and only
calls BossOS server-to-server through explicit, authenticated integration
endpoints once those exist.

## 6. Target architecture

```
                 ┌────────────────────────── Dogecoin.Store app (Flask) ─────────────────────────┐
 Browser ──HTTPS─┤ storefront · cart · checkout · account · studio · merchant · admin · /api/v1   │
                 │   services: pricing · payments · chain adapters · fx · shipping · fulfillment │
                 │   security: CSRF · RBAC · rate limit · audit log · upload sanitizing          │
                 │   store.sqlite (WAL)  +  instance/uploads                                     │
                 └──────┬──────────────────────┬──────────────────────┬─────────────────────────┘
                        │ RPC (optional)       │ HTTPS (optional)     │ HTTPS (optional, later)
                 own Dogecoin node      public explorer API     BossOS integration API
                                                                (OG Wallet To Sign, ÐTag, ÐQuests, BossPay)
 Static fallback (GitHub Pages) stays live if the app host is down.
```

* **Independent:** no runtime dependency on bossbuilders.ca. Ecosystem calls are optional adapters with timeouts.
* **Non-custodial:** customers pay the store's or merchant's receiving address from their own wallet. The server stores addresses, txids and proofs, never keys.
* **Money math:** integers only (koinu for DOGE, cents for CAD); `Decimal` at the edges. Order totals are snapshotted server-side and the client never sends prices.
* **Portable data:** SQLite with versioned SQL migrations behind a small repository layer, so a Postgres move later is contained.
* **Environments:** `development` / `staging` / `production` selected by `STORE_ENV`. Secrets come only from env vars or an untracked `instance/` config.

## 7. Phased plan and status

| Phase | Scope | Status |
|---|---|---|
| 0 | Assessment, architecture, plan, risks | ✅ this document |
| 1 Foundation | App factory, configs, migrations, security core, design system, catalog, storefront | ✅ built (branch `app-foundation`) |
| 2 Commerce | Cart, accounts (email + wallet sign-in), guest checkout, orders, tracking | ✅ built |
| 3 Dogecoin | Payment requests, QR, expiry, chain adapters, verification, confirmations, duplicates, refunds workflow, FX | ✅ built (OG Wallet one-tap needs BossOS) |
| 4 Custom Studio | Uploads, design canvas, print areas, mockups, saved designs, supplier adapters | Planned |
| 5 Global Commerce | Shipping zones/rates, tax tables, tracking numbers, order splitting, returns | Partly (zones/tax tables in Phase 2) |
| 6 Ecosystem | BossOS integration API, OG Wallet To Sign payments, ÐTag, ÐQuests rewards, merchants | Needs BossOS authorization |
| 7 Production | Security audit, load test, backups drill, staging soak, approved release | Planned |

## 8. Deployment and operational risks

* **Single node dependency:** if the store relies only on BossOS's node, a BossOS outage stops payment verification. Mitigation: explorer adapter fallback, or a second node.
* **Explorer API limits / accuracy:** public APIs rate-limit and can lag. Mitigation: the confirmation policy waits for N confirmations, payments are cross-checked when both adapters are configured, and late payments go to manual review.
* **Unique-amount matching** depends on customers paying the exact amount. Mitigation: BIP21 QR with the amount, a clear "send exactly" UI, and over/under-payments flagged for review instead of auto-accepted.
* **Exchange-rate exposure:** CAD-priced items lock a rate for the payment window (default 20 min). The source and timestamp are shown to the customer.
* **SQLite write concurrency:** fine for launch scale with WAL and short transactions. Move to Postgres before high volume.
* **Static fallback vs app:** two front ends during the transition. The app replaces the static site only through an approved release.
* **Name collision:** BossOS's data root is called `dstore`. The store uses `STORE_DATA_DIR` (default `instance/`) and never writes there.
