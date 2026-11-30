"""Dependency-free Markdown and CJK/Latin sentence-aware text chunker."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, List, Sequence, Tuple

# Covers CJK Unified Ideographs, Extension A, Compatibility Ideographs,
# Japanese Kana, and Korean Hangul.
_CJK_RE = re.compile(
    r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u3040-\u30ff\uac00-\ud7af]"
)
_WORD_RE = re.compile(r"[A-Za-z0-9_]+")
_HEADING_LINE_RE = re.compile(r"^\s*#{1,6}\s+\S")
_SENTENCE_END_RE = re.compile(
    r"(?:[。！？；]+|[.!?;]+(?=\s|$))[”’」』）】》\"'\)\]]*"
)
_CLAUSE_END_RE = re.compile(
    r"(?:[，、：]+|[,:]+(?=\s|$))[”’」』）】》\"'\)\]]*"
)

# (unit_text, separator_before_unit, estimated_units)
_Unit = Tuple[str, str, int]


def estimate_chunk_units(text: str) -> int:
    """Fast mixed-language token-like size estimator.

    Counts each CJK character as 1 unit and each normal Latin/numeric word as
    1 unit, scaling very long unbroken tokens by ~4 chars/unit so giant
    unbroken strings are properly bounded.
    """
    stripped = (text or "").strip()
    if not stripped:
        return 0

    cjk_count = len(_CJK_RE.findall(stripped))
    word_units = 0
    word_chars = 0
    for match in _WORD_RE.finditer(stripped):
        length = match.end() - match.start()
        word_chars += length
        word_units += 1 if length <= 16 else (length + 3) // 4

    non_ws_chars = sum(1 for ch in stripped if not ch.isspace())
    other_chars = max(0, non_ws_chars - cjk_count - word_chars)
    other_units = other_chars // 4
    return max(1, cjk_count + word_units + other_units)


def _is_heading_block(block: str) -> bool:
    lines = [line for line in block.split("\n") if line.strip()]
    return bool(lines) and all(_HEADING_LINE_RE.match(line) for line in lines)


def _split_markdown_paragraphs(text: str) -> List[str]:
    """Split on blank lines and attach standalone Markdown headings to the next block."""
    raw_blocks = [block.strip() for block in re.split(r"\n{2,}", text) if block.strip()]
    paragraphs: List[str] = []
    pending_headings: List[str] = []

    for block in raw_blocks:
        if _is_heading_block(block):
            pending_headings.append(block)
            continue
        if pending_headings:
            paragraphs.append("\n\n".join([*pending_headings, block]))
            pending_headings.clear()
        else:
            paragraphs.append(block)

    if pending_headings:
        paragraphs.append("\n\n".join(pending_headings))
    return paragraphs


def _split_by_pattern(
    text: str,
    pattern: re.Pattern[str],
    *,
    skip_leading_list_number: bool = False,
) -> List[Tuple[str, str]]:
    """Split a line at punctuation boundaries while keeping inter-segment spacing."""
    stripped = text.strip()
    if not stripped:
        return []

    parts: List[Tuple[str, str]] = []
    start = 0
    pending_sep = ""
    n = len(stripped)

    for match in pattern.finditer(stripped):
        end = match.end()
        candidate = stripped[start:end].strip()
        if not candidate:
            continue
        if skip_leading_list_number and start == 0 and re.fullmatch(r"\d+\.", candidate):
            continue
        parts.append((candidate, pending_sep))
        ws_end = end
        while ws_end < n and stripped[ws_end] in " \t":
            ws_end += 1
        pending_sep = " " if ws_end > end else ""
        start = ws_end

    if start < n:
        tail = stripped[start:].strip()
        if tail:
            parts.append((tail, pending_sep))
    return parts


def _hard_slice_text(text: str, *, chunk_size: int, chunk_overlap: int) -> List[str]:
    """Fallback character slicer for giant unbroken tokens."""
    stripped = text.strip()
    if not stripped:
        return []
    if estimate_chunk_units(stripped) <= chunk_size:
        return [stripped]

    # Pure ASCII scales at ~4 chars/unit (and up to 16 chars for chunk_size=1).
    max_chars_upper = max(16, chunk_size * 4)
    chunks: List[str] = []
    n = len(stripped)
    start = 0

    while start < n:
        hi = min(n, start + max_chars_upper)
        if estimate_chunk_units(stripped[start:hi]) <= chunk_size:
            end = hi
        else:
            lo = start + 1
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if estimate_chunk_units(stripped[start:mid]) <= chunk_size:
                    lo = mid
                else:
                    hi = mid - 1
            end = lo

        piece = stripped[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= n:
            break

        if chunk_overlap > 0:
            span = end - start
            overlap_chars = min(
                max(1, (span * chunk_overlap) // max(chunk_size, 1)),
                span // 2,
            )
            start = max(start + 1, end - overlap_chars)
        else:
            start = end
    return chunks


def _split_oversized_sentence(
    sentence: str,
    first_sep: str,
    *,
    chunk_size: int,
    chunk_overlap: int,
) -> List[_Unit]:
    """Break a sentence exceeding chunk_size into clause, word, or hard-sliced units."""
    clauses = _split_by_pattern(sentence, _CLAUSE_END_RE)
    if len(clauses) == 1:
        words = [w for w in sentence.split() if w]
        if len(words) > 1:
            clauses = [(words[0], "")] + [(word, " ") for word in words[1:]]

    units: List[_Unit] = []
    for index, (piece, sep) in enumerate(clauses):
        piece_sep = first_sep if index == 0 else sep
        size = estimate_chunk_units(piece)
        if size <= chunk_size:
            units.append((piece, piece_sep, size))
            continue

        words = [w for w in piece.split() if w]
        if len(words) > 1:
            for w_idx, word in enumerate(words):
                w_sep = piece_sep if w_idx == 0 else " "
                w_size = estimate_chunk_units(word)
                if w_size <= chunk_size:
                    units.append((word, w_sep, w_size))
                else:
                    for s_idx, hard_piece in enumerate(
                        _hard_slice_text(word, chunk_size=chunk_size, chunk_overlap=chunk_overlap)
                    ):
                        units.append(
                            (
                                hard_piece,
                                w_sep if s_idx == 0 else "",
                                estimate_chunk_units(hard_piece),
                            )
                        )
        else:
            for s_idx, hard_piece in enumerate(
                _hard_slice_text(piece, chunk_size=chunk_size, chunk_overlap=chunk_overlap)
            ):
                units.append(
                    (
                        hard_piece,
                        piece_sep if s_idx == 0 else "",
                        estimate_chunk_units(hard_piece),
                    )
                )
    return units


def _split_line_to_units(
    line: str,
    first_sep: str,
    *,
    chunk_size: int,
    chunk_overlap: int,
) -> List[_Unit]:
    line_size = estimate_chunk_units(line)
    if line_size <= chunk_size:
        return [(line, first_sep, line_size)]

    sentences = _split_by_pattern(
        line,
        _SENTENCE_END_RE,
        skip_leading_list_number=True,
    )
    units: List[_Unit] = []
    for index, (sentence, sep) in enumerate(sentences):
        sent_sep = first_sep if index == 0 else sep
        size = estimate_chunk_units(sentence)
        if size <= chunk_size:
            units.append((sentence, sent_sep, size))
        else:
            units.extend(
                _split_oversized_sentence(
                    sentence,
                    sent_sep,
                    chunk_size=chunk_size,
                    chunk_overlap=chunk_overlap,
                )
            )
    return units


def _split_paragraph_to_units(
    paragraph: str,
    first_sep: str,
    *,
    chunk_size: int,
    chunk_overlap: int,
) -> List[_Unit]:
    para_size = estimate_chunk_units(paragraph)
    if para_size <= chunk_size:
        return [(paragraph, first_sep, para_size)]

    raw_lines = paragraph.split("\n")
    segments: List[Tuple[str, str]] = []
    blank_seen = False
    for raw_line in raw_lines:
        stripped = raw_line.strip()
        if not stripped:
            if segments:
                blank_seen = True
            continue
        sep = "\n\n" if blank_seen else "\n"
        segments.append((stripped, sep if segments else first_sep))
        blank_seen = False

    if not segments:
        return []

    # Keep standalone Markdown headings attached to the first sentence unit of
    # the body so oversized heading+paragraph blocks never emit an orphan heading.
    units: List[_Unit] = []
    pending_headings: List[Tuple[str, str]] = []

    for seg_text, seg_sep in segments:
        if _HEADING_LINE_RE.match(seg_text):
            pending_headings.append((seg_text, seg_sep))
            continue

        seg_units = _split_line_to_units(
            seg_text,
            seg_sep,
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
        )
        if not seg_units:
            continue

        if pending_headings:
            heading_first_sep = pending_headings[0][1]
            heading_parts = [pending_headings[0][0]]
            for h_text, h_sep in pending_headings[1:]:
                heading_parts.append(h_sep)
                heading_parts.append(h_text)
            heading_prefix = "".join(heading_parts)
            combined_first = f"{heading_prefix}{seg_sep}{seg_units[0][0]}"
            combined_size = estimate_chunk_units(combined_first)
            if combined_size <= chunk_size:
                seg_units[0] = (combined_first, heading_first_sep, combined_size)
            else:
                units.extend(
                    _split_line_to_units(
                        heading_prefix,
                        heading_first_sep,
                        chunk_size=chunk_size,
                        chunk_overlap=chunk_overlap,
                    )
                )
            pending_headings.clear()

        units.extend(seg_units)

    if pending_headings:
        heading_first_sep = pending_headings[0][1]
        heading_parts = [pending_headings[0][0]]
        for h_text, h_sep in pending_headings[1:]:
            heading_parts.append(h_sep)
            heading_parts.append(h_text)
        units.extend(
            _split_line_to_units(
                "".join(heading_parts),
                heading_first_sep,
                chunk_size=chunk_size,
                chunk_overlap=chunk_overlap,
            )
        )

    return units


def _tail_overlap_units(text: str, max_units: int) -> List[_Unit]:
    """Extract trailing sentence units from a larger block for cross-paragraph overlap."""
    if max_units <= 0 or not text:
        return []

    sentences: List[_Unit] = []
    blank_seen = False
    for raw_line in text.split("\n"):
        stripped = raw_line.strip()
        if not stripped:
            if sentences:
                blank_seen = True
            continue
        if _HEADING_LINE_RE.match(stripped):
            blank_seen = False
            continue
        line_sep = "\n\n" if blank_seen else "\n"
        line_parts = _split_by_pattern(
            stripped,
            _SENTENCE_END_RE,
            skip_leading_list_number=True,
        )
        for index, (sent, sep) in enumerate(line_parts):
            effective_sep = (line_sep if sentences else "") if index == 0 else sep
            sentences.append((sent, effective_sep, estimate_chunk_units(sent)))
        blank_seen = False

    if len(sentences) <= 1:
        return []

    picked: List[_Unit] = []
    used = 0
    for item in reversed(sentences):
        if used + item[2] > max_units:
            break
        picked.append(item)
        used += item[2]
    picked.reverse()
    return picked


def _render_units(items: Sequence[_Unit]) -> str:
    if not items:
        return ""
    parts = [items[0][0]]
    for text, sep, _ in items[1:]:
        parts.append(sep)
        parts.append(text)
    return "".join(parts).strip()


def split_text_into_chunks(
    content: str,
    *,
    chunk_size: int = 512,
    chunk_overlap: int = 64,
) -> List[str]:
    """Split Markdown/CJK/Latin text into bounded, sentence-aware chunks."""
    if not content or not content.strip():
        return []

    effective_size = max(1, int(chunk_size))
    max_overlap = max(0, (effective_size // 2) - 1) if effective_size > 2 else 0
    effective_overlap = max(0, min(int(chunk_overlap), max_overlap))

    normalized = content.replace("\r\n", "\n").replace("\r", "\n").strip()
    paragraphs = _split_markdown_paragraphs(normalized)

    all_units: List[_Unit] = []
    for p_idx, paragraph in enumerate(paragraphs):
        p_sep = "" if p_idx == 0 else "\n\n"
        all_units.extend(
            _split_paragraph_to_units(
                paragraph,
                p_sep,
                chunk_size=effective_size,
                chunk_overlap=effective_overlap,
            )
        )

    if not all_units:
        return []

    chunks: List[str] = []
    current: List[_Unit] = []
    current_size = 0

    for unit in all_units:
        unit_size = unit[2]
        would_overflow = current_size + unit_size > effective_size
        if not would_overflow and current and current_size + unit_size + len(current) > effective_size:
            would_overflow = estimate_chunk_units(_render_units([*current, unit])) > effective_size

        if current and would_overflow:
            rendered = _render_units(current)
            if rendered:
                chunks.append(rendered)

            overlap_items: List[_Unit] = []
            overlap_size = 0
            overlap_budget = min(effective_overlap, max(0, effective_size - unit_size))
            if overlap_budget > 0:
                for prev in reversed(current):
                    if _is_heading_block(prev[0]):
                        break
                    if overlap_size + prev[2] > overlap_budget:
                        break
                    overlap_items.append(prev)
                    overlap_size += prev[2]
                overlap_items.reverse()

                if not overlap_items and current:
                    overlap_items = _tail_overlap_units(current[-1][0], overlap_budget)
                    overlap_size = sum(item[2] for item in overlap_items)

                while (
                    overlap_items
                    and estimate_chunk_units(_render_units([*overlap_items, unit])) > effective_size
                ):
                    removed = overlap_items.pop(0)
                    overlap_size -= removed[2]

            current = overlap_items
            current_size = overlap_size

        current.append(unit)
        current_size += unit_size

    if current:
        rendered = _render_units(current)
        if rendered:
            chunks.append(rendered)

    return chunks


@dataclass(frozen=True)
class TextChunkNode:
    """Minimal node adapter compatible with callers expecting `.get_content()`."""

    text: str
    metadata: dict[str, Any] = field(default_factory=dict)

    def get_content(self) -> str:
        return self.text


class TextChunkSplitter:
    """Lightweight dependency-free adapter replacing LlamaIndex SentenceSplitter."""

    def __init__(self, chunk_size: int = 512, chunk_overlap: int = 64) -> None:
        self.chunk_size = max(1, int(chunk_size))
        self.chunk_overlap = max(0, int(chunk_overlap))

    def split_text(self, text: str) -> List[str]:
        return split_text_into_chunks(
            text,
            chunk_size=self.chunk_size,
            chunk_overlap=self.chunk_overlap,
        )

    def get_nodes_from_documents(self, docs: Sequence[Any]) -> List[TextChunkNode]:
        nodes: List[TextChunkNode] = []
        for doc in docs:
            if isinstance(doc, str):
                text = doc
                metadata: dict[str, Any] = {}
            else:
                text = str(
                    getattr(doc, "text", None)
                    or (doc.get_content() if hasattr(doc, "get_content") else "")
                )
                raw_meta = getattr(doc, "metadata", None)
                metadata = dict(raw_meta) if isinstance(raw_meta, dict) else {}
            for chunk in self.split_text(text):
                nodes.append(TextChunkNode(text=chunk, metadata=dict(metadata)))
        return nodes
