"""把教材 PDF 里的插图裁出来给课时页看。

为什么不用 PyMuPDF：它是 AGPL，启元不能沾。这里只用 ``pypdfium2``（Apache-2.0）
渲染页面，再按图注位置裁出「图注上方那一块」，矢量图和位图都能拿到原样。

流程拆两段，避免课时页首屏等渲染：

1. ``build_figure_index`` 只扫文本层，记下每个 ``图 X-Y`` 在第几页、图注是什么、
   裁剪框在哪（结果缓存成 JSON）。
2. ``render_figure_png`` 只在真正要看某张图时渲染那一页并按框裁图（PNG 缓存）。
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
from pathlib import Path
from typing import Any

CAPTION_LABEL = re.compile(r"^图\s*(\d+)\s*[-－—]\s*(\d+)")
_INDEX_VERSION = 3
_LOCK = threading.Lock()
MAX_CAPTION_CHARS = 40


def caption_labels(content: str | None) -> list[str]:
    """从章节正文里挑出真正的图注（``图 1-1 电子封装工程``），按出现顺序去重。"""
    out: list[str] = []
    seen: set[str] = set()
    for raw in (content or "").split("\n"):
        line = raw.strip().lstrip("#").strip()
        if not line or len(line) > MAX_CAPTION_CHARS:
            continue
        if "。" in line or "，" in line:
            continue
        match = CAPTION_LABEL.match(line)
        if not match:
            continue
        label = f"{int(match.group(1))}-{int(match.group(2))}"
        if label in seen:
            continue
        seen.add(label)
        out.append(label)
    return out


def _lines(tp: Any) -> list[list[float]]:
    """把字符框按行聚起来：返回 [x0, y0, x1, y1]（PDF 坐标，原点左下）。"""
    lines: list[list[float]] = []
    try:
        count = tp.count_chars()
    except Exception:
        return lines
    for index in range(count):
        try:
            box = tp.get_charbox(index)
        except Exception:
            continue
        if box[2] - box[0] <= 0 or box[3] - box[1] <= 0:
            continue
        for line in lines:
            if abs(line[1] - box[1]) < 3 and abs(line[3] - box[3]) < 3:
                line[0] = min(line[0], box[0])
                line[1] = min(line[1], box[1])
                line[2] = max(line[2], box[2])
                line[3] = max(line[3], box[3])
                break
        else:
            lines.append([box[0], box[1], box[2], box[3]])
    return lines


def _caption_boxes(tp: Any, text: str, page_w: float) -> list[tuple[str, str, list[float]]]:
    """页内独立成行的图注：(label, 图注文字, 字符框并集)。"""
    found: list[tuple[str, str, list[float]]] = []
    for match in re.finditer(r"(?m)^图\s*(\d+)\s*[-－—]\s*(\d+)([^\r\n]{0,32})", text):
        line_start = match.start()
        prefix = text[text.rfind("\n", 0, line_start) + 1:line_start]
        if prefix.strip():
            continue
        label = f"{int(match.group(1))}-{int(match.group(2))}"
        caption = (match.group(0) or "").strip()
        # 行首的「如图 1-2 所示」也会命中，它不是图注：带句读的一律不要。
        if "。" in caption or "，" in caption or "所示" in caption or len(caption) > 34:
            continue
        boxes = []
        for offset in range(match.start(), min(match.start() + len(match.group(0)), match.start() + 40)):
            try:
                boxes.append(tp.get_charbox(offset))
            except Exception:
                break
        if not boxes:
            continue
        box = [
            min(b[0] for b in boxes),
            min(b[1] for b in boxes),
            max(b[2] for b in boxes),
            max(b[3] for b in boxes),
        ]
        # 正文里被排版切开的「如图 1-2 所示」会落在行首，但不会居中；图注基本居中。
        if abs((box[0] + box[2]) / 2 - page_w / 2) > page_w * 0.22:
            continue
        found.append((label, caption, box))
    return found


def _figure_box(lines: list[list[float]], caption_box: list[float], page_h: float,
                col_l: float, col_r: float, col_w: float) -> list[float] | None:
    """图注上方、最后一条正文满行之下，就是插图所在的一条带。"""
    caption_top = caption_box[3]
    above = sorted(
        (
            line for line in lines
            if line[1] > caption_top + 1 and (line[2] - line[0]) > col_w * 0.7 and abs(line[0] - col_l) < 24
        ),
        key=lambda line: line[1],
    )
    if not above:
        return None
    # 图里也可能有横跨大半栏的标签行，它们贴着图注（间距 < 12pt），跳过继续往上找正文行。
    boundary = caption_top
    for line in above:
        if line[1] - boundary < 12:
            boundary = max(boundary, line[3])
            continue
        boundary = line[1]
        break
    top = min(boundary - 3, caption_top + 340)
    bottom = caption_top + 2
    if top - bottom < 40:
        return None
    return [max(0.0, col_l - 8), bottom, min(10000.0, col_r + 8), min(page_h, top)]


def build_figure_index(pdf_path: Path) -> dict[str, dict[str, Any]]:
    """扫一遍 PDF 文本层，定位每一张有图注的插图所在页与裁剪框（不渲染）。"""
    if not pdf_path.is_file():
        return {}
    import pypdfium2 as pdfium

    index: dict[str, dict[str, Any]] = {}
    doc = pdfium.PdfDocument(str(pdf_path))
    try:
        for page_no in range(len(doc)):
            try:
                page = doc[page_no]
                tp = page.get_textpage()
                text = tp.get_text_range()
            except Exception:
                continue
            if "图" not in text:
                continue
            page_w, page_h = page.get_size()
            lines = _lines(tp)
            if not lines:
                continue
            widths = sorted(line[2] - line[0] for line in lines)
            body_w = widths[int(len(widths) * 0.7)] if widths else 0
            wide = [line for line in lines if (line[2] - line[0]) > body_w * 0.8]
            xs = sorted(line[0] for line in wide)
            col_l = xs[len(xs) // 2] if xs else 0.0
            col_r = max((line[2] for line in wide), default=page_w)
            col_w = col_r - col_l
            for label, caption, box in _caption_boxes(tp, text, page_w):
                if label in index:
                    continue
                figure_box = _figure_box(lines, box, page_h, col_l, col_r, col_w)
                if figure_box is None:
                    continue
                index[label] = {
                    "label": label,
                    "page": page_no + 1,
                    "caption": caption[:60],
                    "box": [round(value, 2) for value in figure_box],
                }
    finally:
        doc.close()
    return index


def _load_cached_index(cache_file: Path, pdf_path: Path) -> dict[str, dict[str, Any]]:
    if not cache_file.is_file():
        return {}
    try:
        raw = json.loads(cache_file.read_text(encoding="utf-8"))
    except Exception:
        return {}
    if raw.get("version") != _INDEX_VERSION:
        return {}
    stamp = raw.get("pdf_mtime")
    try:
        if abs(float(stamp) - pdf_path.stat().st_mtime) > 1:
            return {}
    except Exception:
        return {}
    figures = raw.get("figures")
    return figures if isinstance(figures, dict) else {}


def figure_index(pdf_path: Path, cache_file: Path) -> dict[str, dict[str, Any]]:
    """带缓存的图注索引；同进程内加锁，避免并发重复扫。"""
    with _LOCK:
        cached = _load_cached_index(cache_file, pdf_path)
        if cached:
            return cached
        figures = build_figure_index(pdf_path)
        if figures:
            cache_file.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "version": _INDEX_VERSION,
                "pdf_mtime": pdf_path.stat().st_mtime,
                "pdf_size": pdf_path.stat().st_size,
                "figures": figures,
            }
            try:
                cache_file.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            except Exception:
                pass
        return figures


def render_figure_png(pdf_path: Path, figure: dict[str, Any], out_path: Path, scale: float = 3.0) -> Path:
    """渲染图注所在页，按框裁出插图并落盘。"""
    if out_path.is_file() and out_path.stat().st_size > 1024:
        return out_path
    import pypdfium2 as pdfium
    from PIL import Image

    page_no = int(figure["page"]) - 1
    left, bottom, right, top = figure["box"]
    doc = pdfium.PdfDocument(str(pdf_path))
    try:
        page = doc[page_no]
        page_w, page_h = page.get_size()
        image = page.render(scale=scale).to_pil().convert("RGB")
    finally:
        doc.close()
    crop = (
        max(0, int(left * scale)),
        max(0, int((page_h - top) * scale)),
        min(image.width, int(right * scale)),
        min(image.height, int((page_h - bottom) * scale)),
    )
    if crop[2] - crop[0] < 8 or crop[3] - crop[1] < 8:
        raise ValueError("figure box too small")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_suffix(".tmp.jpg")
    image.crop(crop).save(tmp, format="JPEG", quality=86, optimize=True)
    tmp.replace(out_path)
    return out_path


def figure_cache_name(label: str) -> str:
    digest = hashlib.sha1(label.encode("utf-8")).hexdigest()[:8]
    return f"fig{label.replace('-', '_')}_{digest}.jpg"


def _blank_file(assets_dir: Path) -> Path:
    return assets_dir / "lesson_figures" / "blank.json"


def blank_labels(assets_dir: Path, pdf_path: Path) -> set[str]:
    """已被判定为空白页的图注标签（仅对当前 PDF 快照有效）。"""
    path = _blank_file(assets_dir)
    if not path.is_file():
        return set()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if abs(float(raw.get("pdf_mtime")) - pdf_path.stat().st_mtime) > 1:
            return set()
        if int(raw.get("pdf_size", -1)) != pdf_path.stat().st_size:
            return set()
        labels = raw.get("labels")
    except Exception:
        return set()
    return set(labels) if isinstance(labels, list) else set()


def mark_blank_label(assets_dir: Path, pdf_path: Path, label: str) -> None:
    """记住空白裁图标签，避免课时页继续挂出 404 的插图。"""
    with _LOCK:
        labels = sorted(blank_labels(assets_dir, pdf_path) | {label})
        try:
            path = _blank_file(assets_dir)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                json.dumps(
                    {
                        "pdf_mtime": pdf_path.stat().st_mtime,
                        "pdf_size": pdf_path.stat().st_size,
                        "labels": labels,
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
        except Exception:
            pass


def chapter_figures(
    material_id: int,
    pdf_path: Path | None,
    content: str | None,
    assets_dir: Path,
) -> list[dict[str, Any]]:
    """课时页要显示的插图清单：正文里有图注、PDF 里也裁得到的那些。"""
    labels = caption_labels(content)
    if not labels or pdf_path is None or not pdf_path.is_file():
        return []
    cache_file = assets_dir / "lesson_figures" / "index.json"
    try:
        index = figure_index(pdf_path, cache_file)
    except Exception:
        return []
    hidden = blank_labels(assets_dir, pdf_path)
    out: list[dict[str, Any]] = []
    for label in labels:
        if label in hidden:
            continue
        figure = index.get(label)
        if not figure:
            continue
        out.append({
            "label": label,
            "page": int(figure["page"]),
            "caption": str(figure["caption"]),
            "url": f"/api/materials/{material_id}/lesson-figures/{label}.jpg",
        })
    return out


def ensure_figure_file(
    material_id: int,
    pdf_path: Path,
    label: str,
    assets_dir: Path,
) -> Path | None:
    """按标签生成（或复用）裁图；空页/纯白页当成没有图。"""
    if not pdf_path.is_file():
        return None
    cache_file = assets_dir / "lesson_figures" / "index.json"
    index = figure_index(pdf_path, cache_file)
    figure = index.get(label)
    if not figure:
        return None
    if label in blank_labels(assets_dir, pdf_path):
        return None
    out_path = assets_dir / "lesson_figures" / figure_cache_name(label)
    try:
        render_figure_png(pdf_path, figure, out_path)
    except Exception:
        return None
    try:
        from PIL import Image
    except Exception:
        return out_path
    try:
        with Image.open(out_path) as image:
            grey = image.convert("L")
            histogram = grey.histogram()
            total = sum(histogram) or 1
            ink = sum(histogram[:200]) / total
    except Exception:
        return out_path
    if ink < 0.012:
        try:
            out_path.unlink()
        except OSError:
            pass
        mark_blank_label(assets_dir, pdf_path, label)
        return None
    return out_path
