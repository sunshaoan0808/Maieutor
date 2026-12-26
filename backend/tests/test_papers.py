"""Tests for scholarly paper search / open-access PDF import."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.auth import get_current_user
from app.database import Base, get_db
from app.models.user import User
from app.routers.papers import router as papers_router
from app.services import paper_search

FAKE_PAPER = {
    "paper_id": "W123",
    "title": "Active Retrieval Augmented Generation",
    "authors": ["Alice Zhang", "Bob Li"],
    "year": 2023,
    "venue": "EMNLP",
    "doi": "10.18653/v1/2023.emnlp-main.495",
    "abstract": "Retrieval augmented generation improves factuality.",
    "cited_by_count": 42,
    "is_oa": True,
    "pdf_url": "https://example.org/paper.pdf",
    "landing_url": "https://example.org/paper",
    "source": "openalex",
}


class PaperNormalizationTests(unittest.IsolatedAsyncioTestCase):
    def test_openalex_normalization_builds_abstract_and_pdf(self):
        work = {
            "id": "https://openalex.org/W42",
            "display_name": "  A   Title ",
            "publication_year": 2024,
            "doi": "https://doi.org/10.1000/XYZ",
            "authorships": [
                {"author": {"display_name": "Ada Lovelace"}},
                {"author": {"display_name": "Alan Turing"}},
            ],
            "primary_location": {
                "source": {"display_name": "Journal of Tests"},
                "landing_page_url": "https://example.org/landing",
            },
            "best_oa_location": {"pdf_url": "https://example.org/a.pdf"},
            "open_access": {"is_oa": True},
            "abstract_inverted_index": {
                "world": [1],
                "hello": [0],
                "again": [2],
            },
            "cited_by_count": 7,
        }
        item = paper_search.normalize_openalex_work(work)
        assert item is not None
        self.assertEqual(item["paper_id"], "W42")
        self.assertEqual(item["title"], "A Title")
        self.assertEqual(item["doi"], "10.1000/xyz")
        self.assertEqual(item["abstract"], "hello world again")
        self.assertEqual(item["authors"], ["Ada Lovelace", "Alan Turing"])
        self.assertEqual(item["pdf_url"], "https://example.org/a.pdf")
        self.assertEqual(item["venue"], "Journal of Tests")
        self.assertTrue(item["is_oa"])

    async def test_search_falls_back_to_arxiv_when_openalex_fails(self):
        arxiv_items = [{**FAKE_PAPER, "paper_id": "2301.00001", "source": "arxiv"}]
        with patch.object(
            paper_search, "_search_openalex", AsyncMock(side_effect=paper_search.PaperSearchError("down"))
        ), patch.object(paper_search, "_search_arxiv", AsyncMock(return_value=arxiv_items)):
            items = await paper_search.search_papers("rag", limit=5)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["source"], "arxiv")

    async def test_download_rejects_non_pdf_and_private_redirect(self):
        pdf_client = httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, content=b"<html>not a pdf</html>")
            )
        )
        with patch.object(paper_search, "create_public_web_client", return_value=pdf_client):
            with self.assertRaises(paper_search.PaperFetchError):
                await paper_search.download_paper_pdf("https://example.org/paper.pdf", max_bytes=1024)

        redirect_client = httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(302, headers={"location": "http://127.0.0.1/secret.pdf"})
            )
        )
        with patch.object(paper_search, "create_public_web_client", return_value=redirect_client):
            with self.assertRaises(paper_search.PaperFetchError):
                await paper_search.download_paper_pdf("https://example.org/paper.pdf", max_bytes=1024)

        with self.assertRaises(paper_search.PaperFetchError):
            await paper_search.download_paper_pdf("http://169.254.169.254/latest/meta", max_bytes=1024)


class PaperApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.temp.name) / "data"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._env_patch = patch.dict(os.environ, {"MNEMOX_DATA_DIR": str(self.data_dir)})
        self._env_patch.start()

        self.engine = create_async_engine(f"sqlite+aiosqlite:///{Path(self.temp.name) / 'papers.db'}")
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)

        self.app = FastAPI()
        self.app.include_router(papers_router, prefix="/api/papers")

        async def db_dep():
            async with self.factory() as session:
                yield session

        self.app.dependency_overrides[get_db] = db_dep
        self.app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=1)

        async with self.factory.begin() as db:
            db.add(User(username="paperreader", email="p@example.com", hashed_password="x"))

        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app),
            base_url="http://testserver",
        )

    async def asyncTearDown(self):
        await self.client.aclose()
        await self.engine.dispose()
        self._env_patch.stop()
        self.temp.cleanup()

    async def test_search_returns_normalized_items(self):
        with patch("app.routers.papers.paper_search.search_papers", AsyncMock(return_value=[FAKE_PAPER])):
            response = await self.client.get("/api/papers/search", params={"q": "rag", "limit": 5})
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["items"][0]["title"], FAKE_PAPER["title"])
        self.assertEqual(body["items"][0]["pdf_url"], FAKE_PAPER["pdf_url"])

    async def test_import_downloads_pdf_and_deduplicates(self):
        fake_pdf = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"
        download = AsyncMock(return_value=fake_pdf)
        with patch("app.routers.papers.paper_search.download_paper_pdf", download):
            first = await self.client.post(
                "/api/papers/import",
                json={"title": FAKE_PAPER["title"], "pdf_url": FAKE_PAPER["pdf_url"], "sync_to_rag": False},
            )
        self.assertEqual(first.status_code, 200, first.text)
        body = first.json()
        self.assertFalse(body["duplicate"])
        self.assertEqual(body["title"], FAKE_PAPER["title"])
        self.assertEqual(body["file_type"], "pdf")
        download.assert_awaited_once()

        with patch("app.routers.papers.paper_search.download_paper_pdf", download):
            second = await self.client.post(
                "/api/papers/import",
                json={"title": FAKE_PAPER["title"], "pdf_url": FAKE_PAPER["pdf_url"], "sync_to_rag": False},
            )
        self.assertEqual(second.status_code, 200, second.text)
        self.assertTrue(second.json()["duplicate"])
        self.assertEqual(second.json()["id"], body["id"])

    async def test_import_rejects_bad_pdf(self):
        with patch(
            "app.routers.papers.paper_search.download_paper_pdf",
            AsyncMock(side_effect=paper_search.PaperFetchError("下载内容不是有效的 PDF 文件")),
        ):
            response = await self.client.post(
                "/api/papers/import",
                json={"title": "Bad", "pdf_url": "https://example.org/x.pdf", "sync_to_rag": False},
            )
        self.assertEqual(response.status_code, 502)
        self.assertIn("PDF", response.json()["detail"])
