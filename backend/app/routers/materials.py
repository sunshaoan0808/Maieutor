"""资料管理路由"""
import asyncio
import logging
from pathlib import Path, PurePosixPath
import tempfile
import zipfile

logger = logging.getLogger(__name__)
from fastapi import APIRouter, Depends, UploadFile, File, Form, HTTPException
from fastapi.responses import FileResponse
from sqlalchemy import or_
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Any, List, Optional
from pydantic import BaseModel, Field, model_validator
import hashlib
import uuid

from ..database import get_db
from ..services.material_service import get_material_service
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


from ..utils.file_extract import TEXT_LIKE_EXTENSIONS

router = APIRouter()

ALLOWED_EXTENSIONS = {'.pdf', '.docx', '.pptx', '.epub'} | set(TEXT_LIKE_EXTENSIONS)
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
}
for _ext in TEXT_LIKE_EXTENSIONS:
    ALLOWED_CONTENT_TYPES[_ext] = _GENERIC_TEXT_CONTENT_TYPES
MAX_FILE_SIZE = max(1, int(settings.MATERIAL_UPLOAD_MAX_MB)) * 1024 * 1024
MAX_DOCX_UNCOMPRESSED_SIZE = max(1, int(settings.MATERIAL_ARCHIVE_MAX_UNCOMPRESSED_MB)) * 1024 * 1024
MAX_ZIP_IMPORT_FILES = 150
MAX_ZIP_IMPORT_TOTAL_BYTES = min(MAX_FILE_SIZE * 2, 300 * 1024 * 1024)
IMAGE_ASSET_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg"}
IMAGE_ASSET_MEDIA_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
}
MAX_IMAGE_ASSET_BYTES = 15 * 1024 * 1024
MAX_ZIP_IMAGE_ASSETS = 300


def _safe_asset_rel_path(raw: str) -> Optional[PurePosixPath]:
    cleaned = (raw or "").replace("\\", "/").strip()
    if not cleaned:
        return None
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    cleaned = cleaned.lstrip("/")
    if not cleaned or cleaned.startswith("/") or ":" in cleaned.split("/")[0]:
        return None
    posix = PurePosixPath(cleaned)
    parts = [p for p in posix.parts if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts):
        return None
    if posix.suffix.lower() not in IMAGE_ASSET_EXTENSIONS:
        return None
    return PurePosixPath(*parts)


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
    expected = "jpg" if suffix in {".jpg", ".jpeg"} else suffix.lstrip(".")
    if _detect_image_extension(data) != expected:
        raise HTTPException(400, "图片扩展名与实际文件内容不一致")
    _validate_image_content(data)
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
}


class MaterialResponse(BaseModel):
    """资料响应模型"""
    id: int
    title: str
    file_path: Optional[str] = None
    file_type: Optional[str] = None
    content: Optional[str] = None
    content_status: Optional[str] = None
    created_at: str
    updated_at: str
    project_ids: Optional[List[int]] = None
    retrieval_projection: Optional[dict[str, Any]] = None
    knowledge_extraction: Optional[dict[str, Any]] = None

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


class MaterialChapterResponse(BaseModel):
    """Stable chapter contract used by goal planning and frontend selectors."""

    id: int
    title: str
    parent_id: Optional[int] = None
    order_index: Optional[int] = None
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
        content_status=str(content_status) if content_status is not None else None,
        created_at=to_utc_iso(created_at or material.created_at),
        updated_at=to_utc_iso(updated_at or material.updated_at),
        project_ids=project_ids or [],
        retrieval_projection=retrieval_projection,
        knowledge_extraction=knowledge_extraction,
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
    title: str
    content: Optional[str] = None


class MaterialUpdate(BaseModel):
    """Partial canonical-material updates trigger a versioned projection refresh."""

    title: Optional[str] = Field(default=None, min_length=1, max_length=200)
    content: Optional[str] = None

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


def _validate_material_file_signature(file_path: Path, extension: str) -> None:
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
        elif extension in TEXT_LIKE_EXTENSIONS:
            with file_path.open("rb") as source:
                sample = source.read(8192)
            if b"\x00" in sample:
                raise HTTPException(status_code=400, detail="文本资料包含不支持的二进制内容")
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
                                assets.append({"parts": list(parts), "bytes": img_bytes})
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
        projection = await material_service.projections.get_projection(uid, mat_id)
        response = _build_material_response(
            material,
            project_ids=[],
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
    file: UploadFile = File(...),
    sync_to_rag: bool = Form(True),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """安全解压 ZIP 压缩包并批量导入其中的学习资料（PDF/DOCX/MD/TXT）。"""
    ensure_data_dirs()
    upload_dir = get_uploads_dir()
    original_name = Path(file.filename or "").name
    if Path(original_name).suffix.lower() != ".zip":
        raise HTTPException(status_code=400, detail="仅支持上传 .zip 压缩包")

    tmp_archive = Path(tempfile.mkstemp(prefix="mx_zip_", suffix=".zip")[1])
    try:
        await asyncio.to_thread(_save_upload_with_hash, file, tmp_archive, MAX_FILE_SIZE)
        extracted, skipped, total_entries, archive_assets = await asyncio.to_thread(
            _extract_archive_entries_safely, tmp_archive, upload_dir
        )
    finally:
        tmp_archive.unlink(missing_ok=True)

    uploaded: list[MaterialUploadResponse] = []
    failed: list[MaterialArchiveSkippedItem] = []
    md_entries: list[tuple[int, list[str]]] = []
    for item in extracted:
        try:
            res = await _ingest_saved_material(
                db,
                current_user,
                abs_file_path=item["abs_path"],
                file_extension=item["ext"],
                file_hash=item["file_hash"],
                title=item["title"],
                sync_to_rag=sync_to_rag,
            )
            uploaded.append(res)
            if item["ext"] in (".md", ".markdown", ".html", ".htm"):
                md_entries.append((int(res.id), item.get("parts") or []))
        except HTTPException as exc:
            item["abs_path"].unlink(missing_ok=True)
            failed.append(MaterialArchiveSkippedItem(filename=item["filename"], reason=str(exc.detail)))
        except Exception as exc:
            item["abs_path"].unlink(missing_ok=True)
            failed.append(MaterialArchiveSkippedItem(filename=item["filename"], reason=redact_sensitive_text(exc)))

    if archive_assets and md_entries:
        def _write_archive_assets():
            for mat_id, md_parts in md_entries:
                md_dir = md_parts[:-1]
                for asset in archive_assets:
                    a_parts = asset["parts"]
                    raw_candidates = ["/".join(a_parts)]
                    if md_dir and len(a_parts) > len(md_dir) and a_parts[:len(md_dir)] == md_dir:
                        raw_candidates.append("/".join(a_parts[len(md_dir):]))
                    elif len(a_parts) > 1:
                        raw_candidates.append("/".join(a_parts[1:]))
                    for cand in set(raw_candidates):
                        safe_rel = _safe_asset_rel_path(cand)
                        if safe_rel is not None:
                            _save_material_asset_bytes(mat_id, safe_rel, asset["bytes"])
        await asyncio.to_thread(_write_archive_assets)

    return MaterialArchiveUploadResponse(
        uploaded=uploaded,
        skipped=skipped,
        failed=failed,
        total_entries=total_entries,
    )


@router.post("/upload", response_model=MaterialUploadResponse)
async def upload_material(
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
        await asyncio.to_thread(_validate_material_file_signature, abs_file_path, file_extension)
    except HTTPException:
        abs_file_path.unlink(missing_ok=True)
        raise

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
    try:
        material = await material_service.create_material(
            title=material_data.title,
            content=material_data.content,
            sync_to_rag=True,
            user_id=uid,
        )
        mat_id = int(material.id)
        projection = await material_service.projections.get_projection(uid, mat_id)
        return _build_material_response(
            material,
            project_ids=[],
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
    skip: int = 0,
    limit: int = 100,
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
    top_k: int = 8,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """在资料库中进行语义检索（可按项目过滤）。"""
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
    return [
        MaterialSearchResponse(
            material_id=int(hit.source_id),
            title=str(hit.title),
            score=float(hit.score),
            text=str(hit.excerpt),
        )
        for hit in hits
    ]


@router.get("/{material_id}/chapters", response_model=List[MaterialChapterResponse])
async def list_material_chapters(
    material_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """List chapters owned through the canonical material boundary."""
    await get_owned_row(
        db,
        Material,
        material_id,
        int(current_user.id),
        not_found_detail="资料不存在",
    )
    from sqlalchemy import select as sa_select
    from app.models.material import Chapter

    result = await db.execute(
        sa_select(Chapter)
        .where(Chapter.material_id == material_id)
        .order_by(Chapter.order_index.asc(), Chapter.id.asc())
    )
    chapters = list(result.scalars().all())
    from app.services.chapter_mastery_service import get_chapter_masteries
    projections = await get_chapter_masteries(
        db, int(current_user.id), [chapter.id for chapter in chapters], include_concepts=True)
    # Do not mutate ORM legacy columns while serializing a pure read endpoint.
    return [{
        "id": chapter.id, "title": chapter.title, "parent_id": chapter.parent_id,
        "order_index": chapter.order_index,
        "mastery_level": projections[chapter.id]["estimate"],
        "mastery_projection": projections[chapter.id],
    } for chapter in chapters]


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

    media_type = INLINE_MEDIA_TYPES.get(ext, "application/octet-stream")
    return FileResponse(
        path=resolved,
        media_type=media_type,
        headers={
            "Content-Disposition": "inline",
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )


@router.post("/{material_id}/assets")
async def upload_material_asset(
    material_id: int,
    relative_path: str = Form(...),
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """为 Markdown 等资料上传伴随图片资源（用于渲染相对路径配图）。"""
    await get_owned_row(db, Material, material_id, int(current_user.id), not_found_detail="资料不存在")
    safe_rel = _safe_asset_rel_path(relative_path or (file.filename or ""))
    if safe_rel is None:
        raise HTTPException(status_code=400, detail="不支持的图片路径或格式")
    data = await file.read(MAX_IMAGE_ASSET_BYTES + 1)
    if not data or len(data) > MAX_IMAGE_ASSET_BYTES:
        raise HTTPException(status_code=400, detail="图片为空或超过 15MB 限制")
    await asyncio.to_thread(_validate_material_asset, data, safe_rel.suffix.lower())
    ensure_data_dirs()
    await asyncio.to_thread(_save_material_asset_bytes, material_id, safe_rel, data)
    return {"ok": True, "path": safe_rel.as_posix()}


@router.get("/{material_id}/assets/{asset_path:path}")
async def get_material_asset(
    material_id: int,
    asset_path: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """安全返回资料对应的相对路径配图。"""
    await get_owned_row(db, Material, material_id, int(current_user.id), not_found_detail="资料不存在")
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
        # Fallback: match by basename within this material's own asset directory
        # (handles `../images/fig.svg` references cleanly).
        name = safe_rel.name
        found = next((p for p in base.rglob("*") if p.name == name and p.is_file()), None)
        if found is None:
            raise HTTPException(status_code=404, detail="图片资源不存在")
        target = found.resolve()
        try:
            target.relative_to(base)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail="图片资源不存在") from exc
    ext = target.suffix.lower()
    media_type = IMAGE_ASSET_MEDIA_TYPES.get(ext, "application/octet-stream")
    headers = {
        "Content-Disposition": "inline",
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, max-age=3600",
    }
    if ext == ".svg":
        headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
    return FileResponse(path=target, media_type=media_type, headers=headers)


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
