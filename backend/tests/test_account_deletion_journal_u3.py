"""D4 fsynced recovery checkpoints must survive SQL restore and reject tampering."""
from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
from app.models.user import User
from app.services.account_deletion_journal import (
    DeletionJournalError, account_identity, append_stage,
    assert_no_restored_accounts, journal_path, read_latest,
)


def intent(user_id=12, created_at="2026-10-10T12:00:00Z"):
    return {
        "deletion_id": uuid.uuid4().hex, "user_id": user_id,
        "account_created_at": created_at,
        "stage": "intent", "attempts": 0, "file_paths": [],
    }


class DurableJournalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.patch = patch.dict(os.environ, {"MNEMOX_DATA_DIR": self.temp.name})
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.temp.cleanup()

    def test_intent_written_on_disk_and_stages_survive_reopen(self):
        first = intent()
        append_stage(first)
        self.assertTrue(journal_path().is_file())
        self.assertEqual(journal_path().stat().st_mode & 0o077, 0)
        self.assertEqual(read_latest()[first["deletion_id"]]["stage"], "intent")
        follow = dict(first, stage="disabled", last_success_stage="disabled", attempts=1)
        append_stage(follow)
        final = read_latest()
        self.assertEqual(final[first["deletion_id"]]["stage"], "disabled")
        self.assertEqual(len(journal_path().read_text().splitlines()), 2)
        self.assertNotIn('password', journal_path().read_text())

    def test_corrupt_last_record_is_fail_closed_not_skipped(self):
        item = intent()
        append_stage(item)
        with journal_path().open("ab") as out:
            out.write(b'{"deletion_id": "truncated')
        with self.assertRaisesRegex(DeletionJournalError, "truncated"):
            read_latest()
        with self.assertRaisesRegex(DeletionJournalError, "truncated"):
            append_stage(dict(item, stage="disabled"))

    def test_reusing_identity_or_unsafe_file_path_is_rejected(self):
        item = intent()
        append_stage(item)
        with self.assertRaisesRegex(DeletionJournalError, "identity mismatch"):
            append_stage(dict(item, account_created_at="2030-01-01T00:00:00Z", stage="disabled"))
        with self.assertRaisesRegex(DeletionJournalError, "unsafe material path"):
            append_stage(dict(item, stage="files_collected", file_paths=["../user-B/private.pdf"]))


class PreventResurrectionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.patch = patch.dict(os.environ, {"MNEMOX_DATA_DIR": self.temp.name})
        self.patch.start()
        self.dbpath = Path(self.temp.name) / "oldbackup.sqlite3"
        self.engine = create_async_engine(f'sqlite+aiosqlite:///{self.dbpath}')
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.sessions.begin() as db:
            user = User(username="oldbackup", email="oldbackup@example.com", hashed_password="hash")
            other = User(username="keep", email="keep@example.com", hashed_password="hash")
            db.add_all([user, other])
        async with self.sessions() as db:
            self.user = (await db.get(User, 1))
            self.created = account_identity(self.user)

    async def asyncTearDown(self):
        await self.engine.dispose()
        self.patch.stop()
        self.temp.cleanup()

    async def test_restored_account_fails_startup_before_writes(self):
        item = intent(user_id=self.user.id, created_at=self.created)
        append_stage(item)
        async with self.sessions() as db:
            with self.assertRaisesRegex(DeletionJournalError, "reapply-deletions"):
                await assert_no_restored_accounts(db)
        # A reused INTEGER user ID with DIFFERENT creation date must not match.
        append_stage(dict(item, stage="disabled"))
        async with self.sessions.begin() as db:
            user = await db.get(User, self.user.id)
            user.created_at = user.created_at.replace(year=user.created_at.year - 1)
        async with self.sessions() as db:
            await assert_no_restored_accounts(db)
