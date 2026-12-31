# Dogecoin.Store

**Accept, reward and trace Dogecoin.** Live at [dogecoin.store](https://dogecoin.store).

This repository holds two things:

| Part | Path | Status |
|---|---|---|
| **ÐTags**: a Dogecoin QR for any product or service, with a signed split that pays everyone who took part. Non-custodial, traced on the blockchain, no BossOS changes. | `index.html`, `t.html`, `create.html`, `accept.html`, `earnings.html`, `how.html`, `assets/`, `data/` | **Live** on GitHub Pages |
| **Store app**: catalog, bag, checkout, accounts, admin, non-custodial DOGE payments | `store/` | Development / staging. Needs a server (see `docs/DEPLOY.md`) |
| **DogeWorld**: live 3D world, wallet sign-in, characters and wearables sold in Ð | `store/views/dogeworld.py`, `store/static/dogeworld/`, `dogeworld/realtime/` | Development. See [docs/DOGEWORLD.md](docs/DOGEWORLD.md) |

Operated by Bâtisseurs Entrepreneurs Inc. Dogecoin.Store never holds customer or stakeholder funds or keys.

## ÐTags

* How it works: [docs/DTAG.md](docs/DTAG.md)
* Published ÐTags: `data/catalog.json` (validated in CI: `python3 scripts/validate_catalog.py`)
* Tests: `python3 tests/test_doge_crypto.py && python3 tests/test_dtag.py && node --test tests/js/*.test.mjs`

## Store app (development)

```bash
python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements-dev.txt
export STORE_ENV=development STORE_DATA_DIR=./instance STORE_BEHIND_PROXY=0
flask --app store.app seed-dev && flask --app store.app create-admin you@example.com
flask --app store.app run -p 5080
python3 -m pytest tests/app -q
```

## Docs

[ÐTags](docs/DTAG.md) · [DogeWorld](docs/DOGEWORLD.md) · [DogeAI](docs/DOGEAI.md) · [Assessment & plan](docs/ASSESSMENT.md) · [Deploy](docs/DEPLOY.md) · [API](docs/API.md) · [Database](docs/DATABASE.md) · [Security](docs/SECURITY.md) · [Backup](docs/BACKUP.md) · [Strategy](docs/STRATEGY.md)

## Licence

All rights reserved; commercial licences: support@bossbuilders.ca. The Ðnode program (`deploy/node/`) and the developer kit
(`sdk/`) are MIT. See [LICENSE](LICENSE) and [THIRD-PARTY.md](THIRD-PARTY.md).
