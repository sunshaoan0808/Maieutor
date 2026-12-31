"""App-wide AI budget: monthly ledger, blocking gate and consent flow."""
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import httpx
from fastapi import FastAPI, Header
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models
from app.auth import get_current_user
from app.database import Base, get_db
from app.models.ai_budget import AIBudgetSetting, AIUsageMonthly
from app.models.user import User
from app.routers import ai_budget as budget_router
from app.services import ai_budget_service as service

CST = timezone(timedelta(hours=8))


class AIBudgetTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(
            "sqlite+aiosqlite:///" + str(Path(self.temp.name) / "budget.db")
        )
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.factory.begin() as db:
            user = User(username="budget-owner", email="budget@example.test", hashed_password="h")
            db.add(user)
            await db.flush()
            self.uid = user.id

    async def asyncTearDown(self):
        service.set_usage_session_factory(None)
        await self.engine.dispose()
        self.temp.cleanup()

    async def test_default_limit_blocks_at_limit_and_consent_unblocks(self):
        async with self.factory() as db:
            state = await service.get_budget_state(db, self.uid)
            self.assertEqual(state["monthly_token_limit"], service._default_limit())
            self.assertFalse(state["blocked"])
            await service.update_budget(db, self.uid, monthly_token_limit=10_000)
            await service.record_usage(
                db, self.uid, {"input_tokens": 6_000, "output_tokens": 4_000}
            )
            state = await service.get_budget_state(db, self.uid)
            self.assertEqual(state["used_tokens"], 10_000)
            self.assertTrue(state["exceeded"])
            self.assertTrue(state["blocked"])

            with self.assertRaises(Exception) as caught:
                await service.ensure_ai_budget(db, self.uid)
            self.assertEqual(getattr(caught.exception, "status_code", None), 402)
            self.assertEqual(caught.exception.detail["code"], "AI_BUDGET_EXCEEDED")

            state = await service.consent_to_overage(db, self.uid)
            self.assertTrue(state["overage_consent"])
            self.assertFalse(state["blocked"])
            await service.ensure_ai_budget(db, self.uid)

            state = await service.revoke_overage_consent(db, self.uid)
            self.assertTrue(state["blocked"])
            with self.assertRaises(Exception):
                await service.ensure_ai_budget(db, self.uid)

            await service.update_budget(db, self.uid, enabled=False)
            state = await service.get_budget_state(db, self.uid)
            self.assertFalse(state["blocked"])
            await service.ensure_ai_budget(db, self.uid)

    async def test_provider_factory_gate_blocks_before_any_provider_setup(self):
        from fastapi import HTTPException
        from app.ai.factory import AIProviderFactory

        async with self.factory() as db:
            await service.update_budget(db, self.uid, monthly_token_limit=10_000)
            await service.record_usage(
                db, self.uid, {"input_tokens": 10_000, "output_tokens": 0}
            )
            with self.assertRaises(HTTPException) as caught:
                await AIProviderFactory.create_provider(db=db, user_id=self.uid)
            self.assertEqual(caught.exception.status_code, 402)
            self.assertEqual(caught.exception.detail["code"], "AI_BUDGET_EXCEEDED")
            await service.consent_to_overage(db, self.uid)
            # After consent the gate opens and normal provider resolution resumes.
            with self.assertRaises(ValueError):
                await AIProviderFactory.create_provider(db=db, user_id=self.uid)

    async def test_usage_accumulates_and_concurrent_accounting_is_serialized(self):
        service.set_usage_session_factory(self.factory)
        async with self.factory() as db:
            await service.update_budget(db, self.uid, monthly_token_limit=1_000_000)
        service.schedule_usage_record(
            self.uid, {"input_tokens": 100, "output_tokens": 20, "configured_cost_usd": 0.01}
        )
        service.schedule_usage_record(
            self.uid, {"input_tokens": 50, "output_tokens": 30, "configured_cost_usd": 0.02}
        )
        await service.flush_usage_tasks()
        async with self.factory() as db:
            rows = (await db.scalars(select(AIUsageMonthly))).all()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0].total_tokens, 200)
            self.assertEqual(rows[0].input_tokens, 150)
            self.assertEqual(rows[0].output_tokens, 50)
            self.assertEqual(rows[0].calls, 2)
            self.assertAlmostEqual(rows[0].cost_usd, 0.03)
            state = await service.get_budget_state(db, self.uid)
            self.assertEqual(state["usage_percent"], 0.0)
            self.assertEqual(state["remaining_tokens"], 999_800)

    async def test_budget_interface_round_trip(self):
        app = FastAPI()
        app.include_router(budget_router.router, prefix="/api/ai-budget")

        async def db_dep():
            async with self.factory() as db:
                try:
                    yield db
                    await db.commit()
                except Exception:
                    await db.rollback()
                    raise

        async def user_dep(x_user: int = Header()):
            return SimpleNamespace(id=x_user)

        app.dependency_overrides[get_db] = db_dep
        app.dependency_overrides[get_current_user] = user_dep
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        )
        try:
            headers = {"x-user": str(self.uid)}
            response = await client.get("/api/ai-budget", headers=headers)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertIn("monthly_token_limit", response.json())
            response = await client.put(
                "/api/ai-budget", headers=headers, json={"monthly_token_limit": 50_000}
            )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["monthly_token_limit"], 50_000)
            response = await client.post("/api/ai-budget/consent", headers=headers)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertTrue(response.json()["overage_consent"])
            response = await client.delete("/api/ai-budget/consent", headers=headers)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertFalse(response.json()["overage_consent"])
        finally:
            await client.aclose()

    def test_chat_provider_error_preserves_budget_402(self):
        from fastapi import HTTPException
        from app.routers.chat import _chat_provider_error

        budget = HTTPException(
            status_code=402,
            detail={"code": "AI_BUDGET_EXCEEDED", "message": "本月 AI Token 预算已用尽。"},
        )
        caught = _chat_provider_error(budget, creating=True, provider_name="cpa-hkvps", model="m")
        self.assertIs(caught, budget)
        self.assertEqual(caught.status_code, 402)
        self.assertEqual(caught.detail["code"], "AI_BUDGET_EXCEEDED")

    def test_period_key_uses_china_month(self):
        utc = datetime(2026, 12, 31, 17, 0, tzinfo=timezone.utc)
        self.assertEqual(service.period_key(utc), "2027-01")
