"""阅读统计 API：心跳写入与按本地日聚合。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.database import get_db
from app.models.material import Material
from app.models.user import User
from app.services import reading_stats_service
from app.utils.ownership import get_owned_row
from app.utils.utc import to_utc_iso

router = APIRouter(prefix="/api/reading", tags=["阅读统计"])


class HeartbeatRequest(BaseModel):
    material_id: int
    seconds: int = Field(..., ge=1, le=180)
    mode: str | None = Field(None, max_length=16)


class DailyStat(BaseModel):
    date: str
    seconds: int


class ReadingStatsResponse(BaseModel):
    days: int
    time_zone: str
    today_seconds: int
    window_seconds: int
    streak_days: int
    peak_hour: int | None
    hourly: list[int] = Field(..., min_length=24, max_length=24)
    daily: list[DailyStat]


@router.post("/heartbeat")
async def record_reading_heartbeat(
    body: HeartbeatRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """记录一次阅读心跳，返回当前会话的累计时长。"""
    user_id = int(current_user.id)
    await get_owned_row(db, Material, body.material_id, user_id, not_found_detail="资料不存在")
    row = await reading_stats_service.record_heartbeat(
        db,
        user_id=user_id,
        material_id=body.material_id,
        seconds=body.seconds,
        mode=body.mode or reading_stats_service.DEFAULT_MODE,
    )
    return {
        "material_id": row.material_id,
        "duration_seconds": row.duration_seconds,
        "started_at": to_utc_iso(row.started_at),
        "ended_at": to_utc_iso(row.ended_at),
    }


@router.get("/stats", response_model=ReadingStatsResponse)
async def get_reading_statistics(
    days: int = Query(30, ge=1, le=90),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """返回最近 days 个本地自然日（含今天）的阅读统计。"""
    return await reading_stats_service.get_reading_stats(
        db, user_id=int(current_user.id), days=days
    )
