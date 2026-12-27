"""Tests for POST /api/notes/import-file (single files, relative paths, ZIP archives, security guards)."""
from __future__ import annotations

import io
import tempfile
import unittest
import zipfile
from pathlib import Path

import httpx
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.auth import get_current_user
from app.database import Base, get_db
from app.models.note import Note
from app.models.user import User
from app.routers import notes as notes_router_mod


def _make_zip_bytes(entries: list[tuple[str, bytes]]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries:
            zf.writestr(name, data)
    return buf.getvalue()


class NoteFileImportTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "note_import.sqlite3"
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{self.db_path}", future=True)
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.sessionmaker = async_sessionmaker(self.engine, expire_on_commit=False)

        async with self.sessionmaker() as session:
            user = User(
                username="note_importer",
                email="note_importer@example.com",
                hashed_password="hash",
                is_active=True,
            )
            session.add(user)
            await session.flush()
            self.user = User(
                id=int(user.id),
                username=user.username,
                email=user.email,
                hashed_password=user.hashed_password,
                is_active=True,
            )
            await session.commit()

        self.app = FastAPI()
        self.app.include_router(notes_router_mod.router, prefix="/api/notes")

        async def _override_db():
            async with self.sessionmaker() as session:
                yield session

        async def _override_user():
            return self.user

        self.app.dependency_overrides[get_db] = _override_db
        self.app.dependency_overrides[get_current_user] = _override_user

    async def asyncTearDown(self):
        await self.engine.dispose()
        self.tmpdir.cleanup()

    async def test_single_markdown_import_preserves_folder_and_relative_subfolder(self):
        transport = httpx.ASGITransport(app=self.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.post(
                "/api/notes/import-file",
                files={"file": ("lecture01.md", b"# Lecture 1\n\nLinear Algebra basics", "text/markdown")},
                data={
                    "folder_path": "Math / 2026",
                    "relative_path": "Week1/Sub/lecture01.md",
                },
            )

        self.assertEqual(resp.status_code, 200, resp.text)
        payload = resp.json()
        self.assertEqual(payload["total"], 1)
        self.assertEqual(payload["skipped"], [])
        self.assertEqual(len(payload["created"]), 1)
        created = payload["created"][0]
        self.assertEqual(created["title"], "lecture01")
        self.assertEqual(created["folder_path"], "Math / 2026 / Week1 / Sub")
        self.assertEqual(created["note_type"], "general")
        self.assertIn("Linear Algebra basics", created["content"])

        async with self.sessionmaker() as session:
            rows = (await session.scalars(select(Note).where(Note.user_id == self.user.id))).all()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0].folder_path, "Math / 2026 / Week1 / Sub")
            self.assertEqual(rows[0].title, "lecture01")

    async def test_zip_import_creates_nested_folder_notes_and_ignores_macosx_and_rejects_zip_slip(self):
        zip_bytes = _make_zip_bytes(
            [
                ("Algorithms/DP/knapsack.md", "# Knapsack\nState transition.".encode("utf-8")),
                ("Algorithms/graph.txt", "BFS and DFS notes".encode("utf-8")),
                ("__MACOSX/Algorithms/._knapsack.md", b"appledouble junk"),
                ("Algorithms/.DS_Store", b"\x00\x00\x00\x01Bud1"),
                ("Algorithms/.hidden.md", b"hidden file"),
                ("../evil.md", b"should never escape"),
                ("Algorithms/../../escape.txt", b"zip slip attempt"),
                ("Algorithms/empty.md", b""),
                ("Algorithms/unsupported.exe", b"MZbinary"),
            ]
        )

        transport = httpx.ASGITransport(app=self.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.post(
                "/api/notes/import-file",
                files={"file": ("bundle.zip", zip_bytes, "application/zip")},
                data={"folder_path": "CS"},
            )

        self.assertEqual(resp.status_code, 200, resp.text)
        payload = resp.json()
        self.assertEqual(payload["total"], 2)

        by_title = {item["title"]: item for item in payload["created"]}
        self.assertEqual(set(by_title.keys()), {"knapsack", "graph"})
        self.assertEqual(by_title["knapsack"]["folder_path"], "CS / Algorithms / DP")
        self.assertIn("State transition", by_title["knapsack"]["content"])
        self.assertEqual(by_title["graph"]["folder_path"], "CS / Algorithms")
        self.assertIn("BFS and DFS notes", by_title["graph"]["content"])

        skipped_by_name = {entry["filename"]: entry["reason"] for entry in payload["skipped"]}
        # __MACOSX and .DS_Store are silently ignored
        self.assertFalse(any("__MACOSX" in name or ".DS_Store" in name for name in skipped_by_name))
        # Zip-slip entries rejected
        self.assertIn("../evil.md", skipped_by_name)
        self.assertIn("不安全路径", skipped_by_name["../evil.md"])
        self.assertIn("Algorithms/../../escape.txt", skipped_by_name)
        self.assertIn("不安全路径", skipped_by_name["Algorithms/../../escape.txt"])
        # Hidden dot-file, empty file, and unsupported extension skipped
        self.assertIn("Algorithms/.hidden.md", skipped_by_name)
        self.assertIn("Algorithms/empty.md", skipped_by_name)
        self.assertIn("Algorithms/unsupported.exe", skipped_by_name)

    async def test_empty_and_unsupported_single_files_are_gracefully_skipped(self):
        transport = httpx.ASGITransport(app=self.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            empty_resp = await client.post(
                "/api/notes/import-file",
                files={"file": ("empty.md", b"", "text/markdown")},
            )
            unsupported_resp = await client.post(
                "/api/notes/import-file",
                files={"file": ("archive.exe", b"MZ\x90\x00", "application/octet-stream")},
            )
            traversal_resp = await client.post(
                "/api/notes/import-file",
                files={"file": ("note.md", b"# Hello", "text/markdown")},
                data={"relative_path": "../../etc/passwd.md"},
            )

        self.assertEqual(empty_resp.status_code, 200)
        empty_data = empty_resp.json()
        self.assertEqual(empty_data["total"], 0)
        self.assertEqual(empty_data["created"], [])
        self.assertEqual(len(empty_data["skipped"]), 1)
        self.assertEqual(empty_data["skipped"][0]["filename"], "empty.md")

        self.assertEqual(unsupported_resp.status_code, 200)
        unsupported_data = unsupported_resp.json()
        self.assertEqual(unsupported_data["total"], 0)
        self.assertEqual(unsupported_data["created"], [])
        self.assertEqual(len(unsupported_data["skipped"]), 1)
        self.assertIn("不支持", unsupported_data["skipped"][0]["reason"])

        self.assertEqual(traversal_resp.status_code, 200)
        traversal_data = traversal_resp.json()
        self.assertEqual(traversal_data["total"], 0)
        self.assertEqual(traversal_data["created"], [])
        self.assertIn("不安全路径", traversal_data["skipped"][0]["reason"])

        async with self.sessionmaker() as session:
            rows = (await session.scalars(select(Note).where(Note.user_id == self.user.id))).all()
            self.assertEqual(rows, [])

    async def test_code_and_html_files_import_as_notes(self):
        transport = httpx.ASGITransport(app=self.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            py_resp = await client.post(
                "/api/notes/import-file",
                files={"file": ("algo.py", b"def fib(n):\n    return n if n < 2 else fib(n-1)+fib(n-2)\n", "text/x-python")},
            )
            html_resp = await client.post(
                "/api/notes/import-file",
                files={"file": ("summary.html", b"<h1>Summary</h1><p>Key takeaway</p>", "text/html")},
            )

        self.assertEqual(py_resp.status_code, 200)
        self.assertEqual(py_resp.json()["total"], 1)
        self.assertEqual(py_resp.json()["created"][0]["title"], "algo")
        self.assertIn("def fib(n):", py_resp.json()["created"][0]["content"])

        self.assertEqual(html_resp.status_code, 200)
        self.assertEqual(html_resp.json()["total"], 1)
        self.assertEqual(html_resp.json()["created"][0]["title"], "summary")
        self.assertIn("Key takeaway", html_resp.json()["created"][0]["content"])

    async def test_duplicate_note_import_is_deduplicated_even_when_renamed_or_crlf(self):
        transport = httpx.ASGITransport(app=self.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            first = await client.post(
                "/api/notes/import-file",
                files={"file": ("ch1.md", b"# Chapter 1\nKey idea\n", "text/markdown")},
                data={"folder_path": "Agent"},
            )
            second = await client.post(
                "/api/notes/import-file",
                files={"file": ("ch1-copy.md", b"  # Chapter 1\r\nKey idea  ", "text/markdown")},
                data={"folder_path": "Other"},
            )

        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.json()["total"], 1)
        self.assertEqual(first.json()["duplicates"], [])

        self.assertEqual(second.status_code, 200)
        body = second.json()
        self.assertEqual(body["total"], 0)
        self.assertEqual(body["created"], [])
        self.assertEqual(len(body["duplicates"]), 1)
        self.assertEqual(body["duplicates"][0]["title"], "ch1")
        self.assertEqual(body["duplicates"][0]["folder_path"], "Agent")

        async with self.sessionmaker() as session:
            rows = (await session.scalars(select(Note).where(Note.user_id == self.user.id))).all()
            self.assertEqual(len(rows), 1)

    async def test_zip_import_deduplicates_existing_and_intra_archive_duplicates(self):
        async with self.sessionmaker() as session:
            session.add(
                Note(
                    user_id=self.user.id,
                    title="existing_note",
                    content="# Existing\nAlready stored",
                    tags="[]",
                    note_type="general",
                    folder_path="Saved",
                )
            )
            await session.commit()

        zip_bytes = _make_zip_bytes([
            ("a/dup_of_existing.md", b"# Existing\r\nAlready stored\n"),
            ("b/fresh_one.md", b"# Fresh\nUnique insight"),
            ("c/fresh_dup_inside_zip.md", b"# Fresh\nUnique insight  "),
        ])
        transport = httpx.ASGITransport(app=self.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.post(
                "/api/notes/import-file",
                files={"file": ("notes.zip", zip_bytes, "application/zip")},
            )

        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["created"][0]["title"], "fresh_one")
        self.assertEqual(len(data["duplicates"]), 2)

        async with self.sessionmaker() as session:
            rows = (await session.scalars(select(Note).where(Note.user_id == self.user.id))).all()
            self.assertEqual(len(rows), 2)


if __name__ == "__main__":
    unittest.main()
