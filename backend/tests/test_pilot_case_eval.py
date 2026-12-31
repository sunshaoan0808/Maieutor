"""阶段 4（solder-case）五要素清单接口级测试。

- 测试 POST /api/learning/evaluate-output 对 solder-case 的校验
- 仅做纯函数 + schema 校验，不依赖 DB（参考 test_pilot_stage_eval.py 的轻量方式）
"""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4
from unittest.mock import patch

import httpx
from fastapi import FastAPI
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from app.database import Base, get_db
from app.auth import get_current_user
from app.routers.learning import router
from app.models.user import User
from app.models.goal import Goal, Task
from app.models.material import Material, Chapter
from app.models.progress import OutputEvaluation
from app.models.concept import Concept, ConceptLink
from app.utils.utc import utc_now_db

# Ensure every referenced table is registered, as in the application's startup.
import app.main  # noqa: F401

class PilotCaseEvalTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{Path(self.temp.name)/'pilot_case.db'}",
                                          connect_args={"timeout": 10})
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)
        self.app = FastAPI()
        self.app.include_router(router, prefix="/api/learning")
        async def database():
            async with self.factory() as db:
                try:
                    yield db
                    await db.commit()
                except Exception:
                    await db.rollback()
                    raise
        self.app.dependency_overrides[get_db] = database
        self.app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=self.uid)
        async with self.factory.begin() as db:
            a = User(username="PilotCase", email="pilotcase@example.com", hashed_password="hash")
            db.add(a); await db.flush()
            self.uid = a.id
            material = Material(user_id=a.id, title="焊点可靠性寿命预测模型研究进展", content="内容", content_hash="src-v1")
            db.add(material); await db.flush()
            chapter = Chapter(material_id=material.id, title="第6讲 综合应用", content="综合应用内容",
                              source_start=0, source_end=4, mastery_level=50)
            goal = Goal(user_id=a.id, material_id=material.id, title="焊点可靠性寿命预测试点")
            db.add_all([chapter, goal]); await db.flush()
            # 试点节点任务
            self.task_case = Task(goal_id=goal.id, chapter_id=chapter.id, title="真实工况选型案例",
                                  task_type="practice", roadmap_node_key="solder-case", status="pending")
            self.task_defense = Task(goal_id=goal.id, chapter_id=chapter.id, title="费曼复述与边界追问",
                                     task_type="practice", roadmap_node_key="solder-defense", status="pending")
            # 非试点节点任务
            self.task_fem = Task(goal_id=goal.id, chapter_id=chapter.id, title="有限元建模与试验对照",
                                 task_type="practice", roadmap_node_key="solder-fem", status="pending")
            concept = Concept(user_id=a.id, name="寿命模型", name_normalized="寿命模型")
            db.add_all([self.task_case, self.task_defense, self.task_fem, concept]); await db.flush()
            db.add(ConceptLink(user_id=a.id, concept_id=concept.id,
                               target_type="chapter", target_id=chapter.id))
            self.material_id = material.id
            self.chapter_id = chapter.id
            self.goal_id = goal.id
            self.concept_id = concept.id
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://test")
        self.calls = 0
        self.model_hook = None
        self.response = {"score": 89, "verdict": "通过", "strengths": ["准确"], "gaps": [],
                         "next_actions": ["继续"], "concepts": [{"name": "寿命模型", "verdict": "covered"}]}
        async def factory(*, db, **kwargs):
            async def chat(**kwargs):
                self.calls += 1
                self.assertFalse(db.in_transaction(), "model wait retained a database transaction")
                if self.model_hook:
                    await self.model_hook()
                return json.dumps(self.response)
            return SimpleNamespace(chat=chat, provider_name="fake", model="test-only")
        self.patch = patch("app.routers.learning.AIProviderFactory.create_provider", side_effect=factory)
        self.patch.start()

    async def asyncTearDown(self):
        self.patch.stop()
        await self.client.aclose()
        await self.engine.dispose()
        self.temp.cleanup()

    def body(self, task_id: int, **changes):
        return {"task_id": task_id, "output_text": "这是一个测试产出，包含工况、载荷、应力、应变、损伤累积、失效机制、寿命预测、参数边界、模型失效边界、跨材料迁移限制等完整因果链。",
                "attempt_id": str(uuid4()), "task_version": 1, "mark_task_completed": True,
                **changes}

    def case_elements(self):
        return [
            {"key": "conditions", "answer": "载荷类型：温度循环；温度范围 -40°C~125°C；材料 SnAgCu，焊点高度 120μm"},
            {"key": "basis", "answer": "选择 Coffin-Manson 模型，适用于温度循环疲劳、应力幅低于屈服强度"},
            {"key": "inputs", "answer": "ΔT=125°C, f=0.1Hz, 层间金属化合物厚度 3μm, 焊点高度 120μm"},
            {"key": "validation", "answer": "热循环试验 1000 次后开裂率 <5%，仿真寿命与试验偏差 <15%"},
            {"key": "risks", "answer": "主要失效模式为焊点疲劳开裂，缓解措施为优化焊点几何"},
        ]

    async def post(self, body):
        return await self.client.post("/api/learning/evaluate-output", json=body)

    async def count(self, model):
        async with self.factory() as db:
            return await db.scalar(select(func.count()).select_from(model))

    # ===== Schema & 校验测试 =====
    async def test_solder_case_missing_case_elements_returns_422(self):
        """solder-case 缺失 case_elements → 422"""
        resp = await self.post(self.body(self.task_case.id))
        self.assertEqual(resp.status_code, 422, resp.text)
        self.assertIn("五要素清单", resp.json()["detail"])

    async def test_solder_case_invalid_case_elements_returns_422(self):
        """solder-case 非法 case_elements（缺项/短答案/错 key）→ 422"""
        # 缺项
        bad = self.case_elements()[:4]
        resp = await self.post(self.body(self.task_case.id, case_elements=bad))
        self.assertEqual(resp.status_code, 422, resp.text)
        self.assertIn("五要素必须包含", resp.json()["detail"])
        # 短答案
        bad = self.case_elements()
        bad[0]["answer"] = "x"
        resp = await self.post(self.body(self.task_case.id, case_elements=bad))
        self.assertEqual(resp.status_code, 422, resp.text)
        self.assertIn("五要素作答过短", resp.json()["detail"])
        # 错 key
        bad = self.case_elements()
        bad[0]["key"] = "unknown"
        resp = await self.post(self.body(self.task_case.id, case_elements=bad))
        self.assertEqual(resp.status_code, 422, resp.text)
        self.assertIn("五要素必须包含", resp.json()["detail"])

    async def test_non_case_task_with_case_elements_returns_422(self):
        """非 solder-case 传 case_elements → 422（与 boundary_answers 行为一致）"""
        resp = await self.post(self.body(self.task_fem.id, case_elements=self.case_elements()))
        self.assertEqual(resp.status_code, 422, resp.text)
        self.assertIn("只有 solder-case", resp.json()["detail"])
        # solder-defense 也应该拒绝；先补齐三边界作答，验证拒绝理由是 case_elements
        boundary = [
            {"boundary_type": t, "question": f"{t} 问题", "answer": "我的边界回答"}
            for t in ("applicability", "failure", "transfer")
        ]
        resp = await self.post(self.body(
            self.task_defense.id, boundary_answers=boundary, case_elements=self.case_elements(),
        ))
        self.assertEqual(resp.status_code, 422, resp.text)
        self.assertIn("只有 solder-case", resp.json()["detail"])

    async def test_solder_case_valid_elements_passes_validation(self):
        """solder-case 合法 case_elements → 通过校验，进入模型调用（这里 mock 返回 200）"""
        self.calls = 0
        resp = await self.post(self.body(self.task_case.id, case_elements=self.case_elements()))
        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()
        self.assertEqual(data["evaluator"]["prompt_version"], "task-eval-v3")
        self.assertEqual(data["pilot_stage"], "solder-case")
        # 校验 assessment_meta 里有 pilot_case
        async with self.factory() as db:
            row = (await db.execute(select(OutputEvaluation).where(
                OutputEvaluation.task_id == self.task_case.id
            ).order_by(OutputEvaluation.created_at.desc()).limit(1))).scalar_one()
            self.assertEqual(row.assessment_meta.get("pilot_stage"), "solder-case")
            self.assertEqual(len(row.assessment_meta.get("pilot_case", [])), 5)
            # 验证顺序
            keys = [item["key"] for item in row.assessment_meta["pilot_case"]]
            self.assertEqual(keys, ["conditions", "basis", "inputs", "validation", "risks"])

    async def test_solder_case_and_defense_independent(self):
        """solder-case 不要求 boundary_answers，两者互不干扰"""
        # solder-case 只传 case_elements，不传 boundary_answers
        self.calls = 0
        resp = await self.post(self.body(self.task_case.id, case_elements=self.case_elements()))
        self.assertEqual(resp.status_code, 200, resp.text)
        # solder-defense 只传 boundary_answers，不传 case_elements
        boundary_answers = [
            {"boundary_type": "applicability", "question": "工况适用边界是什么？",
             "answer": "在给定温度循环、载荷和焊点几何条件下适用。",
             "source_hint": "综合应用内容"},
            {"boundary_type": "failure", "question": "模型何时失效？",
             "answer": "超出标定工况或出现界面脆性断裂时失效。",
             "source_hint": "综合应用内容"},
            {"boundary_type": "transfer", "question": "跨材料迁移有什么限制？",
             "answer": "不能直接迁移到其他焊料体系，需要重新标定。",
             "source_hint": "综合应用内容"},
        ]
        self.calls = 0
        resp = await self.post(self.body(self.task_defense.id, boundary_answers=boundary_answers))
        self.assertEqual(resp.status_code, 200, resp.text)

    async def test_case_elements_max_length_5(self):
        """case_elements 超过 5 项由 pydantic max_length=5 拦截（FastAPI 自动 422）"""
        extra = self.case_elements() + [{"key": "extra", "answer": "extra"}]
        resp = await self.post(self.body(self.task_case.id, case_elements=extra))
        # FastAPI validation error (422) before our code
        self.assertEqual(resp.status_code, 422)

    async def test_concurrency_safety_case_task(self):
        """试点任务并发评估只写入一条记录"""
        barrier = __import__('asyncio').Event()
        async def hook():
            if self.calls >= 2:
                barrier.set()
            await __import__('asyncio').wait_for(barrier.wait(), 5)
        self.model_hook = hook
        body = self.body(self.task_case.id, case_elements=self.case_elements())
        responses = await __import__('asyncio').gather(self.post(body), self.post(body))
        self.assertEqual([r.status_code for r in responses], [200, 200])
        self.assertEqual(responses[0].json(), responses[1].json())
        self.assertEqual(await self.count(OutputEvaluation), 1)
        async with self.factory() as db:
            row = (await db.execute(select(OutputEvaluation).where(
                OutputEvaluation.task_id == self.task_case.id
            ).limit(1))).scalar_one()
            self.assertEqual(row.assessment_meta.get("pilot_stage"), "solder-case")
            self.assertEqual(row.evaluator.get("prompt_version"), "task-eval-v3")

if __name__ == "__main__":
    unittest.main()
