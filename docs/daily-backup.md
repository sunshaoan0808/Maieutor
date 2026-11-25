# Daily database backups (prepare now, activate only during approved deployment)

The repository includes `scripts/backup_db.sh`. It calls the existing
`scripts/backup_postgres.sh` (PostgreSQL 16 custom dump + checksum + metadata),
then retains the newest 14 complete backups (configurable via
`MNEMOX_BACKUP_KEEP`). A failed dump never triggers pruning.

Example run, after deployment has been verified:

```bash
MNEMOX_BACKUP_DIR=/var/backups/mnemox MNEMOX_BACKUP_KEEP=14 ./scripts/backup_db.sh
```

To enable daily systemd execution, install the following example units
with the correct project path and a root-owned backup destination.
Do **not** place secrets in the units or commit them to Git.

`/etc/systemd/system/mnemox-db-backup.service`:
```ini
[Unit]
Description=Mnemox daily PostgreSQL backup
Requires=docker.service
After=docker.service
[Service]
Type=oneshot
WorkingDirectory=/opt/maieutor
Environment=MNEMOX_BACKUP_DIR=/var/backups/mnemox
Environment=MNEMOX_BACKUP_KEEP=14
ExecStart=/usr/bin/bash /opt/maieutor/scripts/backup_db.sh
```

`/etc/systemd/system/mnemox-db-backup.timer`:
```ini
[Unit]
Description=Run Mnemox database backups daily
[Timer]
OnCalendar=*-*-* 03:00:00
Persistent=true
[Install]
WantedBy=timers.target
```

After confirming the existing Compose project and backup directory:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now mnemox-db-backup.timer
sudo systemctl list-timers mnemox-db-backup.timer
```

**Recovery:** run `scripts/verify_postgres_backup.sh` against a disposable
database before relying on a backup. Use versioned image tags and documented
rollback configuration; never use `docker compose up --build` for release.

## U3 / D4: hard 14-day limit and deletion replay (before public launch)

**Keeping the latest 14 dumps is not a 14-day retention policy.** A daily
backup timer can be paused for months; an old dump then remains indefinitely.
The new scripts/prune_backups.sh enforces both a *creation-timestamp age
limit* (14 days) and the configured count on complete backup bundles.
Expired partial and incomplete dumps are also pruned. It accepts only the
repository's timestamped dump filename pattern and does not delete unrelated
files. The backup filename is stamped at creation; touching file mtime does
not change its retention eligibility.

Run the age-only cleanup independently of the backup job, including after an
outage when new pg_dump operations might fail:

    MNEMOX_BACKUP_DIR=/var/backups/mnemox
    /opt/maieutor/scripts/prune_backups.sh "$MNEMOX_BACKUP_DIR" 14 14

Enable a **separate** systemd timer during *approved deployment* (not during
development). It should run daily, use a persistent catch-up timer, and not
depend on PostgreSQL or the dump timer:

    # /etc/systemd/system/mnemox-backup-prune.service
    [Unit]
    Description=Enforce 14-day backup age limit
    [Service]
    Type=oneshot
    ExecStart=/usr/bin/bash /opt/maieutor/scripts/prune_backups.sh /var/backups/mnemox 14 14

    # /etc/systemd/system/mnemox-backup-prune.timer
    [Unit]
    Description=Daily backup expiry independent of dump success
    [Timer]
    OnCalendar=*-*-* 04:00:00
    Persistent=true
    [Install]
    WantedBy=timers.target

During an approved release, enable both mnemox-db-backup.timer and
mnemox-backup-prune.timer. Monitor their last successful runs; an offline
host cannot delete its local files until it is back online. An independent
external retention policy is required for any later offsite copies.

**IMPORTANT after restoring an older SQL snapshot**: The independent
fsynced data/account_deletions.jsonl journal records accounts previously
deleted; the journal is NOT part of PostgreSQL dumps. Restore it alongside
the data volume. Before opening any public listener, run the U3 CLI action
python -m app.cli.accounts reapply-deletions, confirm pending jobs completed
and re-check inactive users. A startup guard blocks serving any previously
deleted user accidentally resurrected by a restored SQL snapshot. Never
discard this journal when restoring a database; protect it with 0600 file
permissions and back it up separately from SQL.
