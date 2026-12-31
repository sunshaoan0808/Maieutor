"""Pure helper functions and constants for material upload/validation/archive processing.

These utilities have no FastAPI Depends, no DB access, and no side effects beyond
raising HTTPException on invalid input.  They are factored out of
`app.routers.materials` to keep the router focused on endpoints.
"""
import codecs
import hashlib
import json
import logging
import os
import tempfile
import uuid
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any, List, Optional

from fastapi import HTTPException, UploadFile

from app.config import settings
from app.models.material import Material
from app.utils.error_safety import redact_sensitive_text
from app.utils.file_extract import TEXT_LIKE_EXTENSIONS
from app.i18n import t

logger = logging.getLogger(__name__)

_WEBP_SOURCE_EXTS = {".png", ".jpg", ".jpeg"}
_WEBP_MIN_BYTES = 20 * 1024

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


def _safe_asset_rel_path(raw: str) -> Optional[PurePosixPath]:
    from app.services.material_image_service import normalize_asset_rel_path
    normalized = normalize_asset_rel_path(raw)
    return PurePosixPath(normalized) if normalized else None


def _material_assets_dir(material_id: int, *, create: bool = False) -> Path:
    from app.utils.paths import get_uploads_dir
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
    from app.routers.images import _detect_image_extension, _validate_image_content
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
        from app.routers.images import _detect_image_extension
        with path.open("rb") as stream:
            detected = _detect_image_extension(stream.read(32))
        return IMAGE_ASSET_MEDIA_TYPES.get(f".{detected}", fallback)
    return fallback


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
) -> tuple[list[dict[str, Any]], list[Any], int, list[dict[str, Any]]]:
    """Validate and extract allowed material files (plus companion image assets) from a ZIP archive safely."""
    from app.routers.materials import MaterialArchiveSkippedItem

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