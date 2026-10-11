"""Canonical user-local calendar day without changing UTC database storage."""
from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from app.services.behavior_evidence_service import resolve_analysis_time_zone
from app.utils.utc import to_utc, utc_now_db


def date_in_zone(now: datetime, time_zone: str) -> date:
    return to_utc(now).astimezone(ZoneInfo(time_zone)).date()


async def user_today(
    db: AsyncSession, user_id: int, *, now: datetime | None = None,
) -> date:
    zone, _source = await resolve_analysis_time_zone(db, user_id)
    return date_in_zone(now or utc_now_db(), zone)
