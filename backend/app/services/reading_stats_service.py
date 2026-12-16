"""阅读时长统计：心跳续接会话，并按用户时区聚合今日/窗口/连续天数。

会话只在心跳间隔不超过 120 秒时续接，超过则视为新的一段。统计口径统一按
会话 ``started_at`` 换算到用户时区后的本地日期归属（跨午夜也算开始日）。
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Iterable
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.reading_session import ReadingSession
from app.services.behavior_evidence_service import resolve_analysis_time_zone
from app.utils.utc import to_db_utc, to_utc, utc_now_db

HEARTBEAT_GAP_SECONDS = 120
VALID_MODES = ("text", "pdf", "epub")
DEFAULT_MODE = "text"


def _normalized_mode(value: str | None) -> str:
    """只认 text / pdf / epub，其余回落到 text。"""
    text = str(value or "").strip().lower()
    return text if text in VALID_MODES else DEFAULT_MODE


def compute_streak(daily_seconds: dict[date, int], today: date) -> int:
    """从今天起往前数连续有阅读记录的天数。

    今天还没有记录时给一天宽限：昨天有记录就从昨天起算，否则为 0。
    """
    cursor = today
    if daily_seconds.get(today, 0) <= 0:
        yesterday = today - timedelta(days=1)
        if daily_seconds.get(yesterday, 0) <= 0:
            return 0
        cursor = yesterday
    streak = 0
    while daily_seconds.get(cursor, 0) > 0:
        streak += 1
        cursor -= timedelta(days=1)
    return streak


def build_reading_stats(
    sessions: Iterable[ReadingSession],
    *,
    zone: ZoneInfo,
    today: date,
    days: int,
) -> dict:
    """把窗口内的会话聚合成接口返回结构；纯函数，便于单测。"""
    first_day = today - timedelta(days=days - 1)
    daily_seconds = {first_day + timedelta(days=i): 0 for i in range(days)}
    hourly = [0] * 24

    for row in sessions:
        local = to_utc(row.started_at).astimezone(zone)
        local_day = local.date()
        if local_day not in daily_seconds:
            continue
        seconds = int(row.duration_seconds or 0)
        daily_seconds[local_day] += seconds
        hourly[local.hour] += seconds

    peak_hour = None
    if hourly and max(hourly) > 0:
        peak_hour = hourly.index(max(hourly))

    daily = [
        {"date": day.isoformat(), "seconds": daily_seconds[day]}
        for day in sorted(daily_seconds)
    ]
    return {
        "days": days,
        "time_zone": zone.key,
        "today_seconds": int(daily_seconds.get(today, 0)),
        "window_seconds": int(sum(daily_seconds.values())),
        "streak_days": compute_streak(daily_seconds, today),
        "peak_hour": peak_hour,
        "hourly": hourly,
        "daily": daily,
    }


async def record_heartbeat(
    db: AsyncSession,
    *,
    user_id: int,
    material_id: int,
    seconds: int,
    mode: str = DEFAULT_MODE,
) -> ReadingSession:
    """记录一次心跳；间隔 ≤120 秒续接上一段，否则新开一段。"""
    now = utc_now_db()
    latest = await db.scalar(
        select(ReadingSession)
        .where(
            ReadingSession.user_id == int(user_id),
            ReadingSession.material_id == int(material_id),
        )
        .order_by(ReadingSession.ended_at.desc(), ReadingSession.id.desc())
        .limit(1)
    )
    if latest is not None and (now - latest.ended_at).total_seconds() <= HEARTBEAT_GAP_SECONDS:
        latest.duration_seconds = int(latest.duration_seconds or 0) + int(seconds)
        latest.ended_at = now
        row = latest
    else:
        row = ReadingSession(
            user_id=int(user_id),
            material_id=int(material_id),
            mode=_normalized_mode(mode),
            started_at=now,
            ended_at=now,
            duration_seconds=int(seconds),
        )
        db.add(row)
    await db.flush()
    await db.refresh(row)
    return row


async def get_reading_stats(
    db: AsyncSession, *, user_id: int, days: int = 30
) -> dict:
    """按用户本地自然日聚合最近 ``days`` 天（含今天）的阅读时长。

    日期归属以会话 ``started_at`` 为准：换算到用户时区后的本地日期，
    跨午夜仍算在开始那一天。
    """
    zone_name, _ = await resolve_analysis_time_zone(db, int(user_id))
    zone = ZoneInfo(zone_name)
    now = to_utc(utc_now_db())
    today = now.astimezone(zone).date()
    first_day = today - timedelta(days=int(days) - 1)

    start = to_db_utc(datetime.combine(first_day, time.min, tzinfo=zone))
    end = to_db_utc(datetime.combine(today + timedelta(days=1), time.min, tzinfo=zone))
    result = await db.execute(
        select(ReadingSession).where(
            ReadingSession.user_id == int(user_id),
            ReadingSession.started_at >= start,
            ReadingSession.started_at < end,
        )
    )
    sessions = list(result.scalars().all())
    return build_reading_stats(sessions, zone=zone, today=today, days=int(days))
