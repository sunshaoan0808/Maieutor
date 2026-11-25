"""Real SQLite upgrade/downgrade for preview budgets and notice leases."""
import importlib.util
from pathlib import Path
from alembic.migration import MigrationContext
from alembic.operations import Operations
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import create_async_engine

@pytest.mark.asyncio
async def test_step8_owned_metadata_migrations_roundtrip():
    migrations=[]
    for filename in ("20261111_64_persona_preview_usage.py","20261111_65_coach_notices.py"):
        spec=importlib.util.spec_from_file_location(filename,Path(__file__).parents[1]/"alembic/versions"/filename)
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);migrations.append(module)
    engine=create_async_engine("sqlite+aiosqlite:///:memory:")
    def exercise(conn):
        conn.exec_driver_sql("PRAGMA foreign_keys=ON")
        conn.exec_driver_sql("CREATE TABLE users (id INTEGER PRIMARY KEY)")
        conn.exec_driver_sql("INSERT INTO users VALUES (1),(2)")
        for module in migrations:
            module.op=Operations(MigrationContext.configure(conn));module.upgrade()
        inspector=sa.inspect(conn)
        for table in ("coach_persona_preview_usage","coach_notice_states"):
            assert inspector.get_foreign_keys(table)[0]["referred_table"] == "users"
        conn.exec_driver_sql("INSERT INTO coach_persona_preview_usage VALUES (1,'2026-11-11','fp',1),(2,'2026-11-11','fp',1)")
        conn.exec_driver_sql("INSERT INTO coach_notice_states VALUES (1,'2026-11-11 00:00:00'),(2,'2026-11-11 00:00:00')")
        conn.exec_driver_sql("DELETE FROM users WHERE id=1")
        for table in ("coach_persona_preview_usage","coach_notice_states"):
            assert conn.exec_driver_sql("SELECT user_id FROM "+table).scalars().all() == [2]
        for module in reversed(migrations):module.downgrade()
        assert sa.inspect(conn).get_table_names() == ["users"]
        for module in migrations:module.upgrade()
    try:
        async with engine.begin() as conn:await conn.run_sync(exercise)
    finally:await engine.dispose()
