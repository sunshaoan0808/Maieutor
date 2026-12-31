"""P4 material-domain MCP tools over the real bridge and an isolated SQLite DB."""
import contextlib
import json
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401 - register all mapped tables
from app.database import Base
from app.mcp.server import mcp_lifespan, mount_mcp
from app.models.material import Material
from app.models.reading_session import ReadingSession
from app.models.reading_state import MaterialAnnotation, MaterialReadingProgress
from app.models.user import User
from app.services.personal_access_token_service import create_personal_token
from app.services.retrieval_router import RetrievalDiagnostics, RetrievalHit, RetrievalResponse
from app.utils.utc import utc_now_db

HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


class _Config(SimpleNamespace):
    def validate_mcp_settings(self):
        return self


def make_config(**overrides):
    values = dict(
        MCP_ENABLED=True,
        MCP_DEV_NO_AUTH=True,
        MCP_DEV_USER_ID=1,
        MCP_MAX_REQUEST_BYTES=524288,
        MCP_ALLOWED_HOSTS=["localhost", "localhost:*", "127.0.0.1", "127.0.0.1:*"],
        MCP_ALLOWED_ORIGINS=["http://localhost:*", "http://127.0.0.1:*"],
    )
    values.update(overrides)
    return _Config(**values)


class _FakeRouter:
    def __init__(self, db):
        self.db = db

    async def search_with_diagnostics(self, query, *, user_id, source_types, top_k):
        assert user_id == 1
        assert list(source_types) == ["material"]
        assert top_k == 5
        hits = []
        if query == "bond":
            hits.append(RetrievalHit(
                source_type="material", source_id=1, title="Fixed Income",
                excerpt="B" * 3000, score=0.9,
                metadata={"material_id": 1, "chunk_index": 2, "source": "material:1#chunk:2",
                          "page_from": 4, "page_to": 5},
            ))
        return RetrievalResponse(hits=hits, diagnostics=RetrievalDiagnostics(
            ("material",), ("material",), {}, {"material": len(hits)}, "rrf",
        ))


class MaterialDomainTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(
            f"sqlite+aiosqlite:///{Path(self.tmp.name) / 'materials.sqlite3'}", future=True,
        )
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        now = utc_now_db()
        async with self.sessions.begin() as db:
            db.add_all([
                User(id=1, username="owner", email="owner@example.com", hashed_password="x", is_active=True),
                User(id=2, username="other", email="other@example.com", hashed_password="x", is_active=True),
                Material(id=1, user_id=1, title="Fixed Income", file_type="pdf",
                         doc_role="textbook", content="A bond is a loan.", content_status="extracted"),
                Material(id=2, user_id=2, title="Someone Else", file_type="md",
                         doc_role="notes", content="private", content_status="extracted"),
                Material(id=3, user_id=1, title="Untouched", file_type="txt",
                         doc_role="notes", content="not opened", content_status="extracted"),
                MaterialReadingProgress(user_id=1, material_id=1, offset=120, percent=12.5,
                                        chapter_title="Chapter 1", updated_at=now),
                ReadingSession(user_id=1, material_id=1, mode="text", started_at=now,
                               ended_at=now + timedelta(seconds=90), duration_seconds=90),
            ])
        self.config = make_config()
        self.app = FastAPI()
        mount_mcp(self.app, self.config, self.sessions)

    async def asyncTearDown(self):
        await self.engine.dispose()
        self.tmp.cleanup()

    @contextlib.asynccontextmanager
    async def client(self):
        async with mcp_lifespan(self.app, self.config, self.sessions):
            transport = httpx.ASGITransport(app=self.app)
            async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as http:
                yield http

    async def call(self, http, name, arguments, token=None):
        headers = dict(HEADERS)
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        response = await http.post(
            "/api/mcp", headers=headers,
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                  "params": {"name": name, "arguments": arguments}},
        )
        self.assertEqual(response.status_code, 200)
        result = response.json()["result"]
        text = result["content"][0]["text"]
        return result["isError"], text if result["isError"] else json.loads(text)

    async def annotation_count(self):
        async with self.sessions() as db:
            return await db.scalar(select(func.count()).select_from(MaterialAnnotation))

    async def test_missing_scope_denies_every_material_tool_without_side_effects(self):
        async with self.sessions.begin() as db:
            _, sync_only = await create_personal_token(
                db, user_id=1, name="sync only", scopes=("mnemox.sync",), lifetime_days=30,
            )
            _, read_only = await create_personal_token(
                db, user_id=1, name="read only", scopes=("mnemox.read",), lifetime_days=30,
            )
        config = make_config(MCP_DEV_NO_AUTH=False, MCP_DEV_USER_ID=None)
        app = FastAPI()
        mount_mcp(app, config, self.sessions)
        read_calls = {
            "list_materials": {},
            "search_materials": {"query": "bond"},
            "get_material_excerpts": {"material_id": 1},
            "get_reading_state": {},
        }
        async with mcp_lifespan(app, config, self.sessions):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as http:
                for name, arguments in read_calls.items():
                    with self.subTest(tool=name):
                        error, text = await self.call(http, name, arguments, token=sync_only)
                        self.assertTrue(error)
                        self.assertIn("permission", text)
                error, text = await self.call(
                    http, "create_excerpt", {"material_id": 1, "quote": "quoted text"}, token=sync_only,
                )
                self.assertTrue(error)
                self.assertIn("permission", text)
                error, text = await self.call(
                    http, "create_excerpt", {"material_id": 1, "quote": "quoted text"}, token=read_only,
                )
                self.assertTrue(error)
                self.assertIn("permission", text)
        self.assertEqual(await self.annotation_count(), 0)

    async def test_list_materials_is_owner_scoped(self):
        async with self.client() as http:
            error, payload = await self.call(http, "list_materials", {})
        self.assertFalse(error)
        self.assertEqual(payload["count"], 2)
        self.assertEqual({item["id"] for item in payload["items"]}, {1, 3})
        self.assertNotIn(2, {item["id"] for item in payload["items"]})
        first = next(item for item in payload["items"] if item["id"] == 1)
        self.assertEqual((first["title"], first["kind"], first["file_type"]),
                         ("Fixed Income", "textbook", "pdf"))
        self.assertIsInstance(first["updated_at"], str)

    async def test_search_materials_maps_hits_and_handles_no_results(self):
        async with self.client() as http:
            with patch("app.mcp.materials_domain.RetrievalRouter", _FakeRouter):
                error, payload = await self.call(http, "search_materials", {"query": "bond"})
                self.assertFalse(error)
                self.assertEqual(payload["count"], 1)
                hit = payload["hits"][0]
                self.assertEqual(hit["material_id"], 1)
                self.assertEqual(hit["title"], "Fixed Income")
                self.assertEqual(hit["source"], "material:1#chunk:2")
                self.assertEqual((hit["chunk_index"], hit["page_from"], hit["page_to"]), (2, 4, 5))
                self.assertEqual(len(hit["excerpt"]), 2000)

                error, empty = await self.call(http, "search_materials", {"query": "zzz"})
        self.assertFalse(error)
        self.assertEqual(empty["hits"], [])
        self.assertEqual(empty["count"], 0)

    async def test_get_material_excerpts_reads_own_annotations_and_hides_foreign_ids(self):
        async with self.sessions.begin() as db:
            db.add(MaterialAnnotation(
                user_id=1, material_id=1, quote="A bond is a loan.",
                body="Remember this definition.", color="blue", chapter_title="Chapter 1",
            ))
        async with self.client() as http:
            error, payload = await self.call(http, "get_material_excerpts", {"material_id": 1})
            self.assertFalse(error)
            self.assertEqual(payload["material"]["id"], 1)
            self.assertEqual(payload["count"], 1)
            item = payload["items"][0]
            self.assertEqual((item["quote"], item["body"], item["color"], item["chapter_title"]),
                             ("A bond is a loan.", "Remember this definition.", "blue", "Chapter 1"))

            error, empty = await self.call(http, "get_material_excerpts", {"material_id": 3})
            self.assertFalse(error)
            self.assertEqual(empty["items"], [])

            denied = []
            for material_id in (2, 999):
                error, text = await self.call(http, "get_material_excerpts", {"material_id": material_id})
                self.assertTrue(error)
                denied.append(text)
        self.assertTrue(all("material not found" in text for text in denied))

    async def test_create_excerpt_persists_and_truncates_long_quote(self):
        async with self.client() as http:
            error, created = await self.call(http, "create_excerpt", {
                "material_id": 1, "quote": "q" * 2500, "body": "",
                "color": "amber", "chapter_title": "Chapter 1",
            })
            self.assertFalse(error)
            excerpt = created["excerpt"]
            self.assertEqual(len(excerpt["quote"]), 2000)
            self.assertEqual(excerpt["body"], "")
            self.assertEqual(excerpt["color"], "amber")
            self.assertEqual(excerpt["chapter_title"], "Chapter 1")

            error, reread = await self.call(http, "get_material_excerpts", {"material_id": 1})
            self.assertFalse(error)
            self.assertEqual(reread["count"], 1)
            self.assertEqual(reread["items"][0]["id"], excerpt["id"])
            self.assertEqual(len(reread["items"][0]["quote"]), 2000)

            error, _ = await self.call(http, "create_excerpt", {"material_id": 2, "quote": "no"})
            self.assertTrue(error)
        self.assertEqual(await self.annotation_count(), 1)

    async def test_get_reading_state_returns_progress_and_today_stats(self):
        async with self.client() as http:
            error, state = await self.call(http, "get_reading_state", {})
            self.assertFalse(error)
            self.assertEqual(state["count"], 1)
            item = state["items"][0]
            self.assertEqual((item["material_id"], item["percent"], item["title"]),
                             (1, 12.5, "Fixed Income"))
            self.assertGreaterEqual(state["today_seconds"], 90)
            self.assertEqual(state["reading_stats"]["today_seconds"], state["today_seconds"])
            json.dumps(state, ensure_ascii=False)

            error, one = await self.call(http, "get_reading_state", {"material_id": 1})
            self.assertFalse(error)
            self.assertEqual(one["progress"]["offset"], 120)
            self.assertEqual(one["progress"]["percent"], 12.5)
            self.assertIsInstance(one["progress"]["updated_at"], str)

            error, blank = await self.call(http, "get_reading_state", {"material_id": 3})
            self.assertFalse(error)
            self.assertIsNone(blank["progress"])

            error, text = await self.call(http, "get_reading_state", {"material_id": 2})
            self.assertTrue(error)
            self.assertIn("material not found", text)


if __name__ == "__main__":
    unittest.main()
