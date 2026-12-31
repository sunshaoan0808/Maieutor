import json
from types import SimpleNamespace

import pytest

from app.services.course_outcomes import generate_course_outcomes


class StubProvider:
    def __init__(self, payload):
        self.payload = payload
        self.calls = 0

    async def chat(self, *, messages, system_prompt=None):
        self.calls += 1
        return json.dumps(self.payload, ensure_ascii=False)


@pytest.mark.asyncio
async def test_generate_course_outcomes_binds_known_lessons_and_caps_five():
    provider = StubProvider({
        "outcomes": [
            {"text": "能解释材料选择与工艺窗口", "lesson_ids": [1, 2]},
            {"text": "能诊断常见焊接缺陷", "lesson_ids": [3, 999]},
            {"text": "能设计一次验证实验", "lesson_ids": [3]},
            {"text": "能说明失效边界", "lesson_ids": [1]},
            {"text": "能完成综合小测", "lesson_ids": [2]},
            {"text": "多余第六条", "lesson_ids": [1]},
        ]
    })
    chapters = [
        SimpleNamespace(id=1, title="第1章 基础", lesson_json={"objective": "解释工艺窗口"}),
        SimpleNamespace(id=2, title="第2章 工艺", lesson_json=None),
        SimpleNamespace(id=3, title="第3章 缺陷", lesson_json=None),
    ]
    outcomes = await generate_course_outcomes(
        provider, SimpleNamespace(id=1, title="SMT 入门"), SimpleNamespace(title="SMT 教材"), chapters
    )
    assert provider.calls == 1
    assert len(outcomes) == 5
    assert outcomes[0]["lesson_ids"] == [1, 2]
    assert outcomes[1]["lesson_ids"] == [3]


@pytest.mark.asyncio
async def test_generate_course_outcomes_fails_closed_under_three():
    provider = StubProvider({"outcomes": [{"text": "只有一条", "lesson_ids": [1]}]})
    chapters = [SimpleNamespace(id=1, title="第1章 基础", lesson_json=None)]
    with pytest.raises(ValueError, match="课程目标生成失败"):
        await generate_course_outcomes(
            provider, SimpleNamespace(id=1, title="课"), SimpleNamespace(title="资料"), chapters
        )
    assert provider.calls == 2
