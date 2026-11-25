"""Only completed real learning events may produce completion evidence."""
from datetime import datetime
import pytest
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from app.database import Base
from app.models.user import User
from app.models.pomodoro import Pomodoro
from app.models.question import ReviewSchedule
from app.services.coach_sleep_service import replay_evidence


@pytest.mark.asyncio
async def test_sleep_evidence_does_not_claim_interrupted_activity_completed():
    import app.models  # noqa: F401
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as db:
            db.add(User(id=301, username="sleep_evidence_1", email="sleep_evidence_1@example.org", hashed_password="fake"))
            db.add(User(id=302, username="sleep_evidence_2", email="sleep_evidence_2@example.org", hashed_password="fake"))
            db.add_all([
                Pomodoro(user_id=301, started_at=datetime(2026, 11, 13, 13), ended_at=datetime(2026, 11, 13, 14), completed=False, duration=25, task_name="abandoned"),
                Pomodoro(user_id=301, started_at=datetime(2026, 11, 13, 13), ended_at=datetime(2026, 11, 13, 14), completed=True, duration=20, task_name="actual focus"),
                Pomodoro(user_id=302, started_at=datetime(2026, 11, 13, 13), ended_at=datetime(2026, 11, 13, 14), completed=True, duration=15, task_name="other learner"),
                ReviewSchedule(user_id=301, item_type="chapter", item_id=901, status="skipped", completed_at=datetime(2026, 11, 13, 14)),
                ReviewSchedule(user_id=301, item_type="chapter", item_id=902, status="completed", completed_at=datetime(2026, 11, 13, 14)),
            ])
            await db.commit()
        async with factory() as db:
            evidence = await replay_evidence(db, 301, datetime(2026, 11, 13).date(), "UTC")
            names = [x["source"].split(":")[0] for x in evidence]
            assert names.count("pomodoro") == 1
            assert names.count("review") == 1
            assert "actual focus" in evidence[1]["quote"] or any("actual focus" in e["quote"] for e in evidence)
            assert not any("abandoned" in e["quote"] or "other learner" in e["quote"] for e in evidence)
    finally:
        await engine.dispose()
