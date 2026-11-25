"""User-zone relative dates for the model view, never canonical source versions."""
from datetime import date, datetime
from zoneinfo import ZoneInfo

from app.services.coach_time_service import resolve_coach_time_zone
from app.utils.utc import to_utc


def relative_memory_time(value, *, now, time_zone):
    zone_name, _ = resolve_coach_time_zone(preference=time_zone)
    zone = ZoneInfo(zone_name)
    if not value:
        return "记录时间未知"
    try:
        if isinstance(value, datetime):
            local_date = to_utc(value).astimezone(zone).date()
        elif isinstance(value, date):
            local_date = value
        elif len(str(value)) == 10:
            local_date = date.fromisoformat(str(value))
        else:
            local_date = to_utc(datetime.fromisoformat(str(value).replace("Z", "+00:00"))).astimezone(zone).date()
    except (ValueError, TypeError, OverflowError):
        return "记录时间未知"
    today = to_utc(now).astimezone(zone).date()
    days = (today - local_date).days
    if days == 0:
        return "今天"
    if days == 1:
        return "昨天"
    if 1 < days < 7:
        return f"{days} 天前"
    previous_month = (today.year - (today.month == 1), 12 if today.month == 1 else today.month - 1)
    if (local_date.year, local_date.month) == previous_month:
        return f"上个月 {local_date.day} 号"
    if 0 < days < 31:
        return f"{days} 天前"
    if local_date.year == today.year - 1:
        return f"去年 {local_date:%m-%d}"
    return local_date.isoformat()


def with_relative_time(content, request):
    from app.config import settings
    if not settings.MEMORY_RELATIVE_TIME_ENABLED or not isinstance(content, dict):
        return content
    value = next((content.get(key) for key in (
        "occurred_at", "local_date", "recorded_at", "created_at", "last_seen_at", "updated_at", "version")
        if content.get(key)), None)
    return {**content, "relative_time": relative_memory_time(
        value, now=request.now, time_zone=request.time_zone)}
