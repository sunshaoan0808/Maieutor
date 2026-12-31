"""Background material parse queue: state machine, retry and recovery."""
from __future__ import annotations

import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import FastAPI
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.auth import get_current_user
from app.database import Base, _configure_sqlite_connection, get_db
from app.models.material import Material
from app.models.user import User
from app.routers.material_parse import router as material_parse_router
from app.services import parse_queue_service
from app.services.material_service import MaterialService
from app.services.parse_queue_service import (
    MaterialParseQueue,
    configure_parse_queue,
    get_parse_queue,
    reset_parse_queue,
)


class ParseQueueTestBase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self._tmp.name) / "data"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._env = patch.dict(
            os.environ, {"MNEMOX_DATA_DIR": str(self.data_dir)}
        )
        self._env.start()

        db_path = Path(self._tmp.name) / "parse.db"
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
        event.listen(self.engine.sync_engine, "connect", _configure_sqlite_connection)
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(
            self.engine, class_=AsyncSession, expire_on_commit=False
        )
        async with self.factory.begin() as db:
            db.add_all(
                [
                    User(username="alice", email="alice@example.com", hashed_password="x"),
                    User(username="bob", email="bob@example.com", hashed_password="x"),
                ]
            )
        reset_parse_queue()

    async def asyncTearDown(self) -> None:
        queue = parse_queue_service._parse_queue
        if queue is not None:
            await queue.stop()
        reset_parse_queue()
        await self.engine.dispose()
        self._env.stop()
        self._tmp.cleanup()

    async def _add_material(
        self,
        *,
        user_id: int = 1,
        title: str = "material",
        file_path: str | None = None,
        file_type: str = "md",
        content_status: str = "pending",
        parse_attempts: int = 0,
    ) -> int:
        async with self.factory.begin() as db:
            material = Material(
                user_id=user_id,
                title=title,
                file_path=file_path,
                file_type=file_type,
                content_status=content_status,
                parse_attempts=parse_attempts,
            )
            db.add(material)
            await db.flush()
            return int(material.id)

    async def _wait_for_status(
        self, material_id: int, status: str, *, timeout: float = 5.0
    ) -> Material:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while loop.time() < deadline:
            async with self.factory() as db:
                material = await db.scalar(
                    select(Material)
                    .where(Material.id == material_id)
                    .execution_options(populate_existing=True)
                )
            if material is not None and material.content_status == status:
                return material
            await asyncio.sleep(0.02)
        raise AssertionError(
            f"material {material_id} did not reach {status}"
        )

    def _make_client(self) -> httpx.AsyncClient:
        app = FastAPI()
        app.include_router(material_parse_router, prefix="/api/materials")

        async def db_dep():
            async with self.factory() as session:
                yield session

        app.dependency_overrides[get_db] = db_dep
        app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=1)
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        )


class MaterialParseQueueTests(ParseQueueTestBase):
    async def test_create_material_defers_scanned_pdf_then_worker_extracts(self):
        """Text-like files are extracted inline; only scanned PDFs take the queue."""
        source = Path(self._tmp.name) / "scan.pdf"
        source.write_bytes(b"%PDF-1.4\n")

        queue = configure_parse_queue(self.factory)
        await queue.start()
        with (
            patch(
                "app.services.material_service.extract_pdf_toc_fast_isolated",
                return_value={
                    "page_count": 3,
                    "is_scanned": True,
                    "entries": [],
                    "sample_text": "",
                },
            ),
            patch(
                "app.services.parse_queue_service.extract_text_isolated",
                return_value="# Parsed body",
            ) as extractor,
            patch.object(MaterialParseQueue, "_finalize", new=AsyncMock()) as finalize,
        ):
            async with self.factory() as db:
                material = await MaterialService(db).create_material(
                    title="Scan",
                    file_path=str(source),
                    file_type="pdf",
                    user_id=1,
                    sync_to_rag=False,
                )
                material_id = int(material.id)
                self.assertEqual(material.content_status, "pending")
                self.assertEqual(material.outline_status, "scanned")
                self.assertFalse(material.content)

            parsed = await self._wait_for_status(material_id, "extracted")
            self.assertEqual(parsed.content, "# Parsed body")
            self.assertEqual(int(parsed.parse_attempts), 1)
            self.assertIsNone(parsed.parse_started_at)
            self.assertIsNone(parsed.parse_error)
            extractor.assert_called_once()
            await queue.stop()

        finalize.assert_awaited()

    async def test_failure_records_bounded_safe_error_and_retry_recovers(self):
        source = Path(self._tmp.name) / "broken.pdf"
        source.write_bytes(b"%PDF-1.4 broken")
        material_id = await self._add_material(
            file_path=str(source), file_type="pdf"
        )

        queue = configure_parse_queue(self.factory)
        await queue.start()
        with (
            patch.object(MaterialParseQueue, "_finalize", new=AsyncMock()),
            patch(
                "app.services.parse_queue_service.extract_text_isolated",
                side_effect=RuntimeError("parser failed token=sk-super-secret-value"),
            ),
        ):
            failed = await self._wait_for_status(material_id, "failed")
            self.assertEqual(int(failed.parse_attempts), 1)
            self.assertLessEqual(len(failed.parse_error or ""), 500)
            self.assertIn("RuntimeError", failed.parse_error or "")
            self.assertNotIn("sk-super-secret-value", failed.parse_error or "")

            with patch(
                "app.services.parse_queue_service.extract_text_isolated",
                return_value="Recovered text",
            ):
                client = self._make_client()
                try:
                    response = await client.post(
                        f"/api/materials/parse/{material_id}/retry"
                    )
                finally:
                    await client.aclose()
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json()["content_status"], "pending")
                self.assertTrue(response.json()["queued"])

                parsed = await self._wait_for_status(material_id, "extracted")
                self.assertEqual(parsed.content, "Recovered text")
                self.assertEqual(int(parsed.parse_attempts), 2)
                self.assertIsNone(parsed.parse_error)

            await queue.stop()

    async def test_startup_recovery_requeues_extracting_and_pending(self):
        source_a = Path(self._tmp.name) / "a.md"
        source_a.write_text("a", encoding="utf-8")
        source_b = Path(self._tmp.name) / "b.md"
        source_b.write_text("b", encoding="utf-8")
        stale_id = await self._add_material(
            title="stale", file_path=str(source_a), content_status="extracting"
        )
        pending_id = await self._add_material(
            title="pending", file_path=str(source_b), content_status="pending"
        )

        queue = configure_parse_queue(self.factory)
        with (
            patch.object(MaterialParseQueue, "_finalize", new=AsyncMock()),
            patch(
                "app.services.parse_queue_service.extract_text_isolated",
                return_value="recovered",
            ) as extractor,
        ):
            await queue.start()
            stale = await self._wait_for_status(stale_id, "extracted")
            pending = await self._wait_for_status(pending_id, "extracted")
            await queue.stop()

        self.assertEqual(stale.content, "recovered")
        self.assertEqual(pending.content, "recovered")
        self.assertEqual(int(stale.parse_attempts), 1)
        self.assertEqual(int(pending.parse_attempts), 1)
        self.assertEqual(extractor.call_count, 2)

    async def test_enqueue_is_idempotent_per_material(self):
        queue = MaterialParseQueue()
        self.assertTrue(queue.enqueue(1, 42))
        self.assertFalse(queue.enqueue(1, 42))
        self.assertTrue(queue.enqueue(2, 42))


class MaterialParseApiTests(ParseQueueTestBase):
    async def test_queue_overview_counts_and_owner_scoping(self):
        pending_id = await self._add_material(title="p", content_status="pending")
        extracting_id = await self._add_material(
            title="e", content_status="extracting"
        )
        failed_id = await self._add_material(title="f", content_status="failed")
        other_id = await self._add_material(
            user_id=2, title="other", content_status="pending"
        )

        client = self._make_client()
        try:
            response = await client.get("/api/materials/parse/queue")
            self.assertEqual(response.status_code, 200, response.text)
            body = response.json()
            self.assertEqual(body["pending"], 1)
            self.assertEqual(body["extracting"], 1)
            self.assertEqual(body["failed"], 1)
            self.assertEqual(body["total"], 3)
            returned = {item["id"] for item in body["items"]}
            self.assertEqual(returned, {pending_id, extracting_id, failed_id})
            self.assertNotIn(other_id, returned)

            denied = await client.post(f"/api/materials/parse/{other_id}/retry")
            self.assertEqual(denied.status_code, 404)
        finally:
            await client.aclose()

    async def test_retry_without_source_file_is_rejected(self):
        material_id = await self._add_material(
            title="text only", file_path=None, content_status="failed"
        )
        client = self._make_client()
        try:
            response = await client.post(
                f"/api/materials/parse/{material_id}/retry"
            )
            self.assertEqual(response.status_code, 400)
        finally:
            await client.aclose()


if __name__ == "__main__":
    unittest.main()
