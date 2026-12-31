"""苏格拉底锦囊：三条主意必须可执行、半句开头、不编造证据。"""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from fastapi import FastAPI, Header
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401  注册全部模型
from app.auth import get_current_user
from app.database import Base, get_db
from app.models.material import Chapter, Material
from app.models.user import User
from app.routers.coach import router
from app.services.coach_hints_service import (
    HintsPayload,
    build_evidence_block,
    generate_hints_payload,
    validate_payload,
)


def _three(**over):
    hint = {"title": "理解偏了", "why": "你把定义域当成值域了。", "starter": "我原来以为这块是，"}
    hint.update(over)
    return {"hints": [hint, {"title": "还缺一块", "why": "还没说 x 的取值范围。", "starter": "这里是不是少了，"},
                     {"title": "连上旧知", "why": "上节课讲过复合函数的条件。", "starter": "上节课那个条件，"}]}


class FakeProvider:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    async def chat(self, messages, system_prompt=None, **_kwargs):
        self.calls.append(system_prompt or "")
        return self.replies.pop(0)


class ValidateTests(unittest.TestCase):
    def test_accepts_three_allowed_titles(self):
        payload = validate_payload(HintsPayload.model_validate(_three()), has_evidence=True)
        self.assertEqual([h.title for h in payload.hints], ["理解偏了", "还缺一块", "连上旧知"])

    def test_rejects_title_outside_set(self):
        with self.assertRaises(ValueError):
            validate_payload(HintsPayload.model_validate(_three(title="随便聊聊")), True)

    def test_rejects_duplicate_titles(self):
        raw = _three()
        raw["hints"][1]["title"] = "理解偏了"
        with self.assertRaises(ValueError):
            validate_payload(HintsPayload.model_validate(raw), True)

    def test_rejects_complete_sentence_starter(self):
        # 替学生把话说完 = 不合格：必须以逗号或冒号收尾
        with self.assertRaises(ValueError):
            validate_payload(
                HintsPayload.model_validate(_three(starter="因为定义域是实数集所以没问题")), True
            )

    def test_no_evidence_forces_honest_why(self):
        payload = validate_payload(HintsPayload.model_validate(_three()), has_evidence=False)
        self.assertTrue(all(h.why == "这节课还没讲到这块" for h in payload.hints))

    def test_evidence_block_is_capped(self):
        block = build_evidence_block(
            {"chapter_title": "长章", "key_points": ["要点" * 900] * 6}, chapter_id=7
        )
        self.assertLessEqual(len(block), 4000)
        self.assertIn("chapter:7", block)


class GeneratePayloadTests(unittest.IsolatedAsyncioTestCase):
    async def test_one_bad_reply_is_retried_then_accepted(self):
        provider = FakeProvider(["not json at all", json.dumps(_three())])
        payload = await generate_hints_payload(provider, {"key_points": ["定义域"]}, 3, "")
        self.assertEqual(len(payload.hints), 3)
        self.assertEqual(len(provider.calls), 2)
        self.assertIn("只输出 JSON", provider.calls[1])

    async def test_two_bad_replies_raise(self):
        provider = FakeProvider(["nope", "still nope"])
        with self.assertRaises(ValueError):
            await generate_hints_payload(provider, {"key_points": ["定义域"]}, 3, "")


class StuckHintsRouteTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(
            "sqlite+aiosqlite:///" + str(Path(self.temp.name) / "hints.db")
        )
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)

        app = FastAPI()
        app.include_router(router)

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
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")

        async with self.factory.begin() as db:
            owner = User(username="hint-owner", email="hint-owner@example.test", hashed_password="h")
            other = User(username="hint-other", email="hint-other@example.test", hashed_password="h")
            db.add_all([owner, other])
            await db.flush()
            self.uid, self.other = owner.id, other.id
            material = Material(user_id=owner.id, title="代数")
            db.add(material)
            await db.flush()
            chapter = Chapter(material_id=material.id, title="函数", content="g(x)=x+1", order_index=0)
            db.add(chapter)
            await db.flush()
            self.chapter = chapter.id

    async def asyncTearDown(self):
        await self.client.aclose()
        await self.engine.dispose()
        self.temp.cleanup()

    def _patch(self, side_effect):
        async def _provider(*_a, **_k):
            return SimpleNamespace(model="test-model")

        return patch(
            "app.services.coach_hints_service.AIProviderFactory.create_provider", new=_provider
        ), patch("app.services.coach_hints_service.generate_hints_payload", new=side_effect)

    async def test_returns_three_hints(self):
        async def fake(*_a, **_k):
            return HintsPayload.model_validate(_three())

        p1, p2 = self._patch(fake)
        with p1, p2:
            res = await self.client.post(
                "/stuck-hints", json={"chapter_id": self.chapter}, headers={"x-user": str(self.uid)}
            )
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertEqual(body["chapter_id"], self.chapter)
        self.assertEqual(len(body["hints"]), 3)
        self.assertTrue(body["hints"][0]["starter"].endswith("，"))

    async def test_other_users_chapter_is_404(self):
        res = await self.client.post(
            "/stuck-hints", json={"chapter_id": self.chapter}, headers={"x-user": str(self.other)}
        )
        self.assertEqual(res.status_code, 404)

    async def test_provider_failure_is_502(self):
        async def boom(*_a, **_k):
            raise ValueError("coach_hints_parse_failed")

        p1, p2 = self._patch(boom)
        with p1, p2:
            res = await self.client.post(
                "/stuck-hints", json={"chapter_id": self.chapter}, headers={"x-user": str(self.uid)}
            )
        self.assertEqual(res.status_code, 502)
        self.assertIn("锦囊", res.json()["detail"])
