"""Shared, confirmation-first runtime orchestration for Coach.

The HTTP router, the server-side proactive worker, and future desktop delivery
must make exactly the same policy decision.  This module keeps that decision
and nudge creation in one place; it never performs a user-facing write such as
creating a task or changing a plan.
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.coach import CoachNudge, CoachPreference
from app.services.coach_action_attempt_service import expire_due_coach_nudges
from app.services.coach_action_service import create_coach_nudge
from app.services.coach_context_retriever import retrieve_coach_context
from app.services.coach_event_service import record_coach_event
from app.services.coach_feedback_service import list_recent_coach_feedback
from app.services.coach_learning_service import get_policy_skill_stats
from app.services.coach_policy_engine import evaluate_coach_policy
from app.services.coach_preference_service import (
    coach_preferences_to_dict,
    get_or_create_coach_preferences,
)
from app.services.coach_skills.base import CoachSkillContext
from app.services.coach_skills.registry import coach_skill_registry
from app.services.learning_recommendation_service import list_learning_recommendations
from app.services.learning_snapshot_service import build_learning_snapshot
from app.services.note_quote_service import record_note_quote_usage, select_note_quote
from app.utils.error_safety import safe_exception_summary
from app.utils.utc import to_db_utc, utc_now_db

logger = logging.getLogger(__name__)

NOTE_QUOTE_SKILL_IDS = {
    "low_motivation",
    "frustration_support",
    "restart_after_interruption",
}
PROACTIVE_REVIEW_DEBT_THRESHOLD = 6
PROACTIVE_LEARNING_MIN_SCORE = 0.30
PROACTIVE_LEARNING_HIGH_SCORE = 0.55
PROACTIVE_LEARNING_TASK_TYPES = {
    "review_due",
    "prerequisite_gap",
    "targeted_practice",
    "retrieval_practice",
}


async def evaluate_coach_event(
    db: AsyncSession,
    user_id: int,
    event: dict[str, Any],
    *,
    include_recent_notes: bool = True,
    include_memories: bool = True,
    preferences: dict[str, Any] | None = None,
    snapshot: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate one already-recorded event and create at most one nudge.

    The return shape is deliberately the existing Coach API shape.  The
    caller owns event recording and transaction commit, making this safe for
    both requests and background workers.
    """

    await expire_due_coach_nudges(db, user_id)
    event_id = str(event.get("id") or "")
    if event_id:
        existing_nudge = await db.scalar(
            select(CoachNudge)
            .where(CoachNudge.user_id == user_id, CoachNudge.event_id == event_id)
            .order_by(CoachNudge.created_at.desc())
        )
        if existing_nudge is not None:
            return {
                "nudge": None,
                "policy": {
                    "should_intervene": False,
                    "intervention_type": "nudge",
                    "priority": "low",
                    "skill_id": existing_nudge.skill_id,
                    "channel": existing_nudge.channel,
                    "cooldown_until": None,
                    "reason": "event_already_nudged",
                    "evidence": [f"existing_nudge_id={existing_nudge.id}"],
                    "requires_confirmation": False,
                },
                "event": event,
            }
    active_preferences = preferences or await get_or_create_coach_preferences(db, user_id)
    active_snapshot = snapshot or await build_learning_snapshot(
        db,
        user_id,
        include_recent_notes=include_recent_notes,
        include_memories=include_memories,
        now=utc_now_db(),
        time_zone=str(active_preferences.get("time_zone") or "UTC"),
        context_query=str((event.get("payload") or {}).get("text") or
            (event.get("payload") or {}).get("task_name") or "当前学习任务与近期变化"),
    )
    recent_feedback = await list_recent_coach_feedback(db, user_id, limit=30)
    skill_stats = await get_policy_skill_stats(db, user_id)
    policy = evaluate_coach_policy(
        event,
        active_snapshot,
        active_preferences,
        recent_feedback,
        skill_stats,
    )
    if not policy.get("should_intervene"):
        return {"nudge": None, "policy": policy, "event": event}

    skill_id = str(policy.get("skill_id") or "")
    skill = coach_skill_registry.get(skill_id)
    if not skill:
        raise ValueError("Coach skill 未注册")

    coach_context = await retrieve_coach_context(db, user_id, event, active_snapshot)
    active_snapshot["coach_context"] = coach_context
    if skill_id in NOTE_QUOTE_SKILL_IDS:
        try:
            note_quote = await select_note_quote(db, user_id)
            if note_quote:
                active_snapshot["note_quote"] = note_quote
        except Exception as exc:
            # A personal note quote improves warmth but can never block the
            # core suggestion.
            logger.warning(
                "coach note quote selection failed user_id=%s err=%s",
                user_id,
                safe_exception_summary(exc),
            )

    generated = await skill.generate(
        CoachSkillContext(
            user_id=user_id,
            event=event,
            snapshot=active_snapshot,
            policy=policy,
            recent_feedback=recent_feedback,
        )
    )
    nudge = await create_coach_nudge(
        db,
        user_id,
        event_id=event.get("id"),
        skill_id=skill_id,
        policy=policy,
        result=generated,
    )

    used_quote = (generated.explainability or {}).get("note_quote")
    if isinstance(used_quote, dict):
        try:
            await record_note_quote_usage(
                db,
                user_id,
                used_quote,
                channel="coach",
                nudge_id=str(nudge.get("id") or "") or None,
            )
        except Exception as exc:
            logger.warning(
                "coach note quote usage failed user_id=%s err=%s",
                user_id,
                safe_exception_summary(exc),
            )

    return {"nudge": nudge, "policy": policy, "event": event}


async def run_proactive_review_debt_cycle(
    db: AsyncSession,
    user_id: int,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Run the first bounded AgentRuntime scenario: review debt only.

    A locked preference row serializes concurrent application instances for
    this user.  The cycle is opt-in, produces an Agent-panel nudge only, and
    relies on normal Coach caps, snooze and feedback policy before creating
    anything.  It never sends a browser notification, starts a timer, or
    changes a plan by itself.
    """

    current = to_db_utc(now) if now is not None else utc_now_db()
    preference_row = await db.scalar(
        select(CoachPreference)
        .where(CoachPreference.user_id == user_id)
        .with_for_update()
    )
    if preference_row is None:
        return {"status": "skipped", "reason": "not_opted_in", "nudge": None}
    preferences = coach_preferences_to_dict(preference_row)
    if not preferences.get("enabled") or not preferences.get("proactive_enabled"):
        return {"status": "skipped", "reason": "proactive_disabled", "nudge": None}

    snapshot = await build_learning_snapshot(
        db,
        user_id,
        include_recent_notes=False,
        include_memories=True,
        now=current,
        time_zone=str(preferences.get("time_zone") or "UTC"),
    )
    due_review_count = int((snapshot.get("review") or {}).get("due_review_count") or 0)
    if due_review_count < PROACTIVE_REVIEW_DEBT_THRESHOLD:
        return {
            "status": "skipped",
            "reason": "review_debt_below_threshold",
            "due_review_count": due_review_count,
            "nudge": None,
        }

    event = await record_coach_event(
        db,
        user_id,
        "review.debt_high",
        "agent_runtime",
        {
            "origin": "server_scheduler",
            "due_review_count": due_review_count,
            "scenario": "review_debt_rescue_v1",
        },
        severity="warning" if due_review_count >= 10 else "info",
        # One opportunity per day is enough.  If the user snoozes or rejects
        # it, the normal Coach policy should not keep creating pressure.
        dedupe_key=f"agent-runtime:review-debt:{snapshot.get('date') or current.date().isoformat()}",
        occurred_at=current,
        dedupe_window_hours=24.0,
    )
    result = await evaluate_coach_event(
        db,
        user_id,
        event,
        include_recent_notes=False,
        include_memories=True,
        preferences=preferences,
        snapshot=snapshot,
    )
    return {
        "status": "nudge_created" if result.get("nudge") else "skipped",
        "reason": str((result.get("policy") or {}).get("reason") or "policy_blocked"),
        "due_review_count": due_review_count,
        **result,
    }


def _select_proactive_learning_candidate(recommendations: dict[str, Any]) -> dict[str, Any] | None:
    """Pick one high-value, clearly actionable learning candidate."""
    eligible: list[dict[str, Any]] = []
    for item in recommendations.get("items") or []:
        if not isinstance(item, dict):
            continue
        if str(item.get("task_type") or "") not in PROACTIVE_LEARNING_TASK_TYPES:
            continue
        score = float(item.get("score") or 0.0)
        if score < PROACTIVE_LEARNING_MIN_SCORE:
            continue
        if int(item.get("concept_id") or 0) <= 0:
            continue
        eligible.append(item)
    if not eligible:
        return None
    return max(eligible, key=lambda item: float(item.get("score") or 0.0))


def _proactive_candidate_payload(candidate: dict[str, Any], model_version: str | None) -> dict[str, Any]:
    """Persist only bounded, explainable recommendation fields on the Coach event."""
    component_keys = {
        "forgetting_risk",
        "goal_relevance",
        "prerequisite_blockage",
        "error_frequency",
        "urgency",
        "recent_fatigue",
    }
    raw_components = candidate.get("score_components") or {}
    components = {
        key: round(float(raw_components.get(key) or 0.0), 4)
        for key in component_keys
        if key in raw_components
    }
    return {
        "origin": "server_scheduler",
        "scenario": "proactive_learning_v1",
        "task_type": str(candidate.get("task_type") or "")[:40],
        "concept_id": int(candidate.get("concept_id") or 0),
        "concept_name": str(candidate.get("concept_name") or "")[:120],
        "score": round(float(candidate.get("score") or 0.0), 4),
        "score_components": components,
        "reason": str(candidate.get("reason") or "")[:500],
        "suggested_action": str(candidate.get("suggested_action") or "")[:300],
        "estimated_minutes": int(candidate.get("estimated_minutes") or 0) or None,
        "mastery_estimate": candidate.get("mastery_estimate"),
        "confidence": candidate.get("confidence"),
        "forgetting_risk": candidate.get("forgetting_risk"),
        "goal_id": candidate.get("goal_id"),
        "goal_title": str(candidate.get("goal_title") or "")[:120] or None,
        "blocked_concept_id": candidate.get("blocked_concept_id"),
        "blocked_concept_name": str(candidate.get("blocked_concept_name") or "")[:120] or None,
        "evidence_ids": [int(value) for value in (candidate.get("evidence_ids") or [])[:5]],
        "review_schedule_id": candidate.get("review_schedule_id"),
        "recommendation_model_version": str(model_version or "")[:80] or None,
    }


async def run_proactive_learning_cycle(
    db: AsyncSession,
    user_id: int,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Evaluate one user for the single highest-value cognitive learning nudge."""
    current = to_db_utc(now) if now is not None else utc_now_db()
    preference_row = await db.scalar(
        select(CoachPreference)
        .where(CoachPreference.user_id == user_id)
        .with_for_update()
    )
    if preference_row is None:
        return {"status": "skipped", "reason": "not_opted_in", "nudge": None, "scenario": "proactive_learning_v1"}
    preferences = coach_preferences_to_dict(preference_row)
    if not preferences.get("enabled") or not preferences.get("proactive_enabled"):
        return {"status": "skipped", "reason": "proactive_disabled", "nudge": None, "scenario": "proactive_learning_v1"}

    snapshot = await build_learning_snapshot(
        db,
        user_id,
        include_recent_notes=False,
        include_memories=True,
        now=current,
        time_zone=str(preferences.get("time_zone") or "UTC"),
    )
    recommendations = await list_learning_recommendations(db, user_id, limit=20, as_of=current)
    candidate = _select_proactive_learning_candidate(recommendations)
    if candidate is None:
        due_review_count = int((snapshot.get("review") or {}).get("due_review_count") or 0)
        if due_review_count < PROACTIVE_REVIEW_DEBT_THRESHOLD:
            return {
                "status": "skipped",
                "reason": "no_high_value_learning_candidate",
                "due_review_count": due_review_count,
                "nudge": None,
                "scenario": "proactive_learning_v1",
            }
        event = await record_coach_event(
            db,
            user_id,
            "review.debt_high",
            "agent_runtime",
            {
                "origin": "server_scheduler",
                "due_review_count": due_review_count,
                "scenario": "review_debt_rescue_v1",
            },
            severity="warning" if due_review_count >= 10 else "info",
            dedupe_key=f"agent-runtime:review-debt:{snapshot.get('date') or current.date().isoformat()}",
            occurred_at=current,
            dedupe_window_hours=24.0,
        )
        result = await evaluate_coach_event(
            db,
            user_id,
            event,
            include_recent_notes=False,
            include_memories=True,
            preferences=preferences,
            snapshot=snapshot,
        )
        return {
            "status": "nudge_created" if result.get("nudge") else "skipped",
            "reason": str((result.get("policy") or {}).get("reason") or "policy_blocked"),
            "due_review_count": due_review_count,
            "candidate_type": "review_debt",
            "candidate_score": None,
            "concept_id": None,
            "scenario": "proactive_learning_v1",
            **result,
        }

    payload = _proactive_candidate_payload(candidate, recommendations.get("model_version"))
    local_date = str(snapshot.get("date") or current.date().isoformat())
    task_type = str(payload.get("task_type") or "unknown")
    concept_id = int(payload.get("concept_id") or 0)
    blocked_id = int(payload.get("blocked_concept_id") or 0)
    score = float(payload.get("score") or 0.0)
    event = await record_coach_event(
        db,
        user_id,
        "learning.priority_detected",
        "agent_runtime",
        payload,
        severity="warning" if score >= PROACTIVE_LEARNING_HIGH_SCORE else "info",
        dedupe_key=f"agent-runtime:learning-priority:{local_date}:{task_type}:{concept_id}:{blocked_id}",
        occurred_at=current,
        dedupe_window_hours=24.0,
    )
    result = await evaluate_coach_event(
        db,
        user_id,
        event,
        include_recent_notes=False,
        include_memories=True,
        preferences=preferences,
        snapshot=snapshot,
    )
    return {
        "status": "nudge_created" if result.get("nudge") else "skipped",
        "reason": str((result.get("policy") or {}).get("reason") or "policy_blocked"),
        "due_review_count": int((snapshot.get("review") or {}).get("due_review_count") or 0),
        "candidate_type": task_type,
        "candidate_score": score,
        "concept_id": concept_id,
        "candidate": candidate,
        "scenario": "proactive_learning_v1",
        **result,
    }
