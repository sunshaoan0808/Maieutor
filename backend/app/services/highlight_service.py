"""Persistence operations for owner-scoped material highlights."""
from __future__ import annotations

from typing import Any, Optional

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.highlight import MaterialHighlight
from app.models.material import Material

MAX_QUOTE_LENGTH = 2000


def _offset(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return -1


def _quote(value: str) -> str:
    return (value or "").strip()[:MAX_QUOTE_LENGTH]


async def list_highlights(
    db: AsyncSession, *, user_id: int, material_id: int
) -> list[MaterialHighlight]:
    result = await db.execute(
        select(MaterialHighlight)
        .where(
            MaterialHighlight.user_id == user_id,
            MaterialHighlight.material_id == material_id,
        )
        .order_by(MaterialHighlight.start_offset.asc(), MaterialHighlight.id.asc())
    )
    return list(result.scalars().all())


async def create_highlight(
    db: AsyncSession,
    *,
    user_id: int,
    material_id: int,
    quote: str,
    start_offset: int = -1,
    end_offset: int = -1,
    color: str = "amber",
    note: Optional[str] = None,
    chapter_id: Optional[int] = None,
    locator: Optional[str] = None,
) -> MaterialHighlight:
    row = MaterialHighlight(
        user_id=int(user_id),
        material_id=int(material_id),
        chapter_id=chapter_id,
        quote=_quote(quote),
        start_offset=_offset(start_offset),
        end_offset=_offset(end_offset),
        color=(color or "amber")[:16],
        note=note,
        locator=(locator or None) and str(locator)[:2048],
    )
    # 合并重复选区：新范围被已有高亮完整覆盖时直接复用，避免同一句划两次出现两条。
    # （思路对齐 Torto 的 normalize/contained 去重，实现自写。）
    if row.start_offset >= 0 and row.start_offset < row.end_offset:
        covered = await db.scalar(
            select(MaterialHighlight)
            .where(
                MaterialHighlight.user_id == int(user_id),
                MaterialHighlight.material_id == int(material_id),
                MaterialHighlight.start_offset <= row.start_offset,
                MaterialHighlight.end_offset >= row.end_offset,
            )
            .order_by(MaterialHighlight.id.asc())
        )
        if covered is not None:
            return covered
    try:
        async with db.begin_nested():
            db.add(row)
            await db.flush()
    except IntegrityError:
        existing = await db.scalar(
            select(MaterialHighlight).where(
                MaterialHighlight.user_id == int(user_id),
                MaterialHighlight.material_id == int(material_id),
                MaterialHighlight.start_offset == row.start_offset,
                MaterialHighlight.end_offset == row.end_offset,
            )
        )
        if existing is None:
            raise
        return existing
    await db.refresh(row)
    return row


async def update_highlight(
    db: AsyncSession,
    *,
    user_id: int,
    highlight_id: int,
    fields: dict[str, Any],
) -> Optional[MaterialHighlight]:
    row = await db.scalar(
        select(MaterialHighlight).where(
            MaterialHighlight.id == int(highlight_id),
            MaterialHighlight.user_id == int(user_id),
        )
    )
    if row is None:
        return None
    if "color" in fields and fields["color"] is not None:
        row.color = str(fields["color"])[:16]
    if "note" in fields:
        row.note = fields["note"]
    await db.flush()
    await db.refresh(row)
    return row


async def delete_highlight(
    db: AsyncSession, *, user_id: int, highlight_id: int
) -> bool:
    row = await db.scalar(
        select(MaterialHighlight).where(
            MaterialHighlight.id == int(highlight_id),
            MaterialHighlight.user_id == int(user_id),
        )
    )
    if row is None:
        return False
    await db.delete(row)
    await db.flush()
    return True


async def list_recent_highlights(
    db: AsyncSession, *, user_id: int, limit: int = 5
) -> tuple[list[tuple[MaterialHighlight, Optional[str]]], int]:
    """Read the current user's latest highlights across materials plus their total count."""
    uid = int(user_id)
    total = await db.scalar(
        select(func.count()).select_from(MaterialHighlight).where(
            MaterialHighlight.user_id == uid
        )
    )
    result = await db.execute(
        select(MaterialHighlight, Material.title)
        .outerjoin(Material, Material.id == MaterialHighlight.material_id)
        .where(MaterialHighlight.user_id == uid)
        .order_by(MaterialHighlight.created_at.desc(), MaterialHighlight.id.desc())
        .limit(int(limit))
    )
    rows = [(row[0], row[1]) for row in result.all()]
    return rows, int(total or 0)
