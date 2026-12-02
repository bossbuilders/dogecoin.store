# Backup and recovery

## What to back up

| Data | Where | How |
|---|---|---|
| Database (products, orders, payments, users, settings, audit log) | `$STORE_DATA_DIR/store.sqlite` | `flask --app store.app backup` (SQLite online backup API; safe while running) |
| Uploaded images | `$STORE_DATA_DIR/uploads/` | copied by the same command |
| Secrets | `/etc/dogecoin-store/store.env` | keep a copy in your password manager, **not** in GitHub |
| Code | GitHub | tagged releases |

There are **no wallet keys** to back up. The store never holds any. Receiving
addresses are just settings; the keys behind them live in the owner's wallet,
backed up by the owner.

## Schedule

* `dogecoin-store-backup.timer` runs every 6 hours and keeps the newest 30 (about 7 days) in `$STORE_DATA_DIR/backups/`.
* **Off-site copy (required):** sync `backups/` to storage on a different provider from the host. For example, a DigitalOcean Spaces or Google Cloud Storage bucket with versioning, using `rclone sync` from a second timer. Encrypt with `rclone crypt` or `age` before upload, because the database holds customer emails and addresses.
* Before every release or schema change, run `flask --app store.app backup` by hand.

## Restore

```bash
sudo systemctl stop dogecoin-store dogecoin-store-payments.timer
cd /var/lib/dogecoin-store
sudo -u dogestore cp store.sqlite store.sqlite.before-restore           # keep the broken copy
sudo -u dogestore cp backups/store-YYYYMMDD-HHMMSS.sqlite store.sqlite
sudo -u dogestore rm -f store.sqlite-wal store.sqlite-shm
sudo -u dogestore rsync -a backups/uploads-YYYYMMDD-HHMMSS/ uploads/
sudo -u dogestore sqlite3 store.sqlite "PRAGMA integrity_check;"         # must print: ok
sudo systemctl start dogecoin-store dogecoin-store-payments.timer
```

After a restore, the payment checker re-reads the blockchain for every open or
recently expired request. Payments made while the store was down are still
found: on time ones confirm normally, late ones go to **Needs review**.

## Recovery drills

Once a month on staging: restore the latest production backup, run
`PRAGMA integrity_check`, open five recent orders in admin, and record the time it took.
