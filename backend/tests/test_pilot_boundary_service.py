"""Interactive three-boundary questions for the solder-defense pilot stage."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import httpx
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.main  # noqa: F401 - register all tables
from app.auth import get_current_user
from app.database import Base, get_db
from app.models.goal import Goal, Task
from app.models.material import Chapter, Material
from app.models.progress import OutputEvaluation
from app.models.user import User
from app.routers.learning import router
from app.services.pilot_boundary_service import (
    BOUNDARY_TYPES,
    material_evidence_grounded,
    normalize_pilot_boundary_answers,
    pilot_boundary_prompt_block,
    validate_pilot_boundary_payload,
)

SOURCE = (
    "焊点疲劳寿命预测模型主要适用于温度循环工况。"
    "当应力幅低于屈服强度且损伤累积处于稳态时，Coffin-Manson 模型可用于寿命估计；"
    "当温度循环上限超过 125 摄氏度或出现脆性断裂时，模型失效。"
    "该模型基于 SnAgCu 焊料标定的参数，不能直接迁移到 SnPb 焊料或高频振动工况。"
)


def grounded_questions():
    return {
        "questions": [
            {
                "boundary_type": "transfer",
                "question": "把该寿命模型直接用于 SnPb 焊料或高频振动工况时，为什么可能得出错误结论？",
                "source_hint": "不能直接迁移到 SnPb 焊料或高频振动工况",
            },
            {
                "boundary_type": "applicability",
                "question": "在什么应力与损伤状态下，Coffin-Manson 模型才适用于寿命估计？",
                "source_hint": "当应力幅低于屈服强度且损伤累积处于稳态时",
            },
            {
                "boundary_type": "failure",
                "question": "温度循环上限超过多少或出现什么断裂形式时，该模型会失效？",
                "source_hint": "当温度循环上限超过 125 摄氏度或出现脆性断裂时，模型失效",
            },
        ]
    }


def invalid_questions():
    payload = grounded_questions()
    payload["questions"][0]["source_hint"] = "持久追加永远比就地替换更省，且虚构实验值为 42 兆帕"
    return payload


def answer_items(reverse: bool = False):
    items = [
        {"boundary_type": "applicability", "question": "适用边界是什么？", "answer": "只在温度循环、应力幅低于屈服强度且损伤累积稳态时适用。", "source_hint": "当应力幅低于屈服强度且损伤累积处于稳态时"},
        {"boundary_type": "failure", "question": "何时失效？", "answer": "温度循环上限超过 125 摄氏度或出现脆性断裂时失效。", "source_hint": "当温度循环上限超过 125 摄氏度或出现脆性断裂时，模型失效"},
        {"boundary_type": "transfer", "question": "迁移限制是什么？", "answer": "它是 SnAgCu 标定参数，不能直接迁移到 SnPb 或高频振动工况。", "source_hint": "不能直接迁移到 SnPb 焊料或高频振动工况"},
    ]
    return list(reversed(items)) if reverse else items


class PilotBoundaryPureTests(unittest.TestCase):
    def test_valid_payload_is_grounded_and_canonicalized(self):
        result = validate_pilot_boundary_payload(grounded_questions(), SOURCE, "zh-CN")
        self.assertIsNotNone(result)
        self.assertEqual([item["boundary_type"] for item in result], list(BOUNDARY_TYPES))
        self.assertEqual(result[0]["label"], "参数/工况适用边界")
        self.assertIn("Coffin-Manson", result[0]["question"])

    def test_fabricated_or_duplicate_or_missing_type_is_rejected(self):
        self.assertIsNone(validate_pilot_boundary_payload(invalid_questions(), SOURCE, "zh-CN"))
        duplicate = grounded_questions()
        duplicate["questions"][1]["question"] = duplicate["questions"][2]["question"]
        self.assertIsNone(validate_pilot_boundary_payload(duplicate, SOURCE, "zh-CN"))
        missing = grounded_questions()
        missing["questions"][1]["boundary_type"] = "transfer"
        self.assertIsNone(validate_pilot_boundary_payload(missing, SOURCE, "zh-CN"))
        bad_shape = grounded_questions()
        bad_shape["questions"].append({"boundary_type": "failure", "question": "重复类型", "source_hint": "模型失效"})
        self.assertIsNone(validate_pilot_boundary_payload(bad_shape, SOURCE, "zh-CN"))

    def test_grounding_normalizes_punctuation_but_not_fabrication(self):
        self.assertTrue(material_evidence_grounded("当温度循环上限超过 125 摄氏度或出现脆性断裂时，模型失效", SOURCE))
        self.assertTrue(material_evidence_grounded("不能直接迁移到 SnPb 焊料或高频振动工况", SOURCE))
        self.assertFalse(material_evidence_grounded("模型适用于所有焊料和所有温度工况", SOURCE))

    def test_answers_require_all_three_and_return_canonical_order(self):
        normalized = normalize_pilot_boundary_answers(answer_items(reverse=True), "zh-CN")
        self.assertEqual([item["boundary_type"] for item in normalized], list(BOUNDARY_TYPES))
        self.assertEqual(normalized[0]["label"], "参数/工况适用边界")
        with self.assertRaises(ValueError):
            normalize_pilot_boundary_answers(answer_items()[:2], "zh-CN")
        blank = answer_items()
        blank[1]["answer"] = "   "
        with self.assertRaises(ValueError):
            normalize_pilot_boundary_answers(blank, "zh-CN")
        duplicate = answer_items()
        duplicate[1]["boundary_type"] = "applicability"
        with self.assertRaises(ValueError):
            normalize_pilot_boundary_answers(duplicate, "zh-CN")

    def test_prompt_block_contains_all_answers_and_gate(self):
        block = pilot_boundary_prompt_block(normalize_pilot_boundary_answers(answer_items(), "zh-CN"), "zh-CN")
        self.assertIn("【三边界追问与作答】", block)
        self.assertIn("score 上限 79", block)
        self.assertIn("SnPb 焊料或高频振动工况", block)
        self.assertIn("参数/工况适用边界", block)


class PilotBoundaryApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(
            f"sqlite+aiosqlite:///{Path(self.temp.name) / 'boundary.db'}",
            connect_args={"timeout": 10},
        )
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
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

        self.uid = None
        self.app.dependency_overrides[get_db] = database
        self.app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=self.uid)
        async with self.factory.begin() as db:
            user = User(username="Boundary", email="boundary@example.com", hashed_password="hash")
            other = User(username="Other", email="other@example.com", hashed_password="hash")
            db.add_all([user, other])
            await db.flush()
            self.uid = user.id
            material = Material(user_id=user.id, title="焊点可靠性源材料", content=SOURCE, content_hash="src-boundary")
            db.add(material)
            await db.flush()
            chapter = Chapter(
                material_id=material.id, title="焊点寿命模型", content="章节要点",
                source_start=0, source_end=len(SOURCE), mastery_level=50,
            )
            goal = Goal(user_id=user.id, material_id=material.id, title="焊点试点")
            other_goal = Goal(user_id=other.id, material_id=None, title="别人的目标")
            db.add_all([chapter, goal, other_goal])
            await db.flush()
            self.task_defense = Task(
                goal_id=goal.id, chapter_id=chapter.id, title="费曼复述与边界追问",
                task_type="practice", roadmap_node_key="solder-defense", status="pending",
            )
            self.task_case = Task(
                goal_id=goal.id, chapter_id=chapter.id, title="真实工况选型案例",
                task_type="practice", roadmap_node_key="solder-case", status="pending",
            )
            self.task_no_source = Task(
                goal_id=goal.id, chapter_id=None, title="无原文任务",
                task_type="practice", roadmap_node_key="solder-defense", status="pending",
            )
            self.task_other = Task(
                goal_id=other_goal.id, chapter_id=None, title="别人的防御任务",
                task_type="practice", roadmap_node_key="solder-defense", status="pending",
            )
            db.add_all([self.task_defense, self.task_case, self.task_no_source, self.task_other])

        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://test")
        self.queue = []
        self.calls = 0
        self.requests = []

        async def factory(*, db, **kwargs):
            async def chat(**kwargs):
                self.calls += 1
                self.assertFalse(db.in_transaction(), "model wait retained a database transaction")
                self.requests.append(kwargs)
                if not self.queue:
                    raise AssertionError("unexpected provider call")
                item = self.queue.pop(0)
                if isinstance(item, Exception):
                    raise item
                return json.dumps(item, ensure_ascii=False)

            return SimpleNamespace(chat=chat, provider_name="fake", model="test-only")

        self.patch = patch("app.routers.learning.AIProviderFactory.create_provider", side_effect=factory)
        self.patch.start()

    async def asyncTearDown(self):
        self.patch.stop()
        await self.client.aclose()
        await self.engine.dispose()
        self.temp.cleanup()

    async def post_boundary(self, task_id, output_text="我认为该模型在各种焊料温度下都适用。"):
        return await self.client.post(
            "/api/learning/pilot-boundary-questions",
            json={"task_id": task_id, "output_text": output_text},
        )

    async def post_eval(self, task_id, **changes):
        body = {
            "task_id": task_id,
            "output_text": "该模型根据温度循环和损伤累积估计焊点寿命，但需要说明边界。",
            "attempt_id": str(uuid4()),
            "task_version": 1,
            "mark_task_completed": True,
            **changes,
        }
        return await self.client.post("/api/learning/evaluate-output", json=body)

    async def test_generate_questions_returns_three_grounded_items_and_prompt_context(self):
        self.queue = [grounded_questions()]
        resp = await self.post_boundary(self.task_defense.id, "只谈模型公式，没有说明适用边界")
        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()
        self.assertEqual(data["pilot_stage"], "solder-defense")
        self.assertEqual([q["boundary_type"] for q in data["questions"]], list(BOUNDARY_TYPES))
        self.assertEqual(data["questions"][0]["label"], "参数/工况适用边界")
        self.assertEqual(self.calls, 1)
        prompt = self.requests[0]["messages"][0]["content"]
        self.assertIn(SOURCE, prompt)
        self.assertIn("只谈模型公式，没有说明适用边界", prompt)
        self.assertIn("source_hint", prompt)
        self.assertIn("恰好 3 题", prompt)

    async def test_generation_retries_once_after_fabricated_hint(self):
        self.queue = [invalid_questions(), grounded_questions()]
        resp = await self.post_boundary(self.task_defense.id)
        self.assertEqual(resp.status_code, 200, resp.text)
        self.assertEqual(self.calls, 2)
        second_messages = self.requests[1]["messages"]
        self.assertEqual(len(second_messages), 3)
        self.assertEqual(second_messages[1]["role"], "assistant")
        self.assertIn("逐字复制原文", second_messages[2]["content"])

    async def test_generation_stops_after_one_correction_retry(self):
        self.queue = [invalid_questions(), invalid_questions()]
        resp = await self.post_boundary(self.task_defense.id)
        self.assertEqual(resp.status_code, 503, resp.text)
        self.assertIn("未通过原文校验", resp.json()["detail"])
        self.assertEqual(self.calls, 2)

    async def test_malformed_json_gets_one_retry_then_succeeds(self):
        self.queue = ["not-json", grounded_questions()]
        resp = await self.post_boundary(self.task_defense.id)
        self.assertEqual(resp.status_code, 200, resp.text)
        self.assertEqual(self.calls, 2)

    async def test_provider_error_is_503_without_retry(self):
        self.queue = [RuntimeError("provider down")]
        resp = await self.post_boundary(self.task_defense.id)
        self.assertEqual(resp.status_code, 503, resp.text)
        self.assertEqual(self.calls, 1)

    async def test_non_defense_missing_source_and_other_user_are_rejected_before_model(self):
        for task_id, expected in (
            (self.task_case.id, 422),
            (self.task_no_source.id, 422),
            (self.task_other.id, 404),
        ):
            resp = await self.post_boundary(task_id)
            self.assertEqual(resp.status_code, expected, resp.text)
        self.assertEqual(self.calls, 0)

    async def test_evaluation_requires_three_complete_boundary_answers(self):
        resp = await self.post_eval(self.task_defense.id)
        self.assertEqual(resp.status_code, 422, resp.text)
        self.assertIn("三边界追问", resp.json()["detail"])
        resp = await self.post_eval(self.task_defense.id, boundary_answers=answer_items()[:2])
        self.assertEqual(resp.status_code, 422, resp.text)
        blank = answer_items()
        blank[0]["answer"] = "  "
        resp = await self.post_eval(self.task_defense.id, boundary_answers=blank)
        self.assertEqual(resp.status_code, 422, resp.text)
        resp = await self.post_eval(self.task_case.id, boundary_answers=answer_items())
        self.assertEqual(resp.status_code, 422, resp.text)
        self.assertEqual(self.calls, 0)

    async def test_evaluation_uses_answers_and_persists_boundary_record(self):
        self.queue = [{
            "score": 89, "verdict": "通过", "strengths": ["边界清楚"],
            "gaps": [], "next_actions": ["继续迁移练习"], "concepts": [],
        }]
        resp = await self.post_eval(self.task_defense.id, boundary_answers=answer_items(reverse=True))
        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()
        self.assertEqual(data["evaluator"]["prompt_version"], "task-eval-v3")
        self.assertEqual(data["pilot_stage"], "solder-defense")
        self.assertEqual([item["boundary_type"] for item in data["pilot_boundary"]], list(BOUNDARY_TYPES))
        self.assertEqual(data["pilot_boundary"][0]["answer"], answer_items()[0]["answer"])
        prompt = self.requests[0]["messages"][0]["content"]
        self.assertIn("【三边界追问与作答】", prompt)
        self.assertIn("score 上限 79", prompt)
        self.assertIn("不能直接迁移到 SnPb 或高频振动工况", prompt)
        async with self.factory() as db:
            row = (await db.execute(select(OutputEvaluation).where(
                OutputEvaluation.task_id == self.task_defense.id
            ).limit(1))).scalar_one()
            self.assertEqual(len(row.assessment_meta["pilot_boundary"]), 3)
            self.assertEqual(row.assessment_meta["pilot_boundary"][2]["boundary_type"], "transfer")

    async def test_weak_boundary_answers_keep_task_in_progress(self):
        self.queue = [{
            "score": 62, "verdict": "需改进", "strengths": ["复述较清楚"],
            "gaps": ["未能说明迁移限制"], "next_actions": ["补充三边界作答"], "concepts": [],
        }]
        resp = await self.post_eval(self.task_defense.id, boundary_answers=answer_items())
        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()
        self.assertFalse(data["passed"])
        self.assertFalse(data["task_completed_now"])
        self.assertEqual(data["pilot_boundary"][2]["boundary_type"], "transfer")


if __name__ == "__main__":
    unittest.main()
