# dogecoin.store
Dogecoin.Store — Dogecoin-powered marketplace and independent BossOS ecosystem entry point.

This is the **static, non-custodial fallback** for BossOS: it stays online when
bossbuilders.ca is down. No server, no database, no keys. Buyers pay merchants'
own Dogecoin addresses and payments are confirmed on the public blockchain.

- Design and roadmap: [docs/FALLBACK.md](docs/FALLBACK.md)
- Catalog: `data/catalog.json` (validate with `python3 scripts/validate_catalog.py`)
- Local preview: `python3 -m http.server` then open http://localhost:8000
- Deploys to GitHub Pages on push to `main` (`.github/workflows/pages.yml`)
