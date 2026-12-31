"""Regression tests verifying the de-restriction / loosening of legacy rigid intercepts."""
from __future__ import annotations

import pytest

from app.routers import chat
from app.services.coach_answer_feedback import _is_grounded_in_quote
from app.services.context_builder import ContextBuilder
from app.services.doc_role_service import classify_doc_role
from app.services.mindmap_action import is_specific_mindmap_label
from app.services.roadmap_action import allows_roadmap_draft
from test_cross_model_question_delivery import replay  # noqa: F401


def test_mindmap_label_allows_single_char_and_symbolic_domain_terms():
    for valid in ("栈", "堆", "树", "图", "锁", "C++", "O(1)", "L1", "V8", "3D", "α", "π", "HTTP", "Redis"):
        assert is_specific_mindmap_label(valid) is True, f"Should allow domain term: {valid}"
    for invalid in ("", "   ", "123", "...", "aaa", "哈哈哈", "总结", "概述", "概念介绍", "待补充", "图2-1"):
        assert is_specific_mindmap_label(invalid) is False, f"Should reject placeholder/junk: {invalid}"


def test_roadmap_draft_allows_polite_and_compound_edit_requests_while_blocking_discussions():
    for edit_msg in (
        "帮我把路线里第二阶段改成实战项目，可以吗？",
        "能不能把第三阶段删掉？",
        "我想在路线里加一节 Docker，帮我改一下草案",
        "帮我给路线增加一个部署实战阶段，顺便把顺序调一下",
        "把第二阶段改名为实战项目",
    ):
        assert allows_roadmap_draft(edit_msg) is True, f"Should allow draft edit: {edit_msg}"

    for non_edit_msg in (
        "路线第二阶段应该删掉还是后移？",
        "把节点“向量”改名为“向量基础”合适吗？",
        "别删除节点“复习”",
        "讲解修改阶段的影响",
        "把函数名改为 foo",
    ):
        assert allows_roadmap_draft(non_edit_msg) is False, f"Should block non-edit: {non_edit_msg}"


@pytest.mark.asyncio
@pytest.mark.parametrize("message", [
    "给我出 8 道选择题练练手",
    "给我出 3 道多选题",
    "给我出 3 道填空题",
    "给我出 2 道单选题和 1 道简答题",
])
async def test_out_of_card_practice_requests_reach_coach_llm_instead_of_hard_refusal(replay, message):
    replay.model.text = "好的，这里直接按你的要求在正文中为你出题（先不泄露参考答案）：\n1. 题目一..."
    events, reply = await replay.send(message)
    assert replay.model.calls >= 1
    assert not [e for e in events if e.get("type") == "action_result" and e.get("status") == "needs_input"]
    assert "每张题卡支持 1–5 题" not in reply["content"]
    assert "题卡暂只支持" not in reply["content"]
    assert "题目一" in reply["content"]


@pytest.mark.asyncio
async def test_colon_search_on_tool_capable_model_reaches_main_coach_for_synthesis(replay):
    replay.model.native = ()
    provider = chat.AIProviderFactory.create_provider.return_value
    captured_prompts = []

    async def capture(**body):
        sys_msg = next((m.get("content", "") for m in body.get("messages", []) if m.get("role") == "system"), "")
        captured_prompts.append(sys_msg)
        return await replay.model.create(**body)

    provider.client.chat.completions.create = capture
    replay.model.text = "综合检索结果来看，KV Cache 的核心原理是缓存历史 Token 的 Key/Value 张量。"
    events, reply = await replay.send("查资料：KV Cache 原理")
    assert replay.model.calls >= 1
    assert not [e for e in events if e.get("type") == "action_result"]
    assert "KV Cache" in reply["content"]
    # Verify full PromptAssembler ran (not bare BASE_SYSTEM_PROMPT from explicit_action=True)
    assert "【核心边界】" in captured_prompts[0]


def test_proactive_normalizer_recovers_mild_length_and_cross_candidate_ids_without_allowing_fabrications():
    from app.services.coach_proactive_judgement import (
        _normalize_proactive_model_output,
        validate_proactive_judgement,
    )

    c1 = {"candidate_id": "cand-1", "evidence_ids": ["event:10", "material:5"], "supports_plan": False}
    c2 = {"candidate_id": "cand-2", "evidence_ids": ["event:20"], "supports_plan": False}

    # 1. Mildly over-120 Chinese message + harmless cross-candidate real ID + duplicate ID
    overlong = "你在上一章推导前缀缓存时卡在了注意力掩码的复用边界。" * 6  # ~156 chars
    raw = {
        "decision": "prepare_silently",
        "candidate_id": "cand-1",
        "message": overlong,
        "evidence_ids": ["event:10", "event:10", "event:20"],
        "reason": "帮助学员巩固关键边界",
    }
    norm = _normalize_proactive_model_output(raw, [c1, c2], "zh-CN")
    validated = validate_proactive_judgement(norm, [c1, c2], "zh-CN")
    assert len(validated["message"]) <= 120
    assert validated["evidence_ids"] == ["event:10"]

    # 2. Fabricated evidence ID not present in ANY candidate MUST STILL FAIL
    fabricated = {**raw, "evidence_ids": ["event:10", "fabricated:999"]}
    with pytest.raises(ValueError, match="unverified_evidence"):
        validate_proactive_judgement(
            _normalize_proactive_model_output(fabricated, [c1, c2], "zh-CN"),
            [c1, c2],
            "zh-CN",
        )

    # 3. decision="none" with null optional fields AND empty reason normalizes cleanly
    none_raw = {
        "decision": "none",
        "candidate_id": None,
        "message": None,
        "evidence_ids": None,
        "reason": "",
        "title": None,
    }
    validated_none = validate_proactive_judgement(
        _normalize_proactive_model_output(none_raw, [c1, c2], "zh-CN"),
        [c1, c2],
        "zh-CN",
    )
    assert validated_none["decision"] == "none" and validated_none["message"] == ""
    assert validated_none["reason"] == "no_action_needed"

    # 4. Bare numeric suffix, source_items ref, empty evidence_ids, or null optional copy on valid candidate recover cleanly
    c_rich = {
        "candidate_id": "retest:77",
        "evidence_ids": ["retest:77", "concept:12"],
        "source_items": [{"type": "goal", "id": 5, "title": "Math"}],
        "supports_plan": False,
    }
    for slip in (
        {"evidence_ids": ["77"]},
        {"evidence_ids": ["goal:5"]},
        {"evidence_ids": []},
        {"evidence_ids": ["retest:77"], "title": None, "action_label": "", "reason": ""},
    ):
        attempt = {
            "decision": "prepare_silently",
            "candidate_id": "retest:77",
            "message": "昨天那道矩阵求逆题可以换个条件再练一次？",
            "reason": "到期复测",
            **slip,
        }
        v = validate_proactive_judgement(
            _normalize_proactive_model_output(attempt, [c_rich], "zh-CN"),
            [c_rich],
            "zh-CN",
        )
        assert v["evidence_ids"] == ["retest:77"]
        assert len(v["reason"]) >= 1

    # 5. Unknown/fabricated ID mixed with valid source_items MUST STILL FAIL closed
    bad_mix = {
        "decision": "prepare_silently",
        "candidate_id": "retest:77",
        "message": "昨天那道矩阵求逆题可以换个条件再练一次？",
        "evidence_ids": ["goal:5", "hallucinated:999"],
        "reason": "到期复测",
    }
    with pytest.raises(ValueError, match="unverified_evidence"):
        validate_proactive_judgement(
            _normalize_proactive_model_output(bad_mix, [c_rich], "zh-CN"),
            [c_rich],
            "zh-CN",
        )


def test_persona_and_interactive_card_guidance_survive_tier2_pdf_trim_on_modern_budget():
    builder = ContextBuilder()
    builder.add(
        "material:101",
        "material",
        {
            "title": "长教材.pdf",
            "text": "这是一份很长的教材内容，讲述上下文工程与前缀缓存的原理。" * 900,
        },
        priority=85,
        truncatable=True,
    )
    parts = chat._ChatPromptParts(
        chat_mode="coach",
        message="讲一下毛利率和净利润的区别",
        base_prompt="你是学习教练。",
        persona_prompt="【教练人格】幽默风趣、善用生活比喻。",
        anchor_case_block="【主线演进案例热卡】长背景描述。" * 40,
    )
    prompt, _, diag = chat.assemble_chat_prompt_with_budget(
        parts=parts,
        context_builder=builder,
        provider=None,
        current_message={"role": "user", "content": parts.message},
        token_budget_override=5000,
        enabled_tool_names=("search_materials", "load_skill"),
    )
    assert diag["degraded_to_safe_fallback"] is False
    # Tier 2 material was trimmed, yet persona_voice & interactive_card_guidance survived!
    assert "幽默风趣、善用生活比喻" in prompt
    assert "interactive_card" in prompt


def test_open_answer_grounding_tolerates_equivalent_wording_without_grounding_fabrications():
    quote = "因为当 x = 1 时，分母不能为 0，所以表达式 1/(x-1) 在 x=1 处没有意义。"
    assert _is_grounded_in_quote("分母不能为 0", quote) is True
    assert _is_grounded_in_quote("分母为零", quote) is True
    assert _is_grounded_in_quote("分母等于零", quote) is True
    assert _is_grounded_in_quote("分子必须大于零且收敛", quote) is False


def test_doc_role_keeps_software_testing_and_lecture_guides_as_textbook():
    assert classify_doc_role("软件测试实战与质量保证.pdf") == "textbook"
    assert classify_doc_role("前端自动化测试教程.md") == "textbook"
    assert classify_doc_role("考研英语阅读理解精讲（含真题例析）.pdf") == "textbook"
    # Standalone exams still classify as exam
    assert classify_doc_role("2025年高等数学期末试卷.pdf") == "exam"
    assert classify_doc_role("线性代数期中真题卷.pdf") == "exam"
