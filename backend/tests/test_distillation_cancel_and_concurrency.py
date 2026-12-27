"""Tests for race-safe distillation cancellation & adaptive cloud/local concurrent distillation."""
from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.config import settings
from app.database import Base
from app.models.agent import AgentJob
from app.models.ai_settings import AIProviderSetting
from app.models.material import Chapter, Material
from app.models.material_distillation import MaterialDistillation
from app.models.user import User
from app.services import material_distillation_service as mat_mod
from app.services.material_distillation_service import (
    CHAPTER_DISTILL_AGENT,
    cancel_material_distillation,
    get_material_distillation_progress,
    queue_chapter_distillation,
    queue_document_distillation,
    run_due_chapter_distillations,
)
from app.services.silent_ai_policy import get_effective_distillation_concurrency
from app.utils.utc import utc_now_db


@pytest_asyncio.fixture
async def distill_sessions():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as db:
        db.add_all([
            User(id=1, username="cloud_u", email="cloud@example.com", hashed_password="x"),
            User(id=2, username="local_u", email="local@example.com", hashed_password="x"),
        ])
        await db.commit()
    try:
        yield factory
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_cancel_material_distillation_stops_pending_and_discards_inflight_race(distill_sessions, monkeypatch):
    prose = "基本不等式要求一正二定三相等，若通过换元变形必须重算变量取值范围并核验取等条件。" * 4
    due = utc_now_db() - timedelta(seconds=10)
    async with distill_sessions.begin() as db:
        m1 = Material(id=10, user_id=1, title="不等式.md", content=prose, content_status="extracted")
        db.add(m1)
        await db.flush()
        queued = await queue_document_distillation(db, 1, 10, source_hash_val="h10", priority=0, delay_seconds=0, now=due)
        assert queued is True

    started_evt = asyncio.Event()
    proceed_evt = asyncio.Event()

    async def _slow_doc_run(sessions, uid, mid, *, now=None):
        started_evt.set()
        await proceed_evt.wait()
        async with sessions.begin() as db:
            row = MaterialDistillation(
                user_id=uid,
                material_id=mid,
                scope="document",
                scope_key="doc",
                source_hash="h10",
                status="auto_verified",
                summary_index="should be discarded on cancel",
                payload_json={"summary_index": "discard", "concepts": []},
            )
            db.add(row)
            await db.flush()
            did = int(row.id)
        return {"status": "completed", "distillation_id": did, "verified_status": "auto_verified", "concepts": 0}

    monkeypatch.setattr(mat_mod, "run_document_distillation", _slow_doc_run)

    worker_task = asyncio.create_task(run_due_chapter_distillations(distill_sessions, limit=2, max_concurrency=2))
    await asyncio.wait_for(started_evt.wait(), timeout=5.0)

    # User clicks Cancel while LLM call is mid-flight!
    async with distill_sessions.begin() as db:
        res = await cancel_material_distillation(db, 1, 10)
        assert res["cancelled_count"] == 1

    proceed_evt.set()
    processed = await worker_task
    assert processed == 0

    async with distill_sessions() as db:
        job = await db.scalar(select(AgentJob).where(AgentJob.user_id == 1, AgentJob.task == "distill_document"))
        assert job is not None and job.status == "cancelled"
        # Late-arriving MaterialDistillation row must have been discarded
        drows = list((await db.scalars(select(MaterialDistillation).where(MaterialDistillation.material_id == 10))).all())
        assert drows == []
        # Progress UI reports cancelled with re-trigger enabled
        prog = await get_material_distillation_progress(db, 1, 10)
        assert prog["book"]["status"] == "cancelled"
        assert prog["book"]["can_trigger"] is True
        # Auto re-enqueue without force_retry respects cancelled job
        requeued_auto = await queue_document_distillation(db, 1, 10, source_hash_val="h10", force_retry=False)
        assert requeued_auto is False
        # Manual re-trigger with force_retry=True works
        requeued_manual = await queue_document_distillation(db, 1, 10, source_hash_val="h10", force_retry=True)
        assert requeued_manual is True


@pytest.mark.asyncio
async def test_adaptive_concurrency_parallel_for_cloud_and_serial_for_local_ollama(distill_sessions, monkeypatch):
    monkeypatch.setattr(settings, "DATABASE_URL", "postgresql+asyncpg://test/test")
    monkeypatch.setattr(settings, "SILENT_DISTILLATION_MAX_CONCURRENCY", 3)
    monkeypatch.setattr(settings, "SILENT_LOCAL_DISTILLATION_MAX_CONCURRENCY", 1)

    due = utc_now_db() - timedelta(seconds=10)
    async with distill_sessions.begin() as db:
        db.add_all([
            AIProviderSetting(
                user_id=1, provider_name="openai", display_name="OpenAI",
                base_url="https://api.openai.com/v1",
                model="gpt-4o", enabled=True, is_active=True,
            ),
            AIProviderSetting(
                user_id=2, provider_name="ollama", display_name="Ollama",
                base_url="http://127.0.0.1:11434/v1",
                model="qwen3.5:9b", enabled=True, is_active=True,
            ),
        ])
        for cid in (1, 2, 3):
            await queue_chapter_distillation(db, 1, 100, cid, source_hash_val=f"c{cid}", delay_seconds=0, now=due)
        for cid in (11, 12, 13):
            await queue_chapter_distillation(db, 2, 200, cid, source_hash_val=f"l{cid}", delay_seconds=0, now=due)

    async with distill_sessions() as db:
        assert await get_effective_distillation_concurrency(db, 1) == 3
        assert await get_effective_distillation_concurrency(db, 2) == 1

    inflight_by_user = {1: 0, 2: 0}
    max_inflight_by_user = {1: 0, 2: 0}

    async def _fake_chapter_run(sessions, uid, mid, cid, *, now=None):
        inflight_by_user[uid] += 1
        max_inflight_by_user[uid] = max(max_inflight_by_user[uid], inflight_by_user[uid])
        await asyncio.sleep(0.06)
        inflight_by_user[uid] -= 1
        return {"status": "completed", "distillation_id": cid}

    monkeypatch.setattr(mat_mod, "run_chapter_distillation", _fake_chapter_run)

    processed = await run_due_chapter_distillations(distill_sessions, limit=6)
    assert processed == 6
    assert max_inflight_by_user[1] == 3  # Cloud user ran 3 chapters truly in parallel!
    assert max_inflight_by_user[2] == 1  # Local Ollama user stayed safely serial (1 at a time)!


@pytest.mark.asyncio
async def test_user_custom_concurrency_override_and_disable_completed_distillation(distill_sessions):
    from app.services.material_distillation_service import (
        build_distilled_knowledge_index_hint,
        content_hash,
        disable_material_distillation,
    )
    from app.services.silent_ai_policy import (
        get_distillation_concurrency_state,
        set_user_distillation_concurrency_setting,
    )

    prose = "基本不等式要求一正二定三相等，若通过换元变形必须重算变量取值范围并核验取等条件。" * 4
    async with distill_sessions.begin() as db:
        # 1) Local Ollama user can explicitly raise concurrency to 4 in Settings!
        db.add(AIProviderSetting(
            user_id=2, provider_name="ollama", display_name="Ollama",
            base_url="http://127.0.0.1:11434/v1", model="qwen3.5:9b",
            enabled=True, is_active=True,
        ))
        await db.flush()
        st_auto = await get_distillation_concurrency_state(db, 2)
        assert st_auto["concurrency"] is None
        assert st_auto["effective_concurrency"] == 1
        assert st_auto["is_local_provider"] is True

        await set_user_distillation_concurrency_setting(db, 2, 4)
        st_custom = await get_distillation_concurrency_state(db, 2)
        assert st_custom["concurrency"] == 4
        assert st_custom["effective_concurrency"] == 4

        await set_user_distillation_concurrency_setting(db, 2, None)
        st_reset = await get_distillation_concurrency_state(db, 2)
        assert st_reset["concurrency"] is None
        assert st_reset["effective_concurrency"] == 1

        # 2) Disabling an already-completed distillation removes it from downstream readers & prevents auto re-queue
        m = Material(id=30, user_id=1, title="讲义.md", content=prose, content_status="extracted")
        db.add(m)
        await db.flush()
        s_hash = content_hash(prose)
        db.add(MaterialDistillation(
            user_id=1, material_id=30, scope="document", scope_key="doc",
            source_hash=s_hash, status="auto_verified",
            summary_index="已完成蒸馏摘要",
            payload_json={"summary_index": "已完成蒸馏摘要", "concepts": [{"title": "基本不等式"}]},
        ))
        await db.flush()
        hint_before = await build_distilled_knowledge_index_hint(db, 1)
        assert "《讲义.md》" in hint_before

        res = await disable_material_distillation(db, 1, 30)
        assert res["disabled_count"] == 1
        hint_after = await build_distilled_knowledge_index_hint(db, 1)
        assert "《讲义.md》" not in hint_after

        prog = await get_material_distillation_progress(db, 1, 30)
        assert prog["book"]["status"] == "disabled"
        assert prog["book"]["can_trigger"] is True

        # Background queue won't auto-re-distill, manual force_retry=True will
        assert await queue_document_distillation(db, 1, 30, source_hash_val=s_hash, force_retry=False) is False
        assert await queue_document_distillation(db, 1, 30, source_hash_val=s_hash, force_retry=True) is True
