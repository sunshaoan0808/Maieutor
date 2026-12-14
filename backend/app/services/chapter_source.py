"""Keep the chapter body separate from model notes in MaterialProfile."""
from __future__ import annotations

import json
import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.material import Chapter, Material
from app.models.progress import MaterialProfile


_NUMBER = r"\d{1,4}(?:[.．]\d{1,4}){1,5}"
_SECTION = re.compile(rf"(?<![\d.．]){_NUMBER}(?![\d.．])")
_HEADING = re.compile(
    rf"(?m)^[ \t]{{0,3}}(?:#{{1,6}}[ \t]+|(?={_NUMBER}[ \t]+|第[一二三四五六七八九十百\d]+节))"
    rf"(?:(?P<number>{_NUMBER})[ \t]+)?(?P<title>[^\r\n]{{1,100}})\r?$")


def _chapter_anchor(text: str, query: str) -> int | None:
    """Only locate unambiguous literal anchors. A shared word isn't a section reference."""
    query = query[-2000:].replace('．', '.')
    if not query.strip():
        return None
    numbers = set(_SECTION.findall(query))
    # A selected quote is more precise than the containing heading. Don't
    # manufacture a location for a quote that also occurs elsewhere.
    quotes = re.findall(r'[“「"`]([^”」"`\n]{6,160})[”」"`]', query)
    if len(quotes) == 1:
        quote = quotes[0]
        pos = text.find(quote)
        if pos >= 0 and text.find(quote, pos + 1) < 0:
            return pos
    if len(numbers) > 1 or len(quotes) > 1:
        return None
    folded = query.casefold()
    matches = []
    for heading in _HEADING.finditer(text):
        if numbers:
            if (heading['number'] or '').replace('．', '.') not in numbers:
                continue
        else:
            title = heading['title'].strip()
            if len(title) < 3 or title.casefold() not in folded:
                continue
        matches.append(heading.start())
        if len(matches) > 1:
            return None
    return matches[0] if matches else None


def focused_chapter_excerpt(text: str, query: str, *, max_chars: int, overview_chars: int | None = None) -> str:
    """Use the same original span for preparation and teaching, never a generated paraphrase."""
    if max_chars <= 0:
        return ''
    if len(text) <= max_chars:
        return text
    anchor = _chapter_anchor(text, query)
    if anchor is None:
        if overview_chars is not None:
            return text[:overview_chars]
        # Without a stable anchor preserve the existing overview, visibly
        # separating disjoint passages. It must not be quoted across the gap.
        if max_chars < 8:
            return text[:max_chars]
        head = (max_chars - 3) * 2 // 3
        return text[:head] + '\n…\n' + text[-(max_chars - 3 - head):]
    # Prefer complete paragraphs (including table headers, code and formula
    # definitions) around the match. Leave a little preceding context for quotes.
    start = max(0, anchor - max_chars // 3)
    boundary = text.rfind('\n\n', start, anchor)
    if boundary >= 0:
        start = boundary + 2
    elif start:
        line = text.find('\n', start, anchor)
        if line >= 0:
            start = line + 1
    # If the selection is inside a table or code fence, include its header
    # when the span fits. Never join fragments and call them a continuous quote.
    line_start = text.rfind('\n', 0, anchor) + 1
    if text.startswith('|', line_start):
        first = line_start
        while first > 0 and first > anchor - max_chars:
            prev = text.rfind('\n', 0, first - 1) + 1
            if not text.startswith('|', prev):
                break
            first = prev
        if anchor - first < max_chars * 2 // 3:
            start = min(start, first)
    elif '```' in text and text.count('```', 0, anchor) % 2:
        first = text.rfind('```', 0, anchor)
        last = text.find('```', anchor)
        if last >= 0 and last + 3 - first <= max_chars:
            return text[first:last + 3]
    end = start + max_chars
    if end < len(text):
        for sep in ('\n\n', '\n', '。'):
            boundary = text.rfind(sep, start + max_chars * 2 // 3, end)
            if boundary >= 0:
                end = boundary + len(sep)
                break
    return text[start:end].strip()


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
