"""PDF 页级自动裁边：算出每页正文包围盒（归一化 0..1）。

阅读器（PdfCanvasViewer）据此把页面缩放到正文区域，白边不再占屏幕。
只在解析期/首次请求时算一次并落库（materials.page_crop_json），读时零成本。

保守原则：宁可不裁，也不裁掉内容。
  * 只认文字框，扫描页（无文字）不裁；
  * 覆盖面积接近整页的框当页框/底纹忽略；
  * 省下的留白不足 4% 不裁；
  * 裁完只剩不到 22% 的宽或高，多半是异常页，放弃。
"""
from __future__ import annotations

import json
import logging
import os
from typing import Any, Iterable, Optional, Sequence

logger = logging.getLogger(__name__)

MARGIN_RATIO = 0.010  # 正文外留 1% 呼吸空间，太贴边会切到字形
MIN_SAVING = 0.04
MIN_KEEP = 0.22
FULL_PAGE_RATIO = 0.94
MIN_CHARS = 20


def page_crops_enabled() -> bool:
    """``PDF_AUTOCROP=off`` 一键关掉，行为回到不裁边。"""
    return os.environ.get("PDF_AUTOCROP", "auto").strip().lower() != "off"


def crop_box_from_boxes(
    width: float,
    height: float,
    boxes: Iterable[Sequence[float]],
    *,
    margin_ratio: float = MARGIN_RATIO,
) -> Optional[list[float]]:
    """返回归一化 ``[x, y, w, h]``；不值得裁时返回 ``None``。"""
    if width <= 0 or height <= 0:
        return None

    x0 = y0 = float("inf")
    x1 = y1 = float("-inf")
    used = 0
    for box in boxes:
        try:
            bx0, by0, bx1, by1 = (float(v) for v in box[:4])
        except (TypeError, ValueError):
            continue
        bw, bh = bx1 - bx0, by1 - by0
        if bw <= 0 or bh <= 0:
            continue
        # 页框、满页底纹之类不是正文，混进来会让裁边失效。
        if bw >= width * FULL_PAGE_RATIO and bh >= height * FULL_PAGE_RATIO:
            continue
        x0, y0 = min(x0, bx0), min(y0, by0)
        x1, y1 = max(x1, bx1), max(y1, by1)
        used += 1

    if used == 0 or x1 <= x0 or y1 <= y0:
        return None

    nx0 = max(0.0, x0 / width - margin_ratio)
    ny0 = max(0.0, y0 / height - margin_ratio)
    nx1 = min(1.0, x1 / width + margin_ratio)
    ny1 = min(1.0, y1 / height + margin_ratio)

    crop_w = nx1 - nx0
    crop_h = ny1 - ny0
    if crop_w < MIN_KEEP or crop_h < MIN_KEEP:
        return None
    # 留白省得不够多（已经是满版正文），保持原样更稳。
    if crop_w > 1.0 - MIN_SAVING and crop_h > 1.0 - MIN_SAVING:
        return None

    return [round(nx0, 4), round(ny0, 4), round(crop_w, 4), round(crop_h, 4)]


def detect_page_crops(path: str | os.PathLike[str], *, max_pages: int = 900) -> dict[str, list[float]]:
    """逐页算裁边框；无文字页跳过。失败返回已算出的部分，不抛给调用方。"""
    crops: dict[str, list[float]] = {}
    try:
        import pdfplumber
    except ImportError:  # pragma: no cover - 依赖缺失时安静降级
        logger.warning("pdfplumber 不可用，跳过自动裁边")
        return crops

    try:
        with pdfplumber.open(str(path)) as pdf:
            for index, page in enumerate(pdf.pages[:max_pages], start=1):
                try:
                    chars = page.chars or []
                    if len(chars) < MIN_CHARS:
                        continue
                    boxes = [(c["x0"], c["top"], c["x1"], c["bottom"]) for c in chars]
                    crop = crop_box_from_boxes(float(page.width), float(page.height), boxes)
                    if crop:
                        crops[str(index)] = crop
                except Exception as exc:  # 单页坏页不该拖垮整本
                    logger.debug("裁边跳过第 %s 页: %s", index, exc)
    except Exception as exc:
        logger.warning("PDF 裁边解析失败 path=%s err=%s", path, exc)
    return crops


def serialize_crops(crops: dict[str, list[float]]) -> Optional[str]:
    if not crops:
        return None
    return json.dumps(crops, ensure_ascii=False, separators=(",", ":"))


def parse_crops(raw: Any) -> dict[str, list[float]]:
    if not raw:
        return {}
    if isinstance(raw, dict):
        data = raw
    else:
        try:
            data = json.loads(str(raw))
        except (TypeError, ValueError):
            return {}
    if not isinstance(data, dict):
        return {}
    result: dict[str, list[float]] = {}
    for key, value in data.items():
        if not isinstance(value, (list, tuple)) or len(value) != 4:
            continue
        try:
            box = [float(v) for v in value]
        except (TypeError, ValueError):
            continue
        if 0 <= box[0] < 1 and 0 <= box[1] < 1 and 0 < box[2] <= 1 and 0 < box[3] <= 1:
            result[str(key)] = box
    return result
