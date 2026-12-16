"""Agora 市集 API：列表/搜索、发布/更新、下架、复制到自己的世界。"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.database import get_db
from app.models.user import User
from app.services import agora_service

router = APIRouter(prefix="/api/agora", tags=["Agora 市集"])


class PublishRequest(BaseModel):
    world_id: int = Field(..., ge=1)


@router.get("")
async def list_agora(
    q: str | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return await agora_service.list_agora(db, int(current_user.id), q)


@router.post("/publish", status_code=201)
async def publish_world(
    body: PublishRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return await agora_service.publish_world(db, int(current_user.id), body.world_id)


@router.delete("/{listing_id}", status_code=204)
async def delete_listing(
    listing_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    await agora_service.delete_listing(db, int(current_user.id), listing_id)
    return None


@router.post("/{listing_id}/copy", status_code=201)
async def copy_listing(
    listing_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return await agora_service.copy_listing(db, int(current_user.id), listing_id)
