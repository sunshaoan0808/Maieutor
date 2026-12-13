"""配图资产确定性清洗：NLM 去振铃 + 软 levels。

不依赖任何模型（无 torch / 无 opencv），只用 numpy + scipy + PIL，
既能跑在镜像里，也能整批离线跑。行为约束：

* 只处理“灰底 + 白纸 + 细笔画”的线稿/文字配图；彩色图与深色照片一律原样返回。
* NLM 是边缘保持滤波：去掉紧贴笔画的 JPEG/JPEG2000 灰边与振铃，
  笔画中心几乎不动（实测平均偏移 0.01px），不会产生伪笔画。
* 软 levels 只做分段拉伸，绝不硬二值化（避免断笔/粘连）。
* 处理前后做质量护栏：白场变差、墨迹量突变、锐度掉太多就整张放弃。
"""

from __future__ import annotations

import numpy as np
from PIL import Image
from scipy import ndimage

# 灰度图里“接近纯白”的像素比例超过该阈值即视为文字/线稿类配图。
TEXT_WHITE_FRACTION = 0.30
COLOR_SATURATION = 25
COLOR_FRACTION = 0.002
NLM_H = 12.0
NLM_SEARCH = 3
NLM_PATCH = 2
UPSCALE = 2
LEVEL_LO = 30.0
LEVEL_HI = 215.0
LEVEL_GAMMA = 0.85
MAX_PIXELS = 4_000_000
# 目标长边：手机 390 CSS px @DPR3 ≈ 1170 物理像素，1200 足够且不至于把文件撑大。
MAX_OUTPUT_EDGE = 1200
MIN_EDGE = 24
COLOR_MIN_MEDIAN = 150.0
# 彩色像素(通道极差>25)占比过高 = 真彩色照片/实物图，抬白场会洗掉颜色层次，跳过
COLOR_MAX_CHROMA = 0.25
# 笔画周围一圈灰边的比例低于该值说明本来就干净，不必处理。
HALO_MIN = 0.10
INK_MIN = 0.002


def soft_levels(gray: np.ndarray, lo: float = LEVEL_LO, hi: float = LEVEL_HI,
                gamma: float = LEVEL_GAMMA) -> np.ndarray:
    """分段线性拉伸 + gamma，只压暗部、抬白场，不做阈值分割。"""
    a = np.asarray(gray, dtype=np.float32)
    a = np.clip((a - lo) / max(hi - lo, 1e-6), 0.0, 1.0)
    return (a ** gamma * 255.0).round().astype(np.uint8)


def flatten_on_white(image: Image.Image) -> Image.Image:
    """透明底先合成到白，否则 PNG 的透明区会被当成纯黑墨水。"""
    if image.mode in ("RGBA", "LA", "PA") or (
            image.mode == "P" and "transparency" in image.info):
        rgba = image.convert("RGBA")
        canvas = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        return Image.alpha_composite(canvas, rgba).convert("RGB")
    return image.convert("RGB")


def classify_figure(image: Image.Image) -> str:
    """``text``（灰底线稿/文字）、``color``（彩色图，保色优先不动）、``photo``。"""
    flat = flatten_on_white(image)
    rgb = np.asarray(flat, dtype=np.int16)
    saturation = rgb.max(axis=2) - rgb.min(axis=2)
    if float((saturation >= COLOR_SATURATION).mean()) >= COLOR_FRACTION:
        return "color"
    gray = np.asarray(flat.convert("L"))
    white = float((gray >= 240).mean())
    return "text" if white >= TEXT_WHITE_FRACTION else "photo"


def halo_ratio(gray: np.ndarray) -> float:
    """笔画外扩 2px 的环里，中间灰（150~245）占比，用来衡量“字周围脏”。"""
    ink = gray < 128
    if not ink.any():
        return 0.0
    ring = ndimage.binary_dilation(ink, np.ones((5, 5), bool)) & ~ink
    vals = gray[ring]
    if vals.size == 0:
        return 0.0
    return float(((vals > 150) & (vals < 245)).mean())


def far_dirty(gray: np.ndarray) -> float:
    """远离笔画的纸面里，有多少像素还没白（<248）。这是“看起来脏”的直接量。"""
    ink = gray < 128
    far = ~ndimage.binary_dilation(ink, np.ones((9, 9), bool))
    if far.sum() == 0:
        return 0.0
    return float((gray[far] < 248).mean())


def _metrics(gray: np.ndarray) -> dict:
    lap = ndimage.laplace(gray.astype(np.float32))
    return {
        "white": float((gray >= 240).mean()),
        "ink": float((gray < 128).mean()),
        "sharp": float(lap.var()),
        "dirty": far_dirty(gray),
    }


def nlm_denoise(gray: np.ndarray, h: float = NLM_H, patch: int = NLM_PATCH,
                search: int = NLM_SEARCH) -> np.ndarray:
    """非局部均值去噪（搜索窗 (2*search+1)^2，patch 块距离用盒滤波求）。"""
    a = np.asarray(gray, dtype=np.float32)
    height, width = a.shape
    pad = patch + search
    padded = np.pad(a, pad, mode="edge")
    k = float((2 * patch + 1) ** 2)
    acc = np.zeros((height, width), dtype=np.float32)
    wsum = np.zeros((height, width), dtype=np.float32)
    for dy in range(-search, search + 1):
        for dx in range(-search, search + 1):
            if dy == 0 and dx == 0:
                continue
            shifted = padded[pad + dy: pad + dy + height, pad + dx: pad + dx + width]
            diff = (a - shifted) ** 2
            d2 = ndimage.uniform_filter(diff, size=2 * patch + 1, mode="nearest") * k
            w = np.exp(-d2 / (h * h * k))
            acc += w * shifted
            wsum += w
    out = (acc + a) / (wsum + 1.0)
    return np.clip(out, 0.0, 255.0).round().astype(np.uint8)


def enhance_color_figure(image: Image.Image) -> tuple[Image.Image, dict]:
    """彩色图只抬白场、不碰色相（按亮度比例缩放 RGB），不做去噪/超分。"""
    meta: dict = {"kind": "color", "applied": False, "upscale": 1}
    if image.width * image.height > MAX_PIXELS:
        meta["reason"] = "too_large"
        return image, meta
    try:
        arr = np.asarray(flatten_on_white(image), dtype=np.float32)
        lum = arr[..., 0] * 0.299 + arr[..., 1] * 0.587 + arr[..., 2] * 0.114
        median = float(np.median(lum))
        meta["median"] = round(median, 1)
        if median < COLOR_MIN_MEDIAN:  # 深色图/夜景/暗底截图：抬白场等于洗掉内容
            meta["reason"] = "too_dark"
            return image, meta
        chroma = float(((arr.max(axis=2) - arr.min(axis=2)) > 25).mean())
        meta["chroma"] = round(chroma, 3)
        if chroma > COLOR_MAX_CHROMA:  # 真彩色照片/实物图：保真优先，不动
            meta["reason"] = "too_colorful"
            return image, meta
        target = soft_levels(np.clip(lum, 0, 255).round().astype(np.uint8)).astype(np.float32)
        raw = np.clip(target / np.maximum(lum, 12.0), 0.85, 1.6)
        weight = np.clip((lum - 90.0) / 50.0, 0.0, 1.0)  # 暗部(<90)一律不动，140 以上全量
        scale = (1.0 + (raw - 1.0) * weight)[..., None]
        out = np.clip(arr * scale, 0, 255).round().astype(np.uint8)
        before_w = float((lum >= 240).mean())
        after_w = float((out.mean(axis=2) >= 240).mean())
        meta.update({"white_before": round(before_w, 3), "white_after": round(after_w, 3)})
        if after_w < before_w + 0.005:
            meta["reason"] = "no_gain"
            return image, meta
        meta["applied"] = True
        return Image.fromarray(out, mode="RGB"), meta
    except Exception as exc:
        meta["reason"] = f"error:{exc}"
        return image, meta


def enhance_figure(image: Image.Image) -> tuple[Image.Image, dict]:
    """清洗一张配图；不需要处理时返回**同一个对象**。"""
    meta: dict = {"kind": None, "applied": False, "upscale": 1}
    if image.width < MIN_EDGE or image.height < MIN_EDGE:
        meta["reason"] = "too_small"
        return image, meta
    if image.width * image.height > MAX_PIXELS:
        meta["reason"] = "too_large"
        return image, meta

    kind = classify_figure(image)
    meta["kind"] = kind
    if kind != "text":
        meta["reason"] = kind
        return image, meta

    try:
        gray = np.asarray(flatten_on_white(image).convert("L"))
        height, width = gray.shape
        before = _metrics(gray)
        if before["ink"] < INK_MIN:
            meta["reason"] = "blank"
            return image, meta
        halo = halo_ratio(gray)
        meta["halo"] = round(halo, 3)
        if halo < HALO_MIN:
            meta["reason"] = "clean_enough"
            return image, meta

        resample = getattr(Image, "LANCZOS", None) or Image.Resampling.LANCZOS
        # 只有小图才放大：大图再插值只会引入新的灰阶（观感反而更脏）。
        long_edge = max(width, height)
        factor = min(float(UPSCALE), MAX_OUTPUT_EDGE / long_edge) if long_edge < 800 else 1.0
        factor = max(1.0, round(factor, 2))
        up = gray if factor == 1.0 else np.asarray(Image.fromarray(gray).resize(
            (int(width * factor), int(height * factor)), resample))
        # 线条越密，去噪强度越要收着，否则墨迹会被摊粗
        h_eff = NLM_H * float(np.clip(1.0 - 1.4 * before["ink"], 0.55, 1.0))
        cleaned = soft_levels(nlm_denoise(up, h=h_eff))
        small = np.asarray(Image.fromarray(cleaned).resize((width, height), resample))

        after = _metrics(small)
        meta.update({"h": round(h_eff, 1), "white_before": round(before["white"], 3),
                     "white_after": round(after["white"], 3),
                     "dirty_before": round(before["dirty"], 4),
                     "dirty_after": round(after["dirty"], 4),
                     "ink_ratio": round(after["ink"] / max(before["ink"], 1e-6), 3)})
        regression = (
            after["dirty"] > before["dirty"] + 0.002   # 纸面比原来更脏，宁可不换
            or after["white"] < before["white"] - 0.005
            or not 0.7 <= after["ink"] / max(before["ink"], 1e-6) <= 1.3
            or after["sharp"] < before["sharp"] * 0.65
        )
        if regression:
            meta["reason"] = "no_gain"
            return image, meta
        if np.array_equal(cleaned, up):
            meta["reason"] = "already_clean"
            return image, meta

        out = Image.fromarray(cleaned, mode="L")
        meta.update({
            "applied": True,
            "upscale": factor,
            "size_before": [width, height],
            "size_after": [out.width, out.height],
        })
        return out, meta
    except Exception as exc:  # 清洗失败绝不挡出图
        meta["reason"] = f"error:{exc}"
        return image, meta
