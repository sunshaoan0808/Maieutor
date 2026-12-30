"""Regression tests for distillation progress monotonicity, backoff double-count/deadlock,
lease renewal, stale recovery wakeup, deferred queue visibility, and v2 upgrade mislabeling.
"""
from __future__ import annotations

from datetime import timedelta
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.database import Base, _configure_sqlite_connection
from app.models.agent import AgentJob
from app.models.material import Chapter, Material
from app.models.material_distillation import MaterialDistillation
from app.models.user import User
from app.utils.utc import utc_now_db


async def _make_sessions(tmp_path, name: str):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / name}")
    event.listen(engine.sync_engine, "connect", _configure_sqlite_connection)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


class _StubChapterProvider:
    model = "stub-distill"
    api_protocol = "chat_completions"

    async def chat(self, messages, **_kwargs):
        import json

        return json.dumps({
            "summary_index": "时间序列平稳性要求均值与方差不随时间变化。",
            "concepts": [{
                "title": "平稳时间序列",
                "quote": "时间序列平稳性要求均值、方差与自协方差不随时间推移发生漂移",
                "requires": ["常数均值", "常数方差"],
                "supports": "可以稳定估计自回归参数",
                "does_not_establish": ["不能自动推出因果关系"],
                "counterexample": {"text": "随机游走方差随时间线性发散，不满足平稳性", "origin": "model_derived"},
                "probe": "为何随机游走不能直接套用平稳 AR 推断？",
                "rubric": "能指出方差随时间发散破坏平稳假设",
            }],
        }, ensure_ascii=False)


@pytest.mark.asyncio
async def test_multichapter_progress_never_regresses_on_running_to_queued(tmp_path):
    """Exact user reproduction (2/7 chapters + 5 scanned): percent must stay 26% on running->queued
    rather than inflating to 29% and dropping back to 26% (and similarly for < 3 chapters)."""
    from app.services.material_distillation_service import (
        CHAPTER_DISTILL_AGENT,
        CHAPTER_DISTILL_SCENARIO,
        EXTRACTOR_VERSION,
        content_hash,
        get_material_distillation_progress,
    )

    engine, sessions = await _make_sessions(tmp_path, "monotonic_pct.db")
    try:
        now = utc_now_db()
        body = "时间序列平稳性要求均值、方差与自协方差不随时间推移发生漂移，否则回归可能出现伪回归。" * 3
        async with sessions.begin() as db:
            db.add(User(id=1, username="mono", email="mono@test.invalid", hashed_password="x"))
            await db.flush()
            db.add(Material(id=1, user_id=1, title="时间序列分析_课件.pdf", file_type="pdf", content=""))
            db.add(Material(id=2, user_id=1, title="两章短讲义.pdf", file_type="pdf", content=""))
            await db.flush()

            # Material 1: 7 distillable chapters + 5 scanned chapters
            for idx in range(1, 8):
                db.add(Chapter(
                    id=idx, material_id=1, title=f"第{idx}节", order_index=idx,
                    page_start=idx * 5, page_end=idx * 5 + 4, content=body, content_status="ready",
                ))
            for idx in range(8, 13):
                db.add(Chapter(
                    id=idx, material_id=1, title=f"扫描节{idx}", order_index=idx,
                    page_start=idx * 5, page_end=idx * 5 + 4, content="", content_status="scanned",
                ))
            # Chapters 1 and 2 already distilled
            for cid in (1, 2):
                db.add(MaterialDistillation(
                    user_id=1, material_id=1, chapter_id=cid, scope="chapter",
                    scope_key=f"ch:{cid}", source_hash=content_hash(body),
                    extractor_version=EXTRACTOR_VERSION, status="auto_verified",
                    summary_index="已完成", payload_json={"concepts": [{"title": "平稳性"}]},
                    created_at=now, updated_at=now,
                ))
            # Chapter 3 running, Chapters 4..7 pending
            db.add(AgentJob(
                id="job-ch3", user_id=1, agent=CHAPTER_DISTILL_AGENT, task="distill_chapter",
                scenario=CHAPTER_DISTILL_SCENARIO, status="running",
                run_key=f"chdistill:1:3:h:{EXTRACTOR_VERSION}",
                payload={"material_id": 1, "chapter_id": 3, "priority": 0},
                started_at=now, scheduled_for=now, created_at=now,
            ))
            for cid in (4, 5, 6, 7):
                db.add(AgentJob(
                    id=f"job-ch{cid}", user_id=1, agent=CHAPTER_DISTILL_AGENT, task="distill_chapter",
                    scenario=CHAPTER_DISTILL_SCENARIO, status="pending",
                    run_key=f"chdistill:1:{cid}:h:{EXTRACTOR_VERSION}",
                    payload={"material_id": 1, "chapter_id": cid, "priority": 1},
                    scheduled_for=now, created_at=now,
                ))

            # Material 2: 2 distillable chapters (< BOOK_MIN_CHAPTERS), 1 distilled, 1 running
            db.add(Chapter(id=21, material_id=2, title="第1节", order_index=1, content=body, content_status="ready"))
            db.add(Chapter(id=22, material_id=2, title="第2节", order_index=2, content=body, content_status="ready"))
            db.add(MaterialDistillation(
                user_id=1, material_id=2, chapter_id=21, scope="chapter",
                scope_key="ch:21", source_hash=content_hash(body),
                extractor_version=EXTRACTOR_VERSION, status="auto_verified",
                summary_index="已完成", payload_json={"concepts": [{"title": "平稳性"}]},
                created_at=now, updated_at=now,
            ))
            db.add(AgentJob(
                id="job-m2-ch22", user_id=1, agent=CHAPTER_DISTILL_AGENT, task="distill_chapter",
                scenario=CHAPTER_DISTILL_SCENARIO, status="running",
                run_key=f"chdistill:1:22:h:{EXTRACTOR_VERSION}",
                payload={"material_id": 2, "chapter_id": 22, "priority": 0},
                started_at=now, scheduled_for=now, created_at=now,
            ))

        async with sessions() as db:
            p_running = await get_material_distillation_progress(db, 1, 1)
            p2_running = await get_material_distillation_progress(db, 1, 2)
            assert p_running["book"]["status"] == "running"
            assert p_running["book"]["distilled_chapters"] == 2
            assert p_running["book"]["total_chapters"] == 7
            assert p_running["book"]["scanned_chapters"] == 5
            assert p_running["book"]["percent"] == 26  # round(2/7 * 90) == 26, no volatile +3 bump
            assert p2_running["book"]["percent"] == 50  # no volatile +15 bump

        # Flip running jobs back to pending (simulating wave gap / defer / lease recovery)
        async with sessions.begin() as db:
            for jid in ("job-ch3", "job-m2-ch22"):
                j = await db.get(AgentJob, jid)
                j.status = "pending"
                j.started_at = None

        async with sessions() as db:
            p_queued = await get_material_distillation_progress(db, 1, 1)
            p2_queued = await get_material_distillation_progress(db, 1, 2)
            assert p_queued["book"]["status"] == "queued"
            assert p_queued["book"]["percent"] == p_running["book"]["percent"] == 26
            assert p2_queued["book"]["percent"] == p2_running["book"]["percent"] == 50
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_single_failure_not_double_counted_and_half_open_cooldown_recovers(tmp_path):
    """One chapter failure writes both distill_chapter_run and distill_chapter; backoff must NOT
    double-count that single failure, and 2 real failures must auto-open after cooldown_minutes."""
    from app.services.silent_ai_policy import is_silent_agent_in_backoff

    engine, sessions = await _make_sessions(tmp_path, "backoff_fix.db")
    try:
        t0 = utc_now_db()
        async with sessions.begin() as db:
            db.add(User(id=1, username="bf", email="bf@test.invalid", hashed_password="x"))
            await db.flush()
            # Simulate ONE failed chapter execution (writes both queue row + _run audit row)
            db.add(AgentJob(
                id="q-fail-1", user_id=1, agent="chapter_distill", task="distill_chapter",
                scenario="chapter_distill_v1", status="failed",
                started_at=t0, finished_at=t0, created_at=t0, result={"status": "failed", "error": "TimeoutError"},
            ))
            db.add(AgentJob(
                id="run-fail-1", user_id=1, agent="chapter_distill", task="distill_chapter_run",
                scenario="chapter_distill_v1", status="failed",
                started_at=t0, finished_at=t0, created_at=t0, result={"error": "TimeoutError"},
            ))

        async with sessions() as db:
            # 1 single failure must NOT trip max_consecutive_failures=2
            assert await is_silent_agent_in_backoff(
                db, 1, agent="chapter_distill", now=t0 + timedelta(minutes=1),
            ) is False

        # Add a SECOND genuine failure 2 minutes later
        t1 = t0 + timedelta(minutes=2)
        async with sessions.begin() as db:
            db.add(AgentJob(
                id="run-fail-2", user_id=1, agent="chapter_distill", task="distill_chapter_run",
                scenario="chapter_distill_v1", status="failed",
                started_at=t1, finished_at=t1, created_at=t1, result={"error": "TimeoutError"},
            ))

        async with sessions() as db:
            # Within 15-min cooldown -> in backoff
            assert await is_silent_agent_in_backoff(
                db, 1, agent="chapter_distill", now=t1 + timedelta(minutes=5),
            ) is True
            # After 15-min cooldown -> half-open probe allowed (no 12h deadlock!)
            assert await is_silent_agent_in_backoff(
                db, 1, agent="chapter_distill", now=t1 + timedelta(minutes=16),
            ) is False
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_deferred_queue_visibility_and_manual_retry_reschedules_priority_zero(tmp_path, monkeypatch):
    """Deferred pending jobs expose honest reason + can_trigger=True, and manual force_retry
    pulls priority=0 jobs back to now and bypasses backoff cleanly."""
    import app.services.material_distillation_service as mds

    engine, sessions = await _make_sessions(tmp_path, "deferred_retry.db")
    try:
        now = utc_now_db()
        body = "时间序列平稳性要求均值、方差与自协方差不随时间推移发生漂移，否则回归可能出现伪回归。" * 3
        async with sessions.begin() as db:
            db.add(User(id=1, username="def", email="def@test.invalid", hashed_password="x"))
            await db.flush()
            db.add(Material(id=1, user_id=1, title="时间序列.pdf", file_type="pdf", content=""))
            await db.flush()
            for idx in range(1, 4):
                db.add(Chapter(id=idx, material_id=1, title=f"第{idx}节", order_index=idx, content=body, content_status="ready"))
            # Put chapter_distill in real 2-failure backoff
            for k in range(2):
                db.add(AgentJob(
                    id=f"real-fail-{k}", user_id=1, agent=mds.CHAPTER_DISTILL_AGENT,
                    task="distill_chapter_run", scenario=mds.CHAPTER_DISTILL_SCENARIO,
                    status="failed", started_at=now - timedelta(minutes=3 - k),
                    finished_at=now - timedelta(minutes=3 - k), created_at=now - timedelta(minutes=3 - k),
                    result={"error": "TimeoutError"},
                ))
            # Priority=0 job deferred 15 minutes into the future due to backoff
            db.add(AgentJob(
                id="def-ch1", user_id=1, agent=mds.CHAPTER_DISTILL_AGENT,
                task="distill_chapter", scenario=mds.CHAPTER_DISTILL_SCENARIO,
                status="pending",
                run_key=f"chdistill:1:1:{mds.content_hash(body)[:16]}:{mds.EXTRACTOR_VERSION}",
                payload={"material_id": 1, "chapter_id": 1, "priority": 0},
                scheduled_for=now + timedelta(minutes=15),
                created_at=now - timedelta(minutes=2),
                result={"status": "skipped", "reason": "backoff"},
            ))

        async with sessions() as db:
            prog = await mds.get_material_distillation_progress(db, 1, 1)
            assert prog["book"]["status"] == "queued"
            assert prog["book"]["deferred_reason"] == "backoff"
            assert prog["book"]["next_retry_at"] is not None
            assert prog["book"]["can_trigger"] is True
            assert "暂停冷却" in prog["book"]["label"]

        # Manual retry on the SAME priority=0 deferred job MUST pull scheduled_for back to now & set bypass_backoff
        async with sessions.begin() as db:
            rescheduled = await mds.queue_chapter_distillation(
                db, 1, 1, 1,
                source_hash_val=mds.content_hash(body),
                priority=0,
                force_retry=True,
                now=now,
            )
            assert rescheduled is True
            job = await db.get(AgentJob, "def-ch1")
            assert job is not None
            assert job.scheduled_for <= now
            assert job.result is None
            assert (job.payload or {}).get("bypass_backoff") is True

        # Execute due job: bypass_backoff allows immediate manual retry to succeed and clear backoff!
        with patch("app.ai.factory.AIProviderFactory.create_provider", new=AsyncMock(return_value=_StubChapterProvider())):
            processed = await mds.run_due_chapter_distillations(sessions, limit=1, max_concurrency=1)
        assert processed == 1
        async with sessions() as db:
            job = await db.get(AgentJob, "def-ch1")
            assert job is not None and job.status == "completed"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_new_v2_material_not_mislabeled_as_upgrading_and_upgrade_percent_monotonic(tmp_path):
    """Normal distillation of a new v2 material must NOT set upgrade_info.is_upgrading=True;
    genuine legacy upgrades MUST stay upgrading with strictly monotonic upgrade_percent."""
    from app.services.material_distillation_service import (
        CHAPTER_DISTILL_AGENT,
        CHAPTER_DISTILL_SCENARIO,
        EXTRACTOR_VERSION,
        content_hash,
        get_legacy_distillation_upgrade_status,
        queue_legacy_distillation_upgrades,
    )

    engine, sessions = await _make_sessions(tmp_path, "upgrade_label_fix.db")
    try:
        now = utc_now_db()
        body = "时间序列平稳性要求均值、方差与自协方差不随时间推移发生漂移，否则回归可能出现伪回归。" * 3
        async with sessions.begin() as db:
            db.add(User(id=1, username="upg", email="upg@test.invalid", hashed_password="x"))
            await db.flush()
            db.add(Material(id=10, user_id=1, title="新课件.pdf", file_type="pdf", content=""))
            db.add(Material(id=20, user_id=1, title="旧版资料.md", file_type="md", content=body, content_status="ready"))
            await db.flush()
            db.add(Chapter(id=101, material_id=10, title="第1节", order_index=1, content=body, content_status="ready"))
            # Active normal (non-upgrade) job on brand-new Material 10
            db.add(AgentJob(
                id="normal-new-ch", user_id=1, agent=CHAPTER_DISTILL_AGENT, task="distill_chapter",
                scenario=CHAPTER_DISTILL_SCENARIO, status="running",
                run_key=f"chdistill:1:101:h:{EXTRACTOR_VERSION}",
                payload={"material_id": 10, "chapter_id": 101, "priority": 0},
                started_at=now, scheduled_for=now, created_at=now,
            ))

        # Brand-new material with zero legacy rows -> is_upgrading MUST be False both scoped and globally!
        async with sessions() as db:
            st_new = await get_legacy_distillation_upgrade_status(db, 1, material_id=10)
            st_all = await get_legacy_distillation_upgrade_status(db, 1)
            assert st_new["is_upgrading"] is False
            assert st_new["queued_or_running_count"] == 0
            assert st_all["is_upgrading"] is False
            assert st_all["queued_or_running_count"] == 0

        # Now add a legacy v1 row on Material 20 and trigger upgrade
        async with sessions.begin() as db:
            db.add(MaterialDistillation(
                user_id=1, material_id=20, chapter_id=None, scope="document",
                scope_key="doc", source_hash=content_hash(body), extractor_version="v1",
                status="auto_verified", summary_index="旧v1",
                payload_json={"summary_index": "旧v1", "concepts": [{"title": "旧概念"}]},
                created_at=now, updated_at=now,
            ))
            res = await queue_legacy_distillation_upgrades(db, 1, material_id=20, now=now)
            assert res["queued_jobs"] == 1

        # Material 10 MUST STILL report is_upgrading=False while Material 20 reports is_upgrading=True
        async with sessions() as db:
            st_new_after = await get_legacy_distillation_upgrade_status(db, 1, material_id=10)
            st_legacy = await get_legacy_distillation_upgrade_status(db, 1, material_id=20)
            assert st_new_after["is_upgrading"] is False
            assert st_legacy["is_upgrading"] is True
            pct_pending = st_legacy["upgrade_percent"]

            # Flip Material 20's upgrade job to running -> percent must not drop when flipped back to pending
            upg_job = await db.scalar(
                select(AgentJob).where(AgentJob.user_id == 1, AgentJob.task == "distill_document")
            )
            assert upg_job is not None
            upg_job.status = "running"
            await db.flush()
            pct_running = (await get_legacy_distillation_upgrade_status(db, 1, material_id=20))["upgrade_percent"]
            upg_job.status = "pending"
            await db.flush()
            pct_back_pending = (await get_legacy_distillation_upgrade_status(db, 1, material_id=20))["upgrade_percent"]
            assert pct_running == pct_pending == pct_back_pending
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_lease_renewal_recovery_wakeup_next_delay_and_unexpected_error_safety(tmp_path, monkeypatch):
    """Covers lease renewal, AgentJobRecoveryWorker wakeup, staggered delay probe, and
    graceful failure settlement if an unexpected exception escapes inside _execute_claimed."""
    import app.services.material_distillation_service as mds
    from app.services.agent_job_recovery_service import (
        AgentJobRecoveryWorker,
        renew_distillation_job_lease,
    )

    engine, sessions = await _make_sessions(tmp_path, "lease_and_wakeup.db")
    try:
        now = utc_now_db()
        async with sessions.begin() as db:
            db.add(User(id=1, username="lw", email="lw@test.invalid", hashed_password="x"))
            await db.flush()
            db.add(Material(id=1, user_id=1, title="教材.pdf", file_type="pdf", content=""))
            await db.flush()
            db.add(Chapter(id=1, material_id=1, title="第1节", order_index=1, content="正文" * 40, content_status="ready"))
            db.add(AgentJob(
                id="live-lease", user_id=1, agent=mds.CHAPTER_DISTILL_AGENT, task="distill_chapter",
                scenario=mds.CHAPTER_DISTILL_SCENARIO, status="running",
                run_key="chdistill:1:1:live:v2",
                payload={"material_id": 1, "chapter_id": 1},
                started_at=now - timedelta(minutes=5),
                lease_expires_at=now + timedelta(seconds=30),
                scheduled_for=now - timedelta(minutes=5),
                created_at=now - timedelta(minutes=5),
            ))
            db.add(AgentJob(
                id="expired-lease", user_id=1, agent=mds.CHAPTER_DISTILL_AGENT, task="distill_chapter",
                scenario=mds.CHAPTER_DISTILL_SCENARIO, status="running",
                run_key="chdistill:1:2:exp:v2",
                payload={"material_id": 1, "chapter_id": 2},
                started_at=now - timedelta(minutes=12),
                lease_expires_at=now - timedelta(seconds=10),
                scheduled_for=now - timedelta(minutes=12),
                created_at=now - timedelta(minutes=12),
            ))

        # 1) Lease renewal extends live-lease well past now
        renewed = await renew_distillation_job_lease(sessions, "live-lease", lease_seconds=300, now=now)
        assert renewed is True
        async with sessions() as db:
            live = await db.get(AgentJob, "live-lease")
            assert live is not None and live.lease_expires_at >= now + timedelta(seconds=290)

        # 2) AgentJobRecoveryWorker recovers expired-lease AND triggers idle digest wakeup
        wake_mock = patch("app.services.coach_idle_digest_worker.trigger_idle_digest_wakeup", return_value=True)
        with wake_mock as mocked_wake:
            worker = AgentJobRecoveryWorker(sessions, poll_interval_seconds=30.0)
            recovered = await worker.run_once()
            assert recovered >= 1
            mocked_wake.assert_called_once_with("distill_stale_recovered")

        # 3) next_pending_distillation_delay_seconds reports future staggered job accurately
        async with sessions.begin() as db:
            exp = await db.get(AgentJob, "expired-lease")
            assert exp is not None and exp.status == "pending"
            exp.scheduled_for = now + timedelta(seconds=12)
        async with sessions() as db:
            delay = await mds.next_pending_distillation_delay_seconds(db, now=now)
            assert delay is not None and 10.0 <= delay <= 13.0

        # 4) Unexpected exception inside _execute_claimed settles cleanly to failed (never stranded in running)
        async with sessions.begin() as db:
            exp = await db.get(AgentJob, "expired-lease")
            exp.scheduled_for = now - timedelta(seconds=1)
        async def _boom(*_args, **_kwargs):
            raise RuntimeError("unexpected_sqlite_glitch")

        monkeypatch.setattr(mds, "run_chapter_distillation", _boom)
        processed = await mds.run_due_chapter_distillations(sessions, limit=1, max_concurrency=1)
        assert processed == 1
        async with sessions() as db:
            exp = await db.get(AgentJob, "expired-lease")
            assert exp is not None
            assert exp.status == "failed"
            assert exp.lease_expires_at is None
            assert (exp.result or {}).get("error") == "RuntimeError"

        # 5) Single-process desktop startup recover_all_running immediately re-queues unexpired orphans
        from app.services.agent_job_recovery_service import recover_stale_distillation_jobs
        async with sessions.begin() as db:
            recovered_boot = await recover_stale_distillation_jobs(db, now=now, recover_all_running=True)
            assert recovered_boot == 1
        async with sessions() as db:
            live_after = await db.get(AgentJob, "live-lease")
            assert live_after is not None and live_after.status == "pending" and live_after.lease_expires_at is None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_default_concurrency_is_5_for_desktop_and_cloud_and_unlocks_up_to_10(tmp_path, monkeypatch):
    """Both desktop SQLite and cloud PostgreSQL default to 5 concurrency, and user override
    up to 10 runs full 10-way parallel chapter waves without hitting an old 6-job global cap."""
    import asyncio
    import app.services.material_distillation_service as mds
    from app.config import settings
    from app.models.ai_settings import AIProviderSetting
    from app.services.silent_ai_policy import (
        get_distillation_concurrency_state,
        set_user_distillation_concurrency_setting,
    )

    assert settings.SILENT_DISTILLATION_MAX_CONCURRENCY == 5
    engine, sessions = await _make_sessions(tmp_path, "conc_5_to_10.db")
    try:
        now = utc_now_db()
        due = now - timedelta(seconds=5)
        async with sessions.begin() as db:
            db.add(User(id=1, username="fast", email="fast@test.invalid", hashed_password="x"))
            await db.flush()
            db.add(AIProviderSetting(
                user_id=1, provider_name="openai", display_name="Cloud",
                base_url="https://api.openai.com/v1", model="gpt-4o",
                enabled=True, is_active=True,
            ))
            db.add(Material(id=1, user_id=1, title="十章教材.pdf", file_type="pdf", content=""))
            await db.flush()
            for idx in range(1, 11):
                db.add(Chapter(id=idx, material_id=1, title=f"第{idx}节", order_index=idx, content="正文" * 40, content_status="ready"))
                await mds.queue_chapter_distillation(db, 1, 1, idx, source_hash_val=f"h{idx}", delay_seconds=0, now=due)

        # Desktop SQLite AND Cloud PostgreSQL both default to 5 with bounds 1..10
        for db_url in ("sqlite+aiosqlite:///desktop/study.db", "postgresql+asyncpg://prod/db"):
            monkeypatch.setattr(settings, "DATABASE_URL", db_url)
            async with sessions() as db:
                st = await get_distillation_concurrency_state(db, 1)
                assert st["effective_concurrency"] == 5
                assert st["default_cloud"] == 5
                assert st["min"] == 1
                assert st["max"] == 10

        # User drags slider to 10 (and clamps values > 10 safely to 10)
        async with sessions.begin() as db:
            saved = await set_user_distillation_concurrency_setting(db, 1, 12)
            assert saved == 10
            st10 = await get_distillation_concurrency_state(db, 1)
            assert st10["concurrency"] == 10
            assert st10["effective_concurrency"] == 10

        # Verify all 10 chapters actually execute concurrently in one wave!
        inflight = 0
        peak_inflight = 0

        async def _slow_stub(*_args, **_kwargs):
            nonlocal inflight, peak_inflight
            inflight += 1
            peak_inflight = max(peak_inflight, inflight)
            await asyncio.sleep(0.06)
            inflight -= 1
            return {"status": "completed"}

        monkeypatch.setattr(mds, "run_chapter_distillation", _slow_stub)
        processed = await mds.run_due_chapter_distillations(sessions, limit=20)
        assert processed == 10
        assert peak_inflight == 10
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_parallel_map_reduce_segments_and_live_segment_progress(tmp_path, monkeypatch):
    """Multi-segment chapters/docs run segments in parallel up to segment_concurrency and report
    live segments_done / segments_total into get_material_distillation_progress."""
    import asyncio
    import json
    import app.services.material_distillation_service as mds

    inflight = 0
    peak_inflight = 0

    class _ParallelSegProvider:
        model = "stub-cloud"
        api_protocol = "chat_completions"

        async def chat(self, messages, **_kwargs):
            nonlocal inflight, peak_inflight
            inflight += 1
            peak_inflight = max(peak_inflight, inflight)
            await asyncio.sleep(0.05)
            inflight -= 1
            prompt = messages[0]["content"]
            tag = "分段概念"
            if "第 1/" in prompt:
                tag = "概念一"
            elif "第 2/" in prompt:
                tag = "概念二"
            elif "第 3/" in prompt:
                tag = "概念三"
            elif "第 4/" in prompt:
                tag = "概念四"
            return json.dumps({
                "summary_index": f"{tag}摘要",
                "concepts": [{
                    "title": tag,
                    "quote": "时间序列平稳性要求均值方差稳定",
                    "requires": ["平稳"],
                    "supports": "参数稳定",
                    "does_not_establish": ["无因果"],
                }],
            }, ensure_ascii=False)

    monkeypatch.setattr(
        mds,
        "_split_source_for_distillation",
        lambda _txt, _budget: ["时间序列平稳性要求均值方差稳定。段落1"] * 4,
    )
    progress_events: list[tuple[int, int]] = []

    async def _on_prog(done_n: int, total_n: int):
        progress_events.append((done_n, total_n))

    payload, verified_status, calls, _ = await mds._distill_text_segments(
        _ParallelSegProvider(),
        full_text="时间序列平稳性要求均值方差稳定。" * 10,
        header="测试文档",
        chapter_id=0,
        source_hash_val="abc",
        page_start=None,
        timeout=30.0,
        reasoning_budget=4800,
        segment_concurrency=3,
        on_segment_progress=_on_prog,
    )
    assert calls == 4
    assert peak_inflight == 3
    assert verified_status == "auto_verified"
    assert [c["title"] for c in payload["concepts"]] == ["概念一", "概念二", "概念三", "概念四"]
    assert progress_events[0] == (0, 4)
    assert progress_events[-1] == (4, 4)

    # Verify get_material_distillation_progress surfaces live segment progress on running single-doc job
    engine, sessions = await _make_sessions(tmp_path, "seg_progress_ui.db")
    try:
        now = utc_now_db()
        doc_body = "时间序列平稳性要求均值方差稳定。" * 20
        async with sessions.begin() as db:
            db.add(User(id=1, username="seg", email="seg@test.invalid", hashed_password="x"))
            await db.flush()
            db.add(Material(id=1, user_id=1, title="长篇单文档.md", file_type="md", content=doc_body, content_status="ready"))
            await db.flush()
            db.add(AgentJob(
                id="doc-seg-job", user_id=1, agent=mds.CHAPTER_DISTILL_AGENT, task="distill_document",
                scenario=mds.CHAPTER_DISTILL_SCENARIO, status="running",
                run_key=f"docdistill:1:1:h:{mds.EXTRACTOR_VERSION}",
                payload={"material_id": 1, "priority": 0},
                started_at=now, scheduled_for=now, created_at=now,
                result={"phase": "distilling_segments", "segments_done": 2, "segments_total": 4},
            ))
        async with sessions() as db:
            prog = await mds.get_material_distillation_progress(db, 1, 1)
            assert prog["book"]["status"] == "running"
            assert prog["book"]["percent"] == 58  # 20 + (2/4)*75 = 57.5 -> 58
            assert "已完成 2/4 段" in prog["book"]["label"]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_monolithic_book_splits_even_on_1m_context_and_upgrade_failure_surfaces_reason(tmp_path):
    """A 100k+ token unchaptered HTML book on a 1M-context reasoning model MUST split into
    <=24k-token parallel Map-Reduce segments (never dumped into one 120s-timeout call),
    and failed upgrade jobs must surface recent_failed_count + last_failure_reason."""
    import json
    from types import SimpleNamespace
    import app.services.material_distillation_service as mds
    from app.services.silent_ai_policy import resolve_silent_timeout

    # 1) Reasoning cloud models get >= 240s timeout; standard cloud models keep 120s
    reasoning_cloud = SimpleNamespace(
        model="gemini-4-neon-xhigh",
        api_protocol="responses",
        base_url="https://api.example.com/v1",
        provider_name="openai-grok",
    )
    plain_cloud = SimpleNamespace(
        model="gpt-4o",
        api_protocol="chat_completions",
        base_url="https://api.openai.com/v1",
        provider_name="openai",
    )
    assert resolve_silent_timeout(reasoning_cloud, default_timeout=120.0, local_timeout=420.0) == 240.0
    assert resolve_silent_timeout(plain_cloud, default_timeout=120.0, local_timeout=420.0) == 120.0

    # 2) Even with a 1,000,000-token context window, a ~75k-token multi-chapter blob splits into >=3 segments
    chapter_blocks = []
    for i in range(1, 7):
        chapter_blocks.append(
            f"# 第 {i} 章 核心机制\n\n"
            + ("时间序列与智能体上下文工程强调状态隔离、边界校验与工具幂等性设计。" * 380)
        )
    huge_book = "\n\n".join(chapter_blocks)

    seen_calls = 0

    class _HugeCtxProvider:
        model = "gemini-4-neon-xhigh"
        api_protocol = "responses"
        context_window = 1_000_000
        max_output_tokens = 32_000

        async def chat(self, messages, **_kwargs):
            nonlocal seen_calls
            seen_calls += 1
            return json.dumps({
                "summary_index": f"第{seen_calls}段摘要",
                "concepts": [{
                    "title": f"机制{seen_calls}",
                    "quote": "时间序列与智能体上下文工程强调状态隔离、边界校验与工具幂等性设计",
                    "requires": ["边界明确"],
                    "supports": "稳定执行",
                    "does_not_establish": ["无副作用保证"],
                }],
            }, ensure_ascii=False)

    payload, verified_status, calls, _ = await mds._distill_text_segments(
        _HugeCtxProvider(),
        full_text=huge_book,
        header="资料：《阅读.html》",
        chapter_id=0,
        source_hash_val="hugehash",
        page_start=None,
        timeout=240.0,
        reasoning_budget=16384,
        segment_concurrency=5,
    )
    assert calls >= 3
    assert payload["segment_count"] == calls
    assert verified_status == "auto_verified"

    # 3) Recent failed upgrade job exposes recent_failed_count & plain-Chinese last_failure_reason
    engine, sessions = await _make_sessions(tmp_path, "upgrade_fail_reason.db")
    try:
        now = utc_now_db()
        doc_text = "智能体上下文工程与记忆隔离核心原理。" * 10
        async with sessions.begin() as db:
            db.add(User(id=1, username="uf", email="uf@test.invalid", hashed_password="x"))
            await db.flush()
            db.add(Material(id=263, user_id=1, title="阅读.html", file_type="html", content=doc_text, content_status="extracted"))
            await db.flush()
            db.add(MaterialDistillation(
                user_id=1, material_id=263, chapter_id=None, scope="document", scope_key="doc",
                source_hash=mds.content_hash(doc_text), extractor_version="v1",
                status="auto_verified", summary_index="旧v1", payload_json={"summary_index": "旧v1"},
                created_at=now, updated_at=now,
            ))
            db.add(AgentJob(
                id="fail-upg-263", user_id=1, agent=mds.CHAPTER_DISTILL_AGENT, task="distill_document",
                scenario=mds.CHAPTER_DISTILL_SCENARIO, status="failed",
                run_key=f"docdistill:1:263:h:{mds.EXTRACTOR_VERSION}",
                payload={"material_id": 263, "force": True, "preserve_human_confirmed": True},
                started_at=now - timedelta(minutes=3),
                finished_at=now - timedelta(minutes=1),
                created_at=now - timedelta(minutes=3),
                result={"status": "failed", "error": "TimeoutError"},
            ))
        async with sessions() as db:
            st = await mds.get_legacy_distillation_upgrade_status(db, 1)
            assert st["has_legacy_upgrades"] is True
            assert st["is_upgrading"] is False
            assert st["recent_failed_count"] == 1
            assert st["last_failure_reason"] and "超时" in st["last_failure_reason"]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_bulk_new_uploads_batch_progress_never_shrinks_and_retry_resets_created_at(tmp_path):
    """Bulk new uploads keep a stable 13/28 denominator instead of shrinking 0/15 -> 0/14,
    and retrying an old failed job refreshes created_at so yesterday's wave isn't pulled in.
    """
    from app.services import material_distillation_service as mds

    engine, sessions = await _make_sessions(tmp_path, "bulk_batch_wave.db")
    try:
        now = utc_now_db()
        wave_t0 = now - timedelta(minutes=8)
        async with sessions.begin() as db:
            db.add(User(id=1, username="bulk_u", email="bulk@test.invalid", hashed_password="x"))
            await db.flush()
            # 28 newly uploaded materials in one contiguous wave
            for i in range(1, 29):
                db.add(Material(
                    id=100 + i,
                    user_id=1,
                    title=f"课程合集 / 讲义{i:02d}.pdf",
                    file_type="pdf",
                    content=f"讲义{i}核心内容：向量数据库检索与注意力机制。" * 8,
                    content_status="extracted",
                ))
            # Plus 1 unrelated old material completed 3 hours ago (must NOT be counted in this 28-file wave)
            db.add(Material(
                id=999,
                user_id=1,
                title="旧资料.pdf",
                file_type="pdf",
                content="旧资料内容。" * 10,
                content_status="extracted",
            ))
            await db.flush()

            db.add(AgentJob(
                id="old-wave-999",
                user_id=1,
                agent=mds.CHAPTER_DISTILL_AGENT,
                task="distill_document",
                scenario=mds.CHAPTER_DISTILL_SCENARIO,
                status="completed",
                run_key=f"docdistill:1:999:old:{mds.EXTRACTOR_VERSION}",
                payload={"material_id": 999},
                created_at=now - timedelta(hours=3),
                started_at=now - timedelta(hours=3),
                finished_at=now - timedelta(hours=2, minutes=55),
                result={"status": "completed"},
            ))

            # 13 completed + 5 running + 10 pending = 28 in the current wave
            for i in range(1, 29):
                mid = 100 + i
                created = wave_t0 + timedelta(seconds=i * 2)
                if i <= 13:
                    st_val = "completed"
                    started = created + timedelta(seconds=5)
                    finished = created + timedelta(seconds=40)
                    res = {"status": "completed"}
                elif i <= 18:
                    st_val = "running"
                    started = now - timedelta(seconds=20)
                    finished = None
                    res = {"phase": "distilling", "segments_done": 1, "segments_total": 2}
                else:
                    st_val = "pending"
                    started = None
                    finished = None
                    res = None
                db.add(AgentJob(
                    id=f"bulk-job-{i:02d}",
                    user_id=1,
                    agent=mds.CHAPTER_DISTILL_AGENT,
                    task="distill_document",
                    scenario=mds.CHAPTER_DISTILL_SCENARIO,
                    status=st_val,
                    run_key=f"docdistill:1:{mid}:h{i}:{mds.EXTRACTOR_VERSION}",
                    payload={"material_id": mid},
                    created_at=created,
                    started_at=started,
                    finished_at=finished,
                    result=res,
                ))

        async with sessions() as db:
            status = await mds.get_legacy_distillation_upgrade_status(db, 1)
            assert status["has_legacy_upgrades"] is False
            assert status["is_upgrading"] is False
            assert status["queued_or_running_count"] == 0
            bp = status["batch_progress"]
            assert bp["is_active"] is True
            assert bp["completed_jobs"] == 13
            assert bp["running_count"] == 5
            assert bp["queued_count"] == 10
            assert bp["total_jobs"] == 28
            assert bp["percent"] >= 46
            assert len(bp["current_titles"]) >= 1
            assert any("讲义" in t for t in bp["current_titles"])

        # Re-queuing a failed job from 2 days ago must refresh created_at to current time
        old_retry_ts = now - timedelta(days=2)
        retry_now = now + timedelta(minutes=1)
        async with sessions.begin() as db:
            mat = await db.get(Material, 999)
            src_h = mds.content_hash(mat.content or "")
            old_run_key = f"docdistill:1:999:{src_h[:16]}:{mds.EXTRACTOR_VERSION}"
            db.add(AgentJob(
                id="retry-old-999",
                user_id=1,
                agent=mds.CHAPTER_DISTILL_AGENT,
                task="distill_document",
                scenario=mds.CHAPTER_DISTILL_SCENARIO,
                status="failed",
                run_key=old_run_key,
                payload={"material_id": 999},
                created_at=old_retry_ts,
                started_at=old_retry_ts,
                finished_at=old_retry_ts + timedelta(minutes=1),
                result={"status": "failed", "error": "TimeoutError"},
            ))
            await db.flush()
            queued = await mds.queue_document_distillation(
                db, 1, 999, source_hash_val=src_h, now=retry_now, delay_seconds=0, force=True,
            )
            assert queued is True
            refreshed = await db.get(AgentJob, "retry-old-999")
            assert refreshed is not None
            assert refreshed.status == "pending"
            assert refreshed.created_at == retry_now
    finally:
        await engine.dispose()
