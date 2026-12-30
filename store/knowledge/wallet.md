# ÐWallet
when: wallet_enabled | ÐWallet isn't open to everyone yet. You can use OG Wallet or any Dogecoin wallet for now.

## What ÐWallet is {#wallet-what}
source: docs/WALLET.md
also: non-custodial, who holds my coins, take my coins, control, dwallet
ÐWallet is Dogecoin.Store's own wallet, and it's non-custodial: your keys are made and kept on your device, locked with your passphrase. The store only sees public addresses and transactions you've already signed. It can't move your coins.

## How safe is ÐWallet {#wallet-safety}
source: docs/WALLET.md
also: web wallet, savings, seed words, recovery phrase
ÐWallet runs in your browser, so its code comes from this site each time. If the site were ever broken into, your keys could be at risk the next time you unlock. Keep only pocket money in it, not your savings. It has no seed words: your backup is your key file together with your passphrase.

## Lost passphrase or key file {#wallet-recover}
source: docs/WALLET.md
also: forgot password, recover, reset, locked out, new phone, new device, other computer
Nobody can recover a lost passphrase, and that includes us. To open your wallet on another device you need both your key file and its passphrase. If Face ID or a passkey still opens the wallet on your device, use it, then choose Move everything to a new key and set a new passphrase.

## Backing up {#wallet-backup}
source: docs/WALLET.md
also: key file, save, export, recovery check, test backup
Download your key file and keep it somewhere safe, away from the phone you use. You need the file and the passphrase together. ÐWallet reminds you every 90 days to test the backup. The test needs no internet and checks that the file and passphrase really open your wallet.

## Bringing an OG Wallet {#wallet-import}
source: docs/WALLET.md
also: import, DogeKey, WIF, private key, move from OG Wallet
Choose Bring your OG Wallet and pick your OG Wallet or DogeKey key file, then type its passphrase. You get the same address and the same coins. You can also import a private key (WIF). Only ever type it inside ÐWallet, never in a chat or a message.

## Sending DOGE {#wallet-send}
source: docs/WALLET.md
also: send, transfer, pay a friend, undo, reverse, cancel, wrong address
Enter the address and amount, check the review screen, and confirm. Dogecoin payments can't be undone, so check the address first. ÐWallet warns you about an address you've never used, and about one that looks like a contact's but isn't.

## Network fees {#wallet-fees}
source: docs/WALLET.md
also: fee, difference between normal and faster, speed, slow, cost to send
You choose the speed when you send. Normal costs 0.01 DOGE per kilobyte and usually goes in the next block or two. Faster costs 0.05 DOGE per kilobyte and goes first when the network is busy.

## Sending limits {#wallet-limits}
source: store/settings.py
also: maximum, limit, refused, too much, daily
One payment can send up to {wallet_max_send_doge} DOGE, and one address up to {wallet_daily_send_doge} DOGE a day. The store sets these limits for safety. Moving between your own addresses doesn't count.

## Spending address and vault {#wallet-vault}
source: docs/WALLET.md
also: two addresses, vault address, where to receive, which address, receive
Your wallet has two addresses. Send DOGE to the spending address. Send Doginals and NFTs to the vault address, which is never used to pay.

## Face ID and passkeys {#wallet-passkey}
source: docs/WALLET.md
also: face id, fingerprint, unlock, biometric, touch id
You can turn on unlocking with a passkey, such as Face ID, for each account on each device. It needs a recent browser, for example Safari 18 or later. Your passphrase keeps working, so keep it.

## Automatic locking {#wallet-lock}
source: docs/WALLET.md
also: logged out, keeps locking, timeout, auto lock
ÐWallet locks itself after 10 minutes without use, and after one minute in the background on phones. Unlock it with your passphrase or passkey.

## Hacked wallet or lost device {#wallet-compromised}
source: store/templates/wallet/app.html
also: hacked, stolen, someone saw my passphrase, compromised, lost phone, thief
If someone may have seen your passphrase or key file, use Move everything to a new key straight away. ÐWallet makes new keys, has you back them up, and moves your DOGE and every Doginal to them. DRC-20 balances stay on the old address unless you send them first.

## Shared wallets {#wallet-shared}
source: docs/WALLET.md
also: multisig, treasury, 2 of 3, three people, together, approve, business account, partners
A shared wallet needs several people to approve each payment, for example 2 of 3. Each person shares their "key for shared wallets", never a private key. Any member can propose a payment, and it goes out once enough members have signed.

## Connected sites {#wallet-sites}
source: docs/WALLET.md
also: revoke, permission, connected apps, disconnect, stop a website, block a site
ÐWallet lists every site that asked to see an address, sign or pay. Press Revoke to make it refuse that site until you allow it again. Every request still needs your approval.

## Signing a message {#wallet-sign}
source: store/templates/wallet/app.html
also: signature, sign in, is signing safe, prove ownership
Signing a message proves you control an address. It can't move any coins. Only sign messages you understand, because someone could ask you to sign a promise you don't mean.

## Adding ÐWallet to the Home Screen {#wallet-install}
source: store/templates/wallet/app.html
also: install, app, app store, iphone, android, home screen
ÐWallet runs in your browser, so there's nothing to get from an app store. On an iPhone, tap Share, then Add to Home Screen.
