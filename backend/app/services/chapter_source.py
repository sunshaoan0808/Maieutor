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
_QUOTE = re.compile(r'[“「"`]([^”」"`\n]{4,160})[”」"`]')
_QUESTION_WORDS = re.compile(
    r'为什么|如何|怎么|什么|请问|请讲|解释|一下|这里|这一步|是不是|可以|继续|讲讲|帮我|我想|'
    r'\b(?:explain|please|what|where|which|that|does|this|have|about|when|from|with|would|could|should)\b', re.I)
_CORRECTION = re.compile(r'(?:不是|不要|别讲|不看|不讲)[^，,。；;\n]{1,100}[，,；;]\s*(?:而是|是|改成|换成|我要|请)?')


def _query_terms(query: str) -> set[str]:
    """Short overlapping terms also work for unsegmented Chinese text."""
    query = _QUESTION_WORDS.sub(' ', query[-300:].casefold())
    terms = set(re.findall(r'[a-z][a-z0-9_]{2,}', query))
    for part in re.findall(r'[\u4e00-\u9fff]{2,}', query):
        terms.update(part[i:i + 2] for i in range(len(part) - 1))
    return terms


def _topic_anchor(text: str, query: str) -> int | None:
    terms = _query_terms(query)
    if not terms:
        return None
    # Score distinct terms, not repetition. A single shared bigram is not
    # enough to turn an unrelated question into a source reference.
    def score(piece):
        folded = piece.casefold()
        return sum(2 if len(term) >= 5 else 1 for term in terms if term in folded)

    headings = [(score(m['title']), m.start()) for m in _HEADING.finditer(text)]
    high = max((s for s, _ in headings), default=0)
    winners = [pos for s, pos in headings if s == high]
    heading = winners[0] if high >= 2 and len(winners) == 1 else None

    # Overlap so an explanation crossing the edge is not missed. For ties
    # spanning unrelated passages leave the position unresolved.
    best = 1
    positions = set()
    for start in range(0, len(text), 320):
        piece = text[start:start + 480]
        hits = score(piece)
        if hits <= 1 or hits < best:
            continue
        if hits > best:
            best, positions = hits, set()
        folded = piece.casefold()
        positions.add(start + min(folded.index(t) for t in terms if t in folded))
    if heading is not None and high >= best:
        return heading
    if not positions or max(positions) - min(positions) > 480:
        return None
    return min(positions)


def _chapter_anchor(text: str, query: str) -> int | None:
    """Explicit references win. Never reinterpret a missing section as a topic."""
    query = query[-2000:]
    if not query.strip():
        return None
    # A selected quote is more precise than the containing heading. Don't
    # manufacture a location for a quote that also occurs elsewhere.
    quotes = _QUOTE.findall(query)
    if len(quotes) == 1:
        quote = quotes[0]
        pos = text.find(quote)
        if pos >= 0 and text.find(quote, pos + 1) < 0:
            return pos
    query = _CORRECTION.sub('', query)
    numbers = {n.replace('．', '.') for n in _SECTION.findall(query)}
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
    if matches:
        return matches[0]
    return None if numbers or quotes else _topic_anchor(text, query)


async def _concept_anchor(db, user_id: int, chapter_id: int, text: str, query: str) -> int | None:
    """Resolve a paraphrase through the learner's confirmed, chapter-bound concepts.

    Aliases and descriptions locate passages only. They are never quoted to
    the model and cannot replace the current, owner-checked chapter body.
    """
    from app.models.concept import Concept, ConceptAlias, ConceptLink

    terms = _query_terms(query)
    if not terms:
        return None
    rows = await db.execute(select(Concept.name, ConceptAlias.alias, Concept.description)
        .select_from(Concept).join(ConceptLink, ConceptLink.concept_id == Concept.id)
        .outerjoin(ConceptAlias, (ConceptAlias.concept_id == Concept.id) & (ConceptAlias.user_id == user_id))
        .where(Concept.user_id == user_id, Concept.review_status == 'confirmed',
               ConceptLink.user_id == user_id, ConceptLink.target_type == 'chapter',
               ConceptLink.target_id == chapter_id).order_by(Concept.id, ConceptAlias.id).limit(100))
    candidates = set()
    for name, alias, description in rows:
        if ((alias and len(alias) >= 2 and re.search(
                rf'(?<![a-z0-9_]){re.escape(alias)}(?![a-z0-9_])', query, re.I))
                or len(terms & _query_terms(description or '')) >= 3):
            if len(name) >= 2 and name in text:
                candidates.add(name)
    if len(candidates) != 1:
        return None
    name = candidates.pop()
    return text.index(name) if text.count(name) == 1 else _chapter_anchor(text, name)


async def chapter_passage(db: AsyncSession, user_id: int, chapter_id: int, text: str, query: str, *,
                          fallback_queries: tuple[str, ...] = (), max_chars: int = 2000) -> str:
    """Shared classroom/preparation lookup, in order of evidence priority."""
    if max_chars <= 0:
        return ''
    if len(text) <= max_chars:
        return text
    anchor = _chapter_anchor(text, query)
    if anchor is None and not (_SECTION.search(query) or _QUOTE.search(query)):
        if _query_terms(query):
            from app.services.chapter_lesson import lesson_personalization_enabled
            if await lesson_personalization_enabled(db, user_id):
                anchor = await _concept_anchor(db, user_id, chapter_id, text, _CORRECTION.sub('', query))
        if anchor is None and not _CORRECTION.search(query):
            for fallback in fallback_queries:
                anchor = _chapter_anchor(text, fallback)
                if anchor is not None:
                    break
    return _excerpt_at(text, anchor, max_chars)


def focused_chapter_excerpt(text: str, query: str, *, max_chars: int, overview_chars: int | None = None) -> str:
    """Use the same original span for preparation and teaching, never a generated paraphrase."""
    if max_chars <= 0:
        return ''
    if len(text) <= max_chars:
        return text
    anchor = _chapter_anchor(text, query)
    return _excerpt_at(text, anchor, max_chars, overview_chars)


def _excerpt_at(text: str, anchor: int | None, max_chars: int, overview_chars: int | None = None) -> str:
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
    # Stay inside the matched section when a document has explicit headings.
    # For a body hit, retain its own heading if it fits in the same span.
    for heading in _HEADING.finditer(text, max(0, anchor - max_chars // 3), end):
        if heading.start() <= anchor:
            start = heading.start()
            end = min(end, start + max_chars)
        else:
            end = min(end, heading.start())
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
