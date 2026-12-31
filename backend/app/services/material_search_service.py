"""Literal full-text search inside one material's canonical text.

This is intentionally *not* semantic retrieval: the reader asks for the exact
characters it is showing and wants their positions. Keeping the matcher pure
also makes the snippet/offset contract easy to test without a database.
"""
from __future__ import annotations

import re
from typing import Any

DEFAULT_LIMIT = 20
MAX_LIMIT = 50
CONTEXT_CHARS = 40

_PAGE_MARKER = re.compile(r"\[第\s*(\d+)\s*页\]")
_WHITESPACE = re.compile(r"\s+")
_ESCAPE_TABLE = str.maketrans(
    {
        "&": "&amp;",
        "<": "&lt;",
        ">": "&gt;",
        '"': "&quot;",
        "'": "&#x27;",
    }
)


def _escape(text: str) -> str:
    """Escape everything except the ``<em>`` tags we add ourselves."""
    return text.translate(_ESCAPE_TABLE)


def _compact(text: str) -> str:
    return _WHITESPACE.sub(" ", text)


def _fold_with_origin(content: str) -> tuple[str, list[int]]:
    """Case-fold content and remember which original character produced each unit."""
    parts: list[str] = []
    origin: list[int] = []
    for index, char in enumerate(content):
        folded = char.casefold()
        if not folded:
            continue
        parts.append(folded)
        origin.extend([index] * len(folded))
    return "".join(parts), origin


def _find_matches(content: str, query: str) -> list[tuple[int, int]]:
    folded, origin = _fold_with_origin(content)
    folded_query = query.casefold()
    if not folded_query:
        return []
    matches: list[tuple[int, int]] = []
    cursor = 0
    step = max(1, len(folded_query))
    while True:
        start = folded.find(folded_query, cursor)
        if start < 0:
            break
        end = start + len(folded_query)
        matches.append((origin[start], origin[end - 1] + 1))
        cursor = start + step
    return matches


def _snippet(content: str, start: int, end: int) -> str:
    window_start = max(0, start - CONTEXT_CHARS)
    window_end = min(len(content), end + CONTEXT_CHARS)
    before = _escape(_compact(content[window_start:start]))
    hit = _escape(_compact(content[start:end]))
    after = _escape(_compact(content[end:window_end]))
    prefix = "…" if window_start > 0 else ""
    suffix = "…" if window_end < len(content) else ""
    return f"{prefix}{before}<em>{hit}</em>{after}{suffix}"


def _page_no(content: str, offset: int) -> int | None:
    page = None
    for marker in _PAGE_MARKER.finditer(content, 0, max(0, offset)):
        page = int(marker.group(1))
    return page


def _clamp_limit(limit: int | None) -> int:
    try:
        value = int(limit) if limit is not None else DEFAULT_LIMIT
    except (TypeError, ValueError):
        value = DEFAULT_LIMIT
    return max(1, min(value, MAX_LIMIT))


def _clamp_offset(offset: int | None) -> int:
    try:
        value = int(offset) if offset is not None else 0
    except (TypeError, ValueError):
        value = 0
    return max(0, value)


def search_material_content(
    content: str | None,
    query: str | None,
    *,
    limit: int | None = DEFAULT_LIMIT,
    offset: int | None = 0,
) -> dict[str, Any]:
    """Return one page of literal, case-insensitive matches inside ``content``."""
    text = content or ""
    term = (query or "").strip()
    if len(term) < 1:
        return {"query": term, "total": 0, "items": [], "truncated": False}

    safe_limit = _clamp_limit(limit)
    safe_offset = _clamp_offset(offset)
    matches = _find_matches(text, term)
    total = len(matches)
    window = matches[safe_offset:safe_offset + safe_limit]
    items = [
        {
            "index": safe_offset + position,
            "offset": start,
            "snippet": _snippet(text, start, end),
            "page_no": _page_no(text, start),
        }
        for position, (start, end) in enumerate(window)
    ]
    return {
        "query": term,
        "total": total,
        "items": items,
        "truncated": safe_offset + len(items) < total,
    }
