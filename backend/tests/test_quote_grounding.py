from app.services.chapter_challenge_ai import _quote_is_grounded


def test_quote_grounding_tolerates_punctuation_and_spacing_variance():
    content = "预热开始温度，用 tsmin 表示；冷却速率 ≤ 2℃/s 时不会翘曲。"
    assert _quote_is_grounded("预热开始温度，用 tsmin 表示", content)
    assert _quote_is_grounded("预热开始温度用tsmin表示", content)
    assert _quote_is_grounded("冷却速率<=2℃/s时不会翘曲", content)


def test_quote_grounding_rejects_ungrounded_quotes():
    content = "预热开始温度，用 tsmin 表示；冷却速率 ≤ 2℃/s 时不会翘曲。"
    assert not _quote_is_grounded("这是编造的原文内容不会出现在章节里", content)
    assert not _quote_is_grounded("", content)
