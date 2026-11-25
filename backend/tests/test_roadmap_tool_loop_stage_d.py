"""Full protocol-level function-calling handoff for roadmap draft tools."""
from types import SimpleNamespace

import pytest

from app.ai.codecs import ChatCompletionsCodec
from app.ai.codecs.base import NormalizedEvent
from app.ai.model_profile import resolve_profile
from app.ai.turn_runtime import run_turn
from app.services.tool_registry import coach_tools_for_skill, COACH_ROADMAP_TOOLS


@pytest.mark.asyncio
async def test_roadmap_draft_tool_call_emits_steps_and_dispatches_with_call_id():
    codec = ChatCompletionsCodec()
    provider = SimpleNamespace(
        codec=codec, model="fake-model", model_profile=resolve_profile("", "fake-model"),
        record_last_usage=lambda **kwargs: None,
    )
    tools = coach_tools_for_skill({"id": "roadmap", "source": "builtin"})
    assert {"get_learning_roadmap", "prepare_roadmap_changes"}.issubset(tools)
    seen = []
    count = 0

    async def stream(provider, codec, body):
        nonlocal count
        count += 1
        if count == 1:
            yield NormalizedEvent("ToolCallDone", {
                "id": "tool-roadmap-1", "name": "prepare_roadmap_changes",
                "arguments": {
                    "goal_id": 2, "expected_active_version_id": 7,
                    "operations": [{
                        "action": "node_edit", "node_key": "v2_A02",
                        "assessment_criteria": "六类严格校验加回归",
                    }],
                },
            })
            yield NormalizedEvent("Stop", {"reason": "tool_use"})
        else:
            yield NormalizedEvent("TextDelta", {
                "text": "草案已创建，请打开 /roadmap?goal_id=2&draft=21 检查，正式路线未变。",
            })
            yield NormalizedEvent("Stop", {"reason": "end"})

    async def dispatch(name, args, *, call_id=None):
        seen.append((name, args, call_id))
        return {
            "type": "roadmap_draft_ready", "draft_id": 21,
            "preview_path": "/roadmap?goal_id=2&draft=21",
            "formal_route_unchanged": True, "requires_human_confirmation": True,
        }

    chunks = []
    async for event in run_turn(
        provider=provider,
        messages=[{"role": "user", "content": "修改 A02 的验收规则"}],
        system_prompt="路线编辑必须先预览",
        user_id=1,
        enabled_tools={"prepare_roadmap_changes": COACH_ROADMAP_TOOLS["prepare_roadmap_changes"]},
        execute=dispatch,
        stream_transport=stream,
    ):
        chunks.append(event)

    assert count == 2
    assert len(seen) == 1
    assert seen[0][0] == "prepare_roadmap_changes"
    assert seen[0][2] == "tool-roadmap-1"
    assert seen[0][1]["goal_id"] == 2
    assert any(isinstance(e, dict) and e.get("type") == "tool_call_started" for e in chunks)
    assert any(isinstance(e, dict) and e.get("type") == "tool_call_finished" for e in chunks)
    assert any(isinstance(e, str) and "/roadmap?goal_id=2&draft=21" in e for e in chunks)
