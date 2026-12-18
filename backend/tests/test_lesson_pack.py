"""Lesson pack generation tests: mental_model and quick_checks contract."""
from __future__ import annotations

import json
from unittest.mock import AsyncMock, patch

import pytest
from pydantic import ValidationError

from app.schemas.lesson import LessonPack, LessonQuickCheck, LessonTerm
from app.services.lesson_pack import _GeneratedLesson, _prompt, generate_lesson_pack


def _make_chapter_material():
    class FakeChapter:
        id = 1
        title = "测试章节"
        content = "章节内容"

    class FakeMaterial:
        id = 1
        title = "测试教材"

    return FakeChapter(), FakeMaterial()


class TestLessonPackSchema:
    """Tests for the LessonPack schema with new fields."""

    def test_new_fields_have_defaults(self):
        """Old lesson_json without new fields must parse successfully."""
        from app.utils.utc import utc_now_db
        old_json = {
            "objective": "测试目标",
            "key_points": ["要点1", "要点2", "要点3"],
            "terms": [
                {"term": "术语1", "definition": "定义1", "page": 1},
                {"term": "术语2", "definition": "定义2", "page": 2},
                {"term": "术语3", "definition": "定义3", "page": 3},
            ],
            "summary": "测试摘要",
            "generated_at": utc_now_db(),
        }
        pack = LessonPack.model_validate(old_json)
        assert pack.mental_model is None
        assert pack.quick_checks == []

    def test_new_fields_accept_values(self):
        """New fields should accept provided values."""
        from app.utils.utc import utc_now_db
        new_json = {
            "objective": "测试目标",
            "key_points": ["要点1", "要点2", "要点3"],
            "terms": [
                {"term": "术语1", "definition": "定义1", "page": 1},
                {"term": "术语2", "definition": "定义2", "page": 2},
                {"term": "术语3", "definition": "定义3", "page": 3},
            ],
            "summary": "测试摘要",
            "generated_at": utc_now_db(),
            "mental_model": "这是核心机制",
            "quick_checks": [
                {"question": "问题1", "answer": "答案1"},
                {"question": "问题2", "answer": "答案2"},
                {"question": "问题3", "answer": "答案3"},
            ],
        }
        pack = LessonPack.model_validate(new_json)
        assert pack.mental_model == "这是核心机制"
        assert len(pack.quick_checks) == 3
        assert all(isinstance(qc, LessonQuickCheck) for qc in pack.quick_checks)

    def test_quick_checks_max_length_3(self):
        """quick_checks must have at most 3 items."""
        from app.utils.utc import utc_now_db
        with pytest.raises(ValidationError):
            LessonPack.model_validate({
                "objective": "测试目标",
                "key_points": ["要点1", "要点2", "要点3"],
                "terms": [
                    {"term": "术语1", "definition": "定义1", "page": 1},
                    {"term": "术语2", "definition": "定义2", "page": 2},
                    {"term": "术语3", "definition": "定义3", "page": 3},
                ],
                "summary": "测试摘要",
                "generated_at": utc_now_db(),
                "quick_checks": [
                    {"question": "问题1", "answer": "答案1"},
                    {"question": "问题2", "answer": "答案2"},
                    {"question": "问题3", "answer": "答案3"},
                    {"question": "问题4", "answer": "答案4"},
                ],
            })


class TestGeneratedLessonSchema:
    """Tests for the internal _GeneratedLesson schema validation."""

    def test_requires_mental_model_and_exactly_3_quick_checks(self):
        """_GeneratedLesson must enforce mental_model and exactly 3 quick_checks."""
        base_terms = [
            {"term": "t1", "definition": "d1", "page": 1},
            {"term": "t2", "definition": "d2", "page": 2},
            {"term": "t3", "definition": "d3", "page": 3},
        ]
        # Missing mental_model
        with pytest.raises(ValidationError):
            _GeneratedLesson.model_validate({
                "objective": "目标",
                "key_points": ["1", "2", "3"],
                "terms": base_terms,
                "summary": "摘要",
                "quick_checks": [
                    {"question": "q1", "answer": "a1"},
                    {"question": "q2", "answer": "a2"},
                    {"question": "q3", "answer": "a3"},
                ],
            })

        # Only 2 quick_checks
        with pytest.raises(ValidationError):
            _GeneratedLesson.model_validate({
                "objective": "目标",
                "key_points": ["1", "2", "3"],
                "terms": base_terms,
                "summary": "摘要",
                "mental_model": "模型",
                "quick_checks": [
                    {"question": "q1", "answer": "a1"},
                    {"question": "q2", "answer": "a2"},
                ],
            })

        # Empty answer
        with pytest.raises(ValidationError):
            _GeneratedLesson.model_validate({
                "objective": "目标",
                "key_points": ["1", "2", "3"],
                "terms": base_terms,
                "summary": "摘要",
                "mental_model": "模型",
                "quick_checks": [
                    {"question": "q1", "answer": "a1"},
                    {"question": "q2", "answer": "a2"},
                    {"question": "q3", "answer": ""},
                ],
            })

        # Valid case
        valid = _GeneratedLesson.model_validate({
            "objective": "目标",
            "key_points": ["1", "2", "3"],
            "terms": base_terms,
            "summary": "摘要",
            "mental_model": "核心机制",
            "quick_checks": [
                {"question": "q1", "answer": "a1"},
                {"question": "q2", "answer": "a2"},
                {"question": "q3", "answer": "a3"},
            ],
        })
        assert valid.mental_model == "核心机制"
        assert len(valid.quick_checks) == 3

    def test_quick_check_question_answer_length_limits(self):
        """question <= 500, answer <= 2000."""
        # Question too long
        with pytest.raises(ValidationError):
            _GeneratedLesson.model_validate({
                "objective": "目标",
                "key_points": ["1", "2", "3"],
                "terms": [{"term": "t", "definition": "d", "page": 1}],
                "summary": "摘要",
                "mental_model": "模型",
                "quick_checks": [
                    {"question": "q" * 501, "answer": "a1"},
                    {"question": "q2", "answer": "a2"},
                    {"question": "q3", "answer": "a3"},
                ],
            })

        # Answer too long
        with pytest.raises(ValidationError):
            _GeneratedLesson.model_validate({
                "objective": "目标",
                "key_points": ["1", "2", "3"],
                "terms": [{"term": "t", "definition": "d", "page": 1}],
                "summary": "摘要",
                "mental_model": "模型",
                "quick_checks": [
                    {"question": "q1", "answer": "a" * 2001},
                    {"question": "q2", "answer": "a2"},
                    {"question": "q3", "answer": "a3"},
                ],
            })


class TestPromptContract:
    """Tests to ensure the prompt contains required contract language."""

    def test_prompt_contains_mental_model_and_quick_checks(self):
        """Prompt must mention mental_model, quick_checks, and exactly 3 requirements."""
        chapter, material = _make_chapter_material()
        prompt_text = _prompt(chapter, material, "zh", "测试内容")

        assert "mental_model" in prompt_text
        assert "quick_checks" in prompt_text
        assert "恰好 3 条" in prompt_text or "exactly 3" in prompt_text
        assert "对齐" in prompt_text or "align" in prompt_text
        assert "原文依据" in prompt_text or "source" in prompt_text.lower()
        # 关键信息提炼要求：场景、影响因素、方法考虑因素与适用边界。
        assert "applicable scenarios" in prompt_text
        assert "main factors" in prompt_text.replace("main\n  factors", "main factors") or "main factors" in prompt_text
        assert "applicability boundary" in prompt_text or "applicability boundaries" in prompt_text
        assert "paraphrase the chapter abstract" in prompt_text


class TestGenerateLessonPack:
    """Integration tests for generate_lesson_pack with mocked provider."""

    @pytest.mark.asyncio
    async def test_normal_generation_returns_mental_model_and_3_quick_checks(self):
        """Normal generation should return mental_model and 3 quick_checks in order."""
        chapter, material = _make_chapter_material()

        generated_json = {
            "objective": "目标",
            "key_points": ["要点1", "要点2", "要点3"],
            "terms": [
                {"term": "术语1", "definition": "定义1", "page": 1},
                {"term": "术语2", "definition": "定义2", "page": 2},
                {"term": "术语3", "definition": "定义3", "page": 3},
            ],
            "summary": "摘要",
            "mental_model": "这是核心因果机制",
            "quick_checks": [
                {"question": "问题1：解释要点1", "answer": "答案1有原文依据"},
                {"question": "问题2：预测要点2", "answer": "答案2有原文依据"},
                {"question": "问题3：应用要点3", "answer": "答案3有原文依据"},
            ],
        }

        class MockProvider:
            model = "test-model"

            async def chat(self, messages=None, system_prompt=None, **_kwargs):
                return json.dumps(generated_json, ensure_ascii=False)

        provider = MockProvider()
        result = await generate_lesson_pack(provider, chapter, material, "zh")

        assert result.mental_model == "这是核心因果机制"
        assert len(result.quick_checks) == 3
        assert result.quick_checks[0].question == "问题1：解释要点1"
        assert result.quick_checks[1].question == "问题2：预测要点2"
        assert result.quick_checks[2].question == "问题3：应用要点3"

    @pytest.mark.asyncio
    async def test_missing_mental_model_retries_then_fails(self):
        """Missing mental_model should retry once then raise ValueError."""
        chapter, material = _make_chapter_material()

        # First attempt: missing mental_model
        bad_json = {
            "objective": "目标",
            "key_points": ["要点1", "要点2", "要点3"],
            "terms": [{"term": "术语1", "definition": "定义1", "page": 1}],
            "summary": "摘要",
            "quick_checks": [
                {"question": "q1", "answer": "a1"},
                {"question": "q2", "answer": "a2"},
                {"question": "q3", "answer": "a3"},
            ],
        }

        class MockProvider:
            model = "test-model"
            calls = 0

            async def chat(self, messages=None, system_prompt=None, **_kwargs):
                self.calls += 1
                return json.dumps(bad_json, ensure_ascii=False)

        provider = MockProvider()
        with pytest.raises(ValueError, match="课时包生成失败"):
            await generate_lesson_pack(provider, chapter, material, "zh")
        assert provider.calls == 2  # Retried once

    @pytest.mark.asyncio
    async def test_only_2_quick_checks_retries_then_fails(self):
        """Only 2 quick_checks should retry once then raise ValueError."""
        chapter, material = _make_chapter_material()

        bad_json = {
            "objective": "目标",
            "key_points": ["要点1", "要点2", "要点3"],
            "terms": [{"term": "术语1", "definition": "定义1", "page": 1}],
            "summary": "摘要",
            "mental_model": "模型",
            "quick_checks": [
                {"question": "q1", "answer": "a1"},
                {"question": "q2", "answer": "a2"},
            ],
        }

        class MockProvider:
            model = "test-model"
            calls = 0

            async def chat(self, messages=None, system_prompt=None, **_kwargs):
                self.calls += 1
                return json.dumps(bad_json, ensure_ascii=False)

        provider = MockProvider()
        with pytest.raises(ValueError, match="课时包生成失败"):
            await generate_lesson_pack(provider, chapter, material, "zh")
        assert provider.calls == 2

    @pytest.mark.asyncio
    async def test_empty_answer_retries_then_fails(self):
        """Empty answer should retry once then raise ValueError."""
        chapter, material = _make_chapter_material()

        bad_json = {
            "objective": "目标",
            "key_points": ["要点1", "要点2", "要点3"],
            "terms": [{"term": "术语1", "definition": "定义1", "page": 1}],
            "summary": "摘要",
            "mental_model": "模型",
            "quick_checks": [
                {"question": "q1", "answer": "a1"},
                {"question": "q2", "answer": "a2"},
                {"question": "q3", "answer": ""},  # Empty answer
            ],
        }

        class MockProvider:
            model = "test-model"
            calls = 0

            async def chat(self, messages=None, system_prompt=None, **_kwargs):
                self.calls += 1
                return json.dumps(bad_json, ensure_ascii=False)

        provider = MockProvider()
        with pytest.raises(ValueError, match="课时包生成失败"):
            await generate_lesson_pack(provider, chapter, material, "zh")
        assert provider.calls == 2


if __name__ == "__main__":
    pytest.main([__file__, "-v"])