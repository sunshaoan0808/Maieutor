"""Today cockpit primary-action arbitration route (G3 · C11, C15, D12)."""
from __future__ import annotations

from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.database import get_db
from app.models.user import User
from app.services.learning_event_service import record_learning_event
from app.services.learning_session_context import LearningScopeNotFound
from app.services import highlight_service
from app.services.today_primary_action_service import resolve_today_primary_action
from app.utils.utc import UtcDateTime

router = APIRouter()

@router.get("/primary-action")
async def get_today_primary_action(
    available_minutes: int | None = Query(default=None, ge=0, le=1440),
    exclude_action_id: str | None = Query(default=None, pattern=r"^(action|micro)-[0-9a-f]{20}$"),
    skip_review_today: bool = Query(default=False),
    goal_id: int | None = Query(default=None, ge=1),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """将教练的统一学习焦点映射为今日主行动，支持服务端校验的临时纠偏。"""
    try:
        return await resolve_today_primary_action(
            db,
            int(current_user.id),
            available_minutes=available_minutes,
            exclude_action_id=exclude_action_id,
            skip_review_today=skip_review_today,
            goal_id=goal_id,
        )
    except LearningScopeNotFound as exc:
        raise HTTPException(status_code=404, detail="学习目标不存在") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

class ActionStart(BaseModel):
    action_id: str = Field(pattern=r"^(action|micro)-[0-9a-f]{20}$")
    request_id: UUID
    available_minutes: int | None = Field(default=None, ge=0, le=1440)
    exclude_action_id: str | None = Field(default=None, pattern=r"^(action|micro)-[0-9a-f]{20}$")
    skip_review_today: bool = False
    goal_id: int | None = Field(default=None, ge=1)

@router.post("/primary-action/start")
async def start_action(
    data: ActionStart,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """An explicit launch is not a completion. Never persist titles or answers."""
    uid = int(current_user.id)
    try:
        result = await resolve_today_primary_action(
            db,
            uid,
            available_minutes=data.available_minutes,
            exclude_action_id=data.exclude_action_id,
            skip_review_today=data.skip_review_today,
            goal_id=data.goal_id,
        )
    except LearningScopeNotFound:
        return {"recorded": False}
    meta = result["primary_action"]["meta"]
    if data.action_id != meta["action_id"]:
        return {"recorded": False}
    for key, kind in (("retest_id", "retest"), ("card_id", "anki_card"), ("review_id", "review_schedule"),
                      ("conversation_id", "conversation"), ("task_id", "task"), ("chapter_id", "chapter")):
        if key == "retest_id" and meta["reason_code"] != "take_retest":
            continue
        if meta.get(key):
            await record_learning_event(db, uid, "learning.action_started", source="today",
                payload={"target_type": kind, "target_id": meta[key], "action_id": data.action_id},
                dedupe_key=f"launch:{data.request_id}")
            return {"recorded": True}
    return {"recorded": False}


class TodayHighlightItem(BaseModel):
    id: int
    material_id: int
    material_title: Optional[str] = None
    chapter_id: Optional[int] = None
    quote: str
    color: str
    note: Optional[str] = None
    start_offset: int
    created_at: UtcDateTime


class TodayHighlightsResponse(BaseModel):
    items: list[TodayHighlightItem]
    total: int


@router.get("/highlights", response_model=TodayHighlightsResponse)
async def get_today_highlights(
    limit: int = Query(default=5, ge=1, le=20),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Return the current user's most recent highlights across materials."""
    rows, total = await highlight_service.list_recent_highlights(
        db, user_id=int(current_user.id), limit=limit
    )
    return TodayHighlightsResponse(
        items=[
            TodayHighlightItem(
                id=int(row.id),
                material_id=int(row.material_id),
                material_title=title,
                chapter_id=row.chapter_id,
                quote=row.quote,
                color=row.color,
                note=row.note,
                start_offset=int(row.start_offset),
                created_at=row.created_at,
            )
            for row, title in rows
        ],
        total=total,
    )
