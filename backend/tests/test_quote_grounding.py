import pytest

from app.services.chapter_challenge_ai import (
    ChallengeQuestion,
    _paraphrase_is_grounded,
    _quote_is_grounded,
    _resolve_quote_type,
    _validate_question,
)
from app.services.chapter_draw_ai import validate_generated_cards


CONTENT = (
    "所有元器件的焊接峰值温度应比焊膏熔点高 20~40℃；冷却速率 ≤ 2℃/s 时不会翘曲。"
)


def test_quote_grounding_tolerates_punctuation_and_spacing_variance():
    content = "预热开始温度，用 tsmin 表示；冷却速率 ≤ 2℃/s 时不会翘曲。"
    assert _quote_is_grounded("预热开始温度，用 tsmin 表示", content)
    assert _quote_is_grounded("预热开始温度用tsmin表示", content)
    assert _quote_is_grounded("冷却速率<=2℃/s时不会翘曲", content)


def test_quote_grounding_rejects_ungrounded_quotes():
    content = "预热开始温度，用 tsmin 表示；冷却速率 ≤ 2℃/s 时不会翘曲。"
    assert not _quote_is_grounded("这是编造的原文内容不会出现在章节里", content)
    assert not _quote_is_grounded("", content)


def test_paraphrase_grounding_accepts_faithful_rewrites():
    assert _paraphrase_is_grounded(
        "元器件峰值温度通常比焊膏熔点高20到40摄氏度", CONTENT
    )
    assert _paraphrase_is_grounded(
        "冷却速率不超过2度每秒可以避免翘曲", CONTENT
    )
    assert _paraphrase_is_grounded(
        "Kinetic energy is determined by an object's mass and speed.",
        "Energy is conserved. Kinetic energy depends on mass and speed.",
    )


def test_paraphrase_grounding_rejects_invented_facts_and_wrong_numbers():
    assert not _paraphrase_is_grounded("这是编造的原文内容不会出现在章节里", CONTENT)
    assert not _paraphrase_is_grounded("焊接峰值温度高10到20摄氏度", CONTENT)
    assert not _paraphrase_is_grounded("所有元器件应在150度下烘烤24小时", CONTENT)
    assert not _paraphrase_is_grounded("", CONTENT)
    assert not _paraphrase_is_grounded("A paraphrase not present.", "Energy is conserved.")


def test_resolve_quote_type_allows_mixed_verbatim_paraphrase_and_auto():
    verbatim = "所有元器件的焊接峰值温度应比焊膏熔点高 20~40℃"
    paraphrase = "元器件峰值温度通常比焊膏熔点高20到40摄氏度"
    assert _resolve_quote_type("verbatim", verbatim, CONTENT) == "verbatim"
    assert _resolve_quote_type("paraphrase", paraphrase, CONTENT) == "paraphrase"
    assert _resolve_quote_type(None, verbatim, CONTENT) == "verbatim"
    assert _resolve_quote_type(None, paraphrase, CONTENT) == "paraphrase"
    assert _resolve_quote_type("verbatim", paraphrase, CONTENT) == "paraphrase"
    assert _resolve_quote_type("paraphrase", verbatim, CONTENT) == "verbatim"
    assert _resolve_quote_type("paraphrase", "焊接峰值温度高10到20摄氏度", CONTENT) is None


def test_challenge_accepts_a_paraphrase_evidence_row():
    question = ChallengeQuestion(
        index=0,
        type="single_choice",
        prompt="焊接峰值温度应比焊膏熔点高多少？",
        hint="看温度范围",
        explanation="这是再流焊接的关键温度窗口。",
        source_quote="元器件峰值温度通常比焊膏熔点高20到40摄氏度",
        source_quote_type="paraphrase",
        options=["0~10℃", "20~40℃", "80~100℃", "120~150℃"],
        correct_index=1,
    )
    row = _validate_question(question, CONTENT, set())
    assert row["source_quote_type"] == "paraphrase"


def test_challenge_relabels_a_declared_verbatim_paraphrase_and_rejects_invented():
    base = dict(
        index=0,
        type="single_choice",
        prompt="焊接峰值温度应比焊膏熔点高多少？",
        hint="看温度范围",
        explanation="这是再流焊接的关键温度窗口。",
        options=["0~10℃", "20~40℃", "80~100℃", "120~150℃"],
        correct_index=1,
    )
    mislabelled = ChallengeQuestion(
        **base,
        source_quote="元器件峰值温度通常比焊膏熔点高20到40摄氏度",
        source_quote_type="verbatim",
    )
    row = _validate_question(mislabelled, CONTENT, set())
    assert row["source_quote_type"] == "paraphrase"
    invented = ChallengeQuestion(
        **base,
        source_quote="焊接峰值温度高10到20摄氏度，冷却速率不限",
        source_quote_type="paraphrase",
    )
    with pytest.raises(ValueError):
        _validate_question(invented, CONTENT, set())


def test_draw_cards_accept_paraphrase_evidence():
    source = {"content": CONTENT, "concepts": [], "followup": {}}
    payload = {
        "cards": [
            {
                "index": 0,
                "type": "card",
                "prompt": "焊接峰值温度应比焊膏熔点高多少？",
                "answer": "20~40℃",
                "hint": "熔点之上",
                "explanation": "这是再流焊接的关键温度窗口。",
                "source_quote": "元器件峰值温度通常比焊膏熔点高20到40摄氏度",
                "source_quote_type": "paraphrase",
                "concept_id": None,
            }
        ]
    }
    rows = validate_generated_cards(payload, source, count=1, require_focus=False)
    assert rows[0]["source_quote_type"] == "paraphrase"
