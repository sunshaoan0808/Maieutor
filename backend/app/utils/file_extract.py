"""文件内容提取（用于预览/后续切分）。"""

from __future__ import annotations

from html.parser import HTMLParser
import multiprocessing
from pathlib import Path, PurePosixPath
import re
from typing import Any, Callable, Optional
import xml.etree.ElementTree as ET
import zipfile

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
    file_path: Path, assets_dir: Path, *, max_images: int = 0, min_dimension: int = 80,
    page_from: int = 1, page_to: int | None = None,
) -> list[dict]:
    """Best-effort bounded PDF figure extraction; malformed figures are isolated.

    ``max_images=0`` means "use the configured budget". Extraction never stops
    scanning early: once the budget is reached it keeps iterating (cheap) so a
    page range still yields figures when the caller asks for a later slice.
    """
    import hashlib
    import io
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
        first = max(1, int(page_from or 1)) - 1
        last = total_pages if page_to is None else min(total_pages, int(page_to))
        directory = assets_dir / "pdf_images"
        # Do not follow any pre-existing alias, including the extraction directory.
        if assets_dir.is_symlink() or assets_dir.parent.is_symlink() or directory.is_symlink():
            return results
        for page_no in range(first, last):
            if len(results) >= budget:
                break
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
                                image.save(target, format="JPEG" if ext == "jpg" else "PNG")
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
        try:
            from pypdf import PdfReader
        except Exception:
            return None

        try:
            reader = PdfReader(str(file_path))
            texts: list[str] = []
            total = 0
            for page_no, page in enumerate(reader.pages, start=1):
                t = page.extract_text() or ""
                if t.strip():
                    remaining = max_chars - total
                    if remaining <= 0:
                        break
                    marked = f"[第 {page_no} 页]\n{t.strip()}"
                    piece = marked[:remaining]
                    texts.append(piece)
                    total += len(piece)
            return "\n\n".join(texts) if texts else None
        except Exception:
            return None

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
