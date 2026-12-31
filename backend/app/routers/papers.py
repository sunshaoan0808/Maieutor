"""论文搜索 / 开放获取 PDF 下载并入资料库。"""
from __future__ import annotations

import asyncio
import hashlib
import re
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.database import get_db
from app.models.user import User
from app.routers.materials import (
    MAX_FILE_SIZE,
    MaterialUploadResponse,
    _ingest_saved_material,
)
from app.services import paper_search
from app.utils.error_safety import redact_sensitive_text
from app.utils.paths import ensure_data_dirs, get_uploads_dir

router = APIRouter()

MAX_PAPER_PDF_BYTES = min(MAX_FILE_SIZE, 60 * 1024 * 1024)


class PaperImportBody(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    pdf_url: str = Field(min_length=8, max_length=2000)
    sync_to_rag: bool = True


@router.get("/search")
async def search_papers(
    q: str = Query(min_length=2, max_length=200),
    limit: int = Query(default=10, ge=1, le=20),
    current_user: User = Depends(get_current_user),
):
    """按标题/摘要/关键词检索论文，返回开放获取 PDF 链接。"""
    del current_user
    try:
        items = await paper_search.search_papers(q, limit=limit)
    except paper_search.PaperSearchError as exc:
        raise HTTPException(status_code=502, detail=f"论文检索服务暂时不可用: {redact_sensitive_text(exc)}") from exc
    return {"items": items}


@router.post("/import", response_model=MaterialUploadResponse)
async def import_paper(
    body: PaperImportBody,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """下载所选论文的开放获取 PDF，并作为 PDF 资料入库（可检索、可学习）。"""
    title = re.sub(r"[\x00-\x1f\x7f]+", " ", body.title).strip()[:200] or "论文"
    try:
        pdf_bytes = await paper_search.download_paper_pdf(
            body.pdf_url, max_bytes=MAX_PAPER_PDF_BYTES
        )
    except paper_search.PaperFetchError as exc:
        raise HTTPException(status_code=502, detail=redact_sensitive_text(str(exc))) from exc

    ensure_data_dirs()
    upload_dir = get_uploads_dir()
    abs_file_path = upload_dir / f"{uuid.uuid4().hex}.pdf"
    await asyncio.to_thread(abs_file_path.write_bytes, pdf_bytes)
    file_hash = hashlib.sha256(pdf_bytes).hexdigest()
    try:
        return await _ingest_saved_material(
            db,
            current_user,
            abs_file_path=abs_file_path,
            file_extension=".pdf",
            file_hash=file_hash,
            title=title,
            sync_to_rag=body.sync_to_rag,
        )
    except Exception as exc:  # noqa: BLE001 - clean up and surface safe error
        abs_file_path.unlink(missing_ok=True)
        raise HTTPException(
            status_code=500, detail=f"论文入库失败: {redact_sensitive_text(exc)}"
        ) from exc
