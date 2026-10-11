"""Coach nudge feedback and learned intervention signals.

Raw feedback is event data, not long-term memory. Stable preferences are learned
from repeated events/statistics before they are promoted into UserMemory.
"""
from __future__ import annotations

from datetime import timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.coach import CoachNudge
from app.models.learning_event import LearningEvent
from app.services.coach_learning_service import record_skill_feedback
from app.services.learning_event_service import CanonicalEventType, record_coach_nudge_event
from app.utils.mutation_lock import lock_user_mutation
from app.utils.utc import to_utc_iso, utc_now_db


COACH_FEEDBACK_OUTCOMES = {
    "helpful",
    "accepted",
    "started",
    "completed",
    "abandoned",
    "later",
    "snoozed",
    "dismissed",
    "too_disruptive",
    "too_hard",
    "too_easy",
    "irrelevant",
    "not_my_style",
}
SNOOZE_DURATIONS = {
    "later": timedelta(hours=2),
    "snoozed": timedelta(hours=4),
}
IDEMPOTENT_FEEDBACK_OUTCOMES = {"accepted", "helpful", "started", "completed", "abandoned"}
FEEDBACK_EVENT_TYPES = {
    CanonicalEventType.COACH_NUDGE_ACCEPTED,
    CanonicalEventType.COACH_NUDGE_STARTED,
    CanonicalEventType.COACH_NUDGE_COMPLETED,
    CanonicalEventType.COACH_NUDGE_ABANDONED,
    CanonicalEventType.COACH_NUDGE_SNOOZED,
    CanonicalEventType.COACH_NUDGE_DISMISSED,
    CanonicalEventType.COACH_NUDGE_FEEDBACK,
}


def _feedback_status(outcome: str) -> str:
    if outcome == "completed":
        return "completed"
    if outcome == "abandoned":
        return "abandoned"
    if outcome == "started":
        return "started"
    if outcome in {"accepted", "helpful"}:
        return "accepted"
    if outcome in {"later", "snoozed"}:
        return "snoozed"
    return "dismissed"


def _feedback_event_type(outcome: str) -> str:
    """Map user feedback to the lifecycle event used by attribution metrics."""

    if outcome in {"accepted", "helpful"}:
        return CanonicalEventType.COACH_NUDGE_ACCEPTED
    if outcome == "started":
        return CanonicalEventType.COACH_NUDGE_STARTED
    if outcome == "completed":
        return CanonicalEventType.COACH_NUDGE_COMPLETED
    if outcome == "abandoned":
        return CanonicalEventType.COACH_NUDGE_ABANDONED
    if outcome in {"later", "snoozed"}:
        return CanonicalEventType.COACH_NUDGE_SNOOZED
    if outcome in {"dismissed", "too_disruptive"}:
        return CanonicalEventType.COACH_NUDGE_DISMISSED
    return CanonicalEventType.COACH_NUDGE_FEEDBACK


async def record_coach_feedback(
    db: AsyncSession,
    user_id: int,
    nudge_id: str,
    outcome: str,
    notes: str | None = None,
    attribution: dict[str, Any] | None = None,
) -> dict[str, Any]:
    outcome = str(outcome or "").strip()
    if outcome not in COACH_FEEDBACK_OUTCOMES:
        raise ValueError("不支持的反馈类型")

    # Match start_action's lock order before touching a nudge or its stats.
    # The event ledger dedupes every outcome, including snoozes and ratings.
    await lock_user_mutation(db, user_id)
    event_type = _feedback_event_type(outcome)
    existing_event = await db.scalar(select(LearningEvent).where(
        LearningEvent.user_id == user_id,
        LearningEvent.source == "coach",
        LearningEvent.event_type == event_type,
        LearningEvent.dedupe_key == f"{event_type}:{nudge_id}:{outcome}",
    ))
    if existing_event is not None:
        nudge = await db.scalar(select(CoachNudge).where(
            CoachNudge.id == nudge_id, CoachNudge.user_id == user_id))
        if nudge is None:
            raise ValueError("Coach nudge 不存在或无权访问")
        return {
            "ok": True, "nudge_id": nudge.id, "status": nudge.status,
            "idempotent": True, "learning_stats": None,
            "understanding_reassessment": (existing_event.event_data or {}).get("understanding_reassessment"),
        }

    now = utc_now_db()
    target_status = _feedback_status(outcome)
    if outcome in IDEMPOTENT_FEEDBACK_OUTCOMES:
        allowed_statuses_by_outcome = {
            "accepted": ("pending", "shown", "snoozed"),
            "helpful": ("pending", "shown", "snoozed"),
            "started": ("pending", "shown", "accepted", "snoozed"),
            "completed": ("pending", "shown", "accepted", "started", "snoozed"),
            "abandoned": ("pending", "shown", "accepted", "started", "snoozed"),
        }
        allowed_statuses = allowed_statuses_by_outcome[outcome]
        transition = await db.execute(
            update(CoachNudge)
            .where(
                CoachNudge.id == nudge_id,
                CoachNudge.user_id == user_id,
                CoachNudge.status.in_(allowed_statuses),
            )
            .values(status=target_status, updated_at=now)
        )
        result = await db.execute(
            select(CoachNudge).where(CoachNudge.id == nudge_id, CoachNudge.user_id == user_id)
        )
        nudge = result.scalar_one_or_none()
        if not nudge:
            raise ValueError("Coach nudge 不存在或无权访问")
        if int(transition.rowcount or 0) == 0:
            return {
                "ok": True,
                "nudge_id": nudge.id,
                "status": nudge.status,
                "idempotent": True,
                "learning_stats": None,
            }
    else:
        result = await db.execute(
            select(CoachNudge).where(CoachNudge.id == nudge_id, CoachNudge.user_id == user_id)
        )
        nudge = result.scalar_one_or_none()
        if not nudge:
            raise ValueError("Coach nudge 不存在或无权访问")
        nudge.status = target_status
        nudge.updated_at = now

    # One click/transition is an event. Do not duplicate the raw payload into
    # UserMemory: that would make a transient "later"/"dismissed" action look
    # like a durable fact about the learner.
    learning_stats = await record_skill_feedback(db, user_id, nudge, outcome)
    feedback_event = await record_coach_nudge_event(
        db,
        user_id,
        nudge,
        _feedback_event_type(outcome),
        outcome=outcome,
        attribution=attribution,
        occurred_at=now,
    )
    # Automatic outcomes (for example a completed Pomodoro) must feed the
    # same self-quote loop as a button-clicked response.  The router keeps a
    # defensive retry for legacy callers; this update is idempotent.
    try:
        from app.services.note_quote_service import attach_note_quote_feedback

        await attach_note_quote_feedback(db, user_id, nudge.id, outcome)
    except Exception:
        # Quote analytics must never make the Coach action itself fail.
        pass
    attempt = None
    if outcome in {"completed", "abandoned"}:
        # A manual confirmation and a verified domain event both use the same
        # terminal path.  The action-attempt row adds the provenance needed to
        # tell them apart during replay and metrics aggregation.
        from app.services.coach_action_attempt_service import sync_attempt_from_feedback

        attempt = await sync_attempt_from_feedback(
            db,
            user_id,
            nudge,
            outcome,
            attribution=attribution,
        )
    await db.flush()
    reassessment = None
    if outcome not in {"accepted", "started", "later", "snoozed"}:
        from app.services.coach_understanding_service import reassess_coach_feedback

        reassessment = await reassess_coach_feedback(
            db, user_id, nudge, int(feedback_event["id"]), outcome, attribution)
    return {
        "understanding_reassessment": reassessment,
        "ok": True,
        "nudge_id": nudge.id,
        "status": nudge.status,
        "memory_key": None,
        "learning_stats": learning_stats,
        "attempt": attempt,
    }


async def list_recent_coach_feedback(db: AsyncSession, user_id: int, limit: int = 30) -> list[dict[str, Any]]:
    """Return recent raw Coach feedback from the event ledger.

    This is runtime context, not long-term memory. Legacy snooze events did not
    persist ``snooze_until`` in their payload, so derive it from the event time.
    """
    result = await db.execute(
        select(LearningEvent)
        .where(
            LearningEvent.user_id == user_id,
            LearningEvent.event_type.in_(FEEDBACK_EVENT_TYPES),
        )
        .order_by(LearningEvent.timestamp.desc(), LearningEvent.id.desc())
        .limit(max(1, min(int(limit or 30), 100)))
    )
    items: list[dict[str, Any]] = []
    for row in result.scalars().all():
        payload = dict(row.event_data or {})
        outcome = str(payload.get("outcome") or "").strip()
        if not outcome:
            continue
        payload.setdefault("recorded_at", to_utc_iso(row.timestamp) if row.timestamp else None)
        if outcome in SNOOZE_DURATIONS and not payload.get("snooze_until") and row.timestamp:
            payload["snooze_until"] = to_utc_iso(row.timestamp + SNOOZE_DURATIONS[outcome])
        payload.setdefault("learning_event_id", row.id)
        items.append(payload)
    return items
