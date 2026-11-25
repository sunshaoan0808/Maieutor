#!/usr/bin/env bash
# Daily Mnemox DB backup. Do not delete anything if the new dump fails.
# Usage: MNEMOX_BACKUP_DIR=/absolute/path MNEMOX_BACKUP_KEEP=14 ./scripts/backup_db.sh
set -euo pipefail
script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
backup_dir="${MNEMOX_BACKUP_DIR:-}"
keep="${MNEMOX_BACKUP_KEEP:-14}"
if [[ "$backup_dir" != /* || ! "$keep" =~ ^[0-9]+$ ]] || (( keep < 2 || keep > 365 )); then
  echo "Specify absolute MNEMOX_BACKUP_DIR and MNEMOX_BACKUP_KEEP between 2 and 365." >&2
  exit 64
fi
"$script_dir/backup_postgres.sh" "$backup_dir"
# Count AND age limits apply to complete bundles. An independent prune-only
# timer must also run when database dumping is unavailable.
"$script_dir/prune_backups.sh" "$backup_dir" "$keep" 14
