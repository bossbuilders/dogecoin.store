# ÐWallet

ÐWallet by Dogecoin.Store: a non-custodial Dogecoin wallet, made from BossOS's DogeKey (the OG Wallet engine).

## How it keeps funds safe
- **Keys never leave the device.** They're created with the browser's secure random generator, encrypted with the
  user's passphrase (PBKDF2-SHA256, 250,000 rounds, AES-256-GCM: the same key file format as OG Wallet) and kept in
  that browser. The server only sees public addresses and already-signed transactions. Nobody, including the store,
  can recover a lost passphrase.
- **Its own host.** In production the wallet runs on `wallet.dogecoin.store` (metadata `wallet-host`), which serves
  nothing but the wallet, with a strict Content-Security-Policy (no inline or outside scripts). Shop pages ask it to
  sign or pay through a popup, and it answers only the store's own origins.
- **Doginals are never spent by accident.** Every coin is checked with a Doginals indexer (`doginals-indexer-url`,
  ord-style `GET /output/<txid>:<vout>`). Coins that carry an inscription are never used to pay. If no indexer is set or
  it doesn't answer, coins under 1 DOGE are kept aside ("safe mode"). Each wallet also has a separate **vault** address
  for Doginals and NFTs that is never used to pay.
- **Owner limits.** Admin → Payments and settings: open/closed, most per payment, most per address per day (counted on
  DOGE sent to other addresses). The server reads each signed transaction and refuses it if it breaks a limit; it can't
  change what the user signed.

## What it does today
Create a wallet, import an OG Wallet / DogeKey key file or a private key (WIF), back up, unlock/lock (auto-lock after
10 minutes), see balances, receive (QR), send DOGE with a review step, sign in to the shop, and pay at checkout in one
tap. Signatures are checked against OG Wallet's own code (same addresses, same signature hashes) in `tests/js/wallet.test.mjs`.

The core already signs marketplace listings (SIGHASH_SINGLE|ANYONECANPAY); the marketplace itself comes next.

## Going live
1. DNS: add an A record `wallet` → the VM's IP (35.231.228.240).
2. VM metadata: `wallet-host` = `wallet.dogecoin.store` (optional: `doginals-indexer-url`). Stop/Start; HTTPS is issued
   automatically once the DNS answers.
3. Admin → Payments and settings → "Open the wallet (test access)": test with a small amount.
4. Tick "ÐWallet open to everyone" when ready.

## Doginals in ÐWallet (needs the Doginals indexer)
- **Gallery:** every Doginal on the spending and vault addresses, with its picture (served from the store's
  `/doginals/content/<id>`, safe types only, sandboxed so it can never run as a page).
- **Move to vault / Send:** the Doginal's coin goes first and whole into the first output; fees come from other coins.
- **Sell at a fixed price:** the seller signs their Doginal's coin + their price (SIGHASH_SINGLE|ANYONECANPAY) and a
  signed message; the server checks both against the indexer and publishes the listing at `/doginals/`. The Doginal
  stays in the seller's wallet. "Hide" takes it off the marketplace; moving the Doginal makes the old signature useless.
- **Buy:** ÐWallet checks the seller's signature, makes two 0.01 DOGE prep coins the first time, then builds the
  purchase: prep + Doginal → buyer's vault, price → seller, fee → marketplace, new prep coin, change. The server refuses
  a purchase that doesn't pay the seller their exact price or the marketplace fee, and marks the listing sold.
- **Admin → Payments and settings:** Doginals marketplace open/closed, fee (basis points, buyer pays on top, minimum
  0.01 DOGE) and the fee address.

## Auctions, trades and DogeWorld collectibles
- **Falling-price sale:** the seller picks a start price, lowest price, how long it falls and how many drops. ÐWallet
  signs a sale at every step up front. The store shows only the step whose time has come, so lower prices stay sealed
  until then. Buying works like a fixed-price sale at the current step.
- **Bidding auction:** the seller sets the lowest bid and the end time. A bid is a full purchase signed by the bidder
  (SIGHASH_ALL) with the seller's input left empty; the store checks it pays the seller, the fee and the bidder's vault,
  that the signatures are valid and the coins unspent. Each new bid must beat the top one by 5% (at least 0.01 DOGE);
  a bid in the last 5 minutes adds 5 minutes. The seller sees bids in ÐWallet (**See bids**) and accepts one by signing
  its input, which sends it. If that bidder spent the coins meanwhile, the network refuses it and the seller accepts the
  next. Bidders can withdraw a bid; spending the bid's coins makes sure it can't be used.
- **Trade rooms:** one person opens a room with the other's ÐWallet address and shares the link. Each side picks
  Doginals and/or DOGE to give; changing an offer cancels both agreements. After both agree, each wallet rebuilds the
  same single transaction from the two offers (each Doginal coin goes whole to the other side's vault; each side pays
  half the network fee), checks the other side's signed copy matches it exactly, and signs. The store only passes
  messages; nothing moves until both have signed.
- **Send limits** count only what the wallet itself gives: the Doginal when a seller accepts a bid, and the offer in a trade.
- **Approved collections (Admin → Doginal collections):** list a collection's Doginal ids and a DogeWorld look (fur,
  belly and suit colours, and a badge showing the Doginal's picture). Approved Doginals get a ✓ on the marketplace.
  Players press **Link my ÐWallet** in the DogeWorld wardrobe (signs a one-time code with both addresses, which can't
  move anything); the store checks with the indexer which approved Doginals they hold, and they can wear one. If they
  sell it, it comes off within a few minutes.
