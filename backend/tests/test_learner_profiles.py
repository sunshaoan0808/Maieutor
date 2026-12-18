"""学习档案：惰性默认、创建上限、编辑、激活切换、越权 404。"""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import httpx
from fastapi import FastAPI, Header
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models.learner_profile  # noqa: F401  注册模型表
from app.auth import get_current_user
from app.database import Base, get_db
from app.models.user import User
from app.routers import learner_profiles


class LearnerProfilesRouteTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(
            "sqlite+aiosqlite:///" + str(Path(self.temp.name) / "profiles.db")
        )
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)

        app = FastAPI()
        app.include_router(learner_profiles.router)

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
            owner = User(username="profile-owner", email="profile-owner@example.test", hashed_password="h")
            other = User(username="profile-other", email="profile-other@example.test", hashed_password="h")
            db.add_all([owner, other])
            await db.flush()
            self.uid, self.other = owner.id, other.id

    async def asyncTearDown(self):
        await self.client.aclose()
        await self.engine.dispose()
        self.temp.cleanup()

    def _headers(self, user_id=None):
        return {"x-user": str(self.uid if user_id is None else user_id)}

    async def _state(self, user_id=None):
        response = await self.client.get("/api/profiles", headers=self._headers(user_id))
        self.assertEqual(response.status_code, 200)
        return response.json()

    async def test_get_creates_default_profile_once(self):
        state = await self._state()
        self.assertEqual(state["max_profiles"], 5)
        self.assertEqual(len(state["profiles"]), 1)
        first = state["profiles"][0]
        self.assertEqual(first["name"], "学习者")
        self.assertEqual(first["gender"], "unspecified")
        self.assertEqual(first["teaching_language"], "zh-CN")
        self.assertEqual(first["occupation"], "")
        self.assertEqual(first["knowledge_level"], "unknown")
        self.assertEqual(first["learning_goal"], "")
        self.assertTrue(first["is_active"])
        self.assertEqual(state["active_profile_id"], first["id"])

        again = await self._state()
        self.assertEqual(len(again["profiles"]), 1)
        self.assertEqual(again["profiles"][0]["id"], first["id"])

    async def test_create_profile_appends_inactive(self):
        await self._state()
        response = await self.client.post(
            "/api/profiles",
            json={
                "name": "  英语小将  ",
                "gender": "male",
                "teaching_language": "en-US",
                "occupation": "  工艺工程师  ",
                "knowledge_level": "intermediate",
                "learning_goal": "  能独立做寿命预测  ",
            },
            headers=self._headers(),
        )
        self.assertEqual(response.status_code, 201)
        state = response.json()
        self.assertEqual(len(state["profiles"]), 2)
        created = state["profiles"][1]
        self.assertEqual(created["name"], "英语小将")
        self.assertEqual(created["gender"], "male")
        self.assertEqual(created["teaching_language"], "en-US")
        self.assertEqual(created["occupation"], "工艺工程师")
        self.assertEqual(created["knowledge_level"], "intermediate")
        self.assertEqual(created["learning_goal"], "能独立做寿命预测")
        self.assertFalse(created["is_active"])
        self.assertEqual(state["active_profile_id"], state["profiles"][0]["id"])

    async def test_create_before_first_get_bootstraps_default_then_adds_inactive(self):
        response = await self.client.post(
            "/api/profiles", json={"name": "先建档"}, headers=self._headers()
        )
        self.assertEqual(response.status_code, 201)
        state = response.json()
        self.assertEqual([p["name"] for p in state["profiles"]], ["学习者", "先建档"])
        self.assertEqual(state["profiles"][0]["id"], state["active_profile_id"])
        self.assertFalse(state["profiles"][1]["is_active"])

    async def test_create_rejects_empty_string_with_chinese_message(self):
        await self._state()
        response = await self.client.post(
            "/api/profiles", json={"name": ""}, headers=self._headers()
        )
        self.assertEqual(response.status_code, 422)
        self.assertIn("档案名称不能为空", response.text)

    async def test_create_rejects_blank_and_invalid_fields(self):
        await self._state()
        blank = await self.client.post(
            "/api/profiles", json={"name": "   "}, headers=self._headers()
        )
        self.assertEqual(blank.status_code, 422)
        self.assertIn("档案名称不能为空", blank.text)

        bad_gender = await self.client.post(
            "/api/profiles", json={"name": "甲", "gender": "robot"}, headers=self._headers()
        )
        self.assertEqual(bad_gender.status_code, 422)

        bad_language = await self.client.post(
            "/api/profiles",
            json={"name": "甲", "teaching_language": "xx-XX"},
            headers=self._headers(),
        )
        self.assertEqual(bad_language.status_code, 422)

        bad_level = await self.client.post(
            "/api/profiles",
            json={"name": "甲", "knowledge_level": "expert"},
            headers=self._headers(),
        )
        self.assertEqual(bad_level.status_code, 422)
        self.assertIn("当前水平取值不合法", bad_level.text)

    async def test_create_enforces_max_five(self):
        await self._state()
        for index in range(2, 6):
            response = await self.client.post(
                "/api/profiles", json={"name": f"档案{index}"}, headers=self._headers()
            )
            self.assertEqual(response.status_code, 201)
        full = await self._state()
        self.assertEqual(len(full["profiles"]), 5)

        overflow = await self.client.post(
            "/api/profiles", json={"name": "第六个"}, headers=self._headers()
        )
        self.assertEqual(overflow.status_code, 422)
        self.assertIn("最多只能有 5 个学习档案", overflow.text)

    async def test_patch_updates_profile_without_touching_active(self):
        await self._state()
        created = await self.client.post(
            "/api/profiles", json={"name": "日语君"}, headers=self._headers()
        )
        target_id = created.json()["profiles"][1]["id"]

        patched = await self.client.patch(
            f"/api/profiles/{target_id}",
            json={
                "name": "日语改名",
                "gender": "other",
                "teaching_language": "ja-JP",
                "occupation": "教师",
                "knowledge_level": "advanced",
                "learning_goal": "能读懂原版教材",
            },
            headers=self._headers(),
        )
        self.assertEqual(patched.status_code, 200)
        state = patched.json()
        target = next(p for p in state["profiles"] if p["id"] == target_id)
        self.assertEqual(target["name"], "日语改名")
        self.assertEqual(target["gender"], "other")
        self.assertEqual(target["teaching_language"], "ja-JP")
        self.assertEqual(target["occupation"], "教师")
        self.assertEqual(target["knowledge_level"], "advanced")
        self.assertEqual(target["learning_goal"], "能读懂原版教材")
        self.assertFalse(target["is_active"])
        self.assertEqual(state["active_profile_id"], state["profiles"][0]["id"])

        blank = await self.client.patch(
            f"/api/profiles/{target_id}", json={"name": ""}, headers=self._headers()
        )
        self.assertEqual(blank.status_code, 422)

    async def test_activate_switches_active_profile(self):
        await self._state()
        created = await self.client.post(
            "/api/profiles", json={"name": "韩语君"}, headers=self._headers()
        )
        target_id = created.json()["profiles"][1]["id"]

        activated = await self.client.post(
            f"/api/profiles/{target_id}/activate", headers=self._headers()
        )
        self.assertEqual(activated.status_code, 200)
        state = activated.json()
        self.assertEqual(state["active_profile_id"], target_id)
        actives = [p for p in state["profiles"] if p["is_active"]]
        self.assertEqual(len(actives), 1)
        self.assertEqual(actives[0]["id"], target_id)

    async def test_cross_user_profile_returns_404(self):
        await self._state()
        created = await self.client.post(
            "/api/profiles", json={"name": "私有档案"}, headers=self._headers()
        )
        target_id = created.json()["profiles"][1]["id"]

        patch_other = await self.client.patch(
            f"/api/profiles/{target_id}", json={"name": "偷改"}, headers=self._headers(self.other)
        )
        self.assertEqual(patch_other.status_code, 404)

        activate_other = await self.client.post(
            f"/api/profiles/{target_id}/activate", headers=self._headers(self.other)
        )
        self.assertEqual(activate_other.status_code, 404)

    async def test_profiles_are_scoped_per_user(self):
        owner_state = await self._state()
        other_state = await self._state(self.other)
        self.assertEqual(len(other_state["profiles"]), 1)
        self.assertNotEqual(
            owner_state["profiles"][0]["id"], other_state["profiles"][0]["id"]
        )
        self.assertTrue(other_state["profiles"][0]["is_active"])


if __name__ == "__main__":
    unittest.main()
