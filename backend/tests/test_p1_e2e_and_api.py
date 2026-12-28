"""End-to-end API contract, privacy isolation & zero-jargon tests for P1 endpoints."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import tempfile
from pathlib import Path
import unittest

import httpx
from fastapi import FastAPI, Header
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.auth import get_current_user
from app.database import Base, get_db
from app.models.learning_event import LearningEvent
from app.models.material import Material
from app.models.question_distillation import QuestionAnalysis, QuestionSource
from app.models.user import User
from app.routers.question_distillation import router as distillation_router

_FORBIDDEN_UI_JARGON = (
    "Tier 0",
    "Tier 1",
    "Tier 2",
    "structural_signature",
    "novel_vs_sibling",
    "五级支架",
    "支架渐撤",
    "独立掌握 L2",
    "reserved",
    "马虎",
    "粗心",
    "记性差",
    "IRT",
)


class P1MountedRouterE2ETests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(
            "sqlite+aiosqlite:///" + str(Path(self.temp.name) / "p1_api.db")
        )
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)

        app = FastAPI()
        app.include_router(distillation_router)

        async def db_dep():
            async with self.factory() as db:
                try:
                    yield db
                    await db.commit()
                except Exception:
                    await db.rollback()
                    raise

        async def user_dep(x_user: str = Header(default="1")):
            async with self.factory() as db:
                user = await db.get(User, int(x_user))
                assert user is not None
                return user

        app.dependency_overrides[get_db] = db_dep
        app.dependency_overrides[get_current_user] = user_dep
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        )

        async with self.factory.begin() as db:
            u1 = User(id=1, username="p1_owner", email="p1_owner@example.com", hashed_password="x")
            u2 = User(id=2, username="p1_other", email="p1_other@example.com", hashed_password="x")
            db.add_all([u1, u2])
            await db.flush()

            # Two comparable exam years + one unscanned year + one reserved secret item + one foreign exam
            m2023 = Material(
                user_id=1,
                title="考研数学真题 / 2023年数学二真题.pdf",
                file_type="pdf",
                doc_role="exam",
                content="1. 不放回摸球概率题",
                content_status="extracted",
            )
            m2024 = Material(
                user_id=1,
                title="考研数学真题 / 2024年数学二真题.pdf",
                file_type="pdf",
                doc_role="exam",
                content="1. 有放回摸球概率题\n2. 秘密保留题",
                content_status="extracted",
            )
            m2025 = Material(
                user_id=1,
                title="考研数学真题 / 2025年数学二真题.pdf",
                file_type="pdf",
                doc_role="exam",
                content="1. 尚未轻扫题",
                content_status="extracted",
            )
            m_other = Material(
                user_id=2,
                title="考研数学真题 / 2024年别人真题.pdf",
                file_type="pdf",
                doc_role="exam",
                content="1. 外部隐私题 SECRET_FOREIGN_999",
                content_status="extracted",
            )
            db.add_all([m2023, m2024, m2025, m_other])
            await db.flush()
            self.m2023_id = int(m2023.id)
            self.m2024_id = int(m2024.id)
            self.m_other_id = int(m_other.id)

            s23 = QuestionSource(
                user_id=1,
                source_kind="exam",
                source_id=m2023.id,
                source_revision="v1",
                item_revision="r23",
                locator="q1",
                part_path="",
                item_no="1",
                stem="袋中3红2蓝，不放回抽两次，求第二次为红的概率。",
                official_answer="3/5",
                answer_origin="official_key",
                usability_level="verifiable",
                is_active=True,
                page_no=2,
            )
            s24 = QuestionSource(
                user_id=1,
                source_kind="exam",
                source_id=m2024.id,
                source_revision="v1",
                item_revision="r24",
                locator="q1",
                part_path="",
                item_no="1",
                stem="袋中3红2蓝，有放回抽两次，求第二次为红的概率。",
                official_answer="3/5",
                answer_origin="official_key",
                usability_level="verifiable",
                is_active=True,
                page_no=3,
            )
            s24_reserved = QuestionSource(
                user_id=1,
                source_kind="exam",
                source_id=m2024.id,
                source_revision="v1",
                item_revision="r24_res",
                locator="q2",
                part_path="",
                item_no="2",
                stem="SECRET_RESERVED_PATTERN_XYZ 保留后测题",
                official_answer="42",
                answer_origin="official_key",
                usability_level="reserved",
                is_active=True,
                page_no=4,
            )
            s25_unscanned = QuestionSource(
                user_id=1,
                source_kind="exam",
                source_id=m2025.id,
                source_revision="v1",
                item_revision="r25",
                locator="q1",
                part_path="",
                item_no="1",
                stem="尚未轻扫的 2025 题目",
                usability_level="practice",
                is_active=True,
                page_no=1,
            )
            s_other = QuestionSource(
                user_id=2,
                source_kind="exam",
                source_id=m_other.id,
                source_revision="v1",
                item_revision="ro",
                locator="q1",
                part_path="",
                item_no="1",
                stem="SECRET_FOREIGN_999 隐私题",
                usability_level="verifiable",
                is_active=True,
                page_no=1,
            )
            db.add_all([s23, s24, s24_reserved, s25_unscanned, s_other])
            await db.flush()

            db.add_all([
                QuestionAnalysis(
                    user_id=1,
                    question_source_id=s23.id,
                    item_revision="r23",
                    tier="tier1_scan",
                    analyzer_version="v1",
                    status="ready",
                    usability_level="verifiable",
                    capability_tag="条件概率与抽样",
                    structural_signature="不放回抽样条件概率",
                    novel_vs_sibling=True,
                    payload_json={"key_condition": "不放回抽样"},
                ),
                QuestionAnalysis(
                    user_id=1,
                    question_source_id=s24.id,
                    item_revision="r24",
                    tier="tier1_scan",
                    analyzer_version="v1",
                    status="ready",
                    usability_level="verifiable",
                    capability_tag="条件概率与抽样",
                    structural_signature="有放回抽样条件概率",
                    novel_vs_sibling=True,
                    payload_json={"key_condition": "有放回抽样"},
                ),
                QuestionAnalysis(
                    user_id=1,
                    question_source_id=s24_reserved.id,
                    item_revision="r24_res",
                    tier="tier1_scan",
                    analyzer_version="v1",
                    status="ready",
                    usability_level="reserved",
                    capability_tag="SECRET_RESERVED_TAG",
                    structural_signature="SECRET_RESERVED_SIG",
                    novel_vs_sibling=True,
                    payload_json={"key_condition": "SECRET_RESERVED_COND"},
                ),
                QuestionAnalysis(
                    user_id=2,
                    question_source_id=s_other.id,
                    item_revision="ro",
                    tier="tier1_scan",
                    analyzer_version="v1",
                    status="ready",
                    usability_level="verifiable",
                    capability_tag="SECRET_FOREIGN_TAG",
                    structural_signature="SECRET_FOREIGN_SIG",
                    novel_vs_sibling=True,
                    payload_json={"key_condition": "SECRET_FOREIGN_COND"},
                ),
            ])

            # Seed cross-day, cross-task behavior omission evidence (3 roots, 2 omissions -> eligible!)
            now = datetime.now(timezone.utc).replace(tzinfo=None)
            db.add_all([
                LearningEvent(
                    user_id=1,
                    event_type="practice.answered",
                    source="coach_chat",
                    timestamp=now - timedelta(days=3),
                    event_data={
                        "skill_key": "check_key_condition",
                        "skill_label": "核对关键条件",
                        "evidence_root_id": "root_1",
                        "task_id": 101,
                        "is_omission": True,
                        "passed": False,
                        "user_answer": "我没注意不放回条件，直接按 3/5 算了",
                    },
                ),
                LearningEvent(
                    user_id=1,
                    event_type="practice.answered",
                    source="coach_chat",
                    timestamp=now - timedelta(days=2),
                    event_data={
                        "skill_key": "check_key_condition",
                        "skill_label": "核对关键条件",
                        "evidence_root_id": "root_2",
                        "task_id": 102,
                        "is_omission": True,
                        "passed": False,
                        "user_answer": "漏看了左端点连续性要求",
                    },
                ),
                LearningEvent(
                    user_id=1,
                    event_type="practice.answered",
                    source="coach_chat",
                    timestamp=now - timedelta(days=1),
                    event_data={
                        "skill_key": "check_key_condition",
                        "skill_label": "核对关键条件",
                        "evidence_root_id": "root_3",
                        "task_id": 102,
                        "is_omission": False,
                        "passed": True,
                        "user_answer": "先确认了闭区间连续和开区间可导",
                    },
                ),
            ])

    async def asyncTearDown(self):
        await self.client.aclose()
        await self.engine.dispose()
        self.temp.cleanup()

    async def test_pattern_map_and_interleaving_isolation_and_contract(self):
        res = await self.client.get(
            "/api/question-distillation/p1/pattern-map",
            params={"folder_path": "考研数学真题"},
            headers={"x-user": "1"},
        )
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()

        # Reserved & foreign items strictly isolated
        raw_text = json.dumps(body, ensure_ascii=False)
        self.assertNotIn("SECRET_RESERVED", raw_text)
        self.assertNotIn("SECRET_FOREIGN", raw_text)

        # Honest year coverage: 2 comparable (2023, 2024), 1 excluded (2025 unscanned)
        self.assertEqual(sorted(body["comparable_years"]), [2023, 2024])
        self.assertTrue(body["has_year_dimension"])
        self.assertEqual(body["collection_mode"], "dated_exams")
        self.assertEqual(body["total_practice_materials"], 2)
        self.assertEqual(len(body["excluded_years"]), 1)
        self.assertEqual(body["excluded_years"][0]["year"], 2025)

        # Opposite conditions (不放回 vs 有放回) MUST stay distinct (2 patterns, not falsely merged!)
        self.assertEqual(len(body["patterns"]), 2)
        for pat in body["patterns"]:
            self.assertIn("pattern_key", pat)
            self.assertIn("exam_count", pat)
            self.assertIn("textbook_count", pat)
            self.assertIn("wrong_count", pat)
            self.assertIn("representative_sources", pat)

        # Foreign material_id blocked with 404
        foreign_res = await self.client.get(
            "/api/question-distillation/p1/pattern-map",
            params={"material_id": self.m_other_id},
            headers={"x-user": "1"},
        )
        self.assertEqual(foreign_res.status_code, 404)

        # Interleaving drill mixes the 2 condition-flip patterns cleanly
        inter_res = await self.client.post(
            "/api/question-distillation/p1/pattern-interleaving",
            json={"folder_path": "考研数学真题", "user_requested": True},
            headers={"x-user": "1"},
        )
        self.assertEqual(inter_res.status_code, 200, inter_res.text)
        inter_body = inter_res.json()
        self.assertNotIn("SECRET_RESERVED", json.dumps(inter_body, ensure_ascii=False))
        prompts = inter_body.get("prompts") or []
        self.assertGreaterEqual(len(prompts), 2)
        for p in prompts:
            vp = p.get("visible_prompt") or {}
            self.assertNotIn("条件概率与抽样", json.dumps(vp, ensure_ascii=False))

    async def test_behavior_summary_zero_jargon_and_feedback_immediate_effect(self):
        res = await self.client.get(
            "/api/question-distillation/p1/behavior-summary",
            params={"skill_key": "check_key_condition"},
            headers={"x-user": "1"},
        )
        self.assertEqual(res.status_code, 200, res.text)
        data = res.json()

        # Verify exact UI contract & zero forbidden internal jargon in serialized payload
        serialized = json.dumps(data, ensure_ascii=False)
        for term in _FORBIDDEN_UI_JARGON:
            self.assertNotIn(term, serialized)

        # Scaffold hint must NOT leak internal level/stage enums
        sc = data["scaffold_hint"]
        self.assertIn(sc["ui_hint_mode"], ("line", "chip", "on_demand_only"))
        self.assertNotIn("level", sc)
        self.assertNotIn("level_index", sc)

        # Proactive suggestion is eligible with 3 canonical roots & 2 omissions across 2 days/tasks
        sug = data["proactive_suggestion"]
        self.assertIsNotNone(sug)
        self.assertTrue(sug["eligible"])
        self.assertEqual(sug["evidence_count"], 3)
        self.assertGreaterEqual(len(sug["evidence_quotes"]), 2)

        # Opt-out hint pauses routine reminders immediately
        opt_res = await self.client.post(
            "/api/question-distillation/p1/behavior-feedback",
            json={"action": "opt_out_hint", "skill_key": "check_key_condition"},
            headers={"x-user": "1"},
        )
        self.assertEqual(opt_res.status_code, 200, opt_res.text)
        self.assertTrue(opt_res.json()["summary"]["scaffold_hint"]["routine_reminders_paused"])

        # Dismissing suggestion takes immediate effect on the very next summary call
        dis_res = await self.client.post(
            "/api/question-distillation/p1/behavior-feedback",
            json={"action": "dismiss", "skill_key": "check_key_condition", "note": "暂时不需要"},
            headers={"x-user": "1"},
        )
        self.assertEqual(dis_res.status_code, 200, dis_res.text)
        self.assertIsNone(dis_res.json()["summary"]["proactive_suggestion"])

    async def test_pattern_map_undated_elementary_workbook_contract(self):
        async with self.factory.begin() as db:
            m_workbook = Material(
                user_id=1,
                title="小学数学 / 小学数学2000题.pdf",
                file_type="pdf",
                doc_role="exam",
                content="1. 鸡兔同笼问题",
                content_status="extracted",
            )
            m_unit = Material(
                user_id=1,
                title="小学数学 / 三年级上册第3单元课后习题.pdf",
                file_type="pdf",
                doc_role="textbook",
                content="1. 课后应用题",
                content_status="extracted",
            )
            db.add_all([m_workbook, m_unit])
            await db.flush()

            s1 = QuestionSource(
                user_id=1,
                source_kind="exam",
                source_id=m_workbook.id,
                source_revision="v1",
                item_revision="u1",
                locator="q1",
                part_path="",
                item_no="1",
                stem="1. 笼子里有鸡和兔共 10 只，脚共 28 只，问兔有几只？",
                official_answer="4",
                answer_origin="official_key",
                usability_level="verifiable",
                is_active=True,
                page_no=1,
            )
            s2 = QuestionSource(
                user_id=1,
                source_kind="textbook",
                source_id=m_unit.id,
                source_revision="v1",
                item_revision="u2",
                locator="q2",
                part_path="",
                item_no="2",
                stem="2. 笼子里有鸡和兔共 12 只，脚共 34 只，问兔有几只？",
                official_answer="5",
                answer_origin="official_key",
                usability_level="verifiable",
                is_active=True,
                page_no=2,
            )
            db.add_all([s1, s2])
            await db.flush()
            db.add_all([
                QuestionAnalysis(
                    user_id=1,
                    question_source_id=s1.id,
                    item_revision="u1",
                    tier="tier1_scan",
                    analyzer_version="v1",
                    status="ready",
                    usability_level="verifiable",
                    capability_tag="鸡兔同笼",
                    structural_signature="已知总头数总脚数求鸡兔数量",
                    novel_vs_sibling=False,
                    payload_json={"key_condition": "总头数与总脚数"},
                ),
                QuestionAnalysis(
                    user_id=1,
                    question_source_id=s2.id,
                    item_revision="u2",
                    tier="tier1_scan",
                    analyzer_version="v1",
                    status="ready",
                    usability_level="verifiable",
                    capability_tag="鸡兔同笼",
                    structural_signature="已知总头数总脚数求鸡兔数量",
                    novel_vs_sibling=False,
                    payload_json={"key_condition": "总头数与总脚数"},
                ),
            ])

        res = await self.client.get(
            "/api/question-distillation/p1/pattern-map",
            params={"folder_path": "小学数学"},
            headers={"x-user": "1"},
        )
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        raw_text = json.dumps(body, ensure_ascii=False)
        self.assertEqual(body["comparable_years"], [])
        self.assertFalse(body["has_year_dimension"])
        self.assertEqual(body["collection_mode"], "practice_collection")
        self.assertEqual(body["total_practice_materials"], 2)
        self.assertEqual(len(body["patterns"]), 1)
        self.assertEqual(body["patterns"][0]["year_coverage_label"], "")
        self.assertNotIn("暂无可比年份", raw_text)
