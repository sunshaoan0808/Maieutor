"""Owner-scoped material queries used by the MCP bridge.

All reads and writes here are filtered by ``user_id``. A missing or foreign
material is reported as ``material not found`` so the tool never leaks whether
another account owns the id.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from mcp.server.mcpserver.exceptions import ToolError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.material import Material
from app.models.reading_state import MaterialAnnotation, MaterialReadingProgress
from app.services import reading_state_service, reading_stats_service
from app.services.retrieval_router import RetrievalRouter

MAX_EXCERPT_CHARS = 2000
MAX_LIST_LIMIT = 100
MAX_EXCERPT_LIMIT = 200
MAX_PROGRESS_ROWS = 20
NOT_FOUND = "material not found"


def _iso(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def _material_summary(material: Material) -> dict:
    return {
        "id": int(material.id),
        "title": material.title,
        "kind": material.doc_role or material.file_type or "material",
        "file_type": material.file_type,
        "content_status": material.content_status,
        "created_at": _iso(material.created_at),
        "updated_at": _iso(material.updated_at),
    }


def _annotation_summary(row: MaterialAnnotation) -> dict:
    return {
        "id": int(row.id),
        "material_id": int(row.material_id),
        "quote": row.quote,
        "body": row.body,
        "color": row.color,
        "chapter_title": row.chapter_title,
        "start_offset": int(row.start_offset),
        "end_offset": int(row.end_offset),
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


def _progress_summary(row: MaterialReadingProgress, *, title: Optional[str] = None) -> dict:
    summary = {
        "id": int(row.id),
        "material_id": int(row.material_id),
        "offset": int(row.offset or 0),
        "percent": float(row.percent or 0),
        "chapter_title": row.chapter_title,
        "quote": row.quote,
        "mode": row.mode,
        "device_id": row.device_id,
        "updated_at": _iso(row.updated_at),
    }
    if title is not None:
        summary["title"] = title
    return summary


async def _owned_material(db: AsyncSession, *, user_id: int, material_id: int) -> Material:
    row = await db.scalar(
        select(Material).where(
            Material.id == int(material_id),
            Material.user_id == int(user_id),
        )
    )
    if row is None:
        raise ToolError(NOT_FOUND)
    return row


async def list_materials(db: AsyncSession, *, user_id: int, limit: int = 20) -> dict:
    safe_limit = max(1, min(int(limit), MAX_LIST_LIMIT))
    rows = await db.scalars(
        select(Material)
        .where(Material.user_id == int(user_id))
        .order_by(Material.updated_at.desc(), Material.id.desc())
        .limit(safe_limit)
    )
    items = [_material_summary(row) for row in rows.all()]
    return {"items": items, "count": len(items)}


async def search_materials(
    db: AsyncSession, *, user_id: int, query: str, top_k: int = 5,
) -> dict:
    result = await RetrievalRouter(db).search_with_diagnostics(
        query, user_id=int(user_id), source_types=["material"], top_k=top_k,
    )
    hits = []
    for hit in result.hits:
        data = hit.to_dict()
        metadata = dict(data.get("metadata") or {})
        material_id = metadata.get("material_id", data.get("source_id"))
        hits.append({
            "material_id": int(material_id),
            "title": data.get("title"),
            "source": data.get("source"),
            "chunk_index": metadata.get("chunk_index"),
            "page_from": metadata.get("page_from"),
            "page_to": metadata.get("page_to"),
            "score": data.get("score"),
            "excerpt": str(data.get("excerpt") or "")[:MAX_EXCERPT_CHARS],
        })
    return {"hits": hits, "count": len(hits)}


async def get_material_excerpts(
    db: AsyncSession, *, user_id: int, material_id: int, limit: int = 50,
) -> dict:
    material = await _owned_material(db, user_id=user_id, material_id=material_id)
    safe_limit = max(1, min(int(limit), MAX_EXCERPT_LIMIT))
    rows = await reading_state_service.list_annotations(
        db, user_id=int(user_id), material_id=int(material_id),
    )
    items = [_annotation_summary(row) for row in rows[:safe_limit]]
    return {
        "material": _material_summary(material),
        "items": items,
        "count": len(items),
    }


async def create_excerpt(
    db: AsyncSession,
    *,
    user_id: int,
    material_id: int,
    quote: str,
    body: str = "",
    color: Optional[str] = None,
    chapter_title: Optional[str] = None,
) -> dict:
    await _owned_material(db, user_id=user_id, material_id=material_id)
    normalized_quote = str(quote or "").strip()[:reading_state_service.MAX_QUOTE_LENGTH]
    if not normalized_quote:
        raise ToolError("quote must not be empty")
    row = await reading_state_service.create_annotation(
        db,
        user_id=int(user_id),
        material_id=int(material_id),
        quote=normalized_quote,
        body=body or "",
        color=color,
        chapter_title=chapter_title,
    )
    return {"excerpt": _annotation_summary(row)}


async def get_reading_state(
    db: AsyncSession, *, user_id: int, material_id: Optional[int] = None,
) -> dict:
    if material_id is not None:
        material = await _owned_material(db, user_id=user_id, material_id=material_id)
        progress = await reading_state_service.get_progress(
            db, user_id=int(user_id), material_id=int(material_id),
        )
        return {
            "material": _material_summary(material),
            "progress": _progress_summary(progress) if progress is not None else None,
        }

    rows = (
        await db.execute(
            select(MaterialReadingProgress, Material.title)
            .join(Material, Material.id == MaterialReadingProgress.material_id)
            .where(
                MaterialReadingProgress.user_id == int(user_id),
                Material.user_id == int(user_id),
            )
            .order_by(MaterialReadingProgress.updated_at.desc(), MaterialReadingProgress.id.desc())
            .limit(MAX_PROGRESS_ROWS)
        )
    ).all()
    items = [_progress_summary(row, title=title) for row, title in rows]
    stats = await reading_stats_service.get_reading_stats(db, user_id=int(user_id), days=1)
    return {
        "items": items,
        "count": len(items),
        "today_seconds": stats["today_seconds"],
        "reading_stats": stats,
    }
