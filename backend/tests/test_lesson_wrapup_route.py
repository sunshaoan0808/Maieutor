"""结课三件套接口：幂等、原地重生成、失败不留半行。"""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from fastapi import FastAPI, Header
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401  注册全部模型
from app.auth import get_current_user
from app.database import Base, get_db
from app.models.lesson_wrapup import LessonWrapup
from app.models.material import Chapter, Material
from app.models.user import User
from app.routers.lessons import router
from app.services.lesson_wrapup_ai import GroupLine, WrapupPayload


def _payload(diary: str = "我原来以为照着公式套就行，其实我从来没看清定义域。" * 8) -> WrapupPayload:
    return WrapupPayload(
        diary_md=diary,
        group=[
            GroupLine(speaker="温和前辈", text="他这一步跳得太快了，定义域根本没提。"),
            GroupLine(speaker="毒舌教练", text="提了也没用，他连 g(x) 里 x 是什么都没说清。"),
            GroupLine(speaker="温和前辈", text="别急着笑他，我们自己第一次也是这么错的。"),
            GroupLine(speaker="毒舌教练", text="那就把这句留着，下节课开场再问他一回。"),
            GroupLine(speaker="温和前辈", text="行，看他这次能不能自己说出条件。"),
        ],
        next_hook="下回从 g(x) 的定义域接着问",
    )


class LessonWrapupRouteTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(
            "sqlite+aiosqlite:///" + str(Path(self.temp.name) / "wrapup.db")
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
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        )

        async with self.factory.begin() as db:
            owner = User(username="wrap-owner", email="wrap-owner@example.test", hashed_password="h")
            other = User(username="wrap-other", email="wrap-other@example.test", hashed_password="h")
            db.add_all([owner, other])
            await db.flush()
            self.uid, self.other = owner.id, other.id
            material = Material(user_id=owner.id, title="代数")
            db.add(material)
            await db.flush()
            self.material = material.id
            chapter = Chapter(
                material_id=material.id,
                title="函数与变化",
                content="g(x) = x + 1，定义域是实数集。",
                order_index=0,
            )
            db.add(chapter)
            await db.flush()
            self.chapter = chapter.id

    async def asyncTearDown(self):
        await self.client.aclose()
        await self.engine.dispose()
        self.temp.cleanup()

    def _provider_patch(self, side_effect):
        provider = SimpleNamespace(model="test-model")
        return patch(
            "app.services.lesson_wrapup_service.AIProviderFactory.create_provider",
            new=self._async_return(provider),
        ), patch(
            "app.services.lesson_wrapup_service.generate_wrapup_payload",
            new=side_effect,
        )

    @staticmethod
    def _async_return(value):
        async def _call(*_args, **_kwargs):
            return value

        return _call

    async def _count(self) -> int:
        async with self.factory() as db:
            return int(await db.scalar(select(func.count(LessonWrapup.id))) or 0)

    async def test_first_post_creates_one_row(self):
        payload = _payload()

        async def fake(*_a, **_k):
            return payload

        p1, p2 = self._provider_patch(fake)
        with p1, p2:
            response = await self.client.post(
                f"/api/lessons/chapters/{self.chapter}/wrapup", headers={"x-user": str(self.uid)}
            )
        self.assertEqual(response.status_code, 201, response.text)
        body = response.json()
        self.assertGreater(body["id"], 0)
        self.assertEqual(body["chapter_id"], self.chapter)
        self.assertEqual(len(body["group_lines"]), 5)
        self.assertEqual(body["next_hook"], "下回从 g(x) 的定义域接着问")
        self.assertFalse(body["degraded"])
        self.assertEqual(await self._count(), 1)

    async def test_second_post_without_force_reuses_row(self):
        calls = {"n": 0}

        async def fake(*_a, **_k):
            calls["n"] += 1
            return _payload()

        p1, p2 = self._provider_patch(fake)
        with p1, p2:
            first = await self.client.post(
                f"/api/lessons/chapters/{self.chapter}/wrapup", headers={"x-user": str(self.uid)}
            )
            second = await self.client.post(
                f"/api/lessons/chapters/{self.chapter}/wrapup", headers={"x-user": str(self.uid)}
            )
        self.assertEqual(first.status_code, 201)
        # 已存在 -> 200，并且回的是同一行
        self.assertEqual(second.status_code, 200)
        self.assertEqual(first.json()["id"], second.json()["id"])
        self.assertEqual(await self._count(), 1)
        self.assertEqual(calls["n"], 1, "已有记录时不应再次调用模型")

    async def test_force_regenerates_in_place(self):
        payloads = [_payload(), _payload("重来一次：我终于知道自己是没看清条件，而不是记不住公式。" * 8)]
        seen = {"n": 0}

        async def fake(*_a, **_k):
            value = payloads[min(seen["n"], len(payloads) - 1)]
            seen["n"] += 1
            return value

        p1, p2 = self._provider_patch(fake)
        with p1, p2:
            first = await self.client.post(
                f"/api/lessons/chapters/{self.chapter}/wrapup", headers={"x-user": str(self.uid)}
            )
            regenerated = await self.client.post(
                f"/api/lessons/chapters/{self.chapter}/wrapup?force=true",
                headers={"x-user": str(self.uid)},
            )
        self.assertEqual(first.status_code, 201)
        self.assertEqual(regenerated.status_code, 200, "原地重生成不该报 201")
        self.assertEqual(first.json()["id"], regenerated.json()["id"], "重生成必须原地更新")
        self.assertEqual(first.json()["created_at"], regenerated.json()["created_at"])
        self.assertNotEqual(first.json()["diary_md"], regenerated.json()["diary_md"])
        self.assertEqual(seen["n"], 2)
        self.assertEqual(await self._count(), 1)

    async def test_other_users_chapter_is_404(self):
        response = await self.client.get(
            f"/api/lessons/chapters/{self.chapter}/wrapup", headers={"x-user": str(self.other)}
        )
        self.assertEqual(response.status_code, 404)

    async def test_missing_wrapup_is_404(self):
        response = await self.client.get(
            f"/api/lessons/chapters/{self.chapter}/wrapup", headers={"x-user": str(self.uid)}
        )
        self.assertEqual(response.status_code, 404)

    async def test_generation_failure_returns_502_and_leaves_no_row(self):
        async def boom(*_a, **_k):
            raise RuntimeError("provider down")

        p1, p2 = self._provider_patch(boom)
        with p1, p2:
            response = await self.client.post(
                f"/api/lessons/chapters/{self.chapter}/wrapup", headers={"x-user": str(self.uid)}
            )
        self.assertEqual(response.status_code, 502)
        self.assertEqual(await self._count(), 0)
