"""Agora 市集服务：发布/更新、列表搜索、复制到自己的世界、下架。"""
from __future__ import annotations

import json
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.agora import AgoraListing
from app.models.world import World, WorldCompanion
from app.services.world_service import (
    DEFAULT_SLOTS,
    lock_user_mutation,
    serialize_world,
    validate_length,
    world_snapshot,
)
from app.utils.utc import utc_now_db

_SNAPSHOT_COMPANION_FIELDS = ("slot", "name", "bio", "pronoun", "personality")


def _empty_companions() -> list[dict[str, str]]:
    return [
        {"slot": slot, "name": "", "bio": "", "pronoun": "", "personality": ""}
        for slot in DEFAULT_SLOTS
    ]


def _normalize_companions(raw: Any) -> list[dict[str, str]]:
    """固定为 npc_a/npc_b/npc_c 三槽，且只保留市集快照允许的字段。

    avatar_url 属于上传者私有图片，不进入市集快照，也不参与复制。
    """
    by_slot: dict[str, dict[str, str]] = {}
    if isinstance(raw, dict):
        items = [{"slot": slot, **value} for slot, value in raw.items() if isinstance(value, dict)]
    elif isinstance(raw, list):
        items = raw
    else:
        items = []

    for item in items:
        if not isinstance(item, dict):
            continue
        slot = item.get("slot")
        if slot not in DEFAULT_SLOTS or slot in by_slot:
            continue
        by_slot[slot] = {
            field: str(item.get(field) or "")
            for field in _SNAPSHOT_COMPANION_FIELDS
        }

    normalized = _empty_companions()
    for item in normalized:
        item.update(by_slot.get(item["slot"], {}))
    return normalized


async def _serialize_listing(
    listing: AgoraListing, current_user_id: int
) -> dict[str, Any]:
    """序列化市集条目；不暴露 owner_id 等发布者身份。"""
    companions_data = _normalize_companions(json.loads(listing.companions_json or "[]"))
    return {
        "id": listing.id,
        "name": listing.name or "",
        "story": listing.story or "",
        "learner_profile": listing.learner_profile or "",
        "companions": companions_data,
        "is_mine": listing.owner_id == current_user_id,
    }


async def list_agora(
    db: AsyncSession, current_user_id: int, q: str | None = None
) -> dict[str, Any]:
    """列出市集条目，支持标题/背景搜索；total 为全量匹配数。"""
    filters = []
    if q:
        q_clean = q.strip()[:100]
        if q_clean:
            pattern = f"%{q_clean}%"
            filters.append(
                or_(
                    AgoraListing.name.ilike(pattern),
                    AgoraListing.story.ilike(pattern),
                )
            )

    query = (
        select(AgoraListing)
        .where(*filters)
        .order_by(AgoraListing.updated_at.desc(), AgoraListing.id.desc())
        .limit(60)
    )
    result = await db.scalars(query)
    listings = list(result.all())

    total = await db.scalar(
        select(func.count()).select_from(AgoraListing).where(*filters)
    )

    serialized = [await _serialize_listing(listing, current_user_id) for listing in listings]
    return {"listings": serialized, "total": int(total or 0)}


async def publish_world(
    db: AsyncSession, current_user_id: int, world_id: int
) -> dict[str, Any]:
    """发布/更新世界快照到市集；快照发布后与源世界解耦。"""
    await lock_user_mutation(db, current_user_id)
    world = await db.scalar(
        select(World)
        .where(World.id == world_id, World.user_id == current_user_id)
        .options(selectinload(World.companions))
    )
    if world is None:
        raise HTTPException(404, "世界不存在或不属于你")

    snapshot = world_snapshot(world)
    companions = _normalize_companions(snapshot.get("companions"))
    companions_json = json.dumps(companions, ensure_ascii=False)
    name = validate_length("name", snapshot["name"])
    story = validate_length("story", snapshot["story"])
    learner_profile = validate_length("learner_profile", snapshot["learner_profile"])

    existing = await db.scalar(
        select(AgoraListing).where(
            AgoraListing.owner_id == current_user_id,
            AgoraListing.source_world_id == world_id,
        )
    )
    if existing:
        existing.name = name
        existing.story = story
        existing.learner_profile = learner_profile
        existing.companions_json = companions_json
        existing.updated_at = utc_now_db()
        listing = existing
    else:
        listing = AgoraListing(
            owner_id=current_user_id,
            source_world_id=world_id,
            name=name,
            story=story,
            learner_profile=learner_profile,
            companions_json=companions_json,
        )
        db.add(listing)

    await db.commit()
    await db.refresh(listing)
    return await _serialize_listing(listing, current_user_id)


async def delete_listing(
    db: AsyncSession, current_user_id: int, listing_id: int
) -> None:
    """下架自己的发布；他人或不存在均 404。"""
    listing = await db.scalar(
        select(AgoraListing).where(
            AgoraListing.id == listing_id,
            AgoraListing.owner_id == current_user_id,
        )
    )
    if listing is None:
        raise HTTPException(404, "市集条目不存在或不属于你")

    await db.delete(listing)
    await db.commit()


async def copy_listing(
    db: AsyncSession, current_user_id: int, listing_id: int
) -> dict[str, Any]:
    """复制市集条目为自己的新世界。"""
    listing = await db.scalar(
        select(AgoraListing).where(AgoraListing.id == listing_id)
    )
    if listing is None:
        raise HTTPException(404, "市集条目不存在")

    companions = _normalize_companions(json.loads(listing.companions_json or "[]"))
    new_name = f"{listing.name}（市集）"[:50] if listing.name else "来自市集的世界"

    # 锁在读取当前世界数之前，避免并发复制同时生成两个 active 世界。
    await lock_user_mutation(db, current_user_id)
    existing_world = await db.scalar(
        select(World.id).where(World.user_id == current_user_id).limit(1)
    )
    is_first_world = existing_world is None

    new_world = World(
        user_id=current_user_id,
        name=new_name,
        story=listing.story or "",
        learner_profile=listing.learner_profile or "",
        is_active=is_first_world,
    )
    db.add(new_world)
    await db.flush()

    for companion in companions:
        db.add(
            WorldCompanion(
                world_id=new_world.id,
                slot=companion["slot"],
                name=companion["name"],
                bio=companion["bio"],
                pronoun=companion["pronoun"],
                personality=companion["personality"],
            )
        )

    await db.commit()

    copied = await db.scalar(
        select(World)
        .where(World.id == new_world.id)
        .options(selectinload(World.companions))
    )
    return serialize_world(copied)
