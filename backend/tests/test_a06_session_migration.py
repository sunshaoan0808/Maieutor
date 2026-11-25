"""A06 SQLite migration keeps latest active session and safely closes stale history."""
from __future__ import annotations

import sqlite3
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from alembic import command
from app.database import _alembic_config
from app.utils.utc import utc_now_db


class A06SessionMigrationTests(unittest.TestCase):
    def test_legacy_multiple_active_rows_backfilled_and_unique_index_enforced(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'legacy-sessions.db'
            cfg=_alembic_config('sqlite+aiosqlite:///'+str(path))
            command.upgrade(cfg,'20261014_55')
            now=utc_now_db()
            earlier=now-timedelta(hours=2)
            latest=now-timedelta(hours=1)
            stale=now-timedelta(hours=5)
            def iso(moment):
                return moment.strftime('%Y-%m-%d %H:%M:%S.%f')
            with sqlite3.connect(path) as db:
                db.execute('PRAGMA foreign_keys=ON')
                for index in (1,2):
                    db.execute('INSERT INTO users(username,username_key,email,hashed_password) VALUES (?,?,?,?)',
                               (f'A06-{index}',f'a06-{index}',f'a06-{index}@test.invalid','hash'))
                rows=[(1,earlier),(1,latest),(2,stale)]
                for user,moment in rows:
                    db.execute('INSERT INTO study_sessions(user_id,started_at,session_type) VALUES (?,?,?)',
                               (user,iso(moment),'new_learning'))
                self.assertEqual(db.execute('SELECT COUNT(*) FROM study_sessions WHERE ended_at IS NULL').fetchone()[0],3)
            command.upgrade(cfg,'20261014_56')
            with sqlite3.connect(path) as db:
                db.execute('PRAGMA foreign_keys=ON')
                self.assertEqual(db.execute('SELECT version_num FROM alembic_version').fetchone()[0],
                                 '20261014_56')
                rows=db.execute('SELECT user_id,started_at,last_active_at,ended_at,end_reason FROM study_sessions ORDER BY id').fetchall()
                self.assertEqual(rows[0][4],'switched')
                self.assertIsNotNone(rows[0][3])
                self.assertIsNone(rows[1][3])
                self.assertIsNone(rows[1][4])
                self.assertEqual(rows[2][4],'timeout')
                self.assertEqual(rows[2][3],rows[2][2])
                self.assertEqual(db.execute('SELECT COUNT(*) FROM study_sessions WHERE ended_at IS NULL').fetchone()[0],1)
                self.assertEqual(db.execute("SELECT name FROM sqlite_master WHERE type='index' AND name='uq_study_session_active_user'").fetchone()[0],
                                 'uq_study_session_active_user')
                with self.assertRaises(sqlite3.IntegrityError):
                    db.execute('INSERT INTO study_sessions(user_id,started_at) VALUES (1,?)',(iso(now),))
            command.downgrade(cfg,'20261014_55')
            with sqlite3.connect(path) as db:
                columns={r[1] for r in db.execute('PRAGMA table_info(study_sessions)').fetchall()}
                self.assertNotIn('last_active_at',columns)
                self.assertNotIn('end_reason',columns)


if __name__=='__main__': unittest.main()
