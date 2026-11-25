from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.config import Settings, settings
from app.services.memory_time_service import relative_memory_time, with_relative_time


@pytest.mark.parametrize("value,now,zone,expected", [
    ("2026-11-01T23:30:00Z", datetime(2026, 11, 2, 1), "Asia/Shanghai", "今天"),
    ("2026-11-01T23:30:00Z", datetime(2026, 11, 2, 1), "America/Los_Angeles", "今天"),
    ("2026-11-01T15:30:00Z", datetime(2026, 11, 2, 1), "Asia/Shanghai", "昨天"),
    ("2026-10-30", datetime(2026, 11, 2, 1), "Asia/Shanghai", "3 天前"),
    ("2026-10-12", datetime(2026, 11, 2, 1), "Asia/Shanghai", "上个月 12 号"),
    ("2025-09-17", datetime(2026, 11, 2, 1), "Asia/Shanghai", "去年 09-17"),
    ("2026-12-03", datetime(2026, 11, 2, 1), "Asia/Shanghai", "2026-12-03"),
    ("bad", datetime(2026, 11, 2, 1), "bad-zone", "记录时间未知"),
])
def test_relative_dates_follow_user_calendar(value, now, zone, expected):
    assert relative_memory_time(value, now=now, time_zone=zone) == expected


def test_projection_does_not_mutate_canonical_source_or_override_absolute_time(monkeypatch):
    monkeypatch.setattr(settings, "MEMORY_RELATIVE_TIME_ENABLED", True)
    content = {"created_at": "2026-11-01T15:30:00Z", "value": "约定"}
    request = SimpleNamespace(now=datetime(2026, 11, 2, 1), time_zone="Asia/Shanghai")
    projected = with_relative_time(content, request)
    assert projected["relative_time"] == "昨天"
    assert projected["created_at"] == content["created_at"]
    assert "relative_time" not in content
    monkeypatch.setattr(settings, "MEMORY_RELATIVE_TIME_ENABLED", False)
    assert with_relative_time(content, request) is content


def test_memory_defaults_keep_external_decision_off_and_can_disable_features():
    fields = Settings.model_fields
    for flag in ("MEMORY_MULTIGRAIN_ENABLED", "MEMORY_TIERS_ENABLED",
                 "MEMORY_CONSOLIDATION_ENABLED", "MEMORY_SEMANTIC_ENABLED"):
        assert fields[flag].default is True
    assert fields["MEMORY_DECISION_MODE"].default == "off"


@pytest.mark.asyncio
async def test_browser_timezone_matches_chat_clock_and_relative_memory_dates(monkeypatch):
    from unittest.mock import AsyncMock
    from app.services.context_policy import request_for_user
    from app.services.coach_time_service import current_time_line
    db = SimpleNamespace(scalar=AsyncMock(return_value='Asia/Shanghai'))
    now = datetime(2026,11,2,1)
    request = await request_for_user(db, 1, '你好', now=now,
                                   browser_time_zone='America/Los_Angeles')
    assert request.time_zone == 'America/Los_Angeles'
    assert request.target_scope['local_hour'] == 17
    assert '2026-11-01' in current_time_line(request.time_zone, now=now.replace(tzinfo=timezone.utc))
    monkeypatch.setattr(settings, 'MEMORY_RELATIVE_TIME_ENABLED', True)
    assert with_relative_time({'created_at':'2026-11-01T15:30:00Z'}, request)['relative_time'] == '今天'
