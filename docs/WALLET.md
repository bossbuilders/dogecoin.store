# Dogecoin.Store Wallet

A non-custodial Dogecoin wallet built into Dogecoin.Store, made from BossOS's DogeKey (the OG Wallet engine).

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
4. Tick "Dogecoin.Store Wallet open to everyone" when ready.
