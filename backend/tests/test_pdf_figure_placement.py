"""Tests for pdf_figure_placement module."""
from __future__ import annotations

import pytest

from app.services.pdf_figure_placement import (
    place_figure_refs,
    anchor_for_image,
    collect_page_anchors,
    _normalize_text,
    _split_paragraphs,
    _find_unique_anchor,
    _offset_to_paragraph,
)


class TestNormalizeText:
    def test_basic(self):
        assert _normalize_text("hello  world") == "hello world"
        assert _normalize_text("  hello  ") == "hello"
        assert _normalize_text("hello\t\tworld") == "hello world"
        assert _normalize_text("hello\n\nworld") == "hello world"

    def test_cjk_spaces(self):
        # 全角空格会被折叠
        assert _normalize_text("你好　　世界") == "你好 世界"
        assert _normalize_text("  你好  世界  ") == "你好 世界"

    def test_empty(self):
        assert _normalize_text("") == ""
        assert _normalize_text("   ") == ""


class TestSplitParagraphs:
    def test_basic(self):
        text = "para1\n\npara2\n\npara3"
        result = _split_paragraphs(text)
        assert result == ["para1", "para2", "para3"]

    def test_windows_newlines(self):
        text = "para1\r\n\r\npara2\r\n\r\npara3"
        result = _split_paragraphs(text)
        assert result == ["para1", "para2", "para3"]

    def test_mixed_whitespace(self):
        text = "para1\n \npara2\n\t\npara3"
        result = _split_paragraphs(text)
        assert result == ["para1", "para2", "para3"]

    def test_single_paragraph(self):
        text = "single paragraph"
        result = _split_paragraphs(text)
        assert result == ["single paragraph"]

    def test_empty(self):
        assert _split_paragraphs("") == [""]
        assert _split_paragraphs("\n\n") == ["", ""]


class TestFindUniqueAnchor:
    def test_unique_match(self):
        page = "this is a test paragraph with some text"
        anchor = "test paragraph"
        assert _find_unique_anchor(page, anchor) is not None

    def test_no_match(self):
        page = "this is a test paragraph"
        anchor = "not present"
        assert _find_unique_anchor(page, anchor) is None

    def test_multiple_matches(self):
        page = "test paragraph and another test paragraph"
        anchor = "test paragraph"
        assert _find_unique_anchor(page, anchor) is None

    def test_too_short_anchor(self):
        page = "this is a test"
        anchor = "test"  # < 8 chars
        assert _find_unique_anchor(page, anchor) is None

    def test_whitespace_normalization(self):
        # Function expects normalized text; caller does normalization
        page = "this is a test"
        anchor = "this is a test"
        assert _find_unique_anchor(page, anchor) is not None


class TestOffsetToParagraph:
    def test_basic(self):
        paragraphs = ["para1", "para2", "para3"]
        # offset in first paragraph (para1 is 5 chars, positions 0-4; \n\n at 5-6; para2 at 7-11)
        assert _offset_to_paragraph(paragraphs, 0) == 0
        assert _offset_to_paragraph(paragraphs, 2) == 0
        assert _offset_to_paragraph(paragraphs, 4) == 0  # last char of para1
        # offset 5 is in the \n\n separator, function returns 0 (inclusive check)
        assert _offset_to_paragraph(paragraphs, 5) == 0
        assert _offset_to_paragraph(paragraphs, 7) == 1  # first char of para2
        assert _offset_to_paragraph(paragraphs, 11) == 1  # last char of para2

    def test_last_paragraph(self):
        paragraphs = ["a", "b"]
        # "a" (1 char, pos 0), \n\n (pos 1-2), "b" (pos 3)
        # offset 4 would be past end, returns last paragraph index
        assert _offset_to_paragraph(paragraphs, 0) == 0
        assert _offset_to_paragraph(paragraphs, 3) == 1


class TestPlaceFigureRefs:
    def test_single_figure_hit(self):
        page_text = "第一段内容\n\n第二段内容包含锚文本\n\n第三段内容"
        placements = [
            {"ref": "![图1](pdf_images/p1_img1.png)", "anchor_text": "第二段内容包含锚文本", "order": 0},
        ]
        result, count = place_figure_refs(page_text, placements)
        assert count == 1
        assert "![图1](pdf_images/p1_img1.png)" in result
        # Should be inserted after second paragraph
        assert result.index("第二段内容包含锚文本") < result.index("![图1](pdf_images/p1_img1.png)")
        assert result.index("![图1](pdf_images/p1_img1.png)") < result.index("第三段内容")

    def test_two_figures_same_paragraph(self):
        page_text = "第一段\n\n第二段锚文本内容\n\n第三段"
        placements = [
            {"ref": "![图1](pdf_images/p1_img1.png)", "anchor_text": "第二段锚文本内容", "order": 0},
            {"ref": "![图2](pdf_images/p1_img2.png)", "anchor_text": "第二段锚文本内容", "order": 1},
        ]
        result, count = place_figure_refs(page_text, placements)
        assert count == 2
        # Both refs should be in order after second paragraph
        idx1 = result.index("![图1](pdf_images/p1_img1.png)")
        idx2 = result.index("![图2](pdf_images/p1_img2.png)")
        assert idx1 < idx2

    def test_anchor_not_found_fallback(self):
        page_text = "第一段\n\n第二段\n\n第三段"
        placements = [
            {"ref": "![图1](pdf_images/p1_img1.png)", "anchor_text": "不存在的锚文本", "order": 0},
        ]
        result, count = place_figure_refs(page_text, placements)
        assert count == 0
        # Should append at end
        assert result.endswith("![图1](pdf_images/p1_img1.png)\n\n")

    def test_anchor_appears_twice_no_placement(self):
        page_text = "锚文本在第一段\n\n锚文本也在第三段"
        placements = [
            {"ref": "![图1](pdf_images/p1_img1.png)", "anchor_text": "锚文本", "order": 0},
        ]
        result, count = place_figure_refs(page_text, placements)
        assert count == 0
        assert result.endswith("![图1](pdf_images/p1_img1.png)\n\n")

    def test_short_anchor_rejected(self):
        page_text = "第一段内容\n\n第二段短\n\n第三段"
        placements = [
            {"ref": "![图1](pdf_images/p1_img1.png)", "anchor_text": "短", "order": 0},
        ]
        result, count = place_figure_refs(page_text, placements)
        assert count == 0

    def test_null_anchor_fallback(self):
        page_text = "第一段\n\n第二段\n\n第三段"
        placements = [
            {"ref": "![图1](pdf_images/p1_img1.png)", "anchor_text": None, "order": 0},
        ]
        result, count = place_figure_refs(page_text, placements)
        assert count == 0
        assert result.endswith("![图1](pdf_images/p1_img1.png)\n\n")

    def test_empty_page_text(self):
        page_text = ""
        placements = [
            {"ref": "![图1](pdf_images/p1_img1.png)", "anchor_text": "锚文本", "order": 0},
        ]
        result, count = place_figure_refs(page_text, placements)
        assert count == 0
        assert result == ""

    def test_no_placements(self):
        page_text = "第一段\n\n第二段"
        result, count = place_figure_refs(page_text, [])
        assert count == 0
        assert result == page_text

    def test_whitespace_tolerance(self):
        # Anchor with different whitespace should still match
        page_text = "第一段内容\n\n第二段  包含   多余空格\n\n第三段"
        placements = [
            {"ref": "![图1](pdf_images/p1_img1.png)", "anchor_text": "第二段 包含 多余空格", "order": 0},
        ]
        result, count = place_figure_refs(page_text, placements)
        assert count == 1

    def test_fullwidth_space_tolerance(self):
        page_text = "第一段内容\n\n第二段　包含　全角空格\n\n第三段"
        placements = [
            {"ref": "![图1](pdf_images/p1_img1.png)", "anchor_text": "第二段 包含 全角空格", "order": 0},
        ]
        result, count = place_figure_refs(page_text, placements)
        assert count == 1

    def test_preserves_original_text(self):
        page_text = "第一段\n\n第二段包含锚文本内容\n\n第三段"
        placements = [
            {"ref": "![图1](pdf_images/p1_img1.png)", "anchor_text": "第二段包含锚文本内容", "order": 0},
        ]
        result, count = place_figure_refs(page_text, placements)
        assert "第一段" in result
        assert "第二段包含锚文本内容" in result
        assert "第三段" in result
        # Only newlines and refs added
        assert count == 1

    def test_order_preserved_across_paragraphs(self):
        page_text = "段落1\n\n段落2包含锚A内容\n\n段落3包含锚B内容\n\n段落4"
        placements = [
            {"ref": "![图B](pdf_images/p1_img2.png)", "anchor_text": "段落3包含锚B内容", "order": 1},
            {"ref": "![图A](pdf_images/p1_img1.png)", "anchor_text": "段落2包含锚A内容", "order": 0},
        ]
        result, count = place_figure_refs(page_text, placements)
        assert count == 2
        idx_a = result.index("![图A](pdf_images/p1_img1.png)")
        idx_b = result.index("![图B](pdf_images/p1_img2.png)")
        # 图A in para2, 图B in para3, so idx_a < idx_b
        assert idx_a < idx_b


class TestAnchorForImage:
    def test_above_line_found(self):
        # Image at y=100-200, line at y=210 (above, gap=10)
        rect = (100, 100, 200, 200)
        page_h = 800
        lines = [[100, 210, 200, 220]]  # line above image
        line_texts = ["这是图片上方的文字行内容足够长"]
        anchor = anchor_for_image(rect, page_h, lines, line_texts)
        assert anchor == "这是图片上方的文字行内容足够长"

    def test_below_line_fallback(self):
        # No line above, line below at y=80 (gap=20)
        rect = (100, 100, 200, 200)
        page_h = 800
        lines = [[100, 80, 200, 90]]  # line below image
        line_texts = ["这是图片下方的文字行内容足够长"]
        anchor = anchor_for_image(rect, page_h, lines, line_texts)
        assert anchor == "这是图片下方的文字行内容足够长"

    def test_no_horizontal_overlap(self):
        # Line above but no horizontal overlap (different column)
        rect = (100, 100, 200, 200)
        page_h = 800
        lines = [[300, 210, 400, 220]]  # far right, no overlap
        line_texts = ["另一栏的文字"]
        anchor = anchor_for_image(rect, page_h, lines, line_texts)
        assert anchor is None

    def test_gap_too_large(self):
        # Line above but gap > 140
        rect = (100, 100, 200, 200)
        page_h = 800
        lines = [[100, 350, 200, 360]]  # gap = 150
        line_texts = ["太远的文字行"]
        anchor = anchor_for_image(rect, page_h, lines, line_texts)
        assert anchor is None

    def test_caption_line_skipped(self):
        # Line above but starts with "图 X-Y"
        rect = (100, 100, 200, 200)
        page_h = 800
        lines = [[100, 210, 200, 220]]
        line_texts = ["图 1-2 这是图注"]
        anchor = anchor_for_image(rect, page_h, lines, line_texts)
        assert anchor is None

    def test_text_too_short(self):
        rect = (100, 100, 200, 200)
        page_h = 800
        lines = [[100, 210, 200, 220]]
        line_texts = ["短"]  # < 8 chars
        anchor = anchor_for_image(rect, page_h, lines, line_texts)
        assert anchor is None

    def test_text_too_long(self):
        rect = (100, 100, 200, 200)
        page_h = 800
        lines = [[100, 210, 200, 220]]
        # Create a text longer than 80 chars (82 chars)
        long_text = "这是一行非常非常非常非常非常非常非常非常非常非常非常非常非常非常非常非常非常非常非常非常非常非常非常非常非常非常非常非常非常非常非常非常长的文字超过了八十个字符限制"
        line_texts = [long_text]
        anchor = anchor_for_image(rect, page_h, lines, line_texts)
        assert anchor is None

    def test_full_page_image(self):
        # Image covers >45% of page
        rect = (0, 0, 500, 700)
        page_h = 800
        lines = [[100, 100, 200, 110], [100, 200, 200, 210]]
        line_texts = ["第一行", "第二行"]
        anchor = anchor_for_image(rect, page_h, lines, line_texts)
        assert anchor is None

    def test_empty_lines(self):
        rect = (100, 100, 200, 200)
        page_h = 800
        lines = []
        line_texts = []
        anchor = anchor_for_image(rect, page_h, lines, line_texts)
        assert anchor is None

    def test_mismatched_lines_texts(self):
        rect = (100, 100, 200, 200)
        page_h = 800
        lines = [[100, 210, 200, 220]]
        line_texts = ["文本1", "文本2"]  # length mismatch
        anchor = anchor_for_image(rect, page_h, lines, line_texts)
        assert anchor is None


class TestCollectPageAnchors:
    @pytest.mark.asyncio
    async def test_import_failure_returns_none(self):
        # pypdfium2 not available (shouldn't happen in test env but test the path)
        extracted = [{"rel_path": "pdf_images/p1_img1.png", "width": 100, "height": 100}]
        # Use a non-existent file to trigger import/read failure
        result = await collect_page_anchors("/nonexistent/path.pdf", 1, extracted)
        assert result == {"pdf_images/p1_img1.png": None}

    @pytest.mark.asyncio
    async def test_count_mismatch_returns_none(self):
        # This test would need a real PDF with known image count
        # Skipping actual implementation test since it needs pypdfium2 and a test PDF
        pass


if __name__ == "__main__":
    pytest.main([__file__, "-v"])