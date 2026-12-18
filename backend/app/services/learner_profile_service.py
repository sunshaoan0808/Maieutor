"""学习者档案服务：创建/查询/更新/激活切换，惰性默认档案。"""
from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.learner_profile import (
    LearnerProfile,
    MAX_PROFILES,
    SUPPORTED_GENDERS,
    SUPPORTED_KNOWLEDGE_LEVELS,
    SUPPORTED_LANGUAGES,
)
from app.utils.mutation_lock import lock_user_mutation
from app.utils.utc import utc_now_db


DEFAULT_NAME = "学习者"
DEFAULT_GENDER = "unspecified"
DEFAULT_LANGUAGE = "zh-CN"
DEFAULT_KNOWLEDGE_LEVEL = "unknown"


def _validate_text(value: str | None, field: str, limit: int) -> str:
    cleaned = str(value or "").strip()
    if len(cleaned) > limit:
        raise HTTPException(422, f"{field}不能超过 {limit} 个字符")
    return cleaned


def _validate_knowledge_level(level: str | None) -> str:
    if level is None or level == "":
        return DEFAULT_KNOWLEDGE_LEVEL
    if level not in SUPPORTED_KNOWLEDGE_LEVELS:
        raise HTTPException(422, "当前水平取值不合法")
    return level


def _validate_name(name: str) -> str:
    cleaned = str(name or "").strip()
    if not cleaned:
        raise HTTPException(422, "档案名称不能为空")
    if len(cleaned) > 30:
        raise HTTPException(422, "档案名称不能超过 30 个字符")
    return cleaned


def _validate_gender(gender: str | None) -> str:
    if gender is None:
        return DEFAULT_GENDER
    if gender not in SUPPORTED_GENDERS:
        raise HTTPException(422, "性别取值不合法")
    return gender


def _validate_language(language: str | None) -> str:
    if language is None:
        return DEFAULT_LANGUAGE
    if language not in SUPPORTED_LANGUAGES:
        raise HTTPException(422, "教学语言取值不合法")
    return language


def _serialize(profile: LearnerProfile) -> dict[str, Any]:
    return {
        "id": int(profile.id),
        "name": profile.name,
        "gender": profile.gender,
        "teaching_language": profile.teaching_language,
        "occupation": profile.occupation or "",
        "knowledge_level": profile.knowledge_level or DEFAULT_KNOWLEDGE_LEVEL,
        "learning_goal": profile.learning_goal or "",
        "is_active": bool(profile.is_active),
    }


async def _load_profiles(db: AsyncSession, user_id: int) -> list[LearnerProfile]:
    return list(
        (
            await db.scalars(
                select(LearnerProfile)
                .where(LearnerProfile.user_id == user_id)
                .order_by(LearnerProfile.created_at.asc(), LearnerProfile.id.asc())
            )
        ).all()
    )


async def _ensure_default_profile(db: AsyncSession, user_id: int) -> list[LearnerProfile]:
    profiles = await _load_profiles(db, user_id)
    if not profiles:
        await lock_user_mutation(db, user_id)
        profiles = await _load_profiles(db, user_id)
        if not profiles:
            profile = LearnerProfile(
                user_id=user_id,
                name=DEFAULT_NAME,
                gender=DEFAULT_GENDER,
                teaching_language=DEFAULT_LANGUAGE,
                is_active=True,
            )
            db.add(profile)
            await db.commit()
            await db.refresh(profile)
            profiles = [profile]
    return profiles


def _build_state(profiles: list[LearnerProfile]) -> dict[str, Any]:
    active_profile = next((p for p in profiles if p.is_active), None)
    return {
        "profiles": [_serialize(p) for p in profiles],
        "active_profile_id": int(active_profile.id) if active_profile else None,
        "max_profiles": MAX_PROFILES,
    }


async def get_profiles_state(db: AsyncSession, user_id: int) -> dict[str, Any]:
    profiles = await _ensure_default_profile(db, user_id)
    return _build_state(profiles)


async def create_profile(
    db: AsyncSession,
    user_id: int,
    name: str,
    gender: str | None = None,
    teaching_language: str | None = None,
    occupation: str | None = None,
    knowledge_level: str | None = None,
    learning_goal: str | None = None,
) -> dict[str, Any]:
    cleaned_name = _validate_name(name)
    cleaned_gender = _validate_gender(gender)
    cleaned_language = _validate_language(teaching_language)
    cleaned_occupation = _validate_text(occupation, "职业", 60)
    cleaned_level = _validate_knowledge_level(knowledge_level)
    cleaned_goal = _validate_text(learning_goal, "目标深度", 200)

    await _ensure_default_profile(db, user_id)
    await lock_user_mutation(db, user_id)
    profiles = await _load_profiles(db, user_id)
    if len(profiles) >= MAX_PROFILES:
        raise HTTPException(422, "最多只能有 5 个学习档案")

    # 已有默认档案时新档案不抢当前激活位；仅在极端空状态才激活首份。
    is_active = len(profiles) == 0

    profile = LearnerProfile(
        user_id=user_id,
        name=cleaned_name,
        gender=cleaned_gender,
        teaching_language=cleaned_language,
        occupation=cleaned_occupation,
        knowledge_level=cleaned_level,
        learning_goal=cleaned_goal,
        is_active=is_active,
    )
    db.add(profile)
    await db.commit()
    await db.refresh(profile)

    # Reload to get full state
    profiles = await _load_profiles(db, user_id)
    return _build_state(profiles)


async def update_profile(
    db: AsyncSession,
    user_id: int,
    profile_id: int,
    name: str | None = None,
    gender: str | None = None,
    teaching_language: str | None = None,
    occupation: str | None = None,
    knowledge_level: str | None = None,
    learning_goal: str | None = None,
) -> dict[str, Any]:
    profile = await db.scalar(
        select(LearnerProfile).where(
            LearnerProfile.id == profile_id, LearnerProfile.user_id == user_id
        )
    )
    if profile is None:
        raise HTTPException(404, "档案不存在")

    if name is not None:
        profile.name = _validate_name(name)
    if gender is not None:
        profile.gender = _validate_gender(gender)
    if teaching_language is not None:
        profile.teaching_language = _validate_language(teaching_language)
    if occupation is not None:
        profile.occupation = _validate_text(occupation, "职业", 60)
    if knowledge_level is not None:
        profile.knowledge_level = _validate_knowledge_level(knowledge_level)
    if learning_goal is not None:
        profile.learning_goal = _validate_text(learning_goal, "目标深度", 200)

    await db.commit()
    await db.refresh(profile)

    profiles = await _load_profiles(db, user_id)
    return _build_state(profiles)


async def activate_profile(
    db: AsyncSession,
    user_id: int,
    profile_id: int,
) -> dict[str, Any]:
    await lock_user_mutation(db, user_id)

    profile = await db.scalar(
        select(LearnerProfile).where(
            LearnerProfile.id == profile_id, LearnerProfile.user_id == user_id
        )
    )
    if profile is None:
        raise HTTPException(404, "档案不存在")

    await db.execute(
        update(LearnerProfile)
        .where(LearnerProfile.user_id == user_id)
        .values(is_active=False)
        .execution_options(synchronize_session=False)
    )

    profile.is_active = True
    await db.commit()
    await db.refresh(profile)

    profiles = await _load_profiles(db, user_id)
    return _build_state(profiles)
