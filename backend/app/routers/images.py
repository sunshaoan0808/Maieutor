"""图片上传路由"""
from __future__ import annotations

import asyncio
import html
import logging
import os
import re
import tempfile
import uuid
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from PIL import Image, UnidentifiedImageError

from app.config import settings
from app.utils.paths import ensure_data_dirs, get_user_images_dir
from app.auth import get_current_user
from app.models.user import User

router = APIRouter()
logger = logging.getLogger(__name__)

ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "gif", "webp", "bmp", "svg"}
MAX_SIZE = settings.IMAGE_UPLOAD_MAX_MB * 1024 * 1024
MAX_SVG_SIZE = 512 * 1024
MAX_SVG_ELEMENTS = 5000
MAX_BATCH_IMAGES = 20
_SVG_SIGNATURE_BYTES = 4096

_SVG_FORBIDDEN_ELEMENTS = frozenset({
    "script",
    "foreignobject",
    "iframe",
    "object",
    "embed",
    "applet",
    "base",
    "meta",
    "link",
    "audio",
    "video",
    "canvas",
    "form",
    "input",
    "button",
    "textarea",
    "select",
    "handler",
    "listener",
})
_SVG_URI_ATTRS = frozenset({"href", "src", "action", "formaction", "data", "poster"})
_SVG_SAFE_DATA_IMAGE_RE = re.compile(r"^data:image/(?:png|jpeg|jpg|gif|webp);base64,[a-z0-9+/=\s]+$", re.IGNORECASE)
_SVG_DANGEROUS_SCHEME_RE = re.compile(r"(?:javascript|vbscript)\s*:|data\s*:\s*text/html|data\s*:\s*image/svg", re.IGNORECASE)
_SVG_EXTERNAL_URL_RE = re.compile(r"(?:https?://|ftp://|file:|//)", re.IGNORECASE)
_SVG_CSS_EXTERNAL_URL_RE = re.compile(r"url\(\s*['\"]?\s*(?:https?://|ftp://|file:|//)", re.IGNORECASE)
_SVG_CSS_DANGEROUS_RE = re.compile(r"(?:javascript|vbscript)\s*:|data\s*:\s*text/html|data\s*:\s*image/svg|@import\b|expression\s*\(", re.IGNORECASE)


@dataclass
class _BatchUploadState:
    # The whole batch shares one image allowance, not one allowance per file.
    total: int = 0
    created_paths: list[Path] = field(default_factory=list)


def _validate_image_extension(file: UploadFile) -> str:
    """Validate extension and return it (lowercase, without dot)."""
    name = file.filename or ""
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"不支持的图片格式: .{ext}，允许: {', '.join(sorted(ALLOWED_EXTENSIONS))}",
        )
    return ext


def _xml_local_name(name: str) -> str:
    if "}" in name:
        return name.rsplit("}", 1)[-1].lower()
    if ":" in name:
        return name.rsplit(":", 1)[-1].lower()
    return name.lower()


def _detect_image_extension(data: bytes) -> str | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "webp"
    if data.startswith(b"BM"):
        return "bmp"
    head = data[:_SVG_SIGNATURE_BYTES]
    if head and b"\x00" not in head:
        text = head.decode("utf-8", errors="ignore").lstrip("\ufeff \t\r\n").lower()
        while text.startswith("<!--"):
            end = text.find("-->")
            if end == -1:
                break
            text = text[end + 3 :].lstrip(" \t\r\n")
        if (text.startswith("<svg") or text.startswith("<?xml")) and re.search(r"<svg(?=[\s>/])", text):
            return "svg"
    return None


async def _read_limited(
    file: UploadFile,
    max_size: int,
    error_detail: str | None = None,
) -> bytes:
    detail = error_detail or f"图片大小不能超过 {settings.IMAGE_UPLOAD_MAX_MB} MB"
    data = bytearray()
    total = 0
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if max_size > 0 and total > max_size:
            raise HTTPException(status_code=400, detail=detail)
        data.extend(chunk)
    return bytes(data)


def _validate_image_content(data: bytes) -> None:
    """Verify that image bytes can be parsed without accepting pixel bombs."""
    try:
        with Image.open(BytesIO(data)) as image:
            width, height = image.size
            if width < 1 or height < 1 or width * height > settings.MAX_IMAGE_PIXELS:
                raise HTTPException(status_code=400, detail="图片像素尺寸超过限制")
            image.verify()
    except HTTPException:
        raise
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="文件内容不是可用图片") from exc


def _validate_svg_content(data: bytes) -> None:
    """Strictly validate uploaded SVG bytes against XSS, XXE, and external resource loading."""
    if not data or len(data) > MAX_SVG_SIZE:
        raise HTTPException(status_code=400, detail="SVG 图片大小不能超过 512 KB")
    if b"\x00" in data:
        raise HTTPException(status_code=400, detail="SVG 文件包含非法字节")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=400, detail="SVG 文件必须是有效的 UTF-8 编码") from exc

    # Reject DTD / entity declarations and xml-stylesheet BEFORE XML parsing (XXE / billion-laughs protection).
    if re.search(r"<!\s*(?:doctype|entity)\b", text, re.IGNORECASE):
        raise HTTPException(status_code=400, detail="SVG 不允许包含 DOCTYPE 或 ENTITY 声明")
    if re.search(r"<\?\s*xml-stylesheet\b", text, re.IGNORECASE):
        raise HTTPException(status_code=400, detail="SVG 不允许包含外部样式表指令")

    try:
        root = ET.fromstring(text.lstrip("\ufeff"))
    except ET.ParseError as exc:
        raise HTTPException(status_code=400, detail="SVG 文件格式无效") from exc

    if _xml_local_name(root.tag) != "svg":
        raise HTTPException(status_code=400, detail="SVG 根节点必须是 <svg>")

    elem_count = 0
    for elem in root.iter():
        elem_count += 1
        if elem_count > MAX_SVG_ELEMENTS:
            raise HTTPException(status_code=400, detail="SVG 元素数量超过安全限制")
        tag = _xml_local_name(elem.tag)
        if tag in _SVG_FORBIDDEN_ELEMENTS:
            raise HTTPException(status_code=400, detail=f"SVG 不允许包含 <{tag}> 元素")
        if tag == "style" and elem.text:
            compact_css = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]+", "", elem.text)
            if _SVG_CSS_DANGEROUS_RE.search(compact_css) or _SVG_CSS_EXTERNAL_URL_RE.search(compact_css):
                raise HTTPException(status_code=400, detail="SVG 样式包含不安全的内容或外链")

        for raw_attr, raw_val in elem.attrib.items():
            attr = _xml_local_name(raw_attr)
            val = raw_val or ""
            compact = re.sub(r"[\x00-\x20]+", "", val)
            lowered_compact = compact.lower()
            if attr.startswith("on"):
                raise HTTPException(status_code=400, detail="SVG 不允许包含事件处理属性")
            if attr == "attributename" and (
                lowered_compact.startswith("on") or lowered_compact in {"href", "xlink:href", "src"}
            ):
                raise HTTPException(status_code=400, detail="SVG 动画不允许修改事件或链接属性")
            if attr in _SVG_URI_ATTRS:
                if _SVG_DANGEROUS_SCHEME_RE.search(compact):
                    raise HTTPException(status_code=400, detail="SVG 包含不安全的链接协议")
                if _SVG_EXTERNAL_URL_RE.search(compact):
                    raise HTTPException(status_code=400, detail="SVG 必须自包含，不允许外部 URL")
                if compact and not compact.startswith("#") and not _SVG_SAFE_DATA_IMAGE_RE.match(compact):
                    raise HTTPException(status_code=400, detail="SVG 链接仅支持内部引用或安全图片数据")
            elif attr == "style":
                cleaned_style = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]+", "", val)
                if _SVG_CSS_DANGEROUS_RE.search(cleaned_style) or _SVG_CSS_EXTERNAL_URL_RE.search(cleaned_style):
                    raise HTTPException(status_code=400, detail="SVG 内联样式包含不安全的内容或外链")
            else:
                if _SVG_DANGEROUS_SCHEME_RE.search(compact) or _SVG_CSS_EXTERNAL_URL_RE.search(val):
                    raise HTTPException(status_code=400, detail="SVG 属性包含不安全的内容或外链")


def _validate_svg_path(path: Path) -> None:
    _validate_svg_content(path.read_bytes())


def _validate_image_path(path: Path) -> None:
    try:
        with Image.open(path) as image:
            width, height = image.size
            if width < 1 or height < 1 or width * height > settings.MAX_IMAGE_PIXELS:
                raise HTTPException(status_code=400, detail="图片像素尺寸超过限制")
            image.verify()
    except HTTPException:
        raise
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="文件内容不是可用图片") from exc


async def _save_image(
    file: UploadFile,
    user_id: int,
    max_size: int = MAX_SIZE,
    *,
    batch: _BatchUploadState | None = None,
    filename_prefix: str = "",
) -> dict:
    ext = _validate_image_extension(file)
    content_type = (file.content_type or "").lower()
    if content_type and not content_type.startswith("image/"):
        raise HTTPException(status_code=400, detail="上传内容类型必须是图片")
    ensure_data_dirs()
    dest_dir = get_user_images_dir(user_id)
    dest_dir.mkdir(parents=True, exist_ok=True)
    temp_path: Path | None = None
    total = 0
    signature = bytearray()
    effective_max_size = (
        min(max_size, MAX_SVG_SIZE)
        if (ext == "svg" and max_size > 0)
        else (MAX_SVG_SIZE if ext == "svg" else max_size)
    )
    size_error_detail = (
        "SVG 图片大小不能超过 512 KB"
        if ext == "svg"
        else f"图片大小不能超过 {settings.IMAGE_UPLOAD_MAX_MB} MB"
    )
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", prefix=".upload-", suffix=".tmp", dir=dest_dir, delete=False
        ) as temp_file:
            temp_path = Path(temp_file.name)
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if batch is not None:
                    batch.total += len(chunk)
                    if MAX_SIZE > 0 and batch.total > MAX_SIZE:
                        raise HTTPException(status_code=400, detail=f"批量图片总大小不能超过 {settings.IMAGE_UPLOAD_MAX_MB} MB")
                if effective_max_size > 0 and total > effective_max_size:
                    raise HTTPException(status_code=400, detail=size_error_detail)
                if len(signature) < _SVG_SIGNATURE_BYTES:
                    signature.extend(chunk[: _SVG_SIGNATURE_BYTES - len(signature)])
                temp_file.write(chunk)

        detected_ext = _detect_image_extension(bytes(signature))
        if detected_ext is None:
            raise HTTPException(status_code=400, detail="文件内容不是有效图片")
        if ext in {"jpg", "jpeg"}:
            ext = "jpg"
        if detected_ext != ext:
            raise HTTPException(status_code=400, detail="图片扩展名与实际文件内容不一致")
        if ext == "svg":
            await asyncio.to_thread(_validate_svg_path, temp_path)
        else:
            await asyncio.to_thread(_validate_image_path, temp_path)
        filename = f"{filename_prefix}{uuid.uuid4().hex}.{ext}"
        dest = dest_dir / filename
        # Metadata-only rename and bookkeeping must not be separated by an
        # await: cancellation must not leave an untracked published file.
        os.replace(temp_path, dest)
        if batch is not None:
            batch.created_paths.append(dest)
        temp_path = None
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)

    url = f"/api/uploads/images/{user_id}/{filename}"
    original = file.filename or filename
    safe_alt = html.escape(original.replace("\r", " ").replace("\n", " "), quote=False)
    safe_alt = (
        safe_alt.replace("\\", "\\\\")
        .replace("[", "\\[")
        .replace("]", "\\]")
        .replace("(", "\\(")
        .replace(")", "\\)")
    )
    return {
        "url": url,
        "filename": filename,
        "original_name": original,
        "markdown": f"![{safe_alt}]({url})",
    }


@router.post("/upload")
async def upload_image(
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
):
    """上传单张图片，返回 URL 和 Markdown 片段。"""
    return await _save_image(file, int(current_user.id))


@router.post("/upload-background")
async def upload_background_image(
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
):
    """上传自定义背景图，使用与普通图片相同的安全限制并标记背景前缀避免被孤儿图 GC 清理。"""
    return await _save_image(file, int(current_user.id), filename_prefix="bg_")


@router.post("/upload-batch")
async def upload_images_batch(
    files: list[UploadFile] = File(...),
    current_user: User = Depends(get_current_user),
):
    """批量上传图片。"""
    if not files or len(files) > MAX_BATCH_IMAGES:
        raise HTTPException(status_code=400, detail=f"每批图片数量必须为 1 到 {MAX_BATCH_IMAGES} 张")
    results = []
    user_id = int(current_user.id)
    batch = _BatchUploadState()
    try:
        for f in files:
            results.append(await _save_image(f, user_id, batch=batch))
    except BaseException:
        # Include cancellation and I/O errors, not just validation failures.
        # Only paths published by this request are eligible for compensation.
        for path in batch.created_paths:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                # Attempt every compensation, and leave a precise operational
                # trail if the filesystem itself refuses deletion.
                logger.exception("Failed to compensate image batch file: %s", path)
        raise
    return results
