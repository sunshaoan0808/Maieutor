"""资料管理路由"""
import asyncio
import codecs
import hashlib
import json
import logging
import os
import tempfile
import uuid
import zipfile
from pathlib import Path, PurePosixPath

from fastapi import APIRouter, Depends, Query, Request, UploadFile, File, Form, HTTPException
from fastapi.responses import FileResponse, Response
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Annotated, Any, List, Optional
from pydantic import BaseModel, Field, model_validator

logger = logging.getLogger(__name__)

_WEBP_SOURCE_EXTS = {".png", ".jpg", ".jpeg"}
_WEBP_MIN_BYTES = 20 * 1024

from ..database import get_db
from ..services.material_service import (
    get_material_service,
    maybe_auto_start_scanned_pdf_ocr,
)
from ..ai.rag_service import get_rag_service
from ..config import settings
from ..models.material import Material
from ..models.chat import ChatProjectMaterial, ChatProject
from ..utils.paths import ensure_data_dirs, from_repo_relative, get_uploads_dir, to_repo_relative
from ..auth import get_current_user
from ..models.user import User
from ..utils.ownership import get_owned_row
from ..services.retrieval_projection_service import RetrievalProjectionService, serialize_projection
from ..services.retrieval_router import RetrievalRouter
from ..utils.ai_errors import format_ai_provider_error
from ..utils.error_safety import redact_sensitive_text
from app.utils.utc import to_utc_iso
from app.i18n import request_locale, t


from ..utils.file_extract import TEXT_LIKE_EXTENSIONS

router = APIRouter()

# Re-export pure helpers from the dedicated module so existing imports keep working.
from ..services.material_upload_helpers import (
    IMAGE_ASSET_EXTENSIONS,
    IMAGE_ASSET_MEDIA_TYPES,
    ALLOWED_EXTENSIONS,
    ALLOWED_CONTENT_TYPES,
    MAX_FILE_SIZE,
    MAX_DOCX_UNCOMPRESSED_SIZE,
    MAX_ZIP_IMPORT_FILES,
    MAX_ZIP_IMPORT_TOTAL_BYTES,
    MAX_IMAGE_ASSET_BYTES,
    MAX_ZIP_IMAGE_ASSETS,
    INLINE_MEDIA_TYPES,
    _safe_asset_rel_path,
    _material_assets_dir,
    _save_material_asset_bytes,
    _validate_material_asset,
    _actual_image_media_type,
    _format_size_limit,
    _save_upload_with_hash,
    _keyword_score,
    _keyword_snippet,
    _decode_zip_entry_name,
    _extract_archive_entries_safely,
)
# 切片 2：自 materials.py 拆出到 app.routers.materials_assets，重新导出保持导入/patch 面不变。
from .materials_assets import (  # noqa: F401  (re-export for callers/tests)
    router as materials_assets_router,
    get_material_file,
    get_material_preview_pdf,
    upload_material_asset,
    _resolve_user_image_material_fallback,
    _materials_webp_variant,
    get_material_asset,
    get_lesson_figure,
    list_material_image_entries,
    get_material_image_crop,
)

# 切片 2：自 materials.py 拆出到 app.routers.materials_reading，重新导出保持导入/patch 面不变。
from .materials_reading import (  # noqa: F401  (re-export for callers/tests)
    router as materials_reading_router,
    ProgressUpdate,
    ProgressItem,
    BookmarkCreate,
    BookmarkItem,
    BookmarkList,
    AnnotationCreate,
    AnnotationUpdate,
    AnnotationItem,
    AnnotationList,
    _progress_payload,
    get_material_progress,
    put_material_progress,
    list_material_bookmarks,
    create_material_bookmark,
    delete_material_bookmark,
    list_material_annotations,
    create_material_annotation,
    update_material_annotation,
    delete_material_annotation,
)

# 切片 2：自 materials.py 拆出到 app.routers.materials_distillation，重新导出保持导入/patch 面不变。
from .materials_distillation import (  # noqa: F401  (re-export for callers/tests)
    router as materials_distillation_router,
    InsightCreate,
    _owned_material,
    list_material_insights,
    create_material_insight,
    delete_material_insight,
    get_material_page_crops,
    get_highlight_quote_card,
    get_material_distillation_overview,
    MaterialDistillationTriggerBody,
    trigger_material_distillation,
    cancel_material_distillation_endpoint,
    disable_material_distillation_endpoint,
    export_material_distillation_skill,
)


# Kept here because tests monkeypatch/import it directly:
# - _WEBP_MIN_BYTES (monkeypatched in test_p1_security_assets_auth.py, test_lesson_figure_webp_and_blanks.py)
# - _resolve_user_image_material_fallback (imported in test_material_upload_progress.py)
# - _validate_material_file_signature (imported in test_upload_security.py, test_upload_error_i18n.py, test_material_upload_progress.py)




class MaterialResponse(BaseModel):
    """资料响应模型"""
    id: int
    title: str
    file_path: Optional[str] = None
    file_type: Optional[str] = None
    content: Optional[str] = None
    content_revision: Optional[str] = None
    content_status: Optional[str] = None
    outline_status: Optional[str] = None
    doc_role: str = "textbook"
    doc_role_source: str = "auto"
    page_count: Optional[int] = None
    book_mindmap_source: Optional[str] = None
    created_at: str
    updated_at: str
    project_ids: Optional[List[int]] = None
    retrieval_projection: Optional[dict[str, Any]] = None
    knowledge_extraction: Optional[dict[str, Any]] = None
    extraction_report: Optional[dict[str, Any]] = None

    model_config = {"from_attributes": True}


class MaterialUploadResponse(MaterialResponse):
    """上传资料响应模型"""
    duplicate: bool = False


class MaterialSearchResponse(BaseModel):
    """资料检索响应模型"""
    material_id: int
    title: str
    score: float
    text: str
    source: str
    degraded: bool = False
    retrieval_mode: str | None = None


class MaterialExtractionReportResponse(BaseModel):
    """解析质检报告：未生成的资料返回 available=false 而不是报错。"""

    available: bool
    report: Optional[dict[str, Any]] = None
    title: str
    page_count: Optional[int] = None
    content_status: Optional[str] = None


class MaterialChapterResponse(BaseModel):
    """Stable chapter contract used by goal planning and frontend selectors."""

    id: int
    title: str
    parent_id: Optional[int] = None
    order_index: Optional[int] = None
    page_start: Optional[int] = None
    page_end: Optional[int] = None
    content_status: Optional[str] = None
    has_content: bool = False
    ai_summary: dict[str, Any] | None = None
    has_mindmap: bool = False
    mindmap_source: Optional[str] = None
    mindmap_updated_at: Optional[str] = None
    mastery_level: Optional[float] = None
    mastery_projection: Optional[dict] = None

    model_config = {"from_attributes": True}


def _build_material_response(
    material: Material,
    project_ids: Optional[List[int]] = None,
    preview: bool = False,
    retrieval_projection: Optional[dict[str, Any]] = None,
    knowledge_extraction: Optional[dict[str, Any]] = None,
) -> MaterialResponse:
    material_dict = getattr(material, "__dict__", {})
    material_id = material_dict.get("id")
    if material_id is None:
        material_id = getattr(material, "id", 0)
    title = material_dict.get("title") or ""
    file_path = material_dict.get("file_path")
    file_type = material_dict.get("file_type")
    content_text = material_dict.get("content")
    content_status = material_dict.get("content_status")
    raw_report = material_dict.get("extraction_report")
    extraction_report: Optional[dict[str, Any]] = None
    if isinstance(raw_report, str) and raw_report.strip():
        try:
            parsed = json.loads(raw_report)
            extraction_report = parsed if isinstance(parsed, dict) else None
        except ValueError:
            extraction_report = None
    elif isinstance(raw_report, dict):
        extraction_report = raw_report
    outline_status = material_dict.get("outline_status")
    doc_role = material_dict.get("doc_role")
    if doc_role is None:
        doc_role = getattr(material, "doc_role", None)
    doc_role = str(doc_role or "textbook")
    doc_role_source = material_dict.get("doc_role_source")
    if doc_role_source is None:
        doc_role_source = getattr(material, "doc_role_source", None)
    doc_role_source = str(doc_role_source or "auto")
    page_count = material_dict.get("page_count")
    book_mindmap_source = material_dict.get("book_mindmap_source")
    created_at = material_dict.get("created_at")
    updated_at = material_dict.get("updated_at")

    if preview and content_text is not None:
        content_text = content_text[:200]

    return MaterialResponse(
        id=int(material_id),
        title=str(title),
        file_path=str(file_path) if file_path is not None else None,
        file_type=str(file_type) if file_type is not None else None,
        content=content_text if content_text is None else str(content_text),
        content_revision=(None if preview or 'content' not in material_dict else
                          hashlib.sha256((content_text or '').encode('utf-8')).hexdigest()),
        content_status=str(content_status) if content_status is not None else None,
        outline_status=str(outline_status) if outline_status is not None else None,
        doc_role=doc_role,
        doc_role_source=doc_role_source,
        page_count=int(page_count) if page_count is not None else None,
        book_mindmap_source=None if preview else (str(book_mindmap_source) if book_mindmap_source is not None else None),
        created_at=to_utc_iso(created_at or material.created_at),
        updated_at=to_utc_iso(updated_at or material.updated_at),
        project_ids=project_ids or [],
        retrieval_projection=retrieval_projection,
        knowledge_extraction=knowledge_extraction,
        extraction_report=extraction_report,
    )


async def _material_extraction_summary(
    db: AsyncSession,
    *,
    user_id: int,
    material_id: int,
) -> dict[str, Any] | None:
    if not settings.KNOWLEDGE_V2_ENABLED:
        return None
    from app.services.knowledge_extraction_service import get_material_extraction_summary

    return await get_material_extraction_summary(
        db,
        user_id=int(user_id),
        material_id=int(material_id),
    )


class MaterialCreate(BaseModel):
    """创建资料请求模型"""
    title: str = Field(..., min_length=1, max_length=200)
    content: Optional[str] = None
    file_type: Optional[str] = None
    # 端侧（如瘦壳从 PDF 抽好文本再上传）可直接声明页数，避免二次解析原件
    page_count: Optional[int] = Field(default=None, ge=1, le=100000)


class MaterialUpdate(BaseModel):
    """Partial canonical-material updates trigger a versioned projection refresh."""

    title: Optional[str] = Field(default=None, min_length=1, max_length=200)
    content: Optional[str] = None
    expected_content_revision: str | None = Field(None, pattern=r'^[0-9a-f]{64}$')
    expected_title: Optional[str] = Field(default=None, min_length=1, max_length=200)

    @model_validator(mode="after")
    def require_change(self):
        if self.title is None and self.content is None:
            raise ValueError("至少提供资料标题或资料内容。")
        return self


class QuestionRequest(BaseModel):
    """提问请求模型"""
    question: str






def _validate_material_file_signature(
    file_path: Path, extension: str, *, locale: str = "zh-CN",
) -> None:
    """Reject disguised files and DOCX archive bombs before extracting text."""
    try:
        if extension == ".pdf":
            with file_path.open("rb") as source:
                signature = source.read(5)
            if not signature.startswith(b"%PDF-"):
                raise HTTPException(status_code=400, detail="PDF 文件内容无效")
        elif extension == ".docx":
            with zipfile.ZipFile(file_path) as archive:
                infos = archive.infolist()
                total_uncompressed = sum(max(0, int(info.file_size)) for info in infos)
                names = {info.filename for info in infos}
                if (
                    len(infos) > 2_000
                    or total_uncompressed > MAX_DOCX_UNCOMPRESSED_SIZE
                    or "[Content_Types].xml" not in names
                    or "word/document.xml" not in names
                ):
                    raise HTTPException(status_code=400, detail="DOCX 文件结构或解压后大小不符合限制")
        elif extension == ".pptx":
            with zipfile.ZipFile(file_path) as archive:
                infos = archive.infolist()
                total_uncompressed = sum(max(0, int(info.file_size)) for info in infos)
                names = {info.filename for info in infos}
                if (
                    len(infos) > 3_000
                    or total_uncompressed > MAX_DOCX_UNCOMPRESSED_SIZE
                    or "[Content_Types].xml" not in names
                    or "ppt/presentation.xml" not in names
                ):
                    raise HTTPException(status_code=400, detail="PPTX 文件结构或解压后大小不符合限制")
        elif extension == ".epub":
            with zipfile.ZipFile(file_path) as archive:
                infos = archive.infolist()
                total_uncompressed = sum(max(0, int(info.file_size)) for info in infos)
                names = {info.filename for info in infos}
                if (
                    len(infos) > 4_000
                    or total_uncompressed > MAX_DOCX_UNCOMPRESSED_SIZE
                    or "META-INF/container.xml" not in names
                ):
                    raise HTTPException(status_code=400, detail="EPUB 文件结构或解压后大小不符合限制")
        elif extension in IMAGE_ASSET_EXTENSIONS:
            file_size = file_path.stat().st_size
            if file_size <= 0 or file_size > MAX_IMAGE_ASSET_BYTES:
                raise HTTPException(
                    status_code=400,
                    detail=t(
                        "图片为空或超过 {limit} 限制", locale,
                        limit=_format_size_limit(MAX_IMAGE_ASSET_BYTES),
                    ),
                )
            _validate_material_asset(file_path.read_bytes(), extension)
        elif extension in TEXT_LIKE_EXTENSIONS:
            with file_path.open("rb") as source:
                prefix = source.read(4)
                encoding = (
                    "utf-32" if prefix.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff"))
                    else "utf-16" if prefix.startswith((b"\xff\xfe", b"\xfe\xff"))
                    else None
                )
                decoder = codecs.getincrementaldecoder(encoding)() if encoding else None
                source.seek(0)
                # Validate the entire stream, retaining partial code points at chunk
                # boundaries (including UTF-16 surrogate pairs), and reject decoded NULs.
                try:
                    while True:
                        chunk = source.read(8192)
                        text = decoder.decode(chunk, final=not chunk) if decoder else chunk
                        if ("\x00" if decoder else b"\x00") in text:
                            raise ValueError("NUL in text")
                        if not chunk:
                            break
                except (UnicodeDecodeError, ValueError) as exc:
                    raise HTTPException(status_code=400, detail="文本资料包含不支持的二进制内容") from exc
    except HTTPException:
        raise
    except (OSError, zipfile.BadZipFile, zipfile.LargeZipFile) as exc:
        raise HTTPException(status_code=400, detail="文件内容与声明格式不匹配") from exc






async def _keyword_search_materials(
    db: AsyncSession,
    user_id: int,
    material_ids: List[int],
    query: str,
    limit: int,
) -> List[MaterialSearchResponse]:
    if not material_ids:
        return []
    like = f"%{query}%"
    from sqlalchemy import select as sa_select
    result = await db.execute(
        sa_select(Material)
        .where(Material.user_id == user_id, Material.id.in_(material_ids))
        .where(or_(Material.title.ilike(like), Material.content.ilike(like)))
        .order_by(Material.updated_at.desc(), Material.id.desc())
        .limit(limit)
    )
    return [
        MaterialSearchResponse(
            material_id=int(material.id),
            title=str(material.title or ""),
            score=_keyword_score(material, query),
            text=_keyword_snippet(material, query),
        )
        for material in result.scalars().all()
    ]


class MaterialArchiveSkippedItem(BaseModel):
    filename: str
    reason: str


class MaterialArchiveUploadResponse(BaseModel):
    uploaded: List[MaterialUploadResponse] = Field(default_factory=list)
    skipped: List[MaterialArchiveSkippedItem] = Field(default_factory=list)
    failed: List[MaterialArchiveSkippedItem] = Field(default_factory=list)
    total_entries: int = 0






async def _ingest_saved_material(
    db: AsyncSession,
    current_user: User,
    *,
    abs_file_path: Path,
    file_extension: str,
    file_hash: str,
    title: str,
    sync_to_rag: bool,
) -> MaterialUploadResponse:
    # Capture plain scalar user ID up front so any inner commit/rollback on `db`
    # can never expire `current_user` and trigger an async MissingGreenlet load.
    uid = int(getattr(current_user, "id", 0) or 0)
    repo_rel_path = to_repo_relative(abs_file_path)
    from sqlalchemy import select as sa_select
    existing_result = await db.execute(
        sa_select(Material).where(
            Material.user_id == uid,
            Material.file_hash == file_hash,
        )
    )
    existing = existing_result.scalar_one_or_none()
    if existing:
        abs_file_path.unlink(missing_ok=True)
        existing_id = int(existing.id)
        assoc_result = await db.execute(
            sa_select(ChatProjectMaterial.project_id)
            .join(ChatProject, ChatProjectMaterial.project_id == ChatProject.id)
            .where(ChatProject.user_id == uid)
            .where(ChatProjectMaterial.material_id == existing_id)
        )
        project_ids = [row[0] for row in assoc_result.all()]
        await maybe_auto_start_scanned_pdf_ocr(db, existing, user_id=uid)
        await db.refresh(existing)
        projection = await RetrievalProjectionService(db).get_projection(uid, existing_id)
        response = _build_material_response(
            existing,
            project_ids=project_ids,
            retrieval_projection=serialize_projection(projection),
            knowledge_extraction=await _material_extraction_summary(
                db,
                user_id=uid,
                material_id=existing_id,
            ),
        )
        return MaterialUploadResponse(**response.model_dump(), duplicate=True)

    material_service = get_material_service(db)
    try:
        material = await material_service.create_material(
            title=title,
            file_path=repo_rel_path,
            file_type=file_extension.lstrip('.'),
            content=None,
            file_hash=file_hash,
            sync_to_rag=sync_to_rag,
            user_id=uid,
        )
        mat_id = int(material.id)
        await maybe_auto_start_scanned_pdf_ocr(db, material, user_id=uid)
        await db.refresh(material)
        projection = await material_service.projections.get_projection(uid, mat_id)
        project_ids = await material_service.projections.project_ids(mat_id, uid)
        response = _build_material_response(
            material,
            project_ids=project_ids,
            retrieval_projection=serialize_projection(projection),
            knowledge_extraction=await _material_extraction_summary(
                db,
                user_id=uid,
                material_id=mat_id,
            ),
        )
        return MaterialUploadResponse(**response.model_dump(), duplicate=False)
    except Exception as e:
        logger.exception("创建资料失败 (title=%s)", title)
        abs_file_path.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail=f"创建资料失败: {redact_sensitive_text(e)}")


class MaterialUrlImportBody(BaseModel):
    url: str = Field(min_length=8, max_length=2000)
    title: Optional[str] = Field(default=None, max_length=200)
    folder_path: Optional[str] = Field(default=None, max_length=120)
    sync_to_rag: bool = True


@router.post("/import-url", response_model=MaterialUploadResponse)
async def import_material_from_url(
    body: MaterialUrlImportBody,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """安全抓取公网网页文章并离线本地化全部配图后剪藏为 Markdown 学习资料（防 SSRF、禁内网）。"""
    from ..services.web_material_importer import import_url_as_material

    try:
        result = await import_url_as_material(
            db,
            current_user,
            url=body.url,
            title=body.title,
            folder_path=body.folder_path,
            sync_to_rag=body.sync_to_rag,
        )
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"抓取网页失败: {redact_sensitive_text(exc)}") from exc

    return result["response"]


@router.post("/upload-archive", response_model=MaterialArchiveUploadResponse)
async def upload_material_archive(
    request: Request,
    file: UploadFile = File(...),
    sync_to_rag: bool = Form(True),
    base_folder: str = Form(""),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """安全解压 ZIP 压缩包并批量导入其中的学习资料（PDF/DOCX/MD/TXT）。"""
    ensure_data_dirs()
    upload_dir = get_uploads_dir()
    original_name = Path(file.filename or "").name
    if Path(original_name).suffix.lower() != ".zip":
        raise HTTPException(status_code=400, detail="仅支持上传 .zip 压缩包")

    archive_fd, archive_name = tempfile.mkstemp(prefix="mx_zip_", suffix=".zip")
    os.close(archive_fd)
    tmp_archive = Path(archive_name)
    try:
        await asyncio.to_thread(_save_upload_with_hash, file, tmp_archive, MAX_FILE_SIZE)
        extracted, skipped, total_entries, archive_assets = await asyncio.to_thread(
            _extract_archive_entries_safely, tmp_archive, upload_dir
        )
    finally:
        tmp_archive.unlink(missing_ok=True)

    prefix = " / ".join(p.strip() for p in base_folder.split("/") if p.strip() not in ("", ".", ".."))
    def prefixed_title(title: str) -> str:
        return (f"{prefix} / {title}" if prefix else title)[:200]

    uploaded: list[MaterialUploadResponse] = []
    failed: list[MaterialArchiveSkippedItem] = []
    md_entries: list[tuple[int, list[str], str]] = []
    cancelled = False
    for idx, item in enumerate(extracted):
        if await request.is_disconnected():
            cancelled = True
            for remaining in extracted[idx:]:
                remaining["abs_path"].unlink(missing_ok=True)
            break
        try:
            res = await _ingest_saved_material(
                db,
                current_user,
                abs_file_path=item["abs_path"],
                file_extension=item["ext"],
                file_hash=item["file_hash"],
                title=prefixed_title(item["title"]),
                sync_to_rag=sync_to_rag,
            )
            uploaded.append(res)
            if item["ext"] in (".md", ".markdown", ".html", ".htm"):
                md_entries.append((int(res.id), item.get("parts") or [], res.content or ""))
        except HTTPException as exc:
            item["abs_path"].unlink(missing_ok=True)
            failed.append(MaterialArchiveSkippedItem(filename=item["filename"], reason=str(exc.detail)))
        except Exception as exc:
            item["abs_path"].unlink(missing_ok=True)
            failed.append(MaterialArchiveSkippedItem(filename=item["filename"], reason=redact_sensitive_text(exc)))

    unmatched_assets = list(archive_assets)
    if not cancelled and archive_assets and md_entries:
        def _write_archive_assets():
            from urllib.parse import quote, unquote
            unmatched = []
            for asset in archive_assets:
                a_parts = asset["parts"]
                name = a_parts[-1]
                matches = [entry for entry in md_entries if
                           name in unquote(entry[2]) or quote(name) in entry[2]]
                nearby = [entry for entry in md_entries
                          if a_parts[:len(entry[1][:-1])] == entry[1][:-1]]
                if not matches:
                    if len(md_entries) == 1 and nearby:
                        matches = nearby
                    elif len(nearby) <= 5:
                        matches = nearby
                if not matches:
                    unmatched.append(asset)
                for mat_id, md_parts, _ in matches:
                    md_dir = md_parts[:-1]
                    raw_candidates = ["/".join(a_parts)]
                    if md_dir and len(a_parts) > len(md_dir) and a_parts[:len(md_dir)] == md_dir:
                        raw_candidates.append("/".join(a_parts[len(md_dir):]))
                    elif len(a_parts) > 1:
                        raw_candidates.append("/".join(a_parts[1:]))
                    for cand in set(raw_candidates):
                        safe_rel = _safe_asset_rel_path(cand)
                        if safe_rel is not None:
                            _save_material_asset_bytes(mat_id, safe_rel, asset["bytes"])
            return unmatched
        unmatched_assets = await asyncio.to_thread(_write_archive_assets)
    if not cancelled:
        for asset in unmatched_assets:
            if await request.is_disconnected():
                break
            parts = asset["parts"]
            ext = PurePosixPath(parts[-1]).suffix.lower()
            raw_bytes = asset["bytes"]
            try:
                await asyncio.to_thread(_validate_material_asset, raw_bytes, ext)
            except HTTPException as exc:
                skipped.append(MaterialArchiveSkippedItem(filename="/".join(parts), reason=str(exc.detail)))
                continue
            dest_path = upload_dir / f"{uuid.uuid4().hex}{ext}"
            await asyncio.to_thread(dest_path.write_bytes, raw_bytes)
            display_title = " / ".join(parts) if len(parts) > 1 else parts[-1]
            if len(display_title) > 200:
                display_title = " / ".join(parts[-2:]) if len(parts) > 1 else parts[-1]
            try:
                res = await _ingest_saved_material(
                    db,
                    current_user,
                    abs_file_path=dest_path,
                    file_extension=ext,
                    file_hash=hashlib.sha256(raw_bytes).hexdigest(),
                    title=prefixed_title(display_title),
                    sync_to_rag=False,
                )
                uploaded.append(res)
            except Exception as exc:
                dest_path.unlink(missing_ok=True)
                failed.append(MaterialArchiveSkippedItem(filename="/".join(parts), reason=redact_sensitive_text(exc)))

    return MaterialArchiveUploadResponse(
        uploaded=uploaded,
        skipped=skipped,
        failed=failed,
        total_entries=total_entries,
    )


@router.post("/upload", response_model=MaterialUploadResponse)
async def upload_material(
    request: Request,
    title: str = Form(...),
    file: UploadFile = File(...),
    sync_to_rag: bool = Form(True),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    上传学习资料文件

    - **title**: 资料标题
    - **file**: 上传的文件
    - **sync_to_rag**: 是否同步到 RAG 知识库
    """
    # 确保上传目录存在（项目根目录的 data/uploads）
    ensure_data_dirs()
    upload_dir = get_uploads_dir()

    # 校验扩展名白名单；只使用后端生成文件名，不信任用户原始文件名。
    original_name = Path(file.filename or "").name
    file_extension = Path(original_name).suffix.lower()
    if not file_extension or file_extension not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail="不支持的文件类型，请检查允许上传的格式",
        )
    content_type = (file.content_type or "").split(";", 1)[0].strip().lower()
    allowed_types = ALLOWED_CONTENT_TYPES.get(file_extension, set())
    if content_type and content_type not in allowed_types:
        if not (file_extension in TEXT_LIKE_EXTENSIONS and content_type.startswith("text/")):
            raise HTTPException(status_code=400, detail="上传内容类型与文件扩展名不匹配")

    # 生成唯一文件名
    unique_filename = f"{uuid.uuid4().hex}{file_extension}"
    abs_file_path = upload_dir / unique_filename

    # 保存文件并计算 hash（边写入边限制大小，避免超大文件先完整落盘）。
    # 大文件的同步读写与哈希放到线程里，避免阻塞事件循环上的其他请求和 SSE 流。
    try:
        file_hash, _actual_size = await asyncio.to_thread(
            _save_upload_with_hash, file, abs_file_path, MAX_FILE_SIZE
        )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"文件保存失败: {redact_sensitive_text(e)}")

    try:
        await asyncio.to_thread(
            _validate_material_file_signature, abs_file_path, file_extension,
            locale=request_locale(request),
        )
    except HTTPException:
        abs_file_path.unlink(missing_ok=True)
        raise

    if await request.is_disconnected():
        abs_file_path.unlink(missing_ok=True)
        raise HTTPException(status_code=499, detail=t("客户端已取消上传", request_locale(request)))

    return await _ingest_saved_material(
        db,
        current_user,
        abs_file_path=abs_file_path,
        file_extension=file_extension,
        file_hash=file_hash,
        title=title,
        sync_to_rag=sync_to_rag,
    )


@router.post("/create", response_model=MaterialResponse)
async def create_material(
    material_data: MaterialCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    创建文本资料（不上传文件）

    - **title**: 资料标题
    - **content**: 资料内容
    """
    material_service = get_material_service(db)
    uid = int(getattr(current_user, "id", 0) or 0)
    raw_type = (material_data.file_type or "md").strip().lower().lstrip(".")
    normalized_type = raw_type if raw_type.isalnum() and len(raw_type) <= 16 else "md"
    try:
        material = await material_service.create_material(
            title=material_data.title,
            file_type=normalized_type,
            content=material_data.content,
            sync_to_rag=True,
            user_id=uid,
            page_count_hint=material_data.page_count,
        )
        mat_id = int(material.id)
        projection = await material_service.projections.get_projection(uid, mat_id)
        project_ids = await material_service.projections.project_ids(mat_id, uid)
        return _build_material_response(
            material,
            project_ids=project_ids,
            retrieval_projection=serialize_projection(projection),
            knowledge_extraction=await _material_extraction_summary(
                db,
                user_id=uid,
                material_id=mat_id,
            ),
        )
    except Exception as e:
        logger.exception("创建文本资料失败 (title=%s)", material_data.title)
        raise HTTPException(status_code=500, detail=f"创建资料失败: {redact_sensitive_text(e)}")


class MaterialAutoFileRequest(BaseModel):
    material_ids: List[int] = Field(default_factory=list, max_length=30)
    force: bool = False


class MaterialAutoFileUndoRequest(BaseModel):
    material_id: Optional[int] = Field(default=None, ge=1)


@router.post("/auto-file")
async def auto_file_materials_route(
    body: MaterialAutoFileRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Automatically file eligible newly imported root/unclassified materials with atomic undo."""
    from app.services.material_auto_filing_service import auto_file_materials
    result = await auto_file_materials(
        db,
        int(current_user.id),
        body.material_ids,
        force=body.force,
        release_db_during_llm=True,
    )
    await db.commit()
    return result


@router.post("/auto-file/{batch_id}/undo")
async def undo_auto_file_materials_route(
    batch_id: str,
    body: MaterialAutoFileUndoRequest | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Losslessly undo an entire auto-filing batch or a single item and lock its folder as manual."""
    from app.services.material_auto_filing_service import undo_filing_batch
    result = await undo_filing_batch(
        db,
        int(current_user.id),
        batch_id,
        material_id=body.material_id if body else None,
    )
    await db.commit()
    return result


@router.get("/", response_model=List[MaterialResponse])
async def list_materials(
    skip: Annotated[int, Query(ge=0, le=100000)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 100,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    获取资料列表

    - **skip**: 跳过数量
    - **limit**: 限制数量（最大100）
    """
    from sqlalchemy import select as sa_select
    from sqlalchemy.orm import defer
    result = await db.execute(
        sa_select(Material)
        .options(defer(Material.content))
        .where(Material.user_id == current_user.id)
        .offset(skip)
        .limit(min(limit, 100))
        .order_by(Material.created_at.desc())
    )
    materials = result.scalars().all()

    project_ids_map = {}
    material_ids = [m.id for m in materials]
    projection_map = await RetrievalProjectionService(db).projection_map(
        int(current_user.id), material_ids
    )
    extraction_map: dict[int, dict[str, Any]] = {}
    if settings.KNOWLEDGE_V2_ENABLED:
        from app.services.knowledge_extraction_service import extraction_summary_map

        extraction_map = await extraction_summary_map(
            db,
            user_id=int(current_user.id),
            source_type="material",
            source_record_ids=material_ids,
        )
    if material_ids:
        assoc_result = await db.execute(
            sa_select(ChatProjectMaterial.material_id, ChatProjectMaterial.project_id)
            .join(ChatProject, ChatProjectMaterial.project_id == ChatProject.id)
            .where(ChatProject.user_id == current_user.id)
            .where(ChatProjectMaterial.material_id.in_(material_ids))
        )
        for material_id, project_id in assoc_result.all():
            project_ids_map.setdefault(material_id, set()).add(project_id)

    return [
        _build_material_response(
            m,
            project_ids=sorted(project_ids_map.get(m.id, set())),
            preview=True,
            retrieval_projection=projection_map.get(int(m.id)),
            knowledge_extraction=extraction_map.get(int(m.id)),
        )
        for m in materials
    ]


@router.get("/search", response_model=List[MaterialSearchResponse])
async def search_materials(
    query: str,
    project_id: Optional[int] = None,
    top_k: Annotated[int, Query(ge=1, le=50)] = 8,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """在资料库中检索，区分正常片段和降级的资料预览。"""
    q = (query or "").strip()
    if not q:
        raise HTTPException(status_code=400, detail="检索内容不能为空")
    material_ids: List[int] = []
    from sqlalchemy import select as sa_select

    if project_id is not None:
        proj_result = await db.execute(
            sa_select(ChatProject).where(ChatProject.id == project_id, ChatProject.user_id == current_user.id)
        )
        if not proj_result.scalar_one_or_none():
            raise HTTPException(status_code=404, detail="项目不存在")
        assoc_result = await db.execute(
            sa_select(ChatProjectMaterial.material_id)
            .join(ChatProject, ChatProjectMaterial.project_id == ChatProject.id)
            .where(ChatProject.user_id == current_user.id)
            .where(ChatProjectMaterial.project_id == project_id)
        )
        material_ids = [row[0] for row in assoc_result.all()]
    else:
        result = await db.execute(
            sa_select(Material.id).where(Material.user_id == current_user.id)
        )
        material_ids = [row[0] for row in result.all()]

    if not material_ids:
        return []

    top_k_value = max(1, min(top_k, 20))
    hits = await RetrievalRouter(db).search(
        q,
        user_id=int(current_user.id),
        source_types=("material",),
        material_ids=material_ids,
        project_id=project_id,
        top_k=top_k_value,
    )
    allowed = set(material_ids)
    from app.services.pdf_ocr_service import filtered_ocr_bodies
    ocr_ids = {int(hit.source_id) for hit in hits if hit.source_type == "material"
               and hit.source_id in allowed}
    candidates = (await db.scalars(sa_select(Material).where(
        Material.user_id == int(current_user.id), Material.id.in_(ocr_ids),
        Material.content.like("[P.%"),
    ))).all() if ocr_ids else []
    sanitized = {}
    for source in candidates:
        body = source.content or ""
        clean = await filtered_ocr_bodies(db, source, {int(source.id): body})
        if int(source.id) in clean and clean[int(source.id)] != body:
            sanitized[int(source.id)] = clean[int(source.id)]
    return [
        MaterialSearchResponse(
            material_id=int(hit.source_id),
            title=str(hit.title),
            score=float(hit.score),
            text=str(hit.excerpt),
            source=hit.metadata.get("source") or hit.key,
            degraded=bool(hit.metadata.get("degraded")),
            retrieval_mode=hit.metadata.get("retrieval_mode") or hit.metadata.get("backend"),
        )
        for hit in hits if hit.source_type == "material" and hit.source_id in allowed and hit.excerpt.strip()
        and (int(hit.source_id) not in sanitized or hit.excerpt in sanitized[int(hit.source_id)])
    ]


class LegacyDistillationUpgradeBody(BaseModel):
    material_id: Optional[int] = None


@router.get("/distillation/upgrade-status")
async def get_legacy_distillation_upgrade_status_endpoint(
    material_id: Optional[int] = Query(default=None, ge=1),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Detect legacy (pre-v2) distillations and transparently estimate re-distillation token usage."""
    from app.services.material_distillation_service import get_legacy_distillation_upgrade_status

    if material_id is not None:
        await get_owned_row(db, Material, int(material_id), int(current_user.id), not_found_detail="资料不存在")
    return await get_legacy_distillation_upgrade_status(
        db,
        int(current_user.id),
        material_id=int(material_id) if material_id is not None else None,
    )


@router.post("/distillation/upgrade-legacy")
async def queue_legacy_distillation_upgrades_endpoint(
    body: Optional[LegacyDistillationUpgradeBody] = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """One-click re-distillation of all legacy (pre-v2) items or a single material's legacy items."""
    from app.services.coach_idle_digest_worker import trigger_idle_digest_wakeup
    from app.services.material_distillation_service import queue_legacy_distillation_upgrades

    target_mid = body.material_id if body is not None else None
    if target_mid is not None:
        await get_owned_row(db, Material, int(target_mid), int(current_user.id), not_found_detail="资料不存在")
    result = await queue_legacy_distillation_upgrades(
        db,
        int(current_user.id),
        material_id=int(target_mid) if target_mid is not None else None,
    )
    await db.commit()
    if int(result.get("queued_jobs") or 0) > 0:
        trigger_idle_digest_wakeup("distillation_v2_upgrade")
    return result


@router.get("/{material_id}/first-lesson")
async def material_first_lesson(
    material_id: int,
    chapter_id: int | None = Query(default=None, ge=1),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    from app.services.chapter_prep_service import resolve_first_lesson_entry

    try:
        entry = await resolve_first_lesson_entry(db, material_id, user_id=current_user.id,
                                                 requested_chapter_id=chapter_id)
        if entry.get('action'):
            from app.services.textbook_exercises import reading_source
            items, _ = await reading_source(db, current_user.id, material_id, entry.get('chapter_id'))
            if items:
                entry['exercise'] = {'question': items[0].prompt, 'line': items[0].line}
        return entry
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="资料或章节不存在") from exc


@router.post("/{material_id}/first-lesson/start")
async def start_material_lesson(
    material_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    from app.services.material_workspace_service import prepare_text_lesson

    await prepare_text_lesson(db, int(current_user.id), material_id)
    return await material_first_lesson(material_id, chapter_id=None, db=db, current_user=current_user)


@router.get("/{material_id}/chapters", response_model=List[MaterialChapterResponse])
async def list_material_chapters(
    material_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """List chapters owned through the canonical material boundary."""
    material = await get_owned_row(
        db,
        Material,
        material_id,
        int(current_user.id),
        not_found_detail="资料不存在",
    )
    from sqlalchemy import select as sa_select
    from app.models.material import Chapter
    from app.models.progress import MaterialProfile
    from app.services.chapter_source import (
        is_legacy_summary, matching_summary, profile_chapters, source_slice, summary_items,
    )

    result = await db.execute(
        sa_select(Chapter)
        .where(Chapter.material_id == material_id)
        .order_by(Chapter.order_index.asc(), Chapter.id.asc())
    )
    chapters = list(result.scalars().all())
    raw = await db.scalar(sa_select(MaterialProfile.structure_json).where(MaterialProfile.material_id == material_id))
    summaries = profile_chapters(raw, material)
    from app.services.pdf_ocr_service import filtered_ocr_bodies, ocr_projection_status
    cleaned = await filtered_ocr_bodies(db, material, {ch.id: ch.content or "" for ch in chapters})

    def chapter_fields(ch):
        item = summaries.get(ch.title, {})
        legacy = is_legacy_summary(ch, material, item)
        body = source_slice(material, ch) if legacy else cleaned.get(ch.id, ch.content or "")
        status = ch.content_status or "ready"
        if ch.id in cleaned:
            status = ocr_projection_status(
                body, page_start=ch.page_start or 1, page_end=ch.page_end or ch.page_start,
            )
        elif legacy and not body:
            status = "pending"
        summary = None
        if legacy or matching_summary(item, material, ch):
            points = summary_items(item.get("key_points"), 200)
            forms = summary_items(item.get("question_types"), 100)
            if points or forms:
                summary = {"source": "ai_unverified", "key_points": points, "question_types": forms}
        return {"has_content": bool(body.strip()), "ai_summary": summary, "content_status": status}

    from app.services.chapter_mastery_service import get_chapter_masteries
    projections = await get_chapter_masteries(
        db, int(current_user.id), [chapter.id for chapter in chapters], include_concepts=True)
    # Do not mutate ORM legacy columns while serializing a pure read endpoint.
    return [{
        "id": chapter.id,
        "title": chapter.title,
        "parent_id": chapter.parent_id,
        "order_index": chapter.order_index,
        "page_start": chapter.page_start,
        "page_end": chapter.page_end,
        **chapter_fields(chapter),
        "has_mindmap": bool(chapter.mindmap_source and chapter.mindmap_source.strip()),
        "mindmap_source": chapter.mindmap_source,
        "mindmap_updated_at": to_utc_iso(chapter.mindmap_updated_at) if chapter.mindmap_updated_at else None,
        "mastery_level": projections[chapter.id]["estimate"],
        "mastery_projection": projections[chapter.id],
    } for chapter in chapters]


class WorkspacePrepareBody(BaseModel):
    user_intent: Optional[str] = Field(default=None, max_length=400)
    force_refresh: bool = False


class ChapterMindmapUpdateBody(BaseModel):
    mindmap_source: str = Field(min_length=3, max_length=60_000)


class MindmapExportNoteBody(BaseModel):
    scope: str = Field(default="merged", pattern="^(chapter|merged)$")
    chapter_id: Optional[int] = None
    title: Optional[str] = Field(default=None, max_length=200)


@router.get("/{material_id}/workspace")
async def get_material_workspace_endpoint(
    material_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """获取资料学习总览（全书静态大纲导图 + 合并导图 + AI 动态推荐路线 + 章节列表）。"""
    from app.services.material_workspace_service import get_material_workspace

    return await get_material_workspace(db, int(current_user.id), int(material_id))


@router.post("/{material_id}/workspace/prepare")
async def prepare_material_workspace_endpoint(
    material_id: int,
    body: WorkspacePrepareBody = WorkspacePrepareBody(),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """一键自动规划资料学习工作台（全书导图 + AI 动态路线，免审批草案直接生效）。"""
    from app.services.material_workspace_service import auto_prepare_material_workspace

    return await auto_prepare_material_workspace(
        db,
        int(current_user.id),
        int(material_id),
        user_intent=body.user_intent,
        force_refresh=bool(body.force_refresh),
    )


@router.post("/{material_id}/chapters/{chapter_id}/extract")
async def extract_chapter_content_endpoint(
    material_id: int,
    chapter_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """按需懒提取单章正文（PDF 仅提取本章页码；超长章节自动拆子小节）。"""
    await get_owned_row(db, Material, material_id, int(current_user.id), not_found_detail="资料不存在")
    material_service = get_material_service(db)
    try:
        return await material_service.ensure_chapter_content(
            int(material_id), int(chapter_id), user_id=int(current_user.id)
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=redact_sensitive_text(exc))
    except TimeoutError:
        raise HTTPException(status_code=504, detail="章节正文提取超时，请稍后重试")
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=redact_sensitive_text(exc))


@router.put("/{material_id}/chapters/{chapter_id}/mindmap")
async def update_chapter_mindmap_endpoint(
    material_id: int,
    chapter_id: int,
    body: ChapterMindmapUpdateBody,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """保存/更新单章细粒度思维导图，并返回实时程序化合并后的全书总导图。"""
    from sqlalchemy import select as sa_select
    from app.models.material import Chapter
    from app.services.chapter_mindmap_service import merge_material_mindmaps, normalize_mindmap_source
    from app.utils.utc import utc_now_db

    material = await get_owned_row(db, Material, material_id, int(current_user.id), not_found_detail="资料不存在")
    chapter = await db.scalar(
        sa_select(Chapter).where(Chapter.id == int(chapter_id), Chapter.material_id == int(material_id))
    )
    if chapter is None:
        raise HTTPException(status_code=404, detail="章节不存在")

    normalized = normalize_mindmap_source(body.mindmap_source, fallback_root=chapter.title)
    chapter.mindmap_source = normalized
    chapter.mindmap_updated_at = utc_now_db()
    await db.commit()
    await db.refresh(chapter)

    all_chapters = list(
        (
            await db.scalars(
                sa_select(Chapter)
                .where(Chapter.material_id == int(material_id))
                .order_by(Chapter.order_index.asc(), Chapter.id.asc())
            )
        ).all()
    )
    merged = merge_material_mindmaps(material.title, all_chapters)
    return {
        "material_id": int(material_id),
        "chapter_id": int(chapter.id),
        "title": chapter.title,
        "mindmap_source": chapter.mindmap_source,
        "mindmap_updated_at": to_utc_iso(chapter.mindmap_updated_at) if chapter.mindmap_updated_at else None,
        **merged,
    }


@router.get("/{material_id}/mindmap/merged")
async def get_merged_material_mindmap_endpoint(
    material_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """零 LLM 程序化拼接全书各章细粒度思维导图。"""
    from sqlalchemy import select as sa_select
    from app.models.material import Chapter
    from app.services.chapter_mindmap_service import merge_material_mindmaps

    material = await get_owned_row(db, Material, material_id, int(current_user.id), not_found_detail="资料不存在")
    all_chapters = list(
        (
            await db.scalars(
                sa_select(Chapter)
                .where(Chapter.material_id == int(material_id))
                .order_by(Chapter.order_index.asc(), Chapter.id.asc())
            )
        ).all()
    )
    merged = merge_material_mindmaps(material.title, all_chapters)
    return {
        "material_id": int(material_id),
        "title": material.title,
        **merged,
    }


@router.post("/{material_id}/mindmap/export-note")
async def export_material_mindmap_to_note_endpoint(
    material_id: int,
    body: MindmapExportNoteBody = MindmapExportNoteBody(),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """一键将单章导图或合并后的全书总导图导出为可继续编辑的独立笔记。"""
    import json
    from sqlalchemy import select as sa_select
    from app.models.material import Chapter
    from app.models.note import Note
    from app.services.chapter_mindmap_service import (
        build_book_outline_mindmap,
        merge_material_mindmaps,
    )

    material = await get_owned_row(db, Material, material_id, int(current_user.id), not_found_detail="资料不存在")
    all_chapters = list(
        (
            await db.scalars(
                sa_select(Chapter)
                .where(Chapter.material_id == int(material_id))
                .order_by(Chapter.order_index.asc(), Chapter.id.asc())
            )
        ).all()
    )

    target_chapter: Chapter | None = None
    if body.scope == "chapter":
        if not body.chapter_id:
            raise HTTPException(status_code=400, detail="导出单章导图需要提供 chapter_id")
        target_chapter = next((ch for ch in all_chapters if int(ch.id) == int(body.chapter_id)), None)
        if target_chapter is None:
            raise HTTPException(status_code=404, detail="章节不存在")
        source = (target_chapter.mindmap_source or "").strip()
        if not source:
            source = build_book_outline_mindmap(target_chapter.title, [c for c in all_chapters if c.parent_id == target_chapter.id])
        note_title = (body.title or f"思维导图：{material.title} · {target_chapter.title}").strip()[:200]
        tags = ["思维导图", "章节导图"]
    else:
        merged = merge_material_mindmaps(material.title, all_chapters)
        source = merged["merged_mindmap_source"]
        note_title = (body.title or f"全书总导图：{material.title}").strip()[:200]
        tags = ["思维导图", "全书导图"]

    note_content = f"```mindmap\n{source}\n```\n"
    note = Note(
        user_id=int(current_user.id),
        title=note_title,
        content=note_content,
        note_type="summary",
        tags=json.dumps(tags, ensure_ascii=False),
        material_id=int(material.id),
        chapter_id=int(target_chapter.id) if target_chapter else None,
    )
    db.add(note)
    await db.commit()
    await db.refresh(note)
    return {
        "note_id": int(note.id),
        "title": note.title,
        "material_id": int(material.id),
        "chapter_id": note.chapter_id,
        "scope": body.scope,
    }


# ---------------------------------------------------------------------------
# 切片 2：该段端点已搬到 app.routers.materials_assets；这里挂载其 router 保持路由注册顺序。
# ---------------------------------------------------------------------------
router.include_router(materials_assets_router)



@router.get("/{material_id}", response_model=MaterialResponse)
async def get_material(
    material_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    获取资料详情

    - **material_id**: 资料ID
    """
    from sqlalchemy import select as sa_select
    material = await get_owned_row(
        db,
        Material,
        material_id,
        int(current_user.id),
        not_found_detail="资料不存在",
    )

    proj_result = await db.execute(
        sa_select(ChatProjectMaterial.project_id)
        .join(ChatProject, ChatProjectMaterial.project_id == ChatProject.id)
        .where(
            ChatProjectMaterial.material_id == material_id,
            ChatProject.user_id == current_user.id,
        )
    )
    project_ids = [row[0] for row in proj_result.all()]

    projection = await RetrievalProjectionService(db).get_projection(int(current_user.id), material_id)
    response = _build_material_response(
        material,
        project_ids=project_ids,
        retrieval_projection=serialize_projection(projection),
        knowledge_extraction=await _material_extraction_summary(
            db,
            user_id=int(current_user.id),
            material_id=int(material.id),
        ),
    )
    if (response.file_type or "").lower().lstrip(".") == "pdf" and (response.content or "").startswith("[P."):
        from app.services.pdf_ocr_service import filtered_ocr_bodies, ocr_projection_status
        clean = await filtered_ocr_bodies(db, material, {int(material.id): response.content})
        if int(material.id) in clean:
            response.content = clean[int(material.id)]
            response.content_status = (ocr_projection_status(response.content, page_end=material.page_count)
                                       if response.content else "pending")
    return response


@router.get("/{material_id}/extraction-report", response_model=MaterialExtractionReportResponse)
async def get_material_extraction_report(
    material_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """返回当前用户资料的解析体检报告；报告缺失或损坏时降级为空态。"""
    material = await get_owned_row(
        db,
        Material,
        material_id,
        int(current_user.id),
        not_found_detail="资料不存在",
    )

    report: Optional[dict[str, Any]] = None
    raw_report = material.extraction_report
    if isinstance(raw_report, str) and raw_report.strip():
        try:
            parsed = json.loads(raw_report)
        except (TypeError, ValueError):
            logger.warning("解析质检报告 JSON 损坏 (material_id=%s)", material_id)
            parsed = None
        if isinstance(parsed, dict):
            report = parsed
    elif isinstance(raw_report, dict):
        report = raw_report

    return MaterialExtractionReportResponse(
        available=report is not None,
        report=report,
        title=str(material.title or ""),
        page_count=int(material.page_count) if material.page_count is not None else None,
        content_status=str(material.content_status) if material.content_status is not None else None,
    )


@router.patch("/{material_id}", response_model=MaterialResponse)
async def update_material(
    material_id: int,
    material_data: MaterialUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Update owned canonical material content and atomically replace derived chunks."""
    await get_owned_row(
        db, Material, material_id, int(current_user.id), not_found_detail="资料不存在"
    )
    material_service = get_material_service(db)
    material = await material_service.update_material(
        material_id,
        user_id=int(current_user.id),
        title=material_data.title,
        content=material_data.content,
        expected_content_revision=material_data.expected_content_revision,
        expected_title=material_data.expected_title,
        require_content_revision=True,
    )
    if material is None:
        raise HTTPException(status_code=404, detail="资料不存在")
    projection = await material_service.projections.get_projection(int(current_user.id), material_id)
    project_ids = await material_service.projections.project_ids(material_id, int(current_user.id))
    return _build_material_response(
        material,
        project_ids=project_ids,
        retrieval_projection=serialize_projection(projection),
        knowledge_extraction=await _material_extraction_summary(
            db,
            user_id=int(current_user.id),
            material_id=int(material.id),
        ),
    )


@router.delete("/{material_id}")
async def delete_material(
    material_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """删除资料（数据库记录 + 本地上传文件）。"""
    # Verify ownership before deleting
    from sqlalchemy import select as sa_select
    await get_owned_row(db, Material, material_id, int(current_user.id), not_found_detail="资料不存在")

    material_service = get_material_service(db)
    deleted = await material_service.delete_material(material_id, user_id=current_user.id)
    if not deleted:
        raise HTTPException(status_code=404, detail="资料不存在")
    return {"ok": True}


@router.post("/{material_id}/analyze")
async def analyze_material(
    material_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    使用 RAG 知识库分析资料

    - **material_id**: 资料ID
    """
    # Verify ownership
    from sqlalchemy import select as sa_select
    await get_owned_row(db, Material, material_id, int(current_user.id), not_found_detail="资料不存在")

    material_service = get_material_service(db)
    try:
        analysis = await material_service.analyze_material_with_rag(
            material_id,
            user_id=current_user.id,
        )
        return analysis
    except RuntimeError as e:
        raise HTTPException(status_code=400, detail=redact_sensitive_text(e))
    except ValueError as e:
        raise HTTPException(status_code=404, detail=redact_sensitive_text(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"分析失败: {format_ai_provider_error(e)}")


@router.post("/{material_id}/ask")
async def ask_question(
    material_id: int,
    request: QuestionRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    向 AI 提问关于某份资料的问题

    - **material_id**: 资料ID
    - **question**: 问题内容
    """
    # Verify ownership
    from sqlalchemy import select as sa_select
    await get_owned_row(db, Material, material_id, int(current_user.id), not_found_detail="资料不存在")

    material_service = get_material_service(db)
    try:
        answer = await material_service.ask_question_about_material(
            material_id=material_id,
            question=request.question,
            user_id=current_user.id,
        )
        return {
            "question": request.question,
            "answer": answer
        }
    except RuntimeError as e:
        raise HTTPException(status_code=400, detail=redact_sensitive_text(e))
    except ValueError as e:
        raise HTTPException(status_code=404, detail=redact_sensitive_text(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"提问失败: {format_ai_provider_error(e)}")


@router.post("/{material_id}/generate-outline")
async def generate_outline(
    material_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    为资料生成章节学习大纲

    - **material_id**: 资料ID
    """
    # Verify ownership
    from sqlalchemy import select as sa_select
    await get_owned_row(db, Material, material_id, int(current_user.id), not_found_detail="资料不存在")

    material_service = get_material_service(db)
    try:
        outline = await material_service.generate_chapter_outline(
            material_id,
            user_id=current_user.id,
        )
        return outline
    except RuntimeError as e:
        raise HTTPException(status_code=400, detail=redact_sensitive_text(e))
    except ValueError as e:
        raise HTTPException(status_code=404, detail=redact_sensitive_text(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"生成大纲失败: {format_ai_provider_error(e)}")


# ---------------------------------------------------------------------------
# Reader highlights (owner-scoped)
# ---------------------------------------------------------------------------
from ..models.highlight import MaterialHighlight  # noqa: E402
from ..schemas.highlight import (  # noqa: E402
    HighlightCreate,
    HighlightItem,
    HighlightList,
    HighlightUpdate,
)
from ..services import highlight_service  # noqa: E402


@router.get("/{material_id}/highlights", response_model=HighlightList)
async def list_material_highlights(
    material_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """List the current user's highlights for one owned material."""
    user_id = int(current_user.id)
    await get_owned_row(db, Material, material_id, user_id, not_found_detail="资料不存在")
    rows = await highlight_service.list_highlights(
        db, user_id=user_id, material_id=material_id
    )
    return HighlightList(items=[HighlightItem.model_validate(row) for row in rows])


@router.post("/{material_id}/highlights", response_model=HighlightItem, status_code=201)
async def create_material_highlight(
    material_id: int,
    body: HighlightCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Persist a highlight for an owned material; duplicate offsets are idempotent."""
    user_id = int(current_user.id)
    await get_owned_row(db, Material, material_id, user_id, not_found_detail="资料不存在")
    if body.chapter_id is not None:
        from ..models.material import Chapter

        chapter_id = await db.scalar(
            select(Chapter.id).where(
                Chapter.id == body.chapter_id,
                Chapter.material_id == material_id,
            )
        )
        if chapter_id is None:
            raise HTTPException(status_code=404, detail="章节不存在")
    row = await highlight_service.create_highlight(
        db,
        user_id=user_id,
        material_id=material_id,
        quote=body.quote,
        start_offset=body.start_offset,
        end_offset=body.end_offset,
        color=body.color,
        note=body.note,
        chapter_id=body.chapter_id,
        locator=body.locator,
    )
    return HighlightItem.model_validate(row)


@router.patch("/highlights/{highlight_id}", response_model=HighlightItem)
async def update_material_highlight(
    highlight_id: int,
    body: HighlightUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Update color/note on one of the current user's highlights."""
    row = await highlight_service.update_highlight(
        db,
        user_id=int(current_user.id),
        highlight_id=highlight_id,
        fields=body.model_dump(exclude_unset=True),
    )
    if row is None:
        raise HTTPException(status_code=404, detail="高亮不存在")
    return HighlightItem.model_validate(row)


@router.delete("/highlights/{highlight_id}", status_code=204)
async def delete_material_highlight(
    highlight_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Delete one of the current user's highlights; foreign rows are hidden as 404."""
    deleted = await highlight_service.delete_highlight(
        db, user_id=int(current_user.id), highlight_id=highlight_id
    )
    if not deleted:
        raise HTTPException(status_code=404, detail="高亮不存在")
    return Response(status_code=204)


# ---------------------------------------------------------------------------
# 切片 2：该段端点已搬到 app.routers.materials_reading；这里挂载其 router 保持路由注册顺序。
# ---------------------------------------------------------------------------
router.include_router(materials_reading_router)



# ---------------------------------------------------------------------------
# 切片 2：该段端点已搬到 app.routers.materials_distillation；这里挂载其 router 保持路由注册顺序。
# ---------------------------------------------------------------------------
router.include_router(materials_distillation_router)
