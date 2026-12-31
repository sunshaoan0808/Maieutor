from app.services.retrieval_router import RetrievalHit, _dedupe_fused_hits


def _material_hit(*, chunk_index, excerpt, score, **metadata):
    return RetrievalHit(
        source_type="material",
        source_id=9,
        title="再流焊",
        excerpt=excerpt,
        score=score,
        metadata={
            "material_id": 9,
            "chunk_index": chunk_index,
            "source": f"material:9#chunk:{chunk_index}",
            **metadata,
        },
    )


def test_dedupes_same_excerpt_ignoring_whitespace():
    vector_hit = _material_hit(
        chunk_index=1,
        excerpt="再流焊\n温度曲线 预热区",
        score=0.6,
        backend="chroma",
        page_from=2,
        page_to=3,
    )
    keyword_hit = _material_hit(
        chunk_index=4,
        excerpt="再流焊 温度曲线\n\n预热区",
        score=0.5,
        retrieval_backend="keyword",
        page_from=4,
        page_to=5,
    )

    deduped = _dedupe_fused_hits([vector_hit, keyword_hit])

    assert len(deduped) == 1
    kept = deduped[0]
    assert kept.metadata["chunk_index"] == 1
    assert kept.metadata["dup_count"] == 1
    assert kept.metadata["duplicate_of"] == [4]
    assert kept.metadata["page_from"] == 2
    assert kept.metadata["page_to"] == 5


def test_keeps_distinct_excerpts():
    first = _material_hit(chunk_index=1, excerpt="再流焊 温度曲线", score=0.6)
    second = _material_hit(chunk_index=2, excerpt="回流焊 温度曲线", score=0.5)

    deduped = _dedupe_fused_hits([first, second])

    assert len(deduped) == 2
    assert [hit.metadata["chunk_index"] for hit in deduped] == [1, 2]
    assert "dup_count" not in deduped[0].metadata


def test_same_text_keeps_higher_score():
    low = _material_hit(chunk_index=2, excerpt="再流焊 温度曲线", score=0.2)
    high = _material_hit(chunk_index=7, excerpt="再流焊  温度曲线", score=0.9)

    deduped = _dedupe_fused_hits([low, high])

    assert len(deduped) == 1
    assert deduped[0].metadata["chunk_index"] == 7
    assert deduped[0].score == 0.9
    assert deduped[0].metadata["duplicate_of"] == [2]
