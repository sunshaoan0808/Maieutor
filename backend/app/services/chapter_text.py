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
) -> tuple[str, bool]:
    """Return ``(text, derived_from_material)`` for the given chapter."""
    own = (chapter.content or "").strip()
    if len(own) >= MIN_USABLE_CHARS:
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
