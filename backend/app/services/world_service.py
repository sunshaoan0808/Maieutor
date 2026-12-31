"""世界与同伴服务：默认世界惰性创建、CRUD、激活切换、女娲落盘校验。"""
from __future__ import annotations

import re
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.coach_persona import CoachPersona
from app.models.world import World, WorldCompanion
from app.services.coach_persona_service import PRESET_ROWS, accessible_personas
from app.utils.mutation_lock import lock_user_mutation

DEFAULT_SLOTS = ("npc_a", "npc_b", "npc_c")
DEFAULT_WORLD_NAME = "苏格拉底实验室"
COMPANION_FIELDS = ("name", "bio", "pronoun", "personality")
WORLD_EDIT_FIELDS = ("name", "story", "learner_profile")
NUWA_TARGET_FIELDS = ("story", "learner_profile")

FIELD_LIMITS = {
    "name": 50,
    "bio": 200,
    "pronoun": 20,
    "personality": 800,
    "story": 2000,
    "learner_profile": 2000,
}
_FIELD_LABELS = {
    "name": "名字",
    "bio": "简介",
    "pronoun": "称呼",
    "personality": "性格",
    "story": "世界背景",
    "learner_profile": "学习者画像",
}
_SYSTEM_CHECK_RE = re.compile(r"\s*（系统核对：[^）]*）\s*")


def _preset_name(row: dict) -> str:
    card = row.get("card") or {}
    locales = card.get("locales") or {}
    localized = locales.get("zh-CN") or (next(iter(locales.values()), {}) if locales else {})
    name = str((localized or {}).get("name") or "").strip()
    return name or str(row.get("id") or "")


PRESET_NAMES = tuple(name for name in (_preset_name(row) for row in PRESET_ROWS) if name)


def validate_length(field: str, value: Any) -> str:
    """写入前长度校验；HTTP 输入越界返回 422。"""
    text = "" if value is None else str(value)
    limit = FIELD_LIMITS.get(field)
    if limit is not None and len(text) > limit:
        raise HTTPException(422, f"{_FIELD_LABELS.get(field, field)}不能超过 {limit} 个字符")
    return text


def _clean_name(value: str) -> str:
    name = validate_length("name", str(value or "").strip())
    if not name:
        raise HTTPException(422, "世界名称不能为空")
    return name

def _validate_avatar_url(user_id: int, value: Any) -> str:
    """同伴头像地址校验：空串/纯空白表示清除；其余必须是当前用户上传目录内的路径。

    只认 /api/uploads/images/{user_id}/{filename}，文件名不含路径分隔符，
    也不允许 .. 之类的目录穿越写法；不检查磁盘文件是否存在，不删除旧文件。
    """
    text = str(value or "").strip()
    if not text:
        return ""
    if len(text) > 500:
        raise HTTPException(422, "头像地址无效")
    pattern = re.compile(rf"^/api/uploads/images/{int(user_id)}/[A-Za-z0-9._-]+$")
    if not pattern.match(text):
        raise HTTPException(422, "头像地址无效")
    filename = text.rsplit("/", 1)[-1]
    if ".." in filename:
        raise HTTPException(422, "头像地址无效")
    return text


def _sorted_companions(companions: list[WorldCompanion]) -> list[WorldCompanion]:
    order = {slot: index for index, slot in enumerate(DEFAULT_SLOTS)}
    return sorted(companions, key=lambda row: (order.get(row.slot, 99), row.id or 0))


def serialize_companion(companion: WorldCompanion) -> dict:
    return {
        "slot": companion.slot,
        "name": companion.name or "",
        "bio": companion.bio or "",
        "pronoun": companion.pronoun or "",
        "personality": companion.personality or "",
        "avatar_url": companion.avatar_url or "",
    }


def serialize_world(world: World) -> dict:
    return {
        "id": int(world.id),
        "name": world.name or "",
        "story": world.story or "",
        "learner_profile": world.learner_profile or "",
        "is_active": bool(world.is_active),
        "companions": [
            serialize_companion(row) for row in _sorted_companions(list(world.companions or []))
        ],
    }


async def _default_companion_names(db: AsyncSession, user_id: int) -> list[str]:
    """现有 persona 名字优先，不足用预设名字补齐到三个槽位。"""
    names: list[str] = []

    def add(value: Any) -> None:
        cleaned = str(value or "").strip()
        if cleaned and cleaned not in names:
            names.append(cleaned)

    rows = await db.scalars(
        select(CoachPersona.name).where(accessible_personas(user_id)).limit(3)
    )
    for name in rows.all():
        add(name)
    for name in PRESET_NAMES:
        if len(names) >= len(DEFAULT_SLOTS):
            break
        add(name)
    fillers = ("同伴一", "同伴二", "同伴三")
    index = 0
    while len(names) < len(DEFAULT_SLOTS):
        add(fillers[index % len(fillers)])
        index += 1
    return names[: len(DEFAULT_SLOTS)]


async def _build_world(
    db: AsyncSession, user_id: int, name: str, *, active: bool, companion_names: list[str]
) -> World:
    world = World(user_id=user_id, name=name, story="", learner_profile="", is_active=active)
    db.add(world)
    await db.flush()
    for slot, companion_name in zip(DEFAULT_SLOTS, companion_names):
        db.add(
            WorldCompanion(
                world_id=int(world.id),
                slot=slot,
                name=companion_name,
                bio="",
                pronoun="",
                personality="",
            )
        )
    await db.flush()
    await db.refresh(world)
    return world


async def _load_worlds(db: AsyncSession, user_id: int) -> list[World]:
    return list(
        (
            await db.scalars(
                select(World)
                .where(World.user_id == user_id)
                .options(selectinload(World.companions))
                .order_by(World.id.asc())
            )
        ).all()
    )


async def ensure_worlds(db: AsyncSession, user_id: int) -> list[World]:
    """首次访问惰性创建默认世界；若没有激活世界则激活第一个。"""
    worlds = await _load_worlds(db, user_id)
    changed = False
    if not worlds:
        await lock_user_mutation(db, user_id)
        worlds = await _load_worlds(db, user_id)
        if not worlds:
            names = await _default_companion_names(db, user_id)
            await _build_world(
                db, user_id, DEFAULT_WORLD_NAME, active=True, companion_names=names
            )
            await db.commit()
            worlds = await _load_worlds(db, user_id)
            return worlds
    if worlds and not any(bool(row.is_active) for row in worlds):
        worlds[0].is_active = True
        changed = True
    if changed:
        await db.commit()
        worlds = await _load_worlds(db, user_id)
    return worlds


async def list_worlds(db: AsyncSession, user_id: int) -> dict:
    worlds = await ensure_worlds(db, user_id)
    active = next((row for row in worlds if row.is_active), worlds[0] if worlds else None)
    return {
        "worlds": [serialize_world(row) for row in worlds],
        "active_world_id": int(active.id) if active is not None else None,
    }


async def get_owned_world(db: AsyncSession, user_id: int, world_id: int) -> World:
    world = await db.scalar(
        select(World)
        .where(World.id == world_id, World.user_id == user_id)
        .options(selectinload(World.companions))
    )
    if world is None:
        raise HTTPException(404, "World not found")
    return world


async def create_world(db: AsyncSession, user_id: int, name: str) -> dict:
    cleaned = _clean_name(name)
    await lock_user_mutation(db, user_id)
    existing = await db.scalar(
        select(World.id).where(World.user_id == user_id).limit(1)
    )
    names = await _default_companion_names(db, user_id)
    world = await _build_world(
        db, user_id, cleaned, active=existing is None, companion_names=names
    )
    await db.commit()
    world = await get_owned_world(db, user_id, int(world.id))
    return serialize_world(world)


async def update_world(
    db: AsyncSession, user_id: int, world_id: int, fields: dict[str, Any]
) -> dict:
    world = await get_owned_world(db, user_id, world_id)
    if "name" in fields and fields["name"] is not None:
        world.name = _clean_name(fields["name"])
    for key in ("story", "learner_profile"):
        if key in fields and fields[key] is not None:
            setattr(world, key, validate_length(key, fields[key]))
    await db.commit()
    world = await get_owned_world(db, user_id, world_id)
    return serialize_world(world)


async def update_companion(
    db: AsyncSession, user_id: int, world_id: int, slot: str, fields: dict[str, Any]
) -> dict:
    if slot not in DEFAULT_SLOTS:
        raise HTTPException(404, "Companion not found")
    world = await get_owned_world(db, user_id, world_id)
    companion = next((row for row in world.companions if row.slot == slot), None)
    if companion is None:
        raise HTTPException(404, "Companion not found")
    for key in COMPANION_FIELDS:
        if key not in fields or fields[key] is None:
            continue
        value = validate_length(key, fields[key])
        if key == "name":
            value = value.strip()
        setattr(companion, key, value)
    if fields.get("avatar_url") is not None:
        companion.avatar_url = _validate_avatar_url(user_id, fields["avatar_url"])
    await db.commit()
    world = await get_owned_world(db, user_id, world_id)
    companion = next(row for row in world.companions if row.slot == slot)
    return serialize_companion(companion)


async def activate_world(db: AsyncSession, user_id: int, world_id: int) -> dict:
    world = await get_owned_world(db, user_id, world_id)
    await lock_user_mutation(db, user_id)
    await db.execute(
        update(World)
        .where(World.user_id == user_id)
        .values(is_active=False)
        .execution_options(synchronize_session=False)
    )
    world = await get_owned_world(db, user_id, world_id)
    world.is_active = True
    await db.commit()
    world = await get_owned_world(db, user_id, world_id)
    return serialize_world(world)


def world_snapshot(world: World) -> dict:
    companions = {
        row.slot: serialize_companion(row) for row in _sorted_companions(list(world.companions or []))
    }
    for slot in DEFAULT_SLOTS:
        companions.setdefault(
            slot,
            {
                "slot": slot,
                "name": "",
                "bio": "",
                "pronoun": "",
                "personality": "",
                "avatar_url": "",
            },
        )
    return {
        "id": int(world.id),
        "name": world.name or "",
        "story": world.story or "",
        "learner_profile": world.learner_profile or "",
        "companions": companions,
    }


def allowed_edit_paths(snapshot: dict) -> dict[str, tuple[str, str | None]]:
    """path -> (field, slot|None)。"""
    paths: dict[str, tuple[str, str | None]] = {
        "story": ("story", None),
        "learner_profile": ("learner_profile", None),
    }
    companions = snapshot.get("companions") or {}
    for slot in DEFAULT_SLOTS:
        if slot not in companions:
            continue
        for field in COMPANION_FIELDS:
            paths[f"{slot}.{field}"] = (field, slot)
    return paths


def edit_label(snapshot: dict, path: str, mapping: dict[str, tuple[str, str | None]]) -> str:
    field, slot = mapping[path]
    if slot is None:
        return _FIELD_LABELS[field]
    companion = (snapshot.get("companions") or {}).get(slot) or {}
    name = str(companion.get("name") or "").strip() or slot
    return f"{name}的{_FIELD_LABELS[field]}"


def system_check_line(changed_labels: list[str]) -> str:
    if not changed_labels:
        return "（系统核对：这一轮没有修改任何设定。）"
    return f"（系统核对：这一轮只修改了{'、'.join(changed_labels)}，其他设定没有变。）"


def strip_system_check(reply: str) -> str:
    return _SYSTEM_CHECK_RE.sub("", str(reply or "")).strip()


def apply_nuwa_edits(world: World, edits: list[dict]) -> tuple[list[str], list[str], str]:
    """把已校验的 edits 应用到 ORM 对象，返回 (changed, labels, reply_placeholder)。

    reply 的系统核对行由调用方用 changed/labels 生成，确保只列出真实变更。
    """
    snapshot = world_snapshot(world)
    mapping = allowed_edit_paths(snapshot)
    original: dict[str, str] = {}
    for path, (field, slot) in mapping.items():
        if slot is None:
            original[path] = str(snapshot.get(field) or "")
        else:
            original[path] = str(((snapshot.get("companions") or {}).get(slot) or {}).get(field) or "")

    final = dict(original)
    for edit in edits:
        path = str(edit.get("path") or "")
        if path not in mapping:
            raise ValueError(f"unknown edit path: {path}")
        value = str(edit.get("value") or "").strip()
        field, _slot = mapping[path]
        limit = FIELD_LIMITS[field]
        if len(value) > limit:
            raise ValueError(f"{path} exceeds {limit} chars")
        final[path] = value

    changed_slots: list[str] = []
    changed_world: list[str] = []
    labels: list[str] = []

    companions_by_slot = {row.slot: row for row in world.companions}
    for slot in DEFAULT_SLOTS:
        slot_changed = False
        companion = companions_by_slot.get(slot)
        for field in COMPANION_FIELDS:
            path = f"{slot}.{field}"
            if path not in final or final[path] == original.get(path):
                continue
            if companion is None:
                continue
            setattr(companion, field, final[path])
            slot_changed = True
            labels.append(edit_label(snapshot, path, mapping))
        if slot_changed:
            changed_slots.append(slot)

    for field in NUWA_TARGET_FIELDS:
        if final.get(field, "") == original.get(field, ""):
            continue
        setattr(world, field, final[field])
        changed_world.append(field)
        labels.append(edit_label(snapshot, field, mapping))

    changed = [*changed_slots, *changed_world]
    return changed, labels, ""
