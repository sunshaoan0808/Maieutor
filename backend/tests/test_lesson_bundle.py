"""Lesson page bundle aggregate endpoint tests."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import httpx
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.auth import create_access_token
from app.database import Base, get_db
from app.main import app
from app.models.goal import Goal
from app.models.highlight import MaterialHighlight
from app.models.lesson_wrapup import LessonWrapup
from app.models.material import Chapter, Material
from app.models.reading_state import MaterialAnnotation, MaterialBookmark
from app.models.user import User


class LessonBundleApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(
            "sqlite+aiosqlite:///" + str(Path(self.temp.name) / "lesson_bundle.db")
        )
        async with self.engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)
        factory = self.factory

        async def get_db_override():
            async with factory() as db:
                try:
                    yield db
                    await db.commit()
                except Exception:
                    await db.rollback()
                    raise

        app.dependency_overrides[get_db] = get_db_override
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        )
        async with self.factory.begin() as db:
            owner = User(
                username="bundle-owner",
                email="bundle-owner@test.local",
                hashed_password="hash",
            )
            other = User(
                username="bundle-other",
                email="bundle-other@test.local",
                hashed_password="hash",
            )
            db.add_all([owner, other])
            await db.flush()
            self.user_id = int(owner.id)
            self.other_id = int(other.id)
        self.auth = self.headers(self.user_id)
        self.other_auth = self.headers(self.other_id)

    def headers(self, user_id: int) -> dict:
        return {
            "Authorization": "Bearer "
            + create_access_token({"sub": str(user_id), "token_version": 0})
        }

    async def asyncTearDown(self):
        await self.client.aclose()
        app.dependency_overrides.pop(get_db, None)
        await self.engine.dispose()
        self.temp.cleanup()

    async def create_material(
        self,
        user_id: int,
        title: str,
        chapters: list[tuple[str, int, str]],
    ) -> tuple[int, list[int]]:
        async with self.factory.begin() as db:
            material = Material(user_id=user_id, title=title, content="", file_type="md")
            db.add(material)
            await db.flush()
            chapter_ids: list[int] = []
            for chapter_title, order_index, content in chapters:
                chapter = Chapter(
                    material_id=material.id,
                    title=chapter_title,
                    order_index=order_index,
                    content=content,
                )
                db.add(chapter)
                await db.flush()
                chapter_ids.append(int(chapter.id))
            return int(material.id), chapter_ids

    async def create_goal(self, material_id: int, current_chapter_id: int | None) -> int:
        async with self.factory.begin() as db:
            goal = Goal(
                user_id=self.user_id,
                material_id=material_id,
                title="SMT 工艺课",
                status="active",
                plan_current_chapter_id=current_chapter_id,
            )
            db.add(goal)
            await db.flush()
            return int(goal.id)

    async def seed_marks(
        self,
        *,
        user_id: int,
        material_id: int,
        chapter_id: int | None,
        quote_prefix: str,
        offset: int,
        chapter_title: str | None = None,
    ) -> None:
        async with self.factory.begin() as db:
            db.add_all(
                [
                    MaterialHighlight(
                        user_id=user_id,
                        material_id=material_id,
                        chapter_id=chapter_id,
                        quote=f"{quote_prefix}高亮原文",
                        start_offset=offset,
                        end_offset=offset + 4,
                        color="amber",
                        note=f"{quote_prefix}备注",
                    ),
                    MaterialAnnotation(
                        user_id=user_id,
                        material_id=material_id,
                        quote=f"{quote_prefix}批注原文",
                        start_offset=offset,
                        end_offset=offset + 4,
                        body=f"{quote_prefix}批注正文",
                        color="amber",
                        chapter_title=chapter_title,
                    ),
                    MaterialBookmark(
                        user_id=user_id,
                        material_id=material_id,
                        offset=offset,
                        percent=float(offset),
                        label=f"{quote_prefix}书签",
                        chapter_title=chapter_title,
                        quote=f"{quote_prefix}书签原文",
                    ),
                ]
            )

    async def test_bundle_matches_single_lesson_and_returns_empty_wrapup(self):
        material_id, chapters = await self.create_material(
            self.user_id,
            "SMT 核心工艺解析",
            [
                ("第 1 章 总论", 0, "第 1 章内容"),
                ("第 2 章 印刷", 1, "[第 1 页]\n印刷内容\n[第 2 页]\n更多内容"),
            ],
        )
        await self.create_goal(material_id, chapters[0])
        await self.seed_marks(
            user_id=self.user_id,
            material_id=material_id,
            chapter_id=chapters[0],
            quote_prefix="第一章",
            offset=0,
            chapter_title="第 1 章 总论",
        )
        await self.seed_marks(
            user_id=self.user_id,
            material_id=material_id,
            chapter_id=chapters[1],
            quote_prefix="第二章",
            offset=20,
            chapter_title="第 2 章 印刷",
        )
        await self.seed_marks(
            user_id=self.other_id,
            material_id=material_id,
            chapter_id=chapters[0],
            quote_prefix="别人的",
            offset=100,
            chapter_title="第 1 章 总论",
        )

        response = await self.client.get(
            f"/api/lessons/chapters/{chapters[0]}/bundle", headers=self.auth
        )
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual(
            set(payload),
            {"lesson", "wrapup", "highlights", "annotations", "bookmarks"},
        )

        single = await self.client.get(
            f"/api/lessons/chapters/{chapters[0]}", headers=self.auth
        )
        self.assertEqual(single.status_code, 200, single.text)
        self.assertEqual(payload["lesson"], single.json())
        self.assertIsNone(payload["wrapup"])

        for name in ("highlights", "annotations", "bookmarks"):
            listing = await self.client.get(
                f"/api/materials/{material_id}/{name}", headers=self.auth
            )
            self.assertEqual(listing.status_code, 200, listing.text)
            self.assertEqual(payload[name], listing.json())
            self.assertEqual(len(payload[name]["items"]), 2)
            self.assertTrue(
                all(
                    item.get("chapter_title") != "第 1 章 总论"
                    or "别人的" not in str(item.get("quote", ""))
                    for item in payload[name]["items"]
                )
            )
        self.assertEqual(
            {item["chapter_id"] for item in payload["highlights"]["items"]},
            set(chapters),
        )
        self.assertNotIn(
            "别人的高亮原文",
            {item["quote"] for item in payload["highlights"]["items"]},
        )

    async def test_bundle_returns_full_wrapup_when_present(self):
        material_id, chapters = await self.create_material(
            self.user_id,
            "代数",
            [("函数与变化", 0, "g(x) = x + 1，定义域是实数集。")],
        )
        async with self.factory.begin() as db:
            db.add(
                LessonWrapup(
                    user_id=self.user_id,
                    material_id=material_id,
                    chapter_id=chapters[0],
                    diary_md="我原来以为照着公式套就行。",
                    group_lines=[
                        {"speaker": "温和前辈", "text": "定义域根本没提。"},
                        {"speaker": "毒舌教练", "text": "下节课再问他一回。"},
                    ],
                    next_hook="下回从定义域接着问",
                    model="test-model",
                    degraded=False,
                )
            )

        response = await self.client.get(
            f"/api/lessons/chapters/{chapters[0]}/bundle", headers=self.auth
        )
        self.assertEqual(response.status_code, 200, response.text)
        wrapup = response.json()["wrapup"]
        self.assertIsNotNone(wrapup)

        single_wrapup = await self.client.get(
            f"/api/lessons/chapters/{chapters[0]}/wrapup", headers=self.auth
        )
        self.assertEqual(single_wrapup.status_code, 200, single_wrapup.text)
        self.assertEqual(wrapup, single_wrapup.json())
        self.assertEqual(wrapup["diary_md"], "我原来以为照着公式套就行。")
        self.assertEqual(len(wrapup["group_lines"]), 2)
        self.assertEqual(wrapup["next_hook"], "下回从定义域接着问")

    async def test_bundle_hides_foreign_and_missing_chapters(self):
        _material_id, other_chapters = await self.create_material(
            self.other_id,
            "别人的资料",
            [("别人的章节", 0, "别人的内容")],
        )
        foreign = await self.client.get(
            f"/api/lessons/chapters/{other_chapters[0]}/bundle", headers=self.auth
        )
        self.assertEqual(foreign.status_code, 404, foreign.text)

        missing = await self.client.get(
            "/api/lessons/chapters/999999/bundle", headers=self.auth
        )
        self.assertEqual(missing.status_code, 404, missing.text)

    async def test_bundle_returns_all_marks_for_material_across_chapters(self):
        material_id, chapters = await self.create_material(
            self.user_id,
            "多章资料",
            [
                ("第 1 章", 0, "第一章内容"),
                ("第 2 章", 1, "第二章内容"),
            ],
        )
        other_material_id, other_chapters = await self.create_material(
            self.user_id,
            "另一份资料",
            [("另一章", 0, "另一份内容")],
        )
        await self.seed_marks(
            user_id=self.user_id,
            material_id=material_id,
            chapter_id=chapters[0],
            quote_prefix="甲章",
            offset=0,
            chapter_title="第 1 章",
        )
        await self.seed_marks(
            user_id=self.user_id,
            material_id=material_id,
            chapter_id=chapters[1],
            quote_prefix="乙章",
            offset=30,
            chapter_title="第 2 章",
        )
        await self.seed_marks(
            user_id=self.user_id,
            material_id=other_material_id,
            chapter_id=other_chapters[0],
            quote_prefix="另一份",
            offset=60,
            chapter_title="另一章",
        )

        response = await self.client.get(
            f"/api/lessons/chapters/{chapters[0]}/bundle", headers=self.auth
        )
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()

        self.assertEqual(
            {item["chapter_id"] for item in payload["highlights"]["items"]},
            set(chapters),
        )
        self.assertEqual(
            {item["quote"] for item in payload["highlights"]["items"]},
            {"甲章高亮原文", "乙章高亮原文"},
        )
        self.assertEqual(
            {item["chapter_title"] for item in payload["annotations"]["items"]},
            {"第 1 章", "第 2 章"},
        )
        self.assertEqual(
            {item["quote"] for item in payload["annotations"]["items"]},
            {"甲章批注原文", "乙章批注原文"},
        )
        self.assertEqual(
            {item["chapter_title"] for item in payload["bookmarks"]["items"]},
            {"第 1 章", "第 2 章"},
        )
        self.assertEqual(
            {item["label"] for item in payload["bookmarks"]["items"]},
            {"甲章书签", "乙章书签"},
        )


if __name__ == "__main__":
    unittest.main()
