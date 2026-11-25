"""M6/M7 local-day scheduling and new ownership-preserving migration."""
import importlib.util
from datetime import date, datetime, timezone
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy.ext.asyncio import create_async_engine

from app.services.coach_sleep_service import eligible_day, template_journal, utc_bounds, _fact


def test_sleep_local_windows_and_dst():
    # UTC 05:30 is 22:30 PDT, still November 1 local time.
    assert eligible_day(datetime(2026, 11, 1, 5, 30, tzinfo=timezone.utc), "America/Los_Angeles", day_completed=False) == date(2026, 10, 31)
    assert eligible_day(datetime(2026, 11, 2, 6, 30, tzinfo=timezone.utc), "America/Los_Angeles", day_completed=False) == date(2026, 11, 1)
    assert eligible_day(datetime(2026, 11, 2, 22, 0, tzinfo=timezone.utc), "America/Los_Angeles", day_completed=False) is None
    assert eligible_day(datetime(2026, 11, 2, 21, 0, tzinfo=timezone.utc), "Asia/Shanghai", day_completed=False) == date(2026, 11, 2)
    assert eligible_day(datetime(2026, 11, 2, 12, 30, tzinfo=timezone.utc), "Asia/Shanghai", day_completed=True) == date(2026, 11, 2)
    assert eligible_day(datetime(2026, 11, 2, 4, 30, tzinfo=timezone.utc), "Asia/Shanghai", day_completed=False) is None
    # 25h local day at fall-back, 23h at spring-forward.
    assert (utc_bounds(date(2026, 11, 1), "America/Los_Angeles")[1] - utc_bounds(date(2026, 11, 1), "America/Los_Angeles")[0]).total_seconds() == 25 * 3600
    assert (utc_bounds(date(2026, 3, 8), "America/Los_Angeles")[1] - utc_bounds(date(2026, 3, 8), "America/Los_Angeles")[0]).total_seconds() == 23 * 3600


def test_template_never_invents_evidence():
    assert template_journal([]) == ""
    item = _fact("assessment", 7, "评估结果不通过", label="评估")
    assert item["source"] == "assessment:7"
    assert len(item["version"]) == 64
    assert "评估1条" in template_journal([item])
    assert len(template_journal([item])) <= 120


@pytest.mark.asyncio
async def test_stage5_sqlite_migration_fk_unique_and_rollback():
    filename = Path(__file__).parents[1] / "alembic/versions/20261113_67_sleep_journal.py"
    spec = importlib.util.spec_from_file_location("stage5_migration", filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")

    def exercise(conn):
        conn.exec_driver_sql("PRAGMA foreign_keys=ON")
        conn.exec_driver_sql("CREATE TABLE users (id INTEGER PRIMARY KEY)")
        conn.exec_driver_sql("CREATE TABLE coach_preferences (user_id INTEGER PRIMARY KEY)")
        conn.exec_driver_sql("INSERT INTO users VALUES (1),(2)")
        conn.exec_driver_sql("INSERT INTO coach_preferences VALUES (1),(2)")
        module.op = Operations(MigrationContext.configure(conn))
        module.upgrade()
        inspector = sa.inspect(conn)
        for name in ("coach_journal_entries", "memory_sleep_runs"):
            assert any(fk["referred_table"] == "users" and fk["options"].get("ondelete") == "CASCADE" for fk in inspector.get_foreign_keys(name))
        conn.exec_driver_sql("INSERT INTO memory_sleep_runs (user_id,local_date,status,mode,input_fingerprint,created_memory_ids,staged_memory_ids,suppressed_fingerprints) VALUES (1,'2026-11-13','done','template','abc','[]','[]','[]')")
        with conn.begin_nested():
            try:
                conn.exec_driver_sql("INSERT INTO memory_sleep_runs (user_id,local_date,status,mode,input_fingerprint,created_memory_ids,staged_memory_ids,suppressed_fingerprints) VALUES (1,'2026-11-13','done','template','abc','[]','[]','[]')")
            except sa.exc.IntegrityError:
                pass
            else:
                pytest.fail("duplicate user/day must be rejected")
        conn.exec_driver_sql("DELETE FROM users WHERE id=1")
        assert conn.exec_driver_sql("SELECT count(*) FROM memory_sleep_runs").scalar() == 0
        module.downgrade()
        assert "memory_sleep_runs" not in sa.inspect(conn).get_table_names()

    try:
        async with engine.begin() as conn:
            await conn.run_sync(exercise)
    finally:
        await engine.dispose()


def test_stage5_u3_owner_graph():
    import app.models  # noqa: F401
    from app.services.account_data_graph import classification_map, audit_schema
    entries = classification_map()
    for name in ("coach_journal_entries", "memory_sleep_runs"):
        assert entries[name].kind == "owned"
        assert name in audit_schema()
