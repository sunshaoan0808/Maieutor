"""Regression guard for upgrading existing U1 deployments without surprise admins."""
from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from alembic import command

from app.database import _alembic_config


class AccountMigrationTests(unittest.TestCase):
    def test_existing_users_backfill_and_not_promoted(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "users.sqlite3"
            config = _alembic_config(f"sqlite+aiosqlite:///{path}")
            command.upgrade(config, "20261013_48")
            with sqlite3.connect(path) as db:
                db.execute("INSERT INTO users (username,email,hashed_password) VALUES (?,?,?)",
                           ("PersonX", "PERSONX@EXAMPLE.COM", "legacy-password-hash"))
            command.upgrade(config, "20261014_49")
            with sqlite3.connect(path) as db:
                user = db.execute("SELECT username_key,email,is_admin FROM users WHERE username='PersonX'").fetchone()
                self.assertEqual(user, ("personx", "personx@example.com", 0))
                self.assertEqual(db.execute("SELECT version_num FROM alembic_version").fetchone()[0], "20261014_49")
                self.assertEqual(db.execute("SELECT count(*) FROM account_events").fetchone()[0], 0)

    def test_existing_casefold_duplicates_fail_before_schema_mutation(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "dupes.sqlite3"
            config = _alembic_config(f"sqlite+aiosqlite:///{path}")
            command.upgrade(config, "20261013_48")
            with sqlite3.connect(path) as db:
                db.execute("INSERT INTO users (username,email,hashed_password) VALUES (?,?,?)",
                           ("Echo", "one@example.com", "legacy"))
                db.execute("INSERT INTO users (username,email,hashed_password) VALUES (?,?,?)",
                           ("echo", "two@example.com", "legacy"))
            with self.assertRaisesRegex(RuntimeError, "conflicting user IDs"):
                command.upgrade(config, "20261014_49")
            with sqlite3.connect(path) as db:
                cols = [row[1] for row in db.execute("PRAGMA table_info(users)")]
                self.assertNotIn("username_key", cols)
                tables = [row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")]
                self.assertNotIn("invite_codes", tables)


if __name__ == "__main__":
    unittest.main()
