"""Minimal real-PDF fixture shared by material tests (pypdf only, no network)."""
from __future__ import annotations

from pathlib import Path

from pypdf import PdfWriter


def _create_text_pdf_with_bookmarks(path: Path, page_texts: list[str], bookmarks: list[tuple[str, int]]) -> None:
    """Create a real valid PDF with selectable text streams and bookmarks using pypdf only."""
    writer = PdfWriter()
    for text in page_texts:
        page = writer.add_blank_page(width=612, height=792)
        if text:
            from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

            escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            stream = DecodedStreamObject()
            stream.set_data(f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode("latin-1", errors="replace"))
            font_dict = DictionaryObject({
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            })
            page[NameObject("/Resources")] = DictionaryObject({
                NameObject("/Font"): DictionaryObject({NameObject("/F1"): font_dict})
            })
            page[NameObject("/Contents")] = writer._add_object(stream)
    for title, page_index_zero_based in bookmarks:
        writer.add_outline_item(title, page_index_zero_based)
    with path.open("wb") as handle:
        writer.write(handle)
