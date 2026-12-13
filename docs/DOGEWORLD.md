# DogeWorld on Dogecoin.Store

A live 3D world at **/dogeworld/**. Players sign in with their Dogecoin wallet (OG Wallet or any wallet that can sign a message), walk Genesis Plaza, see each other in real time, chat, wave, high-five and follow each other, and dress their Shiba with items bought in Ð.

It runs entirely on Dogecoin.Store. Nothing in BossOS changes.

## How the pieces fit

| Piece | Where | Job |
|---|---|---|
| World page + API | `store/views/dogeworld.py`, `store/dogeworld.py` | Wallet-only access, wardrobe, inventory, signed live tickets |
| Item sales | existing store checkout + `payments.py` | Items are normal products; delivery happens when the order becomes **paid** |
| Live server | `dogeworld/realtime/server.mjs` (Node, no dependencies) | Presence, movement, chat, emotes, interactions |
| 3D client | `store/static/dogeworld/` (three.js) | Plaza, avatars, HUD, joystick, wardrobe |
| Data | migration `0007_dogeworld.sql` | `dogeworld_items`, `dogeworld_inventory`, `dogeworld_profiles`, `products.dogeworld_item_key` |

## Selling characters, wearables and emotes

1. Items live in `dogeworld_items` (key, slot, look spec, rarity). The migration adds 5 free starter items and 11 items for sale.
2. Each sale item has a **draft** product in the *DogeWorld items* category with no price. In **Admin → Products**, set the DOGE price (and a stock number if it's a limited edition), then publish.
3. A buyer must be signed in with a wallet. Checkout refuses guests, items they already own, and quantities above 1.
4. When `payments.check()` confirms the payment on the blockchain, the order moves to **paid** and the item is added to the buyer's inventory in the same database transaction. A refund or cancellation takes it back.
5. Any product can carry an item, including real merch: link the ÐRIP Hoodie product to the `drip-hoodie` item and buyers get the shirt in the mail **and** the hoodie in DogeWorld.

Payments go wallet to wallet to the store's (or seller's) receiving address, exactly like the rest of the store. DogeWorld keeps no DOGE balances. Items are game items: not tokens, not investments, no cash value. The product description says so.

Manual grants (giveaways, support): `flask --app store.app dogeworld-grant D... gold-crown` (add `--revoke` to take back). Both are written to the audit log.

## Live play: trust model

* The store signs a **ticket** (HMAC-SHA256, 2-minute expiry, single use) with the player's public id, name, look and owned emotes. The live server trusts only that.
* The live server can't sell, grant or change items, and never sees wallet addresses or keys.
* Positions are checked against world bounds and top speed. Chat is limited to 140 characters and 3 messages per burst. Control and bidi characters are stripped.
* One live session per account (a new tab replaces the old one). Zones have a player cap (60).
* Players can mute and report each other. Reports and moderator kicks are logged as JSON lines on the server's stdout (`journalctl -u dogeworld-realtime`). Admin accounts can remove a player.
* High-fives need both players to agree within 10 seconds, standing within 6 m.

## Setup (staging first)

```bash
scripts/vendor_three.sh                                     # pinned three.js into store/static/dogeworld/vendor/
# /etc/dogecoin-store/store.env:
#   DOGEWORLD_TICKET_SECRET=<python3 -c "import secrets;print(secrets.token_urlsafe(48))">
#   DOGEWORLD_ALLOWED_ORIGINS=https://dogecoin.store
sudo cp deploy/systemd/dogeworld-realtime.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now dogeworld-realtime
# nginx: deploy/nginx/dogecoin.store.conf now has the /dogeworld/ws WebSocket location
sudo nginx -t && sudo systemctl reload nginx
sudo systemctl restart dogecoin-store                       # runs migration 0007
curl -fsS http://127.0.0.1:5081/healthz
```

Node 18+ is required on the server for the live service (Ubuntu 24.04’s `nodejs` package works). On the Google Cloud staging VM, `deploy/gce/vm-setup.sh` does all of this automatically: it installs Node, downloads three.js, creates the ticket secret, starts the live server and adds the nginx WebSocket location. Without `DOGEWORLD_TICKET_SECRET` the world still loads in solo mode. Without three.js installed, `/dogeworld/` shows a "being set up" page.

## Forwarding from BossOS

On bossbuilders.ca, point the old entry at the store, e.g. in nginx:

```nginx
location = /dogeworld { return 302 https://dogecoin.store/dogeworld/; }
location ^~ /dogeworld/3d/ { return 302 https://dogecoin.store/dogeworld/; }
```

That is a BossOS change, so it needs your approval there. Players sign in once on Dogecoin.Store with the same wallet. BossOS sessions don't carry over (different site, and BossOS sessions aren't signature-verified).

## Tests

* `python3 -m pytest tests/app -q`: delivery only after confirmation, refunds, guest/duplicate/quantity rules, wardrobe validation, CSRF, ticket signing, and a check that a store-issued ticket verifies in the Node server.
* `node --test tests/js/*.test.mjs`: real WebSocket clients against the live server (join/move/chat/leave, teleport correction, rate limits, emote ownership, high-five, one session per account, zone cap, moderator kick).

## Not done yet

* The 3D scene has not been checked in a real browser with three.js loaded (the build sandbox had no network to fetch it). The HUD, wardrobe, live connection and two-player flow were tested in Chrome with three.js stubbed out.
* Only Genesis Plaza is designed. Business District and Marketplace are placeholder zones.
* Friends lists, private messages, voice, player-owned shops and creator-made items (ÐLab) aren't built.
* The live server keeps presence in memory on one process. Past a few hundred concurrent players, run one process per zone.

## Real 3D characters (GLB)

Characters are sculpted from shapes by default (`store/static/dogeworld/avatar.js`). To use real models:

1. Make or commission a character as **GLB** (glTF binary): about 10–15k triangles, one 2048 px texture set,
   facing +Z, standing on Y=0, about 2.6 m tall (or set `scale`). A Mixamo-style humanoid skeleton works best.
2. Animations: idle, walk, run (required); wave, highfive, dance, sit, cheer (optional). Mixamo exports each
   as its own file; list each in `clips` with a `url`.
3. Put the files in `store/static/dogeworld/models/` and describe them in `models/manifest.json` (format at
   the top of `models.js`). Character keys: `npc-exec` (DogeAI), `shiba-classic`, `shiba-gold`, `shiba-midnight`.
4. Hats and accessories from the wardrobe attach to the `head` / `hand_L` / `hand_R` bones you name.
   Tops (suit, hoodie) are part of the model, so each top needs its own model variant to change outfits.
5. `scripts/vendor_three.sh` installs the glTF loader next to three.js (the server does this at boot).

If a model is missing or fails to load, that character falls back to the sculpted Shiba.

## Doge Fight Club (MMA)

An octagon sits at the north end of Genesis Plaza (x 0, z 40). Players fight there one match at a time; everyone else watches from the stands.

- **Spar** — free, no rating change. Anyone can spar DogeAI from the Fight Club panel, or tap a player → Spar.
- **Ranked fight** — uses 1 fight from each fighter's **Fight Pass**. Wins change Elo rating (K=32), streaks and KOs; the top-rated fighter with at least 3 wins is the champion.
- **Rules** — 3 rounds × 45 s; moves jab, cross, kick, takedown (unblockable, stuns), dodge, block (takes 20 % damage). KO at 0 HP; otherwise decision on damage dealt. The realtime server runs the whole fight (hit timing, range, stamina); clients only send move names.
- **Fight Pass** — product `fight-pass-10` (draft, created by migration 0009). Set a DOGE price in Admin → Products and publish it. Paying an order grants the credits (`fight_credit_ledger`), refunding or cancelling takes back the unused part. Credits are game credits with no cash value and can't be transferred. **There are no wagers, pots or cash prizes between players**: the store sells fights, not bets.
- **Store ↔ realtime** — the realtime server calls `POST /dogeworld/internal/fight/start` and `/result` on 127.0.0.1, signed with HMAC-SHA256 of the body using `DOGEWORLD_TICKET_SECRET`. nginx returns 404 for `/dogeworld/internal/` from outside. A void fight (a fighter leaves before the bell) returns both credits.
