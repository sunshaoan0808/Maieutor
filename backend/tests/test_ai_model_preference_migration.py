"""Verify that old per-connection limits are preserved for the original model."""
import importlib.util
import unittest
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, text

PATH = Path(__file__).resolve().parents[1] / 'alembic' / 'versions' / '20261122_80_ai_model_preferences.py'
spec = importlib.util.spec_from_file_location('model_preference_migration', PATH)
migration = importlib.util.module_from_spec(spec)
spec.loader.exec_module(migration)


class ModelMigrationTests(unittest.TestCase):
    def test_migration_moves_limits_without_overwriting_other_models(self):
        engine = create_engine('sqlite+pysqlite:///:memory:')
        with engine.begin() as conn:
            conn.exec_driver_sql('CREATE TABLE users (id INTEGER PRIMARY KEY)')
            conn.exec_driver_sql('''CREATE TABLE ai_provider_settings (
                id INTEGER PRIMARY KEY, user_id INTEGER, provider_name VARCHAR(50),
                model VARCHAR(100), max_context_tokens INTEGER, max_output_tokens INTEGER
            )''')
            conn.execute(text("INSERT INTO users(id) VALUES (1)"))
            conn.execute(text("INSERT INTO ai_provider_settings VALUES (1,1,'gateway','gpt-a',500000,128000)"))
            with Operations.context(MigrationContext.configure(conn)):
                migration.upgrade()
            old = conn.execute(text('SELECT max_context_tokens,max_output_tokens FROM ai_provider_settings')).one()
            self.assertEqual(old, (500000, 128000))
            limits = conn.execute(text("SELECT model,max_context_tokens,max_output_tokens FROM ai_model_preferences")).one()
            self.assertEqual(limits, ('gpt-a', 500000, 128000))
            conn.execute(text("INSERT INTO ai_model_preferences(user_id,provider_name,model,max_context_tokens,max_output_tokens) VALUES(1,'gateway','gpt-b',64000,16000)"))
            self.assertEqual(conn.execute(text('SELECT COUNT(*) FROM ai_model_preferences')).scalar_one(), 2)
            with Operations.context(MigrationContext.configure(conn)):
                migration.downgrade()
            restored = conn.execute(text('SELECT max_context_tokens,max_output_tokens FROM ai_provider_settings')).one()
            self.assertEqual(restored, (500000, 128000))
        engine.dispose()


if __name__ == '__main__':
    unittest.main()
