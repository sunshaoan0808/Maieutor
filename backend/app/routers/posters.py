"""每章知识海报接口。

POST 生成（或命中本地缓存），GET 直接回 PNG。
文字由 poster_service 用 PIL 绘制，模型只负责输出 JSON 要点。

接线（main.py 由主控统一处理，本文件不主动修改）：
    from app.routers import posters
    app.include_router(posters.router, tags=["知识海报"])
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.factory import AIProviderFactory
from app.auth import get_current_user
from app.database import get_db
from app.models.material import Chapter, Material
from app.services.deepread_sections import section_text, split_sections
from app.services.poster_service import (
    POSTER_SIZE,
    build_poster_outline,
    poster_path,
    render_poster,
    section_fingerprint,
)
from app.utils.ownership import get_owned_row

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/materials")

WIDTH, HEIGHT = POSTER_SIZE


async def _load_sections(db: AsyncSession, material: Material):
    """与 deepread.py::_load_sections 保持同一套章节切分。"""
    rows = (
        await db.execute(
            select(Chapter)
            .where(Chapter.material_id == material.id)
            .order_by(Chapter.source_start.nulls_last(), Chapter.id)
        )
    ).scalars().all()
    return split_sections(material.content or "", list(rows))


def _poster_url(material_id: int, section: int) -> str:
    return f"/api/materials/{material_id}/poster?section={section}"


def _payload(material_id: int, section: int, *, cached: bool) -> dict:
    return {
        "available": True,
        "cached": cached,
        "url": _poster_url(material_id, section),
        "width": WIDTH,
        "height": HEIGHT,
    }


@router.get("/{material_id}/poster/sections")
async def list_poster_sections(
    material_id: int,
    db: AsyncSession = Depends(get_db),
    user=Depends(get_current_user),
):
    """列出可生成海报的章节（与海报路由共用同一套切分，避免前端序号错位）。"""
    material = await get_owned_row(
        db, Material, material_id, int(user.id), not_found_detail="资料不存在或无权访问"
    )
    sections = await _load_sections(db, material)
    content = material.content or ""
    return {
        "available": bool(sections),
        "sections": [
            {
                "index": i,
                "title": item.title,
                "chars": len(section_text(content, item)),
            }
            for i, item in enumerate(sections, start=1)
        ],
    }


@router.post("/{material_id}/poster")
async def create_poster(
    material_id: int,
    section: int = Query(..., description="章节序号，从 1 开始"),
    db: AsyncSession = Depends(get_db),
    user=Depends(get_current_user),
):
    material = await get_owned_row(
        db, Material, material_id, int(user.id), not_found_detail="资料不存在或无权访问"
    )

    sections = await _load_sections(db, material)
    if not sections:
        raise HTTPException(status_code=400, detail="资料正文尚未解析完成，暂时无法生成海报")
    if section < 1 or section > len(sections):
        raise HTTPException(
            status_code=400,
            detail=f"章节越界：这份资料共有 {len(sections)} 章，section 必须在 1-{len(sections)} 之间",
        )

    target = sections[section - 1]
    body = section_text(material.content or "", target)
    fingerprint = section_fingerprint(target.title, body)
    path = poster_path(material_id, section, fingerprint)
    if path.exists() and path.stat().st_size > 0:
        return _payload(material_id, section, cached=True)

    try:
        provider = await AIProviderFactory.create_provider(db=db, user_id=int(user.id))
        outline = await build_poster_outline(provider, target.title, body)
        outline["material_title"] = material.title
        footer = f"《{material.title}》 · {target.title} · 第 {section} 章"
        data = render_poster(outline, footer=footer)
        path.write_bytes(data)
    except Exception as exc:  # noqa: BLE001 - 对外只给中文提示，不吐 traceback
        logger.warning("海报生成失败 material=%s section=%s: %s", material_id, section, str(exc)[:300])
        raise HTTPException(status_code=502, detail=f"海报生成失败：{str(exc)[:160]}") from exc

    return _payload(material_id, section, cached=False)


@router.get("/{material_id}/poster")
async def get_poster(
    material_id: int,
    section: int = Query(..., description="章节序号，从 1 开始"),
    db: AsyncSession = Depends(get_db),
    user=Depends(get_current_user),
):
    material = await get_owned_row(
        db, Material, material_id, int(user.id), not_found_detail="资料不存在或无权访问"
    )
    sections = await _load_sections(db, material)
    if section < 1 or section > len(sections):
        raise HTTPException(status_code=404, detail="海报尚未生成")
    target = sections[section - 1]
    fingerprint = section_fingerprint(target.title, section_text(material.content or "", target))
    path = poster_path(material_id, section, fingerprint)
    if not path.exists() or path.stat().st_size == 0:
        raise HTTPException(status_code=404, detail="海报尚未生成")
    return FileResponse(
        path=path,
        media_type="image/png",
        filename=f"poster_{material_id}_{section}.png",
    )
