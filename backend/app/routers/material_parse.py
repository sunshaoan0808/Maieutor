"""Material parse queue API: retry and per-user queue overview."""
from __future__ import annotations

import logging
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from app.auth import get_current_user
from app.database import get_db
from app.models.material import Material
from app.models.user import User
from app.services.parse_queue_service import PARSE_ACTIVE_STATUSES, get_parse_queue
from app.utils.utc import to_utc_iso

logger = logging.getLogger(__name__)

router = APIRouter()


class ParseQueueItem(BaseModel):
    id: int
    title: str
    content_status: str
    parse_attempts: int = 0
    parse_error: Optional[str] = None
    parse_started_at: Optional[str] = None
    updated_at: Optional[str] = None


class ParseQueueOverview(BaseModel):
    pending: int = 0
    extracting: int = 0
    failed: int = 0
    total: int = 0
    items: List[ParseQueueItem] = []


class ParseRetryResponse(BaseModel):
    id: int
    content_status: str
    queued: bool


def _iso(value) -> Optional[str]:
    return to_utc_iso(value) if value is not None else None


@router.get("/parse/queue", response_model=ParseQueueOverview)
async def get_parse_queue_overview(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Return the current user's pending/extracting/failed counts and recent items."""
    user_id = int(current_user.id)
    rows = (
        await db.execute(
            select(Material.content_status, func.count())
            .where(
                Material.user_id == user_id,
                Material.content_status.in_(PARSE_ACTIVE_STATUSES),
            )
            .group_by(Material.content_status)
        )
    ).all()
    counts = {str(status): int(count) for status, count in rows}

    recent = (
        await db.execute(
            select(Material)
            .options(defer(Material.content))
            .where(
                Material.user_id == user_id,
                Material.content_status.in_(PARSE_ACTIVE_STATUSES),
            )
            .order_by(Material.updated_at.desc(), Material.id.desc())
            .limit(10)
        )
    ).scalars().all()

    items = [
        ParseQueueItem(
            id=int(material.id),
            title=str(material.title or ""),
            content_status=str(material.content_status or ""),
            parse_attempts=int(material.parse_attempts or 0),
            parse_error=material.parse_error,
            parse_started_at=_iso(material.parse_started_at),
            updated_at=_iso(material.updated_at),
        )
        for material in recent
    ]
    pending = counts.get("pending", 0)
    extracting = counts.get("extracting", 0)
    failed = counts.get("failed", 0)
    return ParseQueueOverview(
        pending=pending,
        extracting=extracting,
        failed=failed,
        total=pending + extracting + failed,
        items=items,
    )


@router.post("/parse/{material_id}/retry", response_model=ParseRetryResponse)
async def retry_material_parse(
    material_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Reset a material to pending and enqueue it for another parse attempt."""
    user_id = int(current_user.id)
    material = await db.scalar(
        select(Material)
        .where(Material.id == int(material_id), Material.user_id == user_id)
        .execution_options(populate_existing=True)
    )
    if material is None:
        raise HTTPException(status_code=404, detail="资料不存在")
    if not material.file_path:
        raise HTTPException(status_code=400, detail="该资料没有可解析的原始文件")

    material.content_status = "pending"
    material.parse_error = None
    material.parse_started_at = None
    await db.flush()
    await db.commit()

    queued = get_parse_queue().enqueue(user_id, int(material_id))
    logger.info("资料解析重试已入队 material=%s queued=%s", material_id, queued)
    return ParseRetryResponse(
        id=int(material_id),
        content_status="pending",
        queued=queued,
    )
