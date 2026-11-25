"""A02 migration backfill, orphan contract, constraints and rollback."""
import contextlib
import io
import sqlite3
import tempfile
import unittest
from pathlib import Path
from alembic import command
from app.database import _alembic_config


class EvaluationMigrationTests(unittest.TestCase):
    def previous(self, directory):
        path = Path(directory) / "a02-migration.sqlite"
        config = _alembic_config(f"sqlite+aiosqlite:///{path}")
        command.upgrade(config, "20261014_56")
        with sqlite3.connect(path) as connection:
            connection.execute("INSERT INTO users(username,username_key,email,hashed_password) VALUES ('A','a','a@example.com','hash')")
            connection.execute("INSERT INTO users(username,username_key,email,hashed_password) VALUES ('B','b','b@example.com','hash')")
            connection.execute("INSERT INTO materials(user_id,title) VALUES (1,'A material')")
            connection.execute("INSERT INTO materials(user_id,title) VALUES (2,'B material')")
            connection.execute("INSERT INTO goals(user_id,title) VALUES (1,'A goal')")
            connection.execute("INSERT INTO tasks(goal_id,title) VALUES (1,'A task')")
        return path, config

    def test_backfill_nullable_history_orphan_cleanup_and_unique_attempt(self):
        with tempfile.TemporaryDirectory() as directory:
            path, config = self.previous(directory)
            with sqlite3.connect(path) as connection:
                connection.execute("INSERT INTO output_evaluations(task_id,material_id,score) VALUES (1,1,85)")
                connection.execute("INSERT INTO output_evaluations(material_id,score) VALUES (2,70)")
                connection.execute("INSERT INTO output_evaluations(score) VALUES (40)")
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                command.upgrade(config, "20261015_57")
            self.assertIn("removed 1 orphan", output.getvalue())
            with sqlite3.connect(path) as connection:
                rows = connection.execute("SELECT user_id,passed,output_text FROM output_evaluations ORDER BY id").fetchall()
                self.assertEqual(rows, [(1,1,None), (2,0,None)])
                self.assertEqual(next(r for r in connection.execute("PRAGMA table_info(output_evaluations)") if r[1] == "user_id")[3], 1)
                connection.execute("INSERT INTO output_evaluations(user_id,attempt_id) VALUES (1,'attempt')")
                with self.assertRaises(sqlite3.IntegrityError):
                    connection.execute("INSERT INTO output_evaluations(user_id,attempt_id) VALUES (1,'attempt')")
                connection.execute("INSERT INTO output_evaluations(user_id,attempt_id) VALUES (2,'attempt')")
                self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])
            command.downgrade(config, "20261014_56")
            with sqlite3.connect(path) as connection:
                self.assertNotIn("attempt_id", [r[1] for r in connection.execute("PRAGMA table_info(output_evaluations)")])

    def test_conflicting_parent_owner_aborts_before_any_cleanup(self):
        with tempfile.TemporaryDirectory() as directory:
            path, config = self.previous(directory)
            with sqlite3.connect(path) as connection:
                connection.execute("INSERT INTO output_evaluations(task_id,material_id,score) VALUES (1,2,85)")
                connection.execute("INSERT INTO output_evaluations(score) VALUES (40)")
            with self.assertRaisesRegex(RuntimeError, "cross-user output evaluations"):
                command.upgrade(config, "20261015_57")
            with sqlite3.connect(path) as connection:
                self.assertEqual(connection.execute("SELECT count(*) FROM output_evaluations").fetchone()[0], 2)
                self.assertNotIn("attempt_id", [r[1] for r in connection.execute("PRAGMA table_info(output_evaluations)")])
