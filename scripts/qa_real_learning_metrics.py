"""Read-only Beta learning-quality counters. Excludes the QA demonstration account.

Usage in the deployed backend container:
  docker exec -i mnemox-backend-1 python - < scripts/qa_real_learning_metrics.py
This script does not read answer text, memory text, secrets, or per-person data.
It never promotes a score into mastery and never writes records.
"""
from __future__ import annotations

import asyncio
import json
from datetime import timedelta

from sqlalchemy import func, select

import app.models  # noqa: F401
from app.database import async_session_maker, close_db
from app.models.goal import Goal
from app.models.learning_event import LearningEvent
from app.models.memory import UserMemory
from app.models.outcome import OutcomeRetest
from app.models.progress import OutputEvaluation
from app.models.user import User
from app.utils.utc import utc_now_db

QA_USERNAMES = ("test", "demo", "qa")


async def run() -> None:
    cutoff = utc_now_db() - timedelta(days=14)
    try:
        async with async_session_maker() as db:
            qa = list(await db.scalars(select(User.id).where(func.lower(User.username).in_(QA_USERNAMES))))
            qa_ids = tuple(qa)
            def real_only(column):
                return column.not_in(qa_ids) if qa_ids else column.is_not(None)
            counters = {
                "excluded_test_accounts": len(qa),
                "real_accounts": await db.scalar(select(func.count()).select_from(User).where(real_only(User.id))),
                "real_goals": await db.scalar(select(func.count()).select_from(Goal).where(real_only(Goal.user_id))),
                "real_learning_events_14d": await db.scalar(
                    select(func.count()).select_from(LearningEvent).where(
                        real_only(LearningEvent.user_id), LearningEvent.timestamp >= cutoff
                    )
                ),
                "real_output_evaluations": await db.scalar(
                    select(func.count()).select_from(OutputEvaluation).where(real_only(OutputEvaluation.user_id))
                ),
                "real_retests_completed": await db.scalar(
                    select(func.count()).select_from(OutcomeRetest).where(
                        real_only(OutcomeRetest.user_id),
                        OutcomeRetest.status.in_(("passed", "failed", "awaiting_review")),
                    )
                ),
                "real_verified_independent_retests": await db.scalar(
                    select(func.count()).select_from(OutcomeRetest).where(
                        real_only(OutcomeRetest.user_id),
                        OutcomeRetest.status == "passed",
                        OutcomeRetest.answer_without_hints.is_(True),
                        OutcomeRetest.evidence_quality == "answer_key",
                    )
                ),
                "real_confirmed_memories": await db.scalar(
                    select(func.count()).select_from(UserMemory).where(
                        real_only(UserMemory.user_id), UserMemory.review_status == "confirmed",
                        UserMemory.status == "active",
                    )
                ),
                "qa_synthetic_events": await db.scalar(
                    select(func.count()).select_from(LearningEvent).where(
                        LearningEvent.user_id.in_(qa_ids), LearningEvent.source == "qa_fixture"
                    )
                ) if qa_ids else 0,
            }
            summary = {key: int(value or 0) for key, value in counters.items()}
            summary["learning_effect_verified"] = False
            summary["next_evidence_needed"] = (
                "Independent real-user attempts, delayed retests, strategy changes, and 7-14 day followup"
                if summary["real_retests_completed"] == 0 else "Independent longitudinal comparison required"
            )
            print(json.dumps(summary, ensure_ascii=False, sort_keys=True))
            await db.rollback()
    finally:
        await close_db()


if __name__ == "__main__":
    asyncio.run(run())
