"""解析质检报告接口：正常返回、空报告、坏 JSON、归属与登录边界。"""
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
from app.models.material import Material
from app.models.user import User
from app.routers import materials


class MaterialExtractionReportTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(
            "sqlite+aiosqlite:///" + str(Path(self.temp.name) / "extraction_report.db")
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

        report = {
            "verdict": "repair_with_map",
            "actions": ["坏字率 0.50%，映射表可命中 3 处：自动修复后重建投影"],
            "text": {"chars": 249911, "han_chars": 300, "rare_ratio": 0.005, "map_hits": 3},
            "pages": {"pages": 150, "sparse_pages": 150, "image_only_pages": 2},
            "fonts": {
                "fonts": [
                    {"base_font": "/LMFNIM+TimesNewRomanPSMT", "has_to_unicode": False},
                    {"base_font": "/Arial", "has_to_unicode": True},
                ]
            },
        }

        async with self.factory.begin() as db:
            owner = User(username="report-owner", email="report-owner@test.local", hashed_password="hash")
            other = User(username="report-other", email="report-other@test.local", hashed_password="hash")
            db.add_all([owner, other])
            await db.flush()
            self.owner_id = int(owner.id)
            self.other_id = int(other.id)

            self.report_material = Material(
                user_id=owner.id,
                title="带体检报告的资料",
                file_type="pdf",
                page_count=150,
                content_status="extracted",
                extraction_report=json.dumps(report, ensure_ascii=False),
            )
            self.empty_material = Material(
                user_id=owner.id,
                title="没有体检报告的资料",
                file_type="txt",
                content_status="extracted",
                extraction_report=None,
            )
            self.bad_material = Material(
                user_id=owner.id,
                title="坏 JSON 报告",
                file_type="pdf",
                extraction_report="{not valid json",
            )
            self.other_material = Material(
                user_id=other.id,
                title="别人的资料",
                file_type="pdf",
                extraction_report=json.dumps(report, ensure_ascii=False),
            )
            db.add_all([
                self.report_material,
                self.empty_material,
                self.bad_material,
                self.other_material,
            ])
            await db.flush()
            self.report_id = int(self.report_material.id)
            self.empty_id = int(self.empty_material.id)
            self.bad_id = int(self.bad_material.id)
            self.other_material_id = int(self.other_material.id)

        self.auth = self.headers(self.owner_id)

    def headers(self, user_id: int) -> dict:
        return {
            "Authorization": "Bearer "
            + create_access_token({"sub": str(user_id), "token_version": 0})
        }

    async def asyncTearDown(self):
        await self.client.aclose()
        await self.engine.dispose()
        self.temp.cleanup()

    def url(self, material_id: int) -> str:
        return f"/api/materials/{material_id}/extraction-report"

    async def test_returns_report_and_display_metadata(self):
        response = await self.client.get(self.url(self.report_id), headers=self.auth)
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertTrue(body["available"])
        self.assertEqual(body["report"]["verdict"], "repair_with_map")
        self.assertEqual(body["report"]["text"]["chars"], 249911)
        self.assertEqual(body["title"], "带体检报告的资料")
        self.assertEqual(body["page_count"], 150)
        self.assertEqual(body["content_status"], "extracted")

    async def test_missing_report_returns_unavailable_without_error(self):
        response = await self.client.get(self.url(self.empty_id), headers=self.auth)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["available"], False)
        self.assertIsNone(response.json()["report"])

    async def test_broken_json_degrades_to_unavailable(self):
        response = await self.client.get(self.url(self.bad_id), headers=self.auth)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["available"], False)
        self.assertIsNone(response.json()["report"])

    async def test_other_users_material_is_hidden(self):
        response = await self.client.get(self.url(self.other_material_id), headers=self.auth)
        self.assertEqual(response.status_code, 404, response.text)

    async def test_missing_credentials_return_401(self):
        response = await self.client.get(self.url(self.report_id))
        self.assertEqual(response.status_code, 401, response.text)
