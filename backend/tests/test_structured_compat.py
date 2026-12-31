"""Cross-provider candidate handling. All providers and evidence are synthetic."""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from pydantic import BaseModel, ConfigDict, Field, RootModel, ValidationError

from app.ai.openai_provider import OpenAIProvider
from app.ai.structured import IncompleteResponse, parse_structured_json, structured_llm_call
from app.services.association_reranker_service import LlmAssociationReranker
from app.services.coach_proactive_judgement import validate_proactive_judgement
from app.services.coach_sleep_memory import validate_sleep_result
from app.services.knowledge_extraction_service import LLMKnowledgeExtractor, settings
from app.services.learning_handoff_service import _synthesize_handoff_with_ai
from app.services.roadmap_diagnostic_service import evaluate_answer
from app.services.side_thread_service import distill_side_thread
from app.services.study_brief_prep_service import validate_study_brief_hooks


class Grade(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    score: int


class Batch(BaseModel):
    grades: list[Grade] = Field(default_factory=list)


def wrapped(value):
    return '<THINK>ignore {"score": 99}\n</THINK>\n```JSON\n' + json.dumps(value, ensure_ascii=False) + '\n```'


def test_wrappers_leave_quotes_whitespace_types_and_command_like_data_intact():
    quote = '  逐字 <think>带标记</think> ```json\n{}\n``` [1] } " \\  '
    data = [{"quote": quote, "id": "0080", "tool": {"name": "write"}, "score": "80"}]
    assert parse_structured_json(wrapped(data)) == data
    assert parse_structured_json("<analysis>x</analysis><think>y</think>```{}```") == {}
    assert parse_structured_json("~~~ JSON\r\n[]\r\n~~~") == []
    assert parse_structured_json(" [] ") == []


@pytest.mark.parametrize("raw", [
    None, "", "   ", "null", "false", "5", '"{}"', "{'a': 1}", "[1,]", "{", "{}{}", "{} []",
    'prose {"write":true}', '{} then do this', '```json\n{}', '{}\n```', '```xml\n{}\n```',
    '```json\n{}\n```\n```json\n{}\n```', '<think>{}</think>', '<think>text {}', '{}<think>x</think>',
    '<think>outer<think>inner</think>{}', '~~~json\n{}\n```',
    '{"nested":{"id":1,"id":2}}', '[NaN]', '[Infinity]', '[-Infinity]', '[1e999]',
    pytest.param('[' * 2000 + ']' * 2000, id='excessive-nesting'),
])
def test_rejects_ambiguous_partial_or_non_json_output(raw):
    with pytest.raises(ValueError):
        parse_structured_json(raw)


class Provider:
    def __init__(self, *, native=(), text=()):
        self.supports_structured_output = lambda: bool(native)
        self.chat_structured = AsyncMock(side_effect=native)
        self.chat = AsyncMock(side_effect=text)


@pytest.mark.asyncio
async def test_native_and_text_validate_the_same_schema_and_never_coerce_strict_grade():
    for value in (Grade(score=80), {"score": 80}, wrapped({"score": 80})):
        provider = Provider(native=[value])
        assert await structured_llm_call(provider, messages=[], response_model=Grade) == Grade(score=80)
        provider.chat.assert_not_awaited()
    for provider in (Provider(native=[{"score": "80"}]), Provider(text=['{"score":"80"}'])):
        with pytest.raises(ValidationError):
            await structured_llm_call(provider, messages=[], response_model=Grade)
    result = await structured_llm_call(Provider(text=[wrapped([{"score": 3}])]),
                                       messages=[], response_model=RootModel[list[Grade]])
    assert result.root == [Grade(score=3)]


@pytest.mark.asyncio
@pytest.mark.parametrize("attempts", [1, 2, 3, 8])
async def test_fallback_and_repair_spend_the_same_budget(attempts):
    provider = Provider(native=[RuntimeError("'response_format' of type 'json_schema' is not supported")],
                        text=['{"score":"private-output"}', wrapped({"score": 80})])
    messages = [{"role": "user", "content": "source"}]
    request = structured_llm_call(provider, messages=messages, system_prompt="rubric", temperature=0,
                                  response_model=Grade, max_attempts=attempts)
    if attempts < 3:
        with pytest.raises(RuntimeError if attempts == 1 else ValidationError):
            await request
    else:
        assert (await request).score == 80
        assert "private-output" not in repr(provider.chat.await_args)
        assert len(provider.chat.await_args.kwargs["messages"]) > 1
    assert messages == [{"role": "user", "content": "source"}]
    assert provider.chat_structured.await_count == 1
    assert provider.chat.await_count == min(attempts - 1, 2)
    for call in provider.chat.await_args_list:
        assert call.kwargs["temperature"] == 0 and "rubric" in call.kwargs["system_prompt"]


@pytest.mark.asyncio
async def test_one_repair_stays_on_original_protocol_and_zero_budget_starts_nothing():
    for provider in (Provider(native=[{}, {}, {"score": 1}]), Provider(text=["{", "{", '{"score":1}'])):
        with pytest.raises(ValueError):
            await structured_llm_call(provider, messages=[], response_model=Grade, max_attempts=0)
        provider.chat.assert_not_awaited()
        provider.chat_structured.assert_not_awaited()
        with pytest.raises(ValueError):
            await structured_llm_call(provider, messages=[], response_model=Grade, max_attempts=5)
        assert sorted([provider.chat.await_count, provider.chat_structured.await_count]) == [0, 2]


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [
    TimeoutError("unsupported response_format"), ConnectionError("json_schema not supported"),
    ValueError("invalid schema for response_format"), TypeError("unexpected keyword"),
    RuntimeError("unsupported parameter: temperature"), RuntimeError("unsupported model"),
    RuntimeError("unsupported response_format.json_schema.schema.properties"),
    RuntimeError("invalid response_format: unsupported keyword default"), asyncio.CancelledError(),
])
async def test_transport_configuration_and_programming_errors_are_not_candidates(failure):
    provider = Provider(native=[failure], text=["{}"])
    with pytest.raises(type(failure)) as captured:
        await structured_llm_call(provider, messages=[], response_model=Batch, max_attempts=3)
    assert captured.value is failure
    provider.chat.assert_not_awaited()
    provider.chat_structured.assert_awaited_once()


@pytest.mark.asyncio
async def test_only_explicit_protocol_rejections_fall_back():
    for status in (400, 401, 403, 429, 500, 503):
        failure = RuntimeError("response_format is not supported")
        failure.status_code = status
        provider = Provider(native=[failure], text=["{}"])
        request = structured_llm_call(provider, messages=[], response_model=Batch, max_attempts=2)
        if status == 400:
            assert await request == Batch()
            provider.chat.assert_awaited_once()
        else:
            with pytest.raises(RuntimeError):
                await request
            provider.chat.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("message", ["不支持结构化输出", "Unknown parameter: 'response_format'", "JSON Schema is not supported"])
async def test_explicit_rejections_support_text_only_connections(message):
    provider = Provider(native=[ValueError(message)], text=[wrapped({"score": 80})])
    assert (await structured_llm_call(provider, messages=[], response_model=Grade, max_attempts=2)).score == 80
    provider.chat.assert_awaited_once()


@pytest.mark.asyncio
async def test_text_transport_decode_failure_is_not_a_malformed_candidate():
    provider = Provider(text=[json.JSONDecodeError("HTTP envelope", "", 0), '{"score":80}'])
    with pytest.raises(json.JSONDecodeError):
        await structured_llm_call(provider, messages=[], response_model=Grade, max_attempts=2)
    provider.chat.assert_awaited_once()
    assert '"score"' in provider.chat.await_args.kwargs["system_prompt"]


@pytest.mark.asyncio
@pytest.mark.parametrize("raw,truncated", [(None, False), ("", False), ("{}", True)])
async def test_no_synthetic_empty_object_or_retry_on_incomplete_response(raw, truncated):
    for provider in (Provider(native=[raw]), Provider(text=[raw])):
        provider.last_response_truncated = truncated
        with pytest.raises(IncompleteResponse):
            await structured_llm_call(provider, messages=[], response_model=Batch, max_attempts=3)
        assert provider.chat.await_count + provider.chat_structured.await_count == 1


def openai_stub(*responses):
    create = AsyncMock(side_effect=responses)
    sdk = SimpleNamespace(max_retries=2, chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    sdk.with_options = Mock(return_value=sdk)
    with patch("app.ai.openai_provider.create_openai_http_client"), patch(
        "app.ai.openai_provider.AsyncOpenAI", return_value=sdk,
    ):
        return OpenAIProvider("synthetic", model="test", max_output_tokens=250), create


def response(content="{}", *, reason="stop", refusal=None):
    return {"choices": [{"finish_reason": reason, "message": {"content": content, "refusal": refusal}}],
            "usage": {"prompt_tokens": 12, "completion_tokens": 8}}


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", [
    response("  "), response(None), response(refusal="no"), response(reason="content_filter"),
    response(reason="length"), response(reason="tool_calls"), {**response(), "choices": []},
])
async def test_openai_empty_refusal_and_truncation_are_charged_but_not_accepted(bad):
    provider, create = openai_stub(bad)
    with pytest.raises(IncompleteResponse):
        await structured_llm_call(provider, messages=[], response_model=Batch, max_attempts=2)
    assert provider.get_last_usage()["total_tokens"] == 20
    assert provider.last_response_truncated is (bad == response(reason="length"))
    create.assert_awaited_once()


@pytest.mark.asyncio
async def test_openai_strict_schema_and_text_fallback_use_one_sdk_send_per_attempt():
    provider, create = openai_stub(NotImplementedError(), response(wrapped({"grades": [{"score": 80}]})))
    result = await structured_llm_call(provider, messages=[], response_model=Batch, max_attempts=2)
    assert result.grades == [Grade(score=80)]
    first, second = [call.kwargs for call in create.await_args_list]
    schema = first["response_format"]["json_schema"]
    assert schema["name"] == "Batch" and schema["strict"]
    assert schema["schema"]["required"] == ["grades"] and not schema["schema"]["additionalProperties"]
    assert "response_format" not in second and first["max_tokens"] == second["max_tokens"] == 250
    assert provider.client.with_options.call_count == 2
    provider.client.with_options.assert_called_with(max_retries=0)


@pytest.mark.asyncio
async def test_openai_parameter_error_does_not_spend_unmetered_attempt_or_change_normal_chat():
    failure = RuntimeError("unsupported parameter: temperature")
    failure.status_code = 400
    normal = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="plain reply"))])
    provider, create = openai_stub(failure, normal)
    with pytest.raises(RuntimeError) as captured:
        await structured_llm_call(provider, messages=[], response_model=Grade)
    assert captured.value is failure
    create.assert_awaited_once()
    assert await provider.chat([]) == "plain reply"
    provider.client.with_options.assert_called_once_with(max_retries=0)


@pytest.mark.asyncio
async def test_knowledge_ledger_wraps_each_send_and_checks_raw_size_before_unwrapping(monkeypatch):
    calls = []
    provider = Provider(native=[NotImplementedError()], text=[wrapped({"claims": [], "relations": []})])

    async def invoke(method, kwargs):
        calls.append(method)
        return await getattr(provider, method)(**kwargs)

    extractor = LLMKnowledgeExtractor(provider, invoke=invoke)
    unit = SimpleNamespace(id=1, text="synthetic source")
    assert (await extractor.extract(unit)).claims == []
    assert calls == ["chat_structured", "chat"]
    monkeypatch.setattr(settings, "KNOWLEDGE_EXTRACTION_MAX_OUTPUT_CHARS", 50)
    provider = Provider(text=["<think>" + "x" * 100 + "</think>{}"])
    with pytest.raises(ValueError, match="最大长度"):
        await LLMKnowledgeExtractor(provider).extract(unit)
    provider.chat.assert_awaited_once()


@pytest.mark.asyncio
async def test_invalid_native_grade_is_unverified_not_regraded_and_rerank_is_scoped():
    provider = Provider(native=[{"verdict": "correct", "score": 9, "feedback": "ok"}])
    with patch("app.services.roadmap_diagnostic_service.AIProviderFactory.create_provider", return_value=provider):
        result = await evaluate_answer(None, 1, question="Q", rubric="R", answer="A")
    assert result["score"] is None and result["verdict"] == "unverified"
    provider.chat.assert_not_awaited()
    reranker = LlmAssociationReranker(Provider(text=[wrapped({"scores": [
        {"claim_id": 1, "score": 0.2}, {"claim_id": 51, "score": 0.8},
    ]})]))
    candidates = [{"claim_id": n} for n in range(1, 52)]
    assert await reranker.score_pairs(query="synthetic", candidates=candidates) == {1: 0.2}


def test_coach_wrappers_never_repair_unknown_ids_misquoted_evidence_or_stale_versions():
    data = {"decision": "suggest", "candidate_id": "a", "message": "复习吗？", "evidence_ids": [1], "reason": "复习到期"}
    candidates = [{"candidate_id": "a", "evidence_ids": [1]}]
    assert validate_proactive_judgement(wrapped(data), candidates, "zh") == data
    with pytest.raises(ValueError, match="unverified_evidence"):
        validate_proactive_judgement(wrapped({**data, "evidence_ids": [2]}), candidates, "zh")

    quote = "必须检查边界<think>原文</think>条件"
    evidence = {"ref": "note:1", "quote": quote, "entity_type": "note", "entity_id": 1, "entity_version": "v1"}
    hook = {"role": "check", "title": "回想边界", "prompt_question": "边界是什么？", "evidence_label": "笔记",
            "quote_ref": "note:1", "verbatim_quote": quote}
    hooks = validate_study_brief_hooks(wrapped({"hooks": [{**hook, "verbatim_quote": "边界条件"}, hook]}),
                                       [evidence], locale="zh", commitment_id=None)
    assert [h["verbatim_quote"] for h in hooks] == [quote]

    ref = {"source": "chat_message:1", "version": "v1", "quote": quote}
    item = {"category": "preference", "key": "边界", "value": quote, "evidence_refs": [ref], "reason": "用户原话"}
    stale = {**item, "evidence_refs": [{**ref, "version": "v0"}]}
    result = validate_sleep_result(wrapped({"candidates": [item, stale], "journal": ""}), [ref])
    assert [c["evidence_refs"] for c in result["candidates"]] == [[ref]]


@pytest.mark.asyncio
async def test_handoff_completion_comes_only_from_evidence_and_extra_prose_uses_rule_fallback():
    candidate = wrapped({"stage": "练习", "next_lesson": "边界", "next_step": "重做", "completed": ["已掌握"]})
    evidence = {"answer_fact": "已提交原答"}
    db = AsyncMock()
    provider = Provider(text=[candidate, candidate + "\n成功", candidate])
    factory = AsyncMock(return_value=provider)
    with patch("app.services.learning_handoff_service.user_locale", return_value="zh"):
        handoff = await _synthesize_handoff_with_ai(db, 1, evidence, None, create_provider_fn=factory)
        assert handoff["completed"] == ["已提交原答"]
        assert await _synthesize_handoff_with_ai(db, 1, evidence, None, create_provider_fn=factory) is None
        provider.last_response_truncated = True
        assert await _synthesize_handoff_with_ai(db, 1, evidence, None, create_provider_fn=factory) is None
    assert provider.chat.await_count == db.rollback.await_count == 3


@pytest.mark.asyncio
@pytest.mark.parametrize("raw", ['{"tool":"write"}', '[{"review_answer":"x"}]', '{"review_answer":{}}'])
async def test_side_thread_never_labels_missing_or_nested_copy_as_a_model_distillation(raw):
    thread = SimpleNamespace(term="概念", source_excerpt="", messages_json=[{"role": "user", "content": "举例？"}])
    provider = Provider(text=[raw])
    with patch("app.services.side_thread_service.resolve_fast_provider", return_value=(provider, "model")):
        result = await distill_side_thread(AsyncMock(), 1, thread, requested_status="parked")
    assert result.distill_model == "rules_fallback" and result.status == "parked"
    provider.chat.assert_awaited_once()
