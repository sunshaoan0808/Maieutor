"""Tests for safe ZIP archive batch upload and owner-scoped material raw file serving."""
import io
import os
import tempfile
import unittest
import zipfile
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
import app.main  # noqa: F401


def _make_zip(entries: list[tuple[str, bytes]]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries:
            zf.writestr(name, data)
    return buf.getvalue()


class MaterialArchiveAndFileTests(unittest.IsolatedAsyncioTestCase):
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

    async def test_editor_revision_protects_empty_and_whitespace_edits(self):
        created = await self.client.post('/api/materials/create', json={'title': 'notes.md', 'content': ''})
        path = f"/api/materials/{created.json()['id']}"
        revision = (await self.client.get(path)).json()['content_revision']
        self.assertTrue(revision)
        for text in ('first', 'first\n'):
            saved = await self.client.patch(path, json={'content': text, 'expected_content_revision': revision})
            self.assertEqual(saved.status_code, 200, saved.text)
            stale = await self.client.patch(path, json={'content': 'lost', 'expected_content_revision': revision})
            self.assertEqual(stale.status_code, 409)
            self.assertEqual((await self.client.get(path)).json()['content'], text)
            revision = saved.json()['content_revision']

    async def test_zip_archive_imports_valid_files_skips_unsafe_and_deduplicates(self):
        self.uid = 1
        archive_bytes = _make_zip([
            ("week1/notes.md", "# Attention\nSelf-attention computes QKV weights.\n".encode("utf-8")),
            ("week1/summary.txt", "Transformer positional encoding notes.".encode("utf-8")),
            ("__MACOSX/week1/._notes.md", b"junk"),
            ("../escape.txt", b"zip slip attempt"),
            ("diagram.png", b"\x89PNG\r\n\x1a\n"),
        ])

        resp = await self.client.post(
            "/api/materials/upload-archive",
            files={"file": ("course.zip", archive_bytes, "application/zip")},
            data={"sync_to_rag": "false"},
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        body = resp.json()
        self.assertEqual(len(body["uploaded"]), 2)
        self.assertEqual(len(body["failed"]), 0)
        titles = sorted(item["title"] for item in body["uploaded"])
        self.assertEqual(titles, ["week1 / notes.md", "week1 / summary.txt"])
        skipped_names = {s["filename"] for s in body["skipped"]}
        self.assertIn("../escape.txt", skipped_names)
        self.assertIn("diagram.png", skipped_names)

        # Uploading the same archive again deduplicates both files cleanly
        resp2 = await self.client.post(
            "/api/materials/upload-archive",
            files={"file": ("course.zip", archive_bytes, "application/zip")},
            data={"sync_to_rag": "false"},
        )
        self.assertEqual(resp2.status_code, 200, resp2.text)
        self.assertTrue(all(item["duplicate"] for item in resp2.json()["uploaded"]))

        # Owner can fetch raw file inline; another user gets 404
        mat_id = body["uploaded"][0]["id"]
        owner_file = await self.client.get(f"/api/materials/{mat_id}/file")
        self.assertEqual(owner_file.status_code, 200)
        self.assertEqual(owner_file.headers.get("x-content-type-options"), "nosniff")
        self.assertIn("inline", owner_file.headers.get("content-disposition", ""))

        self.uid = 2
        other_file = await self.client.get(f"/api/materials/{mat_id}/file")
        self.assertEqual(other_file.status_code, 404)

    async def test_material_file_blocks_outside_uploads_path(self):
        self.uid = 1
        outside = Path(self.temp.name) / "secret.txt"
        outside.write_text("top-secret", encoding="utf-8")
        async with self.factory.begin() as db:
            mat = Material(
                user_id=1,
                title="bad path",
                file_path=str(outside),
                file_type="txt",
                content="x",
            )
            db.add(mat)
            await db.flush()
            mat_id = mat.id

        resp = await self.client.get(f"/api/materials/{mat_id}/file")
        self.assertEqual(resp.status_code, 404)

    async def test_upload_docx_with_tables_and_html_and_text(self):
        import docx as python_docx

        self.uid = 1
        # 1. Build a real .docx with heading + paragraph + table and upload with browser-style application/zip MIME
        doc = python_docx.Document()
        doc.add_heading("LangGraph 状态机", level=1)
        doc.add_paragraph("节点执行到 END 并不自动代表任务验收完成。")
        tbl = doc.add_table(rows=2, cols=2)
        tbl.rows[0].cells[0].text = "阶段"
        tbl.rows[0].cells[1].text = "关键点"
        tbl.rows[1].cells[0].text = "恢复"
        tbl.rows[1].cells[1].text = "检查点回放"
        docx_buf = io.BytesIO()
        doc.save(docx_buf)

        resp_docx = await self.client.post(
            "/api/materials/upload",
            files={"file": ("langgraph.docx", docx_buf.getvalue(), "application/zip")},
            data={"title": "langgraph.docx", "sync_to_rag": "false"},
        )
        self.assertEqual(resp_docx.status_code, 200, resp_docx.text)
        docx_body = resp_docx.json()
        self.assertEqual(docx_body["content_status"], "extracted")
        self.assertIn("LangGraph 状态机", docx_body["content"])
        self.assertIn("检查点回放", docx_body["content"])

        # 2. Upload an .html file and ensure script is stripped & inline file serves as text/plain
        html_bytes = b"<html><head><title>x</title><script>alert(1)</script></head><body><h1>Agent</h1><p>Memory loop</p></body></html>"
        resp_html = await self.client.post(
            "/api/materials/upload",
            files={"file": ("guide.html", html_bytes, "text/html")},
            data={"title": "guide.html", "sync_to_rag": "false"},
        )
        self.assertEqual(resp_html.status_code, 200, resp_html.text)
        html_body = resp_html.json()
        self.assertEqual(html_body["content_status"], "extracted")
        self.assertIn("# Agent", html_body["content"])
        self.assertIn("Memory loop", html_body["content"])
        self.assertNotIn("alert(1)", html_body["content"])
        raw_html = await self.client.get(f"/api/materials/{html_body['id']}/file")
        self.assertEqual(raw_html.status_code, 200)
        self.assertTrue(raw_html.headers.get("content-type", "").startswith("text/plain"))

    async def test_r1_r2_r3_revision_required_clear_uploaded_txt_and_expected_title(self):
        self.uid = 1
        resp = await self.client.post(
            "/api/materials/upload",
            files={"file": ("notes.txt", "原始上传内容".encode("utf-8"), "text/plain")},
            data={"title": "旧目录 / notes.txt", "sync_to_rag": "false"},
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        created = resp.json()
        mat_id = created["id"]
        rev1 = created["content_revision"]
        self.assertEqual(created["content_status"], "extracted")

        # R1: Legacy client PATCH with content but without expected_content_revision -> 409, content intact
        legacy = await self.client.patch(f"/api/materials/{mat_id}", json={"content": "新批注"})
        self.assertEqual(legacy.status_code, 409)
        fetched = (await self.client.get(f"/api/materials/{mat_id}")).json()
        self.assertEqual(fetched["content"], "原始上传内容")

        # R2: Intentionally clearing uploaded TXT keeps content_status='extracted' and allows subsequent edits
        cleared = await self.client.patch(
            f"/api/materials/{mat_id}",
            json={"content": "", "expected_content_revision": rev1},
        )
        self.assertEqual(cleared.status_code, 200, cleared.text)
        cleared_body = cleared.json()
        self.assertEqual(cleared_body["content"], "")
        self.assertEqual(cleared_body["content_status"], "extracted")

        rewritten = await self.client.patch(
            f"/api/materials/{mat_id}",
            json={"content": "重新开始写一段", "expected_content_revision": cleared_body["content_revision"]},
        )
        self.assertEqual(rewritten.status_code, 200, rewritten.text)
        self.assertEqual(rewritten.json()["content"], "重新开始写一段")
        self.assertEqual(rewritten.json()["content_status"], "extracted")

        # R3: Cross-tab folder move protected by expected_title
        moved = await self.client.patch(
            f"/api/materials/{mat_id}",
            json={"title": "新目录 / 更名后的书.txt", "expected_title": "旧目录 / notes.txt"},
        )
        self.assertEqual(moved.status_code, 200, moved.text)
        stale_rename = await self.client.patch(
            f"/api/materials/{mat_id}",
            json={"title": "旧目录 / 我改的标题.txt", "expected_title": "旧目录 / notes.txt"},
        )
        self.assertEqual(stale_rename.status_code, 409)
        final_doc = (await self.client.get(f"/api/materials/{mat_id}")).json()
        self.assertEqual(final_doc["title"], "新目录 / 更名后的书.txt")


if __name__ == "__main__":
    unittest.main()
