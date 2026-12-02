# Dogecoin.Store

**Accept, reward and trace Dogecoin.** Live at [dogecoin.store](https://dogecoin.store).

ÐTags give any product or service its own Dogecoin QR code, address and signed split, so
everyone who took part in a sale gets their share. It's non-custodial, hosted on GitHub
Pages, and needs no changes to BossOS. See [docs/DTAG.md](docs/DTAG.md).

| Path | What |
|---|---|
| `index.html`, `t.html`, `create.html`, `accept.html`, `earnings.html`, `how.html` | The site |
| `assets/ledger.js` | Sales, shares, payouts and balances from on-chain history |
| `assets/verify.js` | DOGE-ACTION:v1 signature checks (OG Wallet compatible) |
| `data/catalog.json` | Published ÐTags (validated in CI) |
| `scripts/validate_catalog.py` | CI validator |

Tests: `python3 tests/test_doge_crypto.py && python3 tests/test_dtag.py && node --test tests/js/*.test.mjs`
