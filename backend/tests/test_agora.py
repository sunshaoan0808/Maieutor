"""Agora 市集：发布/更新、列表搜索、复制到自己的世界、下架。"""
import tempfile
import unittest
from pathlib import Path

import httpx
from fastapi import FastAPI, Header
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import selectinload

import app.models  # noqa: F401  注册全部模型
from app.auth import get_current_user
from app.database import Base, get_db
from app.models.user import User
from app.models.world import World, WorldCompanion
from app.routers import agora, worlds

class AgoraRouteTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(
            "sqlite+aiosqlite:///" + str(Path(self.temp.name) / "agora.db")
        )
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)

        app = FastAPI()
        app.include_router(agora.router)
        app.include_router(worlds.router)

        async def db_dep():
            async with self.factory() as db:
                try:
                    yield db
                    await db.commit()
                except Exception:
                    await db.rollback()
                    raise

        async def user_dep(x_user: int = Header()):
            return type("User", (), {"id": x_user})()

        app.dependency_overrides[get_db] = db_dep
        app.dependency_overrides[get_current_user] = user_dep
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        )

        async with self.factory.begin() as db:
            owner = User(username="agora-owner", email="agora-owner@example.test", hashed_password="h")
            other = User(username="agora-other", email="agora-other@example.test", hashed_password="h")
            db.add_all([owner, other])
            await db.flush()
            self.owner_id = owner.id
            self.other_id = other.id

    async def asyncTearDown(self):
        await self.client.aclose()
        await self.engine.dispose()
        self.temp.cleanup()

    def _headers(self, user_id=None):
        return {"x-user": str(self.owner_id if user_id is None else user_id)}

    async def _create_world(
        self,
        user_id: int,
        name: str,
        companions: dict | None = None,
        *,
        story: str = "测试背景",
        learner_profile: str = "测试画像",
    ) -> int:
        """Helper to create a world with companions."""
        async with self.factory.begin() as db:
            world = World(
                user_id=user_id,
                name=name,
                story=story,
                learner_profile=learner_profile,
            )
            db.add(world)
            await db.flush()
            if companions is None:
                companions = {}
            for slot, data in companions.items():
                db.add(
                    WorldCompanion(
                        world_id=world.id,
                        slot=slot,
                        name=data.get("name", ""),
                        bio=data.get("bio", ""),
                        pronoun=data.get("pronoun", ""),
                        personality=data.get("personality", ""),
                        avatar_url=data.get("avatar_url", ""),
                    )
                )
            await db.flush()
            return world.id

    async def _get_worlds(self, user_id=None):
        return await self.client.get("/api/worlds", headers=self._headers(user_id))

    # --- 基础发布/更新测试 ---

    async def test_publish_creates_listing_with_snapshot(self):
        world_id = await self._create_world(
            self.owner_id,
            "我的世界",
            {
                "npc_a": {"name": "邱灵霓", "personality": "严格"},
                "npc_b": {"name": "闻莺", "personality": "温柔"},
                "npc_c": {"name": "默默", "personality": "沉默"},
            },
        )

        resp = await self.client.post(
            "/api/agora/publish",
            json={"world_id": world_id},
            headers=self._headers(self.owner_id),
        )
        self.assertEqual(resp.status_code, 201, resp.text)
        listing = resp.json()
        self.assertEqual(listing["name"], "我的世界")
        self.assertEqual(listing["story"], "测试背景")
        self.assertEqual(listing["learner_profile"], "测试画像")
        self.assertTrue(listing["is_mine"])
        self.assertEqual(len(listing["companions"]), 3)
        self.assertEqual(listing["companions"][0]["slot"], "npc_a")
        self.assertEqual(listing["companions"][0]["name"], "邱灵霓")
        self.assertEqual(listing["companions"][1]["slot"], "npc_b")
        self.assertEqual(listing["companions"][1]["name"], "闻莺")
        self.assertEqual(listing["companions"][2]["slot"], "npc_c")
        self.assertEqual(listing["companions"][2]["name"], "默默")

    async def test_publish_snapshot_excludes_avatar_url(self):
        world_id = await self._create_world(
            self.owner_id,
            "带头像的世界",
            {"npc_a": {"name": "邱灵霓", "avatar_url": "/api/uploads/images/1/a.png"}},
        )
        resp = await self.client.post(
            "/api/agora/publish",
            json={"world_id": world_id},
            headers=self._headers(self.owner_id),
        )
        self.assertEqual(resp.status_code, 201, resp.text)
        self.assertNotIn("avatar_url", resp.json()["companions"][0])

        listing_id = resp.json()["id"]
        copied = await self.client.post(
            f"/api/agora/{listing_id}/copy", headers=self._headers(self.other_id)
        )
        self.assertEqual(copied.status_code, 201, copied.text)
        self.assertFalse(copied.json()["companions"][0].get("avatar_url"))

        async with self.factory() as db:
            world = await db.scalar(
                select(World)
                .where(World.id == copied.json()["id"])
                .options(selectinload(World.companions))
            )
            self.assertEqual(world.companions[0].avatar_url, "")

    async def test_publish_upserts_not_duplicate(self):
        world_id = await self._create_world(self.owner_id, "世界A")

        # First publish
        await self.client.post(
            "/api/agora/publish", json={"world_id": world_id}, headers=self._headers(self.owner_id)
        )
        # Second publish (should update)
        resp = await self.client.post(
            "/api/agora/publish", json={"world_id": world_id}, headers=self._headers(self.owner_id)
        )
        self.assertEqual(resp.status_code, 201)

        # Should only have one listing
        list_resp = await self.client.get("/api/agora", headers=self._headers(self.owner_id))
        self.assertEqual(list_resp.json()["total"], 1)

    async def test_publish_other_users_world_404(self):
        world_id = await self._create_world(self.other_id, "别人的世界")
        resp = await self.client.post(
            "/api/agora/publish",
            json={"world_id": world_id},
            headers=self._headers(self.owner_id),
        )
        self.assertEqual(resp.status_code, 404)

    async def test_publish_nonexistent_world_404(self):
        resp = await self.client.post(
            "/api/agora/publish",
            json={"world_id": 999999},
            headers=self._headers(self.owner_id),
        )
        self.assertEqual(resp.status_code, 404)

    # --- 列表/搜索测试 ---

    async def test_list_agora_orders_by_updated_desc(self):
        world1 = await self._create_world(self.owner_id, "世界A")
        world2 = await self._create_world(self.owner_id, "世界B")

        await self.client.post(
            "/api/agora/publish", json={"world_id": world1}, headers=self._headers(self.owner_id)
        )
        await self.client.post(
            "/api/agora/publish", json={"world_id": world2}, headers=self._headers(self.owner_id)
        )

        resp = await self.client.get("/api/agora", headers=self._headers(self.owner_id))
        self.assertEqual(resp.status_code, 200)
        listings = resp.json()["listings"]
        self.assertEqual(len(listings), 2)
        # Later publish (world2) should be first
        self.assertEqual(listings[0]["name"], "世界B")
        self.assertEqual(listings[1]["name"], "世界A")

    async def test_list_agora_search_by_name(self):
        world1 = await self._create_world(self.owner_id, "星海学园")
        world2 = await self._create_world(self.owner_id, "深蓝图书馆")

        await self.client.post(
            "/api/agora/publish", json={"world_id": world1}, headers=self._headers(self.owner_id)
        )
        await self.client.post(
            "/api/agora/publish", json={"world_id": world2}, headers=self._headers(self.owner_id)
        )

        resp = await self.client.get("/api/agora?q=星海", headers=self._headers(self.owner_id))
        self.assertEqual(resp.status_code, 200)
        listings = resp.json()["listings"]
        self.assertEqual(len(listings), 1)
        self.assertEqual(listings[0]["name"], "星海学园")

    async def test_list_agora_search_by_story(self):
        world_id = await self._create_world(self.owner_id, "世界X", story="这是一个神奇的故事")

        await self.client.post(
            "/api/agora/publish", json={"world_id": world_id}, headers=self._headers(self.owner_id)
        )

        resp = await self.client.get("/api/agora?q=神奇", headers=self._headers(self.owner_id))
        self.assertEqual(resp.status_code, 200)
        listings = resp.json()["listings"]
        self.assertEqual(len(listings), 1)

    async def test_list_agora_search_case_insensitive(self):
        world_id = await self._create_world(self.owner_id, "HELLO WORLD")

        await self.client.post(
            "/api/agora/publish", json={"world_id": world_id}, headers=self._headers(self.owner_id)
        )

        resp = await self.client.get("/api/agora?q=hello", headers=self._headers(self.owner_id))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.json()["listings"]), 1)

    async def test_list_agora_truncates_oversized_query(self):
        world_id = await self._create_world(self.owner_id, "世界X")
        await self.client.post(
            "/api/agora/publish", json={"world_id": world_id}, headers=self._headers(self.owner_id)
        )
        resp = await self.client.get(
            "/api/agora", params={"q": "长" * 120}, headers=self._headers(self.owner_id)
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["listings"], [])

    async def test_list_agora_limit_60(self):
        for i in range(65):
            world_id = await self._create_world(self.owner_id, f"世界{i}")
            await self.client.post(
                "/api/agora/publish", json={"world_id": world_id}, headers=self._headers(self.owner_id)
            )

        resp = await self.client.get("/api/agora", headers=self._headers(self.owner_id))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.json()["listings"]), 60)
        self.assertEqual(resp.json()["total"], 65)

    async def test_list_agora_other_user_sees_listings_without_owner_info(self):
        world_id = await self._create_world(self.owner_id, "公开世界")
        await self.client.post(
            "/api/agora/publish", json={"world_id": world_id}, headers=self._headers(self.owner_id)
        )

        resp = await self.client.get("/api/agora", headers=self._headers(self.other_id))
        self.assertEqual(resp.status_code, 200)
        listings = resp.json()["listings"]
        self.assertEqual(len(listings), 1)
        self.assertFalse(listings[0]["is_mine"])
        # Ensure no owner_id or source_world_id in response
        self.assertNotIn("owner_id", listings[0])
        self.assertNotIn("source_world_id", listings[0])

    # --- 复制测试 ---

    async def test_copy_listing_creates_new_world(self):
        world_id = await self._create_world(
            self.owner_id,
            "原世界",
            {
                "npc_a": {"name": "邱灵霓", "personality": "严格"},
                "npc_b": {"name": "闻莺", "personality": "温柔"},
                "npc_c": {"name": "默默", "personality": "沉默"},
            },
        )
        publish_resp = await self.client.post(
            "/api/agora/publish", json={"world_id": world_id}, headers=self._headers(self.owner_id)
        )
        listing_id = publish_resp.json()["id"]

        # Other user copies
        resp = await self.client.post(
            f"/api/agora/{listing_id}/copy", headers=self._headers(self.other_id)
        )
        self.assertEqual(resp.status_code, 201, resp.text)
        new_world = resp.json()
        self.assertEqual(new_world["name"], "原世界（市集）")
        self.assertEqual(new_world["story"], "测试背景")
        self.assertEqual(new_world["learner_profile"], "测试画像")
        self.assertTrue(new_world["is_active"])  # First world for other user
        self.assertEqual(len(new_world["companions"]), 3)
        self.assertEqual(new_world["companions"][0]["name"], "邱灵霓")
        self.assertEqual(new_world["companions"][1]["name"], "闻莺")
        self.assertEqual(new_world["companions"][2]["name"], "默默")

    async def test_copy_listing_owner_can_also_copy(self):
        world_id = await self._create_world(self.owner_id, "我的世界")
        publish_resp = await self.client.post(
            "/api/agora/publish", json={"world_id": world_id}, headers=self._headers(self.owner_id)
        )
        listing_id = publish_resp.json()["id"]

        # Owner copies their own listing
        resp = await self.client.post(
            f"/api/agora/{listing_id}/copy", headers=self._headers(self.owner_id)
        )
        self.assertEqual(resp.status_code, 201)
        new_world = resp.json()
        self.assertFalse(new_world["is_active"])  # Not first world

    async def test_copy_listing_name_truncated_at_50(self):
        long_name = "长" * 50
        world_id = await self._create_world(self.owner_id, long_name)
        publish_resp = await self.client.post(
            "/api/agora/publish", json={"world_id": world_id}, headers=self._headers(self.owner_id)
        )
        listing_id = publish_resp.json()["id"]

        resp = await self.client.post(
            f"/api/agora/{listing_id}/copy", headers=self._headers(self.other_id)
        )
        self.assertEqual(resp.status_code, 201)
        self.assertEqual(len(resp.json()["name"]), 50)

    async def test_copy_listing_empty_name_fallback(self):
        world_id = await self._create_world(self.owner_id, "")
        publish_resp = await self.client.post(
            "/api/agora/publish", json={"world_id": world_id}, headers=self._headers(self.owner_id)
        )
        listing_id = publish_resp.json()["id"]

        resp = await self.client.post(
            f"/api/agora/{listing_id}/copy", headers=self._headers(self.other_id)
        )
        self.assertEqual(resp.status_code, 201)
        self.assertEqual(resp.json()["name"], "来自市集的世界")

    async def test_copy_listing_missing_slots_filled(self):
        world_id = await self._create_world(
            self.owner_id,
            "只有A",
            {"npc_a": {"name": "只有A"}},
        )
        publish_resp = await self.client.post(
            "/api/agora/publish", json={"world_id": world_id}, headers=self._headers(self.owner_id)
        )
        listing_id = publish_resp.json()["id"]

        resp = await self.client.post(
            f"/api/agora/{listing_id}/copy", headers=self._headers(self.other_id)
        )
        self.assertEqual(resp.status_code, 201)
        new_world = resp.json()
        self.assertEqual(len(new_world["companions"]), 3)
        self.assertEqual(new_world["companions"][0]["name"], "只有A")
        self.assertEqual(new_world["companions"][1]["name"], "")
        self.assertEqual(new_world["companions"][2]["name"], "")

    async def test_copy_listing_nonexistent_404(self):
        resp = await self.client.post(
            "/api/agora/999999/copy", headers=self._headers(self.other_id)
        )
        self.assertEqual(resp.status_code, 404)

    async def test_copy_listing_creates_in_single_transaction(self):
        # Verify world + companions created atomically
        world_id = await self._create_world(self.owner_id, "事务测试")
        publish_resp = await self.client.post(
            "/api/agora/publish", json={"world_id": world_id}, headers=self._headers(self.owner_id)
        )
        listing_id = publish_resp.json()["id"]

        resp = await self.client.post(
            f"/api/agora/{listing_id}/copy", headers=self._headers(self.other_id)
        )
        self.assertEqual(resp.status_code, 201)

        # Verify in DB
        async with self.factory() as db:
            worlds = list(
                (
                    await db.scalars(
                        select(World)
                        .where(World.user_id == self.other_id)
                        .options(selectinload(World.companions))
                    )
                ).all()
            )
        self.assertEqual(len(worlds), 1)
        self.assertEqual(len(worlds[0].companions), 3)

    # --- 下架测试 ---

    async def test_delete_own_listing(self):
        world_id = await self._create_world(self.owner_id, "要下架的世界")
        publish_resp = await self.client.post(
            "/api/agora/publish", json={"world_id": world_id}, headers=self._headers(self.owner_id)
        )
        listing_id = publish_resp.json()["id"]

        resp = await self.client.delete(
            f"/api/agora/{listing_id}", headers=self._headers(self.owner_id)
        )
        self.assertEqual(resp.status_code, 204)

        # Verify removed from list
        list_resp = await self.client.get("/api/agora", headers=self._headers(self.owner_id))
        self.assertEqual(list_resp.json()["total"], 0)

    async def test_delete_other_users_listing_404(self):
        world_id = await self._create_world(self.owner_id, "别人的发布")
        publish_resp = await self.client.post(
            "/api/agora/publish", json={"world_id": world_id}, headers=self._headers(self.owner_id)
        )
        listing_id = publish_resp.json()["id"]

        resp = await self.client.delete(
            f"/api/agora/{listing_id}", headers=self._headers(self.other_id)
        )
        self.assertEqual(resp.status_code, 404)

        # Original listing should still exist
        list_resp = await self.client.get("/api/agora", headers=self._headers(self.owner_id))
        self.assertEqual(list_resp.json()["total"], 1)

    async def test_delete_nonexistent_listing_404(self):
        resp = await self.client.delete(
            "/api/agora/999999", headers=self._headers(self.owner_id)
        )
        self.assertEqual(resp.status_code, 404)

    # --- 修改源世界不影响快照 ---

    async def test_source_world_change_does_not_affect_snapshot(self):
        world_id = await self._create_world(
            self.owner_id, "原名字", {"npc_a": {"name": "原名"}}
        )
        publish_resp = await self.client.post(
            "/api/agora/publish", json={"world_id": world_id}, headers=self._headers(self.owner_id)
        )
        listing_id = publish_resp.json()["id"]

        # Modify source world
        await self.client.patch(
            f"/api/worlds/{world_id}",
            json={"name": "新名字", "story": "新故事"},
            headers=self._headers(self.owner_id),
        )
        await self.client.patch(
            f"/api/worlds/{world_id}/companions/npc_a",
            json={"name": "新名", "personality": "新性格"},
            headers=self._headers(self.owner_id),
        )

        # Listing should remain unchanged
        list_resp = await self.client.get("/api/agora", headers=self._headers(self.owner_id))
        listing = list_resp.json()["listings"][0]
        self.assertEqual(listing["name"], "原名字")
        self.assertEqual(listing["story"], "测试背景")
        self.assertEqual(listing["companions"][0]["name"], "原名")

    # --- 复制后修改不反向影响 listing ---

    async def test_copy_modification_does_not_affect_listing(self):
        world_id = await self._create_world(
            self.owner_id, "源世界", {"npc_a": {"name": "源同伴"}}
        )
        publish_resp = await self.client.post(
            "/api/agora/publish", json={"world_id": world_id}, headers=self._headers(self.owner_id)
        )
        listing_id = publish_resp.json()["id"]

        # Copy
        copy_resp = await self.client.post(
            f"/api/agora/{listing_id}/copy", headers=self._headers(self.other_id)
        )
        new_world_id = copy_resp.json()["id"]

        # Modify copied world
        await self.client.patch(
            f"/api/worlds/{new_world_id}",
            json={"name": "复制后改名"},
            headers=self._headers(self.other_id),
        )
        await self.client.patch(
            f"/api/worlds/{new_world_id}/companions/npc_a",
            json={"name": "复制后改名"},
            headers=self._headers(self.other_id),
        )

        # Original listing unchanged
        list_resp = await self.client.get("/api/agora", headers=self._headers(self.owner_id))
        listing = list_resp.json()["listings"][0]
        self.assertEqual(listing["name"], "源世界")
        self.assertEqual(listing["companions"][0]["name"], "源同伴")
