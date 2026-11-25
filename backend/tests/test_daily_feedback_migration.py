"""Migration 59 against an isolated SQLite schema, including reversible defaults."""
import importlib.util
from pathlib import Path
import unittest

from alembic.migration import MigrationContext
from alembic.operations import Operations
import sqlalchemy as sa


class DailyFeedbackMigrationTests(unittest.TestCase):
    def test_upgrade_defaults_unique_claim_and_downgrade(self):
        path = Path(__file__).parents[1] / "alembic/versions/20261015_59_daily_feedback.py"
        spec = importlib.util.spec_from_file_location("daily_feedback_migration", path)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        self.assertEqual(migration.down_revision, "20261015_58")
        engine = sa.create_engine("sqlite:///:memory:")
        with engine.begin() as connection:
            connection.execute(sa.text("CREATE TABLE users (id INTEGER PRIMARY KEY)"))
            connection.execute(sa.text("INSERT INTO users VALUES (1)"))
            connection.execute(sa.text("CREATE TABLE coach_preferences (user_id INTEGER PRIMARY KEY, proactive_enabled BOOLEAN NOT NULL DEFAULT 0)"))
            connection.execute(sa.text("INSERT INTO coach_preferences(user_id) VALUES (1)"))
            migration.op = Operations(MigrationContext.configure(connection))
            migration.upgrade()
            row = connection.execute(sa.text("SELECT review_reminder_enabled, review_reminder_time, proactive_enabled FROM coach_preferences")).one()
            self.assertEqual(tuple(row), (1, "20:00", 0))
            connection.execute(sa.text("INSERT INTO day_completion_acks(user_id, local_day) VALUES(1, '2026-10-15')"))
            with self.assertRaises(sa.exc.IntegrityError):
                connection.execute(sa.text("INSERT INTO day_completion_acks(user_id, local_day) VALUES(1, '2026-10-15')"))
            migration.downgrade()
            self.assertNotIn("day_completion_acks", sa.inspect(connection).get_table_names())
            self.assertEqual([row["name"] for row in sa.inspect(connection).get_columns("coach_preferences")], ["user_id", "proactive_enabled"])
        engine.dispose()
