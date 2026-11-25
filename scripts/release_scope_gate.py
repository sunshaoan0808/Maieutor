#!/usr/bin/env python3
"""Fail closed if the current source differs unexpectedly from deployed images.

Compares backend Python sources and the frontend's embedded source manifest.
Read-only Docker operations; never imports secrets, runs a migration or alters a container.
"""
from __future__ import annotations
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
APPROVED_BACKEND = {
    "app/main.py",
    "app/routers/chat.py",
    "app/routers/execution_runs.py",
    "app/routers/interview_assessments.py",
    "app/services/agent_execution_stream.py",
}
APPROVED_FRONTEND = {
    "src/features/coach/CoachPage.tsx",
    "src/features/coach/S7Localization.test.tsx",
    "src/features/coach/TurnProcess.tsx",
    "src/features/coach/TurnProcess.test.tsx",
    "src/features/coach/Turns.tsx",
    "src/features/coach/useChatController.ts",
    "src/features/coach/executionRun.ts",
    "src/features/coach/executionRun.test.ts",
    "src/features/coach/executionTimeline.module.css",
    "src/features/companion/QuickChat.tsx",
    "src/features/learning/EvalDialog.tsx",
    "src/features/learning/EvalDialogInterview.test.tsx",
    "src/features/learning/InterviewRemediationPanel.tsx",
    "src/features/learning/InterviewRemediationPanel.test.tsx",
    "src/features/oauth/oauthText.ts",
    "src/features/roadmap/RoadmapPage.tsx",
    "src/features/roadmap/courseLabel.ts",
    "src/features/roadmap/courseLabel.test.ts",
    "src/features/settings/sections/PersonalTokensSection.tsx",
    "src/i18n/en-US.json",
    "src/services/chatApi.ts",
    "src/services/chatApi.test.ts",
    "src/services/learningApi.ts",
    "src/services/personalTokensApi.ts",
}

def docker_output(*args: str) -> str:
    return subprocess.check_output(
        ["docker", "run", "--rm", "--network", "none", "--entrypoint", args[0],
         args[1], *args[2:]], text=True, stderr=subprocess.PIPE)

def hash_path(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()

def main() -> int:
    raw = docker_output("sh", "mnemox-backend:latest", "-c",
        "find app alembic -type f -name '*.py' -exec sha256sum {} +")
    installed = {line.split(maxsplit=1)[1].strip(): line.split(maxsplit=1)[0]
                 for line in raw.splitlines() if line.strip()}
    current = {str(p.relative_to(ROOT / "backend")): hash_path(p)
               for directory in ("app", "alembic")
               for p in (ROOT / "backend" / directory).rglob("*.py")
               if p.is_file()}
    backend_diff = sorted(k for k in installed.keys() | current.keys()
                          if installed.get(k) != current.get(k))
    manifest = json.loads(docker_output("cat", "mnemox-frontend:latest",
                                         "/etc/mnemox-build-manifest.json"))
    prod = manifest["sources"]
    # Sources include application TS/CSS and tests; exclude generated assets and node_modules.
    local = {str(p.relative_to(ROOT / "frontend")): hash_path(p)
             for p in (ROOT / "frontend/src").rglob("*")
             if p.is_file() and p.suffix in {".ts", ".tsx", ".css", ".json"}}
    # Some manifest sources are outside src. They are tracked by git diff checks.
    frontend_diff = sorted(k for k in prod.keys() | local.keys()
                           if k.startswith("src/") and prod.get(k) != local.get(k))
    bad_backend = sorted(set(backend_diff) - APPROVED_BACKEND)
    bad_frontend = sorted(set(frontend_diff) - APPROVED_FRONTEND)
    result = {
        "ok": not bad_backend and not bad_frontend,
        "backend_changed": backend_diff,
        "frontend_changed": frontend_diff,
        "unexpected_backend": bad_backend,
        "unexpected_frontend": bad_frontend,
        "current_frontend_revision": manifest.get("revision", "unknown"),
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1

if __name__ == "__main__":
    sys.exit(main())
