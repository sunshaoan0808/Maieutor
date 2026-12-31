"""FailoverAIProvider 必须与 base.AIProvider.chat(messages, system_prompt=...) 同签名。

历史上它的 chat 只声明了 **kwargs，review.py / chapter_quiz_ai.py 按基类约定传位置参数
就抛 TypeError，被上层 except 吞成 503 generation_unavailable。这里锁死回归。
"""
import pytest

from app.ai.failover import FailoverAIProvider


class Recorder:
    provider_name = "primary"
    model = "fake"

    def __init__(self):
        self.calls = []


class PositionalProvider(Recorder):
    async def chat(self, messages, system_prompt=None, **_kwargs):
        self.calls.append((messages, system_prompt))
        return "ok"


class KeywordOnlyProvider(Recorder):
    async def chat(self, **kwargs):
        self.calls.append((kwargs.get("messages"), kwargs.get("system_prompt")))
        return "ok"


@pytest.mark.parametrize("provider_cls", [PositionalProvider, KeywordOnlyProvider])
@pytest.mark.asyncio
async def test_chat_accepts_positional_messages(provider_cls):
    inner = provider_cls()
    provider = FailoverAIProvider(inner, db=None, user_id=1)
    messages = [{"role": "user", "content": "hi"}]

    assert await provider.chat(messages, system_prompt="zh") == "ok"
    assert inner.calls == [(messages, "zh")]


@pytest.mark.asyncio
async def test_chat_keyword_messages_still_work():
    inner = PositionalProvider()
    provider = FailoverAIProvider(inner, db=None, user_id=1)
    messages = [{"role": "user", "content": "hi"}]

    assert await provider.chat(messages=messages, system_prompt="zh") == "ok"
    assert inner.calls == [(messages, "zh")]
