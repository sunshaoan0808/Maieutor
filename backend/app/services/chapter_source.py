"""Keep the chapter body separate from model notes in MaterialProfile."""
from __future__ import annotations

import json

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.material import Chapter, Material
from app.models.progress import MaterialProfile


def summary_items(value: object, limit: int) -> list[str]:
    if not isinstance(value, list):
        return []
    return [v.strip()[:limit] for v in value[:8] if isinstance(v, str) and v.strip()]


def profile_chapters(raw: str | None, material: Material) -> dict[str, dict]:
    try:
        profile = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    if not isinstance(profile, dict) or profile.get("material_id", material.id) != material.id:
        return {}
    chapters = profile.get("chapters")
    if not isinstance(chapters, list):
        return {}
    return {item["title"]: item for item in chapters
            if isinstance(item, dict) and isinstance(item.get("title"), str)}


def looks_like_summary(body: str | None) -> bool:
    return (body or "").lstrip().startswith(("知识点:\n- ", "题型:\n- "))


def matching_summary(item: dict, material: Material, chapter: Chapter) -> bool:
    return (item.get("chapter_id") == chapter.id and item.get("source_content_hash") == material.content_hash
            and item.get("source_start") == chapter.source_start and item.get("source_end") == chapter.source_end)


def is_legacy_summary(chapter: Chapter, material: Material, item: dict) -> bool:
    """Recognize only the old serializer's exact output, never a heading alone."""
    body = (chapter.content or "").strip()
    if (not looks_like_summary(body) or not item or "summary_source" in item
            or item.get("chapter_id", chapter.id) != chapter.id or body in (material.content or "")):
        return False
    parts = []
    for field, label, limit in (("key_points", "知识点", 200), ("question_types", "题型", 100)):
        values = summary_items(item.get(field), limit)
        if values:
            parts.append(label + ":\n" + "\n".join("- " + value for value in values))
    return body == "\n\n".join(parts)


def source_slice(material: Material, chapter: Chapter) -> str:
    text = material.content or ""
    start, end = chapter.source_start, chapter.source_end
    if start is None or end is None or not 0 <= start < end <= len(text):
        return ""
    return text[start:end].strip()


async def chapter_source_text(db: AsyncSession, material: Material, chapter: Chapter) -> str:
    body = chapter.content or ""
    if looks_like_summary(body):
        raw = await db.scalar(select(MaterialProfile.structure_json).where(
            MaterialProfile.material_id == material.id,
        ))
        item = profile_chapters(raw, material).get(chapter.title, {})
        if is_legacy_summary(chapter, material, item):
            body = source_slice(material, chapter)
    if not body.strip():
        body = source_slice(material, chapter)
    if body.startswith("[P.") and (material.file_type or "").lower().lstrip(".") == "pdf":
        from app.services.pdf_ocr_service import filter_legacy_ocr
        return await filter_legacy_ocr(db, material, body)
    return body
