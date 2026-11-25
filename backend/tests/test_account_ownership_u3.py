"""U3 metadata and per-user ownership guards (the gate before destructive APIs)."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import app.models  # noqa
from sqlalchemy import inspect, text, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
from app.models.user import User
from app.models.goal import Goal, Task
from app.models.material import Material, Chapter
from app.models.note import Note, NoteLink
from app.models.progress import OutputEvaluation
from app.services.account_data_graph import (
    Classification, OwnershipError, audit_ownership, audit_schema,
    classification_map, owner_predicate, ownership_counts,
    redact_export_json, secret_columns_without_policy,
)


class OwnershipSchemaTests(unittest.TestCase):
    def test_every_table_is_classified(self):
        classes = audit_schema()
        self.assertEqual(set(classes), set(Base.metadata.tables))
        self.assertEqual(classes['users'].kind, 'special')
        self.assertEqual(classes['account_events'].kind, 'special')
        self.assertEqual(classes['review_schedule_merge_audit'].kind, 'special')
        self.assertEqual(classes['tasks'].kind, 'owned')
        self.assertTrue(any('goal_id -> goals' in x for x in classes['tasks'].ownership_path))
        self.assertEqual(classes['system_settings'].kind, 'global')
        self.assertEqual(classes['invite_codes'].kind, 'global')
        with self.assertRaisesRegex(OwnershipError, 'Unclassified physical tables'):
            audit_schema(set(Base.metadata.tables) | {'forgotten_legacy_table'})
        with self.assertRaisesRegex(OwnershipError, 'Unclassified ownership'):
            from sqlalchemy import Table, Column, Integer, MetaData
            # The test does not mutate the global registry permanently.
            temp = Table('unknown_user_table', Base.metadata, Column('id', Integer, primary_key=True))
            try:
                audit_schema()
            finally:
                Base.metadata.remove(temp)

    def test_every_secret_column_has_an_export_policy(self):
        self.assertEqual(secret_columns_without_policy(), [])
        self.assertEqual(
            redact_export_json({
                'outer': {'api_key': 'sk-secret', 'items': [{'authorization': 'Bearer private'}]},
                'exercise': 'This is a user answer',
            }),
            {'outer': {'api_key': '***', 'items': [{'authorization': '***'}]},
             'exercise': 'This is a user answer'},
        )


class OwnerScopedTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.engine = create_async_engine(f'sqlite+aiosqlite:///{Path(self.temp.name) / "owner.db"}')
        async with self.engine.begin() as db:
            await db.run_sync(Base.metadata.create_all)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)

    async def asyncTearDown(self):
        await self.engine.dispose()
        self.temp.cleanup()

    async def seed(self):
        async with self.factory.begin() as db:
            a = User(username='learner_A', email='la@example.com', hashed_password='hash')
            b = User(username='learner_B', email='lb@example.com', hashed_password='hash')
            db.add_all([a,b])
            await db.flush()
            mat_a = Material(user_id=a.id, title='my A')
            mat_b = Material(user_id=b.id, title='my B')
            db.add_all([mat_a, mat_b])
            await db.flush()
            chapter_a = Chapter(material_id=mat_a.id, title='part A')
            chapter_b = Chapter(material_id=mat_b.id, title='part B')
            goal_a = Goal(user_id=a.id, title='goal A')
            goal_b = Goal(user_id=b.id, title='goal B')
            db.add_all([chapter_a, chapter_b, goal_a, goal_b])
            await db.flush()
            task_a = Task(goal_id=goal_a.id, chapter_id=chapter_a.id, title='A task')
            task_b = Task(goal_id=goal_b.id, chapter_id=chapter_b.id, title='B task')
            db.add_all([task_a, task_b])
            await db.flush()
            note_a = Note(user_id=a.id, title='A note')
            note_b = Note(user_id=b.id, title='B note')
            db.add_all([note_a,note_b])
            await db.flush()
            db.add_all([
                NoteLink(note_id=note_a.id, link_type='task', link_id=task_a.id),
                NoteLink(note_id=note_b.id, link_type='task', link_id=task_b.id),
                OutputEvaluation(user_id=a.id, task_id=task_a.id, material_id=mat_a.id, score=80),
                OutputEvaluation(user_id=b.id, task_id=task_b.id, material_id=mat_b.id, score=20),
            ])
            # Snapshot belongs to A even when the kept row is gone.
            await db.execute(text("""
                INSERT INTO review_schedule_merge_audit (original_id,kept_id,snapshot)
                VALUES (91001,91000,:snapshot)
            """), {'snapshot': '{"user_id": 1, "item_type": "chapter", "item_id": 4}'})
            return a.id, b.id, task_a.id, chapter_b.id, note_a.id

    async def test_owner_isolation_counts_and_no_ambiguity(self):
        a,b,_,_,_ = await self.seed()
        async with self.factory() as db:
            report = await audit_ownership(db,a)
            self.assertEqual(report['tasks']['rows_for_user'], 1)
            self.assertEqual(report['notes']['rows_for_user'], 1)
            self.assertEqual(report['output_evaluations']['rows_for_user'], 1)
            self.assertEqual(report['review_schedule_merge_audit']['rows_for_user'], 1)
            others = await ownership_counts(db,b)
            self.assertEqual(others['tasks'],1)
            self.assertEqual(others['output_evaluations'],1)

    async def test_cross_user_chapter_reference_fails_closed(self):
        a,b,task_a,chapter_b,_ = await self.seed()
        async with self.factory.begin() as db:
            await db.execute(text("UPDATE tasks SET chapter_id=:cid WHERE id=:tid"),
                             {'cid':chapter_b,'tid':task_a})
        async with self.factory() as db:
            with self.assertRaisesRegex(OwnershipError, 'tasks: .*chapter_id'):
                await audit_ownership(db,a)

    async def test_other_user_row_pointing_to_target_is_not_attributed_to_target(self):
        a,b,task_a,chapter_b,_ = await self.seed()
        async with self.factory.begin() as db:
            await db.execute(text(
                "UPDATE output_evaluations SET task_id=:id WHERE user_id=:other"
            ), {"id": task_a, "other": b})
        async with self.factory() as db:
            with self.assertRaisesRegex(OwnershipError, "direct user_id disagrees"):
                await audit_ownership(db,a)

    async def test_polymorphic_link_reference_is_verified(self):
        a,b,task_a,chapter_b,note_a = await self.seed()
        async with self.factory.begin() as db:
            await db.execute(text(
                "UPDATE note_links SET link_type='chapter',link_id=:foreign WHERE note_id=:note"),
                {'foreign':chapter_b,'note':note_a})
        async with self.factory() as db:
            with self.assertRaisesRegex(OwnershipError, 'note_links: .*polymorphic chapter'):
                await audit_ownership(db,a)

    async def test_ownerless_evaluation_is_rejected_before_write(self):
        # Revision 57 cleans documented legacy orphans before enforcing NOT NULL.
        # New attempts cannot reach the deletion guard without an owner anymore.
        await self.seed()
        with self.assertRaisesRegex(ValueError, 'OutputEvaluation.user_id is required'):
            async with self.factory.begin() as db:
                db.add(OutputEvaluation(task_id=None, material_id=None, user_id=None, score=43))

    async def test_feedback_rows_follow_owner_and_reject_cross_user_chapter(self):
        from datetime import date
        from app.models.chapter_quiz import ChapterQuizAttempt
        from app.models.daily_feedback import DayCompletionAck
        a,b,task_a,chapter_b,_ = await self.seed()
        async with self.factory.begin() as db:
            chapter_a = await db.scalar(select(Task.chapter_id).where(Task.id == task_a))
            db.add_all([
                ChapterQuizAttempt(user_id=a, chapter_id=chapter_a, attempt_id='owned-attempt'),
                DayCompletionAck(user_id=a, local_day=date(2026, 10, 15)),
                DayCompletionAck(user_id=b, local_day=date(2026, 10, 15)),
            ])
        async with self.factory() as db:
            report = await audit_ownership(db, a)
            self.assertEqual(report['chapter_quiz_attempts']['rows_for_user'], 1)
            self.assertEqual(report['day_completion_acks']['rows_for_user'], 1)
            self.assertEqual((await ownership_counts(db, b))['chapter_quiz_attempts'], 0)
        async with self.factory.begin() as db:
            await db.execute(text('UPDATE chapter_quiz_attempts SET chapter_id=:cid WHERE user_id=:uid'),
                             {'cid': chapter_b, 'uid': a})
        async with self.factory() as db:
            with self.assertRaisesRegex(OwnershipError, 'chapter_quiz_attempts: .*chapter_id'):
                await audit_ownership(db, a)

    async def test_review_merge_missing_owner_blocks_cleanup(self):
        a,b,task_a,chapter_b,_ = await self.seed()
        async with self.factory.begin() as db:
            await db.execute(text("""
                INSERT INTO review_schedule_merge_audit (original_id,kept_id,snapshot)
                VALUES (99999,99998,:snapshot)
            """), {'snapshot': '{"item_type":"chapter"}'})
        async with self.factory() as db:
            with self.assertRaisesRegex(OwnershipError, 'missing snapshot.user_id'):
                await audit_ownership(db,a)


if __name__ == '__main__':
    unittest.main()
