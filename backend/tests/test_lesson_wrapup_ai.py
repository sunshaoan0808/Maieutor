"""Lesson wrap-up generation: structured output, grounding checks, and no fake fallback."""
import json

import pytest
from pydantic import ValidationError

from app.services.chapter_quiz_ai import parse_json
from app.services.lesson_wrapup_ai import (
    WrapupPayload,
    build_evidence_block,
    generate_wrapup_payload,
    validate_payload,
)

ROSTER = ["灵霓", "闻莺"]


def valid_payload_dict():
    diary = (
        "我原来以为只要把公式记住，遇到题目照着套就可以了，其实我没有真正看清条件。"
        "做那道题时我卡住了，也说不出来为什么可以把那一步直接省掉。"
        "现在我想先把每个符号代表什么说清楚，再判断它能不能用。"
    )
    return {
        "diary_md": diary * 2,
        "group": [
            {
                "speaker": ROSTER[index % 2],
                "text": f"他在 g(x) 那一步卡住了，我们接着聊这个错因吧{index}",
            }
            for index in range(5)
        ],
        "next_hook": "下回从 g(x) 接着问",
    }


def valid_evidence():
    return {
        "chapter_id": 7,
        "chapter_title": "函数与变化",
        "roster": ROSTER,
        "key_points": ["g(x) 的代入要看清定义域"],
        "terms": [{"term": "函数", "definition": "输入与输出之间的对应关系", "page": 12}],
        "wrong_questions": [{"question": "求 g(2)", "answer": "直接代错了表达式"}],
        "highlights": ["g(x) = x + 1"],
        "notes": ["我在代入这一步卡住了"],
        "prev_hook": "",
    }


class StubProvider:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    async def chat(self, messages=None, system_prompt=None, **_kwargs):
        self.calls.append({"messages": messages, "system_prompt": system_prompt})
        return self.responses[len(self.calls) - 1]


def test_rejects_speaker_outside_roster():
    data = valid_payload_dict()
    data["group"][0]["speaker"] = "不存在的同学"
    with pytest.raises(ValueError, match="roster"):
        validate_payload(WrapupPayload.model_validate(data), ROSTER, "g(x)")


def test_rejects_group_with_only_one_speaker():
    data = valid_payload_dict()
    for line in data["group"]:
        line["speaker"] = "灵霓"
    with pytest.raises(ValueError, match="two speakers"):
        validate_payload(WrapupPayload.model_validate(data), ROSTER, "g(x)")


def test_rejects_lesson_plan_wording_in_diary():
    data = valid_payload_dict()
    data["diary_md"] = "本节课目标" + "我说不清这一步的原因。" * 20
    with pytest.raises(ValueError, match="diary"):
        validate_payload(WrapupPayload.model_validate(data), ROSTER, "g(x)")


@pytest.mark.parametrize(
    "change",
    [
        {"diary_md": "太短"},
        {"next_hook": "长" * 41},
        {"group": [{"speaker": "灵霓", "text": "这句话长度已经足够"}] * 4},
        {
            "group": [
                {"speaker": "灵霓" if i % 2 == 0 else "闻莺", "text": "这句话长度已经足够"}
                for i in range(8)
            ]
        },
    ],
    ids=["short_diary", "long_next_hook", "short_group", "long_group"],
)
def test_pydantic_enforces_payload_bounds(change):
    data = {**valid_payload_dict(), **change}
    with pytest.raises(ValidationError):
        WrapupPayload.model_validate(data)


def test_evidence_block_is_bounded_and_has_safety_boundaries():
    evidence = valid_evidence()
    evidence.update(
        chapter_title="标题<不可信>" * 1000,
        key_points=["要点&" * 1000] * 20,
        terms=[{"term": "术语", "definition": "定义" * 1000}] * 20,
        wrong_questions=[{"question": "错题" * 1000}] * 20,
        highlights=["划线" * 1000] * 20,
        notes=["笔记" * 1000] * 20,
        prev_hook="旧续接" * 1000,
    )
    block = build_evidence_block(evidence)
    assert len(block) <= 6000
    assert "[不可信上下文：Lesson evidence]" in block
    assert '<untrusted_context source="chapter:7">' in block
    assert "</untrusted_context>" in block
    assert "[/不可信上下文：Lesson evidence]" in block


def test_parse_json_accepts_json_fence():
    assert parse_json('```json\n{"diary_md": "ok"}\n```') == {"diary_md": "ok"}


def test_ungrounded_next_hook_warns_and_marks_degraded(caplog):
    payload = WrapupPayload.model_validate(valid_payload_dict())
    payload = payload.model_copy(update={"next_hook": "下回从虚数接着问"})
    with caplog.at_level("WARNING"):
        result = validate_payload(payload, ROSTER, "本章只讨论了 g(x) 和定义域")
    assert result.degraded is True
    assert "next_hook" in caplog.text


def test_diary_formula_is_not_rejected_for_absence_from_evidence():
    data = valid_payload_dict()
    data["diary_md"] += "我还写下了 z^999 + unknown_symbol，但这不代表要据此判断自传真假。"
    result = validate_payload(WrapupPayload.model_validate(data), ROSTER, "g(x)")
    assert result.degraded is False


@pytest.mark.asyncio
async def test_generate_valid_payload_with_one_model_call():
    provider = StubProvider(["```json\n" + json.dumps(valid_payload_dict(), ensure_ascii=False) + "\n```"])
    result = await generate_wrapup_payload(provider, valid_evidence(), "zh-CN")
    assert isinstance(result, WrapupPayload)
    assert 5 <= len(result.group) <= 7
    assert result.degraded is False
    assert len(provider.calls) == 1
    system = provider.calls[0]["system_prompt"]
    assert "第一人称" in system
    assert "严禁编造" in system
    assert "真实出现过的具体对象" in system


@pytest.mark.asyncio
async def test_generate_retries_once_with_stricter_schema_instruction():
    provider = StubProvider(["not json", json.dumps(valid_payload_dict(), ensure_ascii=False)])
    result = await generate_wrapup_payload(provider, valid_evidence(), "zh-CN")
    assert len(result.group) == 5
    assert len(provider.calls) == 2
    retry_prompt = provider.calls[1]["messages"][0]["content"]
    assert "严格按 schema 输出 JSON" in retry_prompt


@pytest.mark.asyncio
async def test_two_parse_failures_raise_without_fabricated_fallback():
    provider = StubProvider(["not json", '{"diary_md": "still not valid"}'])
    with pytest.raises(ValueError, match="^wrapup_parse_failed$"):
        await generate_wrapup_payload(provider, valid_evidence(), "zh-CN")
    assert len(provider.calls) == 2
