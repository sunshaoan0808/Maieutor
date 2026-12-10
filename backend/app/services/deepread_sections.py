"""逐章精读的章节切分。

精读长教材时不能一次性把 30 万字塞给模型，要先切成「可独立精读的段」。
优先级：Chapter 表（已人工/自动建好章节）> 页码标记 `[第 N 页]` > 中文章节标题 > markdown 标题。
三条硬约束：段与段不重叠、拼回去等于原文（不丢字）、每段都带可回到原文的字符区间。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, Sequence


@dataclass(slots=True)
class Section:
    index: int
    title: str
    start: int
    end: int
    page_start: int | None = None
    page_end: int | None = None

    @property
    def chars(self) -> int:
        return self.end - self.start


@dataclass(slots=True)
class ChapterLike:
    """只依赖 Chapter 里切分真正用得到的字段，测试时不必造整行 ORM 对象。"""

    title: str
    order_index: int | None = None
    source_start: int | None = None
    source_end: int | None = None


PAGE_MARK = re.compile(r"\[第\s*(\d+)\s*页\]")
CN_CHAPTER = re.compile(r"^\s*(第\s*[0-9一二三四五六七八九十百]+\s*[章节篇]|Ch\s*\d+)\b.*$", re.M)
MD_HEADING = re.compile(r"^(#{1,2})\s+(.+)$", re.M)

# 小于这个字数的段并入下一段：孤零零的「第 3 章」标题不值得单独精读一次
MIN_SECTION_CHARS = 200

# 单段上限：超长章节按页码边界再切，避免一次精读撑爆上下文
MAX_SECTION_CHARS = 12000


def _page_of(content: str, offset: int, marks: Sequence[tuple[int, int]]) -> int | None:
    """某个字符偏移落在第几页（按最近的页码标记回推）。"""
    page = None
    for pos, num in marks:
        if pos <= offset:
            page = num
        else:
            break
    # 段落在第一个页码标记之前（封面/目录）时，按第一页算，别让页面区间空着
    if page is None and marks:
        page = marks[0][1]
    return page


def _from_chapters(content: str, chapters: Iterable[ChapterLike]) -> list[Section]:
    rows = [c for c in chapters if c.source_start is not None and c.source_end is not None]
    rows.sort(key=lambda c: (c.source_start or 0, c.order_index or 0))
    marks = [(m.start(), int(m.group(1))) for m in PAGE_MARK.finditer(content)]
    sections: list[Section] = []
    cursor = 0
    for row in rows:
        start = max(0, min(int(row.source_start or 0), len(content)))
        end = max(start, min(int(row.source_end or 0), len(content)))
        if end <= start:
            continue
        # 章节表有空洞时，空洞挂到前一段（保证拼回去等于原文）
        if start > cursor and sections:
            sections[-1] = Section(
                index=sections[-1].index,
                title=sections[-1].title,
                start=sections[-1].start,
                end=start,
                page_start=sections[-1].page_start,
                page_end=_page_of(content, start, marks),
            )
        sections.append(
            Section(
                index=len(sections) + 1,
                title=row.title.strip() or f"第 {len(sections) + 1} 段",
                start=start if sections else 0,
                end=end,
                page_start=_page_of(content, start, marks),
                page_end=_page_of(content, max(start, end - 1), marks),
            )
        )
        cursor = end
    if sections and cursor < len(content):
        sections[-1] = Section(
            index=sections[-1].index,
            title=sections[-1].title,
            start=sections[-1].start,
            end=len(content),
            page_start=sections[-1].page_start,
            page_end=_page_of(content, len(content) - 1, marks),
        )
    return sections


def _title_of(block: str, index: int) -> str:
    """段的标题取首行；首行不像标题（太长或是正文）就叫「开篇」。"""
    for line in block.splitlines():
        text = line.strip().lstrip("#").strip()
        if not text or PAGE_MARK.fullmatch(text):
            continue
        if len(text) <= 40:
            return text
        break
    return "开篇" if index == 1 else f"第 {index} 段"


def _from_pattern(content: str, pattern: re.Pattern[str]) -> list[Section]:
    marks = [(m.start(), int(m.group(1))) for m in PAGE_MARK.finditer(content)]
    hits = list(pattern.finditer(content))
    if not hits:
        return []
    # 标题落在 0 偏移时也要当边界，否则开头那一段会被误判成「开篇」
    boundaries = sorted({0, len(content), *(m.start() for m in hits)})
    sections: list[Section] = []
    for i in range(len(boundaries) - 1):
        start, end = boundaries[i], boundaries[i + 1]
        if end <= start:
            continue
        sections.append(
            Section(
                index=len(sections) + 1,
                title=_title_of(content[start:end], len(sections) + 1),
                start=start,
                end=end,
                page_start=_page_of(content, start, marks),
                page_end=_page_of(content, max(start, end - 1), marks),
            )
        )
    return sections


def _merge_tiny(sections: list[Section], content: str = "") -> list[Section]:
    """标题独占一段、内容在下一段时，把标题并到下一段（只在还剩下文时并）。"""
    merged: list[Section] = []
    carry: Section | None = None
    for section in sections:
        if carry is not None:
            fallback_title = carry.title == "开篇" or re.fullmatch(r"第 \d+ 段", carry.title)
            section = Section(
                index=section.index,
                title=section.title if fallback_title else carry.title,
                start=carry.start,
                end=section.end,
                page_start=carry.page_start,
                page_end=section.page_end,
            )
            carry = None
        body = PAGE_MARK.sub("", content[section.start : section.end]) if content else ""
        only_page_mark = bool(content) and not body.strip()
        if (only_page_mark or section.chars < MIN_SECTION_CHARS) and section.end < sections[-1].end:
            carry = section
            continue
        merged.append(section)
    if carry is not None:
        merged.append(carry)
    return [
        Section(index=i + 1, title=s.title, start=s.start, end=s.end,
                page_start=s.page_start, page_end=s.page_end)
        for i, s in enumerate(merged)
    ]


def _split_oversized(sections: list[Section], content: str) -> list[Section]:
    """超长段按页码标记再切；切点找不到页码时就保持原段（不硬切碎句子）。"""
    marks = [(m.start(), int(m.group(1))) for m in PAGE_MARK.finditer(content)]
    out: list[Section] = []
    for section in sections:
        if section.chars <= MAX_SECTION_CHARS:
            out.append(section)
            continue
        cuts = [section.start] + [
            pos for pos, _ in marks if section.start < pos < section.end
        ] + [section.end]
        for a, b in zip(cuts, cuts[1:]):
            if b - a <= 0:
                continue
            out.append(
                Section(
                    index=0,
                    title=section.title,
                    start=a,
                    end=b,
                    page_start=_page_of(content, a, marks),
                    page_end=_page_of(content, max(a, b - 1), marks),
                )
            )
    # 同一页被切出来的碎段（标题在标记前、正文在标记后）重新并回去
    merged: list[Section] = []
    for section in out:
        if (
            merged
            and merged[-1].page_start is not None
            and merged[-1].page_start == section.page_start
            and merged[-1].title == section.title
        ):
            last = merged[-1]
            merged[-1] = Section(index=0, title=last.title, start=last.start, end=section.end,
                                 page_start=last.page_start, page_end=section.page_end)
        else:
            merged.append(section)
    return [
        Section(index=i + 1, title=s.title, start=s.start, end=s.end,
                page_start=s.page_start, page_end=s.page_end)
        for i, s in enumerate(merged)
    ]


def split_sections(content: str, chapters: Sequence[ChapterLike] | None = None) -> list[Section]:
    """返回按原文顺序排列、互不重叠、拼回去等于原文的段列表。"""
    if not content or not content.strip():
        return []
    sections = _from_chapters(content, chapters or [])
    if not sections:
        sections = _from_pattern(content, CN_CHAPTER)
    if not sections:
        sections = _from_pattern(content, MD_HEADING)
    if not sections:
        marks = [(m.start(), int(m.group(1))) for m in PAGE_MARK.finditer(content)]
        sections = [
            Section(
                index=1,
                title="全文",
                start=0,
                end=len(content),
                page_start=_page_of(content, 0, marks),
                page_end=_page_of(content, len(content) - 1, marks),
            )
        ]
    return _split_oversized(_merge_tiny(sections, content), content)


def section_text(content: str, section: Section) -> str:
    return content[section.start : section.end]
