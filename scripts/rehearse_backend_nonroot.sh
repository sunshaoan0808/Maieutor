#!/usr/bin/env bash
# Stage 7: production-volume layout rehearsal with fresh throwaway volumes.
# Never touches existing Compose project volumes or starts the live service.
set -euo pipefail

image="${1:-maieutor-o8-nonroot-verify:local}"
unique="maieutor-o8-rehearsal-$$-$(date -u +%s)"
runtime="${unique}-runtime"
uploads="${unique}-uploads"
vectors="${unique}-chroma"

cleanup() {
  docker volume rm "$runtime" "$uploads" "$vectors" >/dev/null 2>&1 || true
}
trap cleanup EXIT INT TERM

for volume in "$runtime" "$uploads" "$vectors"; do
  docker volume create --label 'maieutor.rehearsal=true' "$volume" >/dev/null
done

# Mirror the one-time Compose initializer, *only* on these new volumes.
docker run --rm \
  --mount "type=volume,source=$runtime,target=/mnt/runtime" \
  --mount "type=volume,source=$uploads,target=/mnt/uploads" \
  --mount "type=volume,source=$vectors,target=/mnt/chromadb" \
  --entrypoint sh alpine:3.21 -c '
    set -eu
    for path in /mnt/runtime /mnt/uploads /mnt/chromadb; do
      test -d "$path"
      test ! -L "$path"
      chown -R 10001:10001 "$path"
    done
  '

docker run --rm -i \
  --mount "type=volume,source=$runtime,target=/app/data" \
  --mount "type=volume,source=$uploads,target=/app/data/uploads" \
  --mount "type=volume,source=$vectors,target=/app/data/chromadb" \
  -e MNEMOX_DATA_DIR=/app/data \
  -e SECRET_KEY=nonroot-volume-rehearsal-only-secret-48-bytes \
  -e DATABASE_URL=sqlite+aiosqlite:////app/data/rehearsal.sqlite \
  --entrypoint python "$image" - <<'PY'
import os
from pathlib import Path
from zipfile import ZipFile

assert os.getuid() == 10001, f"Expected UID 10001, got {os.getuid()}"
assert os.getgid() == 10001

data = Path("/app/data")
(data / "uploads" / "images" / "12").mkdir(parents=True, exist_ok=True)
(data / "exports" / "12").mkdir(parents=True, exist_ok=True)
(data / "uploads" / "document.md").write_text("# Rehearsal document\n", encoding="utf-8")
(data / "uploads" / "images" / "12" / "test.png").write_bytes(b"temporary image content")
with ZipFile(data / "exports" / "12" / "test.zip", "w") as archive:
    archive.writestr("manifest.json", '{"rehearsal": true}')

from alembic import command
from app.database import _alembic_config
from sqlalchemy import create_engine, text

command.upgrade(_alembic_config("sqlite+aiosqlite:////app/data/rehearsal.sqlite"), "head")
engine = create_engine("sqlite:////app/data/rehearsal.sqlite")
with engine.connect() as conn:
    revision = conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
print("Non-root SQLite schema revision:", revision)

import chromadb
collection = chromadb.PersistentClient(path=str(data / "chromadb")).get_or_create_collection("rehearsal-only")
collection.add(ids=["one"], documents=["non-root writable"], metadatas=[{"user_id": "12"}])
assert collection.get(ids=["one"], include=[])["ids"] == ["one"]
print("PASS: nonroot UID/GID=10001; upload, image, ZIP, SQLite and Chroma writes.")
PY

echo "Only temporary labeled rehearsal volumes were used and will be removed."
