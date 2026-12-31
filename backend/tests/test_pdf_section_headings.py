from app.utils.file_extract import _assign_page_ranges, _pdf_section_heading_entries


def test_paper_numbered_headings_become_chapter_skeleton():
    pages = [
        "Impact of gold thickness\nAbstract\nText.",
        "1. Introduction\nBody text.",
        "2. Materials and Methods\nBody text.",
        "3. Results and Discussion\nBody text.",
        "4. Conclusions\nBody text.",
        "Acknowledgements\nThanks.",
        "References\n1. Some Author, Paper Title, 2020.",
    ]
    raw = _pdf_section_heading_entries(pages)
    entries = _assign_page_ranges(raw, len(pages), 80)
    assert [e["title"] for e in entries] == [
        "Abstract",
        "1. Introduction",
        "2. Materials and Methods",
        "3. Results and Discussion",
        "4. Conclusions",
        "Acknowledgements",
        "References",
    ]
    assert entries[0]["page_start"] == 1 and entries[1]["page_start"] == 2
    assert entries[-1]["page_start"] == 7


def test_reference_numbering_is_not_mistaken_for_sections():
    pages = [
        "Abstract\nText.",
        "1. Some reference entry, 2020.",
        "2. Another reference entry, 2021.",
        "3. Third reference entry, 2022.",
    ]
    assert _pdf_section_heading_entries(pages) == []


def test_two_numbered_headings_are_not_enough():
    pages = ["1. Introduction\nText.", "2. Methods\nText."]
    assert _pdf_section_heading_entries(pages) == []
