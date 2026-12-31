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
_MIN_COLUMN_BALANCE = 0.5
_SIDEBAR_WIDTH_RATIO = 0.12
_SIDEBAR_LEFT_EDGE_RATIO = 0.18
_SIDEBAR_RIGHT_EDGE_RATIO = 0.92
_SIDEBAR_MIN_CHARS = 3
_AMBIGUOUS_FRAGMENT_THRESHOLD = 40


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
        pieces: list[tuple[str, float, float, float]] = []
        for item in sorted(self.items, key=lambda rect: rect.x0):
            text = item.text.replace("\ufffe", "-").replace("\x02", "-")
            if not text.strip():
                continue
            if pieces:
                previous, _prev_x0, _prev_x1, _prev_height = pieces[-1]
                # Adjacent pypdfium2 rects can share a boundary character, or
                # split one Latin word at a font/style boundary.
                limit = min(len(previous), len(text), 8)
                for overlap in range(limit, 0, -1):
                    if previous[-overlap:] == text[:overlap]:
                        pieces[-1] = (
                            previous + text[overlap:],
                            _prev_x0,
                            max(_prev_x1, item.x1),
                            max(_prev_height, item.height),
                        )
                        text = ""
                        break
            if text:
                pieces.append((text, item.x0, item.x1, item.height))

        merged = ""
        previous_x1 = 0.0
        previous_height = 0.0
        for text, x0, x1, height in pieces:
            if merged and _needs_separator(merged, text):
                gap = x0 - previous_x1
                # Fragments split by style/font stay inside the same word;
                # only a real horizontal gap is a word space.
                if gap >= max(1.5, min(previous_height, height) * 0.25):
                    merged += " "
            merged += text
            previous_x1 = x1
            previous_height = height
        return re.sub(r"\s+", " ", merged).strip()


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
    """Return the gutter x-coordinate when the page looks like two columns.

    pypdfium2 frequently exposes a single visual column as many text fragments
    (one per style/font run), so clustering rect centres is unreliable: the
    centres are dense inside a column and the largest centre gap can sit inside
    a column.  Instead, score candidate x positions by how many text rects
    cross them.  A real gutter is a clear vertical channel; only spanning
    blocks (titles, abstracts, headings) cross it.
    """
    if page_width <= 0 or len(rects) < _MIN_COLUMN_LINES * 2:
        return None
    spanning_floor = page_width * _SPANNING_WIDTH_RATIO
    candidates = [rect for rect in rects if rect.width <= spanning_floor and rect.width > 0]
    if len(candidates) < _MIN_COLUMN_LINES * 2:
        return None

    min_gutter = max(_MIN_GUTTER_POINTS, page_width * _GUTTER_WIDTH_RATIO)
    start = page_width * 0.25
    end = page_width * 0.75
    step = 1.0
    samples: list[tuple[float, int]] = []
    x = start
    while x <= end:
        crossing = sum(1 for rect in candidates if rect.x0 < x < rect.x1)
        samples.append((x, crossing))
        x += step
    if not samples:
        return None

    lowest = min(crossing for _x, crossing in samples)
    # Prefer the middle of the widest clear channel; tie-break towards page
    # centre so equal gutters on a noisy page still pick the central one.
    runs: list[list[tuple[float, int]]] = []
    current: list[tuple[float, int]] = []
    for sample in samples:
        if sample[1] == lowest:
            current.append(sample)
        else:
            if current:
                runs.append(current)
                current = []
    if current:
        runs.append(current)
    if not runs:
        return None
    widest = max(runs, key=lambda run: (run[-1][0] - run[0][0], -abs((run[0][0] + run[-1][0]) / 2 - page_width / 2)))
    split = (widest[0][0] + widest[-1][0]) / 2.0
    if abs(split - page_width / 2) > page_width * 0.25:
        return None

    # Only rects wholly on one side participate in column geometry; anything
    # crossing the gutter is a spanning block handled separately.
    tolerance = 0.5
    left = [rect for rect in candidates if rect.x1 <= split + tolerance]
    right = [rect for rect in candidates if rect.x0 >= split - tolerance]
    if len(left) < _MIN_COLUMN_LINES or len(right) < _MIN_COLUMN_LINES:
        return None
    if len(left) + len(right) < len(candidates) * 0.60:
        return None

    left_x0s = sorted(rect.x0 for rect in left)
    left_x1s = sorted(rect.x1 for rect in left)
    right_x0s = sorted(rect.x0 for rect in right)
    right_x1s = sorted(rect.x1 for rect in right)

    def quantile(values: list[float], fraction: float) -> float:
        return values[int((len(values) - 1) * fraction)]

    # Use robust extents instead of raw min/max: a single full-width abstract
    # fragment or table cell sitting near the gutter must not make a real
    # two-column page look like one column.
    left_min = quantile(left_x0s, 0.05)
    left_max = quantile(left_x1s, 0.95)
    right_min = quantile(right_x0s, 0.05)
    right_max = quantile(right_x1s, 0.95)
    if left_max > split or right_min < split:
        return None
    if right_min - left_max < min_gutter:
        return None

    left_width = left_max - left_min
    right_width = right_max - right_min
    union_span = max(left_max, right_max) - min(left_min, right_min)
    non_overlap = left_width + right_width
    if union_span <= 0 or non_overlap / page_width < _MIN_NON_OVERLAP_RATIO:
        return None

    min_width = page_width * _MIN_COLUMN_WIDTH_RATIO
    if left_width < min_width or right_width < min_width:
        return None
    if min(left_width, right_width) / max(left_width, right_width) < _MIN_COLUMN_BALANCE:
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
    """Render lines top-to-bottom; paragraph gaps become blank lines.

    Compare each baseline pitch with the page/column median pitch instead of
    comparing the glyph gap with glyph height.  Double-spaced manuscripts have
    a larger gap than 1.5x glyph height on *every* line; measuring against the
    median pitch keeps those lines in one paragraph while still detecting the
    larger blank-line gap between real paragraphs.
    """
    ordered = sorted(lines, key=lambda line: (-line.center_y, line.x0))
    if not ordered:
        return []
    pitches = [
        previous.center_y - line.center_y
        for previous, line in zip(ordered, ordered[1:])
        if previous.center_y > line.center_y
    ]
    typical_pitch = statistics.median(pitches) if pitches else 0.0
    output: list[str] = []
    previous: _Line | None = None
    for line in ordered:
        if previous is not None and typical_pitch > 0:
            pitch = previous.center_y - line.center_y
            if pitch > typical_pitch * 1.6:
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
    # Estimate the body column edges from wide text rects (sidebar notes are
    # narrow).  A fragment that merely starts near the left margin, like a
    # short first word of a body line, must not be mistaken for a sidebar.
    wide = [
        rect
        for rect in rects
        if page_width * 0.15 <= rect.width <= page_width * 0.95
    ]
    if wide:
        edge_slop = page_width * 0.003
        left_edge = min(rect.x0 for rect in wide) - edge_slop
        right_edge = max(rect.x1 for rect in wide) + edge_slop
    else:
        left_edge = page_width * _SIDEBAR_LEFT_EDGE_RATIO
        right_edge = page_width * _SIDEBAR_RIGHT_EDGE_RATIO
    narrow = [rect for rect in rects if rect.width < page_width * _SIDEBAR_WIDTH_RATIO]
    margin_groups = [
        [rect for rect in narrow if rect.x0 < left_edge],
        [rect for rect in narrow if rect.x1 > right_edge],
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

    # Partition before grouping: grouping the whole page first lets a tall
    # right-column formula/table rect vertically overlap several left-column
    # text lines and merge them into one row.
    tolerance = 0.5
    left_rects: list[TextRect] = []
    right_rects: list[TextRect] = []
    crossing_rects: list[TextRect] = []
    for rect in rects:
        if rect.x1 <= split + tolerance:
            left_rects.append(rect)
        elif rect.x0 >= split - tolerance:
            right_rects.append(rect)
        else:
            crossing_rects.append(rect)

    left_lines = _group_lines(left_rects)
    right_lines = _group_lines(right_rects)
    spanning_lines = _group_lines(crossing_rects)
    min_gutter = max(_MIN_GUTTER_POINTS, page_width * _GUTTER_WIDTH_RATIO)

    # Re-join fragments of a full-width line (title, abstract, caption) only
    # when both halves sit at the same height and the gap is smaller than a
    # real column gutter.  Normal left/right body lines at the same y have a
    # wide gutter and stay separate.
    remaining_left: list[_Line] = []
    remaining_right = list(right_lines)
    for left in left_lines:
        match: _Line | None = None
        for candidate in remaining_right:
            center_gap = abs(left.center_y - candidate.center_y)
            vertical_limit = max(left.height, candidate.height, 1.0) * 0.5
            horizontal_gap = candidate.x0 - left.x1
            if center_gap <= vertical_limit and -tolerance <= horizontal_gap < min_gutter:
                match = candidate
                break
        if match is None:
            remaining_left.append(left)
        else:
            remaining_right.remove(match)
            items = left.items + match.items
            spanning_lines.append(
                _Line(items, max(item.y1 for item in items), min(item.y0 for item in items))
            )

    # A full-width row is often split by the PDF into a left fragment, a
    # crossing fragment (one rect spans the gutter) and/or a right fragment.
    # Merge any touching pieces on the same visual row; adjacent columns with a
    # real gutter are farther apart than min_gutter and stay separate.
    def merge_adjacent(line: _Line) -> tuple[_Line, bool]:
        merged = False
        while True:
            found = False
            for pieces in (remaining_left, remaining_right):
                for candidate in list(pieces):
                    first, second = (line, candidate) if line.x0 <= candidate.x0 else (candidate, line)
                    center_gap = abs(line.center_y - candidate.center_y)
                    vertical_limit = max(line.height, candidate.height, 1.0) * 0.5
                    horizontal_gap = second.x0 - first.x1
                    if center_gap <= vertical_limit and -tolerance <= horizontal_gap < min_gutter:
                        items = line.items + candidate.items
                        line = _Line(
                            items,
                            max(item.y1 for item in items),
                            min(item.y0 for item in items),
                        )
                        pieces.remove(candidate)
                        merged = True
                        found = True
                        break
                if found:
                    break
            if not found:
                return line, merged

    merged_spans: list[_Line] = []
    for span in spanning_lines:
        while True:
            span, changed = merge_adjacent(span)
            if not changed:
                break
        merged_spans.append(span)
    spanning_lines = merged_spans

    spanning_lines.sort(key=lambda line: -line.center_y)

    def band(rect: TextRect) -> int:
        return sum(1 for line in spanning_lines if line.center_y > rect.center_y)

    left_bands: dict[int, list[_Line]] = {}
    right_bands: dict[int, list[_Line]] = {}
    for line in remaining_left:
        left_bands.setdefault(band(line.items[0]), []).append(line)
    for line in remaining_right:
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
        _sidebar, body = _split_sidebar(cleaned, float(width))
        # Complex pages with figures/tables can hide the column gutter from the
        # candidate scan (e.g. page 11 of the solder-joint review: only a few
        # body lines around full-width figures).  If the page has many text
        # fragments but no confident column split, let the caller fall back to
        # the PDF content-stream order instead of interleaving columns.
        if len(cleaned) >= _AMBIGUOUS_FRAGMENT_THRESHOLD and _column_split(body, float(width)) is None:
            raise ReadingOrderUnavailable("ambiguous multi-column layout")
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
