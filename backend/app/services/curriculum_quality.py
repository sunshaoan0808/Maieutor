"""课程结构体检、重切与课程级目标相关纯逻辑。

这里不访问数据库，便于单元测试，也便于修复脚本与 API 共用同一套规则。
"""
from __future__ import annotations

import math
import re
import statistics
import unicodedata
from dataclasses import dataclass
from typing import Iterable, Sequence

MIN_LESSON_CHARS = 3000
MAX_LESSON_CHARS = 6000
SHORT_LESSON_FLOOR = 200

CHAPTER_RE = re.compile(r"第\s*([0-9０-９零〇一二三四五六七八九十百两]+)\s*章")
APPENDIX_RE = re.compile(r"附录\s*([A-Za-zＡ-Ｚａ-ｚ0-9０-９一二三四五六七八九十]+)")
PAGE_MARKER_RE = re.compile(r"\[第\s*(\d+)\s*页\]")
SECTION_NUMBER_RE = re.compile(r"^\s*(?:第\s*[0-9０-９]+\s*[章节]|附录\s*[A-Za-z]|\d+(?:\.\d+)+)")


def _nfkc(value: str | None) -> str:
    return unicodedata.normalize("NFKC", value or "").strip()


def chapter_key_from_title(title: str | None) -> str | None:
    """返回稳定的章节键，例如 chapter:3 / appendix:B；普通标题返回 None。"""
    text = _nfkc(title)
    if not text:
        return None
    match = CHAPTER_RE.search(text)
    if match:
        number = match.group(1).replace(" ", "")
        return f"chapter:{number}"
    match = APPENDIX_RE.search(text)
    if match:
        return f"appendix:{match.group(1).upper()}"
    return None


def clean_section_title(title: str | None) -> str:
    text = re.sub(r"\s+", " ", _nfkc(title)).strip(" /　-—")
    # split_sections 的标题常带页范围或页眉页码，如 “第1章/xxx · 052”“第1章 xxx 3(页 15–23)”。
    text = re.sub(r"\s*\(页\s*\d+\s*[–\-~]\s*\d+\)\s*$", "", text)
    text = re.sub(r"\s*[·•]\s*\d{1,4}$", "", text)
    text = re.sub(r"\s+\d{1,4}$", "", text)
    return text.strip()[:197]


def _chapter_number_from_key(key: str) -> str | None:
    return key.split(":", 1)[1] if key.startswith("chapter:") else None


def _compact_key(key: str) -> str:
    return key.replace(" ", "").lower()


def chapter_keys_in_text(text: str | None) -> set[str]:
    """检测一段文本正文里出现了多少个大章标题。"""
    content = _nfkc(text)
    keys: set[str] = set()
    for match in CHAPTER_RE.finditer(content):
        keys.add(f"chapter:{match.group(1).replace(' ', '')}")
    for match in APPENDIX_RE.finditer(content):
        keys.add(f"appendix:{match.group(1).upper()}")
    return keys


# ---------------------------------------------------------------------------
# 课时重切
# ---------------------------------------------------------------------------


def _boundary_candidates(text: str) -> list[tuple[int, int]]:
    """返回 (位置, 优先级)，优先级越小越适合作为切割点。"""
    candidates: set[tuple[int, int]] = set()
    for match in PAGE_MARKER_RE.finditer(text):
        candidates.add((match.start(), 0))
    for match in re.finditer(r"\n[ \t]*\n+", text):
        candidates.add((match.end(), 1))
    for match in re.finditer(r"\n(?=(?:第\s*\d+\s*章|\d+(?:\.\d+)+|[一二三四五六七八九十]+[、.]|（[一二三四五六七八九十]+）))", text):
        candidates.add((match.start() + 1, 2))
    for match in re.finditer(r"\n", text):
        candidates.add((match.start() + 1, 3))
    return sorted(candidates)


def split_text_into_lessons(
    text: str,
    min_chars: int = MIN_LESSON_CHARS,
    max_chars: int = MAX_LESSON_CHARS,
) -> list[str]:
    """按自然边界把超长章节切成 3000–6000 字的课时。

    - 原文不足 max_chars 时原样返回一节；
    - 长文按页标记/空行/标题优先切，不切断页标记；
    - 所有切点会限制在 [min_chars, max_chars]，确保每节可一次学完。
    """
    content = (text or "").strip()
    if not content:
        return []
    if len(content) <= max_chars:
        return [content]

    candidates = _boundary_candidates(content)
    chunks: list[str] = []
    remaining = content
    while len(remaining) > max_chars:
        total = len(remaining)
        parts = math.ceil(total / max_chars)
        target = round(total / parts)
        low = max(min_chars, target - 900, total - max_chars * (parts - 1))
        high = min(max_chars, target + 900, total - min_chars * (parts - 1))
        if low > high:
            low = high = min(max_chars, max(min_chars, target))
        best = None
        best_score = None
        # 二分查找窗口内候选边界
        lo = 0
        hi = len(candidates)
        while lo < hi:
            mid = (lo + hi) // 2
            if candidates[mid][0] < low:
                lo = mid + 1
            else:
                hi = mid
        index = lo
        while index < len(candidates):
            position, priority = candidates[index]
            if position > high:
                break
            if position >= low:
                score = abs(position - target) + priority * 160
                if best_score is None or score < best_score:
                    best, best_score = position, score
            index += 1
        cut = best if best is not None else min(high, max(low, target))
        # 极端情况下，硬切点可能落在页标记内部；回退到标记起点。
        for match in PAGE_MARKER_RE.finditer(remaining):
            if match.start() < cut < match.end():
                cut = match.start()
                break
        if cut <= 0 or cut >= total:
            cut = min(high, max(low, target))
        chunk = remaining[:cut].strip()
        if chunk:
            chunks.append(chunk)
        remaining = remaining[cut:].strip()
    if remaining:
        chunks.append(remaining)
    return chunks


def page_range_for_chunk(chunk: str, fallback_start: int | None, fallback_end: int | None) -> tuple[int | None, int | None]:
    markers = [int(value) for value in PAGE_MARKER_RE.findall(chunk or "")]
    if markers:
        return min(markers), max(markers)
    return fallback_start, fallback_end


# ---------------------------------------------------------------------------
# 从资料原文重建课时结构
# ---------------------------------------------------------------------------


@dataclass
class CanonicalLesson:
    order_index: int
    title: str
    content: str
    page_start: int | None
    page_end: int | None
    source_start: int | None
    source_end: int | None
    chapter_key: str | None
    chapter_title: str
    chapter_lesson_index: int
    chapter_lesson_count: int


def _section_groups(material_content: str):
    """使用现有 split_sections 识别正文中的章，跳过目录与封面。"""
    from app.services.deepread_sections import split_sections

    sections = split_sections(material_content)
    groups: dict[str, dict] = {}
    for section in sections:
        title = getattr(section, "title", "") or ""
        # split_sections 的标题可能带 “目录（14 条归并）” 之类说明。
        normalized_title = _nfkc(title)
        if "目录" in normalized_title or "contents" in normalized_title.lower():
            continue
        key = chapter_key_from_title(normalized_title)
        if not key:
            continue
        page_start = getattr(section, "page_start", None)
        page_end = getattr(section, "page_end", None)
        start = int(getattr(section, "start", 0))
        end = int(getattr(section, "end", 0))
        if end <= start:
            continue
        group = groups.get(key)
        if group is None:
            group = {
                "key": key,
                "section_title": title,
                "start": start,
                "end": end,
                "page_start": page_start,
                "page_end": page_end,
            }
            groups[key] = group
        else:
            group["start"] = min(group["start"], start)
            group["end"] = max(group["end"], end)
            if page_start is not None:
                group["page_start"] = page_start if group["page_start"] is None else min(group["page_start"], page_start)
            if page_end is not None:
                group["page_end"] = page_end if group["page_end"] is None else max(group["page_end"], page_end)
    return sorted(groups.values(), key=lambda item: item["start"])


def build_canonical_lessons(
    material_content: str,
    material_title: str | None = None,
    existing_chapters: Sequence | None = None,
) -> list[CanonicalLesson]:
    """根据原文的大章标题重建顶层课时，不保留错误的父子挂载。"""
    content = material_content or ""
    if not content.strip():
        return []
    existing_titles: dict[str, str] = {}
    for chapter in existing_chapters or []:
        if getattr(chapter, "parent_id", None) is not None:
            continue
        key = chapter_key_from_title(getattr(chapter, "title", ""))
        if key and key not in existing_titles:
            existing_titles[key] = _nfkc(getattr(chapter, "title", ""))

    groups = _section_groups(content)
    lessons: list[CanonicalLesson] = []
    for group in groups:
        raw = content[group["start"]:group["end"]].strip()
        if not raw:
            continue
        chapter_key = group["key"]
        title = existing_titles.get(chapter_key) or clean_section_title(group["section_title"]) or (material_title or "未命名课程")
        parts = split_text_into_lessons(raw)
        if not parts:
            continue
        cursor = 0
        for index, part in enumerate(parts, start=1):
            page_start, page_end = page_range_for_chunk(part, group.get("page_start"), group.get("page_end"))
            chunk_title = title if len(parts) == 1 else f"{title}（{index}/{len(parts)}）"[:197]
            found = raw.find(part, cursor)
            if found < 0:
                found = raw.find(part)
            if found < 0:
                found = cursor
            source_start = group["start"] + found
            source_end = source_start + len(part)
            cursor = max(cursor, found + len(part))
            lessons.append(
                CanonicalLesson(
                    order_index=0,
                    title=chunk_title,
                    content=part,
                    page_start=page_start,
                    page_end=page_end,
                    source_start=source_start,
                    source_end=source_end,
                    chapter_key=chapter_key,
                    chapter_title=title,
                    chapter_lesson_index=index,
                    chapter_lesson_count=len(parts),
                )
            )
    for index, lesson in enumerate(lessons, start=1):
        lesson.order_index = index
    return lessons


def build_lessons_from_existing_chapters(existing_chapters: Sequence) -> list[CanonicalLesson]:
    """无章标题材料（如单篇论文）的兜底：沿用现有顶层章节，只做超长重切。"""
    lessons: list[CanonicalLesson] = []
    rows = sorted(
        [chapter for chapter in existing_chapters if getattr(chapter, "parent_id", None) is None],
        key=lambda chapter: (getattr(chapter, "order_index", None) if getattr(chapter, "order_index", None) is not None else 10**9, getattr(chapter, "id", 0)),
    )
    # 若顶层全为空，但有子节点，则用子节点原文兜底（由调用方决定是否允许）。
    if not any((getattr(chapter, "content", "") or "").strip() for chapter in rows):
        rows = sorted(
            [chapter for chapter in existing_chapters if getattr(chapter, "content", None)],
            key=lambda chapter: (getattr(chapter, "order_index", None) if getattr(chapter, "order_index", None) is not None else 10**9, getattr(chapter, "id", 0)),
        )
    for chapter in rows:
        raw = (getattr(chapter, "content", "") or "").strip()
        if not raw:
            continue
        title = _nfkc(getattr(chapter, "title", "")) or "未命名课时"
        parts = split_text_into_lessons(raw)
        for index, part in enumerate(parts, start=1):
            page_start, page_end = page_range_for_chunk(
                part, getattr(chapter, "page_start", None), getattr(chapter, "page_end", None)
            )
            lessons.append(
                CanonicalLesson(
                    order_index=0,
                    title=title if len(parts) == 1 else f"{title}（{index}/{len(parts)}）"[:197],
                    content=part,
                    page_start=page_start,
                    page_end=page_end,
                    source_start=getattr(chapter, "source_start", None),
                    source_end=getattr(chapter, "source_end", None),
                    chapter_key=chapter_key_from_title(title),
                    chapter_title=title,
                    chapter_lesson_index=index,
                    chapter_lesson_count=len(parts),
                )
            )
    for index, lesson in enumerate(lessons, start=1):
        lesson.order_index = index
    return lessons


# ---------------------------------------------------------------------------
# 体检
# ---------------------------------------------------------------------------


def _child_mismatch(parent_title: str | None, child_title: str | None) -> bool:
    """判断子章是否明显挂错父章。

    例：附录B 下挂 “1.1 电子封装工程” / “3.4 再流焊接” 为明显串位；
    第3章 下挂 “3.4 再流焊接” 属正常小节。
    """
    parent_key = chapter_key_from_title(parent_title)
    parent = _nfkc(parent_title)
    child = _nfkc(child_title)
    if not child:
        return False
    parent_chapter = _chapter_number_from_key(parent_key) if parent_key else None
    child_chapter_match = CHAPTER_RE.search(child)
    if child_chapter_match:
        if parent_chapter is None:
            return True
        return child_chapter_match.group(1).replace(" ", "") != parent_chapter
    if parent_chapter and re.match(r"^\d+\.\d+", child):
        prefix = child.split(".", 1)[0]
        return prefix != parent_chapter
    if parent_chapter is None and SECTION_NUMBER_RE.match(child):
        # 附录/前言下挂带大面积编号的小节：若父章是附录，则明显串位。
        return bool(APPENDIX_RE.search(parent))
    return False


def audit_curriculum(material, chapters: Iterable) -> dict:
    rows = list(chapters)
    top_level = [chapter for chapter in rows if getattr(chapter, "parent_id", None) is None]
    children = [chapter for chapter in rows if getattr(chapter, "parent_id", None) is not None]
    lengths = [len((getattr(chapter, "content", "") or "").strip()) for chapter in top_level]

    oversized = [
        {"id": chapter.id, "title": chapter.title, "chars": length}
        for chapter, length in zip(top_level, lengths)
        if length > MAX_LESSON_CHARS
    ]
    empty = [
        {"id": chapter.id, "title": chapter.title}
        for chapter, length in zip(top_level, lengths)
        if length == 0
    ]
    mixed = []
    for chapter, length in zip(top_level, lengths):
        if length <= MAX_LESSON_CHARS:
            continue
        keys = chapter_keys_in_text(getattr(chapter, "content", ""))
        own = chapter_key_from_title(getattr(chapter, "title", ""))
        if len(keys) >= 2 or (own and keys and own not in keys):
            mixed.append(
                {
                    "id": chapter.id,
                    "title": chapter.title,
                    "detected_chapters": sorted(keys)[:8],
                }
            )

    row_by_id = {chapter.id: chapter for chapter in rows}
    misparented = []
    for child in children:
        parent = row_by_id.get(getattr(child, "parent_id", None))
        parent_title = getattr(parent, "title", "") if parent else ""
        if parent is None or _child_mismatch(parent_title, getattr(child, "title", "")):
            misparented.append(
                {
                    "id": child.id,
                    "title": child.title,
                    "parent_id": getattr(child, "parent_id", None),
                    "parent_title": parent_title,
                }
            )

    pack_count = sum(1 for chapter in top_level if getattr(chapter, "lesson_json", None) is not None)
    issues: list[dict] = []
    if mixed:
        issues.append(
            {
                "code": "mixed_chapter_content",
                "severity": "block",
                "count": len(mixed),
                "message": f"{len(mixed)} 个章节正文里混入了其他章，目录/附录挂载已失真",
                "items": mixed[:12],
            }
        )
    if misparented:
        issues.append(
            {
                "code": "misparented_children",
                "severity": "block",
                "count": len(misparented),
                "message": f"{len(misparented)} 个小节挂错父章（如正文小节挂在附录下）",
                "items": misparented[:12],
            }
        )
    if oversized:
        issues.append(
            {
                "code": "oversized_lessons",
                "severity": "block",
                "count": len(oversized),
                "message": f"{len(oversized)} 个课时超过 {MAX_LESSON_CHARS} 字，不能一次学完",
                "items": oversized[:12],
            }
        )
    if empty:
        issues.append(
            {
                "code": "empty_lessons",
                "severity": "block",
                "count": len(empty),
                "message": f"{len(empty)} 个顶层课时没有正文",
                "items": empty[:12],
            }
        )
    if top_level and pack_count < len(top_level):
        issues.append(
            {
                "code": "missing_lesson_packs",
                "severity": "warn",
                "count": len(top_level) - pack_count,
                "message": f"课时包仅覆盖 {pack_count}/{len(top_level)} 节，其余尚未自动备课",
            }
        )

    status = "ok"
    if any(issue["severity"] == "block" for issue in issues):
        status = "block"
    elif issues:
        status = "warn"

    return {
        "status": status,
        "issues": issues,
        "metrics": {
            "top_level_lessons": len(top_level),
            "all_chapter_rows": len(rows),
            "content_chars": sum(lengths),
            "min_chars": min(lengths) if lengths else 0,
            "median_chars": round(statistics.median(lengths)) if lengths else 0,
            "max_chars": max(lengths) if lengths else 0,
            "oversized": len(oversized),
            "empty": len(empty),
            "misparented": len(misparented),
            "mixed": len(mixed),
            "pack_ready": pack_count,
            "pack_coverage": round(pack_count / len(top_level), 3) if top_level else 0.0,
        },
    }


# ---------------------------------------------------------------------------
# 课程目标
# ---------------------------------------------------------------------------


def normalize_course_outcomes(raw: object, lesson_ids: Sequence[int]) -> list[dict]:
    """校验并规范化 3–5 条课程目标。"""
    if isinstance(raw, dict):
        raw = raw.get("outcomes")
    if not isinstance(raw, list):
        raise ValueError("课程目标必须为 3–5 条")
    valid_ids = {int(item) for item in lesson_ids}
    outcomes: list[dict] = []
    for item in raw:
        if isinstance(item, str):
            text = item.strip()
            linked: list[int] = []
        elif isinstance(item, dict):
            text = str(item.get("text") or item.get("objective") or "").strip()
            linked = []
            for value in item.get("lesson_ids") or item.get("chapters") or []:
                try:
                    numeric = int(value)
                except (TypeError, ValueError):
                    continue
                if numeric in valid_ids:
                    linked.append(numeric)
        else:
            continue
        if text:
            outcomes.append({"text": text[:300], "lesson_ids": sorted(set(linked))})
        if len(outcomes) == 5:
            break
    if len(outcomes) < 3:
        raise ValueError("课程目标不足 3 条")
    return outcomes
