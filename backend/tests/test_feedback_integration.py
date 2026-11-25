"""Application registration and independent daily reminder worker contracts."""
from datetime import datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
import app.models  # noqa: F401
from app.database import Base
from app.services.agent_runtime_worker import AgentRuntimeWorker


def test_feedback_routes_are_registered_once_at_public_paths():
    from app.main import app
    # FastAPI may defer included routers; OpenAPI resolves their public paths.
    routes = list(app.openapi()['paths'])
    assert '/api/quiz/chapters/{chapter_id}/start' in routes
    assert '/api/learning/day-progress' in routes
    assert '/api/learning/day-completion/claim' in routes
    assert '/api/learner-model/practice-feedback' in routes
    assert not any('/api/quiz/api/quiz' in path for path in routes)


@pytest.mark.asyncio
async def test_reminder_cycle_runs_without_proactive_users_every_five_minutes(tmp_path, monkeypatch):
    engine = create_async_engine('sqlite+aiosqlite:///' + str(tmp_path / 'worker.sqlite'))
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    reminder = AsyncMock(return_value=0)
    monkeypatch.setattr('app.services.review_reminders.run_review_reminder_cycle', reminder)
    worker = AgentRuntimeWorker(sessions, poll_interval_seconds=30)
    now = datetime(2026, 10, 15, 12, 0)
    try:
        first = await worker.run_once(now=now)
        await worker.run_once(now=now + timedelta(seconds=299))
        await worker.run_once(now=now + timedelta(seconds=300))
        assert first['scanned'] == 0
        assert reminder.await_count == 2
        assert reminder.await_args_list[0].kwargs['now'] == now
        assert reminder.await_args_list[1].kwargs['now'] == now + timedelta(seconds=300)
    finally:
        await engine.dispose()
