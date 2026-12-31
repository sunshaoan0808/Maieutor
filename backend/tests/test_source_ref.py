"""source_ref 统一快照服务测试：normalize_source_ref、Note/Task CRUD、可追溯率接口、迁移验证"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.auth import create_access_token
from app.database import Base, get_db
from app.main import app
from app.models.anki import AnkiCard
from app.models.goal import Goal, Task
from app.models.note import Note
from app.models.outcome import OutcomeRetest
from app.models.progress import OutputEvaluation
from app.models.user import User
from app.services.source_ref_service import normalize_source_ref


class SourceRefTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(
            "sqlite+aiosqlite:///" + str(Path(self.temp.name) / "source_ref.db")
        )
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)
        factory = self.factory

        async def get_db_override():
            async with factory() as db:
                try:
                    yield db
                    await db.commit()
                except Exception:
                    await db.rollback()
                    raise

        app.dependency_overrides[get_db] = get_db_override
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        )

        async with self.factory.begin() as db:
            owner = User(username="owner", email="owner@test.local", hashed_password="hash")
            db.add(owner)
            await db.flush()
            self.owner_id = int(owner.id)
            self.auth = self.headers(self.owner_id)

    def headers(self, user_id: int) -> dict:
        return {
            "Authorization": "Bearer "
            + create_access_token({"sub": str(user_id), "token_version": 0})
        }

    async def asyncTearDown(self):
        await self.client.aclose()
        app.dependency_overrides.pop(get_db, None)
        await self.engine.dispose()
        self.temp.cleanup()

    # ============ 1. normalize_source_ref 测试 ============

    def test_normalize_valid_snapshot(self):
        """合法快照保留 v1 与字段"""
        raw = {
            "v": 1,
            "material_id": 12,
            "chapter_id": 34,
            "page": 56,
            "paragraph": 2,
            "quote": "原文片段",
            "timestamp": "2024-01-01T00:00:00Z",
            "card_id": 789,
        }
        result = normalize_source_ref(raw)
        self.assertIsNotNone(result)
        self.assertEqual(result["v"], 1)
        self.assertEqual(result["material_id"], 12)
        self.assertEqual(result["chapter_id"], 34)
        self.assertEqual(result["page"], 56)
        self.assertEqual(result["paragraph"], 2)
        self.assertEqual(result["quote"], "原文片段")
        self.assertEqual(result["timestamp"], "2024-01-01T00:00:00Z")
        self.assertEqual(result["card_id"], 789)

    def test_normalize_empty_returns_none(self):
        """空/全 None 返回 None"""
        self.assertIsNone(normalize_source_ref({}))
        self.assertIsNone(normalize_source_ref({"v": 1}))
        self.assertIsNone(normalize_source_ref({"material_id": None}))
        self.assertIsNone(normalize_source_ref({"quote": ""}))
        self.assertIsNone(normalize_source_ref({"page": 0}))

    def test_normalize_non_dict_returns_none(self):
        """非 dict 输入返回 None"""
        self.assertIsNone(normalize_source_ref("not a dict"))
        self.assertIsNone(normalize_source_ref(123))
        self.assertIsNone(normalize_source_ref(None))
        self.assertIsNone(normalize_source_ref(["list"]))

    def test_normalize_unknown_keys_dropped(self):
        """未知键被丢弃"""
        raw = {"v": 1, "material_id": 1, "unknown_key": "value", "another": 123}
        result = normalize_source_ref(raw)
        self.assertIsNotNone(result)
        self.assertNotIn("unknown_key", result)
        self.assertNotIn("another", result)
        self.assertEqual(result["material_id"], 1)

    def test_normalize_invalid_positive_int_dropped(self):
        """非正整数的字段被丢弃"""
        raw = {"v": 1, "material_id": -1, "chapter_id": 0, "page": "abc", "paragraph": None}
        result = normalize_source_ref(raw)
        # 所有关键字段均无效，应返回 None
        self.assertIsNone(result)

        # 有 quote 且其他字段无效，应保留 quote
        raw = {"v": 1, "material_id": -1, "quote": "有效引用"}
        result = normalize_source_ref(raw)
        self.assertIsNotNone(result)
        self.assertEqual(result["quote"], "有效引用")
        self.assertNotIn("material_id", result)

    def test_normalize_quote_truncated(self):
        """quote 超过 500 字被截断"""
        long_quote = "x" * 600
        raw = {"v": 1, "quote": long_quote}
        result = normalize_source_ref(raw)
        self.assertIsNotNone(result)
        self.assertEqual(len(result["quote"]), 500)
        self.assertEqual(result["quote"], "x" * 500)

    def test_normalize_timestamp_truncated(self):
        """timestamp 超过 64 字被截断（需有关键字段才有效)"""
        long_ts = "t" * 100
        # 只有 timestamp 超长，无关键字段，应返回 None
        raw = {"v": 1, "timestamp": long_ts}
        result = normalize_source_ref(raw)
        self.assertIsNone(result)

        # 有 material_id 且 timestamp 超长，应截断 timestamp
        raw = {"v": 1, "material_id": 1, "timestamp": long_ts}
        result = normalize_source_ref(raw)
        self.assertIsNotNone(result)
        self.assertEqual(len(result["timestamp"]), 64)

    def test_normalize_non_string_quote_dropped(self):
        """非字符串 quote 被丢弃，但若有其他有效关键字段则保留"""
        # 只有 quote 且非字符串，所有关键字段均无效，应返回 None
        raw = {"v": 1, "quote": 123}
        result = normalize_source_ref(raw)
        self.assertIsNone(result)

        # 有 material_id 且 quote 非字符串，应保留 material_id 并丢弃 quote
        raw = {"v": 1, "material_id": 1, "quote": 123}
        result = normalize_source_ref(raw)
        self.assertIsNotNone(result)
        self.assertEqual(result["material_id"], 1)
        self.assertNotIn("quote", result)

    def test_normalize_non_string_timestamp_dropped(self):
        """非字符串 timestamp 被丢弃，但若有其他有效关键字段则保留"""
        # 只有 timestamp 且非字符串，timestamp 不是关键字段，应返回 None
        raw = {"v": 1, "timestamp": 123}
        result = normalize_source_ref(raw)
        self.assertIsNone(result)

        # 有 material_id 且 timestamp 非字符串，应保留 material_id 并丢弃 timestamp
        raw = {"v": 1, "material_id": 1, "timestamp": 123}
        result = normalize_source_ref(raw)
        self.assertIsNotNone(result)
        self.assertEqual(result["material_id"], 1)
        self.assertNotIn("timestamp", result)

    # ============ 2. Note CRUD with source_ref ============

    async def test_note_create_with_source_ref(self):
        """笔记创建带 source_ref 落库并能在响应读到"""
        resp = await self.client.post(
            "/api/notes",
            headers=self.auth,
            json={
                "title": "测试笔记",
                "content": "内容",
                "source_ref": {
                    "v": 1,
                    "material_id": 1,
                    "chapter_id": 2,
                    "quote": "引用文本",
                },
            },
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()
        self.assertIn("source_ref", data)
        self.assertIsNotNone(data["source_ref"])
        self.assertEqual(data["source_ref"]["v"], 1)
        self.assertEqual(data["source_ref"]["material_id"], 1)
        self.assertEqual(data["source_ref"]["chapter_id"], 2)
        self.assertEqual(data["source_ref"]["quote"], "引用文本")

        # 验证数据库
        async with self.factory.begin() as db:
            note = await db.get(Note, data["id"])
            self.assertIsNotNone(note.source_ref)
            self.assertEqual(note.source_ref["material_id"], 1)

    async def test_note_create_without_source_ref(self):
        """笔记创建不带 source_ref，响应为 null"""
        resp = await self.client.post(
            "/api/notes",
            headers=self.auth,
            json={"title": "测试笔记", "content": "内容"},
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()
        self.assertIn("source_ref", data)
        self.assertIsNone(data["source_ref"])

    async def test_note_update_source_ref(self):
        """笔记更新 source_ref"""
        # 先创建
        resp = await self.client.post(
            "/api/notes",
            headers=self.auth,
            json={"title": "原标题", "content": "内容"},
        )
        note_id = resp.json()["id"]

        # 更新 source_ref
        resp = await self.client.put(
            f"/api/notes/{note_id}",
            headers=self.auth,
            json={"source_ref": {"v": 1, "material_id": 99, "quote": "新引用"}},
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()
        self.assertEqual(data["source_ref"]["material_id"], 99)
        self.assertEqual(data["source_ref"]["quote"], "新引用")

    async def test_note_update_source_ref_explicit_null(self):
        """笔记更新显式传 null 清空 source_ref"""
        resp = await self.client.post(
            "/api/notes",
            headers=self.auth,
            json={
                "title": "测试",
                "content": "内容",
                "source_ref": {"v": 1, "material_id": 1, "quote": "原引用"},
            },
        )
        note_id = resp.json()["id"]
        self.assertIsNotNone(resp.json()["source_ref"])

        # 显式传 null
        resp = await self.client.put(
            f"/api/notes/{note_id}",
            headers=self.auth,
            json={"source_ref": None},
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()
        self.assertIsNone(data["source_ref"])

    async def test_note_update_without_source_ref_keeps_existing(self):
        """笔记更新不传 source_ref 保持原值"""
        resp = await self.client.post(
            "/api/notes",
            headers=self.auth,
            json={
                "title": "测试",
                "content": "内容",
                "source_ref": {"v": 1, "material_id": 1, "quote": "原引用"},
            },
        )
        note_id = resp.json()["id"]

        # 只更新 title
        resp = await self.client.put(
            f"/api/notes/{note_id}",
            headers=self.auth,
            json={"title": "新标题"},
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()
        self.assertEqual(data["title"], "新标题")
        self.assertIsNotNone(data["source_ref"])
        self.assertEqual(data["source_ref"]["quote"], "原引用")

    async def test_note_list_includes_source_ref(self):
        """列表接口包含 source_ref"""
        await self.client.post(
            "/api/notes",
            headers=self.auth,
            json={"title": "笔记1", "content": "内容", "source_ref": {"v": 1, "material_id": 1}},
        )
        await self.client.post(
            "/api/notes",
            headers=self.auth,
            json={"title": "笔记2", "content": "内容"},
        )

        resp = await self.client.get("/api/notes", headers=self.auth)
        self.assertEqual(resp.status_code, 200, resp.text)
        notes = resp.json()
        self.assertEqual(len(notes), 2)
        for note in notes:
            self.assertIn("source_ref", note)

    # ============ 3. Task CRUD with source_ref ============

    async def _create_goal(self) -> int:
        """辅助：创建目标并返回 goal_id"""
        resp = await self.client.post(
            "/api/goals",
            headers=self.auth,
            json={"title": "测试目标"},
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        return resp.json()["id"]

    async def test_task_create_with_source_ref(self):
        """任务创建带 source_ref 落库"""
        goal_id = await self._create_goal()
        resp = await self.client.post(
            f"/api/goals/{goal_id}/tasks",
            headers=self.auth,
            json={
                "title": "测试任务",
                "source_ref": {"v": 1, "material_id": 5, "chapter_id": 10, "quote": "任务引用"},
            },
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()
        self.assertIn("source_ref", data)
        self.assertIsNotNone(data["source_ref"])
        self.assertEqual(data["source_ref"]["material_id"], 5)
        self.assertEqual(data["source_ref"]["chapter_id"], 10)

    async def test_task_create_auto_snapshot_from_chapter(self):
        """任务自动快照：带 chapter_id 且 source_ref 为空时，创建最小快照"""
        goal_id = await self._create_goal()

        # 创建 material 和 chapter
        async with self.factory.begin() as db:
            from app.models.material import Material, Chapter
            material = Material(user_id=self.owner_id, title="测试资料", file_type="md", content="内容")
            db.add(material)
            await db.flush()
            chapter = Chapter(material_id=material.id, title="第一章", content="章节内容")
            db.add(chapter)
            await db.flush()
            material_id = material.id
            chapter_id = chapter.id

        # 创建任务带 chapter_id，不带 source_ref，应自动生成最小快照
        resp = await self.client.post(
            f"/api/goals/{goal_id}/tasks",
            headers=self.auth,
            json={
                "title": "测试任务",
                "chapter_id": chapter_id,
            },
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()
        self.assertIn("source_ref", data)
        self.assertIsNotNone(data["source_ref"])
        self.assertEqual(data["source_ref"]["v"], 1)
        self.assertEqual(data["source_ref"]["material_id"], material_id)
        self.assertEqual(data["source_ref"]["chapter_id"], chapter_id)

    async def test_task_create_manual_source_ref_not_overridden(self):
        """手工传 source_ref 时不被自动补齐覆盖"""
        goal_id = await self._create_goal()

        # 创建 material 和 chapter
        async with self.factory.begin() as db:
            from app.models.material import Material, Chapter
            material = Material(user_id=self.owner_id, title="测试资料2", file_type="md", content="内容")
            db.add(material)
            await db.flush()
            chapter = Chapter(material_id=material.id, title="第二章", content="章节内容")
            db.add(chapter)
            await db.flush()
            chapter_id = chapter.id

        resp = await self.client.post(
            f"/api/goals/{goal_id}/tasks",
            headers=self.auth,
            json={
                "title": "测试任务",
                "chapter_id": chapter_id,
                "source_ref": {"v": 1, "material_id": 888, "page": 7},
            },
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()
        self.assertEqual(data["source_ref"]["material_id"], 888)
        self.assertEqual(data["source_ref"]["page"], 7)
        # 手工快照不被 chapter 自动快照覆盖（不额外塞入 chapter_id）
        self.assertNotIn("chapter_id", data["source_ref"])

    async def test_task_update_source_ref(self):
        """任务更新 source_ref"""
        goal_id = await self._create_goal()
        resp = await self.client.post(
            f"/api/goals/{goal_id}/tasks",
            headers=self.auth,
            json={"title": "原任务"},
        )
        task_id = resp.json()["id"]

        resp = await self.client.put(
            f"/api/goals/tasks/{task_id}",
            headers=self.auth,
            json={"source_ref": {"v": 1, "material_id": 777, "quote": "更新引用"}},
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()
        self.assertEqual(data["source_ref"]["material_id"], 777)

    async def test_task_update_explicit_null_clears_source_ref(self):
        """任务更新显式传 null 清空 source_ref"""
        goal_id = await self._create_goal()
        resp = await self.client.post(
            f"/api/goals/{goal_id}/tasks",
            headers=self.auth,
            json={"title": "任务", "source_ref": {"v": 1, "material_id": 1}},
        )
        task_id = resp.json()["id"]
        self.assertIsNotNone(resp.json()["source_ref"])

        resp = await self.client.put(
            f"/api/goals/tasks/{task_id}",
            headers=self.auth,
            json={"source_ref": None},
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        self.assertIsNone(resp.json()["source_ref"])

    async def test_task_list_includes_source_ref(self):
        """任务列表包含 source_ref"""
        goal_id = await self._create_goal()
        await self.client.post(
            f"/api/goals/{goal_id}/tasks",
            headers=self.auth,
            json={"title": "任务1", "source_ref": {"v": 1, "material_id": 1}},
        )
        await self.client.post(
            f"/api/goals/{goal_id}/tasks",
            headers=self.auth,
            json={"title": "任务2"},
        )

        resp = await self.client.get(f"/api/goals/{goal_id}/tasks", headers=self.auth)
        self.assertEqual(resp.status_code, 200, resp.text)
        tasks = resp.json()
        self.assertEqual(len(tasks), 2)
        for task in tasks:
            self.assertIn("source_ref", task)

    # ============ 4. 可追溯率接口测试 ============

    async def test_traceability_shape_and_rates(self):
        """可追溯率接口 shape 与 rate 计算"""
        goal_id = await self._create_goal()

        # 创建各类数据
        # 1. Note: 2 条，1 条有 source_ref
        await self.client.post("/api/notes", headers=self.auth, json={"title": "n1", "content": "c", "source_ref": {"v": 1, "material_id": 1}})
        await self.client.post("/api/notes", headers=self.auth, json={"title": "n2", "content": "c"})

        # 2. Task: 2 条，1 条有 source_ref
        await self.client.post(f"/api/goals/{goal_id}/tasks", headers=self.auth, json={"title": "t1", "source_ref": {"v": 1, "material_id": 2}})
        await self.client.post(f"/api/goals/{goal_id}/tasks", headers=self.auth, json={"title": "t2"})

        # 3. AnkiCard: 2 条，1 条有 source_ref
        async with self.factory.begin() as db:
            card1 = AnkiCard(user_id=self.owner_id, front="q1", back="a1", source_ref={"v": 1, "highlight_id": 1})
            card2 = AnkiCard(user_id=self.owner_id, front="q2", back="a2")
            db.add_all([card1, card2])
            await db.flush()

        # 4. OutputEvaluation: 2 条，1 条有 source_ref
        async with self.factory.begin() as db:
            eval1 = OutputEvaluation(user_id=self.owner_id, attempt_id="a1", source_ref={"v": 1, "material_id": 3})
            eval2 = OutputEvaluation(user_id=self.owner_id, attempt_id="a2")
            db.add_all([eval1, eval2])
            await db.flush()

        # 调用接口
        resp = await self.client.get("/api/analytics/source-ref-traceability", headers=self.auth)
        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()

        # 验证结构
        self.assertIn("items", data)
        self.assertIn("overall", data)
        for key in ["evaluations", "notes", "tasks", "cards"]:
            self.assertIn(key, data["items"])
            item = data["items"][key]
            self.assertIn("total", item)
            self.assertIn("with_ref", item)
            self.assertIn("rate", item)
            self.assertIsInstance(item["rate"], float)
            self.assertGreaterEqual(item["rate"], 0.0)
            self.assertLessEqual(item["rate"], 1.0)

        # 验证计算
        # notes: total=2, with_ref=1 -> rate=0.5
        self.assertEqual(data["items"]["notes"]["total"], 2)
        self.assertEqual(data["items"]["notes"]["with_ref"], 1)
        self.assertEqual(data["items"]["notes"]["rate"], 0.5)

        # tasks: total=2, with_ref=1 -> rate=0.5
        self.assertEqual(data["items"]["tasks"]["total"], 2)
        self.assertEqual(data["items"]["tasks"]["with_ref"], 1)
        self.assertEqual(data["items"]["tasks"]["rate"], 0.5)

        # cards: total=2, with_ref=1 -> rate=0.5
        self.assertEqual(data["items"]["cards"]["total"], 2)
        self.assertEqual(data["items"]["cards"]["with_ref"], 1)
        self.assertEqual(data["items"]["cards"]["rate"], 0.5)

        # evaluations: total=2, with_ref=1 -> rate=0.5
        self.assertEqual(data["items"]["evaluations"]["total"], 2)
        self.assertEqual(data["items"]["evaluations"]["with_ref"], 1)
        self.assertEqual(data["items"]["evaluations"]["rate"], 0.5)

        # overall: total=8, with_ref=4 -> rate=0.5
        self.assertEqual(data["overall"]["total"], 8)
        self.assertEqual(data["overall"]["with_ref"], 4)
        self.assertEqual(data["overall"]["rate"], 0.5)

    async def test_traceability_total_zero_rate_zero(self):
        """total=0 时 rate=0.0"""
        resp = await self.client.get("/api/analytics/source-ref-traceability", headers=self.auth)
        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()
        for key in ["evaluations", "notes", "tasks", "cards"]:
            self.assertEqual(data["items"][key]["total"], 0)
            self.assertEqual(data["items"][key]["with_ref"], 0)
            self.assertEqual(data["items"][key]["rate"], 0.0)
        self.assertEqual(data["overall"]["total"], 0)
        self.assertEqual(data["overall"]["rate"], 0.0)

    async def test_traceability_empty_dict_not_counted(self):
        """{} 空 dict 不计入 with_ref"""
        # 创建 source_ref 为空对象的 note
        async with self.factory.begin() as db:
            note = Note(user_id=self.owner_id, title="测试", content="内容", source_ref={})
            db.add(note)
            await db.flush()

        resp = await self.client.get("/api/analytics/source-ref-traceability", headers=self.auth)
        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()
        # 空 dict 应该不计入 with_ref
        self.assertEqual(data["items"]["notes"]["total"], 1)
        self.assertEqual(data["items"]["notes"]["with_ref"], 0)
        self.assertEqual(data["items"]["notes"]["rate"], 0.0)

    async def test_traceability_user_isolation(self):
        """用户隔离：只统计当前用户的数据"""
        # 创建另一个用户
        async with self.factory.begin() as db:
            other = User(username="other", email="other@test.local", hashed_password="hash")
            db.add(other)
            await db.flush()
            other_id = int(other.id)

            # 为 other 创建 note
            note = Note(user_id=other_id, title="other note", content="内容", source_ref={"v": 1, "material_id": 1})
            db.add(note)
            await db.flush()

        # 当前用户查询，应该只看到自己的（0 条）
        resp = await self.client.get("/api/analytics/source-ref-traceability", headers=self.auth)
        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()
        self.assertEqual(data["items"]["notes"]["total"], 0)

    # ============ 5. 迁移验证 ============

    async def test_migration_adds_source_ref_columns(self):
        """验证迁移后 notes 和 tasks 表有 source_ref 列"""
        from sqlalchemy import inspect

        async with self.factory.begin() as db:
            # 使用 run_sync 检查表结构
            def check_columns(conn):
                inspector = inspect(conn.connection())
                notes_cols = {col["name"] for col in inspector.get_columns("notes")}
                tasks_cols = {col["name"] for col in inspector.get_columns("tasks")}
                return "source_ref" in notes_cols, "source_ref" in tasks_cols

            has_notes, has_tasks = await db.run_sync(check_columns)
            self.assertTrue(has_notes, "notes 表缺少 source_ref 列")
            self.assertTrue(has_tasks, "tasks 表缺少 source_ref 列")

    async def test_output_evaluation_has_source_ref(self):
        """验证 OutputEvaluation 模型有 source_ref 列"""
        from sqlalchemy import inspect
        async with self.factory.begin() as db:
            def check_columns(conn):
                inspector = inspect(conn.connection())
                cols = {col["name"] for col in inspector.get_columns("output_evaluations")}
                return "source_ref" in cols
            has_col = await db.run_sync(check_columns)
            self.assertTrue(has_col, "output_evaluations 表缺少 source_ref 列")


if __name__ == "__main__":
    unittest.main()