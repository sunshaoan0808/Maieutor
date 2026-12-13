"""CB2-P2-1: read back already-persisted deepread notes instead of rerunning the model."""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.auth import create_access_token
from app.database import Base, get_db
from app.main import app
from app.models.material import Material
from app.models.note import Note
from app.models.user import User


def _tags(mode: str, *, calls: int = 0, failed: int = 0) -> str:
    return json.dumps(
        ["deepread", mode, "sections:2", f"calls:{calls}", f"failed:{failed}"],
        ensure_ascii=False,
    )


class DeepreadCacheTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(
            "sqlite+aiosqlite:///" + str(Path(self.temp.name) / "deepread-cache.db")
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
            owner = User(username="deepread-owner", email="deepread-owner@test.dev", hashed_password="hash")
            other = User(username="deepread-other", email="deepread-other@test.dev", hashed_password="hash")
            db.add_all([owner, other])
            await db.flush()
            self.user, self.other = owner.id, other.id

            self.material = Material(
                user_id=self.user,
                title="Cache textbook",
                content="Title\nBody",
                file_type="md",
                updated_at=datetime(2026, 12, 1, 12, 0),
            )
            self.empty_material = Material(
                user_id=self.user,
                title="Empty textbook",
                content="Title\nBody",
                file_type="md",
                updated_at=datetime(2026, 12, 1, 12, 0),
            )
            self.stale_material = Material(
                user_id=self.user,
                title="Stale textbook",
                content="Title\nBody",
                file_type="md",
                updated_at=datetime(2026, 12, 20, 12, 0),
            )
            self.foreign_material = Material(
                user_id=self.other,
                title="Foreign textbook",
                content="Title\nBody",
                file_type="md",
                updated_at=datetime(2026, 12, 1, 12, 0),
            )
            db.add_all([self.material, self.empty_material, self.stale_material, self.foreign_material])
            await db.flush()

            concat = Note(
                user_id=self.user,
                material_id=self.material.id,
                title="《Cache textbook》精读笔记（concat）",
                content="# 连读成品\n\nCONCAT-BODY",
                note_type="summary",
                tags=_tags("concat", calls=5, failed=1),
                created_at=datetime(2026, 12, 10, 10, 0),
                updated_at=datetime(2026, 12, 10, 10, 0),
            )
            concat2 = Note(
                user_id=self.user,
                material_id=self.material.id,
                title="《Cache textbook》精读笔记（concat2）",
                content="# 连读成品\n\nCONCAT2-BODY",
                note_type="summary",
                tags=_tags("concat2", calls=2, failed=0),
                created_at=datetime(2026, 12, 11, 10, 0),
                updated_at=datetime(2026, 12, 11, 10, 0),
            )
            stale = Note(
                user_id=self.user,
                material_id=self.stale_material.id,
                title="《Stale textbook》精读笔记（summary）",
                content="# 过时成品",
                note_type="summary",
                tags=_tags("summary", calls=3),
                created_at=datetime(2026, 12, 10, 10, 0),
                updated_at=datetime(2026, 12, 10, 10, 0),
            )
            foreign = Note(
                user_id=self.other,
                material_id=self.foreign_material.id,
                title="《Foreign textbook》精读笔记（concat）",
                content="# 别人的成品",
                note_type="summary",
                tags=_tags("concat", calls=1),
                created_at=datetime(2026, 12, 12, 10, 0),
                updated_at=datetime(2026, 12, 12, 10, 0),
            )
            db.add_all([concat, concat2, stale, foreign])
            await db.flush()
            self.concat_note = concat.id
            self.concat2_note = concat2.id
            self.stale_note = stale.id
            self.foreign_note = foreign.id

        self.auth = self._headers(self.user)
        self.other_auth = self._headers(self.other)

    def _headers(self, uid: int) -> dict[str, str]:
        return {"Authorization": "Bearer " + create_access_token({"sub": str(uid), "token_version": 0})}

    async def asyncTearDown(self):
        await self.client.aclose()
        app.dependency_overrides.pop(get_db, None)
        await self.engine.dispose()
        self.temp.cleanup()

    async def _get(self, material_id: int, mode: str | None = None, headers: dict | None = None):
        params = {"mode": mode} if mode else None
        return await self.client.get(
            f"/api/deepread/{material_id}", params=params, headers=headers or self.auth
        )

    async def test_hit_returns_content_mode_and_calls_without_running_pipeline(self):
        with patch("app.routers.deepread.run_deepread", new=AsyncMock()) as run_pipeline:
            response = await self._get(self.material.id, mode="concat")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["content-type"].split(";")[0], "application/json")
        body = response.json()
        self.assertEqual(body["note_id"], self.concat_note)
        self.assertIn("CONCAT-BODY", body["content"])
        self.assertEqual(body["mode"], "concat")
        self.assertEqual(body["calls"], 5)
        self.assertEqual(body["failed"], 1)
        self.assertFalse(body["stale"])
        self.assertTrue(body["created_at"].endswith("Z"))
        run_pipeline.assert_not_awaited()

    async def test_missing_product_returns_empty_200(self):
        response = await self._get(self.empty_material.id)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(
            response.json(),
            {
                "note_id": None,
                "title": None,
                "content": None,
                "mode": None,
                "created_at": None,
                "calls": None,
                "failed": None,
                "stale": False,
            },
        )

    async def test_other_users_note_is_invisible(self):
        hidden = await self._get(self.foreign_material.id)
        self.assertEqual(hidden.status_code, 200, hidden.text)
        self.assertIsNone(hidden.json()["note_id"])

        visible = await self._get(self.foreign_material.id, headers=self.other_auth)
        self.assertEqual(visible.status_code, 200, visible.text)
        self.assertEqual(visible.json()["note_id"], self.foreign_note)

    async def test_mode_filter_is_exact_not_substring(self):
        concat = await self._get(self.material.id, mode="concat")
        self.assertEqual(concat.json()["note_id"], self.concat_note)
        self.assertNotIn("CONCAT2-BODY", concat.json()["content"])

        concat2 = await self._get(self.material.id, mode="concat2")
        self.assertEqual(concat2.json()["note_id"], self.concat2_note)

    async def test_stale_when_material_changed_after_note(self):
        response = await self._get(self.stale_material.id, mode="summary")
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["note_id"], self.stale_note)
        self.assertTrue(body["stale"])
