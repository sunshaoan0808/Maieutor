import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy import update

import app.models
from app.database import Base
from app.models.memory import MemoryDeclaration, UserMemory
from app.models.understanding import BehavioralHypothesis, Experience
from app.models.user import User
from app.services.context_builder import ContextBuilder, estimate_tokens
from app.services.context_policy import ContextRequest, request_for_user
from app.services.hypothesis_context_service import select_hypothesis_context
from app.services.memory_context_service import select_memory_context

NOW = datetime(2026, 9, 26, 6)  # Saturday 14:00 in Shanghai


class ContextPolicyTests(unittest.TestCase):
    def test_future_weekday_night_does_not_inherit_current_weekend(self):
        scope = [{"field": "day_type", "op": "eq", "value": "weekday"},
            {"field": "local_hour", "op": "ge", "value": 23}]
        current = ContextRequest.from_query("现在该怎么学矩阵", now=NOW, time_zone="Asia/Shanghai")
        future = ContextRequest.from_query("下周工作日23点后的矩阵练习怎么安排", now=NOW, time_zone="Asia/Shanghai")
        uncertain = ContextRequest.from_query("下周矩阵练习怎么安排", now=NOW, time_zone="Asia/Shanghai")
        self.assertEqual(current.match_scope(scope), "mismatch")
        self.assertEqual(future.match_scope(scope), "matched")
        self.assertEqual(uncertain.match_scope(scope), "unknown")
        self.assertEqual(ContextRequest.from_query("上次晚上学矩阵怎样", now=NOW).match_scope(scope), "historical_reference")

    def test_budget_keeps_hypothesis_and_counterevidence_atomic(self):
        builder = ContextBuilder(token_budget=1100)
        builder.add("hypothesis:1", "hypothesis", {"claim": "容易完成", "counter": "周五没有完成", "details": "很长" * 1000})
        builder.add("memory:1", "memory", {"value": "喜欢例题"})
        builder.add("memory:1", "memory", {"value": "重复"})
        result = builder.build()
        self.assertNotIn("容易完成", result.render())
        self.assertIn("喜欢例题", result.render())
        self.assertEqual([i.source for i in result.items], ["memory:1"])
        self.assertLessEqual(estimate_tokens(result.render()), 1100)
        self.assertEqual(result.diagnostics["decisions"][0]["reason"], "token_budget")
        self.assertEqual(result.diagnostics["decisions"][2]["reason"], "duplicate_source")

    def test_selected_materials_share_budget_instead_of_being_dropped(self):
        builder = ContextBuilder()
        builder.add("material:1", "material", {"title": "短", "text": "短资料全文"}, truncatable=True)
        for index in (2, 3, 4):
            builder.add(f"material:{index}", "material", {"title": str(index), "text": "学" * 3900}, truncatable=True)
        result = builder.build()
        self.assertEqual([item.source for item in result.items], ["material:1", "material:2", "material:3", "material:4"])
        self.assertEqual(result.items[0].content["text"], "短资料全文")
        self.assertTrue(all(item.content["truncated"] for item in result.items[1:]))
        self.assertLessEqual(result.diagnostics["by_kind"]["material"], builder.kind_budgets["material"])
        self.assertEqual({d["reason"] for d in result.diagnostics["decisions"][1:]}, {"truncated"})

    def test_truncatable_item_is_shortened_to_the_remaining_global_budget(self):
        builder = ContextBuilder(token_budget=900)
        builder.add("material:1", "material", {"title": "长", "text": "学" * 3900}, truncatable=True)
        result = builder.build()
        self.assertEqual(result.diagnostics["decisions"][0]["reason"], "truncated")
        self.assertLessEqual(estimate_tokens(result.render()), 900)

    def test_ranked_chunks_keep_a_share_next_to_full_materials(self):
        builder = ContextBuilder()
        builder.add("material:1", "material", {"title": "全文", "text": "学" * 3900}, truncatable=True)
        builder.add("material:2#chunk:0", "material", {"text": "块" * 900})
        result = builder.build()
        self.assertEqual([item.source for item in result.items], ["material:1", "material:2#chunk:0"])

    def test_comparison_of_two_times_does_not_assume_the_first_is_the_target(self):
        request = ContextRequest.from_query("工作日和周末，15点和23点学矩阵有什么区别", now=NOW)
        self.assertNotIn("day_type", request.target_scope)
        self.assertNotIn("local_hour", request.target_scope)


class ContextSelectionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine("sqlite+aiosqlite:///" + str(Path(self.tmp.name) / "context.db"))
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.factory() as db:
            db.add_all([User(id=i, username=f"context-{i}", email=f"c{i}@example.invalid", hashed_password="x") for i in (1, 2)])
            await db.commit()

    async def asyncTearDown(self):
        await self.engine.dispose()
        self.tmp.cleanup()

    async def test_relevance_precedes_candidate_limit_and_owner_scope(self):
        async with self.factory() as db:
            old = UserMemory(user_id=1, memory_key="matrix", memory_value="矩阵的图解例题", review_status="confirmed",
                status="active", last_seen_at=NOW-timedelta(days=365))
            db.add(old)
            db.add_all([UserMemory(user_id=1, memory_key=f"other_{i}", memory_value="跑步", status="active",
                review_status="confirmed", last_seen_at=NOW) for i in range(80)])
            db.add_all([
                UserMemory(user_id=2, memory_key="private", memory_value="矩阵秘密", status="active", review_status="confirmed"),
                UserMemory(user_id=1, memory_key="expired", memory_value="矩阵过时", status="active", review_status="confirmed", expires_at=NOW-timedelta(days=1)),
                UserMemory(user_id=1, memory_key="staged", memory_value="矩阵猜测", status="staged", review_status="staged"),
                UserMemory(user_id=1, memory_key="agent_core_profile", memory_value="矩阵派生画像", status="active", review_status="confirmed"),
                UserMemory(user_id=1, memory_key="other_subject", memory_value="矩阵其他资料", status="active", review_status="confirmed", material_id=99),
            ])
            await db.flush()
            rows = await select_memory_context(db, 1, ContextRequest.from_query("矩阵怎么理解", now=NOW, material_ids=[1]), limit=1)
            self.assertEqual([r["id"] for r in rows], [old.id])

    async def test_default_storage_timezone_is_not_assumed_to_be_user_local_time(self):
        async with self.factory() as db:
            request = await request_for_user(db, 1, "现在学习矩阵", now=NOW)
            self.assertNotIn("local_hour", request.target_scope)
            self.assertEqual(request.match_scope([{"field": "local_hour", "op": "ge", "value": 23}]), "unknown")

    async def test_read_refreshes_cached_memory_and_respects_future_validity(self):
        async with self.factory() as db:
            memory = UserMemory(user_id=1, memory_key="matrix", memory_value="矩阵旧偏好", status="active", review_status="confirmed")
            db.add(memory)
            await db.flush()
            await db.execute(update(UserMemory).where(UserMemory.id == memory.id).values(memory_value="矩阵新偏好")
                .execution_options(synchronize_session=False))
            request = ContextRequest.from_query("矩阵", now=NOW)
            rows = await select_memory_context(db, 1, request)
            self.assertEqual(rows[0]["value"], "矩阵新偏好")
            declaration = MemoryDeclaration(user_id=1, memory_id=memory.id, subject="user", predicate="preference",
                fact_key="matrix", value="矩阵新偏好", valid_from=NOW+timedelta(days=1), observed_at=NOW,
                review_status="confirmed", source_type="manual")
            db.add(declaration)
            await db.flush()
            self.assertFalse(await select_memory_context(db, 1, request, memory_ids=[memory.id]))

    async def seed(self, db):
        discovery = Experience(id="discovery", user_id=1, source_key="pomodoro:1", source_version="v1",
            kind="pomodoro", evidence_group="day:2026-09-01", first_seen_at=NOW-timedelta(days=25),
            occurred_at=NOW-timedelta(days=25), payload={"eligible": True, "local_hour": 23,
                "independence_day": "2026-09-01", "outcome": "completed"})
        hypothesis = BehavioralHypothesis(id="h1", user_id=1, fingerprint="h1", version=1,
            status="observing", review_status="unreviewed", statement="工作日23点后矩阵练习容易完成",
            discovery_cutoff=NOW-timedelta(days=24), details={
                "context": "矩阵练习", "support": [{"id": discovery.id, "version": "v1", "quote": "completed"}],
                "counter": [], "unknowns": ["只衡量完成记录"], "discovery_groups": [discovery.evidence_group],
                "discovery_days": ["2026-09-01"], "prospective_test": {
                    "scope": [{"field": "day_type", "op": "eq", "value": "weekday"},
                        {"field": "local_hour", "op": "ge", "value": 23}],
                    "outcome": {"field": "outcome", "op": "eq", "value": "completed"}, "description": "完成记录"}})
        db.add_all([discovery, hypothesis])
        await db.flush()
        return discovery, hypothesis

    async def test_scope_filter_and_live_reassessment_keep_counterevidence(self):
        async with self.factory() as db:
            discovery, hypothesis = await self.seed(db)
            counter = Experience(id="counter", user_id=1, source_key="pomodoro:2", source_version="v1", kind="pomodoro",
                evidence_group="day:2026-09-24", first_seen_at=NOW-timedelta(days=1), occurred_at=NOW-timedelta(days=1),
                payload={"eligible": True, "local_hour": 23, "independence_day": "2026-09-24", "outcome": "interrupted"})
            request = ContextRequest.from_query("下周工作日23点后矩阵怎么安排", now=NOW, time_zone="Asia/Shanghai")
            rows, _, _ = await select_hypothesis_context(db, 1, [discovery, counter], request)
            self.assertEqual(rows[0]["status"], "contested")
            self.assertEqual(rows[0]["assessment"]["counter_groups"], 1)
            self.assertFalse(rows[0]["derived_memory"]["confirmed_fact"])
            self.assertEqual(hypothesis.status, "observing")  # Read projection does not mutate canonical state.
            current = ContextRequest.from_query("现在矩阵怎么练习", now=NOW, time_zone="Asia/Shanghai")
            rows, _, diagnostics = await select_hypothesis_context(db, 1, [discovery, counter], current)
            self.assertFalse(rows)
            self.assertEqual(diagnostics["decisions"][0]["reason"], "scope_mismatch")

    async def test_deleted_or_changed_source_and_user_correction_cannot_reappear(self):
        async with self.factory() as db:
            source, hypothesis = await self.seed(db)
            request = ContextRequest.from_query("上次矩阵练习", now=NOW)
            rows, _, _ = await select_hypothesis_context(db, 1, [], request)
            self.assertFalse(rows)
            source.source_version = "v2"
            rows, _, _ = await select_hypothesis_context(db, 1, [source], request)
            self.assertFalse(rows)
            source.source_version = "v1"
            hypothesis.review_status = "corrected"
            hypothesis.details = {**hypothesis.details, "user_correction": "只是那一次完成了"}
            await db.flush()
            rows, corrections, _ = await select_hypothesis_context(db, 1, [source], request)
            self.assertFalse(rows)
            self.assertEqual(corrections[0]["text"], "只是那一次完成了")
            hypothesis.review_status = "ignored"
            await db.flush()
            rows, corrections, _ = await select_hypothesis_context(db, 1, [source], request)
            self.assertFalse(rows or corrections)

    async def test_removing_prospective_support_downgrades_view_before_worker_runs(self):
        async with self.factory() as db:
            source, hypothesis = await self.seed(db)
            support = Experience(id="new-support", user_id=1, source_key="pomodoro:3", source_version="v1", kind="pomodoro",
                evidence_group="day:2026-09-24", first_seen_at=NOW-timedelta(days=1), occurred_at=NOW-timedelta(days=1),
                payload={"eligible": True, "local_hour": 23, "independence_day": "2026-09-24", "outcome": "completed"})
            request = ContextRequest.from_query("工作日23点后矩阵练习", now=NOW)
            rows, _, _ = await select_hypothesis_context(db, 1, [source, support], request)
            self.assertEqual(rows[0]["status"], "observing")
            rows, _, _ = await select_hypothesis_context(db, 1, [source], request)
            self.assertEqual(rows[0]["status"], "candidate")
            self.assertEqual(rows[0]["assessment"]["support_groups"], 0)
            self.assertEqual(hypothesis.status, "observing")

    async def test_recent_coach_advice_cannot_freshen_old_observations(self):
        async with self.factory() as db:
            source, hypothesis = await self.seed(db)
            source.occurred_at = NOW-timedelta(days=60)
            advice = Experience(id="advice", user_id=1, source_key="coach:1", source_version="v1", kind="coach",
                evidence_group="coach:1", first_seen_at=NOW, occurred_at=NOW, payload={"eligible": True})
            hypothesis.details = {**hypothesis.details, "context_refs": [{"id": "advice", "version": "v1", "quote": "建议"}]}
            await db.flush()
            rows, _, _ = await select_hypothesis_context(db, 1, [source, advice], ContextRequest.from_query("工作日23点矩阵", now=NOW))
            self.assertEqual(rows[0]["derived_memory"]["freshness"], "needs_recheck")
            self.assertEqual(rows[0]["derived_memory"]["usage"], "reference_only")
