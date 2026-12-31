import json
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from pydantic import ValidationError

from app.agents.agent_kernel import _execute_tool, _refresh_resumed_context
from app.services.runtime_context import compact_observation, project_messages
from app.services.tool_registry import TOOL_REGISTRY


class RuntimeProjectionTests(unittest.TestCase):
    def test_projection_retains_goal_and_complete_recent_exchange_without_mutation(self):
        messages = [{"role": "user", "content": "学习目标"},
            {"role": "assistant", "content": "旧决策"}, {"role": "user", "content": "旧结果" * 200},
            {"role": "assistant", "content": "新决策"}, {"role": "user", "content": "新结果"}]
        before = json.dumps(messages)
        selected, manifest = project_messages(messages, token_budget=60)
        self.assertEqual(selected, [messages[0], *messages[-2:]])
        self.assertEqual(manifest["omitted_messages"], 2)
        self.assertEqual(json.dumps(messages), before)

    def test_tool_compaction_drops_whole_inference_without_losing_its_counter(self):
        hypothesis = {"claim": "容易完成", "counter": "经常中断", "evidence": "证据" * 2000}
        text = compact_observation({"personal_context": [hypothesis], "items": [{"text": "短资料"}]}, max_chars=300)
        result = json.loads(text)
        self.assertTrue(result["truncated"])
        self.assertNotIn("容易完成", text)
        self.assertEqual(result["items"][0]["text"], "短资料")

    def test_registry_validates_limits_and_rejects_model_supplied_owner(self):
        tool = TOOL_REGISTRY["search_materials"]
        self.assertEqual(tool.validate({"limit": 100}, user_id=1)["limit"], 10)
        for invalid in ({"limit": 0}, {"limit": True}, {"limit": "100"}, {"user_id": 2}, {"query": {"nested": "invalid"}}):
            with self.assertRaises(ValidationError):
                tool.validate(invalid, user_id=1)
        self.assertEqual(tool.permission, "owner_read")
        self.assertNotIn("delete_memory", TOOL_REGISTRY)


class ResumeContextTests(unittest.IsolatedAsyncioTestCase):
    async def test_resume_reloads_owned_sources_instead_of_reusing_deleted_text(self):
        messages = [{"role": "user", "content": "查我的笔记"},
            {"role": "assistant", "content": json.dumps({"action": "tool", "tool": "search_notes", "args": {"query": "矩阵"}})},
            {"role": "user", "content": "kernel_tool:search_notes 已经删除的原文"}]
        execute = AsyncMock(return_value={"items": []})
        with patch("app.agents.agent_kernel._execute_tool", execute):
            fresh = await _refresh_resumed_context(object(), 1, messages, 3)
        self.assertNotIn("已经删除的原文", json.dumps(fresh, ensure_ascii=False))
        execute.assert_awaited_once()
        self.assertEqual(execute.await_args.args[1], 1)

    async def test_invalid_tool_arguments_never_reach_dispatch(self):
        db = MagicMock()
        with patch("app.agents.manager.agent_manager.call_chat_tool", AsyncMock()) as dispatch:
            with self.assertRaises(ValidationError):
                await _execute_tool(db, 1, "search_notes", {"user_id": 2})
            dispatch.assert_not_awaited()
            db.begin_nested.assert_called_once()
