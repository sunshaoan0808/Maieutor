"""Opt-in M6/M7 PostgreSQL DDL check against a disposable test database only.

Run with M6_TEST_PG_DSN pointing to a SEPARATE ephemeral PostgreSQL instance.
"""
import importlib.util
import os
from pathlib import Path

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import create_async_engine
from alembic.migration import MigrationContext
from alembic.operations import Operations


@pytest.mark.asyncio
async def test_sleep_migration_postgres_temp_roundtrip():
    dsn = os.environ.get('M6_TEST_PG_DSN')
    if not dsn:
        pytest.skip('M6_TEST_PG_DSN must point to an independent temporary database')
    # Deliberately refuse any non-localhost DB or database without a test-only name.
    from sqlalchemy.engine.url import make_url
    url = make_url(dsn)
    if url.host not in {'127.0.0.1', 'localhost'} or 'test' not in (url.database or '').lower():
        pytest.fail('Refusing any non-local, non-test PostgreSQL database')
    filename = Path(__file__).parents[1] / 'alembic/versions/20261113_67_sleep_journal.py'
    spec = importlib.util.spec_from_file_location('stage5_pg_migration', filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    engine = create_async_engine(dsn)

    def exercise(conn):
        conn.exec_driver_sql('CREATE TABLE users (id INTEGER PRIMARY KEY)')
        conn.exec_driver_sql('CREATE TABLE coach_preferences (user_id INTEGER PRIMARY KEY)')
        conn.exec_driver_sql('INSERT INTO users VALUES (1),(2)')
        conn.exec_driver_sql('INSERT INTO coach_preferences VALUES (1),(2)')
        module.op = Operations(MigrationContext.configure(conn))
        module.upgrade()
        inspector = sa.inspect(conn)
        assert all(table in inspector.get_table_names() for table in ('coach_journal_entries', 'memory_sleep_runs'))
        for name in ('coach_journal_entries', 'memory_sleep_runs'):
            assert any(fk['referred_table'] == 'users' and fk.get('options', {}).get('ondelete') == 'CASCADE'
                       for fk in inspector.get_foreign_keys(name))
        conn.exec_driver_sql("INSERT INTO memory_sleep_runs (user_id,local_date,status,mode,input_fingerprint,created_memory_ids,staged_memory_ids,suppressed_fingerprints) VALUES (1,'2026-11-13','done','template','abc','[]','[]','[]')")
        try:
            with conn.begin_nested():
                conn.exec_driver_sql("INSERT INTO memory_sleep_runs (user_id,local_date,status,mode,input_fingerprint,created_memory_ids,staged_memory_ids,suppressed_fingerprints) VALUES (1,'2026-11-13','done','template','abc','[]','[]','[]')")
        except sa.exc.IntegrityError:
            pass
        else:
            pytest.fail('duplicate user/day should fail')
        conn.exec_driver_sql("INSERT INTO coach_journal_entries (user_id,local_date,body,evidence_refs,mode,sleep_run_id) VALUES (1,'2026-11-13','今天学习','[]','template',(SELECT id FROM memory_sleep_runs WHERE user_id=1))")
        conn.exec_driver_sql('DELETE FROM users WHERE id=1')
        assert conn.exec_driver_sql('SELECT COUNT(*) FROM coach_journal_entries').scalar() == 0
        assert conn.exec_driver_sql('SELECT COUNT(*) FROM memory_sleep_runs').scalar() == 0
        module.downgrade()
        assert 'memory_sleep_runs' not in sa.inspect(conn).get_table_names()

    try:
        async with engine.begin() as conn:
            await conn.run_sync(exercise)
    finally:
        await engine.dispose()
