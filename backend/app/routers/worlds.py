"""世界与女娲 API：世界列表/新建/编辑/激活、同伴编辑、对话式改设定。"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.database import get_db
from app.models.user import User
from app.services import nuwa_service, world_service

router = APIRouter(prefix="/api/worlds", tags=["世界与女娲"])


class WorldCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=50)


class WorldPatchRequest(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=50)
    story: str | None = Field(None, max_length=2000)
    learner_profile: str | None = Field(None, max_length=2000)


class CompanionPatchRequest(BaseModel):
    name: str | None = Field(None, max_length=50)
    bio: str | None = Field(None, max_length=200)
    pronoun: str | None = Field(None, max_length=20)
    personality: str | None = Field(None, max_length=800)
    avatar_url: str | None = Field(None, max_length=500)


class NuwaRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=2000)


@router.get("")
async def list_worlds(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return await world_service.list_worlds(db, int(current_user.id))


@router.post("", status_code=201)
async def create_world(
    body: WorldCreateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return await world_service.create_world(db, int(current_user.id), body.name)


@router.patch("/{world_id}")
async def patch_world(
    world_id: int,
    body: WorldPatchRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    fields = body.model_dump(exclude_unset=True)
    return await world_service.update_world(db, int(current_user.id), world_id, fields)


@router.patch("/{world_id}/companions/{slot}")
async def patch_companion(
    world_id: int,
    slot: str,
    body: CompanionPatchRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    fields = body.model_dump(exclude_unset=True)
    return await world_service.update_companion(
        db, int(current_user.id), world_id, slot, fields
    )


@router.post("/{world_id}/activate")
async def activate_world(
    world_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return await world_service.activate_world(db, int(current_user.id), world_id)


@router.post("/{world_id}/nuwa")
async def nuwa_edit(
    world_id: int,
    body: NuwaRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return await nuwa_service.run_nuwa(db, int(current_user.id), world_id, body.message)
