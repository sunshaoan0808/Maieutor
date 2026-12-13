from app.services.retrieval_router import (
    RetrievalHit,
    _apply_page_metadata,
    extract_citation_pages,
    parse_page_span,
    validate_citation_pages,
)


def test_parse_page_span_single_page():
    assert parse_page_span("… | [第 254 页] | 242 SMT 核心工艺解析") == (254, 254)


def test_parse_page_span_dash_range():
    assert parse_page_span("[第 15–23 页] 温区设置") == (15, 23)
    assert parse_page_span("[第 15~23 页] 温区设置") == (15, 23)
    assert parse_page_span("[第 15 至 23 页] 温区设置") == (15, 23)


def test_parse_page_span_multiple_markers():
    assert parse_page_span("[第 16 页] 预热区\n[第 17 页] 回流区") == (16, 17)


def test_parse_page_span_without_marker():
    assert parse_page_span("再流焊 温度曲线 无页码") is None
    assert parse_page_span(None) is None


def test_citation_pages_are_extracted():
    assert extract_citation_pages("结论一 [[P.254]]，结论二 [[P.16]]") == {254, 16}


def test_citation_validation_degrades_unknown_and_keeps_known():
    answer = "氧化峰值在 [[P.254]]，错误页 [[P.999]]。"
    rewritten, degraded = validate_citation_pages(answer, {254, 255, 256})

    assert degraded == 1
    assert "[[P.254]]" in rewritten
    assert "[[P.999]]" not in rewritten
    assert "（未在资料中定位）" in rewritten


def test_citation_validation_degrades_everything_without_context():
    rewritten, degraded = validate_citation_pages("无资料 [[P.12]]", set())

    assert degraded == 1
    assert "[[P.12]]" not in rewritten


def test_page_metadata_prefers_structured_chunk_pages_over_text():
    hit = RetrievalHit(
        source_type="material",
        source_id=9,
        title="SMT",
        excerpt="[第 16 页][第 17 页]",
        score=1.0,
        metadata={"material_id": 9, "page_from": 254, "page_to": 256},
    )

    enriched = _apply_page_metadata(hit)

    assert enriched.metadata["page_from"] == 254
    assert enriched.metadata["page_to"] == 256


def test_page_metadata_falls_back_to_excerpt_markers():
    hit = RetrievalHit(
        source_type="material",
        source_id=9,
        title="SMT",
        excerpt="前文 [第 15–23 页] 后文",
        score=1.0,
        metadata={"material_id": 9},
    )

    enriched = _apply_page_metadata(hit)

    assert enriched.metadata["page_from"] == 15
    assert enriched.metadata["page_to"] == 23
    assert enriched.to_material_chunk()["page_from"] == 15
