"""Exercise the real migration against existing rows on both supported dialects."""
import importlib.util
import os
from pathlib import Path
import uuid

from alembic.migration import MigrationContext
from alembic.operations import Operations
import pytest
import sqlalchemy as sa
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine


@pytest.mark.asyncio
@pytest.mark.parametrize("dialect", ["sqlite", "postgresql"])
async def test_recall_upgrade_downgrade_preserves_existing_facts(dialect):
    schema = "recall_migration_" + uuid.uuid4().hex
    if dialect == "postgresql":
        url = os.environ.get("MNEMOX_MEMORY_TEST_POSTGRES_URL", "")
        if not url:
            pytest.skip("requires disposable loopback PostgreSQL")
        parsed = make_url(url)
        assert parsed.host in {"127.0.0.1", "localhost", "::1"}
        assert (parsed.database or "").startswith("mnemox_memory_test")
        admin = create_async_engine(url)
        async with admin.begin() as conn:
            await conn.execute(sa.text(f'CREATE SCHEMA "{schema}"'))
        engine = create_async_engine(url, connect_args={"server_settings": {"search_path": schema}})
    else:
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        admin = None
    spec = importlib.util.spec_from_file_location("recall_migration", Path(__file__).parents[1] /
        "alembic/versions/20261110_62_memory_recall.py")
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    assert migration.down_revision == "20261110_61"

    def exercise(connection):
        table = sa.Table("user_memories", sa.MetaData(),
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("memory_value", sa.Text(), nullable=False))
        table.create(connection)
        connection.execute(table.insert().values(id=1, memory_value="不可改写的已确认约定"))
        migration.op = Operations(MigrationContext.configure(connection))
        migration.upgrade()
        row = connection.execute(sa.text(
            "SELECT memory_value, recall_count, last_recalled_at FROM user_memories WHERE id=1")).one()
        assert tuple(row) == ("不可改写的已确认约定", 0, None)
        connection.execute(sa.text("UPDATE user_memories SET recall_count=2 WHERE id=1"))
        migration.downgrade()
        assert {c["name"] for c in sa.inspect(connection).get_columns("user_memories")} == {"id", "memory_value"}
        assert connection.execute(sa.text("SELECT memory_value FROM user_memories")).scalar_one() == "不可改写的已确认约定"
        migration.upgrade()
        assert connection.execute(sa.text("SELECT recall_count FROM user_memories")).scalar_one() == 0

    try:
        async with engine.begin() as conn:
            await conn.run_sync(exercise)
    finally:
        await engine.dispose()
        if admin is not None:
            async with admin.begin() as conn:
                await conn.execute(sa.text(f'DROP SCHEMA "{schema}" CASCADE'))
            await admin.dispose()
