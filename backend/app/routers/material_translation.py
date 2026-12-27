"""English material translation cache + SSE generation endpoint."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import AsyncIterator

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.factory import AIProviderFactory
from app.auth import get_current_user
from app.database import get_db
from app.models.material import Material
from app.models.note import Note
from app.services.material_translation_service import (
    build_translation_note,
    latest_translation_note,
    load_translation_source,
    note_matches_source,
    run_translation,
)
from app.utils.utc import to_utc_iso

logger = logging.getLogger(__name__)

router = APIRouter()


async def _owned_material(db: AsyncSession, material_id: int, user_id: int) -> Material | None:
    return (
        await db.execute(
            select(Material).where(Material.id == material_id, Material.user_id == user_id)
        )
    ).scalars().first()


@router.get("/{material_id}/translation")
async def translation_cache(
    material_id: int,
    db: AsyncSession = Depends(get_db),
    user=Depends(get_current_user),
):
    user_id = int(user.id)
    material = await _owned_material(db, material_id, user_id)
    if material is None:
        raise HTTPException(status_code=404, detail="资料不存在或无权访问")
    source = await load_translation_source(db, material)
    note = await latest_translation_note(db, user_id=user_id, material_id=material_id)
    if note is None:
        return {
            "material_id": material_id,
            "content": None,
            "title": None,
            "created_at": None,
            "source_chars": len(source.text),
            "segments": len(source.segments),
            "stale": False,
        }
    return {
        "material_id": material_id,
        "content": note.content,
        "title": note.title,
        "created_at": to_utc_iso(note.updated_at or note.created_at),
        "source_chars": len(source.text),
        "segments": len(source.segments),
        "stale": not note_matches_source(note, source.fingerprint),
    }


async def _translation_events(
    db: AsyncSession, user_id: int, material_id: int
) -> AsyncIterator[str]:
    def sse(payload: dict) -> str:
        return "data: " + json.dumps(payload, ensure_ascii=False) + "\n\n"

    material = await _owned_material(db, material_id, user_id)
    if material is None:
        yield sse({"type": "error", "message": "资料不存在或无权访问"})
        yield "data: [DONE]\n\n"
        return

    source = await load_translation_source(db, material)
    if not source.chunks:
        yield sse({"type": "error", "message": "资料没有可翻译的正文，请先等待解析完成"})
        yield "data: [DONE]\n\n"
        return

    queue: asyncio.Queue = asyncio.Queue()

    async def progress(done: int, total: int) -> None:
        await queue.put({"type": "progress", "stage": "translation", "done": done, "total": total})

    async def on_chunk(index: int, content: str) -> None:
        await queue.put({"type": "chunk", "index": index, "content": content})

    async def worker() -> None:
        try:
            provider = await AIProviderFactory.create_provider(db=db, user_id=user_id)
            result = await run_translation(
                ai=provider,
                chunks=source.chunks,
                progress=progress,
                on_chunk=on_chunk,
            )
            existing = await latest_translation_note(db, user_id=user_id, material_id=material_id)
            if existing is None:
                note = build_translation_note(
                    user_id=user_id,
                    material=material,
                    content=result.content,
                    source_hash=source.fingerprint,
                    result=result,
                )
                db.add(note)
            else:
                note = build_translation_note(
                    user_id=user_id,
                    material=material,
                    content=result.content,
                    source_hash=source.fingerprint,
                    result=result,
                )
                existing.title = note.title
                existing.content = note.content
                existing.folder_path = note.folder_path
                existing.tags = note.tags
                note = existing
            await db.commit()
            await db.refresh(note)
            await queue.put({"type": "note", "note": {"id": note.id, "title": note.title}})
            await queue.put({"type": "final", "content": result.content})
        except Exception as exc:  # noqa: BLE001 - surface a readable SSE error
            logger.warning("资料翻译失败 material=%s: %s", material_id, str(exc)[:300])
            await db.rollback()
            await queue.put({"type": "error", "message": f"翻译失败：{exc}"})
        finally:
            await queue.put(None)

    yield sse({"type": "start", "stage": "translation", "total": len(source.chunks)})
    task = asyncio.create_task(worker())
    try:
        while True:
            item = await queue.get()
            if item is None:
                break
            yield sse(item)
    finally:
        if not task.done():
            task.cancel()
    yield "data: [DONE]\n\n"


@router.post("/{material_id}/translation")
async def translate_material(
    material_id: int,
    db: AsyncSession = Depends(get_db),
    user=Depends(get_current_user),
):
    material = await _owned_material(db, material_id, int(user.id))
    if material is None:
        raise HTTPException(status_code=404, detail="资料不存在或无权访问")
    return StreamingResponse(
        _translation_events(db, int(user.id), material_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
