"""Conservative, evidence-driven teaching adjustment for repeated learning gaps.

No model guess is recorded as a factual error cause. This is a read-only
decision function: explicit learner confirmation is required to change plans.
"""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select

from app.models.outcome import OutcomeRetest

@dataclass(frozen=True)
class TeachingEvidence:
    verified_independent_failures: int = 0
    verified_independent_passes: int = 0
    failures_since_verified_pass: int = 0
    latest_retest_status: str | None = None
    latest_retest_quality: str | None = None
    latest_retest_without_hints: bool | None = None
    latest_assessment_mode: str | None = None
    pending_remediation: int = 0


async def scoped_teaching_adjustment(db, user_id: int, goal_id: int, task_id: int | None, *, pending_remediation: int = 0) -> dict:
    """Inspect only this owner\'s evidence; no prompt text or answers leave SQL."""
    query = select(
        OutcomeRetest.status, OutcomeRetest.evidence_quality,
        OutcomeRetest.answer_without_hints, OutcomeRetest.mode,
    ).where(OutcomeRetest.user_id == user_id, OutcomeRetest.goal_id == goal_id,
            OutcomeRetest.status.in_(("passed", "failed", "awaiting_review")))
    if task_id is not None:
        query = query.where(OutcomeRetest.task_id == task_id)
    rows = (await db.execute(query.order_by(
        OutcomeRetest.completed_at.desc(), OutcomeRetest.id.desc()).limit(32))).all()
    valid_failures = sum(status == "failed" and quality == "answer_key" and without is True
                         for status, quality, without, _mode in rows)
    valid_passes = sum(status == "passed" and quality == "answer_key" and without is True
                      for status, quality, without, _mode in rows)
    failure_streak = 0
    for status, quality, without, _mode in rows:
        if quality != "answer_key" or without is not True:
            continue
        if status == "passed":
            break
        failure_streak += status == "failed"
    last = rows[0] if rows else (None, None, None, None)
    return adapt_teaching(TeachingEvidence(
        verified_independent_failures=valid_failures,
        verified_independent_passes=valid_passes,
        failures_since_verified_pass=failure_streak,
        latest_retest_status=last[0], latest_retest_quality=last[1],
        latest_retest_without_hints=last[2], latest_assessment_mode=last[3],
        pending_remediation=pending_remediation,
    ))


def adapt_teaching(evidence: TeachingEvidence) -> dict:
    """Policy label is not a diagnosis. Never infer a cognitive root cause."""
    failed = max(0, min(int(evidence.verified_independent_failures), 100))
    passed = max(0, min(int(evidence.verified_independent_passes), 100))
    failure_streak = max(0, min(int(evidence.failures_since_verified_pass), failed))
    latest_status = evidence.latest_retest_status
    quality = evidence.latest_retest_quality
    independent = evidence.latest_retest_without_hints is True
    verified = quality == "answer_key" and independent

    if evidence.pending_remediation > 0:
        method, next_step = "complete_bounded_remediation", "finish_existing_tasks"
    elif latest_status == "failed" and verified:
        method = "prerequisite_probe" if failure_streak >= 2 else "contrastive_examples"
        next_step = "review_evidence_then_confirm_remediation"
    elif latest_status == "passed" and verified:
        method, next_step = "spaced_transfer", "plan_future_independent_check"
    elif latest_status == "awaiting_review" or (latest_status in ("failed", "passed") and not verified):
        method, next_step = "independent_evidence_check", "request_verification"
    elif failure_streak:
        method, next_step = "contrastive_examples", "review_evidence_then_confirm_remediation"
    else:
        method, next_step = "active_recall", "continue_goal"

    return {
        "strategy_version": "teaching-adjustment-beta-v1",
        "method": method,
        "next_step": next_step,
        "independent_failures": failed,
        "independent_passes": passed,
        "failures_since_verified_pass": failure_streak,
        "root_cause": "unknown",
        "cause_requires_confirmation": True,
        "max_daily_remediation": 2,
        "requires_explicit_plan_confirmation": True,
        "goal_exam_verified": bool(latest_status == "passed" and verified and evidence.latest_assessment_mode in ("past_exam", "source_based")),
        "skill_mastery_verified": False,
        "source": "verified_assessment_metadata_only",
    }
