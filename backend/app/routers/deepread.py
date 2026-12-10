"""逐章精读接口（SSE）。

为什么单独一条流、而不是塞进 /api/chat：精读是「逐段多次调用模型」的长过程，
需要按段推进度（精读第 k/N 段），和普通对话的 token 流不是一回事；
笔记走 Note，正文不污染对话历史。

事件序列：
  {"type":"start","stage":"deepread","total":N,"mode":"concat"}
  {"type":"progress","stage":"deepread","done":k,"total":N}
  {"type":"note","note":{"id":..,"title":..}}     # 成品已落库
  {"type":"final","content":"..."}                # 成品正文（前端直接渲染）
  {"type":"error","message":"..."}
  [DONE]
"""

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
from app.models.material import Chapter, Material
from app.services.deepread_pipeline import MODES, build_note, run_deepread
from app.services.deepread_sections import split_sections

logger = logging.getLogger(__name__)

router = APIRouter()


async def _load_sections(db: AsyncSession, material: Material):
    rows = (
        await db.execute(
            select(Chapter)
            .where(Chapter.material_id == material.id)
            .order_by(Chapter.source_start.nulls_last(), Chapter.id)
        )
    ).scalars().all()
    # split_sections 要的是带 source_start/source_end 的对象，直接喂 ORM 行
    return split_sections(material.content or "", list(rows))


async def _deepread_events(db: AsyncSession, user_id: int, material_id: int, mode: str) -> AsyncIterator[str]:
    def sse(payload: dict) -> str:
        return "data: " + json.dumps(payload, ensure_ascii=False) + "\n\n"

    material = (
        await db.execute(select(Material).where(Material.id == material_id, Material.user_id == user_id))
    ).scalars().first()
    if material is None:
        yield sse({"type": "error", "message": "资料不存在或无权访问"})
        yield "data: [DONE]\n\n"
        return

    try:
        sections = await _load_sections(db, material)
    except Exception as exc:  # 切分失败不该让整条流静默
        logger.warning("精读切分失败 material=%s: %s", material_id, exc)
        yield sse({"type": "error", "message": "资料正文无法切分，请先确认已解析"})
        yield "data: [DONE]\n\n"
        return

    queue: asyncio.Queue = asyncio.Queue()

    async def progress(done: int, total: int) -> None:
        await queue.put({"type": "progress", "stage": "deepread", "done": done, "total": total})

    async def worker() -> None:
        try:
            provider = await AIProviderFactory.create_provider(db=db, user_id=user_id)
            result = await run_deepread(
                ai=provider, material=material, sections=sections, mode=mode, progress=progress
            )
            note = build_note(user_id=user_id, material=material, result=result)
            db.add(note)
            await db.commit()
            await db.refresh(note)
            await queue.put({"type": "note", "note": {"id": note.id, "title": note.title}})
            await queue.put({"type": "final", "content": result.content})
        except Exception as exc:
            logger.warning("精读失败 material=%s: %s", material_id, exc)
            await queue.put({"type": "error", "message": f"精读失败：{exc}"})
        finally:
            await queue.put(None)

    # 段数（章节）和批数（模型调用组数）不是一回事：这里只报段数，批数由 progress 带
    yield sse({"type": "start", "stage": "deepread", "sections": len(sections), "mode": mode})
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


@router.post("/{material_id}")
async def deepread_material(
    material_id: int,
    mode: str = "concat",
    db: AsyncSession = Depends(get_db),
    user=Depends(get_current_user),
):
    if mode not in MODES:
        raise HTTPException(status_code=400, detail=f"mode 只能是 {'/'.join(MODES)}")
    return StreamingResponse(
        _deepread_events(db, int(user.id), material_id, mode),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
