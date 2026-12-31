"""Resolve readable body text for a chapter.

Chapter rows are sometimes derived from a table of contents, so ``chapters.content``
holds only an outline stub while the real body lives in ``materials.content``.
Running headers repeat the chapter title on every page, so matching only the first
heading yields a single page — instead we take the span from the first to the last
matching body heading.
"""
from __future__ import annotations

import re
from typing import Any, Iterable

from app.services.deepread_sections import Section, section_text, split_sections

MIN_USABLE_CHARS = 400
MAX_RESOLVED_CHARS = 60_000
_WS = re.compile(r"[\s\u3000\u2003\u00a0]+")
_CHAPTER_TOKEN = re.compile(r"第\s*([0-9一二三四五六七八九十百]+)\s*[章篇节]")


def _norm(value: str | None) -> str:
    return _WS.sub("", value or "").lower()


def _chapter_token(value: str | None) -> str | None:
    match = _CHAPTER_TOKEN.search(value or "")
    return match.group(1) if match else None


def _matches(section: Section, title: str, token: str | None) -> bool:
    section_title = section.title or ""
    if "/" in section_title:  # table-of-contents line, e.g. "第 1 章 表面组装技术基础 /3"
        return False
    if token is not None and _chapter_token(section_title) == token:
        return True
    return bool(title) and title in _norm(section_title)


def _span(sections: Iterable[Section], title: str, token: str | None) -> Section | None:
    hits = [section for section in sections if _matches(section, title, token)]
    if not hits:
        return None
    start = min(section.start for section in hits)
    end = max(section.end for section in hits)
    if end - start < MIN_USABLE_CHARS:
        return None
    return Section(
        index=hits[0].index,
        title=hits[0].title,
        start=start,
        end=end,
        page_start=hits[0].page_start,
        page_end=hits[-1].page_end,
    )


def resolve_chapter_text(
    material_content: str | None,
    chapter: Any,
    *,
    force_material: bool = False,
) -> tuple[str, bool]:
    """Return ``(text, derived_from_material)`` for the given chapter.

    ``force_material`` ignores a long-but-thin own content field (for example a
    multi-line table of contents) and resolves the real body from the material.
    """
    own = (chapter.content or "").strip()
    if len(own) >= MIN_USABLE_CHARS and not force_material:
        return own, False
    content = (material_content or "").strip()
    if not content:
        return own, False

    sections = split_sections(content)
    title = _norm(getattr(chapter, "title", ""))
    token = _chapter_token(getattr(chapter, "title", ""))

    span = _span(sections, title, token)
    if span is not None:
        text = section_text(content, span)
        if len(text) > MAX_RESOLVED_CHARS:
            text = text[:MAX_RESOLVED_CHARS]
        return text, True

    order = getattr(chapter, "order_index", None)
    if order is not None and token is None:
        expected = int(order) + 1
        for section in sections:
            if section.index == expected and section.chars >= MIN_USABLE_CHARS:
                return section_text(content, section), True

    # Nothing matched: keep the stub rather than showing a different chapter's body.
    return own, False


def locate_in_content(material_content: str | None, text: str | None) -> int | None:
    """Return the character offset of ``text`` inside ``material_content``.

    ``resolve_chapter_text`` returns a contiguous slice of the material body, so a
    plain ``find`` recovers the real offset. Long texts are probed by a prefix
    (``MAX_RESOLVED_CHARS`` may have truncated the tail) and whitespace-trimmed
    retries cover stripped edges.
    """
    raw = material_content or ""
    body = text or ""
    if not raw or not body.strip():
        return None
    for probe in (body, body.strip(), body[:120], body[:120].strip()):
        if not probe:
            continue
        index = raw.find(probe)
        if index >= 0:
            return index
    return None


def resolve_chapter_span(
    material_content: str | None,
    chapter: Any,
) -> tuple[str, bool, int | None]:
    """Like :func:`resolve_chapter_text`, plus the offset inside the material body.

    The offset lets a lesson view map a selection back onto the material-wide
    character offsets used by highlights, annotations and bookmarks.
    """
    text, derived = resolve_chapter_text(material_content, chapter)
    offset = locate_in_content(material_content, text)
    if offset is None:
        # 兜底：切章时记下的 source_start。先确认它真的指向本章正文再采用，
        # 空指针或错位宁可给 None，让前端退回「不能标」而不是标到别处。
        stored = getattr(chapter, "source_start", None)
        raw = material_content or ""
        head = (text or "").strip()[:40]
        if stored is not None and head and 0 <= int(stored) < len(raw):
            if raw[int(stored):int(stored) + len(head)] == head:
                offset = int(stored)
    return text, derived, offset
