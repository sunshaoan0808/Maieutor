"""扫描页预处理：纯 numpy + PIL，确定性像素变换，无 LLM、无 torch。

目标缺陷（来自真实反馈）：灰底、JPEG 压缩噪点、笔画边缘发虚。

处理顺序：
0. 自动裁边（detect_content_bbox）：先去掉正文四周的扫描留白；
1. 背景估计（分块 BOX 降采样 + 模糊 + 双线性放大）——对文字免疫，跟得住渐变和污渍；
2. 背景除法归一：``a / bg * 245``，把灰底压到接近纸白；
3. 分位拉伸（0.8% ~ 99%），拉回墨色对比；
4. 3x3 中值去 JPEG 蚊式噪点；
5. 轻 unsharp（radius 1.2 / 45%）锐化笔画边缘。

不做硬二值化：糊字的细笔画一旦二值化就断笔、粘连，宁可留灰也不造假。
干净页（最亮区域已经够白）直接原样返回，避免把好页笔画洗细。
"""
from __future__ import annotations

import numpy as np
from PIL import Image, ImageFilter

PAPER_LEVEL = 245.0
# 最亮区域（背景模糊图的 90 分位）低于这个亮度说明连纸面都发灰
_CLEAN_BG_P90 = 235.0
# 灰度渐变/污渍判据：背景起伏大且整体不够白
_DIRTY_SPREAD = 70.0
_DIRTY_BG_P90 = 248.0
_MIN_CONTRAST_RANGE = 30.0


def _to_gray(im: Image.Image) -> np.ndarray:
    return np.asarray(im.convert("L"), dtype=np.float32)


def _block_high_percentile(a: np.ndarray, block: int = 32, q: float = 85.0) -> np.ndarray:
    """按 block 分块取高分位亮度。

    为什么不用块均值：正文笔画会漫进块里，把纸面亮度拉低，除法之后就洗不白
    （实测灰底页背景只能洗到 241）。取块内 85 分位≈「这块没有字的那些像素」。
    """
    h, w = a.shape
    pad_h = (-h) % block
    pad_w = (-w) % block
    if pad_h or pad_w:
        a = np.pad(a, ((0, pad_h), (0, pad_w)), mode="edge")
    bh, bw = a.shape[0] // block, a.shape[1] // block
    tiles = a.reshape(bh, block, bw, block).transpose(0, 2, 1, 3).reshape(bh, bw, block * block)
    return np.percentile(tiles, q, axis=2)


def _background_map(a: np.ndarray, block: int = 32) -> np.ndarray:
    """得到「不含文字」的纸面亮度场：分块高分位 + 轻微平滑 + 放大回原尺寸。"""
    small = _block_high_percentile(a, block=block)
    small_img = Image.fromarray(np.clip(small, 0, 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(2))
    bg = Image.fromarray(np.asarray(small_img, dtype=np.uint8)).resize(
        (a.shape[1], a.shape[0]), Image.Resampling.BILINEAR
    )
    return np.maximum(np.asarray(bg, dtype=np.float32), 40.0)


def background_stats(im: Image.Image) -> dict:
    """页面「纸面」统计量。整页均值会被插图/照片拖黑，所以只看背景模糊场。"""
    a = _to_gray(im)
    h, w = a.shape
    b = a[int(0.03 * h):int(0.97 * h), int(0.03 * w):int(0.97 * w)]
    if b.size == 0:
        b = a
    g = np.asarray(
        Image.fromarray(b.astype(np.uint8)).filter(ImageFilter.GaussianBlur(24)),
        dtype=np.float32,
    )
    p10, p50, p90 = (float(np.percentile(g, q)) for q in (10, 50, 90))
    return {"bg_p10": p10, "bg_p50": p50, "bg_p90": p90,
            "spread": p90 - p10, "median": float(np.percentile(b, 50)),
            "ink_pct": float((b < 110).mean() * 100)}


def needs_cleanup(im: Image.Image) -> bool:
    s = background_stats(im)
    if s["bg_p90"] < _CLEAN_BG_P90:
        return True
    return s["spread"] > _DIRTY_SPREAD and s["bg_p90"] < _DIRTY_BG_P90


def detect_content_bbox(
    im: Image.Image,
    *,
    block: int = 32,
    ink: int = 190,
    min_ink_ratio: float = 0.02,
    margin: int = 8,
) -> tuple[int, int, int, int] | None:
    """估计「有内容」的外接矩形，用于扫描页自动裁边。

    判据：分块统计「深色像素（灰度 < ink）占比」，占比 ≥ min_ink_ratio 的块才算
    内容块。不用高分位判据：稀疏细字在块内覆盖率往往不到 15%，85 分位仍是纸白，
    整页会被误判成空白、永远不裁（真机模拟页实测 bbox=None）。2% 的下限又能
    滤掉孤立噪点，不会把一两个墨点当正文。

    返回 ``(left, top, right, bottom)``（right/bottom 为排他边界，已外扩 margin
    并 clamp 到图像范围）；没有任何内容块时返回 ``None``。
    """
    a = _to_gray(im)
    h, w = a.shape
    pad_h = (-h) % block
    pad_w = (-w) % block
    if pad_h or pad_w:
        a = np.pad(a, ((0, pad_h), (0, pad_w)), mode="edge")
    bh, bw = a.shape[0] // block, a.shape[1] // block
    tiles = a.reshape(bh, block, bw, block).transpose(0, 2, 1, 3).reshape(
        bh, bw, block * block
    )
    ink_ratio = (tiles < ink).mean(axis=2)
    content = ink_ratio >= min_ink_ratio
    if not content.any():
        return None

    rows = np.where(content.any(axis=1))[0]
    cols = np.where(content.any(axis=0))[0]
    # 块坐标换回像素：起点直接乘 block，终点用「最后一块 + 1」得到排他边界。
    # 块级量化误差最多一个 block，四周再外扩 margin，最后 clamp 回原图。
    left = max(0, int(cols[0]) * block - margin)
    top = max(0, int(rows[0]) * block - margin)
    right = min(w, (int(cols[-1]) + 1) * block + margin)
    bottom = min(h, (int(rows[-1]) + 1) * block + margin)
    if right <= left or bottom <= top:
        return None
    return left, top, right, bottom


def enhance_scan_page(
    im: Image.Image,
    *,
    denoise: bool = True,
    sharpen: float = 0.45,
    force: bool = False,
    crop: bool = True,
) -> tuple[Image.Image, bool]:
    """返回 ``(处理后的图, 是否真的处理过)``；干净且无需裁边的页原样返回。

    ``bool`` = 裁过边或洗过底。输出统一为 RGB，便于直接走 JPEG 编码。
    """
    # 先裁边：裁边与「脏不脏」无关，干净页也常带大片扫描留白；裁完仍按原流程
    # 判断是否要洗底，避免把好页笔画洗细。
    src = im
    cropped = False
    if crop:
        bbox = detect_content_bbox(im)
        if bbox is not None:
            left, top, right, bottom = bbox
            cw, ch = right - left, bottom - top
            w0, h0 = im.size
            # 裁后太小就别裁（可能只是页眉页码），至少保留 200px 见方
            if cw >= 200 and ch >= 200:
                saved_w = (w0 - cw) / w0
                saved_h = (h0 - ch) / h0
                # 宽高都几乎铺满整页，说明本来就没边可裁，避免只裁掉 1–2px
                covers_page = cw >= 0.99 * w0 and ch >= 0.99 * h0
                # 任一方向省出 2% 才动手，否则重新编码不划算
                if not covers_page and (saved_w >= 0.02 or saved_h >= 0.02):
                    src = im.crop(bbox)
                    cropped = True

    if not force and not needs_cleanup(src):
        if cropped:
            return src.convert("RGB"), True
        return im, False

    a = _to_gray(src)
    normalized = np.clip(a / _background_map(a) * PAPER_LEVEL, 0, 255)
    lo = float(np.percentile(normalized, 0.8))
    # 白点锚在背景除法给出的纸白上：若取 99 分位当白点，纸白常落在 254 以下，
    # 一拉伸灰底就回不到 250+（实测只到 237）。纸面已被归一化到 PAPER_LEVEL，
    # 所以白点就该是 PAPER_LEVEL，而不是页面自身的分位。
    hi = float(PAPER_LEVEL)
    if hi - lo < _MIN_CONTRAST_RANGE:
        # 空白页/极低对比页：只在背景除法后的基准上收一下，不要把噪声拉爆
        lo, hi = 0.0, PAPER_LEVEL
    stretched = np.clip((normalized - lo) * (255.0 / max(hi - lo, 1e-6)), 0, 255)

    out = Image.fromarray(stretched.astype(np.uint8))
    if denoise:
        out = out.filter(ImageFilter.MedianFilter(3))
    if sharpen:
        out = out.filter(ImageFilter.UnsharpMask(radius=1.2, percent=int(sharpen * 100), threshold=2))
    return out.convert("RGB"), True
