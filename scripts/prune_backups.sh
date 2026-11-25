#!/usr/bin/env bash
# Enforce BOTH backup count and real creation-timestamp age. Safe to run alone
# even when scheduled PostgreSQL dumps are failing or the backup timer stopped.
# Usage: scripts/prune_backups.sh /absolute/backup/dir [keep_count] [age_days]
set -euo pipefail

backup_dir="${1:-}"
keep="${2:-14}"
max_days="${3:-14}"

if [[ "$backup_dir" != /* || ! "$keep" =~ ^[0-9]+$ || ! "$max_days" =~ ^[0-9]+$ ]] \
   || (( keep < 2 || keep > 365 || max_days < 1 || max_days > 14 )); then
    echo "Specify absolute backup directory, keep 2..365 and max age 1..14 days." >&2
    exit 64
fi
if [[ ! -d "$backup_dir" || -L "$backup_dir" ]]; then
    echo "Backup directory is absent or a symlink." >&2
    exit 66
fi

now="${MNEMOX_BACKUP_NOW_EPOCH:-$(date -u +%s)}"
if [[ ! "$now" =~ ^[0-9]+$ ]]; then
    echo "Invalid time." >&2
    exit 64
fi
cutoff=$((now - max_days * 86400))
mapfile -t dumps < <(find "$backup_dir" -maxdepth 1 -type f -name 'mnemox-postgres-*.dump' -printf '%f\n' | sort -r)
kept=0
removed=0
for name in "${dumps[@]}"; do
    if [[ ! "$name" =~ ^mnemox-postgres-([0-9]{8})T([0-9]{6})Z\.dump$ ]]; then
        continue
    fi
    stamp="${BASH_REMATCH[1]}"
    clock="${BASH_REMATCH[2]}"
    iso="${stamp:0:4}-${stamp:4:2}-${stamp:6:2}T${clock:0:2}:${clock:2:2}:${clock:4:2}Z"
    created="$(date -u -d "$iso" +%s 2>/dev/null)" || {
        echo "Cannot parse creation time for $name" >&2
        exit 65
    }
    if (( created > now )); then
        echo "Future-dated backup $name; refusing to prune." >&2
        exit 65
    fi
    dump="$backup_dir/$name"
    meta="$dump.metadata.json"
    checksum="$dump.sha256"
    if [[ ! -f "$meta" || ! -f "$checksum" || -L "$meta" || -L "$checksum" ]]; then
        if (( created < cutoff )); then
            # Incomplete, expired backups can still contain personal data.
            # They have no recovery value and must not bypass the age limit.
            [[ -L "$dump" || -L "$meta" || -L "$checksum" ]] && {
                echo "Unsafe symlink in incomplete backup: $name" >&2
                exit 65
            }
            rm -f -- "$dump" "$meta" "$checksum"
            echo "Removed expired incomplete backup: $name" >&2
            removed=$((removed + 1))
            continue
        fi
        echo "Incomplete backup bundle: $name" >&2
        exit 65
    fi
    if (( created < cutoff || kept >= keep )); then
        rm -f -- "$dump" "$meta" "$checksum"
        removed=$((removed + 1))
    else
        kept=$((kept + 1))
    fi
done
# Scrub stale partial artifacts whose timestamp proves they are over age.
for partial in "$backup_dir"/mnemox-postgres-*.partial; do
    [[ -f "$partial" && ! -L "$partial" ]] || continue
    base="$(basename "$partial")"
    if [[ "$base" =~ ^mnemox-postgres-([0-9]{8})T([0-9]{6})Z\.dump(\.metadata\.json|\.sha256)?\.partial$ ]]; then
        stamp="${BASH_REMATCH[1]}"
        clock="${BASH_REMATCH[2]}"
        iso="${stamp:0:4}-${stamp:4:2}-${stamp:6:2}T${clock:0:2}:${clock:2:2}:${clock:4:2}Z"
        created="$(date -u -d "$iso" +%s 2>/dev/null)" || exit 65
        if (( created < cutoff )); then rm -f -- "$partial"; fi
    fi
done
echo "Backup retention: kept=$kept removed=$removed (max_days=$max_days, keep=$keep)"
