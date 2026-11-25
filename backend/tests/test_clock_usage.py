"""Timezone safety: host-local clocks must never leak into naive-UTC storage."""
from __future__ import annotations

import ast
import os
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from app.services.coach_time_service import local_day_utc_bounds
from app.services import user_today as user_today_module
from app.utils.utc import UTC, to_utc_iso, utc_now_db


@pytest.fixture
def shanghai_host_timezone(monkeypatch):
    if not hasattr(time, "tzset"):
        pytest.skip("the host operating system does not support tzset")
    original = os.environ.get("TZ")
    monkeypatch.setenv("TZ", "Asia/Shanghai")
    time.tzset()
    try:
        yield
    finally:
        if original is None:
            monkeypatch.delenv("TZ", raising=False)
        else:
            monkeypatch.setenv("TZ", original)
        time.tzset()


def test_no_server_local_clock_calls_in_backend():
    app = Path(__file__).resolve().parents[1] / "app"
    violations = []
    forbidden_now = {"utcnow", "today"}
    for path in sorted(app.rglob("*.py")):
        if path.relative_to(app).as_posix() == "utils/utc.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                continue
            base = node.func.value
            if not isinstance(base, ast.Name):
                continue
            if base.id == "datetime" and (
                node.func.attr in forbidden_now or (
                    node.func.attr == "now" and not (node.args or node.keywords)
                )
            ):
                violations.append(f"{path.relative_to(app)}:{node.lineno} datetime.{node.func.attr}")
            if base.id == "date" and node.func.attr == "today":
                violations.append(f"{path.relative_to(app)}:{node.lineno} date.today")
            if base.id == "time" and node.func.attr == "localtime":
                violations.append(f"{path.relative_to(app)}:{node.lineno} time.localtime")
    assert not violations, "Host-local clock usage:\n" + "\n".join(violations)


def test_canonical_db_clock_is_utc_even_when_host_is_shanghai(shanghai_host_timezone):
    now = utc_now_db()
    real = datetime.now(UTC).replace(tzinfo=None)
    assert abs((now - real).total_seconds()) < 2
    assert to_utc_iso(now).endswith("Z")


def test_local_day_utc_bounds_midnight_crosses_utc_date(shanghai_host_timezone):
    now = datetime(2026, 10, 12, 16, 30)  # 2026-10-13 00:30 in Shanghai
    day, start, end = local_day_utc_bounds(now, time_zone="Asia/Shanghai")
    assert day == date(2026, 10, 13)
    assert start == datetime(2026, 10, 12, 16)
    assert end == start + timedelta(days=1)


@pytest.mark.asyncio
async def test_user_today_uses_saved_zone_not_server_zone(shanghai_host_timezone, monkeypatch):
    monkeypatch.setattr(user_today_module, "resolve_analysis_time_zone", AsyncMock(return_value=("America/Los_Angeles", "saved")))
    day = await user_today_module.user_today(None, 7, now=datetime(2026, 10, 13, 0, 30))
    assert day == date(2026, 10, 12)
