"""Local, versioned reading of exercise sections. Never creates a graded answer key."""
from __future__ import annotations

import asyncio
from collections import OrderedDict
from dataclasses import dataclass
import hashlib
import re
from threading import Lock
from typing import Any

from sqlalchemy import select

from app.models.material import Chapter, Material
from app.services.background_runner import material_projection_runner

_PAGE_MARKER = re.compile(
    r'^(?:\[P\.(\d+)\]|---\s*Page\s*(\d+)\s*---|第\s*(\d+)\s*页)\s*$',
    re.I,
)
_INLINE_PAGE_PREFIX = re.compile(r'^\[P\.(\d+)\]\s*')
_HEADING = re.compile(
    r'^(?:第[一二三四五六七八九十\d]+[章节]\s*|[\d.]+\s*)?(?:课后(?:习题|练习|思考题|作业)|'
    r'本章(?:习题|练习)|章末练习|习题|练习题?|自测题|复习题|思考题|巩固练习|'
    r'exercises?|review questions|practice problems|problems)\s*(?:[：:]|[\d.]+)?$',
    re.I,
)
_ANSWER_HEADING = re.compile(
    r'^(?:#{1,6}\s*)?(?:(?:课后|本章|习题|练习)?(?:参考答案|标准答案|答案(?:与|及)?解析|参考解答|解答|答案)|'
    r'answer\s*key|answers?|solutions?)\s*[：:]?$',
    re.I,
)
_ANSWER = re.compile(
    r'(?:【?(?:参考答案|标准答案|答案(?:与|及)?解析|解析|解答|参考解答|答案)】?|answers?|solutions?)\s*[:：]?',
    re.I,
)
_INLINE_ANSWER_SUFFIX = re.compile(
    r'(?:【(?:参考答案|标准答案|答案|解析|解答)】|(?:参考答案|标准答案|答案|解析|解答|answer|solution)\s*[:：])',
    re.I,
)
_EXAMPLE_START = re.compile(
    r'^(?:#{1,6}\s*)?(?:【)?(?:(?:典|思考|案例)?例题|例)\s*(?P<zh_num>\d+(?:[.-]\d+)*)(?:】)?'
    r'(?:\s*[：:.\)）\s]\s*(?P<zh_rest>.*)|(?=\S)(?!个|次|种|条|类|项)(?P<zh_rest2>.*)|$)|'
    r'^(?:#{1,6}\s*)?(?:worked\s+)?example\s+(?P<en_num>\d+(?:[.-]\d+)*)(?:\s*[：:.\)）\s]\s*(?P<en_rest>.*)|$)',
    re.I,
)
_EXAMPLE_SOLUTION = re.compile(
    r'^(?:【?(?:解|解答|参考解答|解析|分析|证明|参考答案|答案)】?|(?:worked\s+)?solution|proof|answer)\s*[：:]\s*(.*)$',
    re.I,
)
_EXAMPLE_BREAK = re.compile(
    r'^(?:#{1,6}\s|第.{1,8}[章节]\s|定理|定义|引理|推论|命题|性质|注[：:\s]|小结|本章小结|'
    r'附录|参考文献|theorem|definition|lemma|corollary|remark|summary|chapter\s+\d)',
    re.I,
)
_SECTION_BANNER = re.compile(
    r'^(?:#{1,6}\s*)?(?:第?[一二三四五六七八九十百]+[、.．\s]+'
    r'(?:选择|单项选择|多项选择|单选|多选|不定项|填空|判断|是非|名词解释|计算|解答|简答|论述|证明|综合|应用|案例|阅读|完形|翻译|写作|大题|分析|材料|实验|作图|题|部分).*|'
    r'第[一二三四五六七八九十\d]+部分.*|'
    r'(?:part|section)\s+[ivx\d]+(?:\b.*)?)$',
    re.I,
)
_TOP_ITEM = re.compile(
    r'^(?:第\s*(\d{1,4})\s*题[：:.\s]*|Q\s*(\d{1,4})\s*[.:：)）\s]+|(\d{1,4})\s*[、.．)）:：]\s*(?!\d+\.))',
    re.I,
)
_PAREN_ITEM = re.compile(r'^[（(](\d{1,4})[）)]\s*')
_CIRCLED_ITEM = re.compile(r'^([①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳])\s*')
_ITEM = re.compile(
    r'^(?:[（(]\d{1,4}[）)]|(?:第\s*)?\d{1,4}(?:[、.．)）:：]|\s*题[：:]?))\s*(?!\d+\.)'
)
_STOP = re.compile(
    r'^(?:#{1,6}\s|第.{1,8}[章节]\s|附录|参考文献|本章小结|chapter\s+\d)',
    re.I,
)
_TOC_LEADER = re.compile(r'[.。…·]{4,}\s*\d+\s*$')
_ASK = re.compile(
    r'[?？]|^(?:请|解释|判断|简述|分析|说明|计算|求|试|证明|写出|举例|比较|列出|用|'
    r'设|已知|若|下列|以下|关于|考虑|给定|根据|读图|如图|补充|选择|填空|推导|辨析|讨论|设计|编写|实现|完成|'
    r'describe|explain|show|find|prove|calculate|consider|given|suppose|let|'
    r'which|what|how|why|compare|list|write|implement|state|determine|evaluate|solve|verify)',
    re.I,
)
_OPTION_LINE = re.compile(r'^(?:[（(]([A-Z])[）)]|([A-Z])\s*[、.．)）:：])\s*(.*)$')
_INLINE_OPTION_SPLIT = re.compile(r'(?:\s{2,}|\t+)(?=(?:[（(][A-Z][）)]|[A-Z][、.．)）:：])\s*\S)')
_VISUAL_REF = re.compile(
    r'如图|见图|下图|上图|图中|下表|如表|根据图示|所示图像|figure\s*\d|shown\s+below|!\[',
    re.I,
)
_CIRCLED_STATEMENT_SUMMARY = re.compile(
    r'其中(?:正确|错误|符合|成立|属于|不|准确)|以上(?:说法|陈述|叙述|结论|选项)|(?:正确|错误)的(?:是|有|组合)',
)
_COMPACT_PREFIX = re.compile(
    r'^(?:(?:单项|多项)?选择(?:题)?|单选(?:题)?|多选(?:题)?|判断(?:题)?|填空(?:题)?|客观题|参考答案|答案|answer\s*key|answers?)\s*[：:]\s*',
    re.I,
)
_COMPACT_RANGE = re.compile(
    r'(?<![\dA-Za-z])(\d{1,3})\s*(?:[-~～—–－]|至|到)\s*(\d{1,3})\s*(?:题)?\s*[：:.、)）]?\s*'
)
_SINGLE_ANSWER_CHAR = re.compile(r'^[A-Za-z√×✓✗对错]$')
_MULTI_TOKEN_ANSWER = re.compile(
    r'^(?:[A-Za-z]{1,6}|[TFtf]{1,2}|[√×✓✗]|对|错|正确|错误|是|否|yes|no|true|false)$',
    re.I,
)
_INLINE_SINGLE_ANSWERS = re.compile(
    r'(?:^|\s+)(?:第\s*)?(\d{1,4})\s*[、.．)）:：]\s*(?!\d)'
)
_SUB_PART_SEARCH = re.compile(r'(?:[（(](\d{1,3})[）)]|([①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳]))')


@dataclass(frozen=True)
class Exercise:
    prompt: str
    line: int
    reference: str = ''


def _strip_page_prefix(line: str, current_page: int | None) -> tuple[str, int | None]:
    """Handle standalone page markers and leading inline `[P.N]` markers."""
    m = _PAGE_MARKER.match(line)
    if m:
        num = next((g for g in m.groups() if g), None)
        return '', int(num) if num else current_page
    m_in = _INLINE_PAGE_PREFIX.match(line)
    if m_in:
        return line[m_in.end():].strip(), int(m_in.group(1))
    return line, current_page


def _extract_option_letter(option_text: str) -> str:
    m = _OPTION_LINE.match(option_text.strip())
    if not m:
        return ''
    return (m.group(1) or m.group(2) or '').upper()


def _is_plausible_option(letter: str, existing_options: list[str]) -> bool:
    if not letter or len(letter) != 1 or not ('A' <= letter <= 'Z'):
        return False
    if not existing_options:
        return letter in ('A', 'B')
    last_letter = _extract_option_letter(existing_options[-1])
    if last_letter and ord(letter) > ord(last_letter):
        return True
    return letter in 'ABCDEFGHIJKLMN' and letter != last_letter


def _parse_option_line(line: str, existing_options: list[str]) -> list[str] | None:
    m = _OPTION_LINE.match(line)
    if not m:
        return None
    letter = (m.group(1) or m.group(2) or '').upper()
    if not _is_plausible_option(letter, existing_options):
        return None
    parts = _INLINE_OPTION_SPLIT.split(line)
    if len(parts) == 1:
        return [line]
    parsed: list[str] = []
    probe = list(existing_options)
    for part in parts:
        piece = part.strip()
        if not piece:
            continue
        pm = _OPTION_LINE.match(piece)
        pletter = (pm.group(1) or pm.group(2) or '').upper() if pm else ''
        if pm and _is_plausible_option(pletter, probe):
            parsed.append(piece)
            probe.append(piece)
        elif parsed:
            parsed[-1] = f'{parsed[-1]} {piece}'
        else:
            return [line]
    return parsed or [line]


def _extract_compact_ranges_from_line(line: str) -> dict[str, str]:
    """Parse one or more compact answer ranges on a single line (e.g. `1-5 ABCDA 6-10 BCDAA`)."""
    stripped = _COMPACT_PREFIX.sub('', line.strip()).strip()
    if not stripped:
        return {}
    matches = list(_COMPACT_RANGE.finditer(stripped))
    if not matches:
        return {}
    # Must start near the beginning of the line (not mid-sentence math like "在区间 1-5 上...")
    if matches[0].start() > 0:
        return {}

    extracted: dict[str, str] = {}
    for idx, match in enumerate(matches):
        start = int(match.group(1))
        end = int(match.group(2))
        if start < 1 or end <= start or (end - start + 1) > 100:
            return {}
        count = end - start + 1
        next_start = matches[idx + 1].start() if idx + 1 < len(matches) else len(stripped)
        raw_val = stripped[match.end():next_start].strip().rstrip(';,，；|。.')
        if not raw_val:
            return {}

        # Strategy A: delimiter-separated tokens matching exact count (e.g. "B C D A A", "AB C AD B E")
        tokens = [t for t in re.split(r'[\s,，、;；|]+', raw_val) if t]
        if len(tokens) == count and all(_MULTI_TOKEN_ANSWER.match(t) for t in tokens):
            for offset_i, tok in enumerate(tokens):
                extracted[str(start + offset_i)] = tok
            continue

        # Strategy B: contiguous single-character answer run (e.g. "ABCDA", "TFTFT", "√×√×√")
        compact = re.sub(r'[\s,，、;；|]+', '', raw_val)
        if len(compact) == count and all(_SINGLE_ANSWER_CHAR.match(ch) for ch in compact):
            for offset_i, ch in enumerate(compact):
                extracted[str(start + offset_i)] = ch
            continue

        # Strategy C: leading contiguous run followed by parenthetical note (e.g. "ABCDA (单选)")
        first_tok = tokens[0] if tokens else ''
        if (
            len(first_tok) == count
            and all(_SINGLE_ANSWER_CHAR.match(ch) for ch in first_tok)
            and len(tokens) <= 2
        ):
            for offset_i, ch in enumerate(first_tok):
                extracted[str(start + offset_i)] = ch
            continue

        return {}

    return extracted


def _extract_inline_single_answers_from_line(line: str) -> dict[str, str]:
    """Parse multiple short numbered answers on one line (e.g. `1. A  2. B  3. C`)."""
    matches = list(_INLINE_SINGLE_ANSWERS.finditer(line))
    if len(matches) < 2 or matches[0].start() > 0:
        return {}
    result: dict[str, str] = {}
    for idx, m in enumerate(matches):
        num = m.group(1)
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(line)
        val = line[m.end():end].strip().rstrip(';,，；|')
        if not val or len(val) > 60 or '。' in val:
            return {}
        result[num] = val
    return result


def _parse_answer_map_lines(
    lines: list[str],
) -> tuple[dict[str, str], dict[tuple[int, str], str]]:
    """Parse numbered answers, multiline explanations, and compact range tables with zero truncation."""
    flat_map: dict[str, str] = {}
    section_map: dict[tuple[int, str], str] = {}
    section_idx = 0
    current_no: str | None = None
    current_section = 0
    current_lines: list[str] = []
    top_uses_paren = False

    def flush() -> None:
        nonlocal current_no, current_lines
        if current_no is None:
            return
        body = '\n'.join(current_lines).strip()
        if body:
            if current_no not in flat_map:
                flat_map[current_no] = body
            if current_section > 0 and (current_section, current_no) not in section_map:
                section_map[(current_section, current_no)] = body
        current_no = None
        current_lines = []

    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        line, _ = _strip_page_prefix(line, None)
        if not line:
            continue
        label = line.lstrip('# ').strip('*').strip()
        if _ANSWER_HEADING.fullmatch(label):
            flush()
            continue
        if _SECTION_BANNER.match(line):
            flush()
            section_idx += 1
            continue

        compact = _extract_compact_ranges_from_line(line)
        if compact:
            flush()
            for num, val in compact.items():
                if num not in flat_map:
                    flat_map[num] = val
                if section_idx > 0 and (section_idx, num) not in section_map:
                    section_map[(section_idx, num)] = val
            continue

        inline_multi = _extract_inline_single_answers_from_line(line)
        if inline_multi:
            flush()
            for num, val in inline_multi.items():
                if num not in flat_map:
                    flat_map[num] = val
                if section_idx > 0 and (section_idx, num) not in section_map:
                    section_map[(section_idx, num)] = val
            continue

        m_top = _TOP_ITEM.match(line)
        if m_top:
            flush()
            top_uses_paren = False
            current_no = next((g for g in m_top.groups() if g), '')
            current_section = section_idx
            rest = line[m_top.end():].strip()
            current_lines = [rest] if rest else []
            continue

        m_paren = _PAREN_ITEM.match(line)
        if m_paren:
            # If we are inside a dot/dunhao-numbered item (e.g. `1.`), treat `(1)` as a sub-answer line.
            if current_no is not None and not top_uses_paren:
                current_lines.append(line)
                continue
            flush()
            top_uses_paren = True
            current_no = m_paren.group(1)
            current_section = section_idx
            rest = line[m_paren.end():].strip()
            current_lines = [rest] if rest else []
            continue

        if current_no is not None:
            current_lines.append(line)

    flush()
    return flat_map, section_map


def _normalize_part_label(raw_label: str) -> str:
    m = _PAREN_ITEM.match(raw_label.strip())
    if m:
        return f'({m.group(1)})'
    return raw_label.strip()


def _extract_sub_answer(answer_text: str, part_path: str) -> str:
    """Slice a sub-question answer matching `part_path` (e.g. `(1)` or `①`) if explicitly present."""
    clean = (answer_text or '').strip()
    if not clean or not part_path:
        return clean
    norm_part = _normalize_part_label(part_path)
    matches = list(_SUB_PART_SEARCH.finditer(clean))
    if not matches:
        return clean
    target_idx: int | None = None
    for idx, m in enumerate(matches):
        token = f'({m.group(1)})' if m.group(1) else (m.group(2) or '')
        if token == norm_part:
            target_idx = idx
            break
    if target_idx is None:
        return clean
    start_pos = matches[target_idx].end()
    end_pos = matches[target_idx + 1].start() if target_idx + 1 < len(matches) else len(clean)
    sliced = clean[start_pos:end_pos].strip().lstrip('：:.、 ')
    return sliced or clean


def parse_exercises(text: str, title: str = '') -> tuple[Exercise, ...]:
    """Keep source order, full multiline options, and complete inline references.

    Stops before separate answer sections so answers never leak into exercise prompts.
    """
    active = bool(_HEADING.fullmatch(title.strip()))
    items: list[Exercise] = []
    parts: list[str] = []
    ref_parts: list[str] = []
    in_inline_answer = False
    start = 0
    seen: set[str] = set()
    current_numbered = False
    current_has_options = False

    def finish(extra_ref: str = '') -> None:
        nonlocal in_inline_answer, current_numbered, current_has_options
        prompt = '\n'.join(parts).strip()
        if extra_ref:
            ref_parts.append(extra_ref)
        reference = '\n'.join(p for p in ref_parts if p).strip()
        if (
            len(prompt) >= 4
            and prompt not in seen
            and not _TOC_LEADER.search(prompt)
            and (current_numbered or current_has_options or _ASK.search(prompt))
        ):
            items.append(Exercise(prompt, start, reference))
            seen.add(prompt)
        parts.clear()
        ref_parts.clear()
        in_inline_answer = False
        current_numbered = False
        current_has_options = False

    for line_no, raw in enumerate(text.splitlines(), 1):
        line = raw.strip().strip('*').strip()
        if not line:
            continue
        line, _ = _strip_page_prefix(line, None)
        if not line:
            continue
        is_md_heading = raw.lstrip().startswith('#')
        label = line.lstrip('# ').strip('*').strip()
        if _HEADING.fullmatch(label):
            finish()
            active = True
            continue
        if not active:
            continue
        if _ANSWER_HEADING.fullmatch(label) and (is_md_heading or _ANSWER_HEADING.fullmatch(line)):
            finish()
            active = False
            continue
        if _STOP.match(line) and not _ITEM.match(line):
            finish()
            active = False
            continue
        answer = _ANSWER.match(label)
        if answer:
            reference = label[answer.end():].strip()
            separate = is_md_heading or not reference or bool(re.match(r'^\d+[.、]', reference))
            if separate:
                finish()
                active = False
            elif parts:
                in_inline_answer = True
                ref_parts.append(reference)
            continue

        m_top = _TOP_ITEM.match(line)
        m_paren = _PAREN_ITEM.match(line) if not parts else None
        match = m_top or m_paren
        is_new_unnumbered = (
            not match
            and not in_inline_answer
            and (not parts or parts[-1].endswith(('?', '？')))
            and _ASK.search(line)
            and not _OPTION_LINE.match(line)
            and not _PAREN_ITEM.match(line)
            and not _CIRCLED_ITEM.match(line)
        )
        if match or is_new_unnumbered:
            finish()
            start = line_no
            current_numbered = bool(match)
            line = line[match.end():].strip() if match else line
            in_inline_answer = False
        elif in_inline_answer:
            # Continue accumulating multiline inline reference until the next question/heading.
            ref_parts.append(line)
            continue

        if not parts and not match and not _ASK.search(line):
            continue

        if _OPTION_LINE.match(line):
            current_has_options = True

        inline = _INLINE_ANSWER_SUFFIX.search(line)
        if inline:
            head = line[:inline.start()].strip()
            if head:
                parts.append(head)
            tail = line[inline.end():].lstrip('：: ').strip()
            in_inline_answer = True
            if tail:
                ref_parts.append(tail)
        else:
            parts.append(line)

    finish()
    return tuple(items)


def _flush_structured_entry(
    entry: dict[str, Any],
    *,
    seen_locators: dict[str, int],
) -> list[dict[str, Any]]:
    """Convert one accumulated raw exercise/example (with optional sub-questions) into item dicts."""
    base_locator = entry['base_locator']
    count = seen_locators.get(base_locator, 0) + 1
    seen_locators[base_locator] = count
    locator = base_locator if count == 1 else f'{base_locator}#{count}'

    parent_stem = '\n'.join(entry['stem_lines']).strip()
    parent_options: list[str] = list(entry['options'])
    parent_answer = '\n'.join(entry['answer_lines']).strip()
    sub_items: list[dict[str, Any]] = list(entry['sub_items'])

    # Guard against circled statements inside a single multiple-choice question (e.g. ①②③ + A. ①②).
    if sub_items and all(sub.get('is_circled') for sub in sub_items):
        has_choice_options = bool(parent_options) or any(
            bool(sub.get('options')) for sub in sub_items
        )
        tail_lines = entry.get('post_sub_lines') or []
        last_sub_text = '\n'.join(sub_items[-1].get('stem_lines') or [])
        if (
            has_choice_options
            and (
                bool(tail_lines)
                or bool(_CIRCLED_STATEMENT_SUMMARY.search(last_sub_text))
                or any(
                    re.search(r'[①②③④⑤⑥⑦⑧⑨⑩]', opt)
                    for opt in (parent_options + (sub_items[-1].get('options') or []))
                )
            )
        ):
            merged_stem = list(entry['stem_lines'])
            merged_options = list(parent_options)
            merged_answers = list(entry['answer_lines'])
            for sub in sub_items:
                s_lines = list(sub.get('stem_lines') or [])
                if s_lines:
                    merged_stem.append(f"{sub['part_path']} {s_lines[0]}".strip())
                    merged_stem.extend(s_lines[1:])
                merged_options.extend(sub.get('options') or [])
                merged_answers.extend(sub.get('answer_lines') or [])
            merged_stem.extend(tail_lines)
            parent_stem = '\n'.join(merged_stem).strip()
            parent_options = merged_options
            parent_answer = '\n'.join(merged_answers).strip()
            sub_items = []

    if sub_items and len(parent_stem) >= 2:
        emitted: list[dict[str, Any]] = []
        seen_parts: dict[str, int] = {}
        for sub in sub_items:
            sub_stem = '\n'.join(sub['stem_lines']).strip()
            sub_opts = list(sub['options'])
            if not sub_stem and not sub_opts:
                continue
            raw_part = sub['part_path']
            p_count = seen_parts.get(raw_part, 0) + 1
            seen_parts[raw_part] = p_count
            part_path = raw_part if p_count == 1 else f'{raw_part}#{p_count}'
            sub_inline = '\n'.join(sub['answer_lines']).strip()
            if not sub_inline and parent_answer:
                sub_inline = _extract_sub_answer(parent_answer, part_path)
            prompt = sub_stem if not sub_opts else f"{sub_stem}\n" + '\n'.join(sub_opts)
            combined_vis = f'{parent_stem}\n{prompt}'
            needs_vis = bool(_VISUAL_REF.search(combined_vis))
            raw_item_no = str(entry['raw_item_no'])
            emitted.append({
                'locator': locator,
                'item_no': f'{raw_item_no}{part_path}',
                'raw_item_no': raw_item_no,
                'section_idx': entry['section_idx'],
                'part_path': part_path,
                'parent_ref': locator,
                'shared_context': parent_stem,
                'stem': sub_stem,
                'prompt': prompt,
                'options': sub_opts,
                'official_answer': sub_inline,
                'reference': sub_inline,
                'answer_origin': 'inline_key' if sub_inline else 'none',
                'is_example': bool(entry['is_example']),
                'line': sub['line'],
                'line_no': sub['line'],
                'end_line': sub['end_line'],
                'page_no': sub['page_no'] if sub['page_no'] is not None else entry['page_no'],
                'needs_visual': needs_vis,
                'page_image_refs': [],
            })
        if emitted:
            return emitted

    if len(parent_stem) < 4 or _TOC_LEADER.search(parent_stem):
        return []
    if not (
        entry['is_example']
        or entry['is_numbered']
        or parent_options
        or _ASK.search(parent_stem)
    ):
        return []

    prompt = parent_stem if not parent_options else f'{parent_stem}\n' + '\n'.join(parent_options)
    needs_vis = bool(_VISUAL_REF.search(prompt))
    return [{
        'locator': locator,
        'item_no': str(entry['item_no']),
        'raw_item_no': str(entry['raw_item_no']),
        'section_idx': entry['section_idx'],
        'part_path': '',
        'parent_ref': None,
        'shared_context': '',
        'stem': parent_stem,
        'prompt': prompt,
        'options': parent_options,
        'official_answer': parent_answer,
        'reference': parent_answer,
        'answer_origin': 'inline_key' if parent_answer else 'none',
        'is_example': bool(entry['is_example']),
        'line': entry['line'],
        'line_no': entry['line'],
        'end_line': entry['end_line'],
        'page_no': entry['page_no'],
        'needs_visual': needs_vis,
        'page_image_refs': [],
    }]


def parse_exercises_extended(
    text: str,
    title: str = '',
    *,
    offset: int = 0,
    limit: int | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Lossless textbook parser detecting exercises, worked examples, sub-questions, and trailing keys.

    Returns ``(items, cursor_meta)`` with zero fixed caps on item count, stem length,
    option count, or answer length.
    """
    if not text or not text.strip():
        return [], {
            'total': 0,
            'offset': max(0, int(offset or 0)),
            'limit': limit,
            'next_offset': None,
            'unscanned_ranges': [],
        }

    raw_lines = text.splitlines()
    mode = 'exercise' if _HEADING.fullmatch(title.strip()) else 'body'
    exercise_section_idx = 1 if mode == 'exercise' else 0
    current_page: int | None = None
    current: dict[str, Any] | None = None
    in_inline_answer = False
    inline_answer_target = 'sub'
    answer_section_lines: list[str] = []
    parsed_items: list[dict[str, Any]] = []
    seen_locators: dict[str, int] = {}

    def peek_next_nonblank(idx: int) -> str:
        for j in range(idx + 1, len(raw_lines)):
            candidate = raw_lines[j].strip().strip('*').strip()
            if not candidate:
                continue
            cleaned, _ = _strip_page_prefix(candidate, None)
            if cleaned:
                return cleaned
        return ''

    def flush_current() -> None:
        nonlocal current, in_inline_answer, inline_answer_target
        if current is None:
            return
        emitted = _flush_structured_entry(current, seen_locators=seen_locators)
        parsed_items.extend(emitted)
        current = None
        in_inline_answer = False
        inline_answer_target = 'sub'

    def start_entry(
        *,
        base_locator: str,
        item_no: str,
        raw_item_no: str,
        line_no: int,
        is_example: bool,
        is_numbered: bool,
        section_idx: int,
        initial_text: str,
    ) -> None:
        nonlocal current, in_inline_answer
        flush_current()
        current = {
            'base_locator': base_locator,
            'item_no': item_no,
            'raw_item_no': raw_item_no,
            'section_idx': section_idx,
            'is_example': is_example,
            'is_numbered': is_numbered,
            'line': line_no,
            'end_line': line_no,
            'page_no': current_page,
            'stem_lines': [],
            'options': [],
            'answer_lines': [],
            'sub_items': [],
            'post_sub_lines': [],
        }
        in_inline_answer = False
        if initial_text:
            _append_text_to_entry(initial_text, line_no)

    def _append_text_to_entry(content: str, line_no: int) -> None:
        nonlocal in_inline_answer
        assert current is not None
        current['end_line'] = line_no
        target = current['sub_items'][-1] if current['sub_items'] else None
        if target is not None:
            target['end_line'] = line_no

        if in_inline_answer:
            if inline_answer_target == 'sub' and target is not None:
                target['answer_lines'].append(content)
            else:
                current['answer_lines'].append(content)
            return

        inline = _INLINE_ANSWER_SUFFIX.search(content)
        if inline:
            head = content[:inline.start()].strip()
            tail = content[inline.end():].lstrip('：: ').strip()
            if head:
                if target is not None:
                    target['stem_lines'].append(head)
                else:
                    current['stem_lines'].append(head)
            in_inline_answer = True
            if tail:
                if target is not None:
                    target['answer_lines'].append(tail)
                else:
                    current['answer_lines'].append(tail)
            return

        opts_container = target['options'] if target is not None else current['options']
        parsed_opts = _parse_option_line(content, opts_container)
        if parsed_opts:
            opts_container.extend(parsed_opts)
            return

        if opts_container:
            opts_container[-1] = f'{opts_container[-1]}\n{content}'
            return

        if target is not None:
            target['stem_lines'].append(content)
        else:
            current['stem_lines'].append(content)

    for idx, raw in enumerate(raw_lines):
        line_no = idx + 1
        stripped_raw = raw.strip()
        if not stripped_raw:
            # Blank line inside a worked example can terminate it if normal body prose follows.
            if mode == 'example' and current is not None:
                nxt = peek_next_nonblank(idx)
                if not nxt:
                    flush_current()
                    mode = 'body'
                elif in_inline_answer:
                    if not (_PAREN_ITEM.match(nxt) or _CIRCLED_ITEM.match(nxt) or _EXAMPLE_SOLUTION.match(nxt)):
                        flush_current()
                        mode = 'body'
                else:
                    is_continuation = bool(
                        _EXAMPLE_SOLUTION.match(nxt)
                        or _PAREN_ITEM.match(nxt)
                        or _CIRCLED_ITEM.match(nxt)
                        or _OPTION_LINE.match(nxt)
                    )
                    if not is_continuation:
                        flush_current()
                        mode = 'body'
            continue

        line = stripped_raw.strip('*').strip()
        line, current_page = _strip_page_prefix(line, current_page)
        if not line:
            continue

        is_md_heading = raw.lstrip().startswith('#')
        label = line.lstrip('# ').strip('*').strip()

        # Heading transitions
        if _HEADING.fullmatch(label):
            flush_current()
            mode = 'exercise'
            exercise_section_idx += 1
            continue

        if _ANSWER_HEADING.fullmatch(label) and (is_md_heading or _ANSWER_HEADING.fullmatch(line)):
            flush_current()
            mode = 'answer'
            continue

        if mode == 'answer':
            if is_md_heading or (_STOP.match(line) and not _ITEM.match(line)):
                mode = 'body'
                # Fall through to allow a worked example or heading after an answer section.
            else:
                answer_section_lines.append(line)
                continue

        # In-text worked examples (detected in body or before exercises)
        m_ex = _EXAMPLE_START.match(line) if mode in ('body', 'example') else None
        if m_ex:
            zh_num = m_ex.group('zh_num')
            en_num = m_ex.group('en_num')
            ex_num = zh_num or en_num or str(len(parsed_items) + 1)
            ex_rest = (
                (m_ex.group('zh_rest') or m_ex.group('zh_rest2') or '')
                if zh_num
                else (m_ex.group('en_rest') or '')
            )
            mode = 'example'
            start_entry(
                base_locator=f'example:{ex_num}',
                item_no=f'例{ex_num}' if zh_num else f'Example {ex_num}',
                raw_item_no=ex_num,
                line_no=line_no,
                is_example=True,
                is_numbered=True,
                section_idx=0,
                initial_text=ex_rest.strip(),
            )
            continue

        if mode == 'body':
            continue

        if mode == 'example':
            if _EXAMPLE_BREAK.match(line):
                flush_current()
                mode = 'body'
                continue
            m_sol = _EXAMPLE_SOLUTION.match(line)
            if m_sol and current is not None:
                in_inline_answer = True
                sol_rest = m_sol.group(1).strip()
                target = current['sub_items'][-1] if current['sub_items'] else None
                if target is not None and not current['answer_lines'] and len(current['sub_items']) == 1:
                    inline_answer_target = 'sub'
                    if sol_rest:
                        target['answer_lines'].append(sol_rest)
                else:
                    inline_answer_target = 'parent'
                    if sol_rest:
                        current['answer_lines'].append(sol_rest)
                current['end_line'] = line_no
                continue

            if current is not None and not in_inline_answer:
                m_sub_p = _PAREN_ITEM.match(line)
                m_sub_c = _CIRCLED_ITEM.match(line)
                if (m_sub_p or m_sub_c) and current['stem_lines']:
                    part_label = f'({m_sub_p.group(1)})' if m_sub_p else m_sub_c.group(1)
                    rest = line[(m_sub_p or m_sub_c).end():].strip()
                    current['sub_items'].append({
                        'part_path': part_label,
                        'is_circled': bool(m_sub_c),
                        'line': line_no,
                        'end_line': line_no,
                        'page_no': current_page,
                        'stem_lines': [rest] if rest else [],
                        'options': [],
                        'answer_lines': [],
                    })
                    current['end_line'] = line_no
                    continue
            if current is not None:
                _append_text_to_entry(line, line_no)
            continue

        # mode == 'exercise'
        if _STOP.match(line) and not _ITEM.match(line):
            flush_current()
            mode = 'body'
            continue

        if _SECTION_BANNER.match(line):
            flush_current()
            continue

        ans_m = _ANSWER.match(label)
        if ans_m:
            ref_tail = label[ans_m.end():].strip()
            separate = is_md_heading or not ref_tail or bool(re.match(r'^\d+[.、]', ref_tail))
            if separate:
                flush_current()
                mode = 'answer'
                if ref_tail:
                    answer_section_lines.append(ref_tail)
            elif current is not None:
                in_inline_answer = True
                target = current['sub_items'][-1] if current['sub_items'] else None
                if target is not None:
                    target['answer_lines'].append(ref_tail)
                else:
                    current['answer_lines'].append(ref_tail)
                current['end_line'] = line_no
            continue

        m_top = _TOP_ITEM.match(line)
        if m_top:
            raw_no = next((g for g in m_top.groups() if g), str(len(parsed_items) + 1))
            rest = line[m_top.end():].strip()
            base_loc = (
                f'ex:s{exercise_section_idx}:{raw_no}'
                if exercise_section_idx > 1
                else f'ex:{raw_no}'
            )
            start_entry(
                base_locator=base_loc,
                item_no=raw_no,
                raw_item_no=raw_no,
                line_no=line_no,
                is_example=False,
                is_numbered=True,
                section_idx=exercise_section_idx,
                initial_text=rest,
            )
            continue

        m_sub_p = _PAREN_ITEM.match(line)
        m_sub_c = _CIRCLED_ITEM.match(line)
        if (m_sub_p or m_sub_c) and current is not None and not in_inline_answer and current['stem_lines']:
            part_label = f'({m_sub_p.group(1)})' if m_sub_p else m_sub_c.group(1)
            rest = line[(m_sub_p or m_sub_c).end():].strip()
            current['sub_items'].append({
                'part_path': part_label,
                'is_circled': bool(m_sub_c),
                'line': line_no,
                'end_line': line_no,
                'page_no': current_page,
                'stem_lines': [rest] if rest else [],
                'options': [],
                'answer_lines': [],
            })
            current['end_line'] = line_no
            continue

        if m_sub_p and current is None:
            raw_no = m_sub_p.group(1)
            rest = line[m_sub_p.end():].strip()
            base_loc = (
                f'ex:s{exercise_section_idx}:{raw_no}'
                if exercise_section_idx > 1
                else f'ex:{raw_no}'
            )
            start_entry(
                base_locator=base_loc,
                item_no=raw_no,
                raw_item_no=raw_no,
                line_no=line_no,
                is_example=False,
                is_numbered=True,
                section_idx=exercise_section_idx,
                initial_text=rest,
            )
            continue

        if current is None:
            if _ASK.search(line) and not _OPTION_LINE.match(line):
                seq_no = str(len(parsed_items) + 1)
                start_entry(
                    base_locator=f'ex:line:{line_no}',
                    item_no=seq_no,
                    raw_item_no=seq_no,
                    line_no=line_no,
                    is_example=False,
                    is_numbered=False,
                    section_idx=exercise_section_idx,
                    initial_text=line,
                )
            continue

        # Check if a new unnumbered question begins right after a finished question ending in '?'
        last_stem = (
            current['sub_items'][-1]['stem_lines'][-1]
            if current['sub_items'] and current['sub_items'][-1]['stem_lines']
            else (current['stem_lines'][-1] if current['stem_lines'] else '')
        )
        if (
            not in_inline_answer
            and not current['options']
            and not current['sub_items']
            and last_stem.endswith(('?', '？'))
            and _ASK.search(line)
            and not _OPTION_LINE.match(line)
        ):
            seq_no = str(len(parsed_items) + 1)
            start_entry(
                base_locator=f'ex:line:{line_no}',
                item_no=seq_no,
                raw_item_no=seq_no,
                line_no=line_no,
                is_example=False,
                is_numbered=False,
                section_idx=exercise_section_idx,
                initial_text=line,
            )
            continue

        _append_text_to_entry(line, line_no)

    flush_current()

    # Match separate trailing answer section back ONLY when unambiguously matched by item number.
    if answer_section_lines and parsed_items:
        flat_answers, _ = _parse_answer_map_lines(answer_section_lines)
        if flat_answers:
            # Count unique parent locators per raw_item_no across non-example exercises.
            raw_no_parents: dict[str, set[str]] = {}
            for item in parsed_items:
                if item['is_example']:
                    continue
                raw_no = item['raw_item_no']
                raw_no_parents.setdefault(raw_no, set()).add(item['locator'])
            unambiguous_nos = {
                raw_no for raw_no, locs in raw_no_parents.items() if len(locs) == 1
            }
            for item in parsed_items:
                if item['is_example'] or item['official_answer']:
                    continue
                raw_no = item['raw_item_no']
                if raw_no not in unambiguous_nos:
                    continue
                full_key = item['item_no']
                matched = ''
                if item['part_path'] and full_key in flat_answers:
                    matched = flat_answers[full_key]
                elif raw_no in flat_answers:
                    matched = (
                        _extract_sub_answer(flat_answers[raw_no], item['part_path'])
                        if item['part_path']
                        else flat_answers[raw_no]
                    )
                if matched:
                    item['official_answer'] = matched
                    item['reference'] = matched
                    item['answer_origin'] = 'official_key'

    # Strip internal bookkeeping keys before returning
    cleaned_items: list[dict[str, Any]] = []
    for item in parsed_items:
        cleaned = {k: v for k, v in item.items() if k not in ('raw_item_no', 'section_idx')}
        cleaned_items.append(cleaned)

    total = len(cleaned_items)
    eff_offset = max(0, int(offset or 0))
    if limit is not None:
        eff_limit = max(0, int(limit))
        sliced = cleaned_items[eff_offset:eff_offset + eff_limit]
    else:
        sliced = cleaned_items[eff_offset:]

    next_offset = (
        eff_offset + len(sliced)
        if limit is not None and (eff_offset + len(sliced)) < total
        else None
    )
    unscanned_ranges: list[dict[str, int]] = []
    if next_offset is not None and next_offset < total:
        remaining = cleaned_items[next_offset:]
        unscanned_ranges.append({
            'start_line': int(remaining[0]['line']),
            'end_line': int(max(it.get('end_line', it['line']) for it in remaining)),
            'start_offset': next_offset,
            'end_offset': total,
        })

    cursor_meta = {
        'total': total,
        'offset': eff_offset,
        'limit': limit,
        'next_offset': next_offset,
        'unscanned_ranges': unscanned_ranges,
    }
    return sliced, cursor_meta


# Bounded, disposable projection: only extracted exercises, not whole book bodies.
_cache: OrderedDict[tuple, tuple[Exercise, ...]] = OrderedDict()
_lock = Lock()


def _extract(uid: int, mid: int, cid: int | None, title: str, text: str):
    key = (uid, mid, cid, title, hashlib.sha256(text.encode()).digest())
    with _lock:
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key]
    items = parse_exercises(text, title)
    with _lock:
        _cache[key] = items
        if len(_cache) > 64:
            _cache.popitem(last=False)
    return items


def prepare_exercises(uid, mid, text, *, cid=None, title=''):
    if text:
        material_projection_runner.submit(
            ('exercises', uid, mid, cid),
            lambda: asyncio.to_thread(_extract, uid, mid, cid, title, text),
        )


async def reading_source(db, uid, mid, cid=None):
    """Recheck ownership on every read, including cache hits and lazy PDF chapters."""
    from app.services.chapter_source import chapter_source_text, looks_like_summary
    if cid:
        stmt = (
            select(Material.id, Chapter.title, Chapter.content)
            .join(Chapter, Chapter.material_id == Material.id)
            .where(Material.user_id == uid, Chapter.id == cid)
        )
        if mid:
            stmt = stmt.where(Material.id == mid)
    elif mid:
        stmt = select(Material.id, Material.title, Material.content).where(
            Material.user_id == uid, Material.id == mid
        )
    else:
        return (), ''
    row = (await db.execute(stmt)).first()
    if not row or not row.content:
        return (), ''
    text = row.content
    if cid and (looks_like_summary(text) or text.startswith('[P.')):
        text = await chapter_source_text(db, await db.get(Material, row.id), await db.get(Chapter, cid))
    elif not cid and text.startswith('[P.'):
        from app.services.pdf_ocr_service import filter_legacy_ocr
        text = await filter_legacy_ocr(db, await db.get(Material, row.id), text)
    if not text.strip():
        return (), ''
    items = await asyncio.to_thread(_extract, uid, row.id, cid, row.title, text)
    # The reference for a question without a key must never include subsequent answers.
    introduction = []
    for line in text[:1200].splitlines():
        label = line.strip().lstrip('# ').strip('*').strip()
        if _HEADING.fullmatch(label) or _ANSWER.match(label) or re.search(r'答案[:：]|【答案】', line):
            break
        if label and not line.lstrip().startswith('#'):
            introduction.append(line)
    excerpt = ' '.join(' '.join(introduction).split())[:280]
    return items, excerpt
