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
  In production the wallet stays closed without its own host (`STORE_WALLET_HOST`).
- **Who is asking comes from the browser, never from the request.** The popup takes a request only by message, from the window
  that opened it, while that window is on a store origin. Links can't ask for anything. Test: `tests/e2e/wallet_connect.py`.
- **What a web wallet can't protect against.** Its code comes from the server at every visit. Whoever controls the server, or
  the release pipeline, could take keys at the next unlock. Several times a day GitHub compares the live wallet with the last release
  (`wallet-watch.yml`) and emails the owner if they differ. It notices a change, it doesn't prevent one, and it can miss one
  that's only shown to some people. So: pocket money only. The cure is an app or extension that doesn't load its code
  from the server. Also not built: seed words (each account has two separate keys and a backup file).
- **Doginals are never spent by accident.** Every coin is checked with a Doginals indexer (`doginals-indexer-url`,
  ord-style `GET /output/<txid>:<vout>`). Coins that carry an inscription are never used to pay. If no indexer is set or
  it doesn't answer, coins under 1 DOGE are kept aside, and ÐWallet says the check is offline. Each wallet also has a separate **vault** address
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

## Everyday safety and convenience

- **Hide balances** (one tap, remembered on the device). **Auto-lock** after 10 idle minutes, and after one minute in the background on phones.
- **Contacts** (on this device). Warns on a first-time address, and loudly on a look-alike: same first and last 4 characters as a contact but a different address (the "address poisoning" trick).
- **CAD / USD values** next to DOGE, from the store's own rates (`/wallet/api/rates`, Admin → exchange rates; nothing shown if older than 24 h).
- **Fee choice**: normal (0.01 DOGE/kB) or faster (0.05 DOGE/kB), shown in DOGE and dollars on the confirm screen.
- **QR scan** (camera, where the browser has BarcodeDetector; camera allowed only on the wallet page) and **pay links**: `dogecoin:ADDRESS?amount=…&label=…` pasted in Send, or opened as `https://wallet.dogecoin.store/wallet/#pay=dogecoin:…`.
- **Connected sites**: every site that asked to share an address, sign or pay is listed; Revoke makes the approval window refuse it until the user allows it again.
- **Home Screen app**: manifest, icons and a service worker (offline page only; the wallet API is never cached).
- **Passkey / Face ID unlock** (optional, per account, per device): the passkey's PRF secret encrypts the passphrase locally. Needs a browser with WebAuthn PRF (recent Chrome/Android, Safari 18+); otherwise the option says so and the passphrase keeps working.
- **Several accounts** (e.g. personal and business): each has its own keys, backup file and passphrase. Older single-wallet data moves in automatically.
- **Recovery check**: reminder every 90 days to test the backup file; the test runs offline and confirms both spending and vault keys.
- **Move everything to a new key**: new keys + forced backup, then one transaction: coins that hold (or may hold) a Doginal go first, each whole, to the new vault (so inscriptions map 1:1); the rest goes to the new spending address. The old account stays as "(old, moved)".

## Shared wallets (multisig treasuries)

- M-of-N P2SH (keys sorted, BIP67), e.g. 2 of 3 for DOGExecutive or business funds. Members share their "key for shared wallets" (public key), never a private key.
- The store keeps only public data (`store/treasury.py`, tables `treasuries`, `treasury_members`, `treasury_proposals`, `treasury_sigs`): creation and proposals are signed DOGE-ACTIONs by a member key; every partial signature is verified against the transaction before it's stored.
- Each member's ÐWallet reads the proposal from the transaction itself (not the server's summary), checks the coins belong to the shared wallet and computes the fee before signing; a fee over 1 DOGE is flagged.
- Sending: any member combines M valid signatures; the store checks it's exactly the proposal, applies the send limits and broadcasts.

## Inscribing Dogecoin assets (Doginals) and platform fees

- ÐWallet calls an inscription a **Dogecoin asset (a Doginal)**. Files can be up to **500 KB**. Anything over about 30 KB takes more than 25 chained transactions. Dogecoin nodes accept at most 25 unconfirmed transactions in a row, so ÐWallet sends 24, waits for a block, and carries on by itself (it retries every minute). Keep the tab open until it finishes.
- **One price per inscription**, by file size, set in Admin (`inscribe_30_doge` to `inscribe_500_doge`: Ð1.50, 2.50, 5 and 8). The network's cost and the asset's
  own Ð0.001 come out of it; what's left goes to the platform fee address as an extra output of the first transaction. One approval, and the store never
  holds the money. If the network ever costs more than the price, the store gets nothing and the customer sees the network's cost. The server
  refuses to begin an inscription that pays clearly too little; it can't know the wallet's exact cost, so it leaves about 10% room.
- **Files over 500 KB and private files** still pay the network's cost plus "fee per part" (`fee_inscribe_doge`, Ð1) for each part and the manifest.
- **Transactions that make a small coin** pay more than the usual rate (`relayFee`): inscription steps, sending a Doginal, trades,
  moving everything to a new key, and Dunes. Purchases don't make one. Since Core 1.14.6, nodes ask 0.01 DOGE extra for each output under
  0.01 DOGE, and every step makes one. Without it those steps wouldn't be passed on.
- **Warning:** the Inscribe button works only after the box under the warning is ticked (French or English, `_inscribe_notice.html`). The server refuses a
  new inscription without the current version (`INSCRIBE_NOTICE`), and writes down the inscription's id, wallet, version, language, type, size and fee
  (table `inscriptions`, Admin → Payments and settings). Change the wording, change the version. DRC-20 transfers don't need it.
- **Other paid actions** (founding a DogeWorld city, building on a plot, placing an item) work like this. The store answers with a payment request. ÐWallet pays it with `OP_RETURN DSF:<token>`, and the store matches that payment when ÐWallet broadcasts it. Then the action runs with the details saved when the fee was requested. Each fee pays for one action only, and only for the player who asked for it. Removing an item is free.
- **Admin:** Payments and settings has fields for "Platform fee address" and each fee in DOGE (0 turns that fee off). If the platform fee address is blank, the marketplace fee address is used. If both are blank, every fee is off. Paid fees are listed on the same page. The store never holds anyone's coins; fees go straight to the fee address.

## Tokens: DRC-20 and Dunes (switched off until ÐAWG is ready)

Settings: `tokens_enabled` (off) shows and sends tokens; `indexer_two_must_agree` (off) makes ÐWallet believe only what two
different indexers both say. Admins can try both before opening them.

**Protection works whether or not tokens are switched on.** Dunes sit on coins and go to whoever is paid with that coin.
- A coin holding Dunes is never used to pay. The wallet checks, and the store refuses such a payment as a second net.
- An indexer that doesn't follow tokens (plain ord-dogecoin) means "don't know", so coins under 1 DOGE are kept aside.
- Coins once seen holding Doginals or Dunes are remembered on the device and stay protected while the indexer is away.
- If two indexers disagree about a coin it isn't spent, and balances are hidden for ten minutes.
- A Doginal that shares its coin with Dunes can't be listed or traded.
- Still possible: a coin of 1 DOGE or more, never seen by this device, while no token-aware indexer answers.

**Balances** come only from ÐAWG, and only when it's up to date. No answer is shown as "can't be confirmed", never as zero.

**Sending DRC-20** takes two steps: inscribe a transfer to the address that holds the balance, then send that Doginal once
it's in a block. The plan (amount, recipient) is kept on the device and checked against the indexer before step 2.
**Sending Dunes** is one payment. Output 0 returns to the sender and catches everything not sent; output 1 is the recipient.
The wallet reads its own finished transaction back and refuses to send if any token would land elsewhere.
**Move everything to a new key** takes Dunes and Doginals along. DRC-20 balances belong to the address and stay: it warns.

Not built: paying at the shop with tokens (needs a choice of tokens and where prices come from), swaps, prices.

End-to-end check with a real ÐAWG on a pretend chain: `python3 tests/e2e/wallet_tokens.py PATH_TO_dawg_FOLDER`.
