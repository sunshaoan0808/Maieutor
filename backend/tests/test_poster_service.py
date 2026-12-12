"""知识海报排版服务的硬约束：尺寸、可读性、降级与字体缺失报错。"""

from __future__ import annotations

import io
import re

import pytest
from PIL import Image

from app.services import poster_service as ps

OUTLINE = {
    "material_title": "SMT 表面贴装技术",
    "title": "第一章 印刷工艺",
    "points": [
        "刮刀角度决定锡膏的填充与脱模质量",
        "锡膏黏度控制下锡量与印刷一致性",
        "回流曲线直接影响焊点成型与可靠性",
        "钢网开口尺寸影响锡膏厚度与良率",
    ],
    "terms": [
        {"term": "刮刀", "desc": "推动锡膏在钢网上滚动的金属刀片"},
        {"term": "回流", "desc": "加热使锡膏熔化并润湿焊盘的工序"},
    ],
}


def test_render_poster_is_exactly_1080x1440_png_rgb():
    data = ps.render_poster(OUTLINE, footer="《SMT 表面贴装技术》 · 第一章 印刷工艺")
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    with Image.open(io.BytesIO(data)) as image:
        assert image.size == (1080, 1440)
        assert image.mode == "RGB"


def test_render_poster_has_real_ink():
    data = ps.render_poster(OUTLINE, footer="页脚")
    with Image.open(io.BytesIO(data)) as image:
        gray = image.convert("L")
        histogram = gray.histogram()
        total = image.size[0] * image.size[1]
        dark = sum(histogram[:180])
        assert dark / total > 0.02


def test_chinese_label_renders_visible_pixels():
    data = ps.render_poster(OUTLINE, footer="页脚")
    with Image.open(io.BytesIO(data)) as image:
        # 顶部「知识海报」标签区，避开资料标题
        label = image.crop((60, 60, 430, 120)).convert("L")
        histogram = label.histogram()
        non_white = sum(histogram[:200])
        assert non_white > 0


def test_fallback_outline_splits_sentences_and_caps_length():
    text = (
        "印刷工艺需要控制刮刀角度和压力。"
        "锡膏黏度决定下锡量以及印刷的一致性。"
        "回流曲线影响焊点成型和长期可靠性。"
        "钢网开口尺寸会改变锡膏厚度与良率。"
        "贴片精度最终决定整块板的直通率。"
    )
    outline = ps.fallback_outline("第一章 印刷工艺", text)
    assert 3 <= len(outline["points"]) <= 5
    assert all(len(point) <= 28 for point in outline["points"])
    assert outline["terms"] == []
    assert outline["title"] == "第一章 印刷工艺"


def test_fallback_outline_survives_short_text_without_raising():
    outline = ps.fallback_outline("短章", "只有一句话。")
    assert 3 <= len(outline["points"]) <= 5
    assert all(len(point) <= 28 for point in outline["points"])


def test_render_poster_raises_runtime_error_when_font_missing(monkeypatch, tmp_path):
    missing = tmp_path / "NotoSansSC-missing.ttf"
    monkeypatch.setattr(ps, "FONT_PATH", missing)
    with pytest.raises(RuntimeError) as caught:
        ps.render_poster(OUTLINE, footer="页脚")
    assert str(missing) in str(caught.value)


def test_poster_path_points_into_data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(ps, "get_data_dir", lambda: tmp_path)
    path = ps.poster_path(7, 3)
    assert path == tmp_path / "posters" / "7_3.png"
    assert path.parent.is_dir()
    assert re.search(r"7_3\.png$", str(path))
