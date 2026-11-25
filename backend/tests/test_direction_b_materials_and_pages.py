"""Tests for Direction B: PPTX/EPUB extraction, PDF page markers, and SSRF-safe web URL clipping."""
import io
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.auth import get_current_user
from app.database import Base, get_db
from app.models.user import User
from app.routers.materials import router as materials_router
from app.utils.file_extract import extract_page_numbers, extract_text
import app.main  # noqa: F401


def _make_zip_bytes(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _sample_pptx() -> bytes:
    slide1 = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
        '<p:cSld><p:spTree><p:sp><p:txBody>'
        '<a:p><a:r><a:t>Transformer 架构总览</a:t></a:r></a:p>'
        '<a:p><a:r><a:t>自注意力机制取代了循环结构</a:t></a:r></a:p>'
        '</p:txBody></p:sp></p:spTree></p:cSld></p:sld>'
    ).encode("utf-8")
    notes1 = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<p:notes xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
        '<p:cSld><p:spTree><p:sp><p:txBody>'
        '<a:p><a:r><a:t>讲解时重点对比 RNN 的串行瓶颈</a:t></a:r></a:p>'
        '</p:txBody></p:sp></p:spTree></p:cSld></p:notes>'
    ).encode("utf-8")
    return _make_zip_bytes({
        "[Content_Types].xml": b"<Types/>",
        "ppt/presentation.xml": b"<presentation/>",
        "ppt/slides/slide1.xml": slide1,
        "ppt/notesSlides/notesSlide1.xml": notes1,
    })


def _sample_epub() -> bytes:
    container = (
        '<?xml version="1.0"?>'
        '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        '<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>'
        '</container>'
    ).encode("utf-8")
    opf = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<package xmlns="http://www.idpf.org/2007/opf">'
        '<manifest>'
        '<item id="ch2" href="ch2.xhtml" media-type="application/xhtml+xml"/>'
        '<item id="ch1" href="ch1.xhtml" media-type="application/xhtml+xml"/>'
        '</manifest>'
        '<spine><itemref idref="ch1"/><itemref idref="ch2"/></spine>'
        '</package>'
    ).encode("utf-8")
    ch1 = b"<html><head><title>Ch1</title></head><body><h1>Chapter One</h1><p>First principles of spacing.</p></body></html>"
    ch2 = b"<html><body><h2>Chapter Two</h2><ul><li>Active recall</li></ul><script>evil()</script></body></html>"
    return _make_zip_bytes({
        "mimetype": b"application/epub+zip",
        "META-INF/container.xml": container,
        "OEBPS/content.opf": opf,
        "OEBPS/ch1.xhtml": ch1,
        "OEBPS/ch2.xhtml": ch2,
    })


class DirectionBMaterialTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.temp.name) / "data"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._env_patch = patch.dict(os.environ, {"MNEMOX_DATA_DIR": str(self.data_dir)})
        self._env_patch.start()

        self.engine = create_async_engine(f"sqlite+aiosqlite:///{Path(self.temp.name) / 'dirb.db'}")
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)

        self.app = FastAPI()
        self.app.include_router(materials_router, prefix="/api/materials")

        async def db_dep():
            async with self.factory() as session:
                yield session

        self.app.dependency_overrides[get_db] = db_dep
        self.app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=1)

        async with self.factory.begin() as db:
            db.add(User(username="reader1", email="r1@example.com", hashed_password="x"))

        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app),
            base_url="http://testserver",
        )

    async def asyncTearDown(self):
        await self.client.aclose()
        await self.engine.dispose()
        self._env_patch.stop()
        self.temp.cleanup()

    def test_extract_page_numbers_parses_markers_in_order(self):
        text = "[第 3 页]\n注意力公式\n[第 12 页]\n多头机制与 [P.3] 和 [P.18] 的联系"
        self.assertEqual(extract_page_numbers(text), [3, 12, 18])

    async def test_pptx_and_epub_upload_and_signature_validation(self):
        pptx_resp = await self.client.post(
            "/api/materials/upload",
            files={"file": ("lecture.pptx", _sample_pptx(), "application/vnd.openxmlformats-officedocument.presentationml.presentation")},
            data={"title": "lecture.pptx", "sync_to_rag": "false"},
        )
        self.assertEqual(pptx_resp.status_code, 200, pptx_resp.text)
        body = pptx_resp.json()
        self.assertEqual(body["file_type"], "pptx")
        self.assertIn("幻灯片 1", body["content"])
        self.assertIn("Transformer 架构总览", body["content"])
        self.assertIn("演讲者备注：讲解时重点对比 RNN", body["content"])

        epub_resp = await self.client.post(
            "/api/materials/upload",
            files={"file": ("book.epub", _sample_epub(), "application/epub+zip")},
            data={"title": "book.epub", "sync_to_rag": "false"},
        )
        self.assertEqual(epub_resp.status_code, 200, epub_resp.text)
        ebody = epub_resp.json()
        self.assertEqual(ebody["file_type"], "epub")
        self.assertIn("Chapter One", ebody["content"])
        self.assertIn("Active recall", ebody["content"])
        self.assertNotIn("evil()", ebody["content"])
        self.assertLess(ebody["content"].index("Chapter One"), ebody["content"].index("Chapter Two"))

        # Fake pptx missing ppt/presentation.xml must be rejected
        bad_pptx = await self.client.post(
            "/api/materials/upload",
            files={"file": ("fake.pptx", _make_zip_bytes({"hello.txt": b"hi"}), "application/octet-stream")},
            data={"title": "fake.pptx", "sync_to_rag": "false"},
        )
        self.assertEqual(bad_pptx.status_code, 400)

        # Fake epub missing META-INF/container.xml must be rejected
        bad_epub = await self.client.post(
            "/api/materials/upload",
            files={"file": ("fake.epub", _make_zip_bytes({"hello.txt": b"hi"}), "application/octet-stream")},
            data={"title": "fake.epub", "sync_to_rag": "false"},
        )
        self.assertEqual(bad_epub.status_code, 400)

    async def test_import_url_clips_markdown_deduplicates_and_blocks_ssrf(self):
        # 1. SSRF URLs must be rejected with 400 before any network connection
        for bad_url in [
            "http://127.0.0.1:8000/health",
            "http://localhost/admin",
            "http://169.254.169.254/latest/meta-data/",
            "ftp://example.com/file.txt",
        ]:
            blocked = await self.client.post("/api/materials/import-url", json={"url": bad_url, "sync_to_rag": False})
            self.assertEqual(blocked.status_code, 400, f"Expected 400 for {bad_url}, got {blocked.status_code}")

        # 2. Valid public article clips cleanly and deduplicates on second import
        fake_clip = {
            "url": "https://example.org/attention-notes",
            "title": "Attention Notes",
            "markdown": "# Attention Notes\n\n> 来源网址：https://example.org/attention-notes\n\nScaled dot-product attention.\n",
            "truncated": False,
            "bytes_read": 512,
        }
        with patch("app.services.safe_web_fetch.fetch_public_url_markdown", new=AsyncMock(return_value=fake_clip)):
            r1 = await self.client.post(
                "/api/materials/import-url",
                json={"url": "https://example.org/attention-notes", "sync_to_rag": False},
            )
            self.assertEqual(r1.status_code, 200, r1.text)
            self.assertFalse(r1.json()["duplicate"])
            self.assertEqual(r1.json()["title"], "Attention Notes.md")
            self.assertIn("Scaled dot-product attention", r1.json()["content"])

            r2 = await self.client.post(
                "/api/materials/import-url",
                json={"url": "https://example.org/attention-notes", "sync_to_rag": False},
            )
            self.assertEqual(r2.status_code, 200, r2.text)
            self.assertTrue(r2.json()["duplicate"])
            self.assertEqual(r2.json()["id"], r1.json()["id"])

    def test_pptx_direct_extract_text(self):
        p = Path(self.temp.name) / "deck.pptx"
        p.write_bytes(_sample_pptx())
        text = extract_text(p)
        self.assertIsNotNone(text)
        self.assertIn("Transformer 架构总览", text)


if __name__ == "__main__":
    unittest.main()
