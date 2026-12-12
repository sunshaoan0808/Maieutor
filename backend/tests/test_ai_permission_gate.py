"""AI 写权限三级门禁：只读拒绝、确认待办、直接管理三态与审计。"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401  (register every table for Base.metadata)
from app.database import Base
from app.models.ai_permission import AiActionLog, AiPendingAction
from app.models.user import User
from app.services.ai_permission import (
    MODE_CONFIRM,
    MODE_MANAGE,
    MODE_READONLY,
    AiWriteForbidden,
    PendingActionAlreadyDecided,
    PendingActionNotFound,
    approve_action,
    gate_tool_call,
    reject_action,
    resolve_mode,
    set_mode,
    tool_is_write,
)
from app.services.tool_registry import (
    COACH_DRAFT_TOOLS,
    COACH_PRACTICE_TOOLS,
    COACH_READ_TOOLS,
)

WRITE_SPEC = COACH_PRACTICE_TOOLS["record_practice_result"]
READ_SPEC = COACH_READ_TOOLS["search_notes"]
DRAFT_SPEC = COACH_DRAFT_TOOLS["create_note"]


class AiPermissionGateTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        db_path = Path(self.temp.name) / "ai_permission.db"
        self.engine = create_async_engine(
            f"sqlite+aiosqlite:///{db_path}", connect_args={"timeout": 10}
        )
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.factory.begin() as db:
            owner = User(username="GateOwner", email="gate-owner@example.com",
                         hashed_password="hash")
            other = User(username="GateOther", email="gate-other@example.com",
                         hashed_password="hash")
            db.add_all([owner, other])
            await db.flush()
            self.user_id = owner.id
            self.other_id = other.id

    async def asyncTearDown(self):
        await self.engine.dispose()
        self.temp.cleanup()

    async def _count_pending(self) -> int:
        async with self.factory() as db:
            return await db.scalar(
                select(func.count()).select_from(AiPendingAction)
            )

    async def _count_logs(self) -> int:
        async with self.factory() as db:
            return await db.scalar(select(func.count()).select_from(AiActionLog))

    async def _pending_id(self) -> int:
        async with self.factory() as db:
            row = await db.scalar(select(AiPendingAction))
            return row.id

    async def test_default_mode_is_readonly(self):
        async with self.factory() as db:
            self.assertEqual(await resolve_mode(db, self.user_id), MODE_READONLY)

    async def test_readonly_rejects_write_without_pending_row(self):
        calls = []

        async def executor():
            calls.append(1)
            return {"ok": True}

        async with self.factory() as db:
            with self.assertRaises(AiWriteForbidden):
                await gate_tool_call(
                    db, self.user_id, WRITE_SPEC, WRITE_SPEC.name, {}, executor
                )
        self.assertEqual(calls, [])
        self.assertEqual(await self._count_pending(), 0)

    async def test_readonly_still_allows_read_tools(self):
        async def executor():
            return {"results": [{"id": 1}]}

        async with self.factory() as db:
            result = await gate_tool_call(
                db, self.user_id, READ_SPEC, READ_SPEC.name,
                {"query": "积分"}, executor,
            )
        self.assertEqual(result, {"results": [{"id": 1}]})

    async def test_readonly_never_blocks_draft_tools(self):
        """草稿类工具本来就靠 UI 确认，只读模式不能把它们也掐掉。"""
        executed = []

        async def executor():
            executed.append(True)
            return {"draft_id": 11}

        self.assertFalse(tool_is_write(DRAFT_SPEC))
        self.assertTrue(tool_is_write(WRITE_SPEC))
        async with self.factory() as db:
            result = await gate_tool_call(
                db, self.user_id, DRAFT_SPEC, DRAFT_SPEC.name,
                {"title": "草稿"}, executor,
            )
        self.assertEqual(result, {"draft_id": 11})
        self.assertEqual(len(executed), 1)
        self.assertEqual(await self._count_pending(), 0)

    async def test_confirm_stages_pending_without_executing(self):
        calls = []

        async def executor():
            calls.append(1)
            return {"ok": True}

        async with self.factory() as db:
            await set_mode(db, self.user_id, MODE_CONFIRM)
            outcome = await gate_tool_call(
                db, self.user_id, WRITE_SPEC, WRITE_SPEC.name,
                {"result": "pass"}, executor,
            )
        self.assertEqual(outcome["status"], "pending_confirmation")
        self.assertIsInstance(outcome["pending_action_id"], int)
        self.assertEqual(calls, [])
        async with self.factory() as db:
            row = await db.scalar(select(AiPendingAction))
        self.assertEqual(row.status, "pending")
        self.assertEqual(row.user_id, self.user_id)

    async def test_approve_executes_once_and_rejects_repeat(self):
        calls = []

        async def executor():
            calls.append(1)
            return {"saved": True}

        def resolver(tool, args):
            return executor

        async with self.factory() as db:
            await set_mode(db, self.user_id, MODE_CONFIRM)
            outcome = await gate_tool_call(
                db, self.user_id, WRITE_SPEC, WRITE_SPEC.name, {}, executor
            )
            action_id = outcome["pending_action_id"]
            result = await approve_action(db, self.user_id, action_id, resolver)
            self.assertEqual(result, {"saved": True})
            self.assertEqual(calls, [1])
            with self.assertRaises(PendingActionAlreadyDecided):
                await approve_action(db, self.user_id, action_id, resolver)
        self.assertEqual(calls, [1])
        async with self.factory() as db:
            row = await db.scalar(
                select(AiPendingAction).where(AiPendingAction.id == action_id)
            )
        self.assertEqual(row.status, "approved")
        self.assertIsNotNone(row.result_json)

    async def test_reject_does_not_execute(self):
        calls = []

        async def executor():
            calls.append(1)
            return {"ok": True}

        async with self.factory() as db:
            await set_mode(db, self.user_id, MODE_CONFIRM)
            outcome = await gate_tool_call(
                db, self.user_id, WRITE_SPEC, WRITE_SPEC.name, {}, executor
            )
            await reject_action(db, self.user_id, outcome["pending_action_id"])
        self.assertEqual(calls, [])
        async with self.factory() as db:
            row = await db.scalar(
                select(AiPendingAction).where(
                    AiPendingAction.id == outcome["pending_action_id"]
                )
            )
        self.assertEqual(row.status, "rejected")

    async def test_manage_executes_and_logs(self):
        calls = []

        async def executor():
            calls.append(1)
            return {"ok": True}

        async with self.factory() as db:
            await set_mode(db, self.user_id, MODE_MANAGE)
            result = await gate_tool_call(
                db, self.user_id, WRITE_SPEC, WRITE_SPEC.name, {}, executor
            )
        self.assertEqual(result, {"ok": True})
        self.assertEqual(calls, [1])
        self.assertEqual(await self._count_logs(), 1)
        async with self.factory() as db:
            log = await db.scalar(select(AiActionLog))
        self.assertTrue(log.approved)
        self.assertEqual(log.user_id, self.user_id)

    async def test_cross_user_approve_returns_not_found_and_skips_executor(self):
        calls = []

        async def executor():
            calls.append(1)
            return {"ok": True}

        def resolver(tool, args):
            return executor

        async with self.factory() as db:
            await set_mode(db, self.user_id, MODE_CONFIRM)
            outcome = await gate_tool_call(
                db, self.user_id, WRITE_SPEC, WRITE_SPEC.name, {}, executor
            )
            with self.assertRaises(PendingActionNotFound):
                await approve_action(
                    db, self.other_id, outcome["pending_action_id"], resolver
                )
        self.assertEqual(calls, [])

    async def test_set_mode_rejects_invalid_value(self):
        async with self.factory() as db:
            with self.assertRaises(ValueError):
                await set_mode(db, self.user_id, "superuser")
            self.assertEqual(await resolve_mode(db, self.user_id), MODE_READONLY)


if __name__ == "__main__":
    unittest.main()
