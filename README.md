# Dogecoin.Store

**Shop. Create. Pay with Ð.** The retail and commerce gateway of the BossOS ecosystem.

This repository holds two things:

| Part | Path | Status |
|---|---|---|
| **Dogecoin.Store app**: catalog, bag, checkout, accounts, non-custodial Dogecoin payments, admin | `store/` | v0.1, development / staging. Not in production |
| **Static fallback marketplace**: currently live on GitHub Pages | `index.html`, `list.html`, `assets/`, `data/` | live |

Operated by Bâtisseurs Entrepreneurs Inc. The store never holds customer funds or keys:
customers pay the seller's address from their own wallet, and payments are verified on the
Dogecoin blockchain.

## Quick start (development)

```bash
python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements-dev.txt
export STORE_ENV=development STORE_DATA_DIR=./instance STORE_BEHIND_PROXY=0
flask --app store.app seed-dev && flask --app store.app create-admin you@example.com
flask --app store.app run -p 5080        # http://127.0.0.1:5080, admin at /admin
python3 -m pytest tests/app -q
```

## Docs

* [Assessment & plan](docs/ASSESSMENT.md): what BossOS provides, what was built, what needs other services, risks
* [Deploy](docs/DEPLOY.md): DigitalOcean, Google Cloud, Mac fallback, static fallback
* [API](docs/API.md) · [Database](docs/DATABASE.md) · [Security review](docs/SECURITY.md) · [Backup & recovery](docs/BACKUP.md)
* [Static fallback design](docs/FALLBACK.md) · [Strategy](docs/STRATEGY.md)
