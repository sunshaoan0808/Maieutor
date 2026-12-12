"""每章知识海报：模型只提炼 JSON 要点，文字全部由 Pillow 服务端排版。

为什么不用图像模型：zen 池里没有图像模型；就算有，中文标题/要点也极易画错字。
所以这里把「提炼」和「绘制」彻底分开：
  - build_poster_outline(ai, title, text) -> 结构化要点（失败/超时自动降级）
  - render_poster(outline, footer=...)     -> 1080x1440 PNG（PIL 逐字排版）

字体用仓库内置的 Noto Sans SC（OFL-1.1，见 app/assets/fonts/OFL-NotoSansSC.txt），
系统没有中文字体也能渲染；禁止使用 PIL 默认字体（中文会变成方块）。
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import logging
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from app.services.deepread_pipeline import _parse_json
from app.utils.paths import get_data_dir

logger = logging.getLogger(__name__)

POSTER_SIZE = (1080, 1440)
WIDTH, HEIGHT = POSTER_SIZE
MARGIN = 72

FONT_PATH = Path(__file__).resolve().parents[1] / "assets" / "fonts" / "NotoSansSC.ttf"

MODEL_TIMEOUT_SECONDS = 45.0
MAX_MODEL_BODY_CHARS = 8000
MAX_POINT_CHARS = 28

_THEMES: dict[str, dict[str, tuple[int, int, int]]] = {
    "light": {
        "bg": (252, 251, 248),
        "ink": (30, 36, 44),
        "muted": (112, 118, 126),
        "accent": (15, 118, 110),
        "card": (238, 243, 240),
        "hair": (219, 224, 220),
    },
    "dark": {
        "bg": (24, 28, 32),
        "ink": (240, 242, 244),
        "muted": (158, 166, 174),
        "accent": (94, 234, 212),
        "card": (38, 44, 50),
        "hair": (62, 70, 78),
    },
}

POSTER_PROMPT = """请把下面这一章教材内容提炼成一张「知识海报」的结构化要点。

只输出一个 JSON 对象，不要任何解释、不要 Markdown 代码块。格式：
{{"title": "章节标题", "points": ["要点1", "要点2", "要点3"], "terms": [{{"term": "术语", "desc": "一句话解释"}}]}}

要求：
1. points 3-6 条，每条不超过 28 个汉字，必须是能独立阅读的完整短句；
2. terms 0-4 条，term 与 desc 都要精炼；
3. 只依据原文，不要编造原文没有的内容。

章节标题：{title}
正文：
---
{body}
---"""

POSTER_SYSTEM = "你是一位严谨的教材编辑，只把原文提炼成 JSON 要点，不补充、不解释。"

_SENTENCE_SPLIT = re.compile(r"[。！？!?；;]+")
_PAGE_MARK = re.compile(r"\[第\s*\d+\s*页\]")
_WHITESPACE = re.compile(r"\s+")


# --------------------------------------------------------------------------- #
# 字体
# --------------------------------------------------------------------------- #
@lru_cache(maxsize=64)
def _cached_font(path_str: str, size: int, weight: int) -> ImageFont.FreeTypeFont:
    font = ImageFont.truetype(path_str, size)
    try:  # Noto Sans SC 是可变字体，尽量用对应字重；失败也不影响可读性
        font.set_variation_by_axes([weight])
    except Exception:  # noqa: BLE001 - 某些 FreeType 构建不支持可变轴
        pass
    return font


def _font(size: int, weight: int = 400) -> ImageFont.FreeTypeFont:
    path = Path(FONT_PATH)
    if not path.exists():
        raise RuntimeError(f"海报字体缺失：{path}（请确认 app/assets/fonts/NotoSansSC.ttf 已随镜像打包）")
    return _cached_font(str(path), size, weight)


# --------------------------------------------------------------------------- #
# 文本工具
# --------------------------------------------------------------------------- #
def _clean_text(text: str) -> str:
    text = _PAGE_MARK.sub("", text or "")
    return _WHITESPACE.sub(" ", text).strip()


def _truncate(text: str, limit: int = MAX_POINT_CHARS) -> str:
    text = _clean_text(text)
    return text[:limit].strip()


def _wrap_lines(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont,
    max_width: int,
    *,
    max_lines: int | None = None,
) -> list[str]:
    """按实际像素宽度逐字折行（中文没有空格可断，逐字最稳）。"""
    raw = (text or "").replace("\r", "")
    lines: list[str] = []
    for paragraph in raw.split("\n"):
        if not paragraph:
            if lines:
                lines.append("")
            continue
        line = ""
        for char in paragraph:
            candidate = line + char
            if line and draw.textlength(candidate, font=font) > max_width:
                lines.append(line.rstrip())
                line = char.lstrip()
            else:
                line = candidate
        if line:
            lines.append(line.rstrip())
        elif not lines:
            lines.append("")

    if max_lines is not None and len(lines) > max_lines:
        kept = lines[:max_lines]
        while kept and draw.textlength(kept[-1] + "…", font=font) > max_width and len(kept[-1]) > 1:
            kept[-1] = kept[-1][:-1]
        if kept:
            kept[-1] = kept[-1].rstrip() + "…"
        return kept
    return lines or [""]


def _draw_lines(
    draw: ImageDraw.ImageDraw,
    lines: list[str],
    font: ImageFont.FreeTypeFont,
    x: int,
    y: int,
    *,
    fill: tuple[int, int, int],
    line_height: int,
    limit_y: int | None = None,
) -> int:
    for line in lines:
        if limit_y is not None and y + line_height > limit_y:
            break
        if line:
            draw.text((x, y), line, font=font, fill=fill)
        y += line_height
    return y


# --------------------------------------------------------------------------- #
# 结构化要点
# --------------------------------------------------------------------------- #
def fallback_outline(title: str, text: str) -> dict[str, Any]:
    """模型不可用时的降级：按中文句号切句，取前 5 条 ≤28 字，不抛异常。"""
    clean = _clean_text(text)
    sentences = []
    for chunk in _SENTENCE_SPLIT.split(clean):
        sentence = chunk.strip(" ，,、:：")
        if len(sentence) >= 4:
            point = sentence[:MAX_POINT_CHARS].strip()
            if point and point not in sentences:
                sentences.append(point)

    if len(sentences) < 3 and clean:
        # 短句不够时，按 28 字硬切补足，保证海报至少有 3 条可读要点
        for start in range(0, len(clean), MAX_POINT_CHARS):
            point = clean[start : start + MAX_POINT_CHARS].strip()
            if point and point not in sentences:
                sentences.append(point)
            if len(sentences) >= 5:
                break

    points = sentences[:5]
    fallback_title = _truncate(title, 40) or "本章要点"
    if len(points) < 3:
        for _ in range(3 - len(points)):
            points.append(fallback_title)
    return {"title": fallback_title, "points": points[:5], "terms": []}


def _normalize_outline(data: dict[str, Any], fallback_title: str) -> dict[str, Any] | None:
    title = data.get("title")
    title = _truncate(title, 60) if isinstance(title, str) and title.strip() else _truncate(fallback_title, 60)

    raw_points = data.get("points")
    points: list[str] = []
    if isinstance(raw_points, list):
        for item in raw_points:
            if not isinstance(item, str):
                continue
            point = _truncate(item)
            if point and point not in points:
                points.append(point)
    if len(points) < 3:
        return None

    raw_terms = data.get("terms")
    terms: list[dict[str, str]] = []
    if isinstance(raw_terms, list):
        for item in raw_terms:
            if not isinstance(item, dict):
                continue
            term = _truncate(item.get("term", ""), 24)
            desc = _truncate(item.get("desc") or item.get("description", ""), 60)
            if term and desc:
                terms.append({"term": term, "desc": desc})
            if len(terms) >= 4:
                break

    return {"title": title or "本章要点", "points": points[:6], "terms": terms}


async def build_poster_outline(ai: Any, title: str, text: str) -> dict[str, Any]:
    """调模型提炼 3-6 条要点；失败、超时、JSON 不合规时静默降级。"""
    fallback = fallback_outline(title, text)
    body = (text or "").strip()
    if not body:
        return fallback

    prompt = POSTER_PROMPT.format(
        title=_truncate(title, 60) or "本章",
        body=body[:MAX_MODEL_BODY_CHARS],
    )
    try:
        reply = await asyncio.wait_for(
            ai.chat(
                messages=[{"role": "user", "content": prompt}],
                system_prompt=POSTER_SYSTEM,
                temperature=0.2,
            ),
            timeout=MODEL_TIMEOUT_SECONDS,
        )
    except Exception as exc:  # noqa: BLE001 - 模型失败必须降级而不是让海报 500
        logger.warning("海报要点提炼失败，降级为本地摘要: %s", str(exc)[:200])
        return fallback

    data = _parse_json(reply or "")
    if not isinstance(data, dict):
        logger.warning("海报要点不是合法 JSON，降级为本地摘要")
        return fallback

    outline = _normalize_outline(data, title)
    if outline is None:
        logger.warning("海报要点结构不合规（少于 3 条），降级为本地摘要")
        return fallback
    return outline


# --------------------------------------------------------------------------- #
# 绘制
# --------------------------------------------------------------------------- #
def render_poster(outline: dict[str, Any], *, footer: str, theme: str = "light") -> bytes:
    """PIL 纯排版，返回严格 1080x1440 的 PNG bytes。"""
    palette = _THEMES.get(theme, _THEMES["light"])
    image = Image.new("RGB", POSTER_SIZE, palette["bg"])
    draw = ImageDraw.Draw(image)

    content_width = WIDTH - MARGIN * 2
    content_bottom = HEIGHT - MARGIN - 72

    label_font = _font(30, 600)
    material_font = _font(30, 500)
    title_font = _font(64, 700)
    point_font = _font(40, 500)
    section_font = _font(32, 600)
    term_font = _font(30, 400)
    footer_font = _font(22, 400)

    y = MARGIN

    # 顶部小标签「知识海报」
    draw.ellipse((MARGIN, y + 8, MARGIN + 16, y + 24), fill=palette["accent"])
    draw.text((MARGIN + 28, y), "知识海报", font=label_font, fill=palette["accent"])
    y += 30 + 30

    # 资料标题（小字，最多 2 行）
    material_title = _clean_text(str(outline.get("material_title") or outline.get("title") or ""))
    if material_title:
        lines = _wrap_lines(draw, material_title, material_font, content_width, max_lines=2)
        y = _draw_lines(
            draw, lines, material_font, MARGIN, y,
            fill=palette["muted"], line_height=int(material_font.size * 1.35), limit_y=content_bottom,
        )
        y += 24

    # 章节大标题（64 号，最多 2 行）
    chapter_title = _clean_text(str(outline.get("title") or "")) or "本章要点"
    title_lines = _wrap_lines(draw, chapter_title, title_font, content_width, max_lines=2)
    y = _draw_lines(
        draw, title_lines, title_font, MARGIN, y,
        fill=palette["ink"], line_height=int(title_font.size * 1.22), limit_y=content_bottom,
    )
    y += 26

    # 分隔线
    draw.line((MARGIN, y, WIDTH - MARGIN, y), fill=palette["hair"], width=2)
    draw.line((MARGIN, y, MARGIN + 96, y), fill=palette["accent"], width=6)
    y += 44

    # 要点列表
    points = [p for p in outline.get("points") or [] if isinstance(p, str) and p.strip()]
    point_line_height = int(point_font.size * 1.8)
    text_x = MARGIN + 56
    text_width = content_width - 56
    for point in points:
        lines = _wrap_lines(draw, point, point_font, text_width)
        needed = max(len(lines), 1) * point_line_height
        if y + needed > content_bottom:
            # 超出画布：截断剩余要点，绝不画出边界
            break
        draw.ellipse((MARGIN + 4, y + 16, MARGIN + 20, y + 32), fill=palette["accent"])
        y = _draw_lines(
            draw, lines, point_font, text_x, y,
            fill=palette["ink"], line_height=point_line_height, limit_y=content_bottom,
        )
        y += 12

    # 术语区（灰底卡片，放不下就截断）
    terms = [
        t for t in (outline.get("terms") or [])
        if isinstance(t, dict) and str(t.get("term", "")).strip() and str(t.get("desc", "")).strip()
    ]
    if terms and y + 90 < content_bottom:
        y += 20
        draw.text((MARGIN, y), "关键术语", font=section_font, fill=palette["muted"])
        y += int(section_font.size * 1.6)

        inner_width = content_width - 48
        term_line_height = int(term_font.size * 1.5)
        attempt = terms[:4]
        # 先估算能放下的术语行数
        blocks: list[list[str]] = []
        for term in attempt:
            blocks.append(_wrap_lines(draw, f"{term['term']}：{term['desc']}", term_font, inner_width))
        card_height = 24 * 2 + sum(len(b) * term_line_height for b in blocks) + max(len(blocks) - 1, 0) * 12
        if y + card_height <= content_bottom:
            draw.rounded_rectangle(
                (MARGIN, y, WIDTH - MARGIN, y + card_height),
                radius=18, fill=palette["card"],
            )
            ty = y + 24
            for block in blocks:
                ty = _draw_lines(
                    draw, block, term_font, MARGIN + 24, ty,
                    fill=palette["ink"], line_height=term_line_height, limit_y=content_bottom,
                )
                ty += 12
            y += card_height + 12

    # 页脚
    footer_text = _clean_text(footer)
    if footer_text:
        footer_lines = _wrap_lines(draw, footer_text, footer_font, content_width, max_lines=1)
        draw.text((MARGIN, HEIGHT - MARGIN - 24), footer_lines[0], font=footer_font, fill=palette["muted"])

    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def poster_path(material_id: int, section: int, fingerprint: str = "") -> Path:
    """海报落盘路径。带内容指纹：章节切分变了，旧图不会被当成新章的缓存。"""
    directory = get_data_dir() / "posters"
    directory.mkdir(parents=True, exist_ok=True)
    token = f"_{fingerprint}" if fingerprint else ""
    return directory / f"{material_id}_{section}{token}.png"


def section_fingerprint(title: str, text: str) -> str:
    """章节内容指纹（8 位）：标题 + 正文一起算，切分变化会让旧缓存自然失效。"""
    digest = hashlib.sha1(f"{title}\x00{text}".encode("utf-8")).hexdigest()
    return digest[:8]
