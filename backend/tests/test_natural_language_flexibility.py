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
