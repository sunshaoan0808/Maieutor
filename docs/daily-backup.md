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
Description=Maieutor daily PostgreSQL backup
Requires=docker.service
After=docker.service
[Service]
Type=oneshot
WorkingDirectory=/home/cloudcli/projects/mnemox
Environment=MNEMOX_BACKUP_DIR=/var/backups/mnemox
Environment=MNEMOX_BACKUP_KEEP=14
ExecStart=/usr/bin/bash /home/cloudcli/projects/mnemox/scripts/backup_db.sh
```

`/etc/systemd/system/mnemox-db-backup.timer`:
```ini
[Unit]
Description=Run Maieutor database backups daily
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
