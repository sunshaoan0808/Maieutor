"""Regression tests for natural spoken phrasing flexibility and low-cost reliability fixes."""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.routers import chat
from app.services import roadmap_version_service, teaching_demo
from app.services.context_builder import ContextBuilder
from app.services.doc_role_service import classify_doc_role
from app.services.explanation_scope import explanation_scope
from app.services.learning_directives import parse_user_directives
from app.services.learning_intent import parse_turn_constraints
from app.services.question_action import question_intent
from app.services.roadmap_action import allows_roadmap_draft


# ---------------------------------------------------------------------------
# 1. doc_role_service: title-only false positives (empty preview)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "title,expected",
    [
        ("Python 单元测试入门教程.pdf", "textbook"),
        ("操作系统作业调度原理.pdf", "textbook"),
        ("Database Index Design.pdf", "textbook"),
        ("B+树索引优化指南.md", "textbook"),
        ("MySQL_BTree_Index.pdf", "textbook"),
        ("高数第三章作业.pdf", "exam"),
        ("Homework 4 Solutions.pdf", "exam"),
        ("Exam_Prep_Review_Notes.md", "exam"),
        ("Book_Index.pdf", "reference"),
        ("Index.pdf", "reference"),
        ("Quick_Reference.pdf", "reference"),
        ("Syntax_Glossary.md", "reference"),
    ],
)
def test_doc_role_title_only_without_false_positives(title: str, expected: str):
    role = classify_doc_role(title=title, content_preview="")
    assert role == expected


# ---------------------------------------------------------------------------
# 2. roadmap_version_service: thinking-model budget & reasoning_effort protection
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "allow_new_curriculum,min_expected_tokens",
    [
        (True, 3200),
        (False, 2400),
    ],
)
async def test_roadmap_ai_draft_summary_uses_silent_policy_for_thinking_models(
    allow_new_curriculum: bool,
    min_expected_tokens: int,
):
    captured: dict = {}

    class _FakeProvider:
        model = "deepseek-flash"
        api_protocol = "chat_completions"
        last_finish_reason = "stop"

        async def chat(self, messages, system_prompt="", temperature=0.2, max_tokens=2000, **kwargs):
            captured["max_tokens"] = max_tokens
            captured["kwargs"] = kwargs
            return '{"summary": "按当前目标排序。"}'

    fake_db = MagicMock()
    fake_db.rollback = AsyncMock()
    route = {
        "direction": {"title": "线性代数"},
        "summary": {"required_total": 3, "mastered": 0},
        "stages": [
            {
                "title": "基础",
                "nodes": [
                    {
                        "key": "n1",
                        "title": "矩阵乘法",
                        "assessment_criteria": "能说明不可交换性",
                        "status": "not_started",
                    }
                ],
            }
        ],
    }

    with patch.object(
        roadmap_version_service.AIProviderFactory,
        "create_provider",
        AsyncMock(return_value=_FakeProvider()),
    ):
        summary, source = await roadmap_version_service.ai_draft_summary(
            fake_db,
            1,
            route,
            {},
            goal_context={"title": "线性代数"},
            allow_new_curriculum=allow_new_curriculum,
        )

    assert source == "coach_model"
    assert summary == "按当前目标排序。"
    assert captured["max_tokens"] >= min_expected_tokens
    assert captured["kwargs"].get("reasoning_effort") == "low"


# ---------------------------------------------------------------------------
# 3. question_action: natural spoken compound & soft-difficulty requests
# ---------------------------------------------------------------------------


def test_question_action_natural_compound_and_soft_difficulty():
    q1, b1, o1 = question_intent("帮我先讲讲贝叶斯定理的直觉，顺便出两道中等难度的判断题")
    assert not b1 and not o1 and q1 is not None
    assert (q1.format, q1.count, q1.topic, q1.difficulty, q1.explain_first) == (
        "boolean",
        2,
        "贝叶斯定理",
        "medium",
        True,
    )

    q2, b2, o2 = question_intent("先给我讲讲动态规划的状态转移，然后再出两道简单点的单选题练练手")
    assert not b2 and not o2 and q2 is not None
    assert (q2.format, q2.count, q2.topic, q2.difficulty, q2.explain_first) == (
        "single_choice",
        2,
        "动态规划的状态转移",
        "easy",
        True,
    )

    for text, expected_topic in [
        ("给我出两道单选题，别出太难", None),
        ("给我出两道关于极限的单选题，不用出太难", "极限"),
        ("不要考太难的题，给我出两道简单的单选题", None),
        ("别出太难，来两道单选", None),
    ]:
        q, blocked, offer = question_intent(text)
        assert not blocked and not offer and q is not None, text
        assert (q.format, q.count, q.topic, q.difficulty) == (
            "single_choice",
            2,
            expected_topic,
            "easy",
        )

    assert question_intent("我刚学完线性代数，想试试考考自己，不用太难") == (None, False, True)
    # True cancellations remain blocked
    for cancel_text in ("给我出两道单选题，算了，只讲解吧。", "先讲讲这个，别出题。", "不要再给我出两道单选题"):
        assert question_intent(cancel_text) == (None, True, False)


# ---------------------------------------------------------------------------
# 4. learning_directives: casual spoken timing/modal/review directives
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text,expected",
    [
        ("我觉得第三章有点难，要不下次先从第四章入手吧", ("start_at", "next_time", "chapter", 4, "第四章")),
        ("明天我想先学第四章", ("prefer_next", "tomorrow", "chapter", 4, "第四章")),
        ("今天我只想复习错题", ("prefer_next", "today", "review", None, "错题")),
        ("今天只想刷错题", ("prefer_next", "today", "review", None, "错题")),
        ("明天先复习错题本", ("prefer_next", "tomorrow", "review", None, "错题本")),
        ("下回先复习一下错题", ("prefer_next", "next_time", "review", None, "错题")),
        ("下次咱们直接从第四章切入吧", ("start_at", "next_time", "chapter", 4, "第四章")),
        ("下回先搞定矩阵特征值", ("prefer_next", "next_time", "topic", None, "矩阵特征值")),
        ("明天复习第二章", ("prefer_next", "tomorrow", "chapter", 2, "第二章")),
    ],
)
def test_learning_directives_natural_spoken_phrasings(text: str, expected: tuple):
    parsed = parse_user_directives(text)
    assert len(parsed) == 1, (text, parsed)
    d = parsed[0]
    assert (d.kind, d.timing, d.target_kind, d.target_id, d.target_label) == expected


# ---------------------------------------------------------------------------
# 5. learning_intent & explanation_scope: hints vs coach-led stepwise derivation
# ---------------------------------------------------------------------------


def test_learning_intent_distinguishes_hints_and_stepwise_derivation():
    for hint_text in (
        "能不能别直接塞给我最终答案，先带我理思路？",
        "不要直接告诉我答案，给我个提示",
        "别直接告诉我答案，我想自己慢慢推",
    ):
        t = parse_turn_constraints(hint_text)
        assert t.hint_only and not t.direct_style, hint_text

    for derive_text in (
        "其实我不太想直接要结论，还是慢慢推导吧",
        "别直接给结论，一步步推给我看",
        "我不想只要答案，想听完整推导",
    ):
        t = parse_turn_constraints(derive_text)
        assert not t.hint_only and not t.direct_style, derive_text
        assert explanation_scope(t) == "deep", derive_text

    self_test = parse_turn_constraints("我刚学完线性代数，想试试考考自己，不用太难")
    assert self_test.requests_practice and not self_test.no_quiz


# ---------------------------------------------------------------------------
# 6. roadmap_action: clear edits with trailing suggestions vs option comparisons
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text,expected",
    [
        ("帮我调整一下学习路线，把线性代数放到前面，顺便给点建议", True),
        ("请帮我把学习路线里的第三阶段删掉，或者合并到第四阶段也行", True),
        ("第二阶段是删掉还是后移？", False),
        ("把第二阶段改名为进阶合适吗？", False),
        ("先别改路线，只讨论一下。", False),
    ],
)
def test_roadmap_action_allows_clear_edits_while_blocking_discussions(text: str, expected: bool):
    assert allows_roadmap_draft(text) is expected


# ---------------------------------------------------------------------------
# 7. chat prompt assembly: universal Mermaid diagram hint outside the 5 demos
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "message,expect_mermaid",
    [
        ("为什么矩阵乘法不满足交换律？画个图帮我直观感受下", True),
        ("我只有两分钟，帮我画图解释条件概率", True),
        ("不要画图，只用文字讲条件概率", False),
        ("什么是反向传播？", False),
    ],
)
def test_chat_prompt_universal_visual_diagram_guidance(message: str, expect_mermaid: bool):
    parts = chat._ChatPromptParts(message=message)
    prompt, _, diag = chat.assemble_chat_prompt_with_budget(
        parts=parts,
        context_builder=ContextBuilder(),
        provider=None,
        current_message={"role": "user", "content": parts.message},
        token_budget_override=4000,
    )
    assert ("```mermaid" in prompt) is expect_mermaid
    assert [k for k, v in teaching_demo.PROMPTS.items() if v in prompt] == []
    assert not diag["degraded_to_safe_fallback"]


# ---------------------------------------------------------------------------
# 8. chat_delivery: flexible mindmap trigger, AI tool freedom, zero truncation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "message",
    [
        "帮我画一张进程和线程区别的思维导图",
        "帮我画一张语音识别原理的思维导图",
        "帮我画一张不要太复杂的思维导图",
        "帮我用思维导图梳理一下第二章的知识点",
        "能不能帮我画一张第三章的思维导图？",
        "画个脑图整理一下动态规划",
        "Draw a mindmap of chapter 2",
        "先讲一下第二章，再帮我画一张思维导图",
        "不要画思维导图，只用文字讲",
        "什么是思维导图？怎么画思维导图？",
        "帮我翻译“画一张思维导图”",
    ],
)
def test_chat_delivery_mindmap_natural_phrasings_and_compound(message: str):
    from types import SimpleNamespace
    from app.services.chat_delivery import requested_action

    # Natural prose is never hijacked by requested_action; Coach AI handles it via tools.
    body = SimpleNamespace(
        _resume_source_turn_id=None,
        image_data=None,
        conversation_id=1,
        action=None,
        chat_mode="coach",
        message=message,
    )
    act = requested_action(body, None, None)
    assert act is None

    # Explicit UI button action='mindmap' triggers present_mindmap directly.
    button_body = SimpleNamespace(
        _resume_source_turn_id=None,
        image_data=None,
        conversation_id=1,
        action="mindmap",
        chat_mode="coach",
        message=message,
    )
    button_act = requested_action(button_body, None, None)
    assert button_act is not None and button_act.name == "present_mindmap"


def test_lesson_tools_preserves_present_mindmap_on_explanation_turns():
    from app.services.chat_tool_dispatch import lesson_tools
    from app.services.tool_registry import coach_tools_for_skill

    policy = chat._lesson_turn_policy(
        "我不明白梯度消失，帮我通俗讲一下",
        chat._ChatPromptParts(message="我不明白梯度消失，帮我通俗讲一下"),
    )
    allowed = lesson_tools(coach_tools_for_skill(None), policy)
    assert "present_mindmap" in allowed


def test_without_extra_request_never_truncates_instructional_prose():
    from app.services.chat_delivery import without_extra_request

    for reply in (
        "在使用除法前，一定要检查输入。请先判断分母是否为零。",
        "排查超时问题时，先看日志链路。接下来，请先算一下单次请求和重试的总时间。",
        "配置步骤如下：填写 API Key 并测试连通性。请你选择对应的模型并保存设置。",
        "修改完语法后需要重启。接下来，请解释器重新加载配置文件即可生效。",
    ):
        assert without_extra_request(reply) == reply


# ---------------------------------------------------------------------------
# 9. write drafts & explicit commands: natural requests without false veto
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "message,intent,expected",
    [
        ("能不能把今天聊的要点存成笔记？", "create_note", True),
        ("帮我给线性代数目标加两个练习任务：矩阵乘法和特征值", "create_goal_tasks", True),
        ("今天帮我安排复习矩阵乘法和特征值", "add_daily_plan_items", True),
        ("Save the summary above to my notes please", "create_note", True),
        ("Add reviewing eigenvalues to tomorrow's plan", "add_daily_plan_items", True),
        ("不用记录，只解释", "create_note", False),
        ("我想到一个反例", "create_note", False),
        ("今天的任务完成了吗？", "add_daily_plan_items", False),
        ("怎么创建任务？", "create_goal_tasks", False),
    ],
)
def test_may_propose_write_allows_natural_requests_and_blocks_non_writes(
    message: str, intent: str, expected: bool
):
    from app.services.agent_service import may_propose_write

    assert may_propose_write(message, intent) is expected


def test_explicit_coach_action_allows_technical_terms_with_bie_or_buyao():
    from app.services.explicit_coach_action import explicit_coach_action

    assert explicit_coach_action("记笔记：进程和线程的区别") == (
        "create_note",
        {"title": "进程和线程的区别", "content": "进程和线程的区别"},
    )
    assert explicit_coach_action("记笔记：Python 不要用可变默认参数") == (
        "create_note",
        {"title": "Python 不要用可变默认参数", "content": "Python 不要用可变默认参数"},
    )
    assert explicit_coach_action("记住：我更喜欢不要跳步、慢慢推导") == (
        "remember",
        {
            "key": "learning_preference",
            "category": "preference",
            "value": "我更喜欢不要跳步、慢慢推导",
        },
    )
    # Explicit command vetoes still fall through
    assert explicit_coach_action("记住：我喜欢数学 但不用保存") is None
    assert explicit_coach_action("联网搜索：不要搜概率") is None


# ---------------------------------------------------------------------------
# 10. prompt_intent_service & persona quotes: no concept/tech false triggers
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "message,expected_empty",
    [
        ("什么是 OKR？它在公司里怎么用？", True),
        ("什么是错因分析法？", True),
        ("学习计划怎么制定才科学？", True),
        ("这篇文章里作者很焦虑，心理描写很细腻", True),
        ("帮我讲讲为什么人会出现注意力不集中背后的神经机制", True),
        ("这道题为什么要考我边界条件？", True),
        ("帮我排个学习计划", False),
        ("我最近好累啊，完全学不进去", False),
        ("这道题我错在哪", False),
    ],
)
def test_implicit_prompt_modes_ignore_concept_inquiries_and_third_party_prose(
    message: str, expected_empty: bool
):
    from app.services.prompt_intent_service import detect_implicit_prompt_modes

    modes = detect_implicit_prompt_modes(message)
    assert (len(modes) == 0) is expected_empty, (message, modes)


@pytest.mark.parametrize(
    "message,expected_scene",
    [
        ("为什么深度学习训练时梯度会崩溃？", None),
        ("什么是拖延症的心理学机制？", None),
        ("帮我翻译：I feel burned out", None),
        ("怎么解决 Linux 进程躺平不释放锁的问题", None),
        ("这个动态规划的状态转移太难了，帮我一步步拆解", None),
        ("我今天心态崩了，又做不出来", "frustration"),
        ("我真的学不进去，好累完全没动力", "low_motivation"),
    ],
)
def test_persona_quote_scene_ignores_technical_and_translation_false_positives(
    message: str, expected_scene: str | None
):
    from app.services.coach_persona_quote_service import detect_quote_scene

    assert detect_quote_scene(message) == expected_scene


# ---------------------------------------------------------------------------
# 11. side_thread, g7_chat denied method, and MCP memory fallback
# ---------------------------------------------------------------------------


def test_side_thread_overlap_overrides_polite_prefix():
    from app.services.side_thread_service import (
        SIDE_KIND_BLOCKING_PREREQ,
        SIDE_KIND_PARKED_TANGENT,
        classify_side_question,
    )

    ctx = "我们在学 Transformer 注意力机制和梯度裁剪"
    assert classify_side_question("顺便问一下，这个梯度裁剪具体怎么实现？", main_context=ctx) == SIDE_KIND_BLOCKING_PREREQ
    assert classify_side_question("我想延伸一下，刚才提到的注意力机制为什么缩放根号 d？", main_context=ctx) == SIDE_KIND_BLOCKING_PREREQ
    assert classify_side_question("先暂存一下，以后再聊梯度裁剪", main_context=ctx) == SIDE_KIND_PARKED_TANGENT


@pytest.mark.parametrize(
    "message,expected",
    [
        ("别老给我画图了，我直接看公式就行", "diagram"),
        ("我不喜欢看图，直接用文字讲吧", "diagram"),
        ("以后别用反例了，我容易绕晕", "contrastive_examples"),
        ("别再以为我喜欢看图解了", "diagram"),
        ("我喜欢看图吗？", None),
    ],
)
def test_g7_denied_method_accepts_natural_rejections(message: str, expected: str | None):
    from app.services.g7_chat_service import _denied_method

    assert _denied_method(message) == expected


@pytest.mark.asyncio
async def test_memory_service_does_not_override_empty_llm_result_and_filters_heuristic():
    from app.services import memory_service

    assert memory_service._heuristic_extract_facts("你觉得我喜欢什么？") == []
    assert memory_service._heuristic_extract_facts("我不是说我喜欢刷题") == []
    assert memory_service._heuristic_extract_facts("我喜欢你刚才举的这个例子") == []
    assert memory_service._heuristic_extract_facts("我想要知道为什么分母不能为零") == []
    valid = memory_service._heuristic_extract_facts("我喜欢先看具体例子再推导公式")
    assert len(valid) == 1 and valid[0]["memory_value"] == "先看具体例子再推导公式"

    fake_db = MagicMock()
    with (
        patch.object(memory_service, "expire_memory_facts", AsyncMock()),
        patch.object(memory_service, "_extract_facts_with_llm", AsyncMock(return_value=[])),
        patch.object(memory_service, "_heuristic_extract_facts") as mock_heur,
    ):
        await memory_service.upsert_user_memories_from_turn(
            1, "我喜欢先看具体例子再推导公式", "好的", fake_db, user_id=1
        )
    mock_heur.assert_not_called()
