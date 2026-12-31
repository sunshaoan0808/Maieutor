"""PDF table extraction: GFM formatting, de-duplication, and real textbook pages."""
from __future__ import annotations

from pathlib import Path

import pytest

from app.utils.file_extract import (
    _pdf_page_tables,
    _pdf_page_text_without_tables,
    _pdf_tables_gfm,
    extract_text,
)

REAL_TEXTBOOK = Path(
    "/var/lib/docker/volumes/maieutor_uploads/_data/2e94687652db4279abeca20c8ef8cfc5.pdf"
)


class _MockTable:
    def __init__(self, rows):
        self._rows = rows

    def extract(self):
        return self._rows


def _make_grid_pdf(path: Path) -> None:
    """Draw a real 3x3 ruled table (Helvetica) using only pypdf."""
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    x0, y0, cw, rh = 72, 600, 100, 30
    ops = ["0.7 w"]
    for row in range(4):
        y = y0 + row * rh
        ops.append(f"{x0} {y:.2f} m {x0 + 3 * cw} {y:.2f} l S")
    for col in range(4):
        x = x0 + col * cw
        ops.append(f"{x:.2f} {y0} m {x:.2f} {y0 + 3 * rh:.2f} l S")
    rows = [
        ["Name", "Qty", "Price"],
        ["Alpha-01", "1", "10"],
        ["Beta-02", "2", "20"],
    ]
    ops.append("BT /F1 10 Tf")
    for row_index, row in enumerate(rows):
        y = y0 + 3 * rh - rh + 8 - row_index * rh
        for col_index, value in enumerate(row):
            x = x0 + col_index * cw + 6
            escaped = value.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            ops.append(f"1 0 0 1 {x:.2f} {y:.2f} Tm ({escaped}) Tj")
    ops.append("ET")
    stream = DecodedStreamObject()
    stream.set_data("\n".join(ops).encode("latin-1"))
    font = DictionaryObject({
        NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica"),
    })
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})
    })
    page[NameObject("/Contents")] = writer._add_object(stream)
    with path.open("wb") as handle:
        writer.write(handle)


def test_pdf_tables_gfm_formats_cells_and_escapes_pipes():
    table = _MockTable([
        ["A", "B", "C"],
        ["1", "x\ny", "a|b"],
        [None, "", "z"],
    ])
    assert _pdf_tables_gfm(table) == (
        "| A | B | C |\n"
        "| --- | --- | --- |\n"
        "| 1 | x y | a\\|b |\n"
        "|  |  | z |"
    )


def test_pdf_tables_gfm_skips_single_row_or_column():
    assert _pdf_tables_gfm(_MockTable([["A", "B"]])) is None
    assert _pdf_tables_gfm(_MockTable([["A"], ["B"]])) is None
    assert _pdf_tables_gfm(_MockTable([[]])) is None


def test_extract_text_renders_table_and_removes_duplicate_rows(tmp_path):
    pdf_path = tmp_path / "table.pdf"
    _make_grid_pdf(pdf_path)

    text = extract_text(pdf_path)
    assert text is not None
    assert text.startswith("[第 1 页]")
    assert "[表格 1]" in text
    assert "| Name | Qty | Price |" in text
    assert "| --- | --- | --- |" in text
    assert "| Alpha-01 | 1 | 10 |" in text
    assert text.count("Alpha-01") == 1


def test_real_textbook_table_is_rendered_and_not_duplicated():
    if not REAL_TEXTBOOK.exists():
        pytest.skip("real textbook sample not available")

    import pdfplumber

    with pdfplumber.open(str(REAL_TEXTBOOK)) as pdf:
        page = pdf.pages[56]
        tables = _pdf_page_tables(page)
        assert tables, "expected at least one regular table on textbook page 57"
        gfm, bbox = next(
            (item for item in tables if "工艺特性" in item[0]),
            tables[0],
        )
        assert "| --- |" in gfm
        assert gfm.count("\n") >= 2

        body = _pdf_page_text_without_tables(page, [bbox])
        marker = "避免物理接触"
        assert marker in gfm
        assert marker not in body
