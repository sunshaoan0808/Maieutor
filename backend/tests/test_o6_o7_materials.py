"""O6 listing avoids full source bodies; O7 authenticates before file probes."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from sqlalchemy import event
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.auth import create_access_token
from app.database import Base, get_db
from app.main import app
from app.models.material import Material
from app.models.user import User


class MaterialListAndUploadBoundaryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(f'sqlite+aiosqlite:///{Path(self.temp.name)/"o6.db"}')
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)
        factory = self.factory

        async def override():
            async with factory() as db:
                try:
                    yield db
                    await db.commit()
                except Exception:
                    await db.rollback()
                    raise

        app.dependency_overrides[get_db] = override
        self.db_patch = patch("app.database.async_session_maker", factory)
        self.db_patch.start()
        self.sql = []

        @event.listens_for(self.engine.sync_engine, "before_cursor_execute")
        def track(conn, cursor, statement, parameters, context, executemany):
            self.sql.append(statement)

        async with self.factory.begin() as db:
            user = User(username="ListOwner", email="listowner@example.com", hashed_password="hash")
            other = User(username="OtherOwner", email="otherowner@example.com", hashed_password="hash")
            db.add_all([user, other])
            await db.flush()
            self.uid = user.id
            db.add_all([
                Material(user_id=user.id, title="Very long source", content="hello" * 1000000),
                Material(user_id=other.id, title="Private source", content="other secret"),
            ])
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")

    async def asyncTearDown(self):
        self.db_patch.stop()
        app.dependency_overrides.pop(get_db, None)
        await self.client.aclose()
        await self.engine.dispose()
        self.temp.cleanup()

    def headers(self):
        return {"Authorization": "Bearer " + create_access_token({
            "sub": str(self.uid), "token_version": 0,
        })}

    async def test_list_reads_only_metadata_not_material_text(self):
        self.sql.clear()
        response = await self.client.get("/api/materials/", headers=self.headers())
        self.assertEqual(response.status_code, 200, response.text[:300])
        self.assertEqual(len(response.json()), 1)
        self.assertEqual(response.json()[0]["title"], "Very long source")
        self.assertIsNone(response.json()[0]["content"])
        material_selects = [stmt for stmt in self.sql if
                            "FROM materials" in stmt and "ORDER BY materials.created_at" in stmt]
        self.assertTrue(material_selects, "Expected material list SQL statement")
        self.assertTrue(all("materials.content," not in stmt and "materials.content \n" not in stmt
                            for stmt in material_selects), material_selects)

    async def test_expired_or_invalid_tokens_return_401_before_file_checks(self):
        for name in ("unavailable-file.png", "images/21/already-in-tree.png", "source.pdf"):
            response = await self.client.get("/api/uploads/" + name,
                                             headers={"Authorization": "Bearer not-a-jwt"})
            self.assertEqual(response.status_code, 401, (name, response.text))
        no_token = await self.client.get("/api/uploads/any-file")
        self.assertEqual(no_token.status_code, 401)
