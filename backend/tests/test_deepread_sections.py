from app.services.deepread_sections import (
    MAX_SECTION_CHARS,
    MIN_SECTION_CHARS,
    ChapterLike,
    split_sections,
    section_text,
)


def _joined_equals(content: str, sections) -> bool:
    """拼回去等于原文：不丢字、不重复、不越界。"""
    return "".join(content[s.start : s.end] for s in sections) == content


def test_prefers_chapter_table_and_keeps_offsets():
    content = "封面\n" + "第一章 绪论\n" + "甲" * 400 + "第二章 工艺\n" + "乙" * 400
    chapters = [
        ChapterLike(title="第一章 绪论", order_index=1, source_start=3, source_end=3 + 5 + 400),
        ChapterLike(title="第二章 工艺", order_index=2, source_start=3 + 5 + 400, source_end=len(content)),
    ]
    sections = split_sections(content, chapters)

    assert [s.title for s in sections] == ["第一章 绪论", "第二章 工艺"]
    assert [s.index for s in sections] == [1, 2]
    assert sections[0].start == 0  # 章节表之前的内容挂到第一段，不丢
    assert sections[-1].end == len(content)
    assert _joined_equals(content, sections)
    assert sections[0].chars == 5 + 400 + 3


def test_page_markers_and_heading_pattern_without_chapter_table():
    page1 = "[第 1 页]\n" + "第一章 概述\n" + "甲" * 300
    page2 = "\n[第 12 页]\n" + "第二章 材料\n" + "乙" * 300
    content = page1 + page2
    sections = split_sections(content)

    assert [s.title for s in sections] == ["第一章 概述", "第二章 材料"]
    assert sections[0].page_start == 1
    assert sections[1].page_start == 12 and sections[1].page_end == 12
    assert _joined_equals(content, sections)
    assert all(s.chars >= MIN_SECTION_CHARS for s in sections)


def test_markdown_headings_fallback():
    content = "# 总论\n" + "甲" * 260 + "\n## 方法\n" + "乙" * 260 + "\n## 结论\n" + "丙" * 260
    sections = split_sections(content)

    assert [s.title for s in sections] == ["总论", "方法", "结论"]
    assert _joined_equals(content, sections)
    assert section_text(content, sections[1]).startswith("## 方法")


def test_single_section_when_no_structure():
    content = "没有任何标题的一段材料" * 40
    sections = split_sections(content)
    assert len(sections) == 1
    assert sections[0].title == "全文"
    assert (sections[0].start, sections[0].end) == (0, len(content))


def test_duplicate_titles_get_page_ranges():
    """无章节资料的「全文」×N 必须带页区间，否则选章弹窗里全是同名项。"""
    content = "".join(f"[第 {n} 页]\n" + "甲" * 3000 for n in range(1, 13))
    sections = split_sections(content)

    assert len(sections) > 1
    titles = [s.title for s in sections]
    assert len(set(titles)) == len(titles), titles
    assert all(s.title.startswith("全文（页 ") for s in sections)
    assert _joined_equals(content, sections)


def test_front_matter_is_not_mistaken_for_first_chapter():
    """版权页/声明页顶着第 1 章的位置时，要标成封面·版权页，正文第 1 章仍是第 1 章。"""
    content = (
        "未经许可，不得以任何方式复制或抄袭本书之部分或全部内容。\n"
        + "甲" * 900
        + "\n第 1 章 表面组装技术\n"
        + "乙" * 900
    )
    sections = split_sections(content)

    assert sections[0].title == "封面·版权页"
    assert any(s.title.startswith("第 1 章") for s in sections[1:])
    assert _joined_equals(content, sections)


def test_oversized_section_splits_on_page_boundaries():
    body = "".join(f"[第 {n} 页]\n" + "甲" * 4000 for n in range(1, 5))
    content = "第一章 超长章\n" + body
    sections = split_sections(content)
    assert len(sections) > 1
    assert _joined_equals(content, sections)
    # 装箱切分：每段不超过上限，页码从第 1 页到第 4 页连续覆盖
    assert all(s.chars <= MAX_SECTION_CHARS for s in sections)
    assert sections[0].page_start == 1
    assert sections[-1].page_end == 4
    assert [s.page_start for s in sections] == sorted(s.page_start for s in sections)


def test_tiny_page_tail_does_not_swallow_next_chapter():
    content = (
        "第 1 章 长章\n[第 1 页]\n"
        + "甲" * 8900
        + "\n[第 2 页]\n"
        + "乙" * 100
        + "\n第 2 章 次章\n"
        + "丙" * 600
    )
    sections = split_sections(content)
    next_start = content.index("第 2 章 次章")
    assert sections[0].title == "第 1 章 长章"
    assert sections[0].end == next_start
    second = [s for s in sections if s.start == next_start]
    assert len(second) == 1 and second[0].title == "第 2 章 次章"
    assert _joined_equals(content, sections)


def test_blank_content_yields_nothing():
    assert split_sections("") == []
    assert split_sections("   \n\t ") == []


def test_tiny_leading_heading_merges_into_next_section():
    content = "第一章 极短\n" + "甲" * 500 + "\n第二章 也短\n" + "乙" * 500
    sections = split_sections(content)
    assert _joined_equals(content, sections)
    assert all(s.chars >= MIN_SECTION_CHARS for s in sections)


def test_toc_entries_are_folded_into_one_section():
    """目录页每行「第 N 章 …… /页码」被当成章节时，要并成一段目录而不是几十个假章节。"""
    toc = "".join(f"第 {i} 章\u2003第 {i} 个话题 /{i * 20}\n" for i in range(1, 13))
    body = "".join(f"第 {i} 章\u2003第 {i} 个话题\n" + f"正文字{i}" * 400 + "\n" for i in range(1, 13))
    content = "版权页\n" + "权" * 300 + "\n" + toc + body
    sections = split_sections(content)
    assert _joined_equals(content, sections)
    # 12 条目录 + 12 个正文段，归并后应远少于 24 段，且只出现一段「目录」
    assert len(sections) <= 15
    toc_sections = [s for s in sections if s.title.startswith("目录（")]
    assert len(toc_sections) == 1
    # 真章节标题还在，正文没被吞
    titles = [s.title for s in sections]
    assert any("第 12 个话题" in t for t in titles)

