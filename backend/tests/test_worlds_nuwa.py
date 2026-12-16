"""世界 + 三同伴 + 激活切换、女娲改设定、按章节读群聊记录。"""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from fastapi import FastAPI, Header
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401  注册全部模型
from app.auth import get_current_user
from app.database import Base, get_db
from app.models.lesson_wrapup import LessonWrapup
from app.models.material import Chapter, Material
from app.models.user import User
from app.models.world import World
from app.routers import lessons, worlds
from app.services import lesson_wrapup_service


class StubProvider:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []
        self.model = "test-model"

    async def chat(self, messages=None, system_prompt=None, **_kwargs):
        self.calls.append({"messages": messages, "system_prompt": system_prompt})
        index = min(len(self.calls) - 1, len(self.responses) - 1)
        return self.responses[index]


class WorldsNuwaRouteTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(
            "sqlite+aiosqlite:///" + str(Path(self.temp.name) / "worlds.db")
        )
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)

        app = FastAPI()
        app.include_router(worlds.router)
        app.include_router(lessons.router)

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
            owner = User(username="world-owner", email="world-owner@example.test", hashed_password="h")
            other = User(username="world-other", email="world-other@example.test", hashed_password="h")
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

    def _headers(self, user_id=None):
        return {"x-user": str(self.uid if user_id is None else user_id)}

    async def _get_worlds(self, user_id=None):
        return await self.client.get("/api/worlds", headers=self._headers(user_id))

    def _provider_patch(self, provider):
        async def create_provider(*_a, **_k):
            return provider

        return patch(
            "app.services.nuwa_service.AIProviderFactory.create_provider",
            new=create_provider,
        )

    @staticmethod
    def _nuwa_response(reply, edits=None):
        return json.dumps(
            {"reply": reply, "edits": edits or []}, ensure_ascii=False
        )

    # --- worlds ---------------------------------------------------------

    async def test_get_worlds_lazily_creates_one_default_with_three_companions(self):
        first = await self._get_worlds()
        self.assertEqual(first.status_code, 200, first.text)
        body = first.json()
        self.assertEqual(len(body["worlds"]), 1)
        world = body["worlds"][0]
        self.assertTrue(world["is_active"])
        self.assertEqual(body["active_world_id"], world["id"])
        self.assertEqual(
            [c["slot"] for c in world["companions"]], ["npc_a", "npc_b", "npc_c"]
        )
        self.assertTrue(all(c["name"] for c in world["companions"]))

        second = await self._get_worlds()
        self.assertEqual(second.status_code, 200)
        self.assertEqual(len(second.json()["worlds"]), 1)

    async def test_create_patch_companion_and_activate(self):
        base = (await self._get_worlds()).json()
        default_id = base["active_world_id"]

        created = await self.client.post(
            "/api/worlds", json={"name": "新世界"}, headers=self._headers()
        )
        self.assertEqual(created.status_code, 201, created.text)
        new_world = created.json()
        self.assertFalse(new_world["is_active"])
        self.assertEqual(len(new_world["companions"]), 3)
        new_id = new_world["id"]

        patched = await self.client.patch(
            f"/api/worlds/{new_id}",
            json={"name": "星海学园", "story": "漂浮在云上的学园", "learner_profile": "偏爱图像"},
            headers=self._headers(),
        )
        self.assertEqual(patched.status_code, 200, patched.text)
        self.assertEqual(patched.json()["name"], "星海学园")
        self.assertEqual(patched.json()["story"], "漂浮在云上的学园")

        companion = await self.client.patch(
            f"/api/worlds/{new_id}/companions/npc_b",
            json={"name": "闻莺", "bio": "爱记笔记", "pronoun": "她", "personality": "温柔较真"},
            headers=self._headers(),
        )
        self.assertEqual(companion.status_code, 200, companion.text)
        self.assertEqual(companion.json()["name"], "闻莺")
        self.assertEqual(companion.json()["personality"], "温柔较真")

        bad_slot = await self.client.patch(
            f"/api/worlds/{new_id}/companions/npc_x",
            json={"name": "谁"},
            headers=self._headers(),
        )
        self.assertEqual(bad_slot.status_code, 404)

        activated = await self.client.post(
            f"/api/worlds/{new_id}/activate", headers=self._headers()
        )
        self.assertEqual(activated.status_code, 200, activated.text)
        self.assertTrue(activated.json()["is_active"])

        listing = (await self._get_worlds()).json()
        self.assertEqual(listing["active_world_id"], new_id)
        flags = {row["id"]: row["is_active"] for row in listing["worlds"]}
        self.assertFalse(flags[default_id])
        self.assertTrue(flags[new_id])

    async def test_length_validation_rejects_without_writing(self):
        world_id = (await self._get_worlds()).json()["active_world_id"]

        too_long_bio = await self.client.patch(
            f"/api/worlds/{world_id}/companions/npc_a",
            json={"bio": "长" * 201},
            headers=self._headers(),
        )
        self.assertEqual(too_long_bio.status_code, 422)

        too_long_story = await self.client.patch(
            f"/api/worlds/{world_id}",
            json={"story": "长" * 2001},
            headers=self._headers(),
        )
        self.assertEqual(too_long_story.status_code, 422)

        too_long_name = await self.client.post(
            "/api/worlds", json={"name": "名" * 51}, headers=self._headers()
        )
        self.assertEqual(too_long_name.status_code, 422)

        world = (await self._get_worlds()).json()["worlds"][0]
        self.assertEqual(world["story"], "")
        self.assertEqual(world["companions"][0]["bio"], "")

    async def test_other_users_world_is_404(self):
        world_id = (await self._get_worlds()).json()["active_world_id"]
        for method, path, body in (
            ("patch", f"/api/worlds/{world_id}", {"name": "偷改"}),
            ("patch", f"/api/worlds/{world_id}/companions/npc_a", {"name": "偷改"}),
            ("post", f"/api/worlds/{world_id}/activate", None),
            ("post", f"/api/worlds/{world_id}/nuwa", {"message": "把同伴改一下"}),
        ):
            kwargs = {"headers": self._headers(self.other)}
            if body is not None:
                kwargs["json"] = body
            response = await getattr(self.client, method)(path, **kwargs)
            self.assertEqual(response.status_code, 404, f"{method} {path}: {response.text}")

    # --- nuwa -----------------------------------------------------------

    async def test_nuwa_changes_only_requested_field_and_reports_real_diff(self):
        world_id = (await self._get_worlds()).json()["active_world_id"]
        await self.client.patch(
            f"/api/worlds/{world_id}/companions/npc_a",
            json={"name": "邱灵霓", "personality": "内向安静"},
            headers=self._headers(),
        )
        await self.client.patch(
            f"/api/worlds/{world_id}/companions/npc_b",
            json={"name": "闻莺", "personality": "温柔"},
            headers=self._headers(),
        )
        provider = StubProvider(
            [
                self._nuwa_response(
                    "我把邱灵霓改得外向了。（系统核对：这一轮只修改了邱灵霓的性格和闻莺的性格。）",
                    [
                        {"path": "npc_a.personality", "value": "外向活泼，爱抢话"},
                        {"path": "npc_b.personality", "value": "温柔"},
                    ],
                )
            ]
        )
        with self._provider_patch(provider):
            response = await self.client.post(
                f"/api/worlds/{world_id}/nuwa",
                json={"message": "把邱灵霓的性格改成外向一点"},
                headers=self._headers(),
            )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["changed"], ["npc_a"])
        self.assertTrue(
            body["reply"].endswith("（系统核对：这一轮只修改了邱灵霓的性格，其他设定没有变。）"),
            body["reply"],
        )
        self.assertNotIn("闻莺的性格", body["reply"])
        companions = {c["slot"]: c for c in body["world"]["companions"]}
        self.assertEqual(companions["npc_a"]["personality"], "外向活泼，爱抢话")
        self.assertEqual(companions["npc_b"]["personality"], "温柔")
        self.assertEqual(body["world"]["story"], "")
        self.assertEqual(len(provider.calls), 1)
        self.assertIn("Current world settings", provider.calls[0]["messages"][0]["content"])

    async def test_nuwa_no_effective_change_reports_none(self):
        world_id = (await self._get_worlds()).json()["active_world_id"]
        await self.client.patch(
            f"/api/worlds/{world_id}/companions/npc_a",
            json={"name": "邱灵霓", "personality": "安静"},
            headers=self._headers(),
        )
        provider = StubProvider(
            [
                self._nuwa_response(
                    "看起来不需要改。",
                    [{"path": "npc_a.personality", "value": "安静"}],
                )
            ]
        )
        with self._provider_patch(provider):
            response = await self.client.post(
                f"/api/worlds/{world_id}/nuwa",
                json={"message": "随便看看"},
                headers=self._headers(),
            )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["changed"], [])
        self.assertTrue(
            body["reply"].endswith("（系统核对：这一轮没有修改任何设定。）"), body["reply"]
        )
        companion = body["world"]["companions"][0]
        self.assertEqual(companion["personality"], "安静")

    async def test_nuwa_retries_once_after_bad_json(self):
        world_id = (await self._get_worlds()).json()["active_world_id"]
        provider = StubProvider(
            [
                "not json",
                self._nuwa_response(
                    "改好了。", [{"path": "story", "value": "海边的学校"}]
                ),
            ]
        )
        with self._provider_patch(provider):
            response = await self.client.post(
                f"/api/worlds/{world_id}/nuwa",
                json={"message": "故事改成海边的学校"},
                headers=self._headers(),
            )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["changed"], ["story"])
        self.assertEqual(len(provider.calls), 2)
        retry_prompt = provider.calls[1]["messages"][0]["content"]
        self.assertIn("上一次输出没有通过解析或校验", retry_prompt)

    async def test_nuwa_two_failures_return_502_without_partial_write(self):
        world_id = (await self._get_worlds()).json()["active_world_id"]
        await self.client.patch(
            f"/api/worlds/{world_id}",
            json={"story": "原设定"},
            headers=self._headers(),
        )
        provider = StubProvider(
            [
                self._nuwa_response(
                    "改。", [{"path": "npc_zz.personality", "value": "越界字段"}]
                ),
                self._nuwa_response(
                    "再改。",
                    [
                        {"path": "story", "value": "新设定"},
                        {"path": "npc_zz.personality", "value": "越界字段"},
                    ],
                ),
            ]
        )
        with self._provider_patch(provider):
            response = await self.client.post(
                f"/api/worlds/{world_id}/nuwa",
                json={"message": "乱改"},
                headers=self._headers(),
            )
        self.assertEqual(response.status_code, 502)
        self.assertEqual(len(provider.calls), 2)
        world = (await self._get_worlds()).json()["worlds"][0]
        self.assertEqual(world["story"], "原设定")

    async def test_nuwa_rejects_overlong_value_and_retries_then_502(self):
        world_id = (await self._get_worlds()).json()["active_world_id"]
        overlong = self._nuwa_response(
            "改长。", [{"path": "npc_a.personality", "value": "长" * 801}]
        )
        provider = StubProvider([overlong, overlong])
        with self._provider_patch(provider):
            response = await self.client.post(
                f"/api/worlds/{world_id}/nuwa",
                json={"message": "把性格写长一点"},
                headers=self._headers(),
            )
        self.assertEqual(response.status_code, 502)
        world = (await self._get_worlds()).json()["worlds"][0]
        self.assertEqual(world["companions"][0]["personality"], "")

    # --- roster ---------------------------------------------------------

    async def test_roster_prefers_active_world_companions(self):
        world_id = (await self._get_worlds()).json()["active_world_id"]
        for slot, name in (("npc_a", "甲"), ("npc_b", "乙"), ("npc_c", "丙")):
            response = await self.client.patch(
                f"/api/worlds/{world_id}/companions/{slot}",
                json={"name": name},
                headers=self._headers(),
            )
            self.assertEqual(response.status_code, 200, response.text)
        async with self.factory() as db:
            roster = await lesson_wrapup_service._roster(db, self.uid)
        self.assertEqual(roster, ["甲", "乙", "丙"])

    # --- groupchat ------------------------------------------------------

    async def test_groupchat_reads_wrapup_without_generating(self):
        response = await self.client.get(
            f"/api/lessons/chapters/{self.chapter}/groupchat", headers=self._headers()
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["chapter_id"], self.chapter)
        self.assertEqual(body["title"], "函数与变化")
        self.assertFalse(body["ready"])
        self.assertEqual(body["lines"], [])
        self.assertIsNone(body["generated_at"])

        async with self.factory.begin() as db:
            db.add(
                LessonWrapup(
                    user_id=self.uid,
                    material_id=self.material,
                    chapter_id=self.chapter,
                    diary_md="x" * 150,
                    group_lines=[
                        {"speaker": "甲", "text": "他这步又跳了，定义域都没写。"},
                        {"speaker": "乙", "text": "别急，下节课先拿这个问他。"},
                    ],
                    next_hook="下回从定义域接着问",
                )
            )
        response = await self.client.get(
            f"/api/lessons/chapters/{self.chapter}/groupchat", headers=self._headers()
        )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertTrue(body["ready"])
        self.assertEqual(len(body["lines"]), 2)
        self.assertEqual(body["lines"][0]["speaker"], "甲")
        self.assertEqual(body["lines"][0]["kind"], "speech")
        self.assertTrue(body["generated_at"])

    async def test_groupchat_other_user_and_missing_chapter_are_404(self):
        other = await self.client.get(
            f"/api/lessons/chapters/{self.chapter}/groupchat",
            headers=self._headers(self.other),
        )
        self.assertEqual(other.status_code, 404)
        missing = await self.client.get(
            "/api/lessons/chapters/999999/groupchat", headers=self._headers()
        )
        self.assertEqual(missing.status_code, 404)

    # --- companion avatar ------------------------------------------------

    async def test_companion_avatar_url_set_clear_and_invalid_rejected(self):
        world_id = (await self._get_worlds()).json()["active_world_id"]

        # 默认序列化带上空 avatar_url
        listing = (await self._get_worlds()).json()
        self.assertTrue(
            all(c["avatar_url"] == "" for c in listing["worlds"][0]["companions"])
        )

        ok = await self.client.patch(
            f"/api/worlds/{world_id}/companions/npc_a",
            json={"avatar_url": f"/api/uploads/images/{self.uid}/face-a1.png"},
            headers=self._headers(),
        )
        self.assertEqual(ok.status_code, 200, ok.text)
        self.assertEqual(
            ok.json()["avatar_url"], f"/api/uploads/images/{self.uid}/face-a1.png"
        )

        world = (await self._get_worlds()).json()["worlds"][0]
        companions = {c["slot"]: c for c in world["companions"]}
        self.assertEqual(companions["npc_a"]["avatar_url"], f"/api/uploads/images/{self.uid}/face-a1.png")

        cleared = await self.client.patch(
            f"/api/worlds/{world_id}/companions/npc_a",
            json={"avatar_url": "   "},
            headers=self._headers(),
        )
        self.assertEqual(cleared.status_code, 200)
        self.assertEqual(cleared.json()["avatar_url"], "")

        invalid_bodies = [
            f"/api/uploads/images/{self.other}/steal.png",   # 别人的目录
            "https://cdn.example.com/x.png",                  # 外链
            "data:image/png;base64,AAAA",                     # data URL
            f"/api/uploads/images/{self.uid}/../escape.png",  # 目录穿越
            f"/api/uploads/images/{self.uid}/bad/name.png",   # 文件名带 /
            "/api/uploads/images/" + str(self.uid) + "/" + "长" * 300 + ".png",  # 太长
        ]
        for body in invalid_bodies:
            response = await self.client.patch(
                f"/api/worlds/{world_id}/companions/npc_a",
                json={"avatar_url": body},
                headers=self._headers(),
            )
            self.assertEqual(response.status_code, 422, body)

        # 校验失败不落库
        world = (await self._get_worlds()).json()["worlds"][0]
        companions = {c["slot"]: c for c in world["companions"]}
        self.assertEqual(companions["npc_a"]["avatar_url"], "")

        # 500 字符边界内可通过
        prefix = f"/api/uploads/images/{self.uid}/"
        max_name_len = 500 - len(prefix)
        ok_long = prefix + "a" * max_name_len
        self.assertEqual(len(ok_long), 500)
        response = await self.client.patch(
            f"/api/worlds/{world_id}/companions/npc_a",
            json={"avatar_url": ok_long},
            headers=self._headers(),
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["avatar_url"], ok_long)

    async def test_nuwa_cannot_edit_companion_avatar(self):
        world_id = (await self._get_worlds()).json()["active_world_id"]
        provider = StubProvider(
            [
                self._nuwa_response(
                    "改头像。",
                    [{"path": "npc_a.avatar_url", "value": f"/api/uploads/images/{self.uid}/x.png"}],
                ),
                self._nuwa_response(
                    "再改。",
                    [{"path": "npc_a.avatar_url", "value": f"/api/uploads/images/{self.uid}/x.png"}],
                ),
            ]
        )
        with self._provider_patch(provider):
            response = await self.client.post(
                f"/api/worlds/{world_id}/nuwa",
                json={"message": "给同伴换个头像"},
                headers=self._headers(),
            )
        self.assertEqual(response.status_code, 502)
        world = (await self._get_worlds()).json()["worlds"][0]
        self.assertEqual(world["companions"][0]["avatar_url"], "")
