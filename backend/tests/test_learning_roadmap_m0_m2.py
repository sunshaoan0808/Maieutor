"""M0/M2 roadmap: no false mastery, per-user evidence isolation, goal personalization."""
from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
from app.models.concept import Concept, ConceptEdge
from app.models.goal import Goal, Task
from app.models.learner_model import LearnerEvidence, UserConceptState
from app.models.learning_event import LearningEvent
from app.models.material import Chapter, Material
from app.models.user import User
from app.routers.learning_roadmaps import get_current_learning_roadmap
from app.services.learning_roadmap_service import build_roadmap, current_roadmap
from app.services.learning_roadmap_templates import direction_for_goal


def find_node(roadmap: dict, key: str) -> dict:
    return next(n for stage in roadmap["stages"] for n in stage["nodes"] if n["key"] == key)


class RoadmapM0M2Tests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(
            f"sqlite+aiosqlite:///{Path(self.tmp.name) / 'roadmap-test.sqlite3'}"
        )
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.sessions() as db:
            for name in ("alice", "bob", "carol"):
                db.add(User(username=name, email=f"{name}@example.test", hashed_password="hash", is_active=True))
            await db.flush()
            users = (await db.scalars(select(User).order_by(User.id))).all()
            self.alice, self.bob, self.carol = (int(u.id) for u in users)
            db.add_all([
                Goal(user_id=self.alice, title="AI Agent 应用开发", status="active"),
                Goal(user_id=self.bob, title="AI Agent 应用开发", status="active"),
                Goal(user_id=self.carol, title="英语基础表达", status="active"),
            ])
            await db.commit()
            goals = (await db.scalars(select(Goal).order_by(Goal.id))).all()
            self.goal_alice, self.goal_bob, self.goal_carol = (int(g.id) for g in goals)

    async def asyncTearDown(self):
        await self.engine.dispose()
        self.tmp.cleanup()

    async def _concept(self, user_id: int, name: str, legacy_mastery: float = 0.0) -> int:
        async with self.sessions() as db:
            c = Concept(user_id=user_id, name=name, name_normalized=name.lower(),
                        review_status="confirmed", source="manual", mastery=legacy_mastery)
            db.add(c)
            await db.flush()
            cid = int(c.id)
            await db.commit()
        return cid

    async def _signal(
        self, user_id: int, concept_id: int, day: int, *,
        category: str = "direct", independent: bool = True,
        hinted: bool = False, score: float = 0.95,
        kind: str = "application", dimension: str = "debugging",
    ) -> None:
        async with self.sessions() as db:
            event = LearningEvent(user_id=user_id, event_type="practice.answered",
                                  event_category="practice", source="test",
                                  event_data={"exercise": "isolated"})
            db.add(event)
            await db.flush()
            date = datetime(2026, 11, day, 12, 0, 0)
            db.add(LearnerEvidence(
                user_id=user_id, concept_id=concept_id,
                evidence_type=kind, evidence_category=category,
                dimension=dimension, score=score, reliability=0.98,
                source_event_id=int(event.id), source_type="practice_event",
                source_id=str(event.id), observed_at=date, model_version="test-v1",
                payload_version=1, payload={"independent": independent, "hint_used": hinted},
            ))
            await db.commit()

    async def test_goal_based_templates_are_distinct_with_uniform_contract(self):
        async with self.sessions() as db:
            ai = await current_roadmap(db, self.alice)
            en = await current_roadmap(db, self.carol)
            custom = await current_roadmap(db, self.alice, direction_key="general")
        self.assertEqual(ai["direction"]["key"], "ai_application")
        self.assertEqual(en["direction"]["key"], "english")
        self.assertEqual(custom["direction"]["key"], "general")
        self.assertEqual(ai["template_version"], en["template_version"])
        self.assertNotEqual(len(ai["stages"]), len(en["stages"]))
        self.assertNotEqual(ai["summary"]["required_total"], en["summary"]["required_total"])
        self.assertEqual(ai["stages"][2]["key"], "agent")  # Agent-specific goal priority
        self.assertTrue(ai["read_only"])
        self.assertTrue(all(n["status"] == "needs_diagnosis"
                            for stage in ai["stages"] for n in stage["nodes"]))
        self.assertIsNone(custom["goal"])  # Preview mode cannot relabel an AI goal as general.
        self.assertTrue(any("目标" in text for text in custom["limitations"]))

    async def test_project_exists_or_self_report_never_certifies_mastery(self):
        cid = await self._concept(self.alice, "FastAPI", legacy_mastery=95)
        async with self.sessions() as db:
            db.add(UserConceptState(
                user_id=self.alice, concept_id=cid, mastery_estimate=99.0,
                confidence=0.99, model_version="legacy-v1",
                next_review_at=datetime(2026, 11, 1),
            ))
            await db.commit()
        async with self.sessions() as db:
            roadmap = await current_roadmap(db, self.alice)
            node = find_node(roadmap, "python-fastapi")
            self.assertEqual(node["status"], "needs_diagnosis")
            self.assertEqual(node["concept_ids"], [cid])
            self.assertTrue(node["review_due"])
            self.assertEqual(roadmap["summary"]["mastered"], 0)
        await self._signal(self.alice, cid, 10, category="manual", independent=False)
        async with self.sessions() as db:
            roadmap = await current_roadmap(db, self.alice)
            node = find_node(roadmap, "python-fastapi")
            self.assertEqual(node["status"], "learning")
            self.assertEqual(node["evidence_counts"]["direct"], 0)
            self.assertNotEqual(node["status"], "mastered")

    async def test_single_assisted_answer_is_not_mastered_even_if_perfect(self):
        cid = await self._concept(self.alice, "Tool Calling")
        await self._signal(self.alice, cid, 10, hinted=True, score=1.0)
        async with self.sessions() as db:
            roadmap = await current_roadmap(db, self.alice)
            node = find_node(roadmap, "tool-calling")
        self.assertEqual(node["status"], "needs_validation")
        self.assertEqual(node["dimensions"]["debugging"]["direct_count"], 1)
        self.assertEqual(node["evidence"][0]["hint_free"], False)
        self.assertEqual(roadmap["summary"]["mastered"], 0)

    async def test_two_days_independent_unaided_events_can_mark_only_one_node(self):
        cid = await self._concept(self.alice, "FastAPI")
        await self._signal(self.alice, cid, 10, kind="explanation", dimension="principle")
        await self._signal(self.alice, cid, 12, kind="application", dimension="independent_implementation")
        async with self.sessions() as db:
            alice = await current_roadmap(db, self.alice)
            bob = await current_roadmap(db, self.bob)
        node_a = find_node(alice, "python-fastapi")
        node_b = find_node(bob, "python-fastapi")
        self.assertEqual(node_a["status"], "mastered")
        self.assertEqual(node_a["dimensions"]["principle"]["direct_count"], 1)
        self.assertEqual(node_a["dimensions"]["independent_implementation"]["direct_count"], 1)
        self.assertEqual(node_b["status"], "needs_diagnosis")
        self.assertEqual(node_b["evidence"], [])
        self.assertEqual(alice["summary"]["mastered"], 1)
        self.assertEqual(bob["summary"]["mastered"], 0)

    async def test_technical_mastery_needs_application_not_just_recalled_answers(self):
        cid = await self._concept(self.alice, "FastAPI")
        await self._signal(self.alice, cid, 10, kind="answer", dimension="principle")
        await self._signal(self.alice, cid, 12, kind="explanation", dimension="code_reading")
        async with self.sessions() as db:
            roadmap = await current_roadmap(db, self.alice)
        self.assertEqual(find_node(roadmap, "python-fastapi")["status"], "needs_validation")
        await self._signal(self.alice, cid, 13, kind="application", dimension="debugging")
        async with self.sessions() as db:
            roadmap = await current_roadmap(db, self.alice)
        self.assertEqual(find_node(roadmap, "python-fastapi")["status"], "mastered")

    async def test_same_day_repetitions_or_different_sources_do_not_fake_mastery(self):
        cid = await self._concept(self.alice, "BM25")
        await self._signal(self.alice, cid, 10)
        await self._signal(self.alice, cid, 10)
        await self._signal(self.alice, cid, 11, category="indirect")
        async with self.sessions() as db:
            roadmap = await current_roadmap(db, self.alice)
        self.assertEqual(find_node(roadmap, "rag-retrieval")["status"], "needs_validation")

    async def test_tasks_are_activity_not_ability_and_goal_scoped(self):
        cid = await self._concept(self.alice, "FastAPI")
        async with self.sessions() as db:
            db.add(Task(goal_id=self.goal_alice, title="FastAPI", status="completed"))
            await db.commit()
        async with self.sessions() as db:
            alice = await current_roadmap(db, self.alice)
            bob = await current_roadmap(db, self.bob)
        self.assertEqual(find_node(alice, "python-fastapi")["status"], "learning")
        self.assertEqual(find_node(alice, "python-fastapi")["task_count"], 1)
        self.assertEqual(find_node(bob, "python-fastapi")["task_count"], 0)

    async def test_foreign_goal_is_404_and_self_goal_works_without_writes(self):
        async with self.sessions() as db:
            before = (await db.scalar(select(func.count()).select_from(Goal)))
            result = await current_roadmap(db, self.bob, goal_id=self.goal_alice)
            self.assertIsNone(result)
            valid = await get_current_learning_roadmap(
                goal_id=self.goal_alice, direction_key="auto",
                db=db, current_user=SimpleNamespace(id=self.alice),
            )
            self.assertEqual(valid["goal"]["id"], self.goal_alice)
            after = (await db.scalar(select(func.count()).select_from(Goal)))
            self.assertEqual(before, after)
            from fastapi import HTTPException
            with self.assertRaises(HTTPException) as cm:
                await get_current_learning_roadmap(
                    goal_id=self.goal_alice, direction_key="auto",
                    db=db, current_user=SimpleNamespace(id=self.bob),
                )
            self.assertEqual(cm.exception.status_code, 404)

    async def test_only_confirmed_prerequisites_block_and_cycles_do_not_deadlock(self):
        prior = await self._concept(self.alice, "LLM API")
        target = await self._concept(self.alice, "Tool Calling")
        async with self.sessions() as db:
            db.add(ConceptEdge(user_id=self.alice, from_concept_id=prior,
                               to_concept_id=target, edge_type="prerequisite_of",
                               review_status="confirmed", source="manual"))
            await db.commit()
        async with self.sessions() as db:
            r = await current_roadmap(db, self.alice)
        node = find_node(r, "tool-calling")
        self.assertIn("llm-api", node["confirmed_prerequisites"])
        self.assertTrue(node["blocked"])
        async with self.sessions() as db:
            db.add(ConceptEdge(user_id=self.alice, from_concept_id=target,
                               to_concept_id=prior, edge_type="prerequisite_of",
                               review_status="confirmed", source="manual"))
            await db.commit()
        async with self.sessions() as db:
            r = await current_roadmap(db, self.alice)
        self.assertFalse(find_node(r, "tool-calling")["blocked"])
        self.assertTrue(find_node(r, "llm-api")["dependency_warning"])
        self.assertTrue(any("环" in note for note in r["limitations"]))

    async def test_custom_goal_does_not_inherit_ai_curriculum(self):
        async with self.sessions() as db:
            g = Goal(user_id=self.alice, title="小学生数学能力", status="active")
            db.add(g)
            await db.commit()
            rid = int(g.id)
            r = await current_roadmap(db, self.alice, goal_id=rid)
        self.assertEqual(r["direction"]["key"], "general")
        self.assertIn("数学", r["direction"]["title"])
        self.assertFalse(any(n["key"] == "rag-retrieval" for s in r["stages"] for n in s["nodes"]))
        self.assertEqual(len(r["stages"]), 3)

    async def test_solder_pilot_binds_only_the_learners_own_material(self):
        async with self.sessions() as db:
            goal = Goal(user_id=self.bob, title="焊点可靠性寿命预测模型精读", status="active")
            material = Material(user_id=self.bob, title="电子元件焊点可靠性寿命预测模型研究进展（集成技术 2026）")
            other = Material(user_id=self.alice, title="电子元件焊点可靠性寿命预测模型研究进展（集成技术 2026）")
            db.add_all([goal, material, other])
            await db.flush()
            for i in range(6):
                db.add(Chapter(material_id=material.id, title=f"第{i + 1}讲", order_index=i))
                db.add(Chapter(material_id=other.id, title=f"别人的第{i + 1}讲", order_index=i))
            await db.commit()
            goal_id, material_id = int(goal.id), int(material.id)

        async with self.sessions() as db:
            roadmap = await current_roadmap(db, self.bob, goal_id=goal_id)
        self.assertIsNotNone(roadmap)
        first = find_node(roadmap, "solder-scenario")["material_chapter"]
        self.assertEqual(first["material_id"], material_id)
        self.assertEqual(first["chapter_id"], int(first["chapter_id"]))
        self.assertEqual(first["chapter_title"], "第1讲")
        self.assertEqual(find_node(roadmap, "solder-defense")["material_chapter"]["chapter_title"], "第6讲")

    def test_direction_detection_and_pure_projection(self):
        self.assertEqual(direction_for_goal("准备雅思 IELTS"), "english")
        self.assertEqual(direction_for_goal("准备 RAG / Agent 面试"), "ai_application")
        self.assertEqual(direction_for_goal("焊点可靠性寿命预测模型学习"), "solder_reliability")
        self.assertEqual(direction_for_goal("学习插花"), "general")
        ai = build_roadmap(direction_key="ai_application")
        self.assertEqual(ai["summary"]["mastered"], 0)
        self.assertEqual(ai["summary"]["required_total"], 17)
        self.assertTrue(ai["direction"]["is_preview"])
        solder = build_roadmap(direction_key="solder_reliability")
        self.assertEqual(solder["direction"]["key"], "solder_reliability")
        self.assertEqual(solder["direction"]["title"], "焊点可靠性寿命预测（试点）")
        self.assertEqual([stage["key"] for stage in solder["stages"]],
                         ["solder-foundations", "solder-models", "solder-validation", "solder-defense"])
        self.assertEqual(solder["summary"]["required_total"], 8)
        self.assertIn("温度循环", find_node(solder, "solder-scenario")["assessment_criteria"])
        self.assertEqual(find_node(solder, "solder-defense")["suggested_prerequisites"], ["solder-case"])
        self.assertIsNone(find_node(solder, "solder-scenario")["material_chapter"])

        # Binding is resolved from this learner's own materials, never fixed ids.
        bound = build_roadmap(direction_key="solder_reliability", materials=[
            {"id": 1, "title": "SMT 表面贴装技术", "chapters": [{"id": 999, "title": "无关素材"}]},
            {"id": 22, "title": "电子元件焊点可靠性寿命预测模型研究进展（集成技术 2026）",
             "chapters": [{"id": 54 + i, "title": f"第{i + 1}讲"} for i in range(6)]},
        ])
        first = find_node(bound, "solder-scenario")["material_chapter"]
        self.assertEqual(first["material_id"], 22)
        self.assertEqual(first["chapter_id"], 54)
        self.assertIn("第1讲", first["chapter_title"])
        last = find_node(bound, "solder-defense")["material_chapter"]
        self.assertEqual(last["chapter_id"], 59)
        self.assertEqual(find_node(bound, "solder-strain-model")["material_chapter"]["chapter_id"], 55)
