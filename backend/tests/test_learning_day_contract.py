from datetime import datetime, timedelta, timezone

import pytest
from test_external_connector_migration import isolated_database_url, migrated_database, migrated_database_url  # noqa: F401
from test_first_party_outcome_loop import site, bank, seed_bank  # noqa: F401
from app.models.adaptive_schedule import LearningAvailability
from app.services.rolling_study_service import compute_lesson_budget
from app.services.coach_time_service import local_day_utc_bounds


@pytest.mark.parametrize('zone, start, end, local_date', [
    ('Asia/Shanghai', '2026-12-31T16:00', '2027-01-01T16:00', '2027-01-01'),
    ('UTC', '2027-01-01T00:00', '2027-01-02T00:00', '2027-01-01'),
    ('America/Los_Angeles', '2026-03-08T08:00', '2026-03-09T07:00', '2026-03-08'),
    ('America/Los_Angeles', '2026-11-01T07:00', '2026-11-02T08:00', '2026-11-01'),
])
def test_half_open_day_including_dst(zone, start, end, local_date):
    left, right = datetime.fromisoformat(start), datetime.fromisoformat(end)
    tick = timedelta(microseconds=1)
    for instant in (left, right - tick):
        day, lower, upper = local_day_utc_bounds(instant.replace(tzinfo=timezone.utc), time_zone=zone)
        assert (day.isoformat(), lower, upper) == (local_date, left, right)
    assert local_day_utc_bounds(left - tick, time_zone=zone)[2] == left
    assert local_day_utc_bounds(right, time_zone=zone)[1] == right


@pytest.mark.asyncio
@pytest.mark.parametrize('zone', [None, 'UTC', 'America/Los_Angeles', 'Asia/Shanghai'])
async def test_single_goal_does_not_override_learning_day(site, bank, zone):
    now = datetime(2026, 3, 8, 7, 30, tzinfo=timezone.utc)
    async with site.sessions.begin() as db:
        db.add(LearningAvailability(user_id=1, goal_id=bank.goal_id, time_zone='Asia/Shanghai'))
        await db.flush()
        snapshot = await compute_lesson_budget(db, 1, primary={'goal_id': bank.goal_id}, now=now, preloaded_zone=zone)
        day, _, end = local_day_utc_bounds(now, time_zone=zone or 'UTC')
        assert snapshot['_today'] == day
        assert datetime.fromisoformat(snapshot['expires_at']).replace(tzinfo=None) == end.replace(tzinfo=None)
