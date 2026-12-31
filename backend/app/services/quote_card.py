"""金句卡渲染：把一段高亮文字画成 1080×1440 的分享图。

对标 leeef 的「金句卡」。纯服务端 Pillow 渲染，返回 PNG 字节，前端直接
<img>/下载即可。字体优先 Noto Sans CJK，缺失时逐级回退，最终 DejaVu
（无中文字形，此时渲染结果会明显缺字，测试里会跳过而不是假装成功）。
"""
from __future__ import annotations

import io
import os
import re
from pathlib import Path
from typing import Optional

from PIL import Image, ImageDraw, ImageFont

CARD_WIDTH = 1080
CARD_HEIGHT = 1440

THEME_ACCENTS = {
    "amber": "#C8871F",
    "rose": "#B4586A",
    "sky": "#3D6FA8",
    "green": "#4C7C5A",
    "violet": "#7A5AA6",
}
DEFAULT_ACCENT = THEME_ACCENTS["amber"]
BACKGROUND = "#FBF6EC"
INK = "#221E19"
MUTED = "#7A6E60"
PAPER_LINE = "#E4D9C6"

FONT_CANDIDATES = (
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJKsc-Regular.otf",
    "/usr/local/share/fonts/NotoSansCJK-Regular.ttc",
    "/usr/local/share/fonts/NotoSansCJKsc-Regular.otf",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf",
    "/usr/share/fonts/truetype/fonts-japanese-gothic.ttf",
)

_CJK_PROBE = "国家"
_TOKEN_RE = re.compile(r"[A-Za-z0-9@#%&'’\-\.\+]+|\s+|.", re.UNICODE)


def resolve_font_path() -> Optional[str]:
    """显式配置 > 系统 CJK 字体 > None（调用方回退 DejaVu）。"""
    override = os.environ.get("QUOTE_CARD_FONT", "").strip()
    candidates = ([override] if override else []) + list(FONT_CANDIDATES)
    for path in candidates:
        if path and Path(path).is_file():
            return path
    return None


def _has_glyphs(font: ImageFont.FreeTypeFont) -> bool:
    """渲染两个汉字，若与私有区（必然缺字）一模一样，说明字体没有中文字形。"""
    def ink(ch: str) -> bytes:
        canvas = Image.new("L", (80, 80), 255)
        ImageDraw.Draw(canvas).text((4, 4), ch, font=font, fill=0)
        return canvas.tobytes()

    return ink(_CJK_PROBE) != ink("\ue000\ue000")


def _pick_collection_index(path: str, size: int) -> Optional[int]:
    """Noto CJK 是 ttc 集合，逐个 index 试，挑真正带简体字形的那个。"""
    try:
        probe = ImageFont.truetype(path, size, index=0)
    except OSError:
        return None
    if _has_glyphs(probe):
        return 0
    for index in range(1, 10):
        try:
            candidate = ImageFont.truetype(path, size, index=index)
        except OSError:
            break
        if _has_glyphs(candidate):
            return index
    return 0


def load_font(size: int, *, bold: bool = False) -> ImageFont.FreeTypeFont:
    base = resolve_font_path()
    if base:
        index = _pick_collection_index(base, size)
        try:
            font = ImageFont.truetype(base, size, index=index or 0)
            if bold:
                # CJK 集合里的 Bold 需要另找字重；这里用描边模拟，避免再找文件。
                font._maieutor_bold = True  # type: ignore[attr-defined]
            return font
        except OSError:
            pass
    fallback = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
    return ImageFont.truetype(fallback, size)


def font_supports_cjk() -> bool:
    return _has_glyphs(load_font(28))


def _measure(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont) -> float:
    box = draw.textbbox((0, 0), text or " ", font=font)
    return float(box[2] - box[0])


def wrap_text(
    draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, max_width: float
) -> list[str]:
    """按像素宽度折行：中文逐字断，西文按词断。"""
    lines: list[str] = []
    current = ""
    for token in _TOKEN_RE.findall(text or ""):
        if token == "\n":
            lines.append(current.rstrip())
            current = ""
            continue
        candidate = current + token
        if current.strip() and _measure(draw, candidate, font) > max_width:
            lines.append(current.rstrip())
            current = token.lstrip()
        else:
            current = candidate
    if current.strip():
        lines.append(current.rstrip())
    return lines or [""]


def _fit(
    draw: ImageDraw.ImageDraw,
    text: str,
    *,
    max_width: float,
    max_lines: int,
    sizes: tuple[int, ...] = (48, 44, 40, 36, 32, 28, 24),
) -> tuple[ImageFont.FreeTypeFont, list[str]]:
    last_font = load_font(sizes[-1])
    last_lines = wrap_text(draw, text, last_font, max_width)
    for size in sizes:
        font = load_font(size)
        lines = wrap_text(draw, text, font, max_width)
        if len(lines) <= max_lines:
            return font, lines
    # 最短号仍放不下：截断并加省略号，绝不溢出画布。
    trimmed = last_lines[:max_lines]
    if trimmed:
        trimmed[-1] = trimmed[-1].rstrip("，。；、,.; ") + "…"
    return last_font, trimmed


def render_quote_card(
    *,
    quote: str,
    source: str = "",
    theme: str = "amber",
    brand: str = "Maieutor 妙读",
    date_label: str = "",
) -> bytes:
    body = (quote or "").strip()
    if not body:
        raise ValueError("quote is empty")

    accent = THEME_ACCENTS.get((theme or "amber").lower(), DEFAULT_ACCENT)
    image = Image.new("RGB", (CARD_WIDTH, CARD_HEIGHT), BACKGROUND)
    draw = ImageDraw.Draw(image)

    pad = 96
    # 左侧竖条 + 顶部品牌行，构成一眼可辨的卡片骨架。
    draw.rectangle([40, 96, 52, CARD_HEIGHT - 96], fill=accent)
    draw.text((pad, 88), "金句 · QUOTE", font=load_font(26), fill=MUTED)

    quote_font, lines = _fit(
        draw,
        body,
        max_width=CARD_WIDTH - pad * 2,
        max_lines=12,
    )
    line_height = int(quote_font.size * 1.62)
    y = 210
    draw.text((pad - 6, y - 96), "“", font=load_font(120), fill=accent)
    for line in lines:
        draw.text((pad, y), line, font=quote_font, fill=INK)
        y += line_height

    # 出处与日期固定在底部，正文再长也压不到它们。
    bottom = CARD_HEIGHT - 150
    draw.line([(pad, bottom - 46), (CARD_WIDTH - pad, bottom - 46)], fill=PAPER_LINE, width=2)
    source_font = load_font(30)
    source_text = (source or "").strip() or "—"
    draw.text((pad, bottom), source_text[:60], font=source_font, fill=INK)

    meta_font = load_font(24)
    if date_label:
        draw.text((pad, bottom + 48), date_label, font=meta_font, fill=MUTED)
    brand_width = _measure(draw, brand, meta_font)
    draw.text(
        (CARD_WIDTH - pad - brand_width, bottom + 48),
        brand,
        font=meta_font,
        fill=accent,
    )

    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()
