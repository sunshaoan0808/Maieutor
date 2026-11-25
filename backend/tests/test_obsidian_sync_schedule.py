"""Vault opt-in, leases, consent revocation and source revisions on both databases."""
import asyncio
from datetime import timedelta

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import async_sessionmaker
from test_external_connector_migration import (  # noqa: F401
    _add_user, _reject, isolated_database_url, migrated_database, migrated_database_url,
)

from app.config import settings
from app.models.external_connector import ConnectorConnection
from app.models.knowledge import KnowledgeSourceRevision
from app.models.note import Note
from app.models.obsidian_sync_schedule import ObsidianSyncSchedule
from app.services import obsidian_schedule_service as service
from app.services.obsidian_sync_service import VaultPathError
from app.utils.utc import utc_now_db

pytestmark = pytest.mark.asyncio


async def _mount(engine, monkeypatch, tmp_path):
    root = tmp_path / "mounts"
    for owner in (1, 2):
        (root / str(owner) / "learning").mkdir(parents=True)
    monkeypatch.setattr(settings, "OBSIDIAN_SCHEDULE_ENABLED", True)
    monkeypatch.setattr(settings, "OBSIDIAN_SCHEDULE_ROOT", str(root))
    monkeypatch.setattr(settings, "OBSIDIAN_VAULT_ROOT", "")
    async with engine.begin() as db:
        await _add_user(db, 1)
        await _add_user(db, 2)
    return root, async_sessionmaker(engine, expire_on_commit=False)


async def test_authorization_and_database_constraints(migrated_database, monkeypatch, tmp_path):
    root, session = await _mount(migrated_database, monkeypatch, tmp_path)
    (root / "1" / "other").symlink_to(root / "2" / "learning", target_is_directory=True)
    for ref in ("../2/learning", str(root), "other", "a\\b"):
        with pytest.raises(VaultPathError):
            async with session.begin() as db:
                await service.enroll(db, 1, ref, 60)
    async with session.begin() as db:
        view = await service.enroll(db, 1, "learning", 60)
        duplicate = await service.enroll(db, 1, "learning", 60)
        assert duplicate == view and "vault_ref" not in view
        assert await service.list_schedules(db, 2) == []
    table = ObsidianSyncSchedule.__table__
    match = table.c.connection_id == view["connection_id"]
    await _reject(migrated_database, update(table).where(match).values(user_id=2))
    await _reject(migrated_database, update(table).where(match).values(interval_minutes=5))
    await _reject(migrated_database, update(table).where(match).values(lease_token="orphan"))


async def test_parallel_claim_expiry_and_revocation(migrated_database, monkeypatch, tmp_path):
    root, session = await _mount(migrated_database, monkeypatch, tmp_path)
    (root / "1" / "learning" / "one.md").write_text("private note", encoding="utf-8")
    async with session.begin() as db:
        view = await service.enroll(db, 1, "learning", 30)

    async def claim():
        async with session.begin() as db:
            return await service.claim_due(db)

    results = await asyncio.gather(claim(), claim())
    first, = [result for result in results if result]
    snapshot = service._read_claim(first)
    async with session.begin() as db:
        await db.execute(update(ObsidianSyncSchedule).values(lease_until=utc_now_db() - timedelta(seconds=1)))
    second = await claim()
    assert second.lease_token != first.lease_token
    async with session.begin() as db:
        assert not await service.finish_claim(db, first, snapshot, None)
    async with session.begin() as db:
        await service.revoke_connection(db, 1, view["connection_id"])
    async with session.begin() as db:
        assert not await service.finish_claim(db, second, snapshot, None)
        assert await db.scalar(select(func.count(Note.id))) == 0
    assert await claim() is None


async def test_incremental_scan_counts_and_keeps_prior_revision(migrated_database, monkeypatch, tmp_path):
    root, session = await _mount(migrated_database, monkeypatch, tmp_path)
    monkeypatch.setattr(settings, "KNOWLEDGE_V2_ENABLED", True)
    path = root / "1" / "learning" / "note.md"
    path.write_text("first revision", encoding="utf-8")
    async with session.begin() as db:
        view = await service.enroll(db, 1, "learning", 30)
    connection_id = view["connection_id"]

    async def run_now():
        async with session.begin() as db:
            await service.control(db, 1, connection_id, "run_now", None)
        assert await service.run_once(session)
        async with session() as db:
            return (await service.list_schedules(db, 1))[0]

    first = await run_now()
    assert first["last_summary"]["created"] == 1
    assert first["last_success_at"]
    async with session() as db:
        schedule = await db.get(ObsidianSyncSchedule, connection_id)
        assert timedelta(minutes=29, seconds=55) < schedule.next_run_at - utc_now_db() <= timedelta(minutes=30)
        initial = await db.scalar(select(KnowledgeSourceRevision.id))
        original_note = await db.scalar(select(Note.id))
    assert (await run_now())["last_summary"]["skipped"] == 1
    async with session() as db:
        assert await db.scalar(select(func.count(KnowledgeSourceRevision.id))) == 1

    renamed = path.with_name("renamed.md")
    path.rename(renamed)
    renamed.write_text("second revision", encoding="utf-8")
    updated = await run_now()
    assert updated["last_summary"]["renamed"] == updated["last_summary"]["updated"] == 1
    async with session() as db:
        assert await db.get(KnowledgeSourceRevision, initial) is not None
        assert await db.scalar(select(Note.id)) == original_note

    renamed.unlink()
    (path.parent / "outside.md").symlink_to(root / "2" / "learning" / "outside.md")
    partial = await run_now()
    assert partial["last_error_code"] == "partial_scan"
    assert partial["last_summary"]["missing"] == 0
    assert partial["last_success_at"] == updated["last_success_at"]
    (path.parent / "outside.md").unlink()
    assert (await run_now())["last_summary"]["missing"] == 1
    async with session() as db:
        assert (await db.get(Note, original_note)).source_sync_state == "missing"


async def test_move_or_replace_requires_explicit_reauthorization(migrated_database, monkeypatch, tmp_path):
    root, session = await _mount(migrated_database, monkeypatch, tmp_path)
    async with session.begin() as db:
        view = await service.enroll(db, 1, "learning", 60)
    folder = root / "1" / "learning"
    folder.rename(folder.with_name("previous"))
    folder.mkdir()
    (folder / "new.md").write_text("unapproved", encoding="utf-8")
    assert await service.run_once(session)
    async with session() as db:
        summary, = await service.list_schedules(db, 1)
        assert summary["connection_id"] == view["connection_id"]
        assert summary["last_error_code"] == "vault_unavailable"
        assert await db.scalar(select(func.count(Note.id))) == 0
        assert await db.scalar(select(func.count(ConnectorConnection.id))) == 1
