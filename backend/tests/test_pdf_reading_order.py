"""Coordinate reading order: single column, dual column, spanning blocks, shuffling."""
from __future__ import annotations

import random

from app.utils.pdf_reading_order import TextRect, order_rects

PAGE_W = 600.0
PAGE_H = 800.0


def _r(text: str, x0: float, y0: float, x1: float, y1: float) -> TextRect:
    return TextRect(text, x0, y0, x1, y1)


def _left_column() -> list[TextRect]:
    return [
        _r("L1", 50, 700, 250, 720),
        _r("L2", 50, 670, 250, 690),
        _r("L3", 50, 640, 250, 660),
    ]


def _right_column() -> list[TextRect]:
    return [
        _r("R1", 350, 700, 550, 720),
        _r("R2", 350, 670, 550, 690),
        _r("R3", 350, 640, 550, 660),
    ]


def test_single_column_sorts_by_y_then_x():
    rects = [
        _r("B", 100, 680, 200, 700),
        _r("A2", 230, 720, 330, 740),
        _r("A1", 100, 720, 200, 740),
    ]
    assert order_rects(rects, PAGE_W, PAGE_H) == "A1 A2\nB"


def test_double_spaced_manuscript_keeps_lines_without_blank_lines():
    # A double-spaced manuscript has a glyph gap larger than 1.5x glyph height
    # on every line.  Those are visual line breaks, not paragraph boundaries.
    rects = [
        _r("line one", 100, 700, 300, 710),
        _r("line two", 100, 674, 300, 684),
        _r("line three", 100, 648, 300, 658),
        _r("line four", 100, 622, 300, 632),
    ]
    assert order_rects(rects, PAGE_W, PAGE_H) == (
        "line one\nline two\nline three\nline four"
    )


def test_larger_than_pitch_gap_still_emits_blank_line():
    rects = [
        _r("first paragraph line one", 100, 700, 300, 710),
        _r("first paragraph line two", 100, 674, 300, 684),
        _r("first paragraph line three", 100, 648, 300, 658),
        _r("next paragraph", 100, 596, 300, 606),
    ]
    assert order_rects(rects, PAGE_W, PAGE_H) == (
        "first paragraph line one\nfirst paragraph line two\n"
        "first paragraph line three\n\nnext paragraph"
    )


def test_dual_column_emits_left_column_then_right_column():
    rects = _right_column() + _left_column()
    assert order_rects(rects, PAGE_W, PAGE_H) == "L1\nL2\nL3\nR1\nR2\nR3"


def test_spanning_title_is_its_own_block_between_bands():
    # A full-width title between two dual-column bands: top band, title, bottom band.
    rects = []
    for index, y in enumerate((740, 715, 690), start=1):
        rects.append(_r(f"TL{index}", 50, y, 250, y + 20))
        rects.append(_r(f"TR{index}", 350, y, 550, y + 20))
    rects.append(_r("FULL WIDTH TITLE", 50, 660, 550, 680))
    for index, y in enumerate((630, 605, 580), start=1):
        rects.append(_r(f"BL{index}", 50, y, 250, y + 20))
        rects.append(_r(f"BR{index}", 350, y, 550, y + 20))
    assert order_rects(rects, PAGE_W, PAGE_H) == (
        "TL1\nTL2\nTL3\nTR1\nTR2\nTR3\n"
        "FULL WIDTH TITLE\n"
        "BL1\nBL2\nBL3\nBR1\nBR2\nBR3"
    )



def test_full_width_row_split_into_fragments_stays_one_line():
    # Page 3 of a two-column journal: full-width abstract rows are split by the
    # PDF into a left fragment, a rect crossing the gutter, and a right fragment.
    rects = [
        _r("Full width ", 84, 705, 236, 714),
        _r("row spanning the gutter ", 237, 705, 482, 714),
        _r("stays whole", 483, 705, 528, 714),
        _r("L1", 62, 650, 290, 662),
        _r("R1", 316, 650, 550, 662),
        _r("L2", 62, 630, 290, 642),
        _r("R2", 316, 630, 550, 642),
    ]
    rendered = order_rects(rects, 612.0, 800.0)
    assert rendered.splitlines()[0] == "Full width row spanning the gutter stays whole"


def test_shuffled_input_still_sorts_reading_order():
    rects = [
        _r("second-line", 100, 680, 220, 700),
        _r("alpha", 100, 720, 180, 740),
        _r("beta", 200, 720, 280, 740),
        _r("third-line", 100, 650, 220, 670),
    ]
    random.Random(11).shuffle(rects)
    assert order_rects(rects, PAGE_W, PAGE_H) == (
        "alpha beta\nsecond-line\nthird-line"
    )



def test_cjk_no_extra_spaces():
    # Page 57 (index 56): latin/CJK boundaries must not gain padding spaces.
    page_57_line = [
        _r("2006 ", 121.6, 658.7, 141.9, 666.1),
        _r("年 ", 145.2, 657.7, 155.0, 667.7),
        _r("7 ", 158.2, 658.8, 162.7, 665.8),
        _r("月 ", 166.3, 657.9, 174.1, 667.4),
        _r("1 ", 180.2, 658.9, 183.2, 666.0),
        _r("日，", 189.4, 657.5, 200.8, 667.0),
        _r("RoHS", 208.1, 658.7, 232.9, 666.0),
        _r("（", 238.4, 657.7, 241.2, 667.6),
        _r("Restriction of Hazardous Substances", 244.3, 658.7, 400.1, 666.0),
        _r("）即关于限制在电", 403.4, 657.7, 483.7, 667.7),
    ]
    assert order_rects(page_57_line, PAGE_W, PAGE_H) == (
        "2006 年 7 月 1 日，RoHS（Restriction of Hazardous Substances）即关于限制在电"
    )

    # Page 23 (index 22): full-width parens and their contents stay unspaced.
    page_23_lines = [
        _r("1", 122.4, 337.2, 125.4, 344.3),
        _r("）有铅工艺", 129.4, 336.0, 178.3, 345.9),
        _r("（", 120.8, 321.5, 123.7, 331.4),
        _r("1", 127.7, 322.7, 130.7, 329.8),
        _r("）能够承受 ", 134.6, 321.5, 183.7, 331.5),
        _r("5 ", 187.2, 322.5, 191.5, 329.9),
        _r("次标准有铅再流焊接", 195.1, 321.3, 362.3, 331.6),
    ]
    rendered = order_rects(page_23_lines, PAGE_W, PAGE_H)
    assert "1）有铅工艺" in rendered
    assert "（1）能够承受 5 次标准有铅再流焊接" in rendered
    assert "（ 1 ）" not in rendered
    assert "， RoHS" not in rendered
    assert " ）" not in rendered


def test_vertical_sidebar_is_emitted_as_a_block_after_body():
    body = [
        _r("Body line one", 150, 500, 550, 520),
        _r("Body line two", 150, 470, 550, 490),
        _r("Body line three", 150, 440, 550, 460),
    ]
    sidebar = [
        _r("片式", 40, 520, 60, 530),
        _r("元件", 40, 505, 61, 515),
        _r("（", 34, 490, 37, 500),
        _r("Chip", 40, 489, 60, 499),
        _r("）", 63, 490, 66, 500),
        _r("类封装", 34, 475, 65, 485),
    ]
    rendered = order_rects(body + sidebar, 600.0, 800.0)
    assert "片式元件（Chip）类封装" in rendered
    assert "Body line one" in rendered
    assert rendered.endswith("片式元件（Chip）类封装")
    assert "片式Body" not in rendered
    assert "元件Body" not in rendered
