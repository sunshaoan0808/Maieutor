"""Owner-scoped image discovery, safe resolution and bounded vision rendering.

No function fetches remote images. All filesystem reads stay inside uploads.
"""
from __future__ import annotations

import asyncio
import base64
import io
import math
import re
import warnings
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

from PIL import Image
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.material import Material
from app.utils.paths import from_repo_relative, get_uploads_dir

IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg"})
_MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
         ".gif": "image/gif", ".webp": "image/webp", ".svg": "image/svg+xml"}
_REF = re.compile(r'!\[\[(?P<wiki>[^\]\n]+)\]\]|!\[(?P<alt>(?:\\.|[^\]\\])*)\]\(\s*(?:<(?P<angle>[^>\n]+)>|(?P<target>(?:\\.|[^()\s]|\([^()\n]*\))+))(?:\s+["\'][^"\']*["\'])?\s*\)')
_LINK_REF = re.compile(r'(?<!!)\[(?P<alt>(?:\\.|[^\]\\])*)\]\(\s*(?:<(?P<angle>[^>\n]+)>|(?P<target>(?:\\.|[^()\s]|\([^()\n]*\))+))(?:\s+["\'][^"\']*["\'])?\s*\)')


def normalize_asset_rel_path(raw: str) -> str | None:
    """Decode a local image path, resolving internal parents without root escape."""
    if "\x00" in str(raw):
        return None
    try:
        cleaned = unquote(str(raw).split("?", 1)[0].split("#", 1)[0], errors="strict")
    except (UnicodeError, ValueError):
        return None
    cleaned = cleaned.replace("\\", "/").strip()
    if not cleaned or "\x00" in cleaned or ":" in cleaned:
        return None
    parts: list[str] = []
    for part in cleaned.lstrip("/").split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if not parts:
                return None
            parts.pop()
        else:
            parts.append(part)
    result = "/".join(parts)
    return result if result and Path(result).suffix.lower() in IMAGE_EXTENSIONS else None


def material_image_url(material_id: int, asset_path: str | None = None) -> str:
    """Return an authenticated same-origin image URL."""
    if not asset_path or asset_path == "__file__":
        return f"/api/materials/{int(material_id)}/file"
    return f"/api/materials/{int(material_id)}/assets/" + "/".join(
        quote(p, safe="") for p in asset_path.split("/"))


def _text_regions(text: str):
    """Yield spans outside backtick/tilde fenced code blocks."""
    start = offset = 0
    fence = None
    for line in text.splitlines(keepends=True):
        match = re.match(r" {0,3}(`{3,}|~{3,})", line)
        if match and fence is None:
            yield start, offset
            fence = match.group(1)
        elif match and fence and match.group(1)[0] == fence[0] and len(match.group(1)) >= len(fence):
            fence = None
            start = offset + len(line)
        offset += len(line)
    if fence is None:
        yield start, len(text)


def _ref_values(match):
    if match.group("wiki") is not None:
        target, _, alt = match.group("wiki").partition("|")
        return target.strip(), alt.strip()
    return (match.group("angle") or match.group("target") or "").strip(), match.group("alt") or ""


def extract_markdown_image_refs(text: str) -> list[dict]:
    """Extract Markdown and Obsidian images, with nearby prose for retrieval."""
    refs = []
    for start, end in _text_regions(text or ""):
        for match in _REF.finditer(text, start, end):
            target, alt = _ref_values(match)
            refs.append({"raw_target": target, "alt": alt,
                         "context_snippet": text[max(start, match.start()-160):min(end, match.end()+160)].strip()})
    return refs


def _reference_path(target: str) -> str | None:
    try:
        scheme = urlsplit(target).scheme
    except ValueError:
        return None
    if scheme or target.startswith("/api/"):
        return None
    # Web exports commonly reference a sibling directory outside the export root.
    target = unquote(target)
    while target.startswith("../"):
        target = target[3:]
    return normalize_asset_rel_path(target)


def rewrite_material_image_links(material_id: int, text: str) -> str:
    """Rewrite local links only; fenced examples and external URLs remain intact."""
    edits = []
    for start, end in _text_regions(text or ""):
        for match in _REF.finditer(text, start, end):
            target, alt = _ref_values(match)
            path = _reference_path(target)
            if path:
                edits.append((match.start(), match.end(), f"![{alt}]({material_image_url(material_id, path)})"))
        for match in _LINK_REF.finditer(text, start, end):
            target = (match.group('angle') or match.group('target') or '').strip()
            if target.startswith(('/', '#')):
                continue
            path = _reference_path(target)
            if path:
                edits.append((match.start(), match.end(),
                              f"[{match.group('alt')}]({material_image_url(material_id, path)})"))
    for start, end, replacement in sorted(edits, reverse=True):
        text = text[:start] + replacement + text[end:]
    return text


def _verified(path: Path) -> Path | None:
    try:
        resolved = path.resolve()
        if resolved.is_relative_to(get_uploads_dir().resolve()) and resolved.is_file() and resolved.suffix.lower() in IMAGE_EXTENSIONS:
            return resolved
    except (OSError, ValueError, RuntimeError):
        pass
    return None


async def resolve_material_image_path(
    db: AsyncSession, *, user_id: int, material_id: int, asset_path: str = "__file__",
) -> tuple[Material, Path, str] | None:
    """Resolve exact, basename or owner-only standalone fallback images safely."""
    material = await db.scalar(select(Material).where(Material.id == material_id, Material.user_id == user_id))
    if material is None:
        return None
    if asset_path == "__file__":
        if (material.file_type or "").lower().lstrip(".") not in {e[1:] for e in IMAGE_EXTENSIONS}:
            return None
        path = _verified(from_repo_relative(material.file_path)) if material.file_path else None
        return (material, path, material_image_url(material_id)) if path else None
    normalized = normalize_asset_rel_path(asset_path)
    if not normalized:
        return None
    from app.services.material_service import material_assets_path
    try:
        base = material_assets_path(material_id)
        path = _verified(base / normalized)
        if path and not path.is_relative_to(base.resolve()):
            return None
        if not path:
            for candidate in sorted(base.rglob("*")):
                if candidate.name == Path(normalized).name:
                    checked = _verified(candidate)
                    if checked and checked.is_relative_to(base.resolve()):
                        path = checked
                        break
        if path:
            return material, path, material_image_url(material_id, path.relative_to(base.resolve()).as_posix())
    except (ValueError, OSError):
        return None
    # Reuse the existing ranked fallback resolver, which restricts both owner and root.
    from app.routers.materials import _resolve_user_image_material_fallback
    from pathlib import PurePosixPath
    path = await _resolve_user_image_material_fallback(
        db, user_id=user_id, doc_title=material.title, safe_rel=PurePosixPath(normalized))
    return (material, path, material_image_url(material_id, normalized)) if path else None


def _open_image(path: Path) -> Image.Image:
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        with Image.open(path) as image:
            from app.config import settings
            if image.width * image.height > settings.MAX_IMAGE_PIXELS:
                raise ValueError("Image exceeds pixel limit")
            image.load()
            return image.copy()


def _encode(image: Image.Image, max_edge: int, *, compact: bool = False) -> tuple[bytes, str, tuple[int, int]]:
    if max_edge < 1:
        raise ValueError("max_edge must be positive")
    image.thumbnail((max_edge, max_edge))
    if image.mode not in ("RGB", "RGBA", "L", "LA", "P"):
        image = image.convert("RGB")
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    media = "image/png"
    if compact and buf.tell() > 900 * 1024 and "A" not in image.getbands() and "transparency" not in image.info:
        buf = io.BytesIO()
        image.convert("RGB").save(buf, format="JPEG", quality=85)
        media = "image/jpeg"
    return buf.getvalue(), media, image.size


def _crop(image: Image.Image, bbox: tuple[float, float, float, float]) -> Image.Image:
    if len(bbox) != 4 or not all(math.isfinite(v) and 0 <= v <= 1 for v in bbox):
        raise ValueError("bbox must contain finite normalized coordinates")
    x, y, w, h = bbox
    if w <= 0 or h <= 0 or x >= 1 or y >= 1 or min(image.size) < 4:
        raise ValueError("empty or too small crop")
    iw, ih = image.size
    left, top = min(int(x*iw), iw-4), min(int(y*ih), ih-4)
    right = min(iw, max(left+4, math.ceil(min(1, x+w)*iw)))
    bottom = min(ih, max(top+4, math.ceil(min(1, y+h)*ih)))
    return image.crop((left, top, right, bottom))


def crop_material_image_bytes(image_path: Path, *, bbox: tuple[float, float, float, float],
                              max_edge: int = 1600) -> tuple[bytes, str, tuple[int, int]]:
    """Crop normalized bounds, clamping the far edge, and render a bounded PNG."""
    try:
        return _encode(_crop(_open_image(image_path), bbox), max_edge)
    except Exception as exc:
        raise ValueError("Invalid bbox or unreadable raster image") from exc


def _dimensions(path: Path, include: bool) -> tuple[int | None, int | None, str]:
    media = _MIME.get(path.suffix.lower(), "application/octet-stream")
    if path.suffix.lower() != ".svg":
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", Image.DecompressionBombWarning)
                with Image.open(path) as image:
                    media = Image.MIME.get(image.format, media)
                    return (*image.size, media) if include else (None, None, media)
        except Exception:
            pass
    return None, None, media


async def list_material_images(db: AsyncSession, *, user_id: int, material_id: int,
                               include_dimensions: bool = True) -> list[dict]:
    """Combine prose references, extracted PDF figures and unreferenced companions."""
    material = await db.scalar(select(Material).where(Material.id == material_id, Material.user_id == user_id))
    if material is None:
        return []
    entries, seen = [], set()

    async def add(asset: str, alt: str, context: str, source: str):
        resolved = await resolve_material_image_path(db, user_id=user_id, material_id=material_id, asset_path=asset)
        if not resolved:
            return
        _, path, url = resolved
        if url in seen:
            return
        seen.add(url)
        canonical = asset
        if "/assets/" in url:
            canonical = unquote(url.split("/assets/", 1)[1])
        if asset != "__file__" and "material_assets" not in path.parts:
            source = "fallback_material"
        if canonical.startswith("pdf_images/"):
            source = "pdf_image"
        elif canonical.startswith("docx_images/"):
            source = "docx_image"
        width, height, media = await asyncio.to_thread(_dimensions, path, include_dimensions)
        entries.append({"material_id": material_id, "material_title": material.title,
                        "asset_path": canonical, "url": url, "alt": alt,
                        "filename": (material.title.split(" / ")[-1]
                                     if asset == "__file__" and Path(material.title).suffix.lower() in IMAGE_EXTENSIONS
                                     else path.name if asset == "__file__" else Path(canonical).name),
                        "width": width, "height": height, "media_type": media,
                        "source": source, "context_snippet": context})

    if (material.file_type or "").lower().lstrip(".") in {e[1:] for e in IMAGE_EXTENSIONS}:
        await add("__file__", material.title, "", "standalone_image")
        return entries
    for ref in extract_markdown_image_refs(material.content or ""):
        target = ref["raw_target"]
        own_prefix = f"/api/materials/{material_id}/assets/"
        asset = (normalize_asset_rel_path(target[len(own_prefix):])
                 if target.startswith(own_prefix) else _reference_path(target))
        if asset:
            await add(asset, ref["alt"], ref["context_snippet"], "markdown_asset")
    from app.services.material_service import material_assets_path
    try:
        base = material_assets_path(material_id)
        for path in sorted(base.rglob("*")):
            if path.suffix.lower() in IMAGE_EXTENSIONS and path.is_file():
                await add(path.relative_to(base).as_posix(), "", "", "companion_asset")
    except (ValueError, OSError):
        pass
    return entries


async def search_material_images(db: AsyncSession, *, user_id: int, query: str | None = None,
                                 material_ids: list[int] | None = None, limit: int = 20) -> list[dict]:
    """Search at most the user's recent thirty documents unless IDs are supplied."""
    stmt = select(Material).where(Material.user_id == user_id).order_by(Material.updated_at.desc(), Material.id.desc())
    if material_ids is not None:
        stmt = stmt.where(Material.id.in_(material_ids))
    else:
        stmt = stmt.limit(30)
    materials = (await db.execute(stmt)).scalars().all()
    ranked = []
    tokens = (query or "").lower().split()
    for material in materials:
        for entry in await list_material_images(db, user_id=user_id, material_id=material.id):
            haystack = " ".join(str(entry.get(k, "")) for k in
                                ("material_title", "filename", "alt", "asset_path", "context_snippet")).lower()
            score = sum(token in haystack for token in tokens)
            if not tokens or score:
                ranked.append((score, entry))
    ranked.sort(key=lambda pair: pair[0], reverse=True)
    return [entry for _, entry in ranked[:max(0, limit)]]


async def load_material_image_for_vision(db: AsyncSession, *, user_id: int, material_id: int,
                                         asset_path: str = "__file__",
                                         crop: tuple[float, float, float, float] | None = None,
                                         max_edge: int = 1600) -> dict:
    """Load a local owned image without ever passing an arbitrary file path to AI."""
    resolved = await resolve_material_image_path(db, user_id=user_id, material_id=material_id, asset_path=asset_path)
    if not resolved:
        raise ValueError("Image not found")
    material, path, url = resolved
    result = {"material_id": material_id, "material_title": material.title,
              "asset_path": asset_path, "url": url}
    if path.suffix.lower() == ".svg":
        if crop:
            raise ValueError("SVG cannot be cropped")
        def read_svg():
            with path.open("r", encoding="utf-8", errors="replace") as stream:
                text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", stream.read(12000))
                return re.sub(r"\s+", " ", text).strip()
        return {**result, "kind": "svg", "media_type": "image/svg+xml",
                "svg_text": await asyncio.to_thread(read_svg), "width": None, "height": None}
    def render():
        image = _open_image(path)
        original = image.size
        if crop is not None:
            image = _crop(image, crop)
        return original, _encode(image, max_edge, compact=True)
    try:
        (width, height), (data, media, (rw, rh)) = await asyncio.to_thread(render)
    except Exception as exc:
        raise ValueError("Unreadable image or invalid crop") from exc
    return {**result, "kind": "raster", "media_type": media, "width": width, "height": height,
            "rendered_width": rw, "rendered_height": rh, "crop": list(crop) if crop else None,
            "data_url": f"data:{media};base64,{base64.b64encode(data).decode('ascii')}"}
