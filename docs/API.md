# API and routes

Base URL: `https://dogecoin.store`. JSON API is versioned under `/api/v1` and read-only for now.
Money in the API: `minor` is koinu for DOGE (1 DOGE = 100,000,000) and cents for CAD/USD; `*_doge` fields are exact 8-decimal strings.

## JSON API v1

| Method | Path | Description |
|---|---|---|
| GET | `/api/v1/products?category=&seller=&q=&sort=new\|price_asc\|price_desc\|name&limit=&offset=` | Active products |
| GET | `/api/v1/products/<slug>` | Product with variants (`in_stock`, effective price) |
| GET | `/api/v1/categories` | Active categories with product counts |
| GET | `/api/v1/shops/<enterprise_id>` | The shop of a ShopBuilder business: `status`, and once approved its name, link and newest 12 products. BossOS reads this |
| GET | `/api/v1/orders/<token>` | Order + payment status for the holder of the order's private tracking token |
| GET | `/healthz` | `{"ok": true, "service": "dogecoin.store", "env", "time"}` |

Example: `GET /api/v1/orders/<token>`

```json
{
  "number": "DS-7K2M9QX", "status": "pending_payment", "status_label": "Awaiting payment",
  "total_doge": "317.00000000",
  "payment": {"status": "awaiting", "address": "D…", "amount_doge": "317.00027596",
              "confirmations": 0, "required_confirmations": 6, "expires_at": 1764690000,
              "proof": "BUY|H:3f…"}
}
```

`fee_payment` has the same shape. It is `null` unless another seller's order carries a store fee, which is paid separately to the store's wallet. The order is paid when both are confirmed.

`payment.proof` is the BossPay-compatible OP_RETURN text (`BUY|H:<sha256d(order)>`).
BossOS can use it to link an OG Wallet payment to the order once OG Wallet checkout is integrated.

## Browser routes (HTML, CSRF-protected forms)

| Area | Routes |
|---|---|
| Storefront | `/`, `/shop`, `/new`, `/featured`, `/category/<slug>`, `/collections`, `/collections/<slug>`, `/sellers`, `/sellers/<slug>`, `/product/<slug>` |
| Info | `/about`, `/dogecoin-payments`, `/shipping-returns`, `/support`, `/design-your-own` |
| Bag & checkout | `GET /bag`, `POST /bag/add`, `POST /bag/update`, `GET|POST /checkout` |
| Payment | `GET /pay/<token>`, `POST /pay/<token>/check` (JSON; header `X-CSRF-Token`) |
| Orders | `GET /orders/<token>`, `GET|POST /track` |
| Account | `/account/login`, `/account/register`, `POST /account/logout`, `POST /account/wallet/challenge`, `POST /account/wallet/verify`, `/account/`, `POST /account/orders/<token>/refund` |
| Admin (staff+) | `/admin/`, `/admin/orders`, `/admin/orders/<number>` (+ `/status`, `/note`, `/check-payment`), `/admin/products`, `/admin/products/new`, `/admin/products/<id>` (+ `/variants`, `/images`), `/admin/categories`, `/admin/collections` |
| Seller | `/sell/`, `/sell/?enterprise=<id>` (from ShopBuilder), `/sell/shipping`, `/sell/taxes`, `/sell/orders`, `/sell/payouts` |
| Admin (admin only) | `/admin/settings`, `/admin/fees`, `/admin/rates`, `/admin/shipping`, `/admin/taxes`, `/admin/users`, `/admin/sellers`, `/admin/audit`, `POST /admin/orders/<number>/attach-payment`, `POST /admin/refunds/<id>` |
| Media | `GET /media/<file>` (sanitized uploads) |

## CLI (`flask --app store.app …`)

| Command | Purpose |
|---|---|
| `init-db` | Apply migrations (safe to repeat) |
| `create-admin <email>` | Create or promote an admin (prompts for password) |
| `seed-dev` | Development sample data (blocked in production) |
| `check-payments` | Reconcile open payment requests with the chain (run every minute) |
| `fetch-rates` | Pull DOGE/CAD and DOGE/USD from CoinGecko (only if chosen as a source) |
| `backup [--dest DIR]` | Online SQLite backup + uploads copy, keeps 30 |

## Planned integration endpoints (need BossOS authorization)

* `POST /api/v1/integrations/bossos/order-pay-request`: server-to-server, signed. Creates an OG Wallet **To Sign** payment request on BossOS for an order (`store.order.pay` action), with the order's BossPay intent and `BUY|H:` proof.
* `POST /api/v1/integrations/bossos/rewards`: reports verified purchases to ÐQuests / OG Points for approved promotions. No token-value promises.
* Merchant API (API keys, scoped to a seller): products, inventory, orders, fulfillment.

## Payouts to people in a revenue split

Sellers pay from their own wallet and paste the transaction ID at `/sell/payouts`. `store/payoutproof.py` reads the transaction's
own bytes (own node, then Ðnodes, then BlockCypher; hashed, so none of them can change who paid):

| Status | When | Counts as paid |
| --- | --- | --- |
| `proven` | Every coin was spent by a wallet the seller has signed for: sign-in wallet, linked addresses, or their shop's shared wallet | Yes |
| `unproven` | Real money to the earner, but the sender isn't shown to be the seller (an exchange, for example) | No |
| `confirmed` | Unproven, and the earner confirmed it on `/account/earnings` | Yes |
| `earlier` | Recorded before this check existed | Yes |

All need 6 confirmations.

## Where payment checks look

Orders, tips, ads, refunds, seller payouts and Ðnode invoices all use `chain.received()`:

| Admin settings | Payments are checked with |
| --- | --- |
| "Ðnode: wallets and payments use nodes" off (the default) | `STORE_CHAIN_ADAPTERS` on the server: BlockCypher unless it was changed |
| On | The same, and the owner's trusted nodes when it can't answer |
| On, with "Ðnode: ask nodes before BlockCypher" | The owner's trusted nodes, then `STORE_CHAIN_ADAPTERS` when they can't answer |

Both need Ðnode open. Community nodes are never asked about payments. `blockcypher,rpc` stays a cross-check of both, with nodes only
as a fallback. The chain's height and block hashes, used to check the nodes themselves, still come from `DOGE_RPC_URL` or
BlockCypher, so a node can't vouch for itself.
