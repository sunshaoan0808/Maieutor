"""U3 output-evaluation historical owner backfill and ambiguity rejection."""
from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from alembic import command

from app.database import _alembic_config


class EvaluationOwnerMigrationTests(unittest.TestCase):
    def _pre_u3(self, root):
        path = Path(root) / "u3_evaluations.sqlite"
        cfg = _alembic_config(f"sqlite+aiosqlite:///{path}")
        command.upgrade(cfg, "20261014_50")
        with sqlite3.connect(path) as c:
            c.execute("INSERT INTO users(username,username_key,email,hashed_password) VALUES ('A','a','a@example.com','hash')")
            c.execute("INSERT INTO users(username,username_key,email,hashed_password) VALUES ('B','b','b@example.com','hash')")
            c.execute("INSERT INTO materials(user_id,title) VALUES (1,'A material')")
            c.execute("INSERT INTO materials(user_id,title) VALUES (2,'B material')")
            c.execute("INSERT INTO goals(user_id,title) VALUES (1,'A goal')")
            c.execute("INSERT INTO goals(user_id,title) VALUES (2,'B goal')")
            c.execute("INSERT INTO tasks(goal_id,title) VALUES (1,'A task')")
            c.execute("INSERT INTO tasks(goal_id,title) VALUES (2,'B task')")
        return path,cfg

    def test_backfills_task_or_material_and_keeps_detached_history_unattributed(self):
        with tempfile.TemporaryDirectory() as d:
            path,cfg = self._pre_u3(d)
            with sqlite3.connect(path) as c:
                c.execute("INSERT INTO output_evaluations(task_id,material_id,score) VALUES (1,1,80)")
                c.execute("INSERT INTO output_evaluations(task_id,material_id,score) VALUES (NULL,2,60)")
                c.execute("INSERT INTO output_evaluations(task_id,material_id,score) VALUES (NULL,NULL,40)")
            command.upgrade(cfg, "20261014_51")
            with sqlite3.connect(path) as c:
                assert c.execute("SELECT version_num FROM alembic_version").fetchone()[0] == "20261014_51"
                rows = c.execute("SELECT user_id FROM output_evaluations ORDER BY id").fetchall()
                self.assertEqual(rows, [(1,),(2,),(None,)])

    def test_cross_user_links_cannot_auto_choose_owner(self):
        with tempfile.TemporaryDirectory() as d:
            path,cfg = self._pre_u3(d)
            with sqlite3.connect(path) as c:
                c.execute("INSERT INTO output_evaluations(task_id,material_id,score) VALUES (1,2,90)")
            with self.assertRaisesRegex(RuntimeError, "cross-user output evaluations"):
                command.upgrade(cfg, "20261014_51")
            with sqlite3.connect(path) as c:
                self.assertNotIn('user_id',[row[1] for row in c.execute("PRAGMA table_info(output_evaluations)")])
