# ÐSocial in the store

The app is at `/social/`, off until "ÐSocial" is switched on in the admin settings (an admin can open it first with the
preview link there). Today it makes an identity, approves and removes devices, signs them in to the store, and holds a public profile. Posts, messages and calls
follow. Rules: `dsocial/spec/DSOCIAL-1.md`. Relays: `dsocial/relay/README.md`.

| Setting | Meaning |
| --- | --- |
| `STORE_SOCIAL_HOST` | The app's own host, e.g. `social.dogecoin.store`. Production refuses to show the app without it, and that host serves nothing else, so other pages can't reach the app's keys |
| `STORE_SOCIAL_RELAYS` | `wss://…/dsocial` addresses, comma-separated. Use three or more, run by two or more people |

OG Wallet answers only sites named in BossBuilders.ca's `SITE_APPROVAL_ORIGINS`, so the app's host must be added there. ÐWallet answers
BossBuilders.ca's copy of the app (`scripts/copy_dsocial.sh` in that repository) only if its host is in `STORE_WALLET_ORIGINS`.

**Who holds what.** The wallet signs the approval of each device and shows which address is used. The device's own signing
key can't be read out of the browser by any page, and the app's host never sees the wallet's key. "Approved" appears only
after two relays took the approval. The store serves the app's files and passes on nothing: a store that
was broken into could still serve a bad app, so that much still depends on whoever runs it.

**Signing in to the store** (`store/socialid.py`). A person connects their identity to their account once, signed in with a
wallet or email. After that any device the wallet approved can sign in, with no wallet open.

- The device signs our name and a number made for that browser, good for one try within 10 minutes. The store checks the
  signature and the wallet's approval itself.
- Two relays that know the device and read Dogecoin must answer. One genuine removal, or a move to another wallet, from any relay means no. If too few answer, nobody
  gets in this way; wallet and email sign-in still work.
- It asks the relays again every 15 minutes, and a day without an answer ends the session. Disconnecting ends it at once.
- Staff and admin accounts can't sign in with a device, and a device can't link a new wallet to an account.
- If every relay the store asks hides a removal, the store can't know. That is why they need different operators.

**Profiles** (`dsocial/client/profile.mjs`, `dsocial/app/person.mjs`) are signed by the person's device and kept by the relays, so
both sites show the same one. Photos are redrawn small in the browser, which drops where and when they were taken. The app
refuses to sign anything that contains a private key. `/social/#p=<identity>` opens someone's page, also without an identity.

**Getting an identity back** (`dsocial/app/recovery.mjs`, `dsocial/client/chain.mjs`). People can choose up to 15 helpers' addresses, move to another
wallet, and come back after losing theirs. The wallets write these records to Dogecoin, and pay only the network's fee: the
store adds no inscription price (`actionfees.is_social_record`). Nothing is called done until two relays have read it. Records count from block
6,580,000, and the app offers nothing of this before. After a move, posts that were not kept are erased from relays in 60 days.

**Trying it here.** `node tests/e2e/dsocial_identity.mjs` starts the store and three relays on one computer and makes an
identity in a phone-size browser. Add `--boss PATH_TO_bossbuilders-source` to try OG Wallet as well.
`node tests/e2e/dsocial_recovery.mjs --boss PATH` tries recovery with both wallets on a made-up Dogecoin.
