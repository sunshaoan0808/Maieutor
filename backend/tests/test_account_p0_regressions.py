"""Packaged startup, cross-platform journal locks and polymorphic ownership."""
import builtins
import importlib.util
import os
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch

from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.config import settings
from app.database import Base
from app.models.chat import ChatConversation
from app.models.goal import Goal, Task
from app.models.material import Material, Chapter
from app.models.note import Note, NoteLink
from app.models.pomodoro import Pomodoro
from app.models.question import Question, WrongQuestion, ReviewSchedule
from app.models.session import StudySession
from app.models.user import User
from app.routers.notes import NoteLinkIn, _ensure_owned_note_links
from app.services import account_deletion_journal as journal
from app.services.account_data_graph import NOTE_LINK_PARENT_TABLES, OwnershipError, audit_ownership
from app.services.account_deletion import _check_reverse_soft_links, _per_user_lock, start_deletion, resume_deletion


class PlatformLockTests(unittest.TestCase):
    def test_modules_import_without_fcntl(self):
        original_import = builtins.__import__

        def without_fcntl(name, *args, **kwargs):
            if name == "fcntl":
                raise ModuleNotFoundError(name)
            return original_import(name, *args, **kwargs)

        for name in ("account_deletion_journal", "account_deletion"):
            path = Path(journal.__file__).with_name(name + ".py")
            spec = importlib.util.spec_from_file_location("_platform_test_" + name, path)
            module = importlib.util.module_from_spec(spec)
            with patch("builtins.__import__", side_effect=without_fcntl):
                spec.loader.exec_module(module)

    def test_windows_locks_same_byte_after_reads_and_appends(self):
        windows = Mock(LK_LOCK=1, LK_UNLCK=0)
        with tempfile.TemporaryFile() as file, patch.object(journal, "fcntl", None), patch.object(journal, "msvcrt", windows):
            positions = []
            windows.locking.side_effect = lambda fd, mode, size: positions.append((file.tell(), mode, size))
            journal.lock_fd(file.fileno(), shared=True)
            file.write(b"journal content\n")
            file.flush()
            journal.unlock_fd(file.fileno())
            self.assertEqual(positions, [(0, 1, 1), (0, 0, 1)])

    def test_windows_journal_roundtrip_without_posix_permissions_or_directory_fsync(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "journal.jsonl"
            windows = Mock(LK_LOCK=1, LK_UNLCK=0)
            with patch.object(journal, "journal_path", return_value=path), patch.object(journal, "fcntl", None), patch.object(journal, "msvcrt", windows):
                # Build the Path before changing os.name (pathlib uses it).
                path.touch(mode=0o666)
                os.chmod(path, 0o666)
                with patch.object(journal.os, "name", "nt"), patch.object(journal.os, "O_NOFOLLOW", 0), patch.object(journal.os, "O_DIRECTORY", 0):
                    item = dict(deletion_id="a" * 32, user_id=1, account_created_at="2026-01-01Z", stage="intent")
                    journal.append_stage(item)
                    self.assertEqual(journal.read_latest()[item["deletion_id"]]["stage"], "intent")
                self.assertEqual(windows.locking.call_count, 4)

    def test_no_lock_backend_fails_closed(self):
        with patch.object(journal, "fcntl", None), patch.object(journal, "msvcrt", None):
            with self.assertRaises(journal.DeletionJournalError):
                journal.lock_fd(123)

    def test_posix_lock_modes_unchanged(self):
        posix = Mock(LOCK_SH=1, LOCK_EX=2, LOCK_UN=8)
        with patch.object(journal, "fcntl", posix):
            journal.lock_fd(123)
            journal.lock_fd(123, shared=True)
            journal.unlock_fd(123)
        self.assertEqual([call.args for call in posix.flock.call_args_list], [(123, 2), (123, 1), (123, 8)])

    @unittest.skipIf(os.name == "nt", "POSIX permission and directory durability checks")
    def test_posix_permissions_symlinks_and_directory_fsync_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "journal.jsonl"
            with patch.object(journal, "journal_path", return_value=path):
                path.touch(mode=0o600)
                os.chmod(path, 0o644)
                with self.assertRaisesRegex(journal.DeletionJournalError, "group/world"):
                    journal._open_fd(create=False)
                path.unlink()
                path.symlink_to(Path(tmp) / "other")
                with self.assertRaisesRegex(journal.DeletionJournalError, "symlink"):
                    journal._open_fd(create=True)
                with patch.object(journal.os, "open", return_value=123) as opened, patch.object(
                    journal.os, "fsync"
                ) as fsync, patch.object(journal.os, "close") as closed:
                    journal._fsync_parent_directory()
                    opened.assert_called_once_with(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
                    fsync.assert_called_once_with(123)
                    closed.assert_called_once_with(123)


class PackagedRootTests(unittest.TestCase):
    def test_real_main_root_html_only_when_frontend_registered(self):
        main_path = Path(journal.__file__).parents[1] / "main.py"
        with tempfile.TemporaryDirectory() as tmp:
            dist = Path(tmp)
            (dist / "index.html").write_text('<html><div id="packaged-root"></div></html>')
            for enabled, exists in ((False, True), (True, True), (True, False)):
                with self.subTest(enabled=enabled, exists=exists):
                    if not exists:
                        (dist / "index.html").unlink()
                    with patch.object(settings, "SERVE_FRONTEND", enabled), patch.object(settings, "FRONTEND_DIST_DIR", tmp), patch.object(settings, "MCP_ENABLED", False):
                        namespace = runpy.run_path(str(main_path))
                    client = TestClient(namespace["app"])
                    try:
                        response = client.get("/")
                        self.assertEqual(response.status_code, 200)
                        if enabled and exists:
                            self.assertIn("text/html", response.headers["content-type"])
                            self.assertIn("packaged-root", response.text)
                        else:
                            self.assertEqual(response.json(), {
                                "message": "Maieutor API", "version": settings.APP_VERSION, "docs": "/docs",
                            })
                    finally:
                        client.close()


class NoteLinkOwnershipTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.sessions.begin() as db:
            db.add_all([User(id=i, username=f"owner{i}", email=f"owner{i}@test.com", hashed_password="hash") for i in (1, 2)])
            await db.flush()
            db.add_all([Material(id=1, user_id=1, title="material"), Goal(id=1, user_id=1, title="goal"),
                        ChatConversation(id=1, user_id=1, title="chat"), StudySession(id=1, user_id=1),
                        Pomodoro(id=1, user_id=1), ReviewSchedule(id=1, user_id=1),
                        Note(id=1, user_id=1), Note(id=2, user_id=2)])
            await db.flush()
            db.add_all([Chapter(id=1, material_id=1, title="chapter"), Task(id=1, goal_id=1, title="task")])
            await db.flush()
            db.add(Question(id=1, user_id=1, chapter_id=1, content="question"))
            await db.flush()
            db.add(WrongQuestion(id=1, user_id=1, question_id=1))

    async def asyncTearDown(self):
        await self.engine.dispose()

    async def test_all_nine_types_router_audit_and_reverse_deletion_guard(self):
        async with self.sessions.begin() as db:
            for link_type, table_name in NOTE_LINK_PARENT_TABLES.items():
                with self.subTest(link_type=link_type):
                    self.assertIn(table_name, Base.metadata.tables)
                    link = NoteLinkIn(link_type=link_type, link_id=1)
                    await _ensure_owned_note_links(db, 1, [link])
                    with self.assertRaises(HTTPException) as error:
                        await _ensure_owned_note_links(db, 2, [link])
                    self.assertEqual(error.exception.status_code, 404)
                    db.add(NoteLink(note_id=1, link_type=link_type, link_id=1))
                    await db.flush()
                    await audit_ownership(db, 1)
                    await _check_reverse_soft_links(db, 1)
                    await db.execute(delete(NoteLink))
                    db.add(NoteLink(note_id=2, link_type=link_type, link_id=1))
                    await db.flush()
                    with self.assertRaises(OwnershipError):
                        await audit_ownership(db, 2)
                    with self.assertRaises(OwnershipError):
                        await _check_reverse_soft_links(db, 1)
                    await db.execute(delete(NoteLink))

    async def test_dangling_and_unknown_types_remain_fail_closed(self):
        async with self.sessions.begin() as db:
            for link_type, link_id in [(kind, 999) for kind in NOTE_LINK_PARENT_TABLES] + [("unknown", 1)]:
                with self.subTest(link_type=link_type):
                    db.add(NoteLink(note_id=1, link_type=link_type, link_id=link_id))
                    await db.flush()
                    with self.assertRaises(OwnershipError):
                        await audit_ownership(db, 1)
                    await db.execute(delete(NoteLink))

    async def test_all_legal_links_allow_complete_account_deletion(self):
        async with self.sessions.begin() as db:
            db.add_all([NoteLink(note_id=1, link_type=kind, link_id=1) for kind in NOTE_LINK_PARENT_TABLES])
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"MNEMOX_DATA_DIR": tmp}), patch(
            "app.services.account_deletion.clear_user_projections", new_callable=AsyncMock
        ), patch("app.services.account_deletion.verify_user_projections_empty", new_callable=AsyncMock):
            job = await start_deletion(1, factory=self.sessions)
            result = await resume_deletion(job["deletion_id"], factory=self.sessions)
            self.assertEqual(result["status"], "completed", result)
        async with self.sessions() as db:
            self.assertIsNone(await db.get(User, 1))
            self.assertIsNotNone(await db.get(User, 2))

    async def test_per_user_lock_uses_windows_backend_and_closes_on_failure(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"MNEMOX_DATA_DIR": tmp}), patch.object(
            journal, "fcntl", None
        ), patch.object(journal, "msvcrt", Mock(LK_LOCK=1, LK_UNLCK=0)) as windows, patch.object(os, "O_NOFOLLOW", 0):
            async with _per_user_lock(1):
                self.assertEqual(windows.locking.call_count, 1)
            self.assertEqual([call.args[1:] for call in windows.locking.call_args_list], [(1, 1), (0, 1)])
            with patch("app.services.account_deletion.lock_fd", side_effect=OSError("lock failure")), patch(
                "app.services.account_deletion.unlock_fd"
            ) as unlock, patch("app.services.account_deletion.os.close", wraps=os.close) as close:
                with self.assertRaisesRegex(OSError, "lock failure"):
                    async with _per_user_lock(1):
                        self.fail("failed acquisition must not enter critical section")
                unlock.assert_not_called()
                close.assert_called_once()
