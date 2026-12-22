"""Tests for silent AI call resilience: timeout retry and error handling."""
from __future__ import annotations

import asyncio
import json
import logging
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from app.services.silent_ai_policy import (
    call_silent_chat,
    call_silent_chat_with_retry,
    silent_output_budget,
)
from app.services.cross_domain_transfer_service import (
    _fetch_llm_concept_enrichments,
    _verify_bridge_with_llm,
)
from app.services.memory_compaction_service import (
    _propose_semantic_groups_with_llm,
)


class FakeProvider:
    """Fake provider for testing without network calls."""

    def __init__(self, responses=None, side_effect=None):
        self.responses = responses or []
        self.side_effect = side_effect
        self.call_count = 0
        self.max_output_tokens = 4096
        self.model = "test-model"
        self.api_protocol = "chat"

    async def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        system_prompt: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        reasoning_effort: str | None = None,
    ) -> str:
        self.call_count += 1
        if self.side_effect:
            if callable(self.side_effect):
                return await self.side_effect()
            raise self.side_effect
        if self.responses:
            return self.responses.pop(0)
        return '{"items": []}'


def make_concept(**kwargs):
    """Helper to create a concept-like SimpleNamespace with required fields."""
    defaults = {
        "domain_tag": "",
        "structural_archetype": "",
        "mechanism_abstract": "",
    }
    defaults.update(kwargs)
    return SimpleNamespace(**defaults)


def make_memory(**kwargs):
    """Helper to create a memory-like SimpleNamespace with required fields."""
    defaults = {
        "id": 1,
        "category": "preference",
        "material_id": 1,
        "memory_key": "test",
        "memory_value": "记忆内容",
        "confidence": 0.8,
        "is_locked": 0,
        "status": "active",
        "last_seen_at": None,
        "updated_at": None,
        "created_at": None,
    }
    defaults.update(kwargs)
    return SimpleNamespace(**defaults)


@pytest.mark.asyncio
async def test_call_silent_chat_with_retry_success_first_attempt(caplog):
    """Test that successful call on first attempt returns result without retry."""
    provider = FakeProvider(responses=['{"result": "success"}'])
    caplog.set_level(logging.WARNING)

    result = await call_silent_chat_with_retry(
        provider,
        [{"role": "user", "content": "test"}],
        system_prompt="test",
        timeout=10.0,
        stage="test_stage",
    )

    assert result == '{"result": "success"}'
    assert provider.call_count == 1
    # No warning should be logged for successful call
    warning_logs = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warning_logs) == 0


@pytest.mark.asyncio
async def test_call_silent_chat_with_retry_timeout_then_success(caplog):
    """Test retry on timeout then success on second attempt."""
    call_count = 0

    async def side_effect():
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            raise asyncio.TimeoutError("timeout")
        return '{"result": "success on retry"}'

    provider = FakeProvider(side_effect=side_effect)
    caplog.set_level(logging.WARNING)

    result = await call_silent_chat_with_retry(
        provider,
        [{"role": "user", "content": "test"}],
        system_prompt="test",
        timeout=10.0,
        max_attempts=2,
        stage="test_stage",
    )

    assert result == '{"result": "success on retry"}'
    assert provider.call_count == 2
    # Should have one warning for the timeout
    warning_logs = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warning_logs) == 1
    assert "timeout" in warning_logs[0].message.lower()
    assert "attempt 1/2" in warning_logs[0].message
    assert "test_stage" in warning_logs[0].message


@pytest.mark.asyncio
async def test_call_silent_chat_with_retry_timeout_exhausted(caplog):
    """Test that after max retries, timeout exception is raised."""
    provider = FakeProvider(side_effect=asyncio.TimeoutError("timeout"))
    caplog.set_level(logging.WARNING)

    with pytest.raises(asyncio.TimeoutError):
        await call_silent_chat_with_retry(
            provider,
            [{"role": "user", "content": "test"}],
            system_prompt="test",
            timeout=10.0,
            max_attempts=2,
            stage="test_stage",
        )

    assert provider.call_count == 2
    warning_logs = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warning_logs) == 2  # One for each attempt
    assert "attempt 1/2" in warning_logs[0].message
    assert "attempt 2/2" in warning_logs[1].message


@pytest.mark.asyncio
async def test_call_silent_chat_with_retry_non_timeout_exception_no_retry(caplog):
    """Test that non-timeout exceptions are not retried."""
    provider = FakeProvider(side_effect=RuntimeError("provider error"))
    caplog.set_level(logging.WARNING)

    with pytest.raises(RuntimeError, match="provider error"):
        await call_silent_chat_with_retry(
            provider,
            [{"role": "user", "content": "test"}],
            system_prompt="test",
            timeout=10.0,
            max_attempts=2,
            stage="test_stage",
        )

    assert provider.call_count == 1  # Only one attempt, no retry
    warning_logs = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warning_logs) == 1
    assert "attempt 1/2" in warning_logs[0].message
    assert "RuntimeError" in warning_logs[0].message


@pytest.mark.asyncio
async def test_concept_structure_enrichment_timeout_then_success(caplog):
    """Test _fetch_llm_concept_enrichments retries on timeout then succeeds."""
    call_count = 0

    async def side_effect():
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            raise asyncio.TimeoutError("timeout")
        return '{"items": [{"id": 1, "domain_tag": "生物学", "structural_archetype": "weight_adaptation", "mechanism_abstract": "连接强度随活动与反馈变化"}]}'

    provider = FakeProvider(side_effect=side_effect)
    candidates = [make_concept(id=1, name="Test Concept", description="Test description")]
    caplog.set_level(logging.WARNING)

    result = await _fetch_llm_concept_enrichments(provider, candidates)

    assert result == {
        1: {
            "domain_tag": "生物学",
            "structural_archetype": "weight_adaptation",
            "mechanism_abstract": "连接强度随活动与反馈变化",
        }
    }
    assert call_count == 2
    warning_logs = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warning_logs) == 1
    assert "timeout" in warning_logs[0].message.lower()
    assert "concept_structure_enrichment" in warning_logs[0].message


@pytest.mark.asyncio
async def test_concept_structure_enrichment_timeout_exhausted_returns_empty(caplog):
    """Test _fetch_llm_concept_enrichments returns {} after retries exhausted."""
    provider = FakeProvider(side_effect=asyncio.TimeoutError("timeout"))
    candidates = [make_concept(id=1, name="Test Concept", description="Test description")]
    caplog.set_level(logging.WARNING)

    result = await _fetch_llm_concept_enrichments(provider, candidates)

    assert result == {}
    # The provider is called via _call_provider_chat which uses call_silent_chat_with_retry
    # with max_attempts=2 by default, so 2 calls
    warning_logs = [r for r in caplog.records if r.levelno >= logging.WARNING]
    # One warning per attempt
    assert len(warning_logs) >= 1


@pytest.mark.asyncio
async def test_cross_domain_bridge_verify_timeout_then_success(caplog):
    """Test _verify_bridge_with_llm retries on timeout then succeeds."""
    call_count = 0

    async def side_effect():
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            raise asyncio.TimeoutError("timeout")
        return '{"is_isomorphic": true, "shared_mechanism": "输入按权重汇聚，按误差反馈调整权重", "key_difference": "生物突触使用局部机制，反向传播使用全局梯度", "confidence": 0.9}'

    provider = FakeProvider(side_effect=side_effect)
    source = make_concept(
        domain_tag="生物学",
        name="突触可塑性",
        description="连接强度随活动变化",
        structural_archetype="weight_adaptation",
        mechanism_abstract="连接强度随活动与反馈变化",
    )
    target = make_concept(
        domain_tag="计算机",
        name="反向传播",
        description="根据误差调整权重",
        structural_archetype="weight_adaptation",
        mechanism_abstract="输入按连接权重汇聚，根据误差反馈调整权重",
    )
    caplog.set_level(logging.WARNING)

    result = await _verify_bridge_with_llm(provider, source, target)

    assert result is not None
    shared, difference, confidence = result
    assert "输入按权重汇聚" in shared
    assert "局部机制" in difference
    assert confidence == 0.9
    assert call_count == 2
    warning_logs = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warning_logs) == 1
    assert "timeout" in warning_logs[0].message.lower()
    assert "cross_domain_bridge_verify" in warning_logs[0].message


@pytest.mark.asyncio
async def test_cross_domain_bridge_verify_timeout_exhausted_returns_none(caplog):
    """Test _verify_bridge_with_llm returns None after retries exhausted."""
    provider = FakeProvider(side_effect=asyncio.TimeoutError("timeout"))
    source = make_concept(
        domain_tag="生物学",
        name="突触可塑性",
        description="连接强度随活动变化",
        structural_archetype="weight_adaptation",
        mechanism_abstract="连接强度随活动与反馈变化",
    )
    target = make_concept(
        domain_tag="计算机",
        name="反向传播",
        description="根据误差调整权重",
        structural_archetype="weight_adaptation",
        mechanism_abstract="输入按连接权重汇聚，根据误差反馈调整权重",
    )
    caplog.set_level(logging.WARNING)

    result = await _verify_bridge_with_llm(provider, source, target)

    assert result is None
    warning_logs = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warning_logs) >= 1


@pytest.mark.asyncio
async def test_memory_compaction_timeout_then_success(caplog):
    """Test _propose_semantic_groups_with_llm retries on timeout then succeeds."""
    call_count = 0

    async def side_effect():
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            raise asyncio.TimeoutError("timeout")
        return json.dumps({
            "groups": [{
                "source_ids": [1, 2],
                "compaction_type": "dedupe",
                "confidence": 0.95,
                "risk_level": "low",
                "has_true_conflict": False,
                "generalized_scope": "material",
                "title": "测试合并",
                "reason": "语义重合",
                "proposed_value": "合并后的记忆内容",
            }]
        })

    mock_db = AsyncMock()
    mock_db.new = False
    mock_db.dirty = False
    mock_db.deleted = False
    mock_db.in_nested_transaction = lambda: False

    provider = FakeProvider(side_effect=side_effect)
    memories = [make_memory(id=1), make_memory(id=2)]
    caplog.set_level(logging.WARNING)

    result = await _propose_semantic_groups_with_llm(
        mock_db, 1, memories, provider=provider, release_db_during_llm=False
    )

    assert len(result) == 1
    assert result[0][1] == "dedupe"
    assert result[0][2] == "合并后的记忆内容"
    assert call_count == 2
    warning_logs = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warning_logs) == 1
    assert "timeout" in warning_logs[0].message.lower()
    assert "memory_semantic_compaction" in warning_logs[0].message


@pytest.mark.asyncio
async def test_memory_compaction_timeout_exhausted_returns_empty(caplog):
    """Test _propose_semantic_groups_with_llm returns [] after retries exhausted."""
    mock_db = AsyncMock()
    mock_db.new = False
    mock_db.dirty = False
    mock_db.deleted = False
    mock_db.in_nested_transaction = lambda: False

    provider = FakeProvider(side_effect=asyncio.TimeoutError("timeout"))
    # Need 2 memories or chapter binding to trigger LLM call
    memories = [make_memory(id=1), make_memory(id=2)]
    caplog.set_level(logging.WARNING)

    result = await _propose_semantic_groups_with_llm(
        mock_db, 1, memories, provider=provider, release_db_during_llm=False
    )

    assert result == []
    warning_logs = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warning_logs) >= 1


@pytest.mark.asyncio
async def test_memory_compaction_non_timeout_exception_no_retry(caplog):
    """Test _propose_semantic_groups_with_llm doesn't retry on non-timeout errors."""
    mock_db = AsyncMock()
    mock_db.new = False
    mock_db.dirty = False
    mock_db.deleted = False
    mock_db.in_nested_transaction = lambda: False

    provider = FakeProvider(side_effect=RuntimeError("provider error"))
    # Need 2 memories or chapter binding to trigger LLM call
    memories = [make_memory(id=1), make_memory(id=2)]
    caplog.set_level(logging.WARNING)

    result = await _propose_semantic_groups_with_llm(
        mock_db, 1, memories, provider=provider, release_db_during_llm=False
    )

    assert result == []
    warning_logs = [r for r in caplog.records if r.levelno >= logging.WARNING]
    # helper 层记录一次调用失败，业务层再记录一次跳过原因（不再重试）
    assert len(warning_logs) == 2
    assert any("RuntimeError" in r.message for r in warning_logs)
    assert any("memory_semantic_compaction" in r.message for r in warning_logs)


@pytest.mark.asyncio
async def test_silent_output_budget_preserves_provider_max_tokens():
    """Test that silent_output_budget doesn't exceed provider's max_output_tokens."""
    # Use a reasoning model to trigger needs_headroom=True
    provider = SimpleNamespace(
        max_output_tokens=2000,
        model="test-model-r1",  # Contains '-r1' which triggers reasoning headroom
        api_protocol="chat",
    )
    # Even with high reasoning_max_tokens, should not exceed provider ceiling
    effective, effort = silent_output_budget(provider, 1200, reasoning_max_tokens=2400)
    assert effective == 2000  # Capped at provider's max_output_tokens

    # Without provider limit, should use desired value (reasoning_max_tokens)
    provider_no_limit = SimpleNamespace(
        max_output_tokens=None,
        model="test-model-r1",
        api_protocol="chat",
    )
    effective, effort = silent_output_budget(provider_no_limit, 1200, reasoning_max_tokens=2400)
    assert effective == 2400  # Uses reasoning_max_tokens

    # Non-reasoning model with provider limit: base_max_tokens=1200 低于上限 1500，取 base
    provider_normal = SimpleNamespace(
        max_output_tokens=1500,
        model="normal-model",
        api_protocol="chat",
    )
    effective, effort = silent_output_budget(provider_normal, 1200, reasoning_max_tokens=2400)
    assert effective == 1200

    # Non-reasoning model without provider limit
    provider_normal_no_limit = SimpleNamespace(
        max_output_tokens=None,
        model="normal-model",
        api_protocol="chat",
    )
    effective, effort = silent_output_budget(provider_normal_no_limit, 1200, reasoning_max_tokens=2400)
    assert effective == 1200  # Uses base_max_tokens (max of base and 900)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])