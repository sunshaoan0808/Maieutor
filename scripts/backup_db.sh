#!/usr/bin/env bash
# Daily Maieutor DB backup. Do not delete anything if the new dump fails.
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
# Retain complete, checksum-verified backup bundles; never delete unrelated files.
mapfile -t dumps < <(find "$backup_dir" -maxdepth 1 -type f -name 'mnemox-postgres-*.dump' -printf '%f\n' | sort -r)
for ((i=keep; i<${#dumps[@]}; i++)); do
  name="${dumps[i]}"
  if [[ -f "$backup_dir/$name.metadata.json" && -f "$backup_dir/$name.sha256" ]]; then
    rm -f -- "$backup_dir/$name" "$backup_dir/$name.metadata.json" "$backup_dir/$name.sha256"
  fi
done
