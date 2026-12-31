"""配图资产清洗（NLM + 软 levels）的行为约束。"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from app.services.figure_enhance import (
    classify_figure,
    enhance_color_figure,
    flatten_on_white,
    enhance_figure,
    nlm_denoise,
    soft_levels,
)


def _text_figure(size=(160, 200)) -> Image.Image:
    """造一张白底 + 黑笔画 + 笔画周围灰边的“脏”文字配图。"""
    width, height = size
    arr = np.full((height, width), 252, dtype=np.uint8)
    for y in range(20, height - 20, 18):
        arr[y:y + 3, 20:width - 20] = 40
    for x in range(30, width - 30, 22):
        arr[20:height - 20, x:x + 3] = 40
    halo = (arr > 100) & (arr < 250)
    near_ink = np.zeros_like(halo)
    ink = arr < 100
    for dy in (-2, -1, 1, 2):
        for dx in (-2, -1, 1, 2):
            near_ink |= np.roll(np.roll(ink, dy, axis=0), dx, axis=1)
    arr[near_ink & ~ink] = 200
    return Image.fromarray(arr, mode="L")


def test_soft_levels_maps_dark_to_black_and_paper_to_white():
    gray = np.array([[0, 30, 120, 215, 255]], dtype=np.uint8)
    out = soft_levels(gray)
    assert out[0, 0] == 0 and out[0, -1] == 255
    assert out[0, 2] > 120  # 中间调被抬高，不是硬阈值
    assert out.dtype == np.uint8


def test_nlm_denoise_keeps_stroke_centres():
    arr = np.full((80, 80), 250, dtype=np.uint8)
    arr[30:34, 10:70] = 30
    noisy = arr.astype(np.int16)
    rng = np.random.default_rng(0)
    noisy = np.clip(noisy + rng.integers(-8, 9, noisy.shape), 0, 255).astype(np.uint8)
    out = nlm_denoise(noisy)
    assert out.shape == noisy.shape
    # 笔画中心仍然是墨迹，行均值仍远低于纸白
    assert out[31:33, 20:60].mean() < 90
    # 噪声被压平
    assert out[5:15, 5:15].std() <= noisy[5:15, 5:15].std() + 1


def test_color_photo_is_left_untouched():
    rgb = np.zeros((60, 60, 3), dtype=np.uint8)
    rgb[..., 0] = 180
    rgb[..., 1] = 90
    photo = Image.fromarray(rgb, mode="RGB")
    assert classify_figure(photo) == "color"
    out, meta = enhance_figure(photo)
    assert out is photo
    assert meta["applied"] is False and meta["reason"] == "color"


def test_text_figure_gets_cleaner_background_and_keeps_ink():
    src = _text_figure()
    before = np.asarray(src)
    out, meta = enhance_figure(src)
    assert meta["applied"] is True, meta
    assert out.width == src.width * 2 and out.height == src.height * 2
    after = np.asarray(out.convert("L"))
    # 灰边（原图里 200 的像素）应被抬到接近纸白
    halo = before == 200
    assert halo.mean() > 0.05
    small = np.asarray(out.convert("L").resize(src.size, Image.LANCZOS))
    assert small[halo].mean() > 235, small[halo].mean()
    ink_before = int((before < 128).sum()) * 4  # 2x 面积
    ink_after = int((after < 128).sum())
    assert ink_after == pytest.approx(ink_before, rel=0.35)


def test_transparent_png_is_flattened_on_white_not_treated_as_black():
    rgba = Image.new("RGBA", (200, 120), (0, 0, 0, 0))
    for x in range(40, 160):
        for y in range(50, 58):
            rgba.putpixel((x, y), (20, 20, 20, 255))
    assert classify_figure(rgba) == "text"
    flat = np.asarray(flatten_on_white(rgba).convert("L"))
    assert float(flat.mean()) > 200, flat.mean()  # 透明区合成到白，不是黑
    out, meta = enhance_figure(rgba)
    assert out is rgba and meta["applied"] is False  # 本来就干净，不乱动


def test_colored_figure_is_left_untouched():
    img = Image.new("RGB", (200, 200), (255, 255, 255))
    for x in range(20, 180):
        img.putpixel((x, 100), (200, 30, 30))
    out, meta = enhance_figure(img)
    assert out is img and meta["reason"] == "color"


def test_tiny_images_are_skipped():
    img = Image.new("L", (12, 12), 255)
    out, meta = enhance_figure(img)
    assert out is img and meta["reason"] == "too_small"


def _run_script(tmp_path: Path, *args: str) -> dict:
    import subprocess
    import sys

    proc = subprocess.run(
        [sys.executable, "scripts/enhance_figure_assets.py", *args],
        cwd=str(Path(__file__).resolve().parents[1]),
        capture_output=True, text=True, timeout=180,
    )
    assert proc.returncode == 0, proc.stderr
    line = [ln for ln in proc.stdout.strip().splitlines() if ln.startswith("{")]
    return json.loads(line[-1]) if line else {}


def test_batch_script_backs_up_and_is_idempotent(tmp_path):
    assets = tmp_path / "material_assets" / "7" / "pdf_images"
    assets.mkdir(parents=True)
    _text_figure().save(assets / "p3_img1.png")
    Image.new("RGB", (40, 40), (200, 40, 40)).save(assets / "p3_img2.png")

    dry = _run_script(tmp_path, "--root", str(tmp_path / "material_assets"), "--dry-run")
    assert dry["applied"] == 1 and dry["total"] == 2
    assert (assets / "p3_img1.png").read_bytes()  # 没被改
    assert not (tmp_path / "material_asset_backups").exists()

    first = _run_script(tmp_path, "--root", str(tmp_path / "material_assets"))
    assert first["applied"] == 1 and first["skipped_other"] == 1
    # 备份放在 material_assets 之外，配图接口按文件名兜底也不会命中它
    backup = tmp_path / "material_asset_backups" / "7" / "p3_img1.png"
    assert backup.exists()
    assert not (tmp_path / "material_assets" / "7" / "pdf_images_orig").exists()
    assert Image.open(assets / "p3_img1.png").size == (320, 400)

    second = _run_script(tmp_path, "--root", str(tmp_path / "material_assets"))
    assert second["applied"] == 0 and second["skipped_done"] == 1

    restored = _run_script(tmp_path, "--root", str(tmp_path / "material_assets"), "--restore")
    assert restored == {}  # restore 分支只打印中文提示
    assert Image.open(assets / "p3_img1.png").size == (160, 200)


def _color_figure() -> Image.Image:
    """造一张浅灰底 + 彩色块的图（模拟彩色标注截图 / 工艺示意图）。"""
    arr = np.full((140, 200, 3), 205, dtype=np.uint8)
    arr[:, :, 2] = 212
    arr[30:70, 30:90] = (200, 60, 60)
    arr[80:120, 100:170] = (60, 120, 200)
    arr[20:25, 10:190] = (30, 30, 30)
    return Image.fromarray(arr, mode="RGB")


def _hue(rgb):
    import colorsys
    r, g, b = [float(v) / 255 for v in rgb[:3]]
    return colorsys.rgb_to_hsv(r, g, b)[0]


def test_color_figure_whitens_background_without_hue_shift():
    src = _color_figure()
    out, meta = enhance_color_figure(src)
    assert meta["applied"] is True
    assert meta["kind"] == "color"
    assert meta["white_after"] > meta["white_before"]

    a = np.asarray(src)
    b = np.asarray(out)
    # 色块内部：色相基本不动（容许 6°），且仍是同一个色系
    for y, x in ((50, 60), (100, 135)):
        before, after = a[y, x], b[y, x]
        assert abs(_hue(after) - _hue(before)) < 6 / 360
        assert out.getpixel((x, y)) != tuple(int(v) for v in before)  # 确实动过
    # 笔画不许被抹成背景色
    assert int(b[22, 100].max()) < 170


def test_color_figure_background_already_white_is_left_alone():
    arr = np.full((60, 80, 3), 255, dtype=np.uint8)
    arr[10:20, 10:20] = (200, 60, 60)
    out, meta = enhance_color_figure(Image.fromarray(arr, mode="RGB"))
    assert meta["applied"] is False
    assert meta["reason"] == "no_gain"


def test_dark_color_image_is_never_washed_out():
    """深色底的彩图（夜景/暗底截图）抬白场等于毁图，必须拒绝。"""
    arr = np.full((80, 120, 3), 38, dtype=np.uint8)
    arr[40:46, 10:110] = (205, 205, 205)
    out, meta = enhance_color_figure(Image.fromarray(arr, mode="RGB"))
    assert meta["applied"] is False
    assert meta["reason"] == "too_dark"
