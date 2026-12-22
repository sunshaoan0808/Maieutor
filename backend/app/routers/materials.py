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

IMAGE_ASSET_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg"}
IMAGE_ASSET_MEDIA_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
}
ALLOWED_EXTENSIONS = {'.pdf', '.docx', '.pptx', '.epub'} | set(TEXT_LIKE_EXTENSIONS) | set(IMAGE_ASSET_EXTENSIONS)
_GENERIC_TEXT_CONTENT_TYPES = {
    "text/plain",
    "text/markdown",
    "text/html",
    "text/csv",
    "text/tab-separated-values",
    "text/xml",
    "text/css",
    "text/javascript",
    "text/x-python",
    "text/x-shellscript",
    "text/rtf",
    "application/json",
    "application/xml",
    "application/xhtml+xml",
    "application/javascript",
    "application/x-javascript",
    "application/yaml",
    "application/x-yaml",
    "application/csv",
    "application/rtf",
    "application/x-sh",
    "application/txt",
    "application/x-txt",
    "application/octet-stream",
}
ALLOWED_CONTENT_TYPES = {
    ".pdf": {"application/pdf", "application/octet-stream"},
    ".docx": {
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/octet-stream",
        "application/zip",
        "application/x-zip-compressed",
        "application/msword",
    },
    ".pptx": {
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        "application/octet-stream",
        "application/zip",
        "application/x-zip-compressed",
    },
    ".epub": {"application/epub+zip", "application/octet-stream", "application/zip"},
    ".png": {"image/png", "application/octet-stream"},
    ".jpg": {"image/jpeg", "image/jpg", "image/pjpeg", "application/octet-stream"},
    ".jpeg": {"image/jpeg", "image/jpg", "image/pjpeg", "application/octet-stream"},
    ".gif": {"image/gif", "application/octet-stream"},
    ".webp": {"image/webp", "application/octet-stream"},
    ".svg": {"image/svg+xml", "text/xml", "application/xml", "application/octet-stream"},
}
for _ext in TEXT_LIKE_EXTENSIONS:
    ALLOWED_CONTENT_TYPES[_ext] = _GENERIC_TEXT_CONTENT_TYPES
MAX_FILE_SIZE = max(1, int(settings.MATERIAL_UPLOAD_MAX_MB)) * 1024 * 1024
MAX_DOCX_UNCOMPRESSED_SIZE = max(1, int(settings.MATERIAL_ARCHIVE_MAX_UNCOMPRESSED_MB)) * 1024 * 1024
MAX_ZIP_IMPORT_FILES = 150
MAX_ZIP_IMPORT_TOTAL_BYTES = min(MAX_FILE_SIZE * 2, 300 * 1024 * 1024)
MAX_IMAGE_ASSET_BYTES = max(15, int(settings.IMAGE_UPLOAD_MAX_MB)) * 1024 * 1024
MAX_ZIP_IMAGE_ASSETS = 300


def _safe_asset_rel_path(raw: str) -> Optional[PurePosixPath]:
    from ..services.material_image_service import normalize_asset_rel_path
    normalized = normalize_asset_rel_path(raw)
    return PurePosixPath(normalized) if normalized else None


def _material_assets_dir(material_id: int, *, create: bool = False) -> Path:
    root = get_uploads_dir().resolve() / "material_assets" / str(int(material_id))
    if root.parent.is_symlink() or root.is_symlink():
        raise HTTPException(status_code=400, detail="不安全的图片资源目录")
    if create:
        root.mkdir(parents=True, exist_ok=True)
    return root


def _save_material_asset_bytes(material_id: int, rel_path: PurePosixPath, data: bytes) -> Path:
    base = _material_assets_dir(material_id, create=True).resolve()
    target = (base / Path(*rel_path.parts)).resolve()
    target.relative_to(base)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return target


def _validate_material_asset(data: bytes, suffix: str) -> None:
    if suffix == ".svg":
        from xml.etree import ElementTree
        # No DTD/entities: do not let small XML expand into an unbounded tree.
        if b"<!doctype" in data.lower() or b"<!entity" in data.lower() or b"\x00" in data:
            raise HTTPException(400, "SVG 格式无效")
        try:
            root = ElementTree.fromstring(data)
            if root.tag not in {"svg", "{http://www.w3.org/2000/svg}svg"}:
                raise ValueError("not SVG")
        except (ElementTree.ParseError, ValueError) as exc:
            raise HTTPException(400, "SVG 格式无效") from exc
        return
    from .images import _detect_image_extension, _validate_image_content
    if suffix not in IMAGE_ASSET_EXTENSIONS or _detect_image_extension(data) not in {"png", "jpg", "gif", "webp"}:
        raise HTTPException(400, "图片内容无效")
    _validate_image_content(data)
    # JPEG verify() only checks headers; fully decode too so truncated streams
    # cannot pass upload validation and fail later during display/cropping.
    from io import BytesIO
    from PIL import Image
    try:
        with Image.open(BytesIO(data)) as image:
            image.load()
    except Exception as exc:
        raise HTTPException(400, "文件内容不是可用图片") from exc


def _actual_image_media_type(path: Path, fallback: str) -> str:
    """Sniff raster bytes, not web-saved filenames (nosniff remains enabled)."""
    if path.suffix.lower() in IMAGE_ASSET_EXTENSIONS - {".svg"}:
        from .images import _detect_image_extension
        with path.open("rb") as stream:
            detected = _detect_image_extension(stream.read(32))
        return IMAGE_ASSET_MEDIA_TYPES.get(f".{detected}", fallback)
    return fallback
INLINE_MEDIA_TYPES = {
    ".pdf": "application/pdf",
    ".md": "text/markdown; charset=utf-8",
    ".markdown": "text/markdown; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    # Serve raw HTML as plain text to prevent stored XSS on the same origin.
    ".html": "text/plain; charset=utf-8",
    ".htm": "text/plain; charset=utf-8",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".epub": "application/epub+zip",
    **IMAGE_ASSET_MEDIA_TYPES,
}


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


def _format_size_limit(max_size: int) -> str:
    if max_size >= 1024 * 1024:
        return f"{max_size // 1024 // 1024}MB"
    if max_size >= 1024:
        return f"{max_size // 1024}KB"
    return f"{max_size}B"


def _save_upload_with_hash(upload_file: UploadFile, abs_file_path: Path, max_size: int) -> tuple[str, int]:
    """保存上传文件并返回 (sha256, bytes_written)，边写入边限制大小。"""
    hasher = hashlib.sha256()
    total = 0
    try:
        with abs_file_path.open("wb") as buffer:
            while True:
                chunk = upload_file.file.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_size:
                    raise HTTPException(
                        status_code=413,
                        detail="文件大小超过限制，请使用更小的文件",
                    )
                buffer.write(chunk)
                hasher.update(chunk)
    except Exception:
        abs_file_path.unlink(missing_ok=True)
        raise
    return hasher.hexdigest(), total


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


def _keyword_score(material: Material, query: str) -> float:
    q = query.lower()
    title = str(getattr(material, "title", "") or "")
    content = str(getattr(material, "content", "") or "")
    score = 0.0
    if q and q in title.lower():
        score += 0.35
    if q and q in content.lower():
        score += 0.55
    if q:
        tokens = [t for t in q.split() if t]
        if tokens:
            haystack = f"{title}\n{content}".lower()
            score += min(0.1, 0.02 * sum(1 for t in tokens if t in haystack))
    return round(min(score or 0.35, 0.99), 4)


def _keyword_snippet(material: Material, query: str, length: int = 360) -> str:
    content = str(getattr(material, "content", "") or "")
    if not content:
        return ""
    lower = content.lower()
    q = query.lower()
    idx = lower.find(q) if q else -1
    if idx < 0:
        idx = 0
    start = max(0, idx - length // 3)
    end = min(len(content), start + length)
    snippet = content[start:end].strip()
    if start > 0:
        snippet = "..." + snippet
    if end < len(content):
        snippet += "..."
    return snippet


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


def _decode_zip_entry_name(info: zipfile.ZipInfo) -> str:
    raw_name = info.filename
    if info.flag_bits & 0x800:
        return raw_name
    try:
        raw_bytes = raw_name.encode("cp437")
    except UnicodeEncodeError:
        return raw_name
    for encoding in ("utf-8", "gb18030"):
        try:
            return raw_bytes.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw_name


def _extract_archive_entries_safely(
    archive_path: Path,
    upload_dir: Path,
) -> tuple[list[dict[str, Any]], list[MaterialArchiveSkippedItem], int, list[dict[str, Any]]]:
    """Validate and extract allowed material files (plus companion image assets) from a ZIP archive safely."""
    if not zipfile.is_zipfile(archive_path):
        raise HTTPException(status_code=400, detail="上传的文件不是有效的 ZIP 压缩包")

    extracted: list[dict[str, Any]] = []
    assets: list[dict[str, Any]] = []
    skipped: list[MaterialArchiveSkippedItem] = []
    total_entries = 0
    total_uncompressed = 0

    try:
        with zipfile.ZipFile(archive_path, "r") as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                total_entries += 1
                decoded_name = _decode_zip_entry_name(info).replace("\\", "/").strip()
                posix = PurePosixPath(decoded_name)
                parts = [p for p in posix.parts if p not in ("", ".")]

                if not parts:
                    continue
                # Silently ignore macOS metadata and hidden files
                if any(part == "__MACOSX" or part.startswith("._") or part == ".DS_Store" for part in parts):
                    continue
                if any(part.startswith(".") for part in parts):
                    skipped.append(MaterialArchiveSkippedItem(filename=decoded_name, reason="已跳过隐藏文件"))
                    continue
                if decoded_name.startswith("/") or ".." in parts or ":" in parts[0]:
                    skipped.append(MaterialArchiveSkippedItem(filename=decoded_name, reason="检测到不安全路径，已拒绝"))
                    continue
                # Reject symlinks stored in Unix ZIP archives
                if ((info.external_attr >> 16) & 0o170000) == 0o120000:
                    skipped.append(MaterialArchiveSkippedItem(filename=decoded_name, reason="不支持软链接文件"))
                    continue
                if info.flag_bits & 0x1:
                    skipped.append(MaterialArchiveSkippedItem(filename=decoded_name, reason="不支持加密压缩文件"))
                    continue

                ext = posix.suffix.lower()
                if ext in IMAGE_ASSET_EXTENSIONS:
                    if len(assets) < MAX_ZIP_IMAGE_ASSETS and info.file_size <= MAX_IMAGE_ASSET_BYTES:
                        try:
                            with zf.open(info, "r") as src:
                                img_bytes = src.read(MAX_IMAGE_ASSET_BYTES + 1)
                            if len(img_bytes) <= MAX_IMAGE_ASSET_BYTES and total_uncompressed + len(img_bytes) <= MAX_ZIP_IMPORT_TOTAL_BYTES:
                                total_uncompressed += len(img_bytes)
                                _validate_material_asset(img_bytes, ext)
                                assets.append({"parts": list(parts), "bytes": img_bytes})
                                continue
                        except HTTPException as exc:
                            skipped.append(MaterialArchiveSkippedItem(filename=decoded_name, reason=str(exc.detail)))
                            continue
                        except Exception:
                            pass
                    skipped.append(MaterialArchiveSkippedItem(filename=decoded_name, reason="图片资源超出体积或数量限制"))
                    continue

                if ext not in ALLOWED_EXTENSIONS:
                    skipped.append(MaterialArchiveSkippedItem(filename=decoded_name, reason=f"不支持的文件类型 ({ext or '无后缀'})"))
                    continue

                if len(extracted) >= MAX_ZIP_IMPORT_FILES:
                    skipped.append(MaterialArchiveSkippedItem(filename=decoded_name, reason=f"超过单次压缩包最大文件数 ({MAX_ZIP_IMPORT_FILES})"))
                    continue

                if info.file_size > MAX_FILE_SIZE:
                    skipped.append(MaterialArchiveSkippedItem(filename=decoded_name, reason="单文件体积超过上限"))
                    continue

                unique_filename = f"{uuid.uuid4().hex}{ext}"
                dest_path = upload_dir / unique_filename
                hasher = hashlib.sha256()
                entry_bytes = 0
                try:
                    with zf.open(info, "r") as src, dest_path.open("wb") as dst:
                        while True:
                            chunk = src.read(65536)
                            if not chunk:
                                break
                            entry_bytes += len(chunk)
                            total_uncompressed += len(chunk)
                            if entry_bytes > MAX_FILE_SIZE:
                                raise HTTPException(status_code=400, detail="单文件解压体积超过上限")
                            if total_uncompressed > MAX_ZIP_IMPORT_TOTAL_BYTES:
                                raise HTTPException(status_code=400, detail="压缩包解压总体积超过安全上限")
                            hasher.update(chunk)
                            dst.write(chunk)
                    _validate_material_file_signature(dest_path, ext)
                except HTTPException as exc:
                    dest_path.unlink(missing_ok=True)
                    if total_uncompressed > MAX_ZIP_IMPORT_TOTAL_BYTES:
                        for item in extracted:
                            item["abs_path"].unlink(missing_ok=True)
                        raise
                    skipped.append(MaterialArchiveSkippedItem(filename=decoded_name, reason=str(exc.detail)))
                    continue
                except Exception as exc:
                    dest_path.unlink(missing_ok=True)
                    skipped.append(MaterialArchiveSkippedItem(filename=decoded_name, reason=f"解压失败: {redact_sensitive_text(exc)}"))
                    continue

                display_title = " / ".join(parts) if len(parts) > 1 else parts[-1]
                if len(display_title) > 200:
                    display_title = " / ".join(parts[-2:]) if len(parts) > 1 else parts[-1]
                extracted.append({
                    "abs_path": dest_path,
                    "ext": ext,
                    "file_hash": hasher.hexdigest(),
                    "title": display_title[:200],
                    "filename": decoded_name,
                    "parts": list(parts),
                })
    except zipfile.BadZipFile:
        for item in extracted:
            item["abs_path"].unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail="压缩包已损坏或格式不受支持")

    return extracted, skipped, total_entries, assets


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
    sync_to_rag: bool = True


@router.post("/import-url", response_model=MaterialUploadResponse)
async def import_material_from_url(
    body: MaterialUrlImportBody,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """安全抓取公网网页文章并剪藏为 Markdown 学习资料（防 SSRF、禁内网）。"""
    from ..services.safe_web_fetch import fetch_public_url_markdown

    try:
        clipped = await fetch_public_url_markdown(body.url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"抓取网页失败: {redact_sensitive_text(exc)}") from exc

    ensure_data_dirs()
    upload_dir = get_uploads_dir()
    raw_bytes = clipped["markdown"].encode("utf-8")
    file_hash = hashlib.sha256(raw_bytes).hexdigest()
    abs_file_path = upload_dir / f"{uuid.uuid4().hex}.md"
    await asyncio.to_thread(abs_file_path.write_bytes, raw_bytes)

    final_title = (body.title or "").strip() or clipped["title"]
    if not final_title.lower().endswith(".md"):
        final_title = f"{final_title[:195]}.md"

    return await _ingest_saved_material(
        db,
        current_user,
        abs_file_path=abs_file_path,
        file_extension=".md",
        file_hash=file_hash,
        title=final_title,
        sync_to_rag=body.sync_to_rag,
    )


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


@router.get("/{material_id}/file")
async def get_material_file(
    material_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """安全返回当前用户拥有的原始资料文件（用于右侧 PDF/原文精读）。"""
    material = await get_owned_row(
        db,
        Material,
        material_id,
        int(current_user.id),
        not_found_detail="资料不存在",
    )
    if not material.file_path:
        raise HTTPException(status_code=404, detail="该资料没有原始附件文件")

    uploads_root = get_uploads_dir().resolve()
    resolved = from_repo_relative(material.file_path).resolve()
    try:
        resolved.relative_to(uploads_root)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="原始文件不存在") from exc

    if not resolved.is_file():
        raise HTTPException(status_code=404, detail="原始文件不存在")

    ext = resolved.suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(status_code=404, detail="不支持在线预览的文件类型")

    media_type = _actual_image_media_type(resolved, INLINE_MEDIA_TYPES.get(ext, "application/octet-stream"))
    headers = {
        "Content-Disposition": "inline",
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, no-store",
    }
    if ext == ".svg":
        headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
    return FileResponse(
        path=resolved,
        media_type=media_type,
        headers=headers,
    )


@router.post("/{material_id}/assets")
async def upload_material_asset(
    material_id: int,
    relative_path: str = Form(...),
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    request: Request = None,
):
    """为 Markdown 等资料上传伴随图片资源（用于渲染相对路径配图）。"""
    await get_owned_row(db, Material, material_id, int(current_user.id), not_found_detail="资料不存在")
    safe_rel = _safe_asset_rel_path(relative_path or (file.filename or ""))
    if safe_rel is None:
        raise HTTPException(status_code=400, detail="不支持的图片路径或格式")
    data = await file.read(MAX_IMAGE_ASSET_BYTES + 1)
    if not data or len(data) > MAX_IMAGE_ASSET_BYTES:
        raise HTTPException(
            status_code=400,
            detail=t(
                "图片为空或超过 {limit} 限制", request_locale(request),
                limit=_format_size_limit(MAX_IMAGE_ASSET_BYTES),
            ),
        )
    await asyncio.to_thread(_validate_material_asset, data, safe_rel.suffix.lower())
    ensure_data_dirs()
    await asyncio.to_thread(_save_material_asset_bytes, material_id, safe_rel, data)
    return {"ok": True, "path": safe_rel.as_posix()}


async def _resolve_user_image_material_fallback(
    db: AsyncSession,
    *,
    user_id: int,
    doc_title: str,
    safe_rel: PurePosixPath,
) -> Optional[Path]:
    """Find a matching image Material uploaded separately by the same user."""
    from sqlalchemy import select as sa_select

    image_types = tuple(ext.lstrip(".") for ext in IMAGE_ASSET_EXTENSIONS)
    rows = (
        await db.execute(
            sa_select(Material.title, Material.file_path)
            .where(
                Material.user_id == int(user_id),
                Material.file_type.in_(image_types),
                Material.file_path.is_not(None),
                # Only fetch plausible filename matches, never every image owned
                # by a large account. autoescape keeps '%'/'_' literal.
                Material.title.icontains(safe_rel.name, autoescape=True),
            )
            .order_by(Material.created_at.desc(), Material.id.desc())
        )
    ).all()
    if not rows:
        return None

    doc_parts = [p.strip() for p in str(doc_title or "").split(" / ") if p.strip()]
    doc_dir = "/".join(doc_parts[:-1]).lower() if len(doc_parts) > 1 else ""
    rel_lower = safe_rel.as_posix().lower()
    name_lower = safe_rel.name.lower()

    uploads_root = get_uploads_dir().resolve()
    best_rank = 99
    best_path: Optional[Path] = None

    for title, file_path in rows:
        if not file_path:
            continue
        title_parts = [p.strip() for p in str(title or "").replace("\\", "/").split(" / ") if p.strip()]
        norm = "/".join(title_parts).lower()
        rank = 99
        if doc_dir and norm == f"{doc_dir}/{rel_lower}":
            rank = 0
        elif norm == rel_lower or norm.endswith(f"/{rel_lower}"):
            rank = 1
        elif doc_dir and norm == f"{doc_dir}/{name_lower}":
            rank = 2
        elif norm == name_lower or norm.endswith(f"/{name_lower}"):
            rank = 3
        if rank >= best_rank:
            continue
        resolved = from_repo_relative(str(file_path)).resolve()
        if resolved.suffix.lower() not in IMAGE_ASSET_EXTENSIONS:
            continue
        try:
            resolved.relative_to(uploads_root)
        except ValueError:
            continue
        if resolved.is_file():
            best_rank = rank
            best_path = resolved
            if best_rank == 0:
                break

    return best_path


def _materials_webp_variant(material_id: int, target: Path) -> Optional[Path]:
    """Return a cached WebP rendition of a raster material asset, if worthwhile.

    PDF page figures are often multi-megabyte PNGs. Converting on first request
    keeps the stored source untouched while cutting transferred bytes by 70-90%.
    """
    if target.suffix.lower() not in _WEBP_SOURCE_EXTS:
        return None
    try:
        stat = target.stat()
    except OSError:
        return None
    if stat.st_size < _WEBP_MIN_BYTES:
        return None
    cache_dir = get_uploads_dir().resolve() / ".image_cache"
    key = hashlib.sha256(f"{target}:{stat.st_mtime_ns}:{stat.st_size}".encode()).hexdigest()[:24]
    out = cache_dir / f"m{int(material_id)}-{key}.webp"
    if out.is_file() and out.stat().st_size > 0:
        return out
    try:
        from PIL import Image

        cache_dir.mkdir(parents=True, exist_ok=True)
        tmp = cache_dir / f".{out.name}.{uuid.uuid4().hex}.tmp"
        try:
            with Image.open(target) as image:
                if getattr(image, "is_animated", False):
                    return None
                image.load()
                if image.mode not in ("RGB", "RGBA"):
                    image = image.convert("RGBA" if "A" in image.getbands() else "RGB")
                if max(image.size) > 2400:
                    image.thumbnail((2400, 2400), Image.Resampling.LANCZOS)
                image.save(tmp, format="WEBP", quality=82, method=4)
            os.replace(tmp, out)
        finally:
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass
        return out if out.is_file() and out.stat().st_size > 0 else None
    except Exception:
        logger.debug("webp conversion failed for %s", target, exc_info=True)
        return None


@router.get("/{material_id}/assets/{asset_path:path}")
async def get_material_asset(
    material_id: int,
    asset_path: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    request: Request = None,
):
    """安全返回资料对应的相对路径配图。"""
    material = await get_owned_row(db, Material, material_id, int(current_user.id), not_found_detail="资料不存在")
    safe_rel = _safe_asset_rel_path(asset_path)
    if safe_rel is None:
        raise HTTPException(status_code=404, detail="图片资源不存在")
    base = _material_assets_dir(material_id).resolve()
    target = (base / Path(*safe_rel.parts)).resolve()
    try:
        target.relative_to(base)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="图片资源不存在") from exc
    if not target.is_file():
        # Fallback 1: match by basename within this material's own asset directory
        # (handles `../images/fig.svg` references cleanly).
        name = safe_rel.name
        found = next((p for p in base.rglob("*") if p.name == name and p.is_file()), None)
        if found is not None:
            candidate = found.resolve()
            try:
                candidate.relative_to(base)
                target = candidate
            except ValueError as exc:
                raise HTTPException(status_code=404, detail="图片资源不存在") from exc
        else:
            # Fallback 2: resolve against image materials uploaded separately by this user.
            fallback = await _resolve_user_image_material_fallback(
                db,
                user_id=int(current_user.id),
                doc_title=str(material.title or ""),
                safe_rel=safe_rel,
            )
            if fallback is None:
                raise HTTPException(status_code=404, detail="图片资源不存在")
            target = fallback
    ext = target.suffix.lower()
    media_type = _actual_image_media_type(target, IMAGE_ASSET_MEDIA_TYPES.get(ext, "application/octet-stream"))
    headers = {
        "Content-Disposition": "inline",
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, max-age=3600",
    }
    if ext == ".svg":
        headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
    accept = (request.headers.get("accept", "") if request is not None else "").lower()
    if ext in _WEBP_SOURCE_EXTS and "image/webp" in accept and media_type.startswith("image/"):
        webp_path = await asyncio.to_thread(_materials_webp_variant, material_id, target)
        if webp_path is not None:
            headers["Vary"] = "Accept"
            headers["Cache-Control"] = "private, max-age=86400"
            return FileResponse(path=webp_path, media_type="image/webp", headers=headers)
    return FileResponse(path=target, media_type=media_type, headers=headers)


@router.get("/{material_id}/lesson-figures/{label}.jpg")
async def get_lesson_figure(
    material_id: int,
    label: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    request: Request = None,
):
    """按图注标签（如 1-1）返回课时页用的插图裁片，首次访问时生成并缓存。"""
    import re as _re

    from ..services.pdf_figures import ensure_figure_file

    if not _re.fullmatch(r"\d{1,2}-\d{1,3}", label):
        raise HTTPException(status_code=404, detail="插图不存在")
    material = await get_owned_row(
        db, Material, material_id, int(current_user.id), not_found_detail="资料不存在"
    )
    if not material.file_path:
        raise HTTPException(status_code=404, detail="插图不存在")
    pdf_path = from_repo_relative(material.file_path).resolve()
    uploads_root = get_uploads_dir().resolve()
    try:
        pdf_path.relative_to(uploads_root)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="插图不存在") from exc
    assets_dir = _material_assets_dir(material_id, create=True)
    target = ensure_figure_file(material_id, pdf_path, label, assets_dir)
    if target is None or not target.is_file():
        raise HTTPException(status_code=404, detail="插图不存在")
    headers = {
        "Content-Disposition": "inline",
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, max-age=86400",
    }
    accept = (request.headers.get("accept", "") if request is not None else "").lower()
    if "image/webp" in accept:
        webp_path = await asyncio.to_thread(_materials_webp_variant, material_id, target)
        if webp_path is not None:
            headers["Vary"] = "Accept"
            return FileResponse(path=webp_path, media_type="image/webp", headers=headers)
    return FileResponse(path=target, media_type="image/jpeg", headers=headers)


@router.get("/{material_id}/images")
async def list_material_image_entries(
    material_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """List only images reachable through an owned material."""
    from ..services.material_image_service import list_material_images
    await get_owned_row(db, Material, material_id, int(current_user.id), not_found_detail="资料不存在")
    return {"material_id": material_id, "images": await list_material_images(
        db, user_id=int(current_user.id), material_id=material_id)}


@router.get("/{material_id}/image-crop")
async def get_material_image_crop(
    material_id: int, x: float, y: float, w: float, h: float, asset: str = "__file__",
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Render a bounded PNG crop; never mutate the original image."""
    from ..services.material_image_service import resolve_material_image_path, crop_material_image_bytes
    resolved = await resolve_material_image_path(
        db, user_id=int(current_user.id), material_id=material_id, asset_path=asset)
    if resolved is None:
        raise HTTPException(404, "图片资源不存在")
    try:
        data, media, _ = await asyncio.to_thread(
            crop_material_image_bytes, resolved[1], bbox=(x, y, w, h))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return Response(data, media_type=media, headers={
        "Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"})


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
# Reader state: 阅读进度 / 书签 / 批注（owner-scoped）
# ---------------------------------------------------------------------------
from ..models.reading_state import (  # noqa: E402
    MaterialAnnotation,
    MaterialBookmark,
    MaterialReadingProgress,
)
from ..services import reading_state_service  # noqa: E402
from ..utils.utc import UtcDateTime  # noqa: E402
from pydantic import ConfigDict  # noqa: E402


class ProgressUpdate(BaseModel):
    """PUT 阅读进度的请求体；锚点字段可选，用于正文变更后重新定位。"""

    offset: int = 0
    percent: float = 0
    chapter_title: Optional[str] = None
    quote: Optional[str] = Field(default=None, description="停驻处原文片段，超过 240 字符截断")
    quote_prefix: Optional[str] = Field(default=None, max_length=200, description="前文片段，超过 80 字符截断")
    quote_suffix: Optional[str] = Field(default=None, max_length=200, description="后文片段，超过 80 字符截断")
    content_hash: Optional[str] = Field(default=None, max_length=64, description="正文指纹，非十六进制字符会被丢弃")
    device_id: Optional[str] = Field(default=None, max_length=64)
    mode: Optional[str] = Field(default=None, description="阅读模式：text=字符偏移，pdf=页码存 offset，epub=章节序号")
    locator: Optional[str] = Field(default=None, max_length=2048, description="视图内精确位置（JSON）")


class ProgressItem(BaseModel):
    """阅读进度响应；没有记录时各项为零值、updated_at 为 null。"""

    material_id: int
    offset: int
    percent: float
    chapter_title: Optional[str] = None
    quote: Optional[str] = None
    quote_prefix: Optional[str] = None
    quote_suffix: Optional[str] = None
    content_hash: Optional[str] = None
    device_id: Optional[str] = None
    mode: Optional[str] = None
    locator: Optional[str] = None
    updated_at: Optional[UtcDateTime] = None


class BookmarkCreate(BaseModel):
    """新建书签的请求体；锚点字段可选。"""

    offset: int = 0
    percent: float = 0
    label: Optional[str] = None
    chapter_title: Optional[str] = Field(default=None, max_length=200)
    quote: Optional[str] = Field(default=None, description="书签处片段，超过 240 字符截断")
    quote_prefix: Optional[str] = Field(default=None, max_length=200, description="前文片段，超过 80 字符截断")
    quote_suffix: Optional[str] = Field(default=None, max_length=200, description="后文片段，超过 80 字符截断")
    content_hash: Optional[str] = Field(default=None, max_length=40)
    locator: Optional[str] = Field(default=None, max_length=2048, description="跨视图定位（JSON）")


class BookmarkItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    offset: int
    percent: float
    label: Optional[str] = None
    chapter_title: Optional[str] = None
    quote: Optional[str] = None
    quote_prefix: Optional[str] = None
    quote_suffix: Optional[str] = None
    content_hash: Optional[str] = None
    locator: Optional[str] = None
    created_at: UtcDateTime


class BookmarkList(BaseModel):
    items: list[BookmarkItem]


class AnnotationCreate(BaseModel):
    """新建批注的请求体。"""

    quote: str = Field(min_length=1, description="选中文字，超过 2000 字符会截断")
    start_offset: int = -1
    end_offset: int = -1
    body: str = Field(min_length=1, description="批注正文，超过 5000 字符会截断")
    color: Optional[str] = Field(default=None, max_length=16)
    chapter_title: Optional[str] = Field(default=None, max_length=200)
    quote_prefix: Optional[str] = Field(default=None, max_length=200, description="前文片段，超过 80 字符截断")
    quote_suffix: Optional[str] = Field(default=None, max_length=200, description="后文片段，超过 80 字符截断")
    content_hash: Optional[str] = Field(default=None, max_length=40)
    locator: Optional[str] = Field(default=None, max_length=2048, description="跨视图定位（JSON）")


class AnnotationUpdate(BaseModel):
    body: Optional[str] = Field(default=None, description="批注正文，超过 5000 字符会截断")
    color: Optional[str] = Field(default=None, max_length=16)


class AnnotationItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    quote: str
    start_offset: int
    end_offset: int
    body: str
    color: str
    chapter_title: Optional[str] = None
    quote_prefix: Optional[str] = None
    quote_suffix: Optional[str] = None
    content_hash: Optional[str] = None
    locator: Optional[str] = None
    created_at: UtcDateTime
    updated_at: UtcDateTime


class AnnotationList(BaseModel):
    items: list[AnnotationItem]


def _progress_payload(
    material_id: int, row: Optional[MaterialReadingProgress]
) -> ProgressItem:
    """把记录（或缺失）统一成响应结构。"""
    if row is None:
        return ProgressItem(material_id=material_id, offset=0, percent=0.0)
    return ProgressItem(
        material_id=material_id,
        offset=int(row.offset or 0),
        percent=float(row.percent or 0),
        chapter_title=row.chapter_title,
        quote=row.quote,
        quote_prefix=row.quote_prefix,
        quote_suffix=row.quote_suffix,
        content_hash=row.content_hash,
        device_id=row.device_id,
        mode=row.mode,
        locator=row.locator,
        updated_at=row.updated_at,
    )


@router.get("/{material_id}/progress", response_model=ProgressItem)
async def get_material_progress(
    material_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """读取当前用户在某份资料上的阅读进度；从未读过时返回全零默认值。"""
    user_id = int(current_user.id)
    await get_owned_row(db, Material, material_id, user_id, not_found_detail="资料不存在")
    row = await reading_state_service.get_progress(
        db, user_id=user_id, material_id=material_id
    )
    return _progress_payload(material_id, row)


@router.put("/{material_id}/progress", response_model=ProgressItem)
async def put_material_progress(
    material_id: int,
    body: ProgressUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """写入（覆盖）阅读进度，同一用户同一资料只保留一条。"""
    user_id = int(current_user.id)
    await get_owned_row(db, Material, material_id, user_id, not_found_detail="资料不存在")
    row = await reading_state_service.upsert_progress(
        db,
        user_id=user_id,
        material_id=material_id,
        offset=body.offset,
        percent=body.percent,
        chapter_title=body.chapter_title,
        quote=body.quote,
        quote_prefix=body.quote_prefix,
        quote_suffix=body.quote_suffix,
        content_hash=body.content_hash,
        device_id=body.device_id,
        mode=body.mode,
        locator=body.locator,
    )
    return _progress_payload(material_id, row)


@router.get("/{material_id}/bookmarks", response_model=BookmarkList)
async def list_material_bookmarks(
    material_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """按 offset 升序列出当前用户在某份资料上的书签。"""
    user_id = int(current_user.id)
    await get_owned_row(db, Material, material_id, user_id, not_found_detail="资料不存在")
    rows = await reading_state_service.list_bookmarks(
        db, user_id=user_id, material_id=material_id
    )
    return BookmarkList(items=[BookmarkItem.model_validate(row) for row in rows])


@router.post("/{material_id}/bookmarks", response_model=BookmarkItem, status_code=201)
async def create_material_bookmark(
    material_id: int,
    body: BookmarkCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """为当前用户自己的资料新增一条书签。"""
    user_id = int(current_user.id)
    await get_owned_row(db, Material, material_id, user_id, not_found_detail="资料不存在")
    row = await reading_state_service.create_bookmark(
        db,
        user_id=user_id,
        material_id=material_id,
        offset=body.offset,
        percent=body.percent,
        label=body.label,
        chapter_title=body.chapter_title,
        quote=body.quote,
        quote_prefix=body.quote_prefix,
        quote_suffix=body.quote_suffix,
        content_hash=body.content_hash,
        locator=body.locator,
    )
    return BookmarkItem.model_validate(row)


@router.delete("/bookmarks/{bookmark_id}", status_code=204)
async def delete_material_bookmark(
    bookmark_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """删除一条书签；别人的书签按不存在处理（404）。"""
    deleted = await reading_state_service.delete_bookmark(
        db, user_id=int(current_user.id), bookmark_id=bookmark_id
    )
    if not deleted:
        raise HTTPException(status_code=404, detail="书签不存在")
    return Response(status_code=204)


@router.get("/{material_id}/annotations", response_model=AnnotationList)
async def list_material_annotations(
    material_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """按 start_offset 升序列出当前用户在某份资料上的批注。"""
    user_id = int(current_user.id)
    await get_owned_row(db, Material, material_id, user_id, not_found_detail="资料不存在")
    rows = await reading_state_service.list_annotations(
        db, user_id=user_id, material_id=material_id
    )
    return AnnotationList(items=[AnnotationItem.model_validate(row) for row in rows])


@router.post("/{material_id}/annotations", response_model=AnnotationItem, status_code=201)
async def create_material_annotation(
    material_id: int,
    body: AnnotationCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """为当前用户自己的资料新增一条批注。"""
    user_id = int(current_user.id)
    await get_owned_row(db, Material, material_id, user_id, not_found_detail="资料不存在")
    row = await reading_state_service.create_annotation(
        db,
        user_id=user_id,
        material_id=material_id,
        quote=body.quote,
        body=body.body,
        start_offset=body.start_offset,
        end_offset=body.end_offset,
        color=body.color,
        chapter_title=body.chapter_title,
        quote_prefix=body.quote_prefix,
        quote_suffix=body.quote_suffix,
        content_hash=body.content_hash,
        locator=body.locator,
    )
    return AnnotationItem.model_validate(row)


@router.patch("/annotations/{annotation_id}", response_model=AnnotationItem)
async def update_material_annotation(
    annotation_id: int,
    body: AnnotationUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """修改一条批注的正文/颜色；别人的批注按不存在处理（404）。"""
    row = await reading_state_service.update_annotation(
        db,
        user_id=int(current_user.id),
        annotation_id=annotation_id,
        fields=body.model_dump(exclude_unset=True),
    )
    if row is None:
        raise HTTPException(status_code=404, detail="批注不存在")
    return AnnotationItem.model_validate(row)


@router.delete("/annotations/{annotation_id}", status_code=204)
async def delete_material_annotation(
    annotation_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """删除一条批注；别人的批注按不存在处理（404）。"""
    deleted = await reading_state_service.delete_annotation(
        db, user_id=int(current_user.id), annotation_id=annotation_id
    )
    if not deleted:
        raise HTTPException(status_code=404, detail="批注不存在")
    return Response(status_code=204)


# ---------------------------------------------------------------------------
# 问答洞见 / PDF 裁边数据 / 金句卡
# ---------------------------------------------------------------------------
from ..models.insight import MaterialInsight  # noqa: E402
from ..models.highlight import MaterialHighlight  # noqa: E402
from ..services import insight_service  # noqa: E402
from ..services import quote_card as quote_card_service  # noqa: E402
from ..utils import pdf_crop  # noqa: E402


class InsightCreate(BaseModel):
    """手动沉淀一条洞见：答案必填，问题可选。"""

    answer: str = Field(min_length=1, max_length=8000)
    question: Optional[str] = Field(default=None, max_length=2000)
    chapter_id: Optional[int] = None


async def _owned_material(db: AsyncSession, material_id: int, user_id: int) -> Material:
    """按 owner 取资料，别人的资料按不存在处理（404）。"""
    return await get_owned_row(
        db, Material, material_id, user_id, not_found_detail="资料不存在"
    )


@router.get("/{material_id}/insights")
async def list_material_insights(
    material_id: int,
    limit: int = 50,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """本资料下的问答洞见，按时间倒序。"""
    await _owned_material(db, material_id, int(current_user.id))
    rows = await insight_service.list_insights(
        db, user_id=int(current_user.id), material_id=material_id, limit=limit
    )
    return {"items": [insight_service.insight_to_dict(row) for row in rows], "total": len(rows)}


@router.post("/{material_id}/insights", status_code=201)
async def create_material_insight(
    material_id: int,
    body: InsightCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """把一段回答手动沉淀成洞见（同一段内容重复提交不会产生第二条）。"""
    await _owned_material(db, material_id, int(current_user.id))
    row = await insight_service.save_insight(
        db,
        user_id=int(current_user.id),
        material_id=material_id,
        answer=body.answer,
        question=body.question,
        chapter_id=body.chapter_id,
        kind="manual",
    )
    if row is None:
        raise HTTPException(status_code=400, detail="内容为空")
    await db.commit()
    return insight_service.insight_to_dict(row)


@router.delete("/insights/{insight_id}", status_code=204)
async def delete_material_insight(
    insight_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """删除一条洞见；别人的洞见按不存在处理（404）。"""
    deleted = await insight_service.delete_insight(
        db, user_id=int(current_user.id), insight_id=insight_id
    )
    if not deleted:
        raise HTTPException(status_code=404, detail="洞见不存在")
    await db.commit()
    return Response(status_code=204)


@router.get("/{material_id}/page-crops")
async def get_material_page_crops(
    material_id: int,
    refresh: bool = False,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """PDF 每页裁边框；首次请求时算一次并落库，之后直接读缓存。"""
    material = await _owned_material(db, material_id, int(current_user.id))
    if not pdf_crop.page_crops_enabled():
        return {"enabled": False, "pages": {}}

    crops = {} if refresh else pdf_crop.parse_crops(material.page_crop_json)
    if refresh or not crops:
        if (material.file_type or "").lower() != "pdf":
            return {"enabled": True, "pages": {}}
        path = from_repo_relative(material.file_path) if material.file_path else None
        if path is None or not path.is_file():
            return {"enabled": True, "pages": {}}
        crops = await asyncio.to_thread(pdf_crop.detect_page_crops, path)
        serialized = pdf_crop.serialize_crops(crops)
        if serialized:
            material.page_crop_json = serialized
            await db.commit()
    return {"enabled": True, "pages": crops, "page_count": material.page_count}


@router.get("/highlights/{highlight_id}/card.png")
async def get_highlight_quote_card(
    highlight_id: int,
    theme: str = "amber",
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """把一条高亮渲染成 1080×1440 金句卡 PNG。"""
    highlight = await db.scalar(
        select(MaterialHighlight).where(
            MaterialHighlight.id == highlight_id,
            MaterialHighlight.user_id == int(current_user.id),
        )
    )
    if highlight is None:
        raise HTTPException(status_code=404, detail="高亮不存在")
    material = await db.get(Material, highlight.material_id)
    source = (material.title if material else "") or "《未命名资料》"
    page_label = ""
    locator = highlight.locator
    if locator:
        try:
            payload = json.loads(locator)
            page_no = payload.get("p")
            if isinstance(page_no, int) and page_no > 0:
                page_label = f"第 {page_no} 页"
        except (ValueError, TypeError):
            page_label = ""
    if not page_label:
        page_label = (highlight.note or "").strip()[:24]

    try:
        png = await asyncio.to_thread(
            quote_card_service.render_quote_card,
            quote=highlight.quote,
            source=f"《{source}》{(' · ' + page_label) if page_label else ''}",
            theme=theme,
            date_label=highlight.created_at.strftime("%Y-%m-%d") if highlight.created_at else "",
        )
    except ValueError:
        raise HTTPException(status_code=400, detail="高亮内容为空，无法生成卡片")
    return Response(
        content=png,
        media_type="image/png",
        headers={"Cache-Control": "private, max-age=86400"},
    )


@router.get("/{material_id}/distillation")
async def get_material_distillation_overview(
    material_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Return silently distilled book, chapter, and exam playbooks for an owned material."""
    from sqlalchemy import select as sa_select
    from app.models.material_distillation import MaterialDistillation
    from app.utils.utc import to_utc_iso

    material = await get_owned_row(db, Material, material_id, int(current_user.id), not_found_detail="资料不存在")
    rows = list((await db.scalars(
        sa_select(MaterialDistillation)
        .where(
            MaterialDistillation.user_id == int(current_user.id),
            MaterialDistillation.material_id == int(material.id),
            MaterialDistillation.status != "reverted",
        )
        .order_by(MaterialDistillation.updated_at.desc(), MaterialDistillation.id.desc())
    )).all())
    book = None
    document = None
    exam = None
    chapters = []
    seen_ch: set[int] = set()
    for r in rows:
        item = {
            "id": int(r.id),
            "scope": r.scope,
            "chapter_id": r.chapter_id,
            "status": r.status,
            "summary_index": r.summary_index,
            "payload": r.payload_json or {},
            "updated_at": to_utc_iso(r.updated_at),
        }
        if r.scope == "book" and book is None:
            book = item
        elif r.scope == "document" and document is None:
            document = item
        elif r.scope == "exam" and exam is None:
            exam = item
        elif r.scope == "chapter" and r.chapter_id is not None and int(r.chapter_id) not in seen_ch:
            seen_ch.add(int(r.chapter_id))
            chapters.append(item)
    from app.services.material_distillation_service import get_material_distillation_progress

    progress = await get_material_distillation_progress(
        db,
        int(current_user.id),
        int(material.id),
        material=material,
    )
    return {
        "material_id": int(material.id),
        "title": material.title,
        "ready": bool(book or document or exam or chapters),
        "book": book,
        "document": document,
        "exam": exam,
        "chapters": chapters,
        "progress": progress,
    }


class MaterialDistillationTriggerBody(BaseModel):
    chapter_id: Optional[int] = None


@router.post("/{material_id}/distillation/trigger")
async def trigger_material_distillation(
    material_id: int,
    body: Optional[MaterialDistillationTriggerBody] = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Prioritize distilling a specific chapter (Priority 0) or kick off whole-book/exam distillation."""
    from sqlalchemy import select as sa_select
    from ..models.material import Chapter
    from ..services.material_service import MaterialService
    from app.services.coach_idle_digest_worker import trigger_idle_digest_wakeup
    from app.services.doc_role_service import effective_role
    from app.services.material_distillation_service import (
        content_hash as _trig_hash,
        queue_book_background_chapters,
        queue_chapter_distillation,
    )

    material = await get_owned_row(db, Material, material_id, int(current_user.id), not_found_detail="资料不存在")
    uid = int(current_user.id)
    target_chapter_id = body.chapter_id if body is not None else None
    queued_count = 0

    if target_chapter_id is not None:
        ch = await db.scalar(
            sa_select(Chapter).where(
                Chapter.id == int(target_chapter_id),
                Chapter.material_id == int(material.id),
            )
        )
        if ch is None:
            raise HTTPException(status_code=404, detail="章节不存在")
        ch_text = str(ch.content or "").strip()
        if ch.content_status == "scanned" and len(ch_text) < 40:
            raise HTTPException(status_code=400, detail="当前章节为纯扫描页，请先执行 OCR 提取文字")
        if len(ch_text) < 40 and ch.page_start is not None and ch.page_end is not None:
            try:
                service = MaterialService(db)
                hydrated = await service.ensure_chapter_content(int(material.id), int(ch.id), uid)
                ch_text = str(hydrated.get("content") or "").strip()
            except Exception:
                ch_text = str(ch.content or "").strip()
        s_hash = _trig_hash(ch_text) if len(ch_text) >= 40 else ""
        if await queue_chapter_distillation(
            db,
            uid,
            int(material.id),
            int(ch.id),
            source_hash_val=s_hash,
            priority=0,
            force_retry=True,
        ):
            queued_count += 1
        queued_count += await queue_book_background_chapters(
            db,
            uid,
            int(material.id),
            exclude_chapter_ids=(int(ch.id),),
            initial_delay_seconds=30,
            stagger_seconds=12,
        )
        await db.commit()
        trigger_idle_digest_wakeup("distill_chapter_trigger")
    elif effective_role(material) == "exam" and (material.content or "").strip():
        from app.services.exam_distillation_service import queue_exam_distillation
        if await queue_exam_distillation(
            db,
            uid,
            int(material.id),
            source_hash_val=_trig_hash(material.content),
        ):
            queued_count += 1
        await db.commit()
        trigger_idle_digest_wakeup("distill_exam_trigger")
    else:
        queued_count += await queue_book_background_chapters(
            db,
            uid,
            int(material.id),
            initial_delay_seconds=0,
            stagger_seconds=10,
            force_retry=True,
        )
        await db.commit()
        trigger_idle_digest_wakeup("distill_book_trigger")

    overview = await get_material_distillation_overview(material_id, db=db, current_user=current_user)
    return {
        **overview,
        "queued_count": queued_count,
    }


@router.get("/{material_id}/distillation/export-skill")
async def export_material_distillation_skill(
    material_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Export the material's silently distilled knowledge/playbook as a portable Agent Skills SKILL.md."""
    from fastapi.responses import PlainTextResponse
    from app.services.material_distillation_service import export_material_distillation_skill_md

    overview = await get_material_distillation_overview(material_id, db=db, current_user=current_user)
    if not overview["ready"]:
        # Kickstart priority background distillation so the user doesn't wait in vain.
        try:
            material = await get_owned_row(db, Material, material_id, int(current_user.id), not_found_detail="资料不存在")
            from app.services.coach_idle_digest_worker import trigger_idle_digest_wakeup
            from app.services.doc_role_service import effective_role
            from app.services.material_distillation_service import (
                content_hash as _exp_hash,
                queue_book_background_chapters,
            )
            if effective_role(material) == "exam" and (material.content or "").strip():
                from app.services.exam_distillation_service import queue_exam_distillation
                await queue_exam_distillation(
                    db, int(current_user.id), int(material.id),
                    source_hash_val=_exp_hash(material.content),
                )
            else:
                await queue_book_background_chapters(
                    db, int(current_user.id), int(material.id),
                    initial_delay_seconds=0, stagger_seconds=10,
                )
            await db.commit()
            trigger_idle_digest_wakeup("distill_export_kickstart")
        except Exception:
            await db.rollback()
        raise HTTPException(status_code=404, detail="已为你加入后台静默蒸馏队列，通常几十秒即可完成，请稍后再点导出")
    chapter_items = [
        {"chapter_id": c["chapter_id"], "status": c["status"], "concepts": (c.get("payload") or {}).get("concepts") or []}
        for c in overview["chapters"]
    ]
    md = export_material_distillation_skill_md(
        overview["title"],
        book_distill=overview["book"],
        document_distill=overview.get("document"),
        chapter_distills=chapter_items,
        exam_distill=overview["exam"],
    )
    return PlainTextResponse(
        content=md,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="material-{material_id}-SKILL.md"'},
    )
