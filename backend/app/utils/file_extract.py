"""文件内容提取（用于预览/后续切分）。"""

from __future__ import annotations

from html.parser import HTMLParser
import logging
import multiprocessing
from pathlib import Path, PurePosixPath
import re
import time
from typing import Any, Callable, Optional
import xml.etree.ElementTree as ET
import zipfile

from app.utils.pdf_reading_order import (
    _pdf_ordered_text,
    reading_order_enabled,
)

logger = logging.getLogger(__name__)
_READING_ORDER_WARNING_EMITTED = False

# Bounded plain-text reads cannot hang, so they skip the process start-up cost.
TEXT_LIKE_EXTENSIONS = {
    ".txt", ".md", ".markdown", ".html", ".htm",
    ".csv", ".tsv", ".json", ".jsonl", ".yaml", ".yml", ".xml",
    ".rst", ".tex", ".log", ".ini", ".toml", ".rtf",
    ".ipynb", ".cfg", ".conf", ".properties", ".env",
    ".py", ".js", ".ts", ".tsx", ".jsx", ".vue", ".svelte",
    ".java", ".kt", ".swift", ".scala", ".rb", ".php",
    ".c", ".cpp", ".h", ".hpp", ".go", ".rs", ".r", ".m",
    ".sql", ".css", ".scss", ".less", ".sh", ".zsh", ".bat", ".ps1",
    ".proto", ".graphql", ".prisma",
}
_IN_PROCESS_EXTENSIONS = TEXT_LIKE_EXTENSIONS
_PAGE_MARKER_RE = re.compile(r"(?:\[第\s*(\d{1,5})\s*页\]|\[P\.(\d{1,5})\]|<!--\s*page:(\d{1,5})\s*-->)", re.IGNORECASE)
_SLIDE_NUM_RE = re.compile(r"ppt/slides/slide(\d+)\.xml$", re.IGNORECASE)
_MAX_ARCHIVE_EXTRACT_BYTES = 80 * 1024 * 1024


def extract_page_numbers(text: str | None, limit: int = 5) -> list[int]:
    """Extract unique 1-based PDF page numbers referenced inside a chunk or excerpt."""
    if not text:
        return []
    pages: list[int] = []
    seen: set[int] = set()
    for m in _PAGE_MARKER_RE.finditer(text):
        raw = m.group(1) or m.group(2) or m.group(3)
        if not raw:
            continue
        num = int(raw)
        if 1 <= num <= 20000 and num not in seen:
            seen.add(num)
            pages.append(num)
            if len(pages) >= limit:
                break
    return pages


class _XhtmlToMarkdown(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip = 0
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in ("script", "style", "noscript", "svg", "head"):
            self._skip += 1
            return
        if self._skip:
            return
        if t == "img":
            attributes = dict(attrs)
            src = (attributes.get("src") or "").strip()
            if src and not re.match(r"(?i)^(?:data|javascript|vbscript)\s*:", src):
                clean_alt = re.sub(r"[\r\n]+", " ", attributes.get("alt") or "")
                clean_alt = clean_alt.replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")
                clean_src = re.sub(r"[\r\n]+", "", src).replace(" ", "%20").replace("(", "%28").replace(")", "%29")
                self._parts.append(f"\n\n![{clean_alt}]({clean_src})\n\n")
        elif t in ("h1", "h2", "h3", "h4"):
            self._parts.append("\n\n" + "#" * int(t[1]) + " ")
        elif t in ("p", "div", "section", "article", "blockquote"):
            self._parts.append("\n\n")
        elif t == "li":
            self._parts.append("\n- ")
        elif t == "br":
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in ("script", "style", "noscript", "svg", "head") and self._skip:
            self._skip -= 1
            return
        if not self._skip and t in ("h1", "h2", "h3", "h4", "p"):
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip and data:
            self._parts.append(data)

    def render(self) -> str:
        raw = "".join(self._parts)
        raw = re.sub(r"[ \t]+\n", "\n", raw)
        raw = re.sub(r"\n{3,}", "\n\n", raw)
        return raw.strip()


def extract_pdf_embedded_images(
    file_path: Path, assets_dir: Path, *, max_images: int = 40, min_dimension: int = 80,
    page_start: int | None = None, page_end: int | None = None,
) -> list[dict]:
    """Best-effort bounded PDF figure extraction; malformed figures are isolated.

    ``max_images=0`` means "use the configured budget". Extraction never stops
    scanning early: once the budget is reached it keeps iterating (cheap) so a
    page range still yields figures when the caller asks for a later slice.
    """
    import hashlib
    import io
    import os
    import tempfile
    import warnings
    from PIL import Image

    results: list[dict] = []
    seen: set[str] = set()
    from app.config import settings as _settings
    budget = int(max_images) if max_images > 0 else int(_settings.MATERIAL_MAX_EMBEDDED_IMAGES)
    if budget <= 0:
        return results
    try:
        from pypdf import PdfReader
        reader = PdfReader(str(file_path))
        total_pages = len(reader.pages)
        directory = assets_dir / "pdf_images"
        # Do not follow any pre-existing alias, including the extraction directory.
        if assets_dir.is_symlink() or assets_dir.parent.is_symlink() or directory.is_symlink():
            return results
        start = max(1, int(page_start)) if page_start is not None else 1
        end = min(len(reader.pages), int(page_end)) if page_end is not None else len(reader.pages)
        if end < start:
            return results
        for page_no in range(start - 1, end):
            try:
                page_images = reader.pages[page_no].images
                for idx in range(len(page_images)):
                    if len(results) >= budget:
                        break
                    try:
                        raw = page_images[idx].data
                        digest = hashlib.sha256(raw).hexdigest()
                        if digest in seen:
                            continue
                        with warnings.catch_warnings():
                            warnings.simplefilter("error", Image.DecompressionBombWarning)
                            with Image.open(io.BytesIO(raw)) as image:
                                w, h = image.size
                                if w < min_dimension or h < min_dimension:
                                    continue
                                from app.config import settings
                                if w * h > settings.MAX_IMAGE_PIXELS:
                                    continue
                                image.load()
                                ext = "jpg" if image.format == "JPEG" and image.mode in ("RGB", "L") else "png"
                                directory.mkdir(parents=True, exist_ok=True)
                                rel_path = f"pdf_images/p{page_no+1}_img{idx+1}.{ext}"
                                target = assets_dir / rel_path
                                if target.is_symlink():
                                    continue
                                if ext == "png" and image.mode not in ("RGB", "RGBA", "L", "LA", "P"):
                                    image = image.convert("RGB")
                                tmp_fd, tmp_name = tempfile.mkstemp(
                                    prefix=".img_", suffix=f".{ext}", dir=str(directory),
                                )
                                os.close(tmp_fd)
                                tmp_path = Path(tmp_name)
                                try:
                                    image.save(tmp_path, format="JPEG" if ext == "jpg" else "PNG")
                                    os.replace(tmp_path, target)
                                except BaseException:
                                    tmp_path.unlink(missing_ok=True)
                                    raise
                        seen.add(digest)
                        results.append({"page": page_no+1, "rel_path": rel_path, "width": w, "height": h,
                                        "alt": f"第 {page_no+1} 页插图 {idx+1}"})
                    except Exception:
                        continue
            except Exception:
                continue
    except Exception:
        pass
    return results


def _extract_pdf_chapter_images(file_path, assets_dir, page_start, page_end):
    return extract_pdf_embedded_images(file_path, assets_dir, page_start=page_start,
                                       page_end=page_end, max_images=200)


def extract_pdf_chapter_images_isolated(file_path, assets_dir, page_start, page_end):
    """Bound image decoding just like text parsing, including on cancellation."""
    return run_in_killable_subprocess(_extract_pdf_chapter_images,
                                     (file_path, assets_dir, page_start, page_end), 15.0)


def _extract_pptx(file_path: Path, max_chars: int) -> Optional[str]:
    try:
        with zipfile.ZipFile(file_path, "r") as zf:
            infos = zf.infolist()
            if len(infos) > 3_000 or sum(max(0, int(i.file_size)) for i in infos) > _MAX_ARCHIVE_EXTRACT_BYTES:
                return None
            names = set(zf.namelist())
            slides: list[tuple[int, str]] = []
            for name in names:
                m = _SLIDE_NUM_RE.match(name)
                if m:
                    slides.append((int(m.group(1)), name))
            slides.sort(key=lambda item: item[0])
            if not slides:
                return None

            blocks: list[str] = []
            total = 0
            for slide_no, slide_name in slides:
                if total >= max_chars:
                    break
                xml_bytes = zf.read(slide_name)
                root = ET.fromstring(xml_bytes)
                lines: list[str] = []
                for p_elem in root.iter():
                    if not p_elem.tag.endswith("}p") and p_elem.tag != "p":
                        continue
                    runs = [
                        (t.text or "")
                        for t in p_elem.iter()
                        if (t.tag.endswith("}t") or t.tag == "t") and t.text
                    ]
                    line = "".join(runs).strip()
                    if line:
                        lines.append(line)

                notes_name = f"ppt/notesSlides/notesSlide{slide_no}.xml"
                note_lines: list[str] = []
                if notes_name in names:
                    try:
                        nroot = ET.fromstring(zf.read(notes_name))
                        for p_elem in nroot.iter():
                            if not p_elem.tag.endswith("}p") and p_elem.tag != "p":
                                continue
                            runs = [
                                (t.text or "")
                                for t in p_elem.iter()
                                if (t.tag.endswith("}t") or t.tag == "t") and t.text
                            ]
                            nline = "".join(runs).strip()
                            if nline and nline != str(slide_no):
                                note_lines.append(nline)
                    except Exception:
                        pass

                if not lines and not note_lines:
                    continue
                parts = [f"## 幻灯片 {slide_no}"]
                if lines:
                    parts.append("\n".join(lines))
                if note_lines:
                    parts.append("> 演讲者备注：" + " ".join(note_lines))
                block = "\n\n".join(parts)
                remaining = max_chars - total
                piece = block[:remaining]
                blocks.append(piece)
                total += len(piece)
            return "\n\n".join(blocks) if blocks else None
    except Exception:
        return None


def _extract_epub(file_path: Path, max_chars: int) -> Optional[str]:
    try:
        with zipfile.ZipFile(file_path, "r") as zf:
            infos = zf.infolist()
            if len(infos) > 4_000 or sum(max(0, int(i.file_size)) for i in infos) > _MAX_ARCHIVE_EXTRACT_BYTES:
                return None
            names = set(zf.namelist())
            chapter_paths: list[str] = []
            if "META-INF/container.xml" in names:
                croot = ET.fromstring(zf.read("META-INF/container.xml"))
                opf_path = None
                for elem in croot.iter():
                    if elem.tag.endswith("rootfile") and elem.attrib.get("full-path"):
                        opf_path = elem.attrib["full-path"]
                        break
                if opf_path and opf_path in names:
                    opf_dir = PurePosixPath(opf_path).parent
                    oroot = ET.fromstring(zf.read(opf_path))
                    manifest: dict[str, str] = {}
                    for elem in oroot.iter():
                        if elem.tag.endswith("item") and elem.attrib.get("id") and elem.attrib.get("href"):
                            media = (elem.attrib.get("media-type") or "").lower()
                            href = elem.attrib["href"]
                            if "html" in media or href.lower().endswith((".xhtml", ".html", ".htm")):
                                resolved = str((opf_dir / href)) if str(opf_dir) != "." else href
                                resolved = resolved.lstrip("/")
                                if resolved in names:
                                    manifest[elem.attrib["id"]] = resolved
                    for elem in oroot.iter():
                        if elem.tag.endswith("itemref"):
                            idref = elem.attrib.get("idref")
                            if idref and idref in manifest:
                                chapter_paths.append(manifest[idref])

            if not chapter_paths:
                chapter_paths = sorted(
                    n for n in names
                    if n.lower().endswith((".xhtml", ".html", ".htm"))
                    and not n.lower().startswith("meta-inf/")
                )

            blocks: list[str] = []
            total = 0
            for cpath in chapter_paths:
                if total >= max_chars:
                    break
                try:
                    raw_html = zf.read(cpath).decode("utf-8", errors="replace")
                except Exception:
                    continue
                parser = _XhtmlToMarkdown()
                parser.feed(raw_html)
                text = parser.render()
                if not text:
                    continue
                remaining = max_chars - total
                piece = text[:remaining]
                blocks.append(piece)
                total += len(piece)
            return "\n\n".join(blocks) if blocks else None
    except Exception:
        return None


def _trim_text(value: str, max_chars: int) -> str:
    return value[:max_chars] if max_chars > 0 else value


def _read_text_file(file_path: Path, max_chars: int) -> str:
    with file_path.open("rb") as raw_source:
        prefix = raw_source.read(4)
    if prefix.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")):
        with file_path.open("r", encoding="utf-32", errors="replace") as source:
            return _trim_text(source.read(max_chars + 1), max_chars)
    if prefix.startswith((b"\xff\xfe", b"\xfe\xff")):
        with file_path.open("r", encoding="utf-16", errors="replace") as source:
            return _trim_text(source.read(max_chars + 1), max_chars)
    try:
        with file_path.open("r", encoding="utf-8-sig") as source:
            return _trim_text(source.read(max_chars + 1), max_chars)
    except UnicodeDecodeError:
        # 兼容部分 Windows 中文文本（GB18030 为 GBK/GB2312 超集）
        with file_path.open("r", encoding="gb18030", errors="ignore") as source:
            return _trim_text(source.read(max_chars + 1), max_chars)


def _extract_docx(file_path: Path, max_chars: int) -> Optional[str]:
    try:
        from app.utils.docx_rich_extract import extract_docx_rich

        rich_text, _ = extract_docx_rich(file_path, max_chars=max_chars)
        if rich_text:
            return rich_text
    except Exception:
        pass
    try:
        import docx  # python-docx
        from docx.table import Table
        from docx.text.paragraph import Paragraph
    except Exception:
        return None

    try:
        d = docx.Document(str(file_path))
        blocks: list[str] = []
        total = 0
        body = d.element.body
        for child in body.iterchildren():
            if total >= max_chars:
                break
            tag = child.tag.rsplit("}", 1)[-1] if "}" in child.tag else child.tag
            piece = ""
            if tag == "p":
                para = Paragraph(child, d)
                text = (para.text or "").strip()
                if not text:
                    continue
                style_name = ((para.style.name if para.style else "") or "").strip().lower()
                heading_level = 0
                m = re.match(r"^(?:heading|标题)\s*([1-4])$", style_name)
                if m:
                    heading_level = int(m.group(1))
                piece = f"{'#' * heading_level} {text}" if heading_level else text
            elif tag == "tbl":
                tbl = Table(child, d)
                rows: list[list[str]] = []
                for row in tbl.rows:
                    cells = [
                        re.sub(r"\s+", " ", (cell.text or "").strip()).replace("|", "\\|")
                        for cell in row.cells
                    ]
                    if any(cells):
                        rows.append(cells)
                if not rows:
                    continue
                col_count = max(len(r) for r in rows)
                norm = [r + [""] * (col_count - len(r)) for r in rows]
                md_lines = [
                    "| " + " | ".join(norm[0]) + " |",
                    "| " + " | ".join(["---"] * col_count) + " |",
                ]
                for r in norm[1:]:
                    md_lines.append("| " + " | ".join(r) + " |")
                piece = "\n".join(md_lines)
            if not piece:
                continue
            remaining = max_chars - total
            clipped = piece[:remaining]
            blocks.append(clipped)
            total += len(clipped)
        return "\n\n".join(blocks) if blocks else None
    except Exception:
        return None


_PDF_TABLE_SETTINGS = {"vertical_strategy": "lines", "horizontal_strategy": "lines"}
_PDF_TABLE_MAX_SECONDS = 2.0
_PDF_TABLE_MAX_CELL_CHARS = 1000
_PDF_TABLE_MAX_CELL_LINES = 20
_PDF_TABLE_MAX_PAGE_AREA_RATIO = 0.55
_PDFPLUMBER_MAX_SLOWDOWN = 2.5
_PDFPLUMBER_SAMPLE_PAGES = 10
_PDFPLUMBER_SAMPLE_MIN_SECONDS = 0.2


def _pdf_cell_markdown(value: Any) -> str:
    if value is None:
        return ""
    text = re.sub(r"\s+", " ", str(value)).strip()
    return text.replace("|", "\\|")


def _pdf_tables_gfm(table: Any, rows: list | None = None) -> Optional[str]:
    """Render one pdfplumber ``Table`` as a GFM table.

    Returns ``None`` for anything that is not a regular table (fewer than two
    rows or two columns after dropping empty rows). Cell newlines collapse to a
    single space, pipes are escaped, and empty cells keep their column.
    """
    if rows is None:
        try:
            rows = table.extract()
        except Exception:
            return None
    if not rows:
        return None
    width = max((len(row) for row in rows), default=0)
    if len(rows) < 2 or width < 2:
        return None
    normalized: list[list[str]] = []
    for row in rows:
        cells = [_pdf_cell_markdown(cell) for cell in row]
        cells.extend([""] * (width - len(cells)))
        normalized.append(cells)
    normalized = [row for row in normalized if any(cell for cell in row)]
    if len(normalized) < 2:
        return None
    lines = [
        "| " + " | ".join(normalized[0]) + " |",
        "| " + " | ".join(["---"] * width) + " |",
    ]
    for row in normalized[1:]:
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines)


def _pdf_table_is_regular(table: Any, rows: list, page: Any) -> bool:
    """Reject page-wide layout frames so only real data tables become GFM."""
    if len(rows) < 2:
        return False
    width = max(len(row) for row in rows)
    if width < 2:
        return False
    x0, top, x1, bottom = table.bbox
    area_ratio = (x1 - x0) * (bottom - top) / max(1.0, float(page.width * page.height))
    if area_ratio >= _PDF_TABLE_MAX_PAGE_AREA_RATIO:
        return False
    populated_rows = sum(
        1 for row in rows if sum(1 for cell in row if cell and str(cell).strip()) >= 2
    )
    if populated_rows < 2:
        return False
    for row in rows:
        for cell in row:
            if cell is None:
                continue
            text = str(cell)
            if len(text) > _PDF_TABLE_MAX_CELL_CHARS or text.count("\n") > _PDF_TABLE_MAX_CELL_LINES:
                return False
    return True


def _pdf_page_tables(page: Any) -> list[tuple[str, tuple]]:
    """Return ``(gfm, bbox)`` for each regular table found on a pdfplumber page."""
    collected: list[tuple[str, tuple]] = []
    tables = page.find_tables(table_settings=_PDF_TABLE_SETTINGS)
    for table in tables:
        # Reject page-wide layout frames before the costly cell extraction.
        try:
            x0, top, x1, bottom = table.bbox
            area_ratio = (x1 - x0) * (bottom - top) / max(1.0, float(page.width * page.height))
        except Exception:
            continue
        if area_ratio >= _PDF_TABLE_MAX_PAGE_AREA_RATIO:
            continue
        try:
            rows = table.extract()
        except Exception:
            continue
        if not rows or not _pdf_table_is_regular(table, rows, page):
            continue
        gfm = _pdf_tables_gfm(table, rows)
        if not gfm:
            continue
        collected.append((gfm, tuple(table.bbox)))
    return collected


def _pdf_page_text_without_tables(page: Any, table_bboxes: list[tuple]) -> str:
    """Extract page text excluding the vertical bands occupied by tables."""
    try:
        if not table_bboxes:
            return page.extract_text() or ""
        height = float(page.height)
        bands: list[tuple[float, float]] = []
        cursor = 0.0
        for _x0, top, _x1, bottom in sorted(table_bboxes, key=lambda box: box[1]):
            top = max(0.0, min(height, float(top)))
            bottom = max(0.0, min(height, float(bottom)))
            if top > cursor:
                bands.append((cursor, top))
            cursor = max(cursor, bottom)
        if cursor < height:
            bands.append((cursor, height))
        parts: list[str] = []
        for top, bottom in bands:
            if bottom - top < 1:
                continue
            try:
                text = (page.crop((0, top, page.width, bottom)).extract_text() or "").strip()
            except Exception:
                text = ""
            if text:
                parts.append(text)
        return "\n".join(parts)
    except Exception:
        try:
            return page.extract_text() or ""
        except Exception:
            return ""


def _warn_reading_order_once(exc: BaseException) -> None:
    global _READING_ORDER_WARNING_EMITTED
    if _READING_ORDER_WARNING_EMITTED:
        return
    _READING_ORDER_WARNING_EMITTED = True
    logger.warning("PDF reading order unavailable, falling back to pypdf order: %s", exc)


def _open_pdfium_document(file_path: Path):
    """Open the PDF with pypdfium2 once, or ``None`` when reading order is off."""
    if not reading_order_enabled():
        return None
    try:
        import pypdfium2 as pdfium

        return pdfium.PdfDocument(str(file_path))
    except Exception as exc:
        _warn_reading_order_once(exc)
        return None


_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")


def _sanitize_extracted_text(text: str) -> str:
    """Replace font-subset control glyphs with spaces (falls back to pypdf too)."""
    if not text:
        return text
    return _CONTROL_CHARS_RE.sub(" ", text)


def _ordered_pdf_page_text(document, page_index: int) -> Optional[str]:
    if document is None:
        return None
    try:
        return _pdf_ordered_text(document[page_index])
    except Exception as exc:
        _warn_reading_order_once(exc)
        return None


def _extract_pdf_text_pypdf(file_path: Path, max_chars: int) -> Optional[str]:
    try:
        from pypdf import PdfReader

        reader = PdfReader(str(file_path))
        ordered_document = _open_pdfium_document(file_path)
        texts: list[str] = []
        total = 0
        try:
            for page_no, page in enumerate(reader.pages, start=1):
                ordered = _ordered_pdf_page_text(ordered_document, page_no - 1)
                t = ordered if ordered is not None else (page.extract_text() or "")
                t = _sanitize_extracted_text(t)
                if t.strip():
                    remaining = max_chars - total
                    if remaining <= 0:
                        break
                    marked = f"[第 {page_no} 页]\n{t.strip()}"
                    piece = marked[:remaining]
                    texts.append(piece)
                    total += len(piece)
        finally:
            if ordered_document is not None:
                try:
                    ordered_document.close()
                except Exception:
                    pass
        return "\n\n".join(texts) if texts else None
    except Exception:
        return None


def _extract_pdf_text_pdfplumber(file_path: Path, max_chars: int, pdfplumber: Any) -> Optional[str]:
    pypdf_pages = None
    try:
        from pypdf import PdfReader

        pypdf_pages = PdfReader(str(file_path)).pages
    except Exception:
        pypdf_pages = None

    texts: list[str] = []
    total = 0
    ordered_document = _open_pdfium_document(file_path)
    try:
        with pdfplumber.open(str(file_path)) as pdf:
            for page_no, page in enumerate(pdf.pages, start=1):
                table_started = time.monotonic()
                gfm_blocks: list[str] = []
                table_bboxes: list[tuple] = []
                try:
                    for gfm, bbox in _pdf_page_tables(page):
                        gfm_blocks.append(gfm)
                        table_bboxes.append(bbox)
                except Exception:
                    gfm_blocks = []
                    table_bboxes = []
                if time.monotonic() - table_started > _PDF_TABLE_MAX_SECONDS:
                    gfm_blocks = []
                    table_bboxes = []

                body = ""
                if not table_bboxes:
                    ordered = _ordered_pdf_page_text(ordered_document, page_no - 1)
                    if ordered is not None:
                        body = ordered.strip()
                if not body and not table_bboxes and pypdf_pages is not None and page_no <= len(pypdf_pages):
                    try:
                        body = (pypdf_pages[page_no - 1].extract_text() or "").strip()
                    except Exception:
                        body = ""
                if not body:
                    body = _pdf_page_text_without_tables(page, table_bboxes).strip()
                if not body and not gfm_blocks and pypdf_pages is not None and page_no <= len(pypdf_pages):
                    try:
                        body = (pypdf_pages[page_no - 1].extract_text() or "").strip()
                    except Exception:
                        body = ""
                if not body and not gfm_blocks:
                    continue
                body = _sanitize_extracted_text(body)

                remaining = max_chars - total
                if remaining <= 0:
                    break
                parts = [f"[第 {page_no} 页]\n{body}" if body else f"[第 {page_no} 页]"]
                for index, gfm in enumerate(gfm_blocks, start=1):
                    parts.append(f"[表格 {index}]\n{gfm}")
                marked = "\n\n".join(parts)
                piece = marked[:remaining]
                texts.append(piece)
                total += len(piece)
    finally:
        if ordered_document is not None:
            try:
                ordered_document.close()
            except Exception:
                pass
    return "\n\n".join(texts) if texts else None


def _pdfplumber_is_affordable(file_path: Path, pdfplumber: Any, reader: Any) -> bool:
    """Sample a few pages and skip pdfplumber's slower text pass when it would blow up runtime.

    pdfplumber re-parses the page objects that pypdf already walked, so on
    some vector-heavy PDFs it can be several times slower. When the sample
    says so, callers fall back to the pypdf-only path instead of regressing
    parse time beyond the agreed budget.
    """
    try:
        total_pages = len(reader.pages)
        if total_pages <= 0:
            return False
        step = max(1, total_pages // _PDFPLUMBER_SAMPLE_PAGES)
        indices = list(range(0, total_pages, step))[:_PDFPLUMBER_SAMPLE_PAGES]

        pypdf_elapsed = 0.0
        for index in indices:
            started = time.monotonic()
            try:
                reader.pages[index].extract_text()
            except Exception:
                pass
            pypdf_elapsed += time.monotonic() - started

        pdfplumber_elapsed = 0.0
        with pdfplumber.open(str(file_path)) as pdf:
            for index in indices:
                if index >= len(pdf.pages):
                    continue
                started = time.monotonic()
                try:
                    pdf.pages[index].extract_text()
                except Exception:
                    pass
                pdfplumber_elapsed += time.monotonic() - started

        if pdfplumber_elapsed < _PDFPLUMBER_SAMPLE_MIN_SECONDS:
            return True
        return pdfplumber_elapsed <= max(pypdf_elapsed, 1e-6) * _PDFPLUMBER_MAX_SLOWDOWN
    except Exception:
        return False


def _extract_pdf_text(file_path: Path, max_chars: int) -> Optional[str]:
    try:
        import pdfplumber
    except Exception:
        pdfplumber = None
    if pdfplumber is not None:
        try:
            from pypdf import PdfReader

            reader = PdfReader(str(file_path))
            if _pdfplumber_is_affordable(file_path, pdfplumber, reader):
                return _extract_pdf_text_pdfplumber(file_path, max_chars, pdfplumber)
        except Exception:
            pass
    return _extract_pdf_text_pypdf(file_path, max_chars)


def extract_text(file_path: Path, max_chars: int = 2_000_000) -> Optional[str]:
    ext = file_path.suffix.lower()

    if ext in {".html", ".htm"}:
        raw_html = _read_text_file(file_path, max_chars * 2)
        if not raw_html.strip():
            return None
        parser = _XhtmlToMarkdown()
        parser.feed(raw_html)
        rendered = parser.render()
        return _trim_text(rendered, max_chars) if rendered else None

    if ext in TEXT_LIKE_EXTENSIONS:
        return _read_text_file(file_path, max_chars)

    if ext == ".pdf":
        return _extract_pdf_text(file_path, max_chars)

    if ext == ".docx":
        return _extract_docx(file_path, max_chars)

    if ext == ".pptx":
        return _extract_pptx(file_path, max_chars)

    if ext == ".epub":
        return _extract_epub(file_path, max_chars)

    # 其他格式暂不处理
    return None


def _isolated_call_worker(connection, function: Callable[..., Any], args: tuple) -> None:
    try:
        result = ("ok", function(*args))
    except BaseException as exc:  # a crashed child must still answer its parent
        result = ("error", type(exc).__name__)
    try:
        connection.send(result)
    finally:
        connection.close()


def run_in_killable_subprocess(function: Callable[..., Any], args: tuple, timeout_seconds: float) -> Any:
    """Run a picklable ``function(*args)`` in a child process killed on timeout.

    A timed-out thread keeps parsing and competing for the GIL with the event
    loop; a child process can actually be terminated. Blocking: call it from a
    worker thread. Frozen desktop builds need ``multiprocessing.freeze_support``.
    """
    context = multiprocessing.get_context("spawn")
    receiver, sender = context.Pipe(duplex=False)
    process = context.Process(target=_isolated_call_worker, args=(sender, function, args), daemon=True)
    process.start()
    sender.close()
    try:
        if not receiver.poll(timeout_seconds):
            raise TimeoutError(f"subprocess exceeded {timeout_seconds:g}s")
        status, payload = receiver.recv()
    except EOFError:
        raise RuntimeError("subprocess exited without a result") from None
    finally:
        receiver.close()
        if process.is_alive():
            process.kill()
        process.join(timeout=5)
    if status != "ok":
        raise RuntimeError(f"subprocess failed: {payload}")
    return payload


def extract_text_isolated(file_path: Path, max_chars: int, timeout_seconds: float) -> Optional[str]:
    """Extract text under a hard deadline; raises ``TimeoutError`` when exceeded."""
    if file_path.suffix.lower() in _IN_PROCESS_EXTENSIONS:
        return extract_text(file_path, max_chars)
    return run_in_killable_subprocess(extract_text, (file_path, max_chars), timeout_seconds)


_TOC_LINE_RE = re.compile(
    r"^\s*((?:第[一二三四五六七八九十百零\d]+[章节篇部分]|Chapter\s+(?:\d+|[IVXLCDM]+)|[1-9]\d?(?:\.\d+){0,2})[^\n]{0,90}?)\s*(?:\.{2,}|·{2,}|…+|\s{2,})\s*(\d{1,5})\s*$",
    re.IGNORECASE,
)
_SUB_HEADING_RE = re.compile(
    r"^\s*(?:#{2,4}\s+(.+?)\s*#*|((?:第[一二三四五六七八九十百零\d]+节|[1-9]\d?\.[1-9]\d?(?:\.\d+)?\.?)\s+[^\n]{2,80}))\s*$"
)


def _flatten_pdf_outline_items(reader: Any, outline: Any, level: int = 1, max_level: int = 2) -> list[tuple[str, int, int]]:
    items: list[tuple[str, int, int]] = []
    if not isinstance(outline, list):
        return items
    for entry in outline:
        if isinstance(entry, list):
            if level < max_level:
                items.extend(_flatten_pdf_outline_items(reader, entry, level + 1, max_level))
            continue
        if level > max_level:
            continue
        title = str(getattr(entry, "title", "") or (entry.get("/Title") if isinstance(entry, dict) else "")).strip()
        title = " ".join(title.split())
        if not title:
            continue
        try:
            page_idx = reader.get_destination_page_number(entry)
        except Exception:
            continue
        if page_idx is not None and int(page_idx) >= 0:
            items.append((title[:180], level, int(page_idx) + 1))
    return items


def _assign_page_ranges(raw_entries: list[tuple[str, int, int]], page_count: int, max_chapters: int) -> list[dict[str, Any]]:
    """Assign 1-based inclusive [page_start, page_end] to hierarchical TOC entries."""
    if not raw_entries or page_count <= 0:
        return []
    # Keep entries in ascending page order without exact duplicates on same title+page.
    deduped: list[tuple[str, int, int]] = []
    seen: set[tuple[str, int]] = set()
    for title, level, p_start in raw_entries:
        clamped = max(1, min(page_count, int(p_start)))
        key = (title.casefold(), clamped)
        if key in seen:
            continue
        seen.add(key)
        deduped.append((title, level, clamped))
        if len(deduped) >= max_chapters:
            break

    # Compute top-level end boundaries first so children never spill into the next chapter.
    top_indices = [i for i, (_, lvl, _) in enumerate(deduped) if lvl == 1]
    top_end: dict[int, int] = {}
    for pos, idx in enumerate(top_indices):
        p_start = deduped[idx][2]
        if pos + 1 < len(top_indices):
            next_start = deduped[top_indices[pos + 1]][2]
            p_end = max(p_start, next_start - 1 if next_start > p_start else p_start)
        else:
            p_end = page_count
        top_end[idx] = min(page_count, p_end)

    entries: list[dict[str, Any]] = []
    current_parent_end = page_count
    for idx, (title, level, p_start) in enumerate(deduped):
        if level == 1:
            p_end = top_end.get(idx, page_count)
            current_parent_end = p_end
        else:
            next_start = deduped[idx + 1][2] if idx + 1 < len(deduped) else current_parent_end + 1
            candidate_end = next_start - 1 if next_start > p_start else p_start
            p_end = max(p_start, min(current_parent_end, candidate_end))
        entries.append({
            "title": title,
            "level": level,
            "page_start": p_start,
            "page_end": min(page_count, max(p_start, p_end)),
        })
    return entries


_NUMBERED_SECTION_RE = re.compile(
    r"^\s*([1-9]\d?)[.)]\s+([A-Z][A-Za-z0-9&/\- ]{2,78})\s*$"
)
_REFERENCES_HEADING_RE = re.compile(r"^(?:References|Bibliography|参\s*考\s*文\s*献)$", re.I)
_ACK_HEADING_RE = re.compile(r"^(?:Acknowledg(?:e)?ments?|致\s*谢)$", re.I)
_ABSTRACT_HEADING_RE = re.compile(r"^Abstract$", re.I)


def _pdf_section_heading_entries(page_texts: list[str]) -> list[tuple[str, int, int]]:
    """Detect numbered paper headings (``1. Introduction``) as a chapter skeleton.

    Textbook TOC lines carry page numbers; scientific papers instead put bare
    numbered headings in the body.  Only accept a strictly consecutive 1..N
    sequence (at least 3 headings), so reference-list numbering or a random
    sentence starting with a number cannot turn into chapters.
    """
    entries: list[tuple[str, int, int]] = []
    expected = 1
    for page_idx, page_text in enumerate(page_texts):
        if not page_text:
            continue
        page_no = page_idx + 1
        for raw_line in page_text.splitlines():
            line = " ".join(raw_line.strip().split())
            if not line:
                continue
            match = _NUMBERED_SECTION_RE.match(line)
            if match and int(match.group(1)) == expected:
                title = f"{match.group(1)}. {match.group(2).strip()}"
                entries.append((title[:180], 1, page_no))
                expected += 1
                break
    if len(entries) < 3:
        return []

    if page_texts and any(_ABSTRACT_HEADING_RE.match(line.strip()) for line in (page_texts[0] or "").splitlines()):
        entries.insert(0, ("Abstract", 1, 1))

    last_section_page = entries[-1][2]
    for page_idx, page_text in enumerate(page_texts):
        if not page_text:
            continue
        page_no = page_idx + 1
        if page_no < last_section_page:
            continue
        lines = [line.strip() for line in page_text.splitlines() if line.strip()]
        for target_re, canonical in ((_ACK_HEADING_RE, "Acknowledgements"), (_REFERENCES_HEADING_RE, "References")):
            if any(e[0] == canonical for e in entries):
                continue
            if any(target_re.match(line) for line in lines):
                entries.append((canonical, 1, page_no))
    entries.sort(key=lambda row: (row[2], 0 if row[0] == "Abstract" else 1))
    return entries


def extract_pdf_toc_fast(
    file_path: Path,
    max_toc_scan_pages: int = 15,
    max_chapters: int = 80,
) -> dict[str, Any]:
    """Fast O(TOC) PDF chapter skeleton extractor that never parses an entire 500+ page book.

    Priority:
      1. Built-in PDF bookmarks (``reader.outline``) — sub-second even on 100MB+ PDFs.
      2. First ``max_toc_scan_pages`` pages text-based TOC scan.
      3. Deterministic 25-page chunks so bookmarkless large PDFs still open immediately.
    Also probes up to 5 early pages to detect image-only scanned PDFs.
    """
    from pypdf import PdfReader

    reader = PdfReader(str(file_path))
    page_count = len(reader.pages)
    if page_count <= 0:
        return {"entries": [], "page_count": 0, "source": "none", "is_scanned": False, "sample_text": ""}

    # 1. Probe up to 5 sample pages for text-layer presence & opening preview.
    probe_indices: list[int] = []
    for candidate in (0, 1, 2, 4, 9, page_count // 2):
        if 0 <= candidate < page_count and candidate not in probe_indices:
            probe_indices.append(candidate)
        if len(probe_indices) >= 5:
            break

    probe_texts: dict[int, str] = {}
    total_non_ws = 0
    for idx in probe_indices:
        try:
            txt = (reader.pages[idx].extract_text() or "").strip()
        except Exception:
            txt = ""
        probe_texts[idx] = txt
        total_non_ws += len(re.sub(r"\s+", "", txt))

    is_scanned = total_non_ws < 30

    # 2. Try built-in PDF bookmarks first (never extracts all pages).
    bookmark_raw: list[tuple[str, int, int]] = []
    try:
        outline = reader.outline
        if outline:
            bookmark_raw = _flatten_pdf_outline_items(reader, outline, level=1, max_level=2)
    except Exception:
        bookmark_raw = []

    entries: list[dict[str, Any]] = []
    source = "none"
    if bookmark_raw:
        entries = _assign_page_ranges(bookmark_raw, page_count, max_chapters)
        source = "pdf_bookmarks"

    # 3. Bookmarkless fallback: scan ONLY the first `max_toc_scan_pages` pages for TOC lines.
    toc_scan_texts: list[str] = []
    if not entries and not is_scanned:
        scan_limit = min(page_count, max_toc_scan_pages)
        parsed_toc: list[tuple[str, int, int]] = []
        for idx in range(scan_limit):
            txt = probe_texts.get(idx)
            if txt is None:
                try:
                    txt = (reader.pages[idx].extract_text() or "").strip()
                except Exception:
                    txt = ""
            if txt:
                toc_scan_texts.append(f"[第 {idx + 1} 页]\n{txt}")
                for line in txt.splitlines():
                    m = _TOC_LINE_RE.match(line.strip())
                    if not m:
                        continue
                    title = " ".join(m.group(1).strip().split())
                    try:
                        p_num = int(m.group(2))
                    except ValueError:
                        continue
                    if 1 <= p_num <= page_count and len(title) >= 2:
                        lvl = 2 if re.match(r"^\d+\.\d+", title) else 1
                        parsed_toc.append((title[:180], lvl, p_num))
        # Filter to a monotonically non-decreasing sequence of at least 3 TOC rows.
        monotonic: list[tuple[str, int, int]] = []
        last_p = 0
        for row in parsed_toc:
            if row[2] >= last_p:
                monotonic.append(row)
                last_p = row[2]
        if len(monotonic) >= 3:
            entries = _assign_page_ranges(monotonic, page_count, max_chapters)
            source = "pdf_toc_scan"

    # 3b. Bookmarkless paper with body headings such as "1. Introduction".
    # Only scan bounded papers (<= 60 pages) to keep 500-page books fast.
    section_raw: list[tuple[str, int, int]] = []
    if not entries and not is_scanned and page_count <= 60:
        section_texts: list[str] = []
        for idx in range(page_count):
            txt = probe_texts.get(idx)
            if txt is None:
                try:
                    txt = (reader.pages[idx].extract_text() or "").strip()
                except Exception:
                    txt = ""
            section_texts.append(txt)
        section_raw = _pdf_section_heading_entries(section_texts)
        if section_raw:
            entries = _assign_page_ranges(section_raw, page_count, max_chapters)
            source = "pdf_section_headings"

    # 4. Final fallback for bookmarkless / scanned large PDFs: clean ~25-page sections.
    if not entries and page_count >= 1:
        chunk_pages = 25 if page_count > 30 else page_count
        part = 1
        start = 1
        while start <= page_count and len(entries) < max_chapters:
            end = min(page_count, start + chunk_pages - 1)
            entries.append({
                "title": f"第 {part} 部分（第 {start}–{end} 页）" if page_count > chunk_pages else f"全文（第 1–{page_count} 页）",
                "level": 1,
                "page_start": start,
                "page_end": end,
            })
            start = end + 1
            part += 1
        source = "pdf_scanned" if is_scanned else "pdf_page_chunks"

    # Assemble a lightweight preview text (<= 6,000 chars) for quick browsing & AI routing.
    preview_parts: list[str] = []
    if entries:
        toc_lines = [
            f"{'  ' if e['level'] > 1 else ''}- {e['title']} (P.{e['page_start']}-{e['page_end']})"
            for e in entries[:50]
        ]
        preview_parts.append("## 目录骨架\n" + "\n".join(toc_lines))
    if toc_scan_texts:
        preview_parts.append("\n\n".join(toc_scan_texts[:3]))
    else:
        for idx in sorted(probe_texts)[:3]:
            if probe_texts[idx]:
                preview_parts.append(f"[第 {idx + 1} 页]\n{probe_texts[idx][:1600]}")
    sample_text = "\n\n".join(part for part in preview_parts if part.strip())[:6000]

    return {
        "entries": entries,
        "page_count": page_count,
        "source": source,
        "is_scanned": is_scanned,
        "sample_text": sample_text,
    }


def extract_pdf_toc_fast_isolated(
    file_path: Path,
    max_toc_scan_pages: int = 15,
    max_chapters: int = 80,
    timeout_seconds: float = 12.0,
) -> dict[str, Any]:
    """Run ``extract_pdf_toc_fast`` in a killable child process with a strict deadline."""
    return run_in_killable_subprocess(
        extract_pdf_toc_fast,
        (file_path, max_toc_scan_pages, max_chapters),
        timeout_seconds,
    )


def extract_pdf_page_range(
    file_path: Path,
    page_start: int,
    page_end: int,
    max_chars: int = 180_000,
) -> str:
    """Extract text ONLY from the inclusive 1-based page range [page_start, page_end]."""
    from pypdf import PdfReader

    reader = PdfReader(str(file_path))
    total_pages = len(reader.pages)
    if total_pages <= 0:
        return ""
    start = max(1, min(total_pages, int(page_start)))
    end = max(start, min(total_pages, int(page_end)))

    blocks: list[str] = []
    total = 0
    ordered_document = _open_pdfium_document(file_path)
    try:
        for page_no in range(start, end + 1):
            ordered = _ordered_pdf_page_text(ordered_document, page_no - 1)
            if ordered is not None:
                raw = ordered.strip()
            else:
                try:
                    raw = (reader.pages[page_no - 1].extract_text() or "").strip()
                except Exception:
                    raw = ""
            if not raw:
                continue
            remaining = max_chars - total
            if remaining <= 0:
                break
            marked = f"[第 {page_no} 页]\n{raw}"
            piece = marked[:remaining]
            blocks.append(piece)
            total += len(piece)
    finally:
        if ordered_document is not None:
            try:
                ordered_document.close()
            except Exception:
                pass
    return "\n\n".join(blocks)


def extract_pdf_page_range_isolated(
    file_path: Path,
    page_start: int,
    page_end: int,
    max_chars: int = 180_000,
    timeout_seconds: float = 15.0,
) -> str:
    """Extract a PDF page range inside a bounded killable child process."""
    return run_in_killable_subprocess(
        extract_pdf_page_range,
        (file_path, page_start, page_end, max_chars),
        timeout_seconds,
    )


def split_long_chapter_sections(
    content: str,
    *,
    threshold: int = 25_000,
    max_sections: int = 12,
) -> list[dict[str, Any]]:
    """Auto-split an oversized chapter (> threshold chars) into focused child sub-sections."""
    text = (content or "").strip()
    if len(text) <= threshold:
        return []

    # First try detecting sub-headings inside the chapter text.
    hits: list[tuple[int, str]] = []
    cursor = 0
    for line in text.splitlines(keepends=True):
        m = _SUB_HEADING_RE.match(line.rstrip("\r\n"))
        if m:
            title = (m.group(1) or m.group(2) or "").strip()
            if title and (not hits or cursor - hits[-1][0] >= 1800):
                hits.append((cursor, title[:120]))
        cursor += len(line)

    sections: list[dict[str, Any]] = []
    if len(hits) >= 2:
        # Merge adjacent headings if there are more than max_sections.
        if len(hits) > max_sections:
            step = max(1, len(hits) // max_sections)
            hits = hits[::step][:max_sections]
        for idx, (start, title) in enumerate(hits):
            end = hits[idx + 1][0] if idx + 1 < len(hits) else len(text)
            body = text[start:end].strip()
            if not body:
                continue
            pages = extract_page_numbers(body, limit=500)
            sections.append({
                "title": title,
                "content": body,
                "page_start": min(pages) if pages else None,
                "page_end": max(pages) if pages else None,
            })
        if len(sections) >= 2:
            return sections

    # Fallback: split cleanly on [第 N 页] boundaries or paragraphs into ~18,000-char parts.
    target_parts = min(max_sections, max(2, (len(text) + 17_999) // 18_000))
    chunk_size = max(4_000, len(text) // target_parts)
    pos = 0
    part_no = 1
    while pos < len(text) and part_no <= max_sections:
        if part_no == max_sections or pos + chunk_size >= len(text):
            end = len(text)
        else:
            # Prefer snapping to a page marker or double newline near target boundary.
            window_start = pos + int(chunk_size * 0.75)
            window_end = min(len(text), pos + int(chunk_size * 1.25))
            page_match = _PAGE_MARKER_RE.search(text, window_start, window_end)
            if page_match:
                end = page_match.start()
            else:
                para = text.find("\n\n", window_start, window_end)
                end = para + 2 if para >= 0 else min(len(text), pos + chunk_size)
        body = text[pos:end].strip()
        if body:
            pages = extract_page_numbers(body, limit=500)
            p_start = min(pages) if pages else None
            p_end = max(pages) if pages else None
            suffix = f"（P.{p_start}-{p_end}）" if p_start and p_end else ""
            sections.append({
                "title": f"第 {part_no} 小节{suffix}",
                "content": body,
                "page_start": p_start,
                "page_end": p_end,
            })
            part_no += 1
        pos = end
    return sections if len(sections) >= 2 else []

