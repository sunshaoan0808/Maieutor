"""用户学习画像路由"""
from datetime import date
from fastapi import APIRouter, Depends, Query, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from pydantic import BaseModel, Field
from typing import Optional, Any

from ..database import get_db
from ..auth import get_current_user
from ..models.user import User
from app.schemas.behavior_evidence import BehaviorEvidenceReport
from app.services.behavior_evidence_service import get_behavior_evidence, read_focus_date_range
from app.utils.utc import to_utc_iso
from app.services.profile_service import (
    get_or_compute_profile,
    compute_and_save_profile,
)

router = APIRouter()


# ── helpers ──────────────────────────────────────────────────────────────────

def _f(val: Any, default: float = 0.0) -> float:
    if val is None:
        return default
    return float(val)  # type: ignore[arg-type]


def _i(val: Any, default: int = 0) -> int:
    if val is None:
        return default
    return int(val)  # type: ignore[arg-type]


def _s(val: Any) -> Optional[str]:
    if val is None:
        return None
    return str(val)


# ── schema ────────────────────────────────────────────────────────────────────

class ProfileResponse(BaseModel):
    """用户画像响应"""
    user_id: int
    total_study_hours: float
    total_study_days: int
    total_pomodoros: int
    avg_session_duration: int
    avg_pomodoro_per_day: float
    optimal_hours: Optional[str]
    preferred_time_slots: Optional[Any]
    self_control_score: float = Field(deprecated=True, description="Legacy compatibility value; not a validated trait. Use evidence_summary.")
    consistency_score: float = Field(deprecated=True, description="Legacy compatibility value; not a validated trait. Use evidence_summary.")
    focus_score: float = Field(deprecated=True, description="Legacy compatibility value; not a validated trait. Use evidence_summary.")
    planning_score: float = Field(deprecated=True, description="Legacy compatibility value; not a validated trait. Use evidence_summary.")
    streak_days: int
    weak_points: Optional[Any]
    recent_performance: Optional[Any]
    last_updated: Optional[str]
    data_insufficient: bool = False
    insights: list[str] = []
    evidence_summary: Optional[dict[str, Any]] = None
    lifetime_metrics: Optional[dict[str, Any]] = None

    model_config = {"from_attributes": True}


def _build_response(uid: int, profile: Any) -> ProfileResponse:
    lu = profile.last_updated
    last_updated: Optional[str] = to_utc_iso(lu) if lu is not None else None
    perf: dict[str, Any] = profile.recent_performance or {}
    return ProfileResponse(
        user_id=uid,
        total_study_hours=_f(profile.total_study_hours),
        total_study_days=_i(profile.total_study_days),
        total_pomodoros=_i(profile.total_pomodoros),
        avg_session_duration=_i(profile.avg_session_duration),
        avg_pomodoro_per_day=_f(profile.avg_pomodoro_per_day),
        optimal_hours=_s(profile.optimal_hours),
        preferred_time_slots=profile.preferred_time_slots,
        self_control_score=_f(profile.self_control_score, 50.0),
        consistency_score=_f(profile.consistency_score, 50.0),
        focus_score=_f(profile.focus_score, 50.0),
        planning_score=_f(profile.planning_score, 50.0),
        streak_days=_i(perf.get("streak", 0)),
        weak_points=profile.weak_points,
        recent_performance=profile.recent_performance,
        last_updated=last_updated,
        data_insufficient=bool(perf.get("data_insufficient", False)),
        insights=list(perf.get("insights", [])),
        evidence_summary=perf.get("focus_evidence"),
        lifetime_metrics=perf.get("lifetime_metrics"),
    )


# ── routes ────────────────────────────────────────────────────────────────────

@router.get("/evidence/history")
async def get_focus_evidence_history(
    first_date: date | None = Query(None),
    last_date: date | None = Query(None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Read-only focus history for explicit day/week/month or all-time summaries.

    Uses the same canonical inclusion rules as /evidence. Never infers a
    duration from the planned timer. Large histories report truncation.
    """
    if first_date and last_date and first_date > last_date:
        raise HTTPException(status_code=422, detail="开始日期不能晚于结束日期")
    records, meta = await read_focus_date_range(
        db, int(current_user.id), first_day=first_date, last_day=last_date,
    )
    to = last_date or meta["today"]
    known_dates = [date.fromisoformat(r.local_date) for r in records if r.local_date]
    frm = first_date or (min(known_dates) if known_dates else to)
    return {
        "time_zone": meta["time_zone"],
        "time_zone_source": "coach_preference_or_utc_fallback",
        "window": {
            "first_local_date": frm.isoformat(),
            "last_local_date": to.isoformat(),
            "days": max(1, (to - frm).days + 1),
        },
        "coverage": {
            "truncated": meta["truncated"],
            "excluded_record_count": sum(not r.included for r in records),
        },
        "records": records,
    }


@router.get("/evidence", response_model=BehaviorEvidenceReport)
async def get_profile_evidence(
    days: int = Query(30, ge=1, le=366),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> BehaviorEvidenceReport:
    """Read current user evidence; no inference, memory writes or model calls."""
    return await get_behavior_evidence(db, int(current_user.id), days=days)

@router.get("", response_model=ProfileResponse)
async def get_profile(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ProfileResponse:
    """获取当前用户的学习画像（不存在时自动计算）"""
    uid = _i(current_user.id)
    profile = await get_or_compute_profile(db, uid)
    if profile is None:
        profile = await compute_and_save_profile(db, uid)
        await db.commit()
    return _build_response(uid, profile)


@router.post("/refresh", response_model=ProfileResponse)
async def refresh_profile(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> ProfileResponse:
    """立即重新计算用户画像并返回最新结果"""
    uid = _i(current_user.id)
    profile = await compute_and_save_profile(db, uid)
    await db.commit()
    return _build_response(uid, profile)
