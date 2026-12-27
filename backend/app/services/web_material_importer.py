"""Import public web pages and Markdown documents as offline-safe materials.

All external HTTP(S) image references are validated against SSRF, downloaded
with bounded concurrency/size/timeout, checked by magic bytes (and strict SVG
sanitization), stored in the material's own asset directory under
``web_images/``, and rewritten to ``/api/materials/{id}/assets/web_images/...``.
Any external image that cannot be safely saved locally is degraded to plain
text so zero public image hotlinks remain in saved Markdown.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
import hashlib
from html.parser import HTMLParser
import inspect
from io import BytesIO
import logging
from pathlib import PurePosixPath
import re
from typing import Any
from urllib.parse import urljoin, urlsplit
import uuid
import xml.etree.ElementTree as ET

import httpx
from PIL import Image, UnidentifiedImageError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models.material import Material, material_content_digest
from app.services import safe_web_fetch
from app.services.material_service import get_material_service
from app.services.retrieval_projection_service import serialize_projection
from app.utils.error_safety import redact_sensitive_text
from app.utils.outbound_transport import create_public_web_client
from app.utils.outbound_url import validate_public_web_url
from app.utils.paths import ensure_data_dirs, from_repo_relative, get_uploads_dir

logger = logging.getLogger(__name__)

MAX_WEB_IMAGES_PER_ARTICLE = 40
MAX_WEB_IMAGE_BYTES = 8 * 1024 * 1024
MAX_WEB_SVG_BYTES = 2 * 1024 * 1024
MAX_WEB_SVG_ELEMENTS = 5000
WEB_IMAGE_FETCH_TIMEOUT = 15.0
WEB_IMAGE_CONCURRENCY = 4
MAX_IMAGE_REDIRECTS = 3

_BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

_REJECTED_CONTENT_TYPES = frozenset({
    "text/html",
    "application/xhtml+xml",
    "application/json",
    "text/javascript",
    "application/javascript",
    "text/css",
    "application/pdf",
    "text/plain",
})

_SVG_FORBIDDEN_TAGS = frozenset({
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
_SVG_DANGEROUS_TEXT_RE = re.compile(
    r"<\s*script\b|javascript\s*:|vbscript\s*:|data\s*:\s*text/html|data\s*:\s*image/svg|\bon[a-z]+\s*=",
    re.IGNORECASE,
)
_SVG_EXTERNAL_URI_RE = re.compile(r"(?:https?://|ftp://|file:|//)", re.IGNORECASE)
_SVG_CSS_DANGEROUS_RE = re.compile(
    r"(?:javascript|vbscript)\s*:|data\s*:\s*text/html|data\s*:\s*image/svg|@import\b|expression\s*\(",
    re.IGNORECASE,
)
_SVG_CSS_EXTERNAL_URL_RE = re.compile(
    r"url\(\s*['\"]?\s*(?:https?://|ftp://|file:|//)",
    re.IGNORECASE,
)
_SVG_SAFE_DATA_IMAGE_RE = re.compile(
    r"^data:image/(?:png|jpeg|jpg|gif|webp);base64,[a-z0-9+/=\s]+$",
    re.IGNORECASE,
)

_MD_IMAGE_RE = re.compile(
    r"!\[(?P<alt>(?:\\.|[^\]\\])*)\]\("
    r"\s*(?:<(?P<angle>[^>\n]+)>|(?P<target>(?:\\.|[^()\s]|\([^()\n]*\))+))"
    r"(?:\s+(?:\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|\([^)\n]*\)|=[^\s)]+))*"
    r"\s*\)"
)
_HTML_IMG_RE = re.compile(r"<img\b[^>]*?/?>", re.IGNORECASE | re.DOTALL)
_UNSAFE_FOLDER_CHARS_RE = re.compile(r'[\x00-\x1f<>:"|?*]+')
_HEADING_LINE_RE = re.compile(r"^\s*#\s+(.+?)\s*$")


@dataclass(frozen=True)
class _ImageOccurrence:
    start: int
    end: int
    kind: str  # "external" | "strip"
    url: str
    alt: str


class _SingleImgTagParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.attrs: dict[str, str] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() == "img" and not self.attrs:
            self.attrs = {k.lower(): (v or "").strip() for k, v in attrs if k}


def _parse_html_img_attrs(tag_html: str) -> dict[str, str]:
    parser = _SingleImgTagParser()
    parser.feed(tag_html)
    return parser.attrs


def _classify_external_url(raw_url: str, *, base_url: str | None = None) -> str | None:
    cleaned = (raw_url or "").strip().replace("&amp;", "&")
    if not cleaned:
        return None
    if cleaned.startswith("/api/materials/"):
        return None
    lowered = cleaned.lower()
    if lowered.startswith(("http://", "https://")):
        return cleaned.split("#", 1)[0]
    if cleaned.startswith("//"):
        base = base_url if (base_url or "").lower().startswith(("http://", "https://")) else "https://"
        return urljoin(base, cleaned).split("#", 1)[0]
    return None


def _extract_raw_img_candidates(attr_map: dict[str, str]) -> list[str]:
    candidates: list[str] = []
    for key in safe_web_fetch._IMG_URL_ATTRS:
        val = attr_map.get(key)
        if val:
            candidates.append(val)
    for key in ("data-srcset", "srcset"):
        srcset = attr_map.get(key)
        if srcset:
            first = safe_web_fetch._first_srcset_url(srcset)
            if first:
                candidates.append(first)
    return candidates


def _collect_image_occurrences(markdown: str, *, base_url: str | None = None) -> list[_ImageOccurrence]:
    if not markdown:
        return []
    raw_spans: list[tuple[int, int, str, Any]] = []
    for m in _MD_IMAGE_RE.finditer(markdown):
        raw_spans.append((m.start(), m.end(), "md", m))
    for m in _HTML_IMG_RE.finditer(markdown):
        raw_spans.append((m.start(), m.end(), "html", m))
    if not raw_spans:
        return []

    raw_spans.sort(key=lambda item: (item[0], -item[1]))
    occurrences: list[_ImageOccurrence] = []
    last_end = -1
    for start, end, kind, match in raw_spans:
        if start < last_end:
            continue
        if kind == "md":
            raw_target = (match.group("angle") or match.group("target") or "").strip()
            ext_url = _classify_external_url(raw_target, base_url=base_url)
            if not ext_url:
                continue
            alt = safe_web_fetch._clean_markdown_image_alt(match.group("alt"))
            occurrences.append(_ImageOccurrence(start=start, end=end, kind="external", url=ext_url, alt=alt))
            last_end = end
        else:
            attr_map = _parse_html_img_attrs(match.group(0))
            if not attr_map:
                continue
            candidates = _extract_raw_img_candidates(attr_map)
            ext_url: str | None = None
            for cand in candidates:
                if cand.lower().startswith(safe_web_fetch._DISALLOWED_IMG_SCHEMES):
                    continue
                ext_url = _classify_external_url(cand, base_url=base_url)
                if ext_url:
                    break
            if not ext_url:
                continue
            if safe_web_fetch._is_tracking_pixel_attrs(attr_map):
                occurrences.append(_ImageOccurrence(start=start, end=end, kind="strip", url="", alt=""))
                last_end = end
                continue
            alt = safe_web_fetch._clean_markdown_image_alt(attr_map.get("alt") or attr_map.get("title"))
            occurrences.append(_ImageOccurrence(start=start, end=end, kind="external", url=ext_url, alt=alt))
            last_end = end
    return occurrences


def _has_external_images(markdown: str, *, base_url: str | None = None) -> bool:
    return bool(_collect_image_occurrences(markdown, base_url=base_url))


def _xml_local_name(name: str) -> str:
    if "}" in name:
        return name.rsplit("}", 1)[-1].lower()
    if ":" in name:
        return name.rsplit(":", 1)[-1].lower()
    return name.lower()


def _detect_magic_extension(data: bytes) -> str | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return ".gif"
    if len(data) >= 12 and data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return ".webp"
    head = data[:4096]
    if head and b"\x00" not in head:
        text = head.decode("utf-8", errors="ignore").lstrip("\ufeff \t\r\n").lower()
        while text.startswith("<!--"):
            end = text.find("-->")
            if end == -1:
                break
            text = text[end + 3 :].lstrip(" \t\r\n")
        if (text.startswith("<svg") or text.startswith("<?xml")) and re.search(r"<svg(?=[\s>/])", text):
            return ".svg"
    return None


def _validate_svg_bytes(data: bytes) -> None:
    if not data or len(data) > MAX_WEB_SVG_BYTES:
        raise ValueError("SVG 图片超过大小限制")
    if b"\x00" in data:
        raise ValueError("SVG 包含非法字节")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("SVG 编码无效") from exc

    lowered = text.lower()
    if "<!doctype" in lowered or "<!entity" in lowered:
        raise ValueError("SVG 不允许包含 DTD 或实体声明")
    if re.search(r"<\?\s*xml-stylesheet\b", text, re.IGNORECASE):
        raise ValueError("SVG 不允许包含外部样式表指令")

    compact_text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]+", "", text)
    if _SVG_DANGEROUS_TEXT_RE.search(compact_text):
        raise ValueError("SVG 包含脚本或危险事件属性")

    try:
        root = ET.fromstring(text.lstrip("\ufeff"))
    except ET.ParseError as exc:
        raise ValueError("SVG XML 解析失败") from exc

    if _xml_local_name(root.tag) != "svg":
        raise ValueError("SVG 根节点必须是 <svg>")

    elem_count = 0
    for elem in root.iter():
        elem_count += 1
        if elem_count > MAX_WEB_SVG_ELEMENTS:
            raise ValueError("SVG 元素数量超限")
        tag = _xml_local_name(elem.tag)
        if tag in _SVG_FORBIDDEN_TAGS:
            raise ValueError(f"SVG 不允许包含 <{tag}> 元素")
        if tag == "style" and elem.text:
            compact_css = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]+", "", elem.text)
            if _SVG_CSS_DANGEROUS_RE.search(compact_css) or _SVG_CSS_EXTERNAL_URL_RE.search(compact_css):
                raise ValueError("SVG 样式包含不安全内容或外链")

        for raw_attr, raw_val in elem.attrib.items():
            attr = _xml_local_name(raw_attr)
            val = raw_val or ""
            compact = re.sub(r"[\x00-\x20]+", "", val)
            lowered_compact = compact.lower()
            if attr.startswith("on"):
                raise ValueError("SVG 不允许包含事件处理属性")
            if attr == "attributename" and (
                lowered_compact.startswith("on") or lowered_compact in {"href", "xlink:href", "src"}
            ):
                raise ValueError("SVG 动画不允许修改事件或链接属性")
            if attr in _SVG_URI_ATTRS:
                if _SVG_DANGEROUS_TEXT_RE.search(compact) or _SVG_EXTERNAL_URI_RE.search(compact):
                    raise ValueError("SVG 包含危险协议或外部链接")
                if compact and not compact.startswith("#") and not _SVG_SAFE_DATA_IMAGE_RE.match(compact):
                    raise ValueError("SVG 链接仅允许内部锚点或安全图片数据")
            elif attr == "style":
                cleaned_style = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]+", "", val)
                if _SVG_CSS_DANGEROUS_RE.search(cleaned_style) or _SVG_CSS_EXTERNAL_URL_RE.search(cleaned_style):
                    raise ValueError("SVG 内联样式包含不安全内容或外链")
            else:
                if _SVG_DANGEROUS_TEXT_RE.search(compact) or _SVG_CSS_EXTERNAL_URL_RE.search(val):
                    raise ValueError("SVG 属性包含不安全内容或外链")


def _detect_and_validate_image(data: bytes, content_type: str = "") -> str:
    if not data or len(data) > MAX_WEB_IMAGE_BYTES:
        raise ValueError("图片为空或超过 8MB 上限")
    media_type = (content_type or "").split(";", 1)[0].strip().lower()
    if media_type in _REJECTED_CONTENT_TYPES:
        raise ValueError(f"拒绝非图片 MIME 类型: {media_type}")

    ext = _detect_magic_extension(data)
    if ext is None:
        raise ValueError("无法识别的图片格式")

    if ext == ".svg":
        _validate_svg_bytes(data)
        return ext

    try:
        with Image.open(BytesIO(data)) as image:
            width, height = image.size
            if width < 1 or height < 1 or width * height > settings.MAX_IMAGE_PIXELS:
                raise ValueError("图片像素尺寸超出安全限制")
            image.verify()
    except ValueError:
        raise
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError) as exc:
        raise ValueError("图片内容无法正常解码") from exc
    return ext


async def _fetch_public_image_with_client(
    client: httpx.AsyncClient,
    url: str,
    *,
    base_url: str | None = None,
) -> tuple[bytes, str]:
    current = validate_public_web_url(url)
    headers = {
        "User-Agent": _BROWSER_USER_AGENT,
        "Accept": "image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8",
    }
    if base_url and base_url.lower().startswith(("http://", "https://")):
        headers["Referer"] = base_url

    for redirect in range(MAX_IMAGE_REDIRECTS + 1):
        validate_public_web_url(current)
        async with client.stream("GET", current, headers=headers) as response:
            if response.status_code in (301, 302, 303, 307, 308):
                if redirect == MAX_IMAGE_REDIRECTS:
                    raise ValueError("图片重定向次数过多")
                location = response.headers.get("location")
                if not location:
                    raise ValueError("图片重定向地址无效")
                current = validate_public_web_url(urljoin(current, location))
                continue
            response.raise_for_status()
            content_type = (response.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
            if content_type in _REJECTED_CONTENT_TYPES:
                raise ValueError(f"响应类型不是图片: {content_type}")
            content_length = response.headers.get("content-length")
            if content_length:
                try:
                    if int(content_length) > MAX_WEB_IMAGE_BYTES:
                        raise ValueError("图片超过 8MB 大小上限")
                except ValueError as exc:
                    if "8MB" in str(exc):
                        raise
            collected = bytearray()
            async for chunk in response.aiter_bytes():
                if len(collected) + len(chunk) > MAX_WEB_IMAGE_BYTES:
                    raise ValueError("图片超过 8MB 大小上限")
                collected.extend(chunk)
            return bytes(collected), content_type
    raise ValueError("图片下载失败")


async def localize_markdown_images(
    markdown: str,
    *,
    material_id: int,
    base_url: str | None = None,
    save_asset_fn=None,
    fetch_image_fn=None,
) -> tuple[str, int, int]:
    """Download and localize all external images in Markdown into material assets.

    Returns ``(rewritten_markdown, localized_count, failed_count)``.
    Guarantees zero external ``http(s)://`` image URLs remain in the result.
    """
    text = markdown or ""
    occurrences = _collect_image_occurrences(text, base_url=base_url)
    if not occurrences:
        return text, 0, 0

    unique_urls = list(dict.fromkeys(occ.url for occ in occurrences if occ.kind == "external"))
    allowed_urls = unique_urls[:MAX_WEB_IMAGES_PER_ARTICLE]
    overflow_urls = set(unique_urls[MAX_WEB_IMAGES_PER_ARTICLE:])

    sem = asyncio.Semaphore(WEB_IMAGE_CONCURRENCY)

    async def _download_one(url: str, shared_client: httpx.AsyncClient | None) -> tuple[bytes, str] | None:
        async with sem:
            try:
                safe_url = validate_public_web_url(url)
            except ValueError as exc:
                logger.debug("跳过不安全图片地址 %s: %s", redact_sensitive_text(url), exc)
                return None
            try:
                if fetch_image_fn is not None:
                    fetched = fetch_image_fn(safe_url)
                    if inspect.isawaitable(fetched):
                        fetched = await fetched
                    if isinstance(fetched, tuple) and len(fetched) >= 1:
                        data = bytes(fetched[0])
                        content_type = str(fetched[1] or "") if len(fetched) >= 2 else ""
                    elif isinstance(fetched, (bytes, bytearray)):
                        data = bytes(fetched)
                        content_type = ""
                    else:
                        raise ValueError("图片抓取回调返回格式无效")
                else:
                    assert shared_client is not None
                    data, content_type = await _fetch_public_image_with_client(
                        shared_client,
                        safe_url,
                        base_url=base_url,
                    )
                ext = await asyncio.to_thread(_detect_and_validate_image, data, content_type)
                return data, ext
            except Exception as exc:
                logger.debug("网页图片离线化失败 %s: %s", redact_sensitive_text(safe_url), redact_sensitive_text(exc))
                return None

    fetched_results: list[tuple[bytes, str] | None] = []
    if allowed_urls:
        if fetch_image_fn is None:
            async with create_public_web_client(timeout=WEB_IMAGE_FETCH_TIMEOUT) as client:
                fetched_results = list(
                    await asyncio.gather(*(_download_one(u, client) for u in allowed_urls))
                )
        else:
            fetched_results = list(
                await asyncio.gather(*(_download_one(u, None) for u in allowed_urls))
            )

    if save_asset_fn is None:
        from app.routers.materials import _save_material_asset_bytes

        async def _save(mid: int, rel_path: PurePosixPath, data: bytes) -> Any:
            return await asyncio.to_thread(_save_material_asset_bytes, mid, rel_path, data)
    else:
        async def _save(mid: int, rel_path: PurePosixPath, data: bytes) -> Any:
            res = save_asset_fn(mid, rel_path, data)
            if inspect.isawaitable(res):
                return await res
            return res

    url_to_local: dict[str, str] = {}
    failed_urls: set[str] = set(overflow_urls)
    saved_idx = 0

    for url, fetched in zip(allowed_urls, fetched_results):
        if fetched is None:
            failed_urls.add(url)
            continue
        data, ext = fetched
        next_idx = saved_idx + 1
        rel_path = PurePosixPath(f"web_images/img_{next_idx:03d}{ext}")
        try:
            await _save(int(material_id), rel_path, data)
        except Exception as exc:
            logger.warning(
                "保存网页图片到本地失败 material_id=%s path=%s: %s",
                material_id,
                rel_path.as_posix(),
                redact_sensitive_text(exc),
            )
            failed_urls.add(url)
            continue
        saved_idx = next_idx
        url_to_local[url] = f"/api/materials/{int(material_id)}/assets/{rel_path.as_posix()}"

    rewritten = text
    for occ in reversed(occurrences):
        if occ.kind == "strip":
            replacement = ""
        elif occ.url in url_to_local:
            replacement = f"![{occ.alt}]({url_to_local[occ.url]})"
        else:
            replacement = f"> [图片未能离线保存：{occ.alt}]"
        rewritten = rewritten[:occ.start] + replacement + rewritten[occ.end:]

    return rewritten, len(url_to_local), len(failed_urls)


def _clean_folder_path(folder_path: str | None) -> str:
    if not folder_path:
        return ""
    raw = str(folder_path).replace("\\", "/").strip()
    parts: list[str] = []
    for seg in re.split(r"\s*/\s*", raw):
        cleaned = _UNSAFE_FOLDER_CHARS_RE.sub("", seg).strip()
        if not cleaned or cleaned in {".", ".."}:
            continue
        parts.append(cleaned[:40].strip())
    return " / ".join(parts)


def _compose_import_title(
    raw_title: str | None,
    *,
    fallback: str,
    folder_path: str | None = None,
) -> tuple[str, str]:
    clean_folder = _clean_folder_path(folder_path)
    leaf = " ".join(str(raw_title or "").split()).strip() or fallback
    if clean_folder and leaf.startswith(f"{clean_folder} / "):
        leaf = leaf[len(clean_folder) + 3 :].strip() or fallback
    if not leaf.lower().endswith(".md"):
        leaf = f"{leaf}.md"
    if not clean_folder:
        if len(leaf) > 200:
            leaf = f"{leaf[:-3][:195].rstrip()}.md"
        return leaf, ""
    combined = f"{clean_folder} / {leaf}"
    if len(combined) <= 200:
        return combined, clean_folder
    room = max(12, 200 - len(clean_folder) - 3 - 3)
    trimmed_leaf = f"{leaf[:-3][:room].rstrip()}.md"
    return f"{clean_folder} / {trimmed_leaf}", clean_folder


def _extract_first_heading(markdown: str) -> str:
    for line in (markdown or "").splitlines()[:20]:
        match = _HEADING_LINE_RE.match(line)
        if match:
            heading = " ".join(match.group(1).split()).strip()
            if heading:
                return heading[:180]
    return ""


async def _ingest_markdown_with_localized_images(
    db: AsyncSession,
    user: Any,
    *,
    markdown: str,
    final_title: str,
    clean_folder: str,
    base_url: str | None,
    sync_to_rag: bool,
    save_asset_fn=None,
    fetch_image_fn=None,
) -> dict[str, Any]:
    from app.routers.materials import (
        MaterialUploadResponse,
        _build_material_response,
        _ingest_saved_material,
        _material_extraction_summary,
    )

    uid = int(getattr(user, "id", 0) or 0)
    ensure_data_dirs()
    upload_dir = get_uploads_dir()

    initial_markdown = markdown if markdown.endswith("\n") else f"{markdown}\n"
    http_base_url = (
        base_url
        if (base_url or "").lower().startswith(("http://", "https://"))
        else None
    )
    has_external = _has_external_images(initial_markdown, base_url=http_base_url)

    raw_bytes = initial_markdown.encode("utf-8")
    file_hash = hashlib.sha256(raw_bytes).hexdigest()
    abs_file_path = upload_dir / f"{uuid.uuid4().hex}.md"
    await asyncio.to_thread(abs_file_path.write_bytes, raw_bytes)

    upload_response = await _ingest_saved_material(
        db,
        user,
        abs_file_path=abs_file_path,
        file_extension=".md",
        file_hash=file_hash,
        title=final_title,
        sync_to_rag=(bool(sync_to_rag) and not has_external),
    )

    mat_id = int(upload_response.id)
    if upload_response.duplicate:
        return {
            "response": upload_response,
            "id": mat_id,
            "title": str(upload_response.title or final_title),
            "folder_path": clean_folder or None,
            "localized_image_count": 0,
            "failed_image_count": 0,
            "url": base_url,
            "duplicate": True,
        }

    localized = 0
    failed = 0

    if has_external:
        rewritten, localized, failed = await localize_markdown_images(
            initial_markdown,
            material_id=mat_id,
            base_url=http_base_url,
            save_asset_fn=save_asset_fn,
            fetch_image_fn=fetch_image_fn,
        )
        material = await db.scalar(
            select(Material)
            .where(Material.id == mat_id, Material.user_id == uid)
            .execution_options(populate_existing=True)
        )
        if material is not None:
            if rewritten != initial_markdown:
                rewritten_bytes = rewritten.encode("utf-8")
                target_path = from_repo_relative(material.file_path) if material.file_path else abs_file_path
                await asyncio.to_thread(target_path.write_bytes, rewritten_bytes)
                material.content = rewritten
                material.content_hash = material_content_digest(rewritten)
                material.file_hash = hashlib.sha256(rewritten_bytes).hexdigest()
            if clean_folder:
                material.folder_source = "manual"

            material_service = get_material_service(db)
            await material_service.projections.prepare_refresh(material, user_id=uid)
            await db.commit()
            await db.refresh(material)

            try:
                await material_service._ingest_new_material(
                    material,
                    user_id=uid,
                    sync_vectors=bool(sync_to_rag),
                )
            except Exception as exc:
                await db.rollback()
                logger.warning(
                    "网页资料图片本地化后同步 RAG 失败 id=%s: %s",
                    mat_id,
                    redact_sensitive_text(exc),
                )
                reloaded = await db.scalar(
                    select(Material)
                    .where(Material.id == mat_id, Material.user_id == uid)
                    .execution_options(populate_existing=True)
                )
                if reloaded is not None:
                    material = reloaded

            projection = await material_service.projections.get_projection(uid, mat_id)
            project_ids = await material_service.projections.project_ids(mat_id, uid)
            rebuilt = _build_material_response(
                material,
                project_ids=project_ids,
                retrieval_projection=serialize_projection(projection),
                knowledge_extraction=await _material_extraction_summary(
                    db,
                    user_id=uid,
                    material_id=mat_id,
                ),
            )
            upload_response = MaterialUploadResponse(**rebuilt.model_dump(), duplicate=False)
    elif clean_folder:
        material = await db.scalar(
            select(Material)
            .where(Material.id == mat_id, Material.user_id == uid)
            .execution_options(populate_existing=True)
        )
        if material is not None:
            material.folder_source = "manual"
            await db.commit()

    return {
        "response": upload_response,
        "id": mat_id,
        "title": str(upload_response.title or final_title),
        "folder_path": clean_folder or None,
        "localized_image_count": localized,
        "failed_image_count": failed,
        "url": base_url,
        "duplicate": False,
    }


async def import_url_as_material(
    db: AsyncSession,
    user: Any,
    *,
    url: str,
    title: str | None = None,
    folder_path: str | None = None,
    sync_to_rag: bool = True,
    save_asset_fn=None,
    fetch_image_fn=None,
) -> dict[str, Any]:
    """Fetch a public webpage, localize all images offline, and ingest as Markdown material."""
    clipped = await safe_web_fetch.fetch_public_url_markdown(url)
    clipped_url = str(clipped.get("url") or url).strip()
    host_fallback = urlsplit(clipped_url).hostname or "web-article"
    fallback_title = str(clipped.get("title") or "").strip() or host_fallback
    final_title, clean_folder = _compose_import_title(
        title,
        fallback=fallback_title,
        folder_path=folder_path,
    )
    return await _ingest_markdown_with_localized_images(
        db,
        user,
        markdown=str(clipped.get("markdown") or ""),
        final_title=final_title,
        clean_folder=clean_folder,
        base_url=clipped_url,
        sync_to_rag=sync_to_rag,
        save_asset_fn=save_asset_fn,
        fetch_image_fn=fetch_image_fn,
    )


async def import_markdown_as_material(
    db: AsyncSession,
    user: Any,
    *,
    title: str,
    content: str,
    folder_path: str | None = None,
    source_url: str | None = None,
    sync_to_rag: bool = True,
    save_asset_fn=None,
    fetch_image_fn=None,
) -> dict[str, Any]:
    """Ingest Markdown content as a material with all external images localized offline."""
    body = (content or "").strip()
    if not body:
        raise ValueError("资料正文不能为空")

    clean_source_url = (source_url or "").strip() or None
    if clean_source_url and clean_source_url not in body:
        first_line, _sep, rest = body.partition("\n")
        if _HEADING_LINE_RE.match(first_line):
            rest_clean = rest.lstrip("\n")
            if rest_clean:
                markdown = f"{first_line}\n\n> 来源网址：{clean_source_url}\n\n{rest_clean}\n"
            else:
                markdown = f"{first_line}\n\n> 来源网址：{clean_source_url}\n"
        else:
            markdown = f"> 来源网址：{clean_source_url}\n\n{body}\n"
    else:
        markdown = f"{body}\n"

    fallback_title = _extract_first_heading(body) or "未命名讲义"
    final_title, clean_folder = _compose_import_title(
        title,
        fallback=fallback_title,
        folder_path=folder_path,
    )
    return await _ingest_markdown_with_localized_images(
        db,
        user,
        markdown=markdown,
        final_title=final_title,
        clean_folder=clean_folder,
        base_url=clean_source_url,
        sync_to_rag=sync_to_rag,
        save_asset_fn=save_asset_fn,
        fetch_image_fn=fetch_image_fn,
    )
