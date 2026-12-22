"""PDF 图片段级原位图放置——保守锚定，失败回退页末。

本模块不依赖任何外部 PDF 库，只做纯文本与坐标计算；
供 `material_service.attach_pdf_figures` 在分批抽图后调用。
"""
from __future__ import annotations

import re
from typing import Any


def _normalize_text(text: str) -> str:
    """空白折叠归一化：连续空白（含全角）折叠为单个 ASCII 空格，首尾 strip。"""
    return re.sub(r"\s+", " ", text).strip()


def _split_paragraphs(text: str) -> list[str]:
    """按空行分段，保留段落原文。"""
    # 兼容 Windows 换行，\r\n 当作 \n
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return re.split(r"\n\s*\n", text)


def _find_unique_anchor(normalized_page: str, normalized_anchor: str) -> int | None:
    """在归一化全文中查找锚文本；恰好出现一次则返回其起始偏移，否则返回 None。"""
    if len(normalized_anchor) < 8:
        return None
    matches = list(re.finditer(re.escape(normalized_anchor), normalized_page))
    if len(matches) == 1:
        return matches[0].start()
    return None


def _offset_to_paragraph(paragraphs: list[str], offset: int) -> int:
    """将全文偏移映射回段落索引（段落之间用 \n\n 连接）。"""
    pos = 0
    for i, para in enumerate(paragraphs):
        next_pos = pos + len(para)
        if pos <= offset <= next_pos:
            return i
        pos = next_pos + 2  # \n\n
    return len(paragraphs) - 1


def place_figure_refs(
    page_text: str,
    placements: list[dict],
) -> tuple[str, int]:
    """把图片引用保守地插到与锚文本对应的段落末尾。

    Args:
        page_text: 该页正文（`[第 N 页]` 标记之后到下一个标记之前的文本）。
        placements: 列表，元素为 `{ref, anchor_text, order}`。

    Returns:
        (新页面文本, 成功原位插入的引用数)。
    """
    if not page_text or not placements:
        return page_text, 0

    paragraphs = _split_paragraphs(page_text)
    if not paragraphs:
        return page_text, 0

    normalized_page = _normalize_text(page_text)
    paragraph_texts_norm = [_normalize_text(p) for p in paragraphs]

    # 按 order 排序，保证同段多图顺序
    sorted_placements = sorted(placements, key=lambda x: x.get("order", 0))

    # 每段要追加的 ref 列表
    para_refs: dict[int, list[str]] = {}
    fallback_refs: list[str] = []
    success_count = 0

    for p in sorted_placements:
        ref = p.get("ref", "")
        anchor_text = p.get("anchor_text")
        if not anchor_text:
            fallback_refs.append(ref)
            continue

        norm_anchor = _normalize_text(anchor_text)
        if len(norm_anchor) < 8:
            fallback_refs.append(ref)
            continue

        # 在归一化全文中查找锚文本
        matches = list(re.finditer(re.escape(norm_anchor), normalized_page))
        if len(matches) != 1:
            fallback_refs.append(ref)
            continue

        # 找到唯一匹配，现在需要确定它在哪个段落
        # 通过检查每个段落的归一化文本来定位
        anchor_start = matches[0].start()
        para_idx = -1
        # 计算每个段落在归一化全文中的位置范围
        current_pos = 0
        for i, para_norm in enumerate(paragraph_texts_norm):
            para_len = len(para_norm)
            if current_pos <= anchor_start < current_pos + para_len:
                para_idx = i
                break
            current_pos += para_len + 1  # 段落间用单个空格连接（归一化后）

        if para_idx < 0 or para_idx >= len(paragraphs):
            fallback_refs.append(ref)
            continue

        para_refs.setdefault(para_idx, []).append(ref)
        success_count += 1

    # 重建页面文本：在对应段落后插入 refs
    out_parts: list[str] = []
    for i, para in enumerate(paragraphs):
        out_parts.append(para)
        if i in para_refs:
            refs = para_refs[i]
            out_parts.append("\n\n" + "\n\n".join(refs) + "\n\n")
        # Add paragraph separator (except for last paragraph)
        if i < len(paragraphs) - 1:
            out_parts.append("\n\n")

    new_text = "".join(out_parts)
    # 页末追加未定位的 refs
    if fallback_refs:
        if new_text and not new_text.endswith("\n\n"):
            new_text += "\n\n"
        new_text += "\n\n".join(fallback_refs) + "\n\n"

    return new_text, success_count


def anchor_for_image(
    rect: tuple[float, float, float, float],
    page_h: float,
    lines: list[list[float]],
    line_texts: list[str],
    page_w: float | None = None,
) -> str | None:
    """在文本行中寻找紧邻图片上方的那一行作为锚文本。

    Args:
        rect: 图片矩形 (left, bottom, right, top)，PDF 坐标（原点左下）。
        page_h: 页面高度。
        lines: 文本行框列表，每个 [x0, y0, x1, y1]。
        line_texts: 与 lines 对应的文本内容。

    Returns:
        锚文本字符串，或 None（不可定位/整页大图/无合适行）。
    """
    if not lines or not line_texts or len(lines) != len(line_texts):
        return None

    left, bottom, right, top = rect
    img_w = right - left
    img_h = top - bottom
    img_area = img_w * img_h
    fallback_w = max(l[2] for l in lines) - min(l[0] for l in lines) if lines else 0
    page_area = page_h * (page_w if page_w and page_w > 0 else fallback_w)
    if page_area > 0 and img_area / page_area > 0.45:
        return None  # 整页扫描/大图，不做锚定

    MAX_GAP = 140.0  # 点
    best_idx = -1
    best_gap = float("inf")

    # 先找上方最近的行：line.bottom >= rect.top - 2，且垂直间隙最小
    for i, (line, text) in enumerate(zip(lines, line_texts)):
        line_bottom = line[1]
        line_top = line[3]
        gap = line_bottom - top
        if gap >= -2 and gap <= MAX_GAP:
            # 水平重叠检查：不要跨栏
            line_left = line[0]
            line_right = line[2]
            overlap = min(line_right, right) - max(line_left, left)
            if overlap <= 0:
                continue
            if gap < best_gap:
                best_gap = gap
                best_idx = i

    if best_idx >= 0:
        anchor = line_texts[best_idx].strip()
        if 8 <= len(anchor) <= 80:
            # 跳过图注行（以「图 X-Y」开头）
            if not re.match(r"^图\s*\d+\s*[-－—]\s*\d+", anchor):
                return anchor

    # 退而取下方最近的一行
    best_idx = -1
    best_gap = float("inf")
    for i, (line, text) in enumerate(zip(lines, line_texts)):
        line_top = line[3]
        gap = bottom - line_top
        if gap >= -2 and gap <= MAX_GAP:
            line_left = line[0]
            line_right = line[2]
            overlap = min(line_right, right) - max(line_left, left)
            if overlap <= 0:
                continue
            if gap < best_gap:
                best_gap = gap
                best_idx = i

    if best_idx >= 0:
        anchor = line_texts[best_idx].strip()
        if 8 <= len(anchor) <= 80:
            if not re.match(r"^图\s*\d+\s*[-－—]\s*\d+", anchor):
                return anchor

    return None



def _parse_image_index(rel_path: str, page: int) -> int | None:
    m = re.search(r"p(\d+)_img(\d+)\.", rel_path or "")
    if not m or int(m.group(1)) != page:
        return None
    return int(m.group(2)) - 1


def _extract_page_lines(pdf_page) -> tuple[list[list[float]], list[str]]:
    """用 pypdfium2 抽取该页的文本行框与文本（块内 char 聚类）。"""
    textpage = pdf_page.get_textpage()
    try:
        boxes = []
        try:
            char_count = textpage.count_chars()
            for i in range(char_count):
                box = textpage.get_charbox(i)
                if box[2] - box[0] > 0 and box[3] - box[1] > 0:
                    boxes.append(box)
        except Exception:
            pass

        lines: list[list[float]] = []
        for box in boxes:
            merged = False
            for line in lines:
                if abs(line[1] - box[1]) < 3 and abs(line[3] - box[3]) < 3:
                    line[0] = min(line[0], box[0])
                    line[1] = min(line[1], box[1])
                    line[2] = max(line[2], box[2])
                    line[3] = max(line[3], box[3])
                    merged = True
                    break
            if not merged:
                lines.append([box[0], box[1], box[2], box[3]])

        line_texts: list[str] = []
        for l, b, r, t in lines:
            try:
                line_texts.append(textpage.get_text_bounded(l, b, r, t).strip())
            except Exception:
                line_texts.append("")
        return lines, line_texts
    finally:
        try:
            textpage.close()
        except Exception:
            pass


def _anchors_for_page(pdf_page, page_no: int, extracted: list[dict]) -> dict[str, str | None]:
    result: dict[str, str | None] = {}
    rel_paths = [img.get("rel_path") for img in extracted if img.get("rel_path")]
    try:
        from pypdfium2 import raw as pdfium_raw
        img_objects = list(pdf_page.get_objects(filter=(pdfium_raw.FPDF_PAGEOBJ_IMAGE,)))
        lines, line_texts = _extract_page_lines(pdf_page)
        page_h = pdf_page.get_height()
        page_w = pdf_page.get_width()
    except Exception:
        return {rp: None for rp in rel_paths}

    for img_info in extracted:
        rel_path = img_info.get("rel_path")
        if not rel_path:
            continue
        result[rel_path] = None
        idx = _parse_image_index(rel_path, page_no)
        if idx is None or idx < 0 or idx >= len(img_objects):
            continue
        img_obj = img_objects[idx]
        try:
            bounds = img_obj.get_bounds()
            bounds = tuple(float(v) for v in bounds)
            ext_w = float(img_info.get("width") or 0)
            ext_h = float(img_info.get("height") or 0)
            if ext_w <= 0 or ext_h <= 0 or bounds[2] <= bounds[0] or bounds[3] <= bounds[1]:
                continue
            try:
                px_w, px_h = img_obj.get_px_size()
                if px_w > 0 and px_h > 0 and abs((px_w / px_h) - (ext_w / ext_h)) > 0.15:
                    continue
            except Exception:
                pass
            result[rel_path] = anchor_for_image(bounds, page_h, lines, line_texts, page_w=page_w)
        except Exception:
            result[rel_path] = None
    return result


def collect_document_anchors(
    pdf_path: str,
    pages_extracted: dict[int, list[dict]],
) -> dict[int, dict[str, str | None]]:
    """一次打开 PDF，为所有给定页收集锚文本（同步阻塞，调用方放 to_thread）。

    `pages_extracted`: {页码(1-based): extract_pdf_embedded_images 返回的该页图片列表}。
    失败/不可定位一律给 None，调用方回退旧行为（页末追加）。
    """
    if not pages_extracted:
        return {}
    try:
        import pypdfium2 as pdfium
    except Exception:
        return {page: {img.get("rel_path"): None for img in imgs if img.get("rel_path")}
                for page, imgs in pages_extracted.items()}

    out: dict[int, dict[str, str | None]] = {}
    doc = None
    try:
        doc = pdfium.PdfDocument(pdf_path)
        total = len(doc)
        for page in sorted(pages_extracted):
            imgs = [img for img in pages_extracted[page] if img.get("rel_path")]
            if not imgs:
                continue
            if page < 1 or page > total:
                out[page] = {img["rel_path"]: None for img in imgs}
                continue
            pdf_page = doc[page - 1]
            try:
                out[page] = _anchors_for_page(pdf_page, page, imgs)
            finally:
                try:
                    pdf_page.close()
                except Exception:
                    pass
    except Exception:
        return {page: {img.get("rel_path"): None for img in imgs if img.get("rel_path")}
                for page, imgs in pages_extracted.items()}
    finally:
        if doc is not None:
            try:
                doc.close()
            except Exception:
                pass
    return out


async def collect_page_anchors(
    pdf_path: str,
    page: int,
    extracted: list[dict],
) -> dict[str, str | None]:
    """单页便捷包装（保留同步逻辑，线程里跑）。"""
    import asyncio
    if not extracted:
        return {}
    by_page = await asyncio.to_thread(collect_document_anchors, pdf_path, {page: extracted})
    return by_page.get(page, {img.get("rel_path"): None for img in extracted if img.get("rel_path")})
