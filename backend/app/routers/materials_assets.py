"""资料文件 / 资产 / 课程插图路由（自 materials.py 拆出，切片 2：纯搬移，行为零变更）。"""
import logging
import asyncio
import hashlib
import os
import uuid
from app.i18n import request_locale, t
from fastapi import Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response
from pathlib import Path, PurePosixPath
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Optional
from ..auth import get_current_user
from ..database import get_db
from ..models.material import Material
from ..models.user import User
from ..services.material_upload_helpers import ALLOWED_EXTENSIONS, IMAGE_ASSET_EXTENSIONS, IMAGE_ASSET_MEDIA_TYPES, INLINE_MEDIA_TYPES, MAX_IMAGE_ASSET_BYTES, _actual_image_media_type, _format_size_limit, _material_assets_dir, _safe_asset_rel_path, _save_material_asset_bytes, _validate_material_asset
from ..utils.ownership import get_owned_row
from ..utils.paths import ensure_data_dirs, from_repo_relative, get_uploads_dir

_WEBP_SOURCE_EXTS = {".png", ".jpg", ".jpeg"}
_WEBP_MIN_BYTES = 20 * 1024

logger = logging.getLogger(__name__)

from fastapi import APIRouter

router = APIRouter()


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


@router.get("/{material_id}/preview-pdf")
async def get_material_preview_pdf(
    material_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """返回资料的原版排版 PDF 预览（PDF 返回原件；Word/PPT 由无头 LibreOffice 转出并缓存）。"""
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
    headers = {
        "Content-Disposition": "inline",
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private, max-age=300",
    }
    if ext == ".pdf":
        return FileResponse(path=resolved, media_type="application/pdf", headers=headers)
    if ext not in (".docx", ".pptx"):
        raise HTTPException(status_code=404, detail="当前文件类型无需 PDF 原版预览")

    from app.services.material_service import material_assets_path
    from app.utils.docx_rich_extract import ensure_office_preview_pdf

    preview_pdf = await asyncio.to_thread(
        ensure_office_preview_pdf,
        resolved,
        material_assets_path(int(material.id)),
    )
    if preview_pdf is None or not preview_pdf.is_file():
        raise HTTPException(status_code=404, detail="原版排版预览暂不可用，请切换提取文本阅读")
    return FileResponse(path=preview_pdf, media_type="application/pdf", headers=headers)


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
