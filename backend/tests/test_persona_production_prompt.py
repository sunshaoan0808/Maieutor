import pytest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from app.routers.chat import ChatRequest, chat_send_sync, _resolve_materials_and_build_prompt
from app.routers.prompt_templates import DEFAULT_PROMPTS
from app.services.coach_answer_feedback import (
    COACH_PRACTICE_INSTRUCTIONS,
    COACH_PRACTICE_INSTRUCTIONS_NO_TOOLS,
)
from scripts.coach_persona_eval_context import evaluation_account, production_persona_prompt
from scripts.evaluate_coach_personas import FIXTURE


@pytest.mark.asyncio
@pytest.mark.parametrize("locale", ["zh-CN", "en-US"])
@pytest.mark.parametrize("persona_id", ["kind-mentor", "tough-love", "calm-tutor"])
async def test_acceptance_uses_real_default_template_feedback_and_persona(locale, persona_id):
    async with evaluation_account(locale, persona_id, FIXTURE) as (db, user_id):
        prompt = await production_persona_prompt(db, user_id, "Tool Calling", locale)
    assert DEFAULT_PROMPTS["coach"] in prompt
    assert COACH_PRACTICE_INSTRUCTIONS in prompt
    assert "你的风格：" not in DEFAULT_PROMPTS["coach"]
    assert "{user_message}" not in DEFAULT_PROMPTS["coach"]
    assert "用户状态不好：先共情" in prompt
    assert prompt.index("【安全和事实") < prompt.index("核心原则：")
    assert prompt.index(COACH_PRACTICE_INSTRUCTIONS) < prompt.index("【教练人格")
    assert prompt.count("【教练人格") == 1
    assert "固定验收记录" in prompt


@pytest.mark.asyncio
async def test_send_sync_practice_feedback_has_no_write_tool_instructions():
    provider = SimpleNamespace(
        chat=AsyncMock(return_value="✅ 正确"),
        close=AsyncMock(),
        max_context_tokens=None,
        last_response_truncated=False,
    )
    async with evaluation_account("zh-CN", "kind-mentor", FIXTURE) as (db, user_id):
        with patch("app.routers.chat.AIProviderFactory.create_provider", AsyncMock(return_value=provider)):
            result = await chat_send_sync(
                ChatRequest(message="Tool Calling", chat_mode="coach"),
                db=db, current_user=SimpleNamespace(id=user_id),
            )
        streaming_prompt, _, _ = await _resolve_materials_and_build_prompt(
            "Tool Calling", [], None, db, user_id, chat_mode="coach",
        )
    assert result.reply == "✅ 正确"
    prompt = provider.chat.call_args.kwargs["system_prompt"]
    assert COACH_PRACTICE_INSTRUCTIONS_NO_TOOLS in prompt
    assert "record_practice_result" not in prompt
    assert "add_wrong_question" not in prompt
    assert "当前对话没有保存工具" in prompt
    assert "不得声称已记录练习、掌握度已更新或已加入错题本" in prompt
    assert "普通聊天、用户提问、AI自己的例子都不是用户作答" in prompt
    assert "不得据此创建目标或任务" in prompt
    assert prompt.index(COACH_PRACTICE_INSTRUCTIONS_NO_TOOLS) < prompt.index("【教练人格")
    assert COACH_PRACTICE_INSTRUCTIONS in streaming_prompt
    assert "record_practice_result" in streaming_prompt
    assert "add_wrong_question" in streaming_prompt
    assert streaming_prompt.index("【安全和事实") < streaming_prompt.index("核心原则：")
    assert streaming_prompt.index("核心原则：") < streaming_prompt.index(COACH_PRACTICE_INSTRUCTIONS)
    assert streaming_prompt.index(COACH_PRACTICE_INSTRUCTIONS) < streaming_prompt.index("【教练人格")
