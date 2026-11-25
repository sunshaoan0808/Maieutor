"""Owner-scoped prompt-only chat Skill management, no executable scripts."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.database import get_db
from app.models.chat_skill import ChatSkillDefinition
from app.models.user import User
from app.services.chat_skill_service import (
    MAX_PER_USER, find_owned, list_chat_skills, skill_dict, validate_slug,
)

router = APIRouter()


class SkillCreate(BaseModel):
    slug: str = Field(min_length=2, max_length=32)
    name: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=500)
    instructions: str = Field(min_length=8, max_length=6000)
    enabled: bool = True


class SkillUpdate(BaseModel):
    expected_revision: int = Field(ge=1)
    slug: str | None = Field(default=None, min_length=2, max_length=32)
    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=500)
    instructions: str | None = Field(default=None, min_length=8, max_length=6000)
    enabled: bool | None = None


def _valid_text(value: str, label: str) -> str:
    text = value.strip()
    if not text:
        raise HTTPException(422, label + "不能为空")
    return text


@router.get("")
async def list_skills(
    db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user),
):
    return {"items": await list_chat_skills(db, int(current_user.id)), "max_custom": MAX_PER_USER}


@router.post("", status_code=201)
async def create_skill(
    body: SkillCreate,
    db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user),
):
    user_id = int(current_user.id)
    slug = validate_slug(body.slug.strip())
    count = await db.scalar(select(func.count(ChatSkillDefinition.id)).where(
        ChatSkillDefinition.user_id == user_id,
    ))
    if count is not None and count >= MAX_PER_USER:
        raise HTTPException(422, "当前最多创建 30 个自定义 Skill")
    row = ChatSkillDefinition(
        user_id=user_id, slug=slug, name=_valid_text(body.name, "名称"),
        description=body.description.strip(), instructions=_valid_text(body.instructions, "指令"),
        enabled=body.enabled,
    )
    db.add(row)
    try:
        await db.flush()
    except IntegrityError as exc:
        raise HTTPException(409, "该斜杠指令已存在，请换一个") from exc
    return skill_dict(row)


@router.patch("/{skill_id}")
async def update_skill(
    skill_id: int, body: SkillUpdate,
    db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user),
):
    row = await find_owned(db, int(current_user.id), skill_id, lock=True)
    if row.revision != body.expected_revision:
        raise HTTPException(409, "Skill 在其他窗口发生修改，请刷新后重试")
    for key in body.model_fields_set - {"expected_revision"}:
        value = getattr(body, key)
        if value is None:
            continue
        if key == "slug":
            value = validate_slug(value.strip())
        elif key in ("name", "instructions"):
            value = _valid_text(value, key)
        elif key == "description":
            value = value.strip()
        setattr(row, key, value)
    row.revision += 1
    try:
        await db.flush()
    except IntegrityError as exc:
        raise HTTPException(409, "该斜杠指令已存在，请换一个") from exc
    return skill_dict(row)


@router.delete("/{skill_id}")
async def delete_skill(
    skill_id: int, expected_revision: int,
    db: AsyncSession = Depends(get_db), current_user: User = Depends(get_current_user),
):
    row = await find_owned(db, int(current_user.id), skill_id, lock=True)
    if row.revision != expected_revision:
        raise HTTPException(409, "Skill 已被其他窗口修改，不能直接删除")
    await db.delete(row)
    return {"deleted": True, "id": "custom:" + str(skill_id)}
