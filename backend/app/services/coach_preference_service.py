"""Coach preference persistence."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.coach import CoachPreference
from app.services.coach_policy_engine import SUPPORTED_CHANNELS, default_coach_preferences
from app.services.coach_time_service import normalize_coach_time_zone, parse_quiet_hour
from app.utils.utc import to_utc_iso, utc_now_db


def _utc_iso(value: datetime | None) -> str | None:
    return to_utc_iso(value) if value is not None else None


def coach_preferences_to_dict(row: CoachPreference | None) -> dict[str, Any]:
    from app.services.coach_persona_service import DEFAULT_PERSONA_ID
    base = {**default_coach_preferences(), "persona_id": DEFAULT_PERSONA_ID}
    if not row:
        return base
    return {
        **base,
        "persona_id": row.persona_id or DEFAULT_PERSONA_ID,
        "enabled": bool(row.enabled),
        "proactive_enabled": bool(row.proactive_enabled),
        "proactivity_level": (row.proactivity_level if row.proactivity_level in {"medium", "active"} else "medium") if row.proactive_enabled else "quiet",
        "ai_judgement_enabled": bool(row.ai_judgement_enabled),
        "sleep_consolidation_enabled": bool(row.sleep_consolidation_enabled),
        "proactivity_onboarded": bool(row.proactivity_onboarded),
        "review_reminder_enabled": bool(row.review_reminder_enabled),
        "review_reminder_time": row.review_reminder_time,
        "desktop_notifications_enabled": bool(row.desktop_notifications_enabled),
        "time_zone": normalize_coach_time_zone(row.time_zone),
        "time_zone_auto": bool(row.time_zone_auto),
        "quiet_hours_start": row.quiet_hours_start,
        "quiet_hours_end": row.quiet_hours_end,
        "max_nudges_per_day": int(row.max_nudges_per_day or 3) if row.proactive_enabled else 0,
        "min_minutes_between_nudges": int(row.min_minutes_between_nudges if row.min_minutes_between_nudges is not None else base["min_minutes_between_nudges"]),
        "allowed_channels": row.allowed_channels if isinstance(row.allowed_channels, list) else base["allowed_channels"],
        "disabled_skill_ids": row.disabled_skill_ids if isinstance(row.disabled_skill_ids, list) else [],
        "proactive_last_evaluated_at": _utc_iso(row.proactive_last_evaluated_at),
        "proactive_next_evaluate_at": _utc_iso(row.proactive_next_evaluate_at),
        "proactive_failure_count": int(row.proactive_failure_count or 0),
        "updated_at": _utc_iso(row.updated_at),
    }


async def get_or_create_coach_preferences(db: AsyncSession, user_id: int) -> dict[str, Any]:
    result = await db.execute(select(CoachPreference).where(CoachPreference.user_id == user_id))
    row = result.scalar_one_or_none()
    if not row:
        defaults = default_coach_preferences()
        row = CoachPreference(
            user_id=user_id,
            enabled=defaults["enabled"],
            proactive_enabled=defaults["proactive_enabled"],
            desktop_notifications_enabled=defaults["desktop_notifications_enabled"],
            time_zone=defaults["time_zone"],
            time_zone_auto=defaults["time_zone_auto"],
            quiet_hours_start=defaults["quiet_hours_start"],
            quiet_hours_end=defaults["quiet_hours_end"],
            max_nudges_per_day=defaults["max_nudges_per_day"],
            min_minutes_between_nudges=defaults["min_minutes_between_nudges"],
            allowed_channels=defaults["allowed_channels"],
            disabled_skill_ids=defaults["disabled_skill_ids"],
        )
        db.add(row)
        await db.flush()
        await db.refresh(row)
    return coach_preferences_to_dict(row)


async def update_coach_preferences(db: AsyncSession, user_id: int, patch: dict[str, Any]) -> dict[str, Any]:
    # Serialize settings writes against onboarding completion. In particular,
    # an explicit Quiet choice must not be reverted by an overlapping request.
    from app.utils.mutation_lock import lock_user_mutation
    await lock_user_mutation(db, user_id)
    await get_or_create_coach_preferences(db, user_id)
    result = await db.execute(select(CoachPreference).where(CoachPreference.user_id == user_id)
                              .execution_options(populate_existing=True))
    row = result.scalar_one()

    if "persona_id" in patch:
        from app.services.coach_persona_service import validate_persona_selection
        row.persona_id = await validate_persona_selection(db, user_id, patch["persona_id"])
    if "enabled" in patch:
        row.enabled = bool(patch["enabled"])
    if "proactivity_level" in patch:
        if patch["proactivity_level"] not in {"quiet", "medium", "active"}:
            raise ValueError("Invalid proactivity level")
        row.proactivity_level = patch["proactivity_level"]
        row.proactive_enabled = row.proactivity_level != "quiet"
        row.proactivity_onboarded = True
    elif "proactive_enabled" in patch:
        row.proactive_enabled = bool(patch["proactive_enabled"])
        row.proactivity_level = "medium" if row.proactive_enabled else "quiet"
        row.proactivity_onboarded = True
    if "sleep_consolidation_enabled" in patch:
        if patch["sleep_consolidation_enabled"] is None:
            raise ValueError("Sleep consolidation must be a boolean")
        row.sleep_consolidation_enabled = bool(patch["sleep_consolidation_enabled"])
    if "ai_judgement_enabled" in patch:
        if patch["ai_judgement_enabled"] is None:
            raise ValueError("AI judgement must be a boolean")
        row.ai_judgement_enabled = bool(patch["ai_judgement_enabled"])
    if "review_reminder_enabled" in patch:
        row.review_reminder_enabled = bool(patch["review_reminder_enabled"])
    if "review_reminder_time" in patch:
        parsed = parse_quiet_hour(patch["review_reminder_time"])
        if parsed is None:
            raise ValueError("review_reminder_time must be HH:mm")
        row.review_reminder_time = parsed.strftime("%H:%M")
        row.review_snoozed_until_utc = None
        row.review_snoozed_local_day = None
    if "desktop_notifications_enabled" in patch:
        row.desktop_notifications_enabled = bool(patch["desktop_notifications_enabled"])
    if "time_zone_auto" in patch:
        row.time_zone_auto = bool(patch["time_zone_auto"])
    if "time_zone" in patch:
        row.time_zone = normalize_coach_time_zone(patch["time_zone"])
        if "time_zone_auto" not in patch:
            # A direct user setting is manual unless explicitly marked as browser auto-sync.
            row.time_zone_auto = False
    if "quiet_hours_start" in patch:
        parsed_start = parse_quiet_hour(patch["quiet_hours_start"])
        row.quiet_hours_start = parsed_start.strftime("%H:%M") if parsed_start else None
    if "quiet_hours_end" in patch:
        parsed_end = parse_quiet_hour(patch["quiet_hours_end"])
        row.quiet_hours_end = parsed_end.strftime("%H:%M") if parsed_end else None
    if "max_nudges_per_day" in patch:
        row.max_nudges_per_day = max(1, int(patch["max_nudges_per_day"] or 1))
    if "min_minutes_between_nudges" in patch:
        row.min_minutes_between_nudges = max(0, min(24 * 60, int(patch["min_minutes_between_nudges"] if patch["min_minutes_between_nudges"] is not None else 60)))
    if "allowed_channels" in patch and isinstance(patch["allowed_channels"], list):
        channels = [str(item)[:40] for item in patch["allowed_channels"][:8]]
        row.allowed_channels = [item for item in channels if item in SUPPORTED_CHANNELS] or default_coach_preferences()["allowed_channels"]
    if "disabled_skill_ids" in patch and isinstance(patch["disabled_skill_ids"], list):
        row.disabled_skill_ids = [str(item)[:80] for item in patch["disabled_skill_ids"][:30]]
    from app.services.coach_proactivity_service import LEVEL_CAPS, schedule_context
    ceiling = LEVEL_CAPS[row.proactivity_level or "quiet"]
    if ceiling:
        if "proactivity_level" in patch and "max_nudges_per_day" not in patch:
            row.max_nudges_per_day = ceiling
        row.max_nudges_per_day = min(row.max_nudges_per_day or ceiling, ceiling)
    else:
        row.max_nudges_per_day = 0
    if {"proactivity_level", "proactive_enabled", "time_zone", "quiet_hours_start", "quiet_hours_end", "enabled"} & patch.keys():
        now = utc_now_db()
        schedule = await schedule_context(db, user_id, coach_preferences_to_dict(row), now)
        row.proactive_next_evaluate_at = schedule["next"] if row.enabled else None
    row.updated_at = utc_now_db()
    await db.flush()
    await db.refresh(row)
    return coach_preferences_to_dict(row)
