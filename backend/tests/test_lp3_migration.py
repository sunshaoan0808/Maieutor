"""Legacy review migration is one-time, preserves genuine study and review history."""
from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from alembic import command
from app.database import _alembic_config


class Lp3ReviewBackfillMigrationTests(unittest.TestCase):
    def test_only_unstudied_new_chapter_schedules_archived_and_old_wrongs_migrated(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'legacy.db'
            cfg = _alembic_config(f"sqlite+aiosqlite:///{path}")
            command.upgrade(cfg, '20261014_52')
            with sqlite3.connect(path) as db:
                db.execute("PRAGMA foreign_keys=ON")
                db.execute("INSERT INTO users(username,username_key,email,hashed_password) VALUES ('LP3a','lp3a','a@lp3.test','hash')")
                db.execute("INSERT INTO users(username,username_key,email,hashed_password) VALUES ('LP3b','lp3b','b@lp3.test','hash')")
                db.execute("INSERT INTO materials(user_id,title) VALUES (1,'A material')")
                db.execute("INSERT INTO materials(user_id,title) VALUES (2,'B material')")
                for title in ('unread','completed_task','study_session','reviewed'):
                    db.execute("INSERT INTO chapters(material_id,title) VALUES (1,?)", (title,))
                db.execute("INSERT INTO chapters(material_id,title) VALUES (2,'B')")

                db.execute("INSERT INTO goals(user_id,title) VALUES (1,'A goal')")
                db.execute("INSERT INTO tasks(goal_id,chapter_id,title,status) VALUES (1,2,'Finished','completed')")
                db.execute("INSERT INTO tasks(goal_id,chapter_id,title,status) VALUES (1,1,'Unfinished','pending')")
                db.execute("INSERT INTO study_sessions(user_id,chapter_id,session_type) VALUES (1,3,'new_learning')")
                for chapter_id in range(1, 6):
                    db.execute("""
                        INSERT INTO review_schedule
                            (user_id,item_type,item_id,scheduled_date,interval_days,
                             ease_factor,repetitions,last_quality,status,is_archived)
                        VALUES (?,?,?,'2026-10-13 00:00:00',3,250,?,?, 'pending', FALSE)
                    """, (1 if chapter_id != 5 else 2, 'chapter', chapter_id,
                          1 if chapter_id == 4 else 0,
                          4 if chapter_id == 4 else None))
                db.execute("INSERT INTO questions(user_id,chapter_id,content) VALUES (1,2,'Q1')")
                db.execute("INSERT INTO questions(user_id,chapter_id,content) VALUES (1,2,'Q2')")
                db.execute("INSERT INTO wrong_questions(user_id,question_id,wrong_count,next_review_at) VALUES (1,1,1,'2026-10-14 00:00:00')")
                db.execute("INSERT INTO wrong_questions(user_id,question_id,wrong_count,next_review_at) VALUES (1,2,1,'2026-10-14 00:00:00')")
                db.execute("""INSERT INTO review_schedule
                    (user_id,item_type,item_id,scheduled_date,interval_days,ease_factor,repetitions,status,is_archived)
                    VALUES (1,'question',2,'2026-10-14 00:00:00',1,250,1,'pending',FALSE)""")
            command.upgrade(cfg, '20261014_53')
            with sqlite3.connect(path) as db:
                self.assertEqual(db.execute("SELECT version_num FROM alembic_version").fetchone()[0],
                                 '20261014_53')
                chapters = db.execute(
                    "SELECT item_id,is_archived FROM review_schedule WHERE item_type='chapter' ORDER BY item_id"
                ).fetchall()
                self.assertEqual(chapters, [(1,1),(2,0),(3,0),(4,0),(5,1)])
                # B's own unstudied chapter archived, never confused with A.
                questions = db.execute(
                    "SELECT item_id, repetitions FROM review_schedule WHERE item_type='question' ORDER BY item_id"
                ).fetchall()
                self.assertEqual(questions, [(1,0),(2,1)])
                self.assertEqual(db.execute(
                    "SELECT COUNT(*) FROM review_schedule WHERE item_type='question'"
                ).fetchone()[0], 2)


if __name__ == '__main__':
    unittest.main()
