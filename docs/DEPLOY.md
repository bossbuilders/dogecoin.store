# Deploying Dogecoin.Store

The app is one Python process (gunicorn + Flask) with SQLite and an uploads folder
under `STORE_DATA_DIR`. It doesn't depend on any one host, and it doesn't need
bossbuilders.ca to run.

| Environment | Where | Config |
|---|---|---|
| development | your machine | `STORE_ENV=development`, sample data via `seed-dev` |
| staging | a separate server/VM (e.g. `staging.dogecoin.store`) | `STORE_ENV=staging`, its own database, real chain adapter, test-sized amounts |
| production | primary host | `STORE_ENV=production`; deploy only an approved, tagged release |

**Rule:** nothing goes to production without an approved release (a tagged commit that passed staging).

## Local development

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
export STORE_ENV=development STORE_DATA_DIR=./instance STORE_BEHIND_PROXY=0
flask --app store.app init-db
flask --app store.app seed-dev            # sample products, DEV SAMPLE rates/shipping, dev-only address
flask --app store.app create-admin you@example.com
flask --app store.app run -p 5080
python3 -m pytest tests/app -q
```

## Linux server (DigitalOcean droplet or Google Compute Engine VM)

Same steps on both. Ubuntu 24.04, 1 vCPU / 1–2 GB RAM is enough to start.

```bash
sudo adduser --system --group --home /opt/dogecoin-store dogestore
sudo mkdir -p /var/lib/dogecoin-store /etc/dogecoin-store && sudo chown dogestore: /var/lib/dogecoin-store
sudo -u dogestore git clone https://github.com/bossbuilders/dogecoin.store /opt/dogecoin-store
cd /opt/dogecoin-store && sudo -u dogestore git checkout <approved-release-tag>
sudo -u dogestore python3 -m venv .venv && sudo -u dogestore .venv/bin/pip install -r requirements.txt
sudo cp deploy/store.env.example /etc/dogecoin-store/store.env && sudo chmod 600 /etc/dogecoin-store/store.env
sudoedit /etc/dogecoin-store/store.env          # set STORE_SECRET_KEY and adapters
sudo -u dogestore env $(sudo cat /etc/dogecoin-store/store.env | xargs) .venv/bin/flask --app store.app init-db
sudo -u dogestore env $(sudo cat /etc/dogecoin-store/store.env | xargs) .venv/bin/flask --app store.app create-admin you@example.com
sudo cp deploy/systemd/* /etc/systemd/system/ && sudo systemctl daemon-reload
sudo systemctl enable --now dogecoin-store dogecoin-store-payments.timer dogecoin-store-backup.timer
sudo cp deploy/nginx/dogecoin.store.conf /etc/nginx/sites-available/ && sudo ln -s ../sites-available/dogecoin.store.conf /etc/nginx/sites-enabled/
sudo certbot --nginx -d dogecoin.store -d www.dogecoin.store && sudo systemctl reload nginx
```

* **DigitalOcean:** the same droplet type BossOS uses. Use a **separate droplet** from bossbuilders.ca, so one outage doesn't take down both. Enable weekly droplet backups on top of the app backups.
* **Google Cloud:** use a Compute Engine VM (e2-small) with a persistent disk. Don't use Cloud Run with SQLite: its filesystem is ephemeral. Moving to Cloud SQL (Postgres) is the path if you want serverless later.
* **Own Dogecoin node (optional):** set `STORE_CHAIN_ADAPTERS=rpc` or `blockcypher,rpc`, and import the receiving address watch-only:
  `dogecoin-cli importaddress <address> "dogecoin.store" true` (rescans).

### Updating production from GitHub

Merging to `main` never changes the store. Publishing a GitHub release named like `v0.11.13` starts the **Deploy the store**
workflow. It runs the tests, waits for approval in the `production` environment, then the server (`deploy/server/dogestore-deploy`):

1. checks that the release is the approved commit, is part of `main`, and that nobody changed files on the server by hand;
2. tries it on a copy of the database. If that fails, nothing changes;
3. backs up the database, installs the release with its own `vm-setup.sh`, and restarts the store;
4. needs five healthy checks in a row. Otherwise it puts the last release back by itself.

Going back changes code, not data: the database keeps its new tables, so no order is lost. A migration must therefore only add.

On the server: `sudo dogestore-deploy status`, `sudo dogestore-deploy rollback`, and details in `/var/log/dogestore-deploy.log`.
After setup, the installed release is what starts after a reboot, whatever the VM's `release` metadata says. Don't run
`google_metadata_script_runner startup` by hand: it still uses the metadata.

**One-time setup.** Run `deploy/server/setup-github-deploy.sh` on the server. It prints one line. In GitHub, open Settings >
Environments, make `production`, turn on Required reviewers and add yourself, then add the line as the environment secret
`STORE_DEPLOY_ACCESS`. The key can only start a deploy or show its status. Without a reviewer, the workflow stops before it deploys.

### Updating by hand (approved releases only)

```bash
cd /opt/dogecoin-store && sudo -u dogestore .venv/bin/flask --app store.app backup   # always back up first
sudo -u dogestore git fetch --tags && sudo -u dogestore git checkout <new-tag>
sudo -u dogestore .venv/bin/pip install -r requirements.txt
sudo systemctl restart dogecoin-store           # migrations run on start
curl -fsS https://dogecoin.store/healthz
```

### Google Cloud server: where the setup script comes from

The server runs `deploy/gce/vm-setup.sh` as root at every start. On production it must come from the approved release, so
nothing merged to a branch can reach the server before it's released. `create-staging.sh` sets new servers up this way.
To check a server, run this on it:

```bash
curl -fsS -H 'Metadata-Flavor: Google' http://metadata.google.internal/computeMetadata/v1/instance/attributes/startup-script
```

It should build the address from the `release` setting (`refs/tags/...`), not name a branch. If it names one, replace the
VM's startup script (VM instances > the server > Edit) with the `BOOT` text in `deploy/gce/create-staging.sh`. Saving
restarts nothing. A change to `vm-setup.sh` therefore needs a release, and going back to an older release also brings back
its setup script.

## Mac fallback host

For keeping the store up if both cloud hosts are unavailable.

1. Clone the repo to `~/dogecoin.store`, create `.venv`, and run `pip install -r requirements.txt`.
2. Put production settings in `~/Library/Application Support/DogecoinStore/store.env` (chmod 600).
3. Restore the latest backup into `STORE_DATA_DIR` (see `docs/BACKUP.md`).
4. Load `deploy/macos/ca.bossbuilders.dogecoin-store.plist` with `launchctl`.
5. Expose it with a tunnel you control (for example Cloudflare Tunnel), and point DNS at the tunnel only during failover.

Only one host may take orders at a time. Two live databases would split orders. Fail over by restoring the newest backup, not by running two in parallel.

## Static fallback (GitHub Pages)

The static marketplace already on GitHub Pages stays as the last-resort page. When the app takes over `dogecoin.store`:

1. Change the repo's `CNAME` to `fallback.dogecoin.store`, and add DNS `CNAME fallback → bossbuilders.github.io`.
2. Point the `dogecoin.store` A/AAAA records at the app server.
3. nginx already redirects to `https://fallback.dogecoin.store/` on 502/503/504.

## Monitoring

* `GET /healthz`: uptime check every minute (e.g. UptimeRobot or DigitalOcean Monitoring).
* `journalctl -u dogecoin-store -u dogecoin-store-payments`: app and payment-checker logs. Repeated `chain_errors` means the blockchain adapter is down.
* Admin overview lists anything blocking checkout (no receiving address, no shipping rates, stale exchange rate).
