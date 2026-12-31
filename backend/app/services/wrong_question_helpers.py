"""错题本路由的纯函数/常量助手簇（无 DB/无 FastAPI 依赖）"""
from datetime import datetime
from typing import Any, Literal

from app.services.open_learning_evidence import (
    ConsolidationStage,
    OpenOutcome,
    WrongQuestionMetrics,
    WrongQuestionProgress,
    WrongQuestionProgressInput,
    derive_wrong_question_progress,
)
from app.utils.utc import UTC, to_utc

# ===== 常量 =====
_PROGRESS_EVENT_TYPES: tuple[str, ...] = (
    "review.completed",
    "review_complete",
    "practice.answered",
    "practice.explanation",
    "l1.evaluated",
    "outcome.objective_assessed",
    "wrong_question.manual_status_updated",
    "wrong_question.verified",
    "practice.revoked",
    "review.revoked",
    "evidence.revoked",
)

_REVOCATION_EVENT_TYPES: frozenset[str] = frozenset(
    {"practice.revoked", "review.revoked", "evidence.revoked"}
)

_REVIEW_EVENT_TYPES: frozenset[str] = frozenset({"review.completed", "review_complete"})
_L1_EVENT_TYPES: frozenset[str] = frozenset({"practice.answered", "practice.explanation", "l1.evaluated"})
_VERIFIED_OUTCOME_VALUES: frozenset[str] = frozenset({"verified_correct", "verified_incorrect"})
_OBJECTIVE_SOURCES = frozenset({"first_party_outcome", "outcome_retest", "retest_grader", "output_evaluation", "retest"})

VALID_CONSOLIDATION_STAGES: tuple[ConsolidationStage, ...] = (
    "unpracticed",
    "practiced",
    "consolidating",
    "awaiting_verification",
    "verified_passed",
    "needs_recheck",
)

# ===== 纯工具函数 =====
def _safe_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None

def _safe_utc(dt: datetime | None) -> datetime:
    if dt is None:
        return datetime.min.replace(tzinfo=UTC)
    return to_utc(dt)

def _event_wrong_question_id(ev: Any, data: dict[str, Any]) -> int | None:
    direct = _safe_int(getattr(ev, "wrong_question_id", None))
    if direct is not None:
        return direct
    in_data = _safe_int(data.get("wrong_question_id"))
    if in_data is not None:
        return in_data
    item_type = str(data.get("item_type") or data.get("target_type") or "").strip()
    if item_type in ("question", "wrong_question"):
        return _safe_int(data.get("item_id") if data.get("item_id") is not None else data.get("target_id"))
    return None

def _evidence_wrong_question_id(row: Any, payload: dict[str, Any]) -> int | None:
    in_payload = _safe_int(payload.get("wrong_question_id"))
    if in_payload is not None:
        return in_payload
    source_id = str(getattr(row, "source_id", "") or "").strip()
    for prefix in ("question:", "wrong_question:"):
        if source_id.startswith(prefix):
            return _safe_int(source_id[len(prefix):])
    return None

def _conflicts_with_independence(data: dict[str, Any]) -> bool:
    return (
        data.get("independent") is False or data.get("answer_revealed_before_attempt") is True
        or data.get("used_hint") is True or data.get("hint_used") is True
        or data.get("hint_exposure") not in (None, "none")
        or data.get("verification") in ("assisted", "unverified", "self_rated")
    )

def _independent_result(data: dict[str, Any]) -> bool:
    """Missing/unknown help status is not affirmative evidence of independence."""
    return (
        data.get("independent") is True and not _conflicts_with_independence(data)
        and (data.get("hint_exposure") == "none" or data.get("hint_used") is False or data.get("used_hint") is False)
    )

def _normalize_l1_outcome(raw: Any) -> OpenOutcome | None:
    if raw is None:
        return None
    val = str(raw).strip().lower()
    if val in ("covered", "correct"):
        return "covered"
    if val in ("partial", "partly_correct"):
        return "partial"
    if val in ("contradicted", "incorrect", "wrong"):
        return "contradicted"
    if val == "omitted":
        return "omitted"
    if val == "unknown":
        return "unknown"
    return None

def _fallback_progress(wq: Any) -> WrongQuestionProgress:
    is_legacy_manual = getattr(wq, "mastery_status", None) in ("partial", "mastered")
    return derive_wrong_question_progress(
        WrongQuestionProgressInput(
            wrong_question_id=int(getattr(wq, "id", 0)),
            practice_count=max(0, int(getattr(wq, "review_count", 0) or 0)),
            manual_status=getattr(wq, "mastery_status", None) if is_legacy_manual else None,
            manual_source="user_manual" if is_legacy_manual else None,
            revoked=getattr(wq, "retracted_at", None) is not None,
        )
    )

def serialize_wrong_question_metrics(metrics: WrongQuestionMetrics) -> dict[str, Any]:
    """Serialize ``WrongQuestionMetrics`` to the canonical G2 D08 API payload."""
    return {
        "metric_version": metrics.metric_version,
        "total_wrong_questions": metrics.active_count,
        "active_count": metrics.active_count,
        "revoked_count": metrics.revoked_count,
        "legacy_marked_count": metrics.legacy_marked_count,
        "practiced_count": metrics.practiced_count,
        "verified_count": metrics.verified_count,
        "latest_verified_pass_count": metrics.latest_verified_pass_count,
        "legacy_marked_rate": metrics.legacy_marked_rate,
        "legacy_marked_rate_label": "标记比例",
        "practiced_rate": metrics.practiced_rate,
        "verified_coverage_rate": metrics.verified_coverage_rate,
        "latest_verified_pass_rate": metrics.latest_verified_pass_rate,
    }

# 导出所有符号
__all__ = [
    "_PROGRESS_EVENT_TYPES",
    "_REVOCATION_EVENT_TYPES",
    "_REVIEW_EVENT_TYPES",
    "_L1_EVENT_TYPES",
    "_VERIFIED_OUTCOME_VALUES",
    "_OBJECTIVE_SOURCES",
    "VALID_CONSOLIDATION_STAGES",
    "_safe_int",
    "_safe_utc",
    "_event_wrong_question_id",
    "_evidence_wrong_question_id",
    "_conflicts_with_independence",
    "_independent_result",
    "_normalize_l1_outcome",
    "_fallback_progress",
    "serialize_wrong_question_metrics",
]