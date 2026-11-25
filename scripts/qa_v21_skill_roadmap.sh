#!/usr/bin/env bash
# Read a Skill using the pinned experimental SDK, then run the original MCP
# consumer in the backend virtualenv against a synthetic OAuth/SQLite fixture.
set -euo pipefail
sdk_python=${1:?usage: bash scripts/qa_v21_skill_roadmap.sh /path/to/skills-venv/bin/python}
repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
work=$(mktemp -d /tmp/mnemox-v21-skill-XXXXXXXX)
manifest="$work/manifest.json"
mkdir "$work/data"
cd "$work"
env -i PATH="$PATH" PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$repo/experiments/skills_gateway" \
    "$sdk_python" -m unittest -v test_gateway
env -i PATH="$PATH" PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$repo/experiments/skills_gateway" \
    "$sdk_python" - > "$manifest" <<'PY'
import asyncio
import json
from test_gateway import connect, create_experiment

async def snapshot():
    server, _, _, _ = create_experiment()
    async with connect(server) as client:
        uri = "skill://roadmap/SKILL.md"
        entry = await client.get_skill(uri)
        await client.read_skill(uri)
        metadata = entry.frontmatter.root["metadata"]
        print(json.dumps({"version": int(metadata["schema_version"]), "revision": metadata["revision"],
                          "slug": entry.frontmatter.name, "tools": metadata["used_tools"].split(",")}))

asyncio.run(snapshot())
PY
env -i PATH="$PATH" PYTHONPATH="$repo/backend" PYTHONDONTWRITEBYTECODE=1 ENVIRONMENT=test \
    "MNEMOX_DATA_DIR=$work/data" "DATABASE_URL=sqlite+aiosqlite:///$work/unused.db" \
    "MNEMOX_QA_SKILL_MANIFEST=$manifest" SECRET_KEY=v21-isolated-qa-only-signing-key-000000 \
    "$repo/backend/venv/bin/python" -m pytest -q -p no:cacheprovider "$repo/backend/tests/test_v21_skill_roadmap_handoff.py"
