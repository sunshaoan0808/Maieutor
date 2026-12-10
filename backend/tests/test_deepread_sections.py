from app.services.deepread_sections import (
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


def test_oversized_section_splits_on_page_boundaries():
    body = "".join(f"[第 {n} 页]\n" + "甲" * 4000 for n in range(1, 5))
    content = "第一章 超长章\n" + body
    sections = split_sections(content)
    assert len(sections) > 1
    assert _joined_equals(content, sections)
    assert [s.page_start for s in sections] == [1, 2, 3, 4]
    assert all(s.chars <= 12000 for s in sections)


def test_blank_content_yields_nothing():
    assert split_sections("") == []
    assert split_sections("   \n\t ") == []


def test_tiny_leading_heading_merges_into_next_section():
    content = "第一章 极短\n" + "甲" * 500 + "\n第二章 也短\n" + "乙" * 500
    sections = split_sections(content)
    assert _joined_equals(content, sections)
    assert all(s.chars >= MIN_SECTION_CHARS for s in sections)
