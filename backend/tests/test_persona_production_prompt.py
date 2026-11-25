import pytest

from app.routers.prompt_templates import DEFAULT_PROMPTS
from app.services.coach_answer_feedback import COACH_PRACTICE_INSTRUCTIONS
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
