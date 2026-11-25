"""U2 email schema upgrades must preserve existing accounts."""
from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from alembic import command
from app.database import _alembic_config


class EmailUpgradeTests(unittest.TestCase):
    def test_existing_user_kept_unverified_pending_empty(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "preu2.sqlite3"
            cfg = _alembic_config(f"sqlite+aiosqlite:///{path}")
            command.upgrade(cfg, "20261014_49")
            with sqlite3.connect(path) as db:
                db.execute(
                    "INSERT INTO users(username, username_key, email, hashed_password) VALUES (?,?,?,?)",
                    ("OldLearner", "oldlearner", "old@example.com", "irrelevant"),
                )
            command.upgrade(cfg, "20261014_50")
            with sqlite3.connect(path) as db:
                row = db.execute("SELECT email_verified_at, pending_email FROM users WHERE username_key='oldlearner'").fetchone()
                self.assertEqual(row, (None, None))
                self.assertEqual(db.execute("SELECT version_num FROM alembic_version").fetchone()[0], "20261014_50")
                self.assertEqual(db.execute("SELECT count(*) FROM users").fetchone()[0], 1)

    def test_new_db_reaches_u2_head(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "fresh.sqlite3"
            cfg = _alembic_config(f"sqlite+aiosqlite:///{path}")
            command.upgrade(cfg, "20261014_50")
            with sqlite3.connect(path) as db:
                self.assertEqual(db.execute("SELECT version_num FROM alembic_version").fetchone()[0], "20261014_50")
                self.assertTrue({"email_verified_at", "pending_email"} <= {
                    row[1] for row in db.execute("PRAGMA table_info(users)")
                })


if __name__ == "__main__":
    unittest.main()
