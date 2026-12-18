"""Regression tests for Wave 2 audit hardening (W2-1, W2-2, W2-3, W2-4)."""
from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
import app.models  # noqa: F401
from app.models.anki import AnkiCard
from app.models.chat import ChatConversation, ChatMessage
from app.models.coach import CoachPreference
from app.models.material import Material
from app.models.note import Note
from app.models.user import User
from app.services.coach_tool_review_service import (
    CoachToolReviewSnapshot,
    _REVIEW_CACHE,
    _store_tool_review_cache,
    clear_tool_review_cache,
    get_user_tool_review,
)
from app.services.knowledge_projection_worker import KnowledgeProjectionWorker
from app.services import obsidian_schedule_service
from app.services.upload_image_gc_service import cleanup_orphan_uploaded_images

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"


# ---------------------------------------------------------------------------
# W2-1: Alembic migration 20261218_109 upgrade / downgrade / idempotency
# ---------------------------------------------------------------------------


def test_w2_1_migration_109_upgrade_downgrade_and_idempotency(tmp_path):
    db_file = tmp_path / "mig109.sqlite"
    sync_url = f"sqlite:///{db_file}"
    async_url = f"sqlite+aiosqlite:///{db_file}"
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", async_url)

    # Upgrade to 20261218_108 first, then to 20261218_109
    command.upgrade(cfg, "20261218_108")
    command.upgrade(cfg, "20261218_109")

    expected = {
        "note_links": {"ix_note_links_note_id", "ix_note_links_type_link_id"},
        "chat_project_materials": {
            "ix_chat_project_materials_project_material",
            "ix_chat_project_materials_material_id",
        },
        "pomodoros": {"ix_pomodoros_user_created_at"},
        "learning_events": {"ix_learning_events_user_timestamp"},
        "tasks": {"ix_tasks_goal_status"},
        "agent_jobs": {"ix_agent_jobs_status_scheduled_for"},
    }

    eng = sa.create_engine(sync_url)
    try:
        insp = sa.inspect(eng)
        for table, idx_names in expected.items():
            actual = {idx["name"] for idx in insp.get_indexes(table)}
            assert idx_names.issubset(actual), f"{table} missing {idx_names - actual}"
    finally:
        eng.dispose()

    # Downgrade back to 108 and confirm indexes are cleanly removed
    command.downgrade(cfg, "20261218_108")
    eng = sa.create_engine(sync_url)
    try:
        insp = sa.inspect(eng)
        for table, idx_names in expected.items():
            actual = {idx["name"] for idx in insp.get_indexes(table)}
            assert idx_names.isdisjoint(actual), f"{table} still has {idx_names & actual}"
    finally:
        eng.dispose()

    # Re-upgrade cleanly to head
    command.upgrade(cfg, "head")


# ---------------------------------------------------------------------------
# W2-2: Worker idle backoff & bounded LRU tool review cache
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_w2_2_knowledge_projection_worker_idle_backoff_and_reset():
    worker = KnowledgeProjectionWorker(
        session_factory=AsyncMock(),
        poll_interval_seconds=2.0,
    )
    outcomes = iter([
        {"claimed": 0, "processed": 0, "failed": 0},
        {"claimed": 0, "processed": 0, "failed": 0},
        {"claimed": 1, "processed": 1, "failed": 0},
        {"claimed": 0, "processed": 0, "failed": 0},
    ])
    recorded_timeouts: list[float] = []

    async def fake_run_once():
        return next(outcomes)

    async def fake_wait_for(coro, timeout):
        coro.close()
        recorded_timeouts.append(timeout)
        if len(recorded_timeouts) >= 4:
            worker._stop_event.set()
            return True
        raise asyncio.TimeoutError

    worker.run_once = fake_run_once  # type: ignore[method-assign]
    with patch("app.services.knowledge_projection_worker.asyncio.wait_for", side_effect=fake_wait_for):
        await worker._run()

    assert recorded_timeouts == [4.0, 8.0, 2.0, 4.0]


@pytest.mark.asyncio
async def test_w2_2_obsidian_scheduler_idle_backoff_and_reset():
    outcomes = iter([False, False, True, False])
    recorded_sleeps: list[float] = []

    async def fake_run_once(_sf):
        return next(outcomes)

    async def fake_sleep(delay):
        recorded_sleeps.append(delay)
        if len(recorded_sleeps) >= 4:
            raise asyncio.CancelledError

    with (
        patch.object(obsidian_schedule_service, "run_once", side_effect=fake_run_once),
        patch("app.services.obsidian_schedule_service.asyncio.sleep", side_effect=fake_sleep),
    ):
        with pytest.raises(asyncio.CancelledError):
            await obsidian_schedule_service.run_scheduler(None)

    assert recorded_sleeps == [20.0, 40.0, 10.0, 20.0]


@pytest.mark.asyncio
async def test_w2_2_tool_review_cache_is_bounded_lru():
    clear_tool_review_cache()
    try:
        today = time.strftime("%Y-%m-%d", time.gmtime())
        now_mono = time.monotonic()

        def _snap(uid: int) -> CoachToolReviewSnapshot:
            return CoachToolReviewSnapshot(
                user_id=uid,
                reviewed_day=today,
                computed_at_mono=now_mono,
                hot_tools=(),
                demoted_tools=frozenset(),
                ranked_skills=(),
                stats=(),
            )

        _store_tool_review_cache(1, _snap(1), max_entries=3)
        _store_tool_review_cache(2, _snap(2), max_entries=3)
        _store_tool_review_cache(3, _snap(3), max_entries=3)
        # Touch user 1 via get_user_tool_review so user 2 becomes LRU oldest
        hit = await get_user_tool_review(None, 1)
        assert hit.user_id == 1

        _store_tool_review_cache(4, _snap(4), max_entries=3)
        assert list(_REVIEW_CACHE.keys()) == [3, 1, 4]
        assert 2 not in _REVIEW_CACHE
    finally:
        clear_tool_review_cache()


# ---------------------------------------------------------------------------
# W2-4: Docker healthchecks & fail-safe orphan uploaded image GC
# ---------------------------------------------------------------------------


def test_w2_4_docker_compose_defines_backend_and_frontend_healthchecks():
    compose_text = (REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "/health/live" in compose_text
    assert "http://127.0.0.1:80/index.html" in compose_text
    assert compose_text.count("healthcheck:") >= 3


@pytest.mark.asyncio
async def test_w2_4_orphan_image_gc_preserves_referenced_recent_and_bg_files(tmp_path):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)

        async with sessions() as db:
            user = User(username="img_gc", email="img_gc@example.test", hashed_password="h")
            db.add(user)
            await db.flush()
            uid = int(user.id)

            conv = ChatConversation(user_id=uid, title="chat")
            db.add(conv)
            await db.flush()
            db.add(
                ChatMessage(
                    conversation_id=conv.id,
                    role="user",
                    content="see attached",
                    image_data=json.dumps([f"/api/uploads/images/{uid}/in_chat.png"]),
                )
            )
            db.add(Note(user_id=uid, title="n", content=f"![img](/api/uploads/images/{uid}/in_note.jpg)"))
            db.add(
                Material(
                    user_id=uid,
                    title="m",
                    file_type="md",
                    content=f"diagram /api/uploads/images/{uid}/in_mat.webp",
                )
            )
            db.add(CoachPreference(user_id=uid, orb_avatar_url=f"/api/uploads/images/{uid}/in_avatar.png"))
            db.add(AnkiCard(user_id=uid, front=f"![a](/api/uploads/images/{uid}/in_anki.png)", back="b"))
            await db.commit()

        images_root = tmp_path / "images"
        user_dir = images_root / str(uid)
        user_dir.mkdir(parents=True)

        now_ts = time.time()
        old_ts = now_ts - 10 * 86400
        recent_ts = now_ts - 2 * 86400

        def _make_file(name: str, mtime: float) -> Path:
            p = user_dir / name
            p.write_bytes(b"fake-image-bytes")
            os.utime(p, (mtime, mtime))
            return p

        # Referenced old files (must be KEPT)
        kept_refs = [
            _make_file("in_chat.png", old_ts),
            _make_file("in_note.jpg", old_ts),
            _make_file("in_mat.webp", old_ts),
            _make_file("in_avatar.png", old_ts),
            _make_file("in_anki.png", old_ts),
        ]
        # Background wallpaper upload (must be KEPT even if old and unreferenced in DB)
        bg_file = _make_file("bg_wallpaper123.png", old_ts)
        # Recent unreferenced upload (must be KEPT because < 7 days)
        recent_orphan = _make_file("recent_orphan.png", recent_ts)
        # Truly orphaned old upload (must be DELETED)
        old_orphan = _make_file("dead_orphan.png", old_ts)
        # Stale temp file (must be DELETED)
        stale_tmp = _make_file(".upload-aborted.tmp", old_ts)

        stats = await cleanup_orphan_uploaded_images(
            sessions,
            min_age_days=7,
            now_ts=now_ts,
            images_root=images_root,
        )

        assert stats["orphans_deleted"] == 1
        assert stats["stale_tmp_deleted"] == 1
        assert stats["kept_referenced"] == len(kept_refs)
        assert stats["errors"] == 0

        for path in kept_refs:
            assert path.exists(), f"Referenced image should not be deleted: {path.name}"
        assert bg_file.exists(), "Background wallpaper must never be deleted"
        assert recent_orphan.exists(), "Recent unreferenced image must not be deleted"
        assert not old_orphan.exists(), "Old orphan image should be deleted"
        assert not stale_tmp.exists(), "Stale .upload-*.tmp should be deleted"
    finally:
        await engine.dispose()
