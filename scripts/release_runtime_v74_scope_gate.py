"""Fail-closed v74 Agent Runtime and learning-evidence release scope gate.

Diff against the actual live v73 image source hashes. New unrelated
worktree files must never slip into production unnoticed.
"""
from __future__ import annotations

import hashlib
import os
import sys

import release_scope_gate as base

BACKEND = {
    "alembic/versions/20261117_74_execution_journal.py",
    "app/models/__init__.py",
    "app/models/execution_journal.py",
    "app/routers/chat.py",
    "app/routers/execution_runs.py",
    "app/routers/learning_outcomes.py",
    "app/services/agent_execution_stream.py",
    "app/services/execution_journal.py",
}
FRONTEND = {
    "src/features/coach/TurnProcess.test.tsx",
    "src/features/coach/TurnProcess.tsx",
    "src/features/coach/executionTimeline.module.css",
    "src/i18n/en-US.json",
    "src/services/chatApi.ts",
}
base.APPROVED_BACKEND = BACKEND
base.APPROVED_FRONTEND = FRONTEND


def revision() -> str:
    digest = hashlib.sha256(b"mnemox-runtime-v74-verified-qa")
    for root, source_files in (("backend", BACKEND), ("frontend", FRONTEND)):
        for relative in sorted(source_files):
            path = base.ROOT / root / relative
            if not path.is_file():
                raise RuntimeError(f"Missing release source: {path}")
            digest.update(f"{root}/{relative}\0".encode())
            digest.update(path.read_bytes())
    return digest.hexdigest()[:40]


if __name__ == "__main__":
    checksum = revision()
    print(f"CONTENT_REVISION={checksum}", file=sys.stderr)
    expected = os.environ.get("MNEMOX_EXPECTED_REVISION")
    if expected and expected != checksum:
        raise SystemExit(f"Release source changed: {checksum} != {expected}")
    sys.exit(base.main())
