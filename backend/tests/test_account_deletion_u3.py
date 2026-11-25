"""D4 end-to-end deletion with two users, on-disk intents and phase failures."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from sqlalchemy import event, select, text
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from app.database import Base
from app.models.material import Material, Chapter
from app.models.goal import Goal, Task
from app.models.note import Note, NoteLink
from app.models.progress import OutputEvaluation
from app.models.user import User
from app.models.memory import UserMemory
from app.models.coach import CoachPreference
from app.models.coach_persona import CoachPersona
from app.models.coach_persona_preview import CoachPersonaPreviewUsage
from app.models.coach_notice import CoachNoticeState
from app.services.coach_persona_service import ensure_preset_personas
from app.models.chat import ChatConversation, ChatTurn
from app.utils.utc import utc_now_db
from app.services.account_deletion import (
    reapply_deletions, resume_deletion, start_deletion, user_data_deletion_order,
)
from app.services.account_deletion_journal import read_latest


class DeletionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.old_dir = os.environ.get("MNEMOX_DATA_DIR")
        os.environ["MNEMOX_DATA_DIR"] = str(self.root / "data")
        (self.root / "data/uploads").mkdir(parents=True)
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{self.root}/db.sqlite",
                                          connect_args={"timeout": 30})
        @event.listens_for(self.engine.sync_engine, "connect")
        def fk_enable(connection, _):
            connection.execute("PRAGMA foreign_keys=ON")
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        self.projection = patch("app.services.account_deletion.clear_user_projections", new_callable=AsyncMock)
        self.verify = patch("app.services.account_deletion.verify_user_projections_empty", new_callable=AsyncMock)
        self.projection_mock = self.projection.start()
        self.verify_mock = self.verify.start()
        async with self.sessions.begin() as db:
            a = User(username="DeletedA", email="deleteda@example.com", hashed_password="hash")
            b = User(username="SurvivingB", email="survivingb@example.com", hashed_password="hash")
            db.add_all([a,b])
            await db.flush()
            self.a, self.b = a.id, b.id
            await ensure_preset_personas(db)
            for owner in (a, b):
                db.add(CoachNoticeState(user_id=owner.id, dependency_ack_at=utc_now_db()))
                db.add(CoachPersonaPreviewUsage(user_id=owner.id, local_date=utc_now_db().date(), fingerprint="test", calls=1))
            db.add_all([CoachPersona(id=f"voice-{user.id}", user_id=user.id, source="custom",
                name=marker, card={"identity": marker}) for user, marker in ((a, "delete-voice"), (b, "survive-voice"))])
            await db.flush()
            db.add_all([CoachPreference(user_id=a.id, persona_id=f"voice-{a.id}"),
                        CoachPreference(user_id=b.id, persona_id="calm-tutor")])
            for user, marker, count in ((a, "delete-context", 5), (b, "survive-context", 9)):
                conv = ChatConversation(user_id=user.id, title=marker)
                db.add(conv)
                await db.flush()
                db.add(UserMemory(user_id=user.id, memory_key=marker, memory_value=marker,
                    recall_count=count, last_recalled_at=utc_now_db()))
                db.add(ChatTurn(id=marker, user_id=user.id, conversation_id=conv.id,
                    request_hash="x", status="completed", updated_at=utc_now_db(),
                    context_diagnostics='{"marker":"'+marker+'"}'))
            material_a = Material(user_id=a.id, title="A", file_path=str(self.root / "data/uploads/a.pdf"))
            material_b = Material(user_id=b.id, title="B", file_path=str(self.root / "data/uploads/b.pdf"))
            db.add_all([material_a,material_b])
            await db.flush()
            chapter_a = Chapter(material_id=material_a.id, title="A chapter")
            chapter_b = Chapter(material_id=material_b.id, title="B chapter")
            goal_a = Goal(user_id=a.id, title="A goal")
            goal_b = Goal(user_id=b.id, title="B goal")
            db.add_all([chapter_a,chapter_b,goal_a,goal_b])
            await db.flush()
            task_a = Task(goal_id=goal_a.id,chapter_id=chapter_a.id,title="A task")
            task_b = Task(goal_id=goal_b.id,chapter_id=chapter_b.id,title="B task")
            db.add_all([task_a,task_b])
            await db.flush()
            db.add_all([
                OutputEvaluation(user_id=a.id,task_id=task_a.id,material_id=material_a.id,score=72),
                OutputEvaluation(user_id=b.id,task_id=task_b.id,material_id=material_b.id,score=73),
                Note(user_id=a.id,title="A note"),
                Note(user_id=b.id,title="B note"),
            ])
        (self.root/"data/uploads/a.pdf").write_bytes(b"user-A-private-bytes")
        (self.root/"data/uploads/b.pdf").write_bytes(b"user-B-private-bytes")
        image_path = self.root / "data/uploads/images" / str(self.a)
        image_path.mkdir(parents=True)
        (image_path / "a.png").write_bytes(b"private-A-image")
        export_dir = self.root / "data/exports" / str(self.a)
        export_dir.mkdir(parents=True)
        (export_dir / "export-abc.zip").write_bytes(b"private-A-export")

    async def asyncTearDown(self):
        self.projection.stop()
        self.verify.stop()
        await self.engine.dispose()
        if self.old_dir is None:
            os.environ.pop("MNEMOX_DATA_DIR", None)
        else:
            os.environ["MNEMOX_DATA_DIR"] = self.old_dir
        self.temp.cleanup()

    async def begin(self):
        item = await start_deletion(self.a, factory=self.sessions)
        return item["deletion_id"]

    async def test_child_first_delete_order_resolves_users_invites_cycle(self):
        names = [table.name for table in user_data_deletion_order()]
        self.assertNotIn("users", names)
        self.assertNotIn("invite_codes", names)
        self.assertLess(names.index("tasks"), names.index("goals"))
        self.assertLess(names.index("chapters"), names.index("materials"))
        self.assertLess(names.index("quiz_records"), names.index("questions"))

    async def test_A_deleted_everywhere_B_untouched_and_complete_only_after_verified(self):
        ident = await self.begin()
        async with self.sessions() as db:
            a = await db.get(User,self.a)
            b = await db.get(User,self.b)
            self.assertFalse(a.is_active)
            self.assertTrue(b.is_active)
        self.assertEqual(read_latest()[ident]["stage"], "disabled")
        result = await resume_deletion(ident, factory=self.sessions)
        self.assertEqual(result["status"], "completed", result)
        self.assertFalse((self.root/"data/uploads/a.pdf").exists())
        self.assertTrue((self.root/"data/uploads/b.pdf").exists())
        self.assertFalse((self.root/"data/uploads/images"/str(self.a)).exists())
        self.assertFalse((self.root/"data/exports"/str(self.a)).exists())
        async with self.sessions() as db:
            self.assertIsNone(await db.get(User,self.a))
            self.assertIsNotNone(await db.get(User,self.b))
            self.assertIsNone(await db.get(CoachNoticeState, self.a))
            self.assertIsNotNone(await db.get(CoachNoticeState, self.b))
            self.assertFalse((await db.scalars(select(CoachPersonaPreviewUsage).where(CoachPersonaPreviewUsage.user_id == self.a))).all())
            self.assertEqual(len((await db.scalars(select(CoachPersonaPreviewUsage).where(CoachPersonaPreviewUsage.user_id == self.b))).all()), 1)
            self.assertIsNone(await db.get(CoachPersona, f"voice-{self.a}"))
            self.assertIsNotNone(await db.get(CoachPersona, f"voice-{self.b}"))
            self.assertEqual((await db.get(CoachPreference, self.b)).persona_id, "calm-tutor")
            self.assertEqual(len((await db.scalars(select(CoachPersona).where(CoachPersona.source == "preset"))).all()), 3)
            self.assertEqual(len((await db.scalars(select(Material).where(Material.user_id==self.b))).all()), 1)
            self.assertFalse((await db.scalars(select(UserMemory).where(UserMemory.user_id==self.a))).all())
            surviving_memory = await db.scalar(select(UserMemory).where(UserMemory.user_id==self.b))
            self.assertEqual(surviving_memory.recall_count, 9)
            self.assertIsNotNone(surviving_memory.last_recalled_at)
            self.assertIsNone(await db.get(ChatTurn, "delete-context"))
            surviving_turn = await db.get(ChatTurn, "survive-context")
            self.assertIn("survive-context", surviving_turn.context_diagnostics)
            self.assertEqual(len((await db.scalars(select(OutputEvaluation).where(OutputEvaluation.user_id==self.b))).all()), 1)
            self.assertEqual(len((await db.scalars(select(Note).where(Note.user_id==self.b))).all()), 1)
        self.assertGreaterEqual(self.projection_mock.await_count,1)
        self.verify_mock.assert_awaited_once()
        self.assertEqual((await resume_deletion(ident, factory=self.sessions))["status"],"completed")

    async def test_projection_failure_leaves_account_disabled_and_retries(self):
        ident = await self.begin()
        self.projection_mock.side_effect = ConnectionError("mock Chroma timeout")
        blocked = await resume_deletion(ident, factory=self.sessions)
        self.assertEqual(blocked["status"],"cleanup_pending")
        self.assertEqual(read_latest()[ident]["stage"],"partial_failed")
        async with self.sessions() as db:
            self.assertFalse((await db.get(User,self.a)).is_active)
            self.assertIsNotNone(await db.get(Material,1))
        self.projection_mock.side_effect = None
        complete = await resume_deletion(ident, factory=self.sessions)
        self.assertEqual(complete["status"],"completed",complete)

    async def test_file_cleanup_failure_after_SQL_can_resume_without_user_row(self):
        ident = await self.begin()
        original = __import__("app.services.account_deletion",fromlist=["_delete_files"])._delete_files
        with patch("app.services.account_deletion._delete_files", side_effect=PermissionError("mock disk offline")):
            first = await resume_deletion(ident, factory=self.sessions)
        self.assertEqual(first["status"], "cleanup_pending")
        self.assertEqual(read_latest()[ident]["last_success_stage"], "sql_cleared")
        async with self.sessions() as db:
            self.assertIsNone(await db.get(User,self.a))
            self.assertIsNotNone(await db.get(User,self.b))
        self.assertTrue((self.root/"data/uploads/a.pdf").exists())
        result = await resume_deletion(ident, factory=self.sessions)
        self.assertEqual(result["status"], "completed",result)
        self.assertFalse((self.root/"data/uploads/a.pdf").exists())

    async def test_foreign_soft_note_link_blocks_deletion_and_keeps_both_users(self):
        async with self.sessions.begin() as db:
            foreign_task = (await db.scalars(select(Task).join(Goal).where(
                Goal.user_id == self.a
            ))).first()
            b_note = (await db.scalars(select(Note).where(Note.user_id == self.b))).first()
            db.add(NoteLink(note_id=b_note.id, link_type="task", link_id=foreign_task.id))
        identity = await self.begin()
        result = await resume_deletion(identity, factory=self.sessions)
        self.assertEqual(result["status"], "cleanup_pending", result)
        self.assertEqual(read_latest()[identity]["stage"], "partial_failed")
        async with self.sessions() as db:
            self.assertFalse((await db.get(User, self.a)).is_active)
            self.assertIsNotNone(await db.get(User, self.b))
            self.assertEqual(len((await db.scalars(select(Task))).all()), 2)
        self.assertTrue((self.root / "data/uploads/b.pdf").exists())

    async def test_reapply_after_restoring_sql_from_half_deleted_backup(self):
        import sqlite3
        snapshot = self.root / "before-partial.sqlite"
        with sqlite3.connect(self.root/"db.sqlite") as source, sqlite3.connect(snapshot) as dest:
            source.backup(dest)
        identity = await self.begin()
        with patch("app.services.account_deletion._delete_files",
                   side_effect=PermissionError("mock storage outage")):
            result = await resume_deletion(identity, factory=self.sessions)
        self.assertEqual(result["status"], "cleanup_pending")
        self.assertEqual(read_latest()[identity]["last_success_stage"], "sql_cleared")
        restored_engine = create_async_engine(f"sqlite+aiosqlite:///{snapshot}")
        restored_factory = async_sessionmaker(restored_engine, expire_on_commit=False)
        try:
            replayed = await reapply_deletions(factory=restored_factory)
            self.assertEqual(replayed[0]["status"], "completed", replayed)
            async with restored_factory() as db:
                self.assertIsNone(await db.get(User, self.a))
                self.assertIsNotNone(await db.get(User, self.b))
        finally:
            await restored_engine.dispose()

    async def test_cli_delete_and_replay_use_the_same_durable_state(self):
        from argparse import Namespace
        from app.cli import accounts
        with patch("app.cli.accounts.async_session_maker", self.sessions):
            with self.assertRaisesRegex(ValueError, "requires --yes"):
                await accounts.run(Namespace(command="delete", username="DeletedA", yes=False))
            output = await accounts.run(Namespace(command="delete", username="DeletedA", yes=True))
            self.assertIn("'status': 'completed'", output)
            again = await accounts.run(Namespace(command="reapply-deletions"))
            self.assertIn("'status': 'completed'", again)
        async with self.sessions() as db:
            self.assertIsNone(await db.get(User, self.a))
            self.assertIsNotNone(await db.get(User, self.b))

    async def test_restore_before_delete_reapply_erases_only_original_identity(self):
        import shutil
        oldbackup = self.root / "oldbackup.sqlite"
        # SQLite test fixture snapshot while A and B still exist.
        async with self.sessions() as db:
            await db.rollback()
        import sqlite3
        with sqlite3.connect(self.root/"db.sqlite") as source, sqlite3.connect(oldbackup) as destination:
            source.backup(destination)
        ident = await self.begin()
        self.assertEqual((await resume_deletion(ident,factory=self.sessions))["status"],"completed")
        # Separate temp DB from the old backup, sharing the independent journal.
        recovered = create_async_engine(f"sqlite+aiosqlite:///{oldbackup}")
        factory = async_sessionmaker(recovered,expire_on_commit=False)
        try:
            results = await reapply_deletions(factory=factory)
            self.assertEqual(results[0]["status"], "completed", results)
            async with factory() as db:
                self.assertIsNone(await db.get(User,self.a))
                self.assertIsNotNone(await db.get(User,self.b))
        finally:
            await recovered.dispose()


if __name__ == "__main__":
    unittest.main()
