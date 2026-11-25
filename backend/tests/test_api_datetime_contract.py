"""Strict HTTP timestamp contract: reject naive instants, preserve plain dates."""
from __future__ import annotations

from datetime import datetime

import pytest
from pydantic import BaseModel

from app.utils.utc import UtcDateTime, UTC
from conftest import assert_response_datetime_zones


def test_contract_accepts_explicit_timezone_and_plain_date() -> None:
    assert_response_datetime_zones(
        {
            "date": "2026-10-13",
            "events": [{"created_at": "2026-10-13T07:30:00Z"}],
            "updated_at": "2026-10-13 15:30:00+08:00",
        }, "/api/test",
    )


def test_contract_rejects_nested_naive_timestamps_with_field_path() -> None:
    with pytest.raises(pytest.fail.Exception, match=r"items\[0\]\.created_at"):
        assert_response_datetime_zones(
            {"items": [{"created_at": "2026-10-13 07:30:00"}]}, "/api/test",
        )


def test_pydantic_datetime_serializer_has_utc_z_suffix() -> None:
    class ClockOut(BaseModel):
        current: UtcDateTime

    naive = ClockOut(current=datetime(2026, 10, 13, 7, 30)).model_dump(mode="json")
    aware = ClockOut(current=datetime(2026, 10, 13, 7, 30, tzinfo=UTC)).model_dump(mode="json")
    assert naive == aware == {"current": "2026-10-13T07:30:00Z"}
