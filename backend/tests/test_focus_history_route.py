"""Read-only history API preserves user scope, dates and canonical inclusion."""
from datetime import date
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.routers import profile


@pytest.mark.asyncio
async def test_history_supports_alltime_and_reports_truncation(monkeypatch):
    calls = []

    async def fake_read(db, uid, *, first_day=None, last_day=None):
        calls.append((uid, first_day, last_day))
        return [
            SimpleNamespace(local_date="2025-07-02", included=True),
            SimpleNamespace(local_date="2026-11-15", included=False),
        ], {"today": date(2026, 11, 15), "time_zone": "Asia/Shanghai",
            "truncated": True}

    monkeypatch.setattr(profile, "read_focus_date_range", fake_read)
    user = SimpleNamespace(id=432)
    outcome = await profile.get_focus_evidence_history(
        first_date=None, last_date=None, db=object(), current_user=user,
    )
    assert calls[0][0] == 432
    assert calls[0][1:] == (None, None)
    assert outcome["window"]["first_local_date"] == "2025-07-02"
    assert outcome["window"]["last_local_date"] == "2026-11-15"
    assert outcome["coverage"] == {"truncated": True, "excluded_record_count": 1}
    assert len(outcome["records"]) == 2


@pytest.mark.asyncio
async def test_history_respects_explicit_calendar_window_and_rejects_inversion(monkeypatch):
    async def fake_read(db, uid, *, first_day, last_day):
        assert uid == 7 and first_day == date(2026, 10, 1)
        assert last_day == date(2026, 10, 31)
        return [], {"today": date(2026, 11, 15), "time_zone": "UTC",
                    "truncated": False}
    monkeypatch.setattr(profile, "read_focus_date_range", fake_read)
    result = await profile.get_focus_evidence_history(
        first_date=date(2026, 10, 1), last_date=date(2026, 10, 31),
        db=object(), current_user=SimpleNamespace(id=7),
    )
    assert result["window"]["days"] == 31
    assert result["records"] == []
    with pytest.raises(HTTPException) as exc:
        await profile.get_focus_evidence_history(
            first_date=date(2026, 10, 31), last_date=date(2026, 10, 1),
            db=object(), current_user=SimpleNamespace(id=7),
        )
    assert exc.value.status_code == 422

@pytest.mark.asyncio
async def test_history_reads_actual_owned_records_across_years_with_timezone(tmp_path):
    """Actual DB integration: older dates, duration, hours and user isolation."""
    from datetime import datetime, timedelta
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from app.database import Base
    import app.models  # noqa: F401
    from app.models.user import User
    from app.models.coach import CoachPreference
    from app.models.pomodoro import Pomodoro

    engine = create_async_engine("sqlite+aiosqlite:///" + str(tmp_path / "focus-history.db"))
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions() as db:
            owner = User(username="history_owner", email="history@example.invalid", hashed_password="hash")
            other = User(username="history_other", email="history2@example.invalid", hashed_password="hash")
            db.add_all([owner, other]); await db.flush()
            db.add(CoachPreference(user_id=owner.id, time_zone="Asia/Shanghai"))
            for uid, when, minutes, title in [
                (owner.id, datetime(2025, 8, 10, 13), 25, "Old RAG"),
                (owner.id, datetime(2026, 10, 15, 14), 30, "Recent Agent"),
                (other.id, datetime(2026, 10, 15, 14), 999, "Private other user"),
            ]:
                db.add(Pomodoro(
                    user_id=uid, task_name=title, time_basis="utc", record_origin="recorded",
                    started_at=when - timedelta(minutes=minutes), ended_at=when,
                    duration=minutes, planned_duration=minutes, actual_duration=minutes,
                    completed=True,
                ))
            await db.commit()
            result = await profile.get_focus_evidence_history(
                first_date=None, last_date=None, db=db, current_user=SimpleNamespace(id=owner.id),
            )
            valid = [row for row in result["records"] if row.included]
            assert len(valid) == 2
            assert sorted(row.actual_minutes for row in valid) == [25, 30]
            assert {row.task_name for row in valid} == {"Old RAG", "Recent Agent"}
            assert {row.local_hour for row in valid} == {21, 22}
            assert result["time_zone"] == "Asia/Shanghai"
            assert result["window"]["first_local_date"] == "2025-08-10"
    finally:
        await engine.dispose()
