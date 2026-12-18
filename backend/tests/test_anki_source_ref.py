"""Anki 卡片来源证据链测试：highlight_id 验证、source_ref 回填、chapter_id 回填、_to_item 增量字段。"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.auth import create_access_token
from app.database import Base, get_db
from app.main import app
from app.models.anki import AnkiCard
from app.models.highlight import MaterialHighlight
from app.models.material import Chapter, Material
from app.models.user import User
from app.utils.utc import utc_now_db


class AnkiSourceRefTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(
            "sqlite+aiosqlite:///" + str(Path(self.temp.name) / "anki_source_ref.db")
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
            owner = User(username="anki-owner", email="anki-owner@test.local", hashed_password="hash")
            other = User(username="anki-other", email="anki-other@test.local", hashed_password="hash")
            db.add_all([owner, other])
            await db.flush()
            self.owner_id = int(owner.id)
            self.other_id = int(other.id)
            material = Material(
                user_id=owner.id, title="测试资料", file_type="md", content="测试内容用于高亮。"
            )
            db.add(material)
            await db.flush()
            self.material_id = int(material.id)
            chapter = Chapter(material_id=material.id, title="第一章", content="章节内容。")
            db.add(chapter)
            await db.flush()
            self.chapter_id = int(chapter.id)
            # 自己的高亮
            highlight = MaterialHighlight(
                user_id=owner.id,
                material_id=material.id,
                chapter_id=chapter.id,
                quote="测试内容",
                start_offset=0,
                end_offset=4,
                color="amber",
                locator='{"v":1,"k":"epub","s":3,"c":"epubcfi(/6/8!/4/2,/1:0,/1:12)"}',
                note="重点标记",
            )
            db.add(highlight)
            await db.flush()
            self.highlight_id = int(highlight.id)
            # 别人的高亮
            other_material = Material(
                user_id=other.id, title="别人的资料", file_type="md", content="别人的内容。"
            )
            db.add(other_material)
            await db.flush()
            other_highlight = MaterialHighlight(
                user_id=other.id,
                material_id=other_material.id,
                quote="别人的高亮",
                start_offset=0,
                end_offset=4,
                color="blue",
                locator=None,
                note=None,
            )
            db.add(other_highlight)
            await db.flush()
            self.other_highlight_id = int(other_highlight.id)

        self.auth = self.headers(self.owner_id)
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

    async def _count_cards(self, user_id: int) -> int:
        async with self.factory.begin() as db:
            return int(await db.scalar(
                select(func.count()).select_from(AnkiCard).where(AnkiCard.user_id == user_id)
            ) or 0)

    # 1. 正常创建（无 highlight）：成功，source_ref 为 null，旧字段不变
    async def test_create_card_without_highlight(self):
        resp = await self.client.post(
            "/api/anki/cards",
            headers=self.auth,
            json={"front": "问题", "back": "答案", "category": "测试", "tags": "tag1,tag2", "note": "备注"},
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()
        self.assertIn("id", data)
        self.assertEqual(data["front"], "问题")
        self.assertEqual(data["back"], "答案")
        self.assertEqual(data["source"], "manual")
        self.assertEqual(data["category"], "测试")
        self.assertEqual(data["tags"], "tag1,tag2")
        self.assertEqual(data["note"], "备注")
        self.assertIsNone(data.get("source_ref"))
        self.assertIsNone(data.get("chapter_id"))
        # 验证数据库
        async with self.factory.begin() as db:
            card = await db.get(AnkiCard, data["id"])
            self.assertIsNotNone(card)
            self.assertIsNone(card.source_ref)
            self.assertIsNone(card.chapter_id)

    # 2. 带自己的 highlight 创建：成功，source_ref 包含完整字段，chapter_id 回填正确
    async def test_create_card_with_own_highlight(self):
        resp = await self.client.post(
            "/api/anki/cards",
            headers=self.auth,
            json={
                "front": "高亮问题",
                "back": "高亮答案",
                "highlight_id": self.highlight_id,
            },
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()
        self.assertIn("id", data)
        self.assertEqual(data["front"], "高亮问题")
        self.assertEqual(data["back"], "高亮答案")
        self.assertEqual(data["source"], "manual")  # source 仍为 manual
        # source_ref 验证
        source_ref = data.get("source_ref")
        self.assertIsNotNone(source_ref)
        self.assertEqual(source_ref["type"], "highlight")
        self.assertEqual(source_ref["highlight_id"], self.highlight_id)
        self.assertEqual(source_ref["material_id"], self.material_id)
        self.assertEqual(source_ref["chapter_id"], self.chapter_id)
        self.assertEqual(source_ref["quote"], "测试内容")
        self.assertEqual(source_ref["start_offset"], 0)
        self.assertEqual(source_ref["end_offset"], 4)
        self.assertEqual(source_ref["locator"], '{"v":1,"k":"epub","s":3,"c":"epubcfi(/6/8!/4/2,/1:0,/1:12)"}')
        self.assertEqual(source_ref["note"], "重点标记")
        # chapter_id 回填
        self.assertEqual(data.get("chapter_id"), self.chapter_id)
        # 验证数据库
        async with self.factory.begin() as db:
            card = await db.get(AnkiCard, data["id"])
            self.assertIsNotNone(card)
            self.assertEqual(card.source_ref, source_ref)
            self.assertEqual(card.chapter_id, self.chapter_id)

    # 3. 用别人的 highlight：404，且数据库没有新增卡片
    async def test_create_card_with_other_user_highlight_returns_404(self):
        before_count = await self._count_cards(self.owner_id)
        resp = await self.client.post(
            "/api/anki/cards",
            headers=self.auth,
            json={"front": "问题", "back": "答案", "highlight_id": self.other_highlight_id},
        )
        self.assertEqual(resp.status_code, 404, resp.text)
        self.assertEqual(resp.json().get("detail"), "高亮不存在或无权访问")
        after_count = await self._count_cards(self.owner_id)
        self.assertEqual(after_count, before_count)  # 没有新增卡片

    # 4. 不存在的 highlight：404，无新增
    async def test_create_card_with_nonexistent_highlight_returns_404(self):
        before_count = await self._count_cards(self.owner_id)
        resp = await self.client.post(
            "/api/anki/cards",
            headers=self.auth,
            json={"front": "问题", "back": "答案", "highlight_id": 999999},
        )
        self.assertEqual(resp.status_code, 404, resp.text)
        self.assertEqual(resp.json().get("detail"), "高亮不存在或无权访问")
        after_count = await self._count_cards(self.owner_id)
        self.assertEqual(after_count, before_count)

    # 5. locator 为 JSON 字符串和 null 两种情况均可序列化且不报错
    async def test_locator_json_and_null_serialization(self):
        # 先创建一个 locator 为 null 的高亮
        async with self.factory.begin() as db:
            highlight_null = MaterialHighlight(
                user_id=self.owner_id,
                material_id=self.material_id,
                chapter_id=self.chapter_id,
                quote="无定位高亮",
                start_offset=10,
                end_offset=15,
                color="green",
                locator=None,
                note=None,
            )
            db.add(highlight_null)
            await db.flush()
            highlight_null_id = int(highlight_null.id)

        # 测试 null locator
        resp = await self.client.post(
            "/api/anki/cards",
            headers=self.auth,
            json={"front": "问题", "back": "答案", "highlight_id": highlight_null_id},
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()
        source_ref = data.get("source_ref")
        self.assertIsNotNone(source_ref)
        self.assertIsNone(source_ref["locator"])

        # 测试 JSON 字符串 locator（已在 test_create_card_with_own_highlight 中验证）
        # 这里再创建一个非标准 JSON 字符串（纯文本）确保存储为字符串
        async with self.factory.begin() as db:
            highlight_text = MaterialHighlight(
                user_id=self.owner_id,
                material_id=self.material_id,
                chapter_id=self.chapter_id,
                quote="文本定位",
                start_offset=20,
                end_offset=24,
                color="red",
                locator="plain-text-locator",
                note=None,
            )
            db.add(highlight_text)
            await db.flush()
            highlight_text_id = int(highlight_text.id)

        resp2 = await self.client.post(
            "/api/anki/cards",
            headers=self.auth,
            json={"front": "问题2", "back": "答案2", "highlight_id": highlight_text_id},
        )
        self.assertEqual(resp2.status_code, 200, resp2.text)
        data2 = resp2.json()
        source_ref2 = data2.get("source_ref")
        self.assertIsNotNone(source_ref2)
        self.assertEqual(source_ref2["locator"], "plain-text-locator")  # 保持原字符串

    # 6. 迁移链：确认 alembic heads 仍是单头（单元测试内不直接执行迁移，仅验证模型字段存在）
    async def test_model_has_source_ref_column(self):
        """验证 AnkiCard 模型包含 source_ref 字段"""
        from sqlalchemy import inspect
        async with self.factory.begin() as db:
            # 创建一张卡片，验证字段可写入
            card = AnkiCard(
                user_id=self.owner_id,
                front="测试",
                back="测试",
                source="manual",
                source_ref={"test": "data"},
            )
            db.add(card)
            await db.flush()
            self.assertIsNotNone(card.id)
            # 验证读取
            card2 = await db.get(AnkiCard, card.id)
            self.assertEqual(card2.source_ref, {"test": "data"})


if __name__ == "__main__":
    unittest.main()
