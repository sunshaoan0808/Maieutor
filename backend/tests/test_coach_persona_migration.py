"""Real persona migration with legacy preferences, upgrade and rollback."""
import importlib.util
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import create_async_engine

from app.services.coach_persona_service import PRESET_ROWS


@pytest.mark.asyncio
async def test_persona_upgrade_downgrade_preserves_legacy_preferences():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    spec = importlib.util.spec_from_file_location("persona_migration", Path(__file__).parents[1] /
        "alembic/versions/20261110_63_coach_personas.py")
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    assert migration.down_revision == "20261110_62"
    assert migration._PRESETS == PRESET_ROWS

    def exercise(connection):
        metadata = sa.MetaData()
        users = sa.Table("users", metadata, sa.Column("id", sa.Integer(), primary_key=True))
        preferences = sa.Table("coach_preferences", metadata,
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), primary_key=True),
            sa.Column("enabled", sa.Boolean(), nullable=False))
        metadata.create_all(connection)
        connection.execute(users.insert().values(id=1))
        connection.execute(preferences.insert().values(user_id=1, enabled=False))
        migration.op = Operations(MigrationContext.configure(connection))
        migration.upgrade()
        row = connection.execute(sa.text("SELECT enabled, persona_id FROM coach_preferences")).one()
        assert tuple(row) == (0, None)
        assert connection.execute(sa.text("SELECT count(*) FROM coach_personas")).scalar_one() == 3
        connection.execute(sa.text("UPDATE coach_preferences SET persona_id='tough-love'"))
        assert sa.inspect(connection).get_foreign_keys("coach_preferences")
        migration.downgrade()
        assert "coach_personas" not in sa.inspect(connection).get_table_names()
        assert {c["name"] for c in sa.inspect(connection).get_columns("coach_preferences")} == {"user_id", "enabled"}
        assert connection.execute(sa.text("SELECT enabled FROM coach_preferences")).scalar_one() == 0
        migration.upgrade()
        assert connection.execute(sa.text("SELECT count(*) FROM coach_personas")).scalar_one() == 3
    try:
        async with engine.begin() as connection:
            await connection.run_sync(exercise)
    finally:
        await engine.dispose()
