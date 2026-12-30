"""Tier 0 lossless deterministic question source extraction, cross-file pairing, and sync.

Design principles:
- Zero LLM tokens: parses exam papers, textbook chapters, and structured JSON banks
  deterministically with zero fixed caps on item count, stem length, options, or answers.
- Lossless structure: preserves shared passage context, parent/sub-question hierarchies
  (`parent_ref`, `part_path`, `shared_context`), duplicate section numbering (`s1:q1`, `s2:q1`),
  compact answer tables (`1-5 ABCDA`), sibling-folder cross-file answer binding, and
  multimodal `page_image_refs` for visual questions.
- Versioned & idempotent: deactivates stale `source_revision` rows while preserving history,
  compatible with both SQLite and PostgreSQL.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.material import Chapter, Material
from app.models.question_distillation import QuestionAnalysis, QuestionSource
from app.services.folder_mindmap_service import parse_material_folder_parts
from app.services.material_distillation_service import content_hash
from app.services.textbook_exercises import (
    _ANSWER_HEADING,
    _CIRCLED_ITEM,
    _CIRCLED_STATEMENT_SUMMARY,
    _HEADING as _TEXTBOOK_EXERCISE_HEADING,
    _INLINE_ANSWER_SUFFIX,
    _OPTION_LINE,
    _PAREN_ITEM,
    _SECTION_BANNER,
    _STOP as _TEXTBOOK_STOP,
    _TOP_ITEM,
    _VISUAL_REF,
    _extract_sub_answer,
    _parse_answer_map_lines,
    _parse_option_line,
    _strip_page_prefix,
    parse_exercises_extended,
)

VALID_ANSWER_ORIGINS: frozenset[str] = frozenset({
    "official_key",
    "cross_file_key",
    "inline_key",
    "user_corrected",
    "model_derived",
    "none",
})
VERIFIABLE_ANSWER_ORIGINS: frozenset[str] = frozenset({
    "official_key",
    "cross_file_key",
    "inline_key",
})

_EXAM_INLINE_ANSWER_LINE_RE = re.compile(
    r"^(?:【?(?:参考答案|标准答案|答案(?:与|及)?解析|解析|解答|参考解答|答案)】?|answer|solution)\s*[：:]\s*(.*)$",
    re.I,
)
_SHARED_PASSAGE_RE = re.compile(
    r"(?:(?:阅读|根据|结合|依据).{0,24}(?:回答|完成|做|解答).{0,10}(?:第\s*)?(\d{1,3})\s*(?:[-~～—–－]|至|到)\s*(?:第\s*)?(\d{1,3})\s*题|"
    r"(?:第\s*)?(\d{1,3})\s*(?:[-~～—–－]|至|到)\s*(?:第\s*)?(\d{1,3})\s*题\s*共用(?:题干|材料|资料|备选答案|选项)|"
    r"共用(?:题干|材料|资料)\s*[（(]?(?:第\s*)?(\d{1,3})\s*(?:[-~～—–－]|至|到)\s*(?:第\s*)?(\d{1,3})\s*题[）)]?|"
    r"(?:answer|refer\s+to|based\s+on\s+.*)\s+(?:questions?|items?)\s+(\d{1,3})\s*(?:[-~–—]|to|through)\s*(\d{1,3})\b|"
    r"^(?:questions?|items?)\s+(\d{1,3})\s*(?:[-~–—]|to|through)\s*(\d{1,3})\b)",
    re.I,
)
_ANSWER_FILE_RE = re.compile(
    r"参考答案|标准答案|答案(?:与|及)?解析|答案|解析|解答|"
    r"(?<![a-z])(?:answers?|solutions?|answer[\s_-]*key|key)(?![a-z])",
    re.I,
)
_STRIP_ANSWER_NOISE_RE = re.compile(
    r"(?:参考答案|标准答案|答案(?:与|及)?解析|参考解答|答案解析|答案|解析|解答|"
    r"(?<![a-z])(?:answer[\s_-]*keys?|answers?|solutions?|keys?)(?![a-z]))",
    re.I,
)
_GENERIC_PAPER_WORDS_RE = re.compile(
    r"(?:真题卷|模拟卷|测试卷|试题卷|空白卷|原卷|真题|模拟题|试题|试卷|考卷|习题集|习题册|练习题|题库|卷|"
    r"(?<![a-z])(?:exam|paper|test|quiz|questions?|problems?|practice|past)(?![a-z]))",
    re.I,
)
_YEAR_RE = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d)")
_PAGE_FOOTER_RE = re.compile(
    r"^(?:第\s*\d+\s*页\s*(?:[，,/／\s]+共\s*\d+\s*页)?|page\s+\d+\s*(?:of|/)\s*\d+|\d+\s*/\s*\d+\s*页?)$",
    re.I,
)
_WATERMARK_LINE_RE = re.compile(
    r"^(?:公众号\s*[:：]|微信号?\s*[:：]|扫码关注|免费分享|无水印\s*PDF|考研数学.*分册$)",
    re.I,
)


def _normalize_running_header_key(line: str) -> str:
    return re.sub(r"[\s·•・\-—–_]+", "", line)


def _is_structural_or_math_line(line: str) -> bool:
    if (
        line.startswith("#")
        or "$" in line
        or "\\" in line
        or "?" in line
        or "？" in line
    ):
        return True
    return bool(
        _TOP_ITEM.match(line)
        or _OPTION_LINE.match(line)
        or _PAREN_ITEM.match(line)
        or _CIRCLED_ITEM.match(line)
        or _SECTION_BANNER.match(line)
        or _ANSWER_HEADING.match(line)
        or _EXAM_INLINE_ANSWER_LINE_RE.match(line)
    )


def _detect_running_header_lines(text: str) -> set[str]:
    """Detect repeated non-question page running headers/footers across multi-page OCR text."""
    non_empty = [raw.strip() for raw in text.splitlines() if raw.strip()]
    page_marker_indices = [
        idx for idx, ln in enumerate(non_empty) if re.fullmatch(r"\[P\.\d+\]", ln)
    ]
    counts: dict[str, int] = {}
    if page_marker_indices:
        boundary_indices: set[int] = set()
        for p_idx in page_marker_indices:
            for offset in (-2, -1, 1, 2):
                cand = p_idx + offset
                if 0 <= cand < len(non_empty):
                    boundary_indices.add(cand)
        if non_empty:
            boundary_indices.add(0)
            boundary_indices.add(len(non_empty) - 1)
        for idx in sorted(boundary_indices):
            line = non_empty[idx]
            if re.fullmatch(r"\[P\.\d+\]", line) or len(line) > 90:
                continue
            if _is_structural_or_math_line(line):
                continue
            key = _normalize_running_header_key(line)
            if len(key) < 6:
                continue
            counts[key] = counts.get(key, 0) + 1
        return {k for k, v in counts.items() if v >= 2}

    for line in non_empty:
        if len(line) > 90 or line.endswith(("。", "；", ";", "!", "！")):
            continue
        if _is_structural_or_math_line(line):
            continue
        key = _normalize_running_header_key(line)
        if len(key) < 6:
            continue
        counts[key] = counts.get(key, 0) + 1
    return {k for k, v in counts.items() if v >= 3}


def _is_running_page_noise(line: str, repeated_headers: set[str]) -> bool:
    stripped = line.strip()
    if not stripped:
        return True
    if _PAGE_FOOTER_RE.fullmatch(stripped) or _WATERMARK_LINE_RE.search(stripped):
        return True
    if not _is_structural_or_math_line(stripped):
        norm = _normalize_running_header_key(stripped)
        if norm in repeated_headers:
            return True
    return False


def parse_compact_answer_map(text: str) -> dict[str, str]:
    """Parse standard numbered answers, multiline explanations, and compact range tables.

    Supports formats such as ``1. A``, ``2、B ...``, ``第3题：...``, multiline rationales,
    and compact tables like ``1-5 ABCDA``, ``6-10 B C D A A``, ``1~5 TFTFT``, and
    ``1-5 ABCDA 6-10 BCDAA`` with zero character truncation.
    """
    if not text or not text.strip():
        return {}
    flat_map, _ = _parse_answer_map_lines(text.splitlines())
    return flat_map


def _match_shared_passage(line: str) -> tuple[int, int] | None:
    m = _SHARED_PASSAGE_RE.search(line)
    if not m:
        return None
    groups = [g for g in m.groups() if g is not None]
    if len(groups) < 2:
        return None
    start, end = int(groups[0]), int(groups[1])
    if start < 1 or end < start or (end - start) > 100:
        return None
    return start, end


def _build_visual_refs(
    material_id: int | None,
    page_no: int | None,
    needs_visual: bool,
) -> list[dict[str, Any]]:
    if not needs_visual or material_id is None:
        return []
    return [{
        "material_id": int(material_id),
        "page_no": int(page_no) if page_no is not None else None,
        "reason": "visual_ref",
    }]


def _flush_exam_entry(
    entry: dict[str, Any],
    *,
    seen_locators: dict[str, int],
    material_id: int | None,
) -> list[dict[str, Any]]:
    """Convert one accumulated raw exam item (with optional sub-questions) into lossless dicts."""
    base_locator = entry["base_locator"]
    count = seen_locators.get(base_locator, 0) + 1
    seen_locators[base_locator] = count
    locator = base_locator if count == 1 else f"{base_locator}#{count}"

    parent_stem = "\n".join(entry["stem_lines"]).strip()
    parent_options: list[str] = list(entry["options"])
    parent_inline = "\n".join(entry["inline_answer_lines"]).strip()
    passage_context = str(entry.get("passage_context") or "").strip()
    passage_ref = entry.get("passage_ref")
    sub_items: list[dict[str, Any]] = list(entry["sub_items"])

    # Guard against circled statements (①②③) inside a single multiple-choice question.
    if sub_items and all(sub.get("is_circled") for sub in sub_items):
        has_choice_options = bool(parent_options) or any(
            bool(sub.get("options")) for sub in sub_items
        )
        last_sub_text = "\n".join(sub_items[-1].get("stem_lines") or [])
        if has_choice_options and (
            bool(_CIRCLED_STATEMENT_SUMMARY.search(last_sub_text))
            or any(
                re.search(r"[①②③④⑤⑥⑦⑧⑨⑩]", opt)
                for opt in (parent_options + (sub_items[-1].get("options") or []))
            )
        ):
            merged_stem = list(entry["stem_lines"])
            merged_options = list(parent_options)
            merged_answers = list(entry["inline_answer_lines"])
            for sub in sub_items:
                s_lines = list(sub.get("stem_lines") or [])
                if s_lines:
                    merged_stem.append(f"{sub['part_path']} {s_lines[0]}".strip())
                    merged_stem.extend(s_lines[1:])
                merged_options.extend(sub.get("options") or [])
                merged_answers.extend(sub.get("inline_answer_lines") or [])
            parent_stem = "\n".join(merged_stem).strip()
            parent_options = merged_options
            parent_inline = "\n".join(merged_answers).strip()
            sub_items = []

    if sub_items and len(parent_stem) >= 2:
        combined_shared = (
            f"{passage_context}\n\n{parent_stem}".strip()
            if passage_context
            else parent_stem
        )
        emitted: list[dict[str, Any]] = []
        seen_parts: dict[str, int] = {}
        for sub in sub_items:
            sub_stem = "\n".join(sub["stem_lines"]).strip()
            sub_opts = list(sub["options"])
            if not sub_stem and not sub_opts:
                continue
            raw_part = sub["part_path"]
            p_count = seen_parts.get(raw_part, 0) + 1
            seen_parts[raw_part] = p_count
            part_path = raw_part if p_count == 1 else f"{raw_part}#{p_count}"
            sub_inline = "\n".join(sub["inline_answer_lines"]).strip()
            if not sub_inline and parent_inline:
                sub_inline = _extract_sub_answer(parent_inline, part_path)
            sub_page = sub["page_no"] if sub["page_no"] is not None else entry["page_no"]
            vis_text = "\n".join([combined_shared, sub_stem, *sub_opts])
            needs_vis = bool(_VISUAL_REF.search(vis_text))
            raw_item_no = str(entry["raw_item_no"])
            emitted.append({
                "locator": locator,
                "item_no": f"{raw_item_no}{part_path}",
                "raw_item_no": raw_item_no,
                "section_idx": entry["section_idx"],
                "part_path": part_path,
                "parent_ref": locator,
                "shared_context": combined_shared,
                "stem": sub_stem,
                "options": sub_opts,
                "official_answer": sub_inline,
                "answer_origin": "inline_key" if sub_inline else "none",
                "answer_source_ref": None,
                "page_no": sub_page,
                "line_no": sub["line_no"],
                "page_image_refs": _build_visual_refs(material_id, sub_page, needs_vis),
                "needs_visual": needs_vis,
            })
        if emitted:
            return emitted

    if len(parent_stem) < 2 and not parent_options:
        return []

    vis_text = "\n".join([passage_context, parent_stem, *parent_options])
    needs_vis = bool(_VISUAL_REF.search(vis_text))
    return [{
        "locator": locator,
        "item_no": str(entry["raw_item_no"]),
        "raw_item_no": str(entry["raw_item_no"]),
        "section_idx": entry["section_idx"],
        "part_path": "",
        "parent_ref": passage_ref,
        "shared_context": passage_context,
        "stem": parent_stem,
        "options": parent_options,
        "official_answer": parent_inline,
        "answer_origin": "inline_key" if parent_inline else "none",
        "answer_source_ref": None,
        "page_no": entry["page_no"],
        "line_no": entry["line_no"],
        "page_image_refs": _build_visual_refs(material_id, entry["page_no"], needs_vis),
        "needs_visual": needs_vis,
    }]


def extract_exam_items_lossless(
    text: str,
    *,
    title: str = "",
    material_id: int | None = None,
    external_answers: dict[str, str] | None = None,
    answer_source_ref: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Losslessly extract all exam items with zero length/count caps.

    Handles reset numbering across sections (`s1:q1`, `s2:q1`), shared passage blocks,
    parent/sub-question hierarchies, inline/trailing/cross-file answer keys, and
    multimodal visual references (`page_image_refs`).
    """
    del title
    if not text or not text.strip():
        return []

    raw_items: list[dict[str, Any]] = []
    answer_section_lines: list[str] = []
    seen_locators: dict[str, int] = {}
    repeated_headers = _detect_running_header_lines(text)

    section_idx = 0
    in_answer_section = False
    current_page: int | None = None
    current: dict[str, Any] | None = None
    in_inline_answer = False
    inline_answer_target = "sub"

    # Active shared passage state: {"ref", "start", "end", "section_idx", "lines", "collecting"}
    active_passage: dict[str, Any] | None = None

    def flush_current() -> None:
        nonlocal current, in_inline_answer, inline_answer_target
        if current is None:
            return
        emitted = _flush_exam_entry(
            current,
            seen_locators=seen_locators,
            material_id=material_id,
        )
        raw_items.extend(emitted)
        current = None
        in_inline_answer = False
        inline_answer_target = "sub"

    def append_content(content: str) -> None:
        nonlocal in_inline_answer, inline_answer_target
        assert current is not None
        target = current["sub_items"][-1] if current["sub_items"] else None

        if in_inline_answer:
            if inline_answer_target == "sub" and target is not None:
                target["inline_answer_lines"].append(content)
            else:
                current["inline_answer_lines"].append(content)
            return

        m_ans_line = _EXAM_INLINE_ANSWER_LINE_RE.match(content)
        if m_ans_line:
            in_inline_answer = True
            ans_body = m_ans_line.group(1).strip()
            if target is not None and len(current["sub_items"]) == 1 and not current["inline_answer_lines"]:
                inline_answer_target = "sub"
                if ans_body:
                    target["inline_answer_lines"].append(ans_body)
            elif target is not None and inline_answer_target == "sub" and not re.match(r"^[（(]1[）)]", ans_body):
                inline_answer_target = "sub"
                if ans_body:
                    target["inline_answer_lines"].append(ans_body)
            else:
                inline_answer_target = "parent"
                if ans_body:
                    current["inline_answer_lines"].append(ans_body)
            return

        inline = _INLINE_ANSWER_SUFFIX.search(content)
        if inline:
            head = content[:inline.start()].strip()
            tail = content[inline.end():].lstrip("：: ").strip()
            if head:
                if target is not None:
                    target["stem_lines"].append(head)
                else:
                    current["stem_lines"].append(head)
            in_inline_answer = True
            inline_answer_target = "sub" if target is not None else "parent"
            if tail:
                if target is not None:
                    target["inline_answer_lines"].append(tail)
                else:
                    current["inline_answer_lines"].append(tail)
            return

        opts_container = target["options"] if target is not None else current["options"]
        parsed_opts = _parse_option_line(content, opts_container)
        if parsed_opts:
            opts_container.extend(parsed_opts)
            return

        if opts_container:
            opts_container[-1] = f"{opts_container[-1]}\n{content}"
            return

        if target is not None:
            target["stem_lines"].append(content)
        else:
            current["stem_lines"].append(content)

    def start_top_item(item_no: str, rest: str, line_no: int) -> None:
        nonlocal current, in_inline_answer, inline_answer_target, active_passage
        flush_current()
        passage_ctx = ""
        passage_ref = None
        if active_passage is not None:
            if active_passage["section_idx"] != section_idx:
                active_passage = None
            elif item_no.isdigit():
                num_val = int(item_no)
                if active_passage["start"] <= num_val <= active_passage["end"]:
                    active_passage["collecting"] = False
                    passage_ctx = "\n".join(active_passage["lines"]).strip()
                    passage_ref = active_passage["ref"]
                elif num_val > active_passage["end"]:
                    active_passage = None

        base_locator = (
            f"s{section_idx}:q{item_no}" if section_idx > 0 else f"q{item_no}"
        )
        current = {
            "base_locator": base_locator,
            "raw_item_no": item_no,
            "section_idx": section_idx,
            "line_no": line_no,
            "page_no": current_page,
            "passage_context": passage_ctx,
            "passage_ref": passage_ref,
            "stem_lines": [],
            "options": [],
            "inline_answer_lines": [],
            "sub_items": [],
        }
        in_inline_answer = False
        inline_answer_target = "sub"
        if rest:
            append_content(rest)

    for line_no, raw_line in enumerate(text.splitlines(), 1):
        line = raw_line.strip()
        if not line:
            continue
        line, current_page = _strip_page_prefix(line, current_page)
        if not line or _is_running_page_noise(line, repeated_headers):
            continue

        label = line.lstrip("# ").strip("*").strip()
        is_md_heading = raw_line.lstrip().startswith("#")

        if _ANSWER_HEADING.fullmatch(label) and (is_md_heading or _ANSWER_HEADING.fullmatch(line)):
            flush_current()
            active_passage = None
            in_answer_section = True
            continue

        m_ans_head = _EXAM_INLINE_ANSWER_LINE_RE.match(label)
        if m_ans_head:
            ans_tail = m_ans_head.group(1).strip()
            if (
                is_md_heading
                or not ans_tail
                or bool(parse_compact_answer_map(ans_tail))
                or bool(re.match(r"^\d{1,3}\s*[.、．)）]", ans_tail))
            ):
                flush_current()
                active_passage = None
                in_answer_section = True
                if ans_tail:
                    answer_section_lines.append(ans_tail)
                continue

        if in_answer_section:
            answer_section_lines.append(line)
            continue

        if _SECTION_BANNER.match(line):
            flush_current()
            active_passage = None
            section_idx += 1
            continue

        passage_range = _match_shared_passage(line) if not _TOP_ITEM.match(line) else None
        if passage_range is not None:
            flush_current()
            p_start, p_end = passage_range
            p_ref = (
                f"s{section_idx}:p{p_start}-{p_end}"
                if section_idx > 0
                else f"p{p_start}-{p_end}"
            )
            active_passage = {
                "ref": p_ref,
                "start": p_start,
                "end": p_end,
                "section_idx": section_idx,
                "lines": [line],
                "collecting": True,
            }
            continue

        m_top = _TOP_ITEM.match(line)
        if m_top:
            item_no = next((g for g in m_top.groups() if g), str(len(raw_items) + 1))
            rest = line[m_top.end():].strip()
            start_top_item(item_no, rest, line_no)
            continue

        # Collect shared passage body lines before the first numbered question of the passage starts.
        if active_passage is not None and active_passage["collecting"] and current is None:
            active_passage["lines"].append(line)
            continue

        m_sub_p = _PAREN_ITEM.match(line)
        m_sub_c = _CIRCLED_ITEM.match(line)
        if (m_sub_p or m_sub_c) and current is not None and not in_inline_answer and current["stem_lines"]:
            part_label = f"({m_sub_p.group(1)})" if m_sub_p else m_sub_c.group(1)
            rest = line[(m_sub_p or m_sub_c).end():].strip()
            current["sub_items"].append({
                "part_path": part_label,
                "is_circled": bool(m_sub_c),
                "line_no": line_no,
                "page_no": current_page,
                "stem_lines": [rest] if rest else [],
                "options": [],
                "inline_answer_lines": [],
            })
            continue

        if m_sub_p and current is None:
            start_top_item(m_sub_p.group(1), line[m_sub_p.end():].strip(), line_no)
            continue

        if current is None:
            continue

        append_content(line)

    flush_current()

    # Bind trailing paper answer section and external cross-file answers cleanly.
    flat_paper_answers: dict[str, str] = {}
    section_paper_answers: dict[tuple[int, str], str] = {}
    if answer_section_lines:
        flat_paper_answers, section_paper_answers = _parse_answer_map_lines(answer_section_lines)

    raw_no_parents: dict[str, set[str]] = {}
    for item in raw_items:
        raw_no_parents.setdefault(item["raw_item_no"], set()).add(item["locator"])
    unambiguous_nos = {k for k, locs in raw_no_parents.items() if len(locs) == 1}

    ext_map = external_answers or {}
    ext_ref_copy = dict(answer_source_ref) if isinstance(answer_source_ref, dict) else None

    results: list[dict[str, Any]] = []
    for item in raw_items:
        raw_no = item["raw_item_no"]
        sec_i = int(item["section_idx"] or 0)
        part_path = item["part_path"]
        locator = item["locator"]
        full_item_no = item["item_no"]

        if not item["official_answer"]:
            # Priority 2: trailing paper answer section
            paper_ans = ""
            if sec_i > 0 and (sec_i, full_item_no) in section_paper_answers:
                paper_ans = section_paper_answers[(sec_i, full_item_no)]
            elif sec_i > 0 and (sec_i, raw_no) in section_paper_answers:
                paper_ans = (
                    _extract_sub_answer(section_paper_answers[(sec_i, raw_no)], part_path)
                    if part_path
                    else section_paper_answers[(sec_i, raw_no)]
                )
            elif raw_no in unambiguous_nos:
                if part_path and full_item_no in flat_paper_answers:
                    paper_ans = flat_paper_answers[full_item_no]
                elif raw_no in flat_paper_answers:
                    paper_ans = (
                        _extract_sub_answer(flat_paper_answers[raw_no], part_path)
                        if part_path
                        else flat_paper_answers[raw_no]
                    )
            if paper_ans:
                item["official_answer"] = paper_ans
                item["answer_origin"] = "official_key"
                item["answer_source_ref"] = None

        if not item["official_answer"] and ext_map:
            # Priority 3: external cross-file answer map
            ext_ans = ""
            if locator in ext_map:
                ext_ans = str(ext_map[locator]).strip()
            elif part_path and full_item_no in ext_map:
                ext_ans = str(ext_map[full_item_no]).strip()
            elif raw_no in unambiguous_nos and raw_no in ext_map:
                raw_ext = str(ext_map[raw_no]).strip()
                ext_ans = _extract_sub_answer(raw_ext, part_path) if part_path else raw_ext
            if ext_ans:
                item["official_answer"] = ext_ans
                item["answer_origin"] = "cross_file_key"
                item["answer_source_ref"] = dict(ext_ref_copy) if ext_ref_copy else None

        results.append({
            "locator": locator,
            "item_no": full_item_no,
            "part_path": part_path,
            "parent_ref": item["parent_ref"],
            "shared_context": item["shared_context"],
            "stem": item["stem"],
            "options": item["options"],
            "official_answer": item["official_answer"],
            "answer_origin": item["answer_origin"],
            "answer_source_ref": item["answer_source_ref"],
            "page_no": item["page_no"],
            "line_no": item["line_no"],
            "page_image_refs": item["page_image_refs"],
            "needs_visual": item["needs_visual"],
        })

    return results


def _normalize_json_options(raw_options: Any) -> list[str]:
    if not raw_options:
        return []
    if isinstance(raw_options, dict):
        return [f"{str(k).strip()}. {str(v).strip()}".strip() for k, v in raw_options.items() if str(v or "").strip()]
    if isinstance(raw_options, list):
        out: list[str] = []
        for entry in raw_options:
            if isinstance(entry, str):
                s = entry.strip()
                if s:
                    out.append(s)
            elif isinstance(entry, dict):
                label = str(entry.get("label") or entry.get("key") or entry.get("id") or "").strip()
                body = str(entry.get("text") or entry.get("content") or entry.get("value") or "").strip()
                if label and body:
                    out.append(f"{label}. {body}")
                elif body:
                    out.append(body)
        return out
    return []


def _normalize_json_answer(item: dict[str, Any]) -> str:
    raw_ans: Any = None
    for key in ("official_answer", "answer", "correct_answer", "reference_answer", "reference", "key", "solution"):
        if key in item and item[key] not in (None, "", []):
            raw_ans = item[key]
            break
    if isinstance(raw_ans, list):
        ans_text = ", ".join(str(x).strip() for x in raw_ans if str(x).strip())
    elif raw_ans is not None:
        ans_text = str(raw_ans).strip()
    else:
        ans_text = ""

    for exp_key in ("explanation", "analysis", "rationale"):
        exp_val = str(item.get(exp_key) or "").strip()
        if exp_val and exp_val not in ans_text:
            ans_text = f"{ans_text}\n{exp_val}".strip() if ans_text else exp_val
            break
    return ans_text


def extract_structured_json_questions(
    raw_text: str,
    *,
    title: str = "",
) -> list[dict[str, Any]]:
    """Parse structured JSON question lists (`[...]`, `{"questions": [...]}`, `{"items": [...]}`).

    Returns an empty list safely whenever ``raw_text`` is not valid question JSON.
    """
    del title
    if not raw_text or not raw_text.strip():
        return []
    cleaned = raw_text.strip().lstrip("\ufeff")
    if not cleaned.startswith(("{", "[")):
        return []
    try:
        parsed = json.loads(cleaned)
    except (ValueError, TypeError):
        return []

    raw_list: list[Any]
    if isinstance(parsed, list):
        raw_list = parsed
    elif isinstance(parsed, dict):
        if isinstance(parsed.get("questions"), list):
            raw_list = parsed["questions"]
        elif isinstance(parsed.get("items"), list):
            raw_list = parsed["items"]
        else:
            return []
    else:
        return []

    results: list[dict[str, Any]] = []
    for idx, entry in enumerate(raw_list):
        if not isinstance(entry, dict):
            continue
        stem = ""
        for stem_key in ("stem", "question", "question_text", "prompt", "content", "text"):
            val = entry.get(stem_key)
            if isinstance(val, str) and val.strip():
                stem = val.strip()
                break
        if not stem:
            continue

        options = _normalize_json_options(entry.get("options") if "options" in entry else entry.get("choices"))
        shared_context = str(
            entry.get("shared_context")
            or entry.get("passage")
            or entry.get("context")
            or entry.get("material")
            or ""
        ).strip()
        official_answer = _normalize_json_answer(entry)

        raw_origin = str(entry.get("answer_origin") or "").strip()
        if official_answer:
            answer_origin = raw_origin if raw_origin in VALID_ANSWER_ORIGINS and raw_origin != "none" else "official_key"
        else:
            answer_origin = "none"

        raw_item_no = entry.get("item_no") or entry.get("number") or entry.get("id")
        item_no = str(raw_item_no).strip() if raw_item_no not in (None, "") else str(idx + 1)
        part_path = str(entry.get("part_path") or "").strip()
        parent_ref_raw = entry.get("parent_ref")
        parent_ref = str(parent_ref_raw).strip() if parent_ref_raw not in (None, "") else None
        raw_page = entry.get("page_no") if "page_no" in entry else entry.get("page")
        try:
            page_no = int(raw_page) if raw_page is not None and str(raw_page).strip() != "" else None
        except (TypeError, ValueError):
            page_no = None
        raw_line = entry.get("line_no")
        try:
            line_no = int(raw_line) if raw_line is not None and str(raw_line).strip() != "" else None
        except (TypeError, ValueError):
            line_no = None

        vis_text = "\n".join([shared_context, stem, *options])
        needs_visual = bool(
            entry.get("needs_visual")
            or entry.get("images")
            or entry.get("image_url")
            or _VISUAL_REF.search(vis_text)
        )
        raw_refs = entry.get("page_image_refs")
        page_image_refs = list(raw_refs) if isinstance(raw_refs, list) else []
        raw_ans_ref = entry.get("answer_source_ref")
        ans_source_ref = dict(raw_ans_ref) if isinstance(raw_ans_ref, dict) else None

        results.append({
            "locator": f"json:{idx}",
            "item_no": item_no,
            "part_path": part_path,
            "parent_ref": parent_ref,
            "shared_context": shared_context,
            "stem": stem,
            "options": options,
            "official_answer": official_answer,
            "answer_origin": answer_origin,
            "answer_source_ref": ans_source_ref,
            "page_no": page_no,
            "line_no": line_no,
            "page_image_refs": page_image_refs,
            "needs_visual": needs_visual,
        })

    return results


def partition_textbook_content(text: str, *, title: str = "") -> dict[str, str]:
    """Deterministically partition textbook text into body, exercise, and answer zones."""
    if not text or not text.strip():
        return {"body_text": "", "exercise_text": "", "answer_text": ""}

    clean_title = (title or "").strip()
    if _ANSWER_HEADING.fullmatch(clean_title):
        mode = "answer"
    elif _TEXTBOOK_EXERCISE_HEADING.fullmatch(clean_title):
        mode = "exercise"
    else:
        mode = "body"

    body_lines: list[str] = []
    exercise_lines: list[str] = []
    answer_lines: list[str] = []

    for raw in text.splitlines():
        stripped = raw.strip()
        if not stripped:
            if mode == "body":
                body_lines.append(raw)
            elif mode == "exercise":
                exercise_lines.append(raw)
            else:
                answer_lines.append(raw)
            continue

        is_md_heading = raw.lstrip().startswith("#")
        label = stripped.lstrip("# ").strip("*").strip()

        if _TEXTBOOK_EXERCISE_HEADING.fullmatch(label):
            mode = "exercise"
            exercise_lines.append(raw)
            continue

        if _ANSWER_HEADING.fullmatch(label) and (is_md_heading or _ANSWER_HEADING.fullmatch(stripped)):
            mode = "answer"
            answer_lines.append(raw)
            continue

        if mode in ("exercise", "answer") and (is_md_heading or (_TEXTBOOK_STOP.match(stripped) and not _TOP_ITEM.match(stripped))):
            mode = "body"
            body_lines.append(raw)
            continue

        if mode == "body":
            body_lines.append(raw)
        elif mode == "exercise":
            exercise_lines.append(raw)
        else:
            answer_lines.append(raw)

    return {
        "body_text": "\n".join(body_lines).strip(),
        "exercise_text": "\n".join(exercise_lines).strip(),
        "answer_text": "\n".join(answer_lines).strip(),
    }


def _compact_title_key(text: str) -> str:
    return re.sub(r"[\s_\-—–·.。,，()（）\[\]【】/\\:：]+", "", text).casefold()


def _extract_subject_tokens(text: str) -> set[str]:
    """Extract normalized meaningful subject/title tokens excluding year and generic paper/answer words."""
    cleaned = _STRIP_ANSWER_NOISE_RE.sub(" ", text)
    cleaned = _GENERIC_PAPER_WORDS_RE.sub(" ", cleaned)
    cleaned = _YEAR_RE.sub(" ", cleaned)
    tokens: set[str] = set()
    for eng in re.findall(r"[a-z0-9]{2,}", cleaned.casefold()):
        tokens.add(eng)
    for zh_run in re.findall(r"[\u4e00-\u9fff]+", cleaned):
        if len(zh_run) >= 2:
            tokens.add(zh_run)
            for i in range(len(zh_run) - 1):
                tokens.add(zh_run[i:i + 2])
        elif len(zh_run) == 1:
            tokens.add(zh_run)
    return tokens


async def find_sibling_answer_material(
    db: AsyncSession,
    user_id: int,
    material: Material,
) -> tuple[dict[str, str], dict[str, Any] | None]:
    """Find a companion answer/solution material in the same virtual folder and parse its key map."""
    target_folder, target_leaf, target_display = parse_material_folder_parts(material.title)
    target_years = set(_YEAR_RE.findall(target_display))
    target_core = _compact_title_key(_STRIP_ANSWER_NOISE_RE.sub("", target_display))
    target_subject_tokens = _extract_subject_tokens(target_display)
    target_all_tokens = target_subject_tokens | target_years

    if not target_core and not target_all_tokens:
        return {}, None

    stmt = select(Material).where(
        Material.user_id == user_id,
        Material.id != material.id,
        Material.content.isnot(None),
    )
    candidates = list((await db.scalars(stmt)).all())

    scored: list[tuple[tuple[int, float, int, int, int], Material]] = []
    for cand in candidates:
        if not cand.content or not str(cand.content).strip():
            continue
        cand_folder, cand_leaf, cand_display = parse_material_folder_parts(cand.title)
        if cand_folder != target_folder:
            continue
        if not _ANSWER_FILE_RE.search(cand_leaf):
            continue

        cand_years = set(_YEAR_RE.findall(cand_display))
        if target_years and cand_years and target_years != cand_years:
            continue

        cand_core = _compact_title_key(_STRIP_ANSWER_NOISE_RE.sub("", cand_display))
        if not cand_core:
            continue

        cand_subject_tokens = _extract_subject_tokens(cand_display)
        exact_core = int(
            cand_core == target_core
            or (len(target_core) >= 3 and target_core in cand_core)
            or (len(cand_core) >= 3 and cand_core in target_core)
        )
        subject_overlap = target_subject_tokens & cand_subject_tokens
        if target_subject_tokens and cand_subject_tokens and not subject_overlap:
            # Prevent false cross-subject pairing like 2024数学真题 vs 2024英语答案解析.
            continue

        all_overlap = target_all_tokens & (cand_subject_tokens | cand_years)
        if not exact_core and not subject_overlap:
            continue

        denom = max(1, len(target_all_tokens | cand_subject_tokens | cand_years))
        overlap_ratio = len(all_overlap) / denom
        len_penalty = -abs(len(cand_core) - len(target_core))
        score_key = (exact_core, overlap_ratio, len(all_overlap), len_penalty, -int(cand.id))
        scored.append((score_key, cand))

    scored.sort(key=lambda pair: pair[0], reverse=True)
    for _, cand in scored:
        answer_map = parse_compact_answer_map(str(cand.content or ""))
        if answer_map:
            return answer_map, {
                "material_id": int(cand.id),
                "title": str(cand.title),
                "match_mode": "sibling_folder",
            }
    return {}, None


def compute_item_revision(item: dict[str, Any]) -> str:
    """Compute a deterministic SHA-256 fingerprint for a single extracted question item."""
    raw_options = item.get("options")
    if raw_options is None:
        raw_options = item.get("options_json")
    options = [str(opt) for opt in (raw_options or [])]
    page_image_refs = item.get("page_image_refs") or []
    canonical_payload = {
        "shared_context": str(item.get("shared_context") or ""),
        "stem": str(item.get("stem") or ""),
        "options": options,
        "official_answer": str(item.get("official_answer") or ""),
        "answer_origin": str(item.get("answer_origin") or "none"),
        "page_image_refs": page_image_refs,
    }
    encoded = json.dumps(canonical_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _infer_source_kind(
    material: Material,
    *,
    chapter: Chapter | None,
    text: str,
    title: str,
) -> str:
    if chapter is not None:
        return "chapter"
    file_type = str(material.file_type or "").strip().lower()
    mat_title = str(material.title or "").strip().lower()
    if file_type == "json" or mat_title.endswith(".json"):
        return "structured_json"
    stripped = text.lstrip("\ufeff \t\r\n")
    if stripped.startswith(("{", "[")) and extract_structured_json_questions(text, title=title):
        return "structured_json"
    if str(material.doc_role or "").strip().lower() == "exam":
        return "exam"
    return "textbook"


def _compute_usability_level(item: dict[str, Any]) -> str:
    needs_visual = bool(item.get("needs_visual"))
    if needs_visual:
        return "needs_check"
    answer_origin = str(item.get("answer_origin") or "none")
    official_answer = str(item.get("official_answer") or "").strip()
    if answer_origin in VERIFIABLE_ANSWER_ORIGINS and official_answer:
        return "verifiable"
    return "practice"


async def sync_material_question_sources(
    db: AsyncSession,
    user_id: int,
    material: Material,
    *,
    chapter: Chapter | None = None,
    source_kind: str | None = None,
) -> list[QuestionSource]:
    """Idempotent Tier 0 sync of a material or chapter into ``question_sources`` (0 LLM tokens)."""
    if chapter is not None:
        text = str(chapter.content or "")
        title = str(chapter.title or material.title or "")
        chapter_id: int | None = int(chapter.id)
    else:
        text = str(material.content or "")
        title = str(material.title or "")
        chapter_id = None

    effective_kind = source_kind or _infer_source_kind(
        material,
        chapter=chapter,
        text=text,
        title=title,
    )
    source_id = int(material.id)
    source_revision = content_hash(text)

    extracted_items: list[dict[str, Any]]
    if not text.strip():
        extracted_items = []
    elif effective_kind == "structured_json":
        extracted_items = extract_structured_json_questions(text, title=title)
        for item in extracted_items:
            if item.get("needs_visual") and not item.get("page_image_refs"):
                item["page_image_refs"] = _build_visual_refs(source_id, item.get("page_no"), True)
    elif effective_kind == "exam":
        extracted_items = extract_exam_items_lossless(
            text,
            title=title,
            material_id=source_id,
        )
        if extracted_items and any(not str(it.get("official_answer") or "").strip() for it in extracted_items):
            ext_answers, ext_ref = await find_sibling_answer_material(db, user_id, material)
            if ext_answers:
                extracted_items = extract_exam_items_lossless(
                    text,
                    title=title,
                    material_id=source_id,
                    external_answers=ext_answers,
                    answer_source_ref=ext_ref,
                )
    else:
        # textbook | chapter
        raw_items, _ = parse_exercises_extended(text, title=title)
        extracted_items = []
        for it in raw_items:
            locator = str(it["locator"])
            parent_ref = it.get("parent_ref")
            if chapter_id is not None:
                locator = f"ch{chapter_id}:{locator}"
                if parent_ref:
                    parent_ref = f"ch{chapter_id}:{parent_ref}"
            needs_visual = bool(it.get("needs_visual"))
            page_image_refs = list(it.get("page_image_refs") or [])
            if needs_visual and not page_image_refs:
                page_image_refs = _build_visual_refs(source_id, it.get("page_no"), True)
            extracted_items.append({
                "locator": locator,
                "item_no": str(it.get("item_no") or ""),
                "part_path": str(it.get("part_path") or ""),
                "parent_ref": parent_ref,
                "shared_context": str(it.get("shared_context") or ""),
                "stem": str(it.get("stem") or ""),
                "options": list(it.get("options") or []),
                "official_answer": str(it.get("official_answer") or ""),
                "answer_origin": str(it.get("answer_origin") or "none"),
                "answer_source_ref": None,
                "page_no": it.get("page_no"),
                "line_no": it.get("line_no") or it.get("line"),
                "page_image_refs": page_image_refs,
                "needs_visual": needs_visual,
            })

    # Deactivate older source_revision rows for this (user_id, source_kind, source_id, chapter_id).
    scope_stmt = select(QuestionSource).where(
        QuestionSource.user_id == user_id,
        QuestionSource.source_kind == effective_kind,
        QuestionSource.source_id == source_id,
        QuestionSource.chapter_id.is_(None) if chapter_id is None else QuestionSource.chapter_id == chapter_id,
    )
    scoped_rows = list((await db.scalars(scope_stmt)).all())
    for row in scoped_rows:
        if row.source_revision != source_revision and row.is_active:
            row.is_active = False

    # Load all rows for the exact unique-identity revision scope (including inactive rows for idempotent reactivation).
    rev_stmt = select(QuestionSource).where(
        QuestionSource.user_id == user_id,
        QuestionSource.source_kind == effective_kind,
        QuestionSource.source_id == source_id,
        QuestionSource.source_revision == source_revision,
    )
    existing_by_key: dict[tuple[str, str], QuestionSource] = {
        (row.locator, row.part_path): row for row in (await db.scalars(rev_stmt)).all()
    }

    active_keys: set[tuple[str, str]] = set()
    for item in extracted_items:
        locator = str(item["locator"])[:120]
        part_path = str(item.get("part_path") or "")[:80]
        key = (locator, part_path)
        if key in active_keys:
            # Extra safety against unexpected duplicate keys inside one extraction pass.
            suffix = 2
            while (f"{locator[:110]}#{suffix}", part_path) in active_keys:
                suffix += 1
            locator = f"{locator[:110]}#{suffix}"
            key = (locator, part_path)
        active_keys.add(key)

        item_no = str(item.get("item_no") or "")[:32]
        parent_ref = str(item["parent_ref"])[:120] if item.get("parent_ref") else None
        shared_context = str(item.get("shared_context") or "") or None
        stem = str(item.get("stem") or "")
        options_list = list(item.get("options") or [])
        options_json = options_list if options_list else None
        official_answer = str(item.get("official_answer") or "") or None
        answer_origin = str(item.get("answer_origin") or "none")[:24]
        if answer_origin not in VALID_ANSWER_ORIGINS:
            answer_origin = "none"
        answer_source_ref_val = item.get("answer_source_ref") if isinstance(item.get("answer_source_ref"), dict) else None
        page_no = int(item["page_no"]) if item.get("page_no") is not None else None
        line_no = int(item["line_no"]) if item.get("line_no") is not None else None
        page_image_refs = list(item.get("page_image_refs") or [])
        page_image_refs_val = page_image_refs if page_image_refs else None
        needs_visual = bool(item.get("needs_visual"))
        usability_level = _compute_usability_level(item)
        item_revision = compute_item_revision({
            "shared_context": shared_context or "",
            "stem": stem,
            "options": options_list,
            "official_answer": official_answer or "",
            "answer_origin": answer_origin,
            "page_image_refs": page_image_refs,
        })

        existing = existing_by_key.get(key)
        if existing is not None:
            existing.chapter_id = chapter_id
            existing.item_no = item_no
            existing.parent_ref = parent_ref
            existing.shared_context = shared_context
            existing.stem = stem
            existing.options_json = options_json
            existing.page_no = page_no
            existing.line_no = line_no
            existing.page_image_refs = page_image_refs_val
            existing.needs_visual = needs_visual
            existing.is_active = True
            # Preserve user-corrected answers, active disputes, and reserved exam locks across re-syncs.
            if existing.answer_origin != "user_corrected":
                existing.item_revision = item_revision
                existing.official_answer = official_answer
                existing.answer_origin = answer_origin
                existing.answer_source_ref = answer_source_ref_val
            if existing.dispute_state != "disputed" and existing.usability_level != "reserved":
                if existing.answer_origin != "user_corrected":
                    existing.usability_level = usability_level
        else:
            new_row = QuestionSource(
                user_id=user_id,
                source_kind=effective_kind,
                source_id=source_id,
                chapter_id=chapter_id,
                source_revision=source_revision,
                locator=locator,
                part_path=part_path,
                item_no=item_no,
                item_revision=item_revision,
                parent_ref=parent_ref,
                shared_context=shared_context,
                stem=stem,
                options_json=options_json,
                official_answer=official_answer,
                answer_origin=answer_origin,
                answer_source_ref=answer_source_ref_val,
                page_no=page_no,
                line_no=line_no,
                page_image_refs=page_image_refs_val,
                needs_visual=needs_visual,
                is_active=True,
                usability_level=usability_level,
            )
            db.add(new_row)
            existing_by_key[key] = new_row

    # Mark any obsolete keys within the same source_revision & chapter scope inactive.
    for row in scoped_rows:
        if row.source_revision == source_revision and (row.locator, row.part_path) not in active_keys:
            row.is_active = False

    await db.flush()

    active_stmt = (
        select(QuestionSource)
        .where(
            QuestionSource.user_id == user_id,
            QuestionSource.source_kind == effective_kind,
            QuestionSource.source_id == source_id,
            QuestionSource.chapter_id.is_(None) if chapter_id is None else QuestionSource.chapter_id == chapter_id,
            QuestionSource.is_active.is_(True),
        )
        .order_by(QuestionSource.id.asc())
    )
    return list((await db.scalars(active_stmt)).all())


async def get_question_source_progress(
    db: AsyncSession,
    user_id: int,
    material_id: int,
    *,
    chapter_id: int | None = None,
) -> dict[str, Any]:
    """Return mutually exclusive Tier 0 / Tier 1 / Tier 2 indexing progress counts."""
    src_stmt = select(QuestionSource).where(
        QuestionSource.user_id == user_id,
        QuestionSource.source_id == int(material_id),
        QuestionSource.is_active.is_(True),
    )
    if chapter_id is not None:
        src_stmt = src_stmt.where(QuestionSource.chapter_id == int(chapter_id))

    sources = list((await db.scalars(src_stmt)).all())
    if not sources:
        return {
            "total_indexed": 0,
            "tier1_scanned": 0,
            "tier2_deep": 0,
            "needs_check": 0,
            "disputed": 0,
            "pending_scan": 0,
        }

    source_ids = [int(s.id) for s in sources]
    rev_by_id = {int(s.id): str(s.item_revision) for s in sources}

    ana_stmt = select(QuestionAnalysis).where(
        QuestionAnalysis.user_id == user_id,
        QuestionAnalysis.question_source_id.in_(source_ids),
        QuestionAnalysis.status.notin_(("superseded", "disabled")),
    )
    analyses = list((await db.scalars(ana_stmt)).all())

    analyses_by_source: dict[int, list[QuestionAnalysis]] = {}
    for ana in analyses:
        sid = int(ana.question_source_id)
        if rev_by_id.get(sid) == str(ana.item_revision):
            analyses_by_source.setdefault(sid, []).append(ana)

    tier1_scanned = 0
    tier2_deep = 0
    needs_check = 0
    disputed = 0
    pending_scan = 0

    for src in sources:
        sid = int(src.id)
        current_analyses = analyses_by_source.get(sid, [])

        is_disputed = src.dispute_state == "disputed" or any(
            a.status == "disputed" for a in current_analyses
        )
        if is_disputed:
            disputed += 1
            continue

        t2_ready = [a for a in current_analyses if a.tier == "tier2_deep" and a.status == "ready"]
        t1_ready = [a for a in current_analyses if a.tier == "tier1_scan" and a.status == "ready"]
        has_ana_needs_check = any(a.status == "needs_check" for a in current_analyses)
        resolved_visual_t2 = any(a.usability_level != "needs_check" for a in t2_ready)

        if has_ana_needs_check or (src.usability_level == "needs_check" and not resolved_visual_t2):
            needs_check += 1
        elif t2_ready:
            tier2_deep += 1
        elif t1_ready:
            tier1_scanned += 1
        else:
            pending_scan += 1

    return {
        "total_indexed": len(sources),
        "tier1_scanned": tier1_scanned,
        "tier2_deep": tier2_deep,
        "needs_check": needs_check,
        "disputed": disputed,
        "pending_scan": pending_scan,
    }
