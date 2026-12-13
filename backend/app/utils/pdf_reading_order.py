"""Coordinate-based PDF reading order (single / dual column).

The default ``pypdf`` text order follows the content stream, which can
interleave the two columns of a textbook page (or pull a page header into the
body).  This module rebuilds the text from pypdfium2 text rectangles, using
page coordinates only.  Exceptions and over-budget pages are the caller's
responsibility to fall back to the legacy order.
"""

from __future__ import annotations

from dataclasses import dataclass
import os
import re
import statistics
import time

DEFAULT_MAX_PAGE_SECONDS = 0.3
_SPANNING_WIDTH_RATIO = 0.60
_MIN_COLUMN_WIDTH_RATIO = 0.15
_MIN_COLUMN_LINE_SHARE = 0.25
_MIN_COLUMN_LINES = 3
_MIN_GUTTER_POINTS = 6.0
_GUTTER_WIDTH_RATIO = 0.015
_MIN_NON_OVERLAP_RATIO = 0.60
_SIDEBAR_WIDTH_RATIO = 0.12
_SIDEBAR_LEFT_EDGE_RATIO = 0.18
_SIDEBAR_RIGHT_EDGE_RATIO = 0.92
_SIDEBAR_MIN_CHARS = 3


def _is_latin_alnum(char: str) -> bool:
    return char.isascii() and char.isalnum()


def _needs_separator(left: str, right: str) -> bool:
    if not left or not right:
        return False
    if left[-1].isspace() or right[0].isspace():
        return False
    return _is_latin_alnum(left.rstrip()[-1]) and _is_latin_alnum(right.lstrip()[0])


def _join_fragments(fragments: list[str]) -> str:
    merged = ""
    for fragment in fragments:
        if not fragment:
            continue
        if merged and _needs_separator(merged, fragment):
            merged += " "
        merged += fragment
    return merged


class ReadingOrderUnavailable(RuntimeError):
    """Raised when a page cannot be ordered safely (bad data or too slow)."""


@dataclass(frozen=True)
class TextRect:
    """One pypdfium2 text rectangle. PDF coordinates: origin bottom-left."""

    text: str
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def width(self) -> float:
        return max(0.0, self.x1 - self.x0)

    @property
    def height(self) -> float:
        return max(0.0, self.y1 - self.y0)

    @property
    def center_x(self) -> float:
        return (self.x0 + self.x1) / 2.0

    @property
    def center_y(self) -> float:
        return (self.y0 + self.y1) / 2.0


@dataclass
class _Line:
    items: list[TextRect]
    top: float
    bottom: float

    @property
    def center_y(self) -> float:
        return (self.top + self.bottom) / 2.0

    @property
    def height(self) -> float:
        return max(0.0, self.top - self.bottom)

    @property
    def x0(self) -> float:
        return min(item.x0 for item in self.items)

    @property
    def x1(self) -> float:
        return max(item.x1 for item in self.items)

    def render(self) -> str:
        fragments: list[str] = []
        for item in sorted(self.items, key=lambda rect: rect.x0):
            text = item.text
            if not text.strip():
                continue
            if fragments:
                previous = fragments[-1]
                # Adjacent pypdfium2 rects can share a boundary character.
                limit = min(len(previous), len(text), 8)
                for overlap in range(limit, 0, -1):
                    if previous[-overlap:] == text[:overlap]:
                        fragments[-1] = previous + text[overlap:]
                        text = ""
                        break
            if text:
                fragments.append(text)
        return re.sub(r"\s+", " ", _join_fragments(fragments)).strip()


def reading_order_enabled() -> bool:
    """``PDF_READING_ORDER=off`` restores the legacy pypdf order exactly."""
    return os.environ.get("PDF_READING_ORDER", "auto").strip().lower() != "off"


def _vertical_overlap_ratio(upper: TextRect, lower: TextRect) -> float:
    overlap = min(upper.y1, lower.y1) - max(upper.y0, lower.y0)
    smaller = max(1e-6, min(upper.height, lower.height))
    return max(0.0, overlap) / smaller


def _group_lines(rects: list[TextRect]) -> list[_Line]:
    """Group rectangles that share a visual line, top-to-bottom.

    Font sizes vary between CJK and latin fragments, so rectangles are matched
    by vertical overlap rather than exact baseline equality.
    """
    lines: list[_Line] = []
    for rect in sorted(rects, key=lambda item: (-item.y1, item.x0)):
        target: _Line | None = None
        best = 0.0
        for line in lines:
            ratio = _vertical_overlap_ratio(rect, TextRect("", line.x0, line.bottom, line.x1, line.top))
            if ratio > best and ratio >= 0.45:
                best = ratio
                target = line
        if target is None:
            lines.append(_Line([rect], rect.y1, rect.y0))
        else:
            target.items.append(rect)
            target.top = max(target.top, rect.y1)
            target.bottom = min(target.bottom, rect.y0)
    lines.sort(key=lambda line: (-line.center_y, line.x0))
    return lines


def _column_split(rects: list[TextRect], page_width: float) -> float | None:
    """Return the gutter x-coordinate when the page looks like two columns."""
    if page_width <= 0 or len(rects) < _MIN_COLUMN_LINES * 2:
        return None
    spanning_floor = page_width * _SPANNING_WIDTH_RATIO
    candidates = [rect for rect in rects if rect.width <= spanning_floor and rect.width > 0]
    if len(candidates) < _MIN_COLUMN_LINES * 2:
        return None

    centers = sorted(rect.center_x for rect in candidates)
    min_gap = max(_MIN_GUTTER_POINTS, page_width * _GUTTER_WIDTH_RATIO)
    best_gap = 0.0
    split = None
    for previous, current in zip(centers, centers[1:]):
        gap = current - previous
        if gap > best_gap:
            best_gap = gap
            split = (previous + current) / 2.0
    if split is None or best_gap < min_gap:
        return None

    left = [rect for rect in candidates if rect.center_x < split]
    right = [rect for rect in candidates if rect.center_x >= split]
    if not left or not right:
        return None

    left_min = min(rect.x0 for rect in left)
    left_max = max(rect.x1 for rect in left)
    right_min = min(rect.x0 for rect in right)
    right_max = max(rect.x1 for rect in right)
    if left_max > right_min:
        return None

    union_span = max(left_max, right_max) - min(left_min, right_min)
    non_overlap = (left_max - left_min) + (right_max - right_min)
    if union_span <= 0 or non_overlap / page_width < _MIN_NON_OVERLAP_RATIO:
        return None

    min_width = page_width * _MIN_COLUMN_WIDTH_RATIO
    if left_max - left_min < min_width or right_max - right_min < min_width:
        return None

    left_lines = _group_lines(left)
    right_lines = _group_lines(right)
    total_lines = len(left_lines) + len(right_lines)
    if len(left_lines) < _MIN_COLUMN_LINES or len(right_lines) < _MIN_COLUMN_LINES:
        return None
    if total_lines and (
        len(left_lines) / total_lines < _MIN_COLUMN_LINE_SHARE
        or len(right_lines) / total_lines < _MIN_COLUMN_LINE_SHARE
    ):
        return None
    return split


def _render_lines(lines: list[_Line]) -> list[str]:
    """Render lines top-to-bottom; large vertical gaps become blank lines."""
    ordered = sorted(lines, key=lambda line: (-line.center_y, line.x0))
    if not ordered:
        return []
    heights = [line.height for line in ordered if line.height > 0]
    typical = statistics.median(heights) if heights else 0.0
    output: list[str] = []
    previous: _Line | None = None
    for line in ordered:
        if previous is not None and typical > 0:
            gap = previous.bottom - line.top
            if gap > typical * 1.5:
                output.append("")
        text = line.render()
        if text:
            output.append(text)
            previous = line
    return output


def _split_sidebar(rects: list[TextRect], page_width: float) -> tuple[list[TextRect], list[TextRect]]:
    """Split vertical margin annotations from the page body.

    A sidebar is a cluster of narrow rectangles (width < 12% of the page) that
    sits in the left/right margin and spans several text lines.  Textbook
    annotations such as the vertical ``片式元件（Chip）类封装`` label would
    otherwise be merged into body lines that share the same y coordinate.
    """
    if page_width <= 0:
        return [], rects
    narrow = [rect for rect in rects if rect.width < page_width * _SIDEBAR_WIDTH_RATIO]
    margin_groups = [
        [rect for rect in narrow if rect.x0 < page_width * _SIDEBAR_LEFT_EDGE_RATIO],
        [rect for rect in narrow if rect.x1 > page_width * _SIDEBAR_RIGHT_EDGE_RATIO],
    ]
    sidebar: list[TextRect] = []
    for group in margin_groups:
        if not group:
            continue
        characters = sum(len(rect.text.strip()) for rect in group)
        span = max(rect.y1 for rect in group) - min(rect.y0 for rect in group)
        typical_height = statistics.median(rect.height for rect in group)
        width = max(rect.x1 for rect in group) - min(rect.x0 for rect in group)
        if characters < _SIDEBAR_MIN_CHARS:
            continue
        if width >= page_width * _SIDEBAR_WIDTH_RATIO:
            continue
        if span <= typical_height or span < width:
            continue
        sidebar.extend(group)
    if not sidebar:
        return [], rects
    sidebar_ids = {id(rect) for rect in sidebar}
    body = [rect for rect in rects if id(rect) not in sidebar_ids]
    return sidebar, body


def _render_sidebar(rects: list[TextRect]) -> str:
    parts = [
        text
        for text in (
            line.render() for line in sorted(_group_lines(rects), key=lambda line: -line.center_y)
        )
        if text
    ]
    return _join_fragments(parts)


def _order_body(rects: list[TextRect], page_width: float) -> str:
    split = _column_split(rects, page_width)
    if split is None:
        return "\n".join(_render_lines(_group_lines(rects)))

    spanning_floor = page_width * _SPANNING_WIDTH_RATIO
    spanning = [rect for rect in rects if rect.width > spanning_floor]
    body = [rect for rect in rects if rect.width <= spanning_floor]
    left = [rect for rect in body if rect.center_x < split]
    right = [rect for rect in body if rect.center_x >= split]

    left_lines = _group_lines(left)
    right_lines = _group_lines(right)
    spanning_lines = sorted(_group_lines(spanning), key=lambda line: -line.center_y)

    def band(rect: TextRect) -> int:
        return sum(1 for line in spanning_lines if line.center_y > rect.center_y)

    left_bands: dict[int, list[_Line]] = {}
    right_bands: dict[int, list[_Line]] = {}
    for line in left_lines:
        left_bands.setdefault(band(line.items[0]), []).append(line)
    for line in right_lines:
        right_bands.setdefault(band(line.items[0]), []).append(line)

    output: list[str] = []
    for index in range(len(spanning_lines) + 1):
        output.extend(_render_lines(left_bands.get(index, [])))
        output.extend(_render_lines(right_bands.get(index, [])))
        if index < len(spanning_lines):
            output.extend(_render_lines([spanning_lines[index]]))
    return "\n".join(output)


def order_rects(rects: list[TextRect], page_width: float, page_height: float) -> str:
    """Order already-extracted text rectangles into reading-order text.

    Vertical margin annotations (sidebars) are emitted as one block *after* the
    page body so they never interleave with body lines.  The block is joined
    top-to-bottom into a single paragraph.
    """
    del page_height  # kept for callers that want a symmetric signature
    cleaned = [
        TextRect(
            text=rect.text,
            x0=min(rect.x0, rect.x1),
            y0=min(rect.y0, rect.y1),
            x1=max(rect.x0, rect.x1),
            y1=max(rect.y0, rect.y1),
        )
        for rect in rects
        if rect.text and rect.text.strip()
    ]
    if not cleaned:
        return ""

    sidebar, body = _split_sidebar(cleaned, page_width)
    body_text = _order_body(body, page_width)
    if not sidebar:
        return body_text
    sidebar_text = _render_sidebar(sidebar)
    if body_text:
        return f"{body_text}\n\n{sidebar_text}"
    return sidebar_text


def pdf_page_ordered_text(page, max_seconds: float = DEFAULT_MAX_PAGE_SECONDS) -> str:
    """Extract one pypdfium2 page in coordinate reading order.

    Raises :class:`ReadingOrderUnavailable` when the page is malformed or takes
    longer than ``max_seconds`` so the caller can fall back to the legacy text.
    """
    started = time.monotonic()
    textpage = page.get_textpage()
    try:
        count = int(textpage.count_rects())
        rects: list[TextRect] = []
        for index in range(count):
            if index and index % 200 == 0 and time.monotonic() - started > max_seconds:
                raise ReadingOrderUnavailable("page text extraction exceeded the time budget")
            left, bottom, right, top = textpage.get_rect(index)
            text = textpage.get_text_bounded(left, bottom, right, top)
            if text and text.strip():
                rects.append(TextRect(text, left, bottom, right, top))
        width, _height = page.get_size()
        ordered = order_rects(rects, float(width), float(_height))
        if time.monotonic() - started > max_seconds:
            raise ReadingOrderUnavailable("page reading order exceeded the time budget")
        return ordered
    finally:
        try:
            textpage.close()
        except Exception:
            pass


def _pdf_ordered_text(page, max_seconds: float = DEFAULT_MAX_PAGE_SECONDS) -> str:
    """Contract entry point: ``page`` is a pypdfium2 page object."""
    return pdf_page_ordered_text(page, max_seconds)
