"""Portable teaching-pack export/import API."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.database import get_db
from app.models.user import User
from app.schemas.teaching_pack import TeachingPack
from app.services.roadmap_version_service import RoadmapVersionConflict
from app.services.teaching_pack_service import (
    export_teaching_pack as export_pack,
    import_teaching_pack as import_pack,
)

router = APIRouter()


@router.get("/export")
async def export_teaching_pack(
    goal_id: int = Query(ge=1),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return await export_pack(db, int(current_user.id), goal_id)


@router.post("/import")
async def import_teaching_pack(
    body: TeachingPack,
    goal_id: int = Query(ge=1),
    dry_run: bool = False,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        return await import_pack(
            db, int(current_user.id), goal_id, body, dry_run=dry_run,
        )
    except RoadmapVersionConflict as exc:
        raise HTTPException(
            409, detail={"code": exc.code, "message": exc.message},
        ) from exc
