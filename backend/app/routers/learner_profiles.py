"""学习者档案 API：账号内最多 5 份，创建/编辑/切换。"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.database import get_db
from app.models.user import User
from app.services import learner_profile_service

router = APIRouter(prefix="/api/profiles", tags=["学习档案"])


class ProfileCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=30)
    gender: str | None = Field(None, max_length=16)
    teaching_language: str | None = Field(None, max_length=12)


class ProfilePatchRequest(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=30)
    gender: str | None = Field(None, max_length=16)
    teaching_language: str | None = Field(None, max_length=12)


@router.get("")
async def list_profiles(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return await learner_profile_service.get_profiles_state(db, int(current_user.id))


@router.post("", status_code=201)
async def create_profile(
    body: ProfileCreateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return await learner_profile_service.create_profile(
        db, int(current_user.id), body.name, body.gender, body.teaching_language
    )


@router.patch("/{profile_id}")
async def patch_profile(
    profile_id: int,
    body: ProfilePatchRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    fields = body.model_dump(exclude_unset=True)
    return await learner_profile_service.update_profile(
        db,
        int(current_user.id),
        profile_id,
        name=fields.get("name"),
        gender=fields.get("gender"),
        teaching_language=fields.get("teaching_language"),
    )


@router.post("/{profile_id}/activate")
async def activate_profile(
    profile_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return await learner_profile_service.activate_profile(db, int(current_user.id), profile_id)
