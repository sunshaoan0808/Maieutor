"""逐章精读的章节切分。

精读长教材时不能一次性把 30 万字塞给模型，要先切成「可独立精读的段」。
优先级：Chapter 表（已人工/自动建好章节）> 页码标记 `[第 N 页]` > 中文章节标题 > markdown 标题。
三条硬约束：段与段不重叠、拼回去等于原文（不丢字）、每段都带可回到原文的字符区间。
"""

from __future__ import annotations

import re
from collections import Counter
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

# 单段上限：超长章节按页码边界再切，避免一次精读撑爆上下文。
# 与 deepread_pipeline.MAX_CHARS_PER_CALL(9000) 对齐，段切得比调用上限还大就没法装箱了。
MAX_SECTION_CHARS = 9000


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


def _merge_tiny_tails(sections: list[Section]) -> list[Section]:
    """Merge leftover page-tail fragments into the previous section.

    After oversized sections are split at page boundaries, the last fragment
    can be shorter than MIN_SECTION_CHARS. Merging it into the *next* section
    would move the next chapter's heading and title backwards, swallowing the
    first pages of that chapter. A tail belongs to the section before it.
    """
    merged: list[Section] = []
    for section in sections:
        if merged and section.chars < MIN_SECTION_CHARS:
            prev = merged[-1]
            merged[-1] = Section(
                index=prev.index,
                title=prev.title,
                start=prev.start,
                end=section.end,
                page_start=prev.page_start,
                page_end=section.page_end,
            )
            continue
        merged.append(section)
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
        # 按页码边界装箱：每段尽量接近上限，但不超过上限（超了模型调用会撑爆）
        cuts = [section.start] + [
            pos for pos, _ in marks if section.start < pos < section.end
        ] + [section.end]
        chunk_start = cuts[0]
        pending = cuts[1:-1]
        while chunk_start < cuts[-1]:
            remaining = cuts[-1] - chunk_start
            candidates = [pos for pos in pending if pos - chunk_start <= MAX_SECTION_CHARS]
            if candidates and candidates[-1] - chunk_start >= MAX_SECTION_CHARS // 2:
                chunk_end = candidates[-1]
            elif remaining <= MAX_SECTION_CHARS:
                chunk_end = cuts[-1]
            else:
                # 页码间隔比上限还大（整页 30k 的扫描件）：宁可硬切，也不能让单段撑爆一次模型调用
                chunk_end = chunk_start + MAX_SECTION_CHARS
            out.append(
                Section(
                    index=0,
                    title=section.title,
                    start=chunk_start,
                    end=chunk_end,
                    page_start=_page_of(content, chunk_start, marks),
                    page_end=_page_of(content, max(chunk_start, chunk_end - 1), marks),
                )
            )
            chunk_start = chunk_end
            pending = [pos for pos in pending if pos > chunk_start]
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


def _normalized_title(title: str) -> str:
    """标题归一：去掉页码尾巴、全角空格、零宽字符，用来识别"目录条目"和"正文同名章节"。"""
    text = title.replace("\ufeff", "").replace("\u2003", " ").replace("\u3000", " ")
    text = text.strip()
    # 目录行形如「第 1 章 话题 /20」，页码和斜杠要反复剥，剥完可能又露出新的斜杠
    for _ in range(3):
        stripped = re.sub(r"[/／]?\s*\d+\s*$", "", text)
        stripped = re.sub(r"[/／\s·．.\-—_]+$", "", stripped.strip())
        if stripped == text:
            break
        text = stripped
    return re.sub(r"\s+", "", text)


def _looks_like_toc_body(block: str) -> bool:
    """段内几乎全是「短标题行」（目录排版）就当成目录页。

    正文段落是长句换行，目录页则是每行一个章节名 + 页码；
    所以「非空行里 85% 以上不超过 40 字」且至少有 3 行，是目录的强特征。
    """
    lines = [ln.strip() for ln in PAGE_MARK.sub("", block).splitlines()]
    lines = [ln for ln in lines if ln]
    if len(lines) < 3:
        return False
    short = sum(1 for ln in lines if len(ln) <= 40)
    return short >= 0.85 * len(lines)


def _fold_toc_entries(sections: list[Section], content: str) -> list[Section]:
    """把"目录页被当成章节"的碎片并成一段目录。

    病根：教材目录页每行都写着「第 N 章 …… /页码」，标题正则照样命中，
    于是目录被切成几十个 200~600 字的假章节；真章节在后面又出现一次。
    两个判据（命中一个就算目录条目）：
    1. 同名（归一后）章节里，这段字数不足最长那段的 1/3 —— 目录条目 vs 真正文；
    2. 段内正文几乎全是短标题行 —— 典型目录排版。
    连续命中的目录条目合并成一段，原文一个字都不丢（只改变切分边界）。
    """
    if len(sections) < 3:
        return sections
    longest: dict[str, int] = {}
    for section in sections:
        key = _normalized_title(section.title)
        if key:
            longest[key] = max(longest.get(key, 0), section.chars)

    def is_toc_like(section: Section) -> bool:
        key = _normalized_title(section.title)
        if not key:
            return False
        biggest = longest.get(key, 0)
        return biggest >= 3 * max(section.chars, 1) and biggest >= MIN_SECTION_CHARS * 2

    merged: list[Section] = []
    run = 0
    in_toc_run = False
    for section in sections:
        toc_like = is_toc_like(section)
        if merged and toc_like and in_toc_run:
            last = merged[-1]
            run += 1
            merged[-1] = Section(
                index=0,
                title=f"目录（{run + 1} 条归并）",
                start=last.start,
                end=section.end,
                page_start=last.page_start,
                page_end=section.page_end,
            )
            continue
        in_toc_run = toc_like
        run = 0
        merged.append(section)
    return [
        Section(index=i + 1, title=s.title, start=s.start, end=s.end,
                page_start=s.page_start, page_end=s.page_end)
        for i, s in enumerate(merged)
    ]


def _merge_same_titles(sections: list[Section]) -> list[Section]:
    """页眉重复写章节名时，同一章的每一页都会被当成新段，这里按标题归一后并回去。

    教材/OCR 扫描件常见「每页页眉都印着第 N 章 + 页码」，标题正则会在每页重复命中；
    归一化去掉了页码尾巴，所以连续同名段就是同一章的连续内容。
    """
    merged: list[Section] = []
    for section in sections:
        key = _normalized_title(section.title)
        if merged:
            prev = merged[-1]
            prev_key = _normalized_title(prev.title)
            if key and key == prev_key and prev.chars < MAX_SECTION_CHARS * 3:
                merged[-1] = Section(
                    index=prev.index,
                    title=prev.title,
                    start=prev.start,
                    end=section.end,
                    page_start=prev.page_start,
                    page_end=section.page_end,
                )
                continue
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
    sections = _split_oversized(
        _merge_tiny(_fold_toc_entries(_merge_same_titles(sections), content), content), content
    )
    # 长章切完后可能留下几页的尾巴（不足 MIN_SECTION_CHARS），再并一次，别让碎段进精读清单
    final = _disambiguate_titles(_merge_tiny_tails(sections), content)
    final = [
        Section(index=s.index, title=_display_title(s.title), start=s.start, end=s.end,
                page_start=s.page_start, page_end=s.page_end)
        for s in final
    ]
    return _label_front_matter(final)


def _disambiguate_titles(sections: list[Section], content: str) -> list[Section]:
    """同名段（无章节资料的「全文」、被长度切开的同一长章）补页区间，选章弹窗里才分得清。"""
    if len(sections) < 2:
        return sections
    counts = Counter(_normalized_title(section.title) for section in sections)
    seen: dict[str, int] = {}
    out: list[Section] = []
    for section in sections:
        key = _normalized_title(section.title)
        if counts[key] <= 1:
            out.append(section)
            continue
        seen[key] = seen.get(key, 0) + 1
        if (
            section.page_start is not None
            and section.page_end is not None
            and section.page_end > section.page_start
        ):
            suffix = f"（页 {section.page_start}–{section.page_end}）"
        else:
            suffix = f"（第 {seen[key]} 段）"
        out.append(
            Section(
                index=section.index,
                title=f"{section.title}{suffix}",
                start=section.start,
                end=section.end,
                page_start=section.page_start,
                page_end=section.page_end,
            )
        )
    return out


def _display_title(title: str) -> str:
    """标题里常混进 BOM、零宽字符、全角空格（扫描件锚点），直接显示会多出怪空格。"""
    text = title.replace("\ufeff", "").replace("\u200b", "").replace("\u200c", "")
    text = text.replace("\u3000", " ").replace("\u2003", " ")
    return re.sub(r"\s+", " ", text).strip()


def _label_front_matter(sections: list[Section]) -> list[Section]:
    """教材首段常是版权页/前言，不该顶着「第 1 章」的位置；有正文第 1 章时把它标成前置页。"""
    if len(sections) < 2:
        return sections
    head = _normalized_title(sections[0].title)
    if re.match(r"^\s*(第\s*[0-9一二三四五六七八九十]+\s*[章节篇]|Ch\s*\d+)", head):
        return sections
    # 短标题可能是真章节名（前言/序），只有「整句标题」或小段前置内容才改标
    if len(head) <= 24 and sections[0].chars >= 3000:
        return sections
    has_first_chapter = any(
        re.match(r"^\s*(第\s*1\s*[章节篇]|Ch\s*1\b)", _normalized_title(section.title))
        for section in sections[1:5]
    )
    if not has_first_chapter:
        return sections
    first = sections[0]
    sections = list(sections)
    sections[0] = Section(
        index=first.index,
        title="封面·版权页",
        start=first.start,
        end=first.end,
        page_start=first.page_start,
        page_end=first.page_end,
    )
    return sections


def section_text(content: str, section: Section) -> str:
    return content[section.start : section.end]
