"""Coach feedback aggregation used by the intervention policy."""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select, func, case
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.coach import CoachEvent, CoachNudge, CoachSkillStats
from app.utils.utc import to_db_utc, to_utc_iso, utc_now_db


async def build_proactive_calibration_report(
    db: AsyncSession, user_id: int, *, days: int = 30, now: datetime | None = None,
) -> dict[str, Any]:
    """Read-only SQL metrics; behavioral output never becomes ability credit."""
    from app.models.learning_event import LearningEvent
    from app.models.outcome import OutcomeRetest
    from app.services.learning_event_service import CanonicalEventType as E

    safe_days = max(7, min(90, int(days)))
    current = to_db_utc(now) if now else utc_now_db()
    start = current - timedelta(days=safe_days)
    probe = LearningEvent.event_type == E.COACH_PROBE_ANSWERED
    role = LearningEvent.event_data["role"].as_string()
    outcome = LearningEvent.event_data["outcome"].as_string()
    def count_if(condition):
        return func.coalesce(func.sum(case((condition, 1), else_=0)), 0)
    row = (await db.execute(select(
        count_if(probe),
        count_if(probe & (role == "check")),
        count_if(probe & (role == "explore")),
        func.avg(case((probe, LearningEvent.event_data["answer_chars"].as_integer()), else_=None)),
        count_if(LearningEvent.event_type == E.COACH_FRICTION_ESCAPE_USED),
        count_if(LearningEvent.event_type == E.COACH_FRICTION_OPT_OUT),
        count_if(LearningEvent.event_type.in_((E.COACH_NUDGE_EXPIRED, E.COACH_NUDGE_FEEDBACK)) & (outcome == "ignored_after_shown")),
        count_if(LearningEvent.event_type.in_((E.COACH_NUDGE_DISMISSED, E.COACH_NUDGE_FEEDBACK)) & (outcome == "too_disruptive")),
    ).where(LearningEvent.user_id == user_id, LearningEvent.timestamp >= start,
            LearningEvent.timestamp <= current))).one()
    names = ("probe_answers_total", "probe_answers_check", "probe_answers_explore",
             "avg_answer_chars", "friction_escapes_used", "friction_opt_outs",
             "shown_ignored", "too_disruptive")
    proximal = {name: (float(value) if value is not None else None) if name == "avg_answer_chars"
                else int(value) for name, value in zip(names, row)}
    completed, passed, failed, independent = (await db.execute(select(
        func.count(OutcomeRetest.id),
        count_if(OutcomeRetest.status == "passed"),
        count_if(OutcomeRetest.status == "failed"),
        count_if((OutcomeRetest.status == "passed") & OutcomeRetest.answer_without_hints.is_(True)),
    ).where(OutcomeRetest.user_id == user_id, OutcomeRetest.status.in_(("passed", "failed")),
            OutcomeRetest.completed_at >= start, OutcomeRetest.completed_at <= current))).one()
    rate = passed / completed if completed else None
    delayed = {"retest_completed": int(completed), "retest_passed": int(passed),
               "retest_failed": int(failed), "independent_passed": int(independent),
               "delayed_pass_rate": rate, "sample_sufficient": completed >= 3}
    warning = completed >= 3 and proximal["probe_answers_total"] >= 3 and rate < 0.5
    status = "insufficient_sample" if completed < 3 else "false_prosperity_warning" if warning else "healthy"
    return {"window_days": safe_days, "generated_at": to_utc_iso(current),
            "proximal_behavior": proximal, "delayed_transfer": delayed,
            "calibration": {"status": status, "prefer_check_over_explore": warning,
                "reason": "延迟复测样本不足，暂不判断有效性" if completed < 3 else
                          "近端作答活跃但延迟复测通过率偏低，优先独立回想" if warning else
                          "延迟复测样本充足，未触发假繁荣预警"}}


POSITIVE_OUTCOMES = {"helpful", "accepted", "completed"}
STARTED_OUTCOMES = {"started"}
NEGATIVE_OUTCOMES = {"dismissed", "too_disruptive", "too_hard", "too_easy", "irrelevant", "not_my_style", "abandoned"}
SNOOZE_OUTCOMES = {"later", "snoozed"}
OUTCOME_COLUMNS = {
    "helpful": "helpful_count",
    "accepted": "accepted_count",
    "started": "started_count",
    "completed": "completed_count",
    "abandoned": "abandoned_count",
    "later": "snoozed_count",
    "snoozed": "snoozed_count",
    "dismissed": "dismissed_count",
    "too_disruptive": "too_disruptive_count",
    "too_hard": "too_hard_count",
    "too_easy": "too_easy_count",
    "irrelevant": "irrelevant_count",
    "not_my_style": "not_my_style_count",
}


def coach_skill_stats_to_dict(row: CoachSkillStats) -> dict[str, Any]:
    return {
        "id": row.id,
        "user_id": row.user_id,
        "skill_id": row.skill_id,
        "channel": row.channel,
        "event_type": row.event_type,
        "shown_count": row.shown_count,
        "accepted_count": row.accepted_count,
        "started_count": row.started_count,
        "completed_count": row.completed_count,
        "abandoned_count": row.abandoned_count,
        "helpful_count": row.helpful_count,
        "snoozed_count": row.snoozed_count,
        "dismissed_count": row.dismissed_count,
        "too_disruptive_count": row.too_disruptive_count,
        "too_hard_count": row.too_hard_count,
        "too_easy_count": row.too_easy_count,
        "irrelevant_count": row.irrelevant_count,
        "not_my_style_count": row.not_my_style_count,
        "recent_score": row.recent_score,
        "lifetime_score": row.lifetime_score,
        "last_shown_at": to_utc_iso(row.last_shown_at) if row.last_shown_at else None,
        "last_positive_at": to_utc_iso(row.last_positive_at) if row.last_positive_at else None,
        "last_negative_at": to_utc_iso(row.last_negative_at) if row.last_negative_at else None,
        "updated_at": to_utc_iso(row.updated_at) if row.updated_at else None,
    }


async def _event_type_for_nudge(db: AsyncSession, user_id: int, nudge: CoachNudge) -> str:
    if not nudge.event_id:
        return ""
    result = await db.execute(
        select(CoachEvent.event_type).where(CoachEvent.id == nudge.event_id, CoachEvent.user_id == user_id)
    )
    return str(result.scalar_one_or_none() or "")


async def _get_or_create_stats(
    db: AsyncSession,
    user_id: int,
    *,
    skill_id: str,
    channel: str,
    event_type: str,
) -> CoachSkillStats:
    result = await db.execute(
        select(CoachSkillStats).where(
            CoachSkillStats.user_id == user_id,
            CoachSkillStats.skill_id == skill_id,
            CoachSkillStats.channel == channel,
            CoachSkillStats.event_type == event_type,
        )
    )
    row = result.scalar_one_or_none()
    if row:
        return row

    row = CoachSkillStats(
        user_id=user_id,
        skill_id=skill_id,
        channel=channel,
        event_type=event_type,
    )
    db.add(row)
    await db.flush()
    return row


def _apply_score(row: CoachSkillStats, delta: float, now: datetime) -> None:
    row.lifetime_score = float(row.lifetime_score or 0.0) + delta
    row.recent_score = (float(row.recent_score or 0.0) * 0.7) + delta
    row.updated_at = now


async def record_skill_shown(db: AsyncSession, user_id: int, nudge: CoachNudge) -> dict[str, Any]:
    """Count the first actual display of a coach nudge."""

    now = utc_now_db()
    stats = await _get_or_create_stats(
        db,
        user_id,
        skill_id=str(nudge.skill_id or ""),
        channel=str(nudge.channel or ""),
        event_type=await _event_type_for_nudge(db, user_id, nudge),
    )
    stats.shown_count = int(stats.shown_count or 0) + 1
    stats.last_shown_at = now
    stats.updated_at = now
    await db.flush()
    return coach_skill_stats_to_dict(stats)


async def record_skill_feedback(
    db: AsyncSession,
    user_id: int,
    nudge: CoachNudge,
    outcome: str,
) -> dict[str, Any]:
    """Aggregate feedback outcomes into durable policy learning signals."""

    outcome = str(outcome or "").strip()
    now = utc_now_db()
    stats = await _get_or_create_stats(
        db,
        user_id,
        skill_id=str(nudge.skill_id or ""),
        channel=str(nudge.channel or ""),
        event_type=await _event_type_for_nudge(db, user_id, nudge),
    )

    column = OUTCOME_COLUMNS.get(outcome)
    if column:
        setattr(stats, column, int(getattr(stats, column) or 0) + 1)

    if outcome == "ignored_after_shown":
        stats.last_negative_at = now
        _apply_score(stats, -0.35, now)
    elif outcome in POSITIVE_OUTCOMES:
        stats.last_positive_at = now
        _apply_score(stats, 1.0 if outcome != "completed" else 1.5, now)
    elif outcome in STARTED_OUTCOMES:
        _apply_score(stats, 0.5, now)
    elif outcome in NEGATIVE_OUTCOMES:
        stats.last_negative_at = now
        if outcome == "too_disruptive":
            _apply_score(stats, -1.5, now)
        elif outcome == "abandoned":
            _apply_score(stats, -0.75, now)
        else:
            _apply_score(stats, -1.0, now)
    elif outcome in SNOOZE_OUTCOMES:
        stats.last_negative_at = now
        _apply_score(stats, -0.5, now)
    else:
        stats.updated_at = now

    await db.flush()
    return coach_skill_stats_to_dict(stats)


async def list_skill_stats(db: AsyncSession, user_id: int, limit: int = 100) -> list[dict[str, Any]]:
    result = await db.execute(
        select(CoachSkillStats)
        .where(CoachSkillStats.user_id == user_id)
        .order_by(CoachSkillStats.updated_at.desc())
        .limit(max(1, min(int(limit or 100), 200)))
    )
    return [coach_skill_stats_to_dict(row) for row in result.scalars().all()]


async def get_policy_skill_stats(db: AsyncSession, user_id: int) -> list[dict[str, Any]]:
    """Return a compact stats snapshot for pure policy evaluation."""

    return await list_skill_stats(db, user_id, limit=200)
