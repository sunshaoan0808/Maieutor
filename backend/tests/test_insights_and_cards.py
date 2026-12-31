"""问答洞见落库 / PDF 页级裁边 / 金句卡：服务与 API 行为。"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import httpx
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.auth import create_access_token
from app.database import Base, get_db
from app.models.insight import MaterialInsight  # noqa: F401
from app.models.material import Material
from app.models.user import User
from app.routers import materials
from app.services import insight_service, quote_card
from app.utils import pdf_crop


class PdfCropUnitTests(unittest.TestCase):
    def test_full_page_box_is_ignored(self):
        # 页框/底纹铺满整页时不能当成正文，否则等于不裁。
        assert pdf_crop.crop_box_from_boxes(600, 800, [[0, 0, 600, 800]]) is None

    def test_text_boxes_crop_whitespace(self):
        box = pdf_crop.crop_box_from_boxes(
            600, 800, [[60, 80, 540, 720], [60, 90, 300, 400]]
        )
        assert box is not None
        x, y, w, h = box
        assert 0.08 < x < 0.11
        assert 0.08 < y < 0.12
        assert 0.78 < w < 0.84
        assert 0.78 < h < 0.84

    def test_no_text_boxes_means_no_crop(self):
        assert pdf_crop.crop_box_from_boxes(600, 800, []) is None

    def test_tiny_saving_is_not_worth_it(self):
        # 只省 1% 时宁可不裁，避免正文被推来推去。
        assert pdf_crop.crop_box_from_boxes(600, 800, [[6, 8, 594, 792]]) is None

    def test_serialize_parse_roundtrip(self):
        crops = {"1": [0.1, 0.1, 0.8, 0.8]}
        raw = pdf_crop.serialize_crops(crops)
        assert pdf_crop.parse_crops(raw) == crops

    def test_parse_tolerates_garbage(self):
        assert pdf_crop.parse_crops("not json") == {}
        assert pdf_crop.parse_crops(None) == {}
        assert pdf_crop.parse_crops(json.dumps({"1": ["a"]})) == {}


class InsightServiceUnitTests(unittest.TestCase):
    def test_cited_pages_are_extracted_and_deduped(self):
        pages = insight_service.extract_cited_pages("结论见 [[P.12]] 与 [[P.12]]，还有 [[P.7]]")
        assert pages == [12, 7]  # 按出现顺序去重，不排序

    def test_short_answer_is_not_insight_worthy(self):
        assert insight_service.is_insight_worthy("嗯") is False
        long_answer = "这一章讲的是表面组装的三道关键工序：锡膏印刷、贴片、再流焊，各自的失效模式与工艺窗口都不同，需要分别控制。"
        assert insight_service.is_insight_worthy(long_answer) is True

    def test_digest_is_stable_and_content_bound(self):
        a = insight_service.insight_digest(3, "问", "答")
        b = insight_service.insight_digest(3, "问", "答")
        c = insight_service.insight_digest(3, "问", "另一个答案")
        assert a == b
        assert a != c


class InsightApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(
            "sqlite+aiosqlite:///" + str(Path(self.temp.name) / "insights.db")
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

        app = FastAPI()
        app.include_router(materials.router, prefix="/api/materials")
        app.dependency_overrides[get_db] = get_db_override
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        )

        async with self.factory.begin() as db:
            owner = User(username="ins-owner", email="ins-owner@test.local", hashed_password="hash")
            other = User(username="ins-other", email="ins-other@test.local", hashed_password="hash")
            db.add_all([owner, other])
            await db.flush()
            self.owner_id, self.other_id = int(owner.id), int(other.id)
            material = Material(user_id=self.owner_id, title="SMT 基础", file_type="pdf")
            other_material = Material(user_id=self.other_id, title="别人的书", file_type="pdf")
            db.add_all([material, other_material])
            await db.flush()
            self.material_id = int(material.id)
            self.other_material_id = int(other_material.id)

        self.owner_headers = {
            "Authorization": f"Bearer {create_access_token({'sub': str(self.owner_id)})}"
        }
        self.other_headers = {
            "Authorization": f"Bearer {create_access_token({'sub': str(self.other_id)})}"
        }

    async def asyncTearDown(self):
        await self.client.aclose()
        await self.engine.dispose()
        self.temp.cleanup()

    async def test_capture_list_and_delete(self):
        payload = {
            "answer": "再流焊的关键是温区曲线，见 [[P.12]]。",
            "question": "再流焊的关键是什么？",
        }
        created = await self.client.post(
            f"/api/materials/{self.material_id}/insights",
            json=payload,
            headers=self.owner_headers,
        )
        assert created.status_code == 201, created.text
        body = created.json()
        assert body["answer"].startswith("再流焊")
        assert body["pages"] == [12]

        # 同一段内容重复提交不产生第二条（幂等）。
        again = await self.client.post(
            f"/api/materials/{self.material_id}/insights",
            json=payload,
            headers=self.owner_headers,
        )
        assert again.status_code == 201
        assert again.json()["id"] == body["id"]

        listed = await self.client.get(
            f"/api/materials/{self.material_id}/insights", headers=self.owner_headers
        )
        assert listed.status_code == 200
        assert listed.json()["total"] == 1

        deleted = await self.client.delete(
            f"/api/materials/insights/{body['id']}", headers=self.owner_headers
        )
        assert deleted.status_code == 204
        after = await self.client.get(
            f"/api/materials/{self.material_id}/insights", headers=self.owner_headers
        )
        assert after.json()["total"] == 0

    async def test_other_user_sees_nothing(self):
        created = await self.client.post(
            f"/api/materials/{self.material_id}/insights",
            json={"answer": "只有主人能看见的一条洞见。"},
            headers=self.owner_headers,
        )
        assert created.status_code == 201
        insight_id = created.json()["id"]

        foreign_list = await self.client.get(
            f"/api/materials/{self.material_id}/insights", headers=self.other_headers
        )
        assert foreign_list.status_code == 404

        foreign_delete = await self.client.delete(
            f"/api/materials/insights/{insight_id}", headers=self.other_headers
        )
        assert foreign_delete.status_code == 404

    async def test_empty_answer_is_rejected(self):
        resp = await self.client.post(
            f"/api/materials/{self.material_id}/insights",
            json={"answer": ""},
            headers=self.owner_headers,
        )
        assert resp.status_code == 422

    async def test_page_crops_for_non_pdf_returns_empty(self):
        resp = await self.client.get(
            f"/api/materials/{self.material_id}/page-crops", headers=self.owner_headers
        )
        assert resp.status_code == 200
        assert resp.json()["pages"] == {}

    async def test_quote_card_returns_png(self):
        if not quote_card.font_supports_cjk():
            self.skipTest("容器内无中文字体，跳过金句卡渲染")

        highlight = await self.client.post(
            f"/api/materials/{self.material_id}/highlights",
            json={"quote": "工艺窗口决定良率。", "start_offset": 0, "end_offset": 8},
            headers=self.owner_headers,
        )
        assert highlight.status_code == 201, highlight.text
        card = await self.client.get(
            f"/api/materials/highlights/{highlight.json()['id']}/card.png",
            headers=self.owner_headers,
        )
        assert card.status_code == 200, card.text
        assert card.headers["content-type"] == "image/png"
        assert card.content[:8] == b"\x89PNG\r\n\x1a\n"

    async def test_quote_card_for_foreign_highlight_is_404(self):
        highlight = await self.client.post(
            f"/api/materials/{self.material_id}/highlights",
            json={"quote": "别人看不到这张卡。", "start_offset": 20, "end_offset": 30},
            headers=self.owner_headers,
        )
        assert highlight.status_code == 201
        card = await self.client.get(
            f"/api/materials/highlights/{highlight.json()['id']}/card.png",
            headers=self.other_headers,
        )
        assert card.status_code == 404
