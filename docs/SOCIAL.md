# ÐSocial in the store

The app is at `/social/`, off until "ÐSocial" is switched on in the admin settings (an admin can open it first with the
preview link there). Today it makes an identity, approves and removes devices, and nothing else. Posts, messages and calls
follow. Rules: `dsocial/spec/DSOCIAL-1.md`. Relays: `dsocial/relay/README.md`.

| Setting | Meaning |
| --- | --- |
| `STORE_SOCIAL_HOST` | The app's own host, e.g. `social.dogecoin.store`. Production refuses to show the app without it, and that host serves nothing else, so other pages can't reach the app's keys |
| `STORE_SOCIAL_RELAYS` | `wss://…/dsocial` addresses, comma-separated. Use three or more, run by two or more people |

OG Wallet answers only sites named in BossBuilders.ca's `SITE_APPROVAL_ORIGINS`, so the app's host must be added there.

**Who holds what.** The wallet signs the approval of each device and shows which address is used. The device's own signing
key can't be read out of the browser by any page, and the app's host never sees the wallet's key. "Approved" appears only
after two relays took the approval. The store serves the app's files and passes on nothing: a store that
was broken into could still serve a bad app, so that much still depends on whoever runs it.

**Trying it here.** `node tests/e2e/dsocial_identity.mjs` starts the store and three relays on one computer and makes an
identity in a phone-size browser. Add `--boss PATH_TO_bossbuilders-source` to try OG Wallet as well.
