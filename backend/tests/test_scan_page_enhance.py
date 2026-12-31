"""扫描页清洗（纯 CV，无 LLM）的行为约束。

用户可见目标只有两条：
1. 灰底/渐变/污渍/JPEG 噪点要被洗白，墨色对比要拉回来；
2. 干净的页不能被洗 —— 否则好页笔画会被洗细。
"""
from __future__ import annotations

import io

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from app.config import settings
from app.services.scan_page_enhance import (
    background_stats,
    detect_content_bbox,
    enhance_scan_page,
    needs_cleanup,
)


def _text_page(size=(1240, 1754)) -> Image.Image:
    """白底 + 一批细笔画（模拟中文正文的笔画宽度）。"""
    img = Image.new("L", size, 255)
    draw = ImageDraw.Draw(img)
    for row in range(120, size[1] - 120, 46):
        for col in range(100, size[0] - 100, 34):
            draw.line([(col, row), (col + 24, row)], fill=20, width=2)
            draw.line([(col + 12, row - 11), (col + 12, row + 11)], fill=20, width=2)
    return img


def _dirty(img: Image.Image, *, quality: int = 22) -> Image.Image:
    """斜向灰底渐变 + 污渍 + 噪点 + 模糊 + 重压 JPEG。"""
    a = np.asarray(img, dtype=np.float32)
    h, w = a.shape
    yy, xx = np.mgrid[0:h, 0:w]
    bg = 228 - 50 * (xx / w) - 26 * (yy / h) + 10 * np.sin(xx / 140.0) * np.cos(yy / 190.0)
    bg -= 25 * np.exp(-(((xx - 0.25 * w) ** 2) / (2 * (0.11 * w) ** 2) + ((yy - 0.75 * h) ** 2) / (2 * (0.10 * h) ** 2)))
    dirty = np.clip(a * np.clip(bg / 255.0, 0.35, 1.0), 0, 255)
    gen = np.random.default_rng(11)
    dirty = np.clip(dirty + gen.normal(0, 7, dirty.shape), 0, 255).astype(np.uint8)
    buf = io.BytesIO()
    Image.fromarray(dirty).filter(ImageFilter.GaussianBlur(1.1)).save(buf, format="JPEG", quality=quality)
    buf.seek(0)
    return Image.open(buf).convert("RGB")


def _content_page(box=(100, 150, 500, 650), size=(600, 800)) -> Image.Image:
    """白 252 底 + 中间一块深色文字块（墨覆盖率 >85%，满足 85 分位判据）。"""
    img = Image.new("L", size, 252)
    draw = ImageDraw.Draw(img)
    left, top, right, bottom = box
    draw.rectangle([left, top, right - 1, bottom - 1], fill=25)
    return img


def test_dirty_page_background_is_whitened_and_contrast_restored():
    dirty = _dirty(_text_page())
    before = background_stats(dirty)
    cleaned, applied = enhance_scan_page(dirty)

    assert applied is True
    after = background_stats(cleaned)
    raw_before = np.asarray(dirty.convert("L"), dtype=np.uint8)
    raw_after = np.asarray(cleaned.convert("L"), dtype=np.uint8)
    assert before["bg_p90"] < 235, "构造的样张必须真的是灰底"
    assert np.percentile(raw_after, 90) > 245, f"纸白像素应洗到 245+，实际 {np.percentile(raw_after, 90):.1f}"
    assert np.percentile(raw_after, 50) > np.percentile(raw_before, 50) + 40, "整页中位亮度应明显抬升"
    assert after["bg_p90"] >= before["bg_p90"] + 8, "背景场也要跟着变白"
    # 笔画不能被洗没：墨点占比仍应在合理区间
    assert 1.0 < after["ink_pct"] < 45.0


def test_clean_page_is_returned_untouched():
    clean = _text_page()
    out, applied = enhance_scan_page(clean, crop=False)

    assert applied is False
    assert out is clean, "干净页必须原样返回，避免把好页笔画洗细"
    assert needs_cleanup(clean) is False


def test_blank_page_does_not_get_noise_amplified():
    blank = Image.new("RGB", (1240, 1754), (250, 250, 250))
    out, applied = enhance_scan_page(blank)

    stats = background_stats(out)
    assert applied is False
    assert stats["bg_p90"] >= 235


def test_enhance_flag_off_keeps_bytes_untouched(monkeypatch):
    from app.services import pdf_ocr_service

    dirty = _dirty(_text_page())
    buf = io.BytesIO()
    dirty.save(buf, format="JPEG", quality=85)
    raw = buf.getvalue()

    monkeypatch.setattr(settings, "PDF_OCR_ENHANCE", False)
    assert pdf_ocr_service._compress_jpeg_bytes(raw) == raw, "关掉开关就不该重新编码"

    monkeypatch.setattr(settings, "PDF_OCR_ENHANCE", True)
    assert pdf_ocr_service._compress_jpeg_bytes(raw) != raw, "开启后应重新编码（洗过底）"


def test_render_resolution_follows_settings(monkeypatch, tmp_path):
    """默认 300dpi/2400 长边；调 settings 必须真的生效。"""
    from app.services import pdf_ocr_service

    assert settings.PDF_OCR_DPI == 300
    assert settings.PDF_OCR_MAX_EDGE == 2400
    monkeypatch.setattr(settings, "PDF_OCR_MAX_EDGE", 900)
    assert pdf_ocr_service._ocr_render_max_edge() == 900
    monkeypatch.setattr(settings, "PDF_OCR_DPI", 200)
    assert pdf_ocr_service._ocr_render_dpi() == 200


def test_detect_content_bbox_is_within_block_scale_of_content():
    page = _content_page()
    bbox = detect_content_bbox(page, block=32, ink=190, margin=8)

    assert bbox is not None
    left, top, right, bottom = bbox
    tol = 32 + 8
    # 内容在 100..500 × 150..650，块级量化 + margin 误差不应超过一个块 + margin
    assert 100 - tol <= left <= 100 + tol
    assert 150 - tol <= top <= 150 + tol
    assert 500 - tol <= right <= 500 + tol
    assert 650 - tol <= bottom <= 650 + tol
    # 裁切结果必须落回页面内部
    assert 0 <= left < right <= 600
    assert 0 <= top < bottom <= 800


def test_detect_content_bbox_handles_thin_stroke_text_page():
    """真实正文是稀疏细笔画（单块覆盖率常 <15%），高分位判据会漏，必须按墨占比判。"""
    page = _text_page((800, 1100))
    bbox = detect_content_bbox(page)

    assert bbox is not None
    left, top, right, bottom = bbox
    # 正文画在 x≈100..702、y≈109..959，留白应被裁掉但正文不能丢
    assert left <= 110 and top <= 130
    assert right >= 690 and bottom >= 940
    assert right - left < 800 and bottom - top < 1100


def test_detect_content_bbox_ignores_sparse_specks():
    page = Image.new("L", (600, 800), 252)
    draw = ImageDraw.Draw(page)
    for i in range(12):
        draw.point((30 + i * 45, 40 + i * 60), fill=10)

    assert detect_content_bbox(page) is None


def test_crop_true_shrinks_content_page_and_reports_processed():
    page = _content_page()
    out, applied = enhance_scan_page(page, crop=True)

    assert applied is True
    assert out.size[0] < page.size[0] and out.size[1] < page.size[1]
    assert out.mode == "RGB"


def test_crop_false_keeps_original_size():
    page = _content_page()
    out, _ = enhance_scan_page(page, crop=False)

    assert out.size == page.size


def test_full_page_content_is_not_cropped():
    full = Image.new("L", (600, 800), 20)
    out, applied = enhance_scan_page(full, crop=True)

    assert out.size == full.size
    assert applied is True
    assert out.mode == "RGB"


def test_blank_white_page_is_not_cropped_and_not_processed():
    blank = Image.new("RGB", (600, 800), (252, 252, 252))
    out, applied = enhance_scan_page(blank, crop=True)

    assert applied is False
    assert out is blank
    assert out.size == blank.size
    assert detect_content_bbox(blank) is None
