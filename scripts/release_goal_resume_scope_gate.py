"""Fail-closed release gate for goal-based outcomes + Agent resume v2.

Diffs the current worktree against the ACTUAL previously deployed P0/P1/P2
images and permits only the new, reviewed feature file list. A content-derived
revision is checked before deployment, never passed off as a Git commit.
"""
import hashlib
import os
import sys
from pathlib import Path

import release_scope_gate as base

BACKEND = {
    "alembic/versions/20261117_73_goal_outcomes.py",
    "app/ai/turn_runtime.py", "app/main.py", "app/models/__init__.py",
    "app/models/chat.py", "app/models/outcome.py",
    "app/routers/chat.py", "app/routers/execution_resume.py",
    "app/routers/execution_runs.py", "app/routers/goals.py",
    "app/routers/learning.py", "app/routers/learning_outcomes.py",
    "app/services/outcome_service.py",
}
FRONTEND = {
    "src/features/coach/CoachPage.tsx",
    "src/features/coach/TurnProcess.test.tsx", "src/features/coach/TurnProcess.tsx",
    "src/features/coach/Turns.tsx", "src/features/coach/executionTimeline.module.css",
    "src/features/coach/useChatController.ts", "src/features/companion/QuickChat.tsx",
    "src/features/learning/EvalDialog.tsx",
    "src/features/learning/OutcomeRemediationActions.test.tsx",
    "src/features/learning/OutcomeRemediationActions.tsx",
    "src/features/roadmap/GoalOutcomePanel.test.tsx",
    "src/features/roadmap/GoalOutcomePanel.tsx",
    "src/features/roadmap/RoadmapPage.tsx",
    "src/features/roadmap/goalOutcome.module.css",
    "src/features/today/TodayPage.tsx", "src/i18n/en-US.json",
    "src/services/chatApi.ts", "src/services/outcomeApi.ts",
}

base.APPROVED_BACKEND = BACKEND
base.APPROVED_FRONTEND = FRONTEND


def revision() -> str:
    digest = hashlib.sha256(b"mnemox-goal-outcomes-agent-resume-v2-release")
    for root, group in (("backend", BACKEND), ("frontend", FRONTEND)):
        for relative in sorted(group):
            path = base.ROOT / root / relative
            if not path.is_file():
                raise RuntimeError(f"Missing candidate release source: {path}")
            digest.update(f"{root}/{relative}\0".encode())
            digest.update(path.read_bytes())
    return digest.hexdigest()[:40]


if __name__ == "__main__":
    checksum = revision()
    print("CONTENT_REVISION=" + checksum, file=sys.stderr)
    expected = os.getenv("MNEMOX_EXPECTED_REVISION")
    if expected is not None and checksum != expected:
        raise SystemExit(f"Source changed after approval: {checksum} != {expected}")
    raise SystemExit(base.main())
