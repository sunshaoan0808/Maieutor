"""B4: EPUB 原文件直读接口测试。

验证：
1. Owner 200 + 正确 MIME
2. 他人 403（或 404，避免信息泄露）
3. 不存在 404
4. 未登录 401
5. Range 请求支持（返回 206 + Content-Range）
"""
import io
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.auth import get_current_user
from app.database import Base, get_db
from app.models.material import Material
from app.models.user import User
from app.routers.materials import router as materials_router
import app.main  # noqa: F402


class MaterialFileEndpointTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.temp.name) / "data"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._env_patch = patch.dict(os.environ, {"MNEMOX_DATA_DIR": str(self.data_dir)})
        self._env_patch.start()

        self.engine = create_async_engine(f"sqlite+aiosqlite:///{Path(self.temp.name) / 'mat.db'}")
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)

        self.app = FastAPI()
        self.app.include_router(materials_router, prefix="/api/materials")

        async def db_dep():
            async with self.factory() as session:
                yield session

        self.uid = 1
        self.app.dependency_overrides[get_db] = db_dep
        self.app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=self.uid)

        async with self.factory.begin() as db:
            db.add_all([
                User(username="alice", email="alice@example.com", hashed_password="x"),
                User(username="bob", email="bob@example.com", hashed_password="x"),
            ])

        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app),
            base_url="http://testserver",
        )

    async def asyncTearDown(self):
        await self.client.aclose()
        await self.engine.dispose()
        self._env_patch.stop()
        self.temp.cleanup()

    async def _create_material_with_file(self, user_id: int, filename: str, content: bytes) -> int:
        """Create a material record with a physical file on disk."""
        upload_dir = self.data_dir / "uploads"
        upload_dir.mkdir(parents=True, exist_ok=True)
        file_path = upload_dir / filename
        file_path.write_bytes(content)
        
        import hashlib
        file_hash = hashlib.sha256(content).hexdigest()
        
        async with self.factory.begin() as db:
            mat = Material(
                user_id=user_id,
                title=f"Test {filename}",
                file_path=f"uploads/{filename}",
                file_type=Path(filename).suffix.lstrip("."),
                file_hash=file_hash,
                content="test content",
                content_status="extracted",
            )
            db.add(mat)
            await db.flush()
            return mat.id

    async def test_owner_can_read_file_with_correct_mime(self):
        """Owner gets 200 with correct MIME type."""
        # EPUB
        epub_id = await self._create_material_with_file(1, "test.epub", b"EPUB content")
        resp = await self.client.get(f"/api/materials/{epub_id}/file")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get("content-type"), "application/epub+zip")
        self.assertIn("inline", resp.headers.get("content-disposition", ""))
        self.assertEqual(resp.content, b"EPUB content")

        # PDF
        pdf_id = await self._create_material_with_file(1, "test.pdf", b"%PDF-1.4 test")
        resp = await self.client.get(f"/api/materials/{pdf_id}/file")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get("content-type"), "application/pdf")

        # Image
        png_id = await self._create_material_with_file(1, "test.png", b"\x89PNG\r\n\x1a\n")
        resp = await self.client.get(f"/api/materials/{png_id}/file")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get("content-type"), "image/png")

    async def test_other_user_gets_404(self):
        """Another user cannot access the file (returns 404 to avoid info leak)."""
        mat_id = await self._create_material_with_file(1, "test.epub", b"EPUB content")
        
        self.uid = 2
        self.app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=2)
        
        resp = await self.client.get(f"/api/materials/{mat_id}/file")
        # Should be 404 (not 403) to avoid revealing existence
        self.assertEqual(resp.status_code, 404)

    async def test_nonexistent_material_returns_404(self):
        """Non-existent material returns 404."""
        resp = await self.client.get("/api/materials/99999/file")
        self.assertEqual(resp.status_code, 404)

    async def test_unauthenticated_returns_401(self):
        """Unauthenticated request returns 401."""
        # Remove auth override to simulate unauthenticated
        self.app.dependency_overrides.pop(get_current_user, None)
        
        mat_id = await self._create_material_with_file(1, "test.epub", b"EPUB content")
        resp = await self.client.get(f"/api/materials/{mat_id}/file")
        self.assertEqual(resp.status_code, 401)

    async def test_range_request_returns_206(self):
        """Range request returns 206 Partial Content with Content-Range header."""
        content = b"0123456789" * 1000  # 10KB
        mat_id = await self._create_material_with_file(1, "test.epub", content)
        
        # Request first 500 bytes
        resp = await self.client.get(
            f"/api/materials/{mat_id}/file",
            headers={"Range": "bytes=0-499"}
        )
        self.assertEqual(resp.status_code, 206)
        self.assertEqual(resp.headers.get("accept-ranges"), "bytes")
        self.assertEqual(resp.headers.get("content-range"), "bytes 0-499/10000")
        self.assertEqual(len(resp.content), 500)
        self.assertEqual(resp.content, content[0:500])

    async def test_range_request_suffix(self):
        """Range request with suffix-byte-range-spec (last N bytes)."""
        content = b"0123456789" * 1000
        mat_id = await self._create_material_with_file(1, "test.epub", content)
        
        # Request last 100 bytes
        resp = await self.client.get(
            f"/api/materials/{mat_id}/file",
            headers={"Range": "bytes=-100"}
        )
        self.assertEqual(resp.status_code, 206)
        self.assertEqual(len(resp.content), 100)
        self.assertEqual(resp.content, content[-100:])

    async def test_range_request_from_offset(self):
        """Range request with from-offset only (to end)."""
        content = b"0123456789" * 1000
        mat_id = await self._create_material_with_file(1, "test.epub", content)
        
        # Request from byte 5000 to end
        resp = await self.client.get(
            f"/api/materials/{mat_id}/file",
            headers={"Range": "bytes=5000-"}
        )
        self.assertEqual(resp.status_code, 206)
        self.assertEqual(len(resp.content), 5000)
        self.assertEqual(resp.content, content[5000:])

    async def test_invalid_range_returns_416(self):
        """Invalid range returns 416 Range Not Satisfiable."""
        content = b"0123456789" * 1000
        mat_id = await self._create_material_with_file(1, "test.epub", content)
        
        # Request beyond file size
        resp = await self.client.get(
            f"/api/materials/{mat_id}/file",
            headers={"Range": "bytes=20000-"}
        )
        self.assertEqual(resp.status_code, 416)
        self.assertEqual(resp.headers.get("content-range"), "bytes */10000")

    async def test_no_range_header_returns_200_with_accept_ranges(self):
        """Full request returns 200 with Accept-Ranges header."""
        mat_id = await self._create_material_with_file(1, "test.epub", b"EPUB content")
        
        resp = await self.client.get(f"/api/materials/{mat_id}/file")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get("accept-ranges"), "bytes")


if __name__ == "__main__":
    unittest.main()