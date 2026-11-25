"""Step-9 real PostgreSQL regression gates; require an explicitly disposable local DB.

Run only with MNEMOX_STEP9_EPHEMERAL_PG=1 and MNEMOX_TEST_POSTGRES_URL
pointing to a dedicated /tmp Unix socket. Never connect to production.
"""
import asyncio
import os
import socket
from datetime import datetime
from uuid import uuid4
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from app.models.user import User
from app.models.coach import CoachPreference, CoachNudge
from app.models.notification import UserNotification
from app.models.agent import AgentJob
from app.services.agent_runtime_worker import AgentRuntimeWorker
from app.services.coach_preference_service import update_coach_preferences, coach_preferences_to_dict
from app.services.coach_proactivity_service import preference_status
from app.services.coach_runtime_service import evaluate_coach_event
import app.services.coach_runtime_service as runtime
import app.utils.mutation_lock as mutation_lock

DB_URL = os.environ.get('MNEMOX_TEST_POSTGRES_URL', '')
ENABLED = (
    os.environ.get('MNEMOX_STEP9_EPHEMERAL_PG') == '1'
    and DB_URL.startswith('postgresql+asyncpg://')
    and 'host=/tmp/' in DB_URL
    and '/mnemox_review?' in DB_URL
)
pytestmark = pytest.mark.skipif(not ENABLED, reason='requires isolated /tmp PostgreSQL test instance')
NOW = datetime(2026, 11, 13, 12, 55)


@pytest_asyncio.fixture
async def pg(monkeypatch):
    if not ENABLED:
        pytest.skip('disposable PostgreSQL required')
    original_connect = socket.socket.connect
    def deny_tcp(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            raise AssertionError('step9 tests prohibit outbound TCP')
        return original_connect(sock, address)
    monkeypatch.setattr(socket.socket, 'connect', deny_tcp)
    engine = create_async_engine(DB_URL, pool_size=5, max_overflow=2)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        yield factory
    finally:
        await engine.dispose()


async def seed(factory):
    marker = uuid4().hex[:12]
    async with factory() as s:
        user = User(username=f'step9_{marker}', email=f'{marker}@eval.invalid',
                    hashed_password='synthetic')
        s.add(user)
        await s.flush()
        uid = int(user.id)
        s.add(CoachPreference(user_id=uid, enabled=True, proactive_enabled=True,
            proactivity_level='medium', proactivity_onboarded=True,
            ai_judgement_enabled=False, time_zone='UTC',
            min_minutes_between_nudges=0, max_nudges_per_day=3))
        await s.commit()
    return uid


def fake_snapshot():
    return {'user_id': 1, 'generated_at': '2026-11-13T12:55:00Z',
        'date': '2026-11-13', 'time_zone': 'UTC', 'coach': {},
        'review': {'due_review_count': 0}, 'tasks': {},
        'learning': {}, 'daily_plan': {}, 'risk_flags': {}}


def candidates():
    return {'items': [{'task_type': 'targeted_practice', 'concept_id': 17,
        'concept_name': 'Concurrency', 'score': 0.62,
        'reason': 'Synthetic gap', 'suggested_action': 'Practice'}]}


@pytest.mark.asyncio
async def test_worker_vs_quiet_patch_lock_order_and_final_choice(pg, monkeypatch):
    uid = await seed(pg)
    worker_locked = asyncio.Event()
    patch_attempted = asyncio.Event()
    original_lock = mutation_lock.lock_user_mutation

    async def gated_lock(session, user_id):
        task_name = asyncio.current_task().get_name()
        if user_id == uid and task_name == 'quiet-patch':
            patch_attempted.set()
        await original_lock(session, user_id)
        if user_id == uid and task_name == 'real-worker' and not worker_locked.is_set():
            worker_locked.set()
            await asyncio.wait_for(patch_attempted.wait(), 8)

    monkeypatch.setattr(mutation_lock, 'lock_user_mutation', gated_lock)
    monkeypatch.setattr(runtime, 'build_learning_snapshot', AsyncMock(return_value=fake_snapshot()))
    monkeypatch.setattr(runtime, 'list_learning_recommendations', AsyncMock(return_value=candidates()))
    worker = AgentRuntimeWorker(pg)

    async def run_worker():
        return await worker._run_user(uid, NOW)

    async def save_quiet():
        await asyncio.wait_for(worker_locked.wait(), 8)
        async with pg() as s:
            result = await update_coach_preferences(s, uid, {'proactivity_level': 'quiet'})
            await s.commit()
            return result['proactivity_level']

    claimed, level = await asyncio.wait_for(asyncio.gather(
        asyncio.create_task(run_worker(), name='real-worker'),
        asyncio.create_task(save_quiet(), name='quiet-patch')), 30)
    assert level == 'quiet' and claimed['claimed'] is True
    async with pg() as s:
        prefs = await s.get(CoachPreference, uid)
        assert prefs.proactivity_level == 'quiet' and prefs.proactive_enabled is False
        assert await s.scalar(select(func.count(AgentJob.id)).where(
            AgentJob.user_id == uid, AgentJob.run_key.like('proactive-learning:%'))) == 1
        assert await s.scalar(select(func.count(CoachNudge.id)).where(
            CoachNudge.user_id == uid)) <= 1
        assert await s.scalar(select(func.count(UserNotification.id)).where(
            UserNotification.user_id == uid, UserNotification.kind == 'coach')) <= 1


@pytest.mark.asyncio
async def test_two_independent_auto_sources_share_actual_quota_and_notifications(pg):
    uid = await seed(pg)
    go = asyncio.Event()
    ready = 0

    async def evaluate(source, serial):
        nonlocal ready
        async with pg() as s:
            event = {'id': None, 'user_id': uid, 'event_type': 'pomodoro.interrupted',
                'source': source, 'severity': 'info',
                'payload': {'task_name': 'Math', 'pomodoro_id': serial}}
            ready += 1
            if ready == 2:
                go.set()
            await asyncio.wait_for(go.wait(), 10)
            result = await evaluate_coach_event(s, uid, event)
            await s.commit()
            return result

    first, second = await asyncio.wait_for(asyncio.gather(
        evaluate('pomodoro', 1), evaluate('frontend', 2)), 30)
    assert sum(bool(item['nudge']) for item in (first, second)) == 1
    assert {item['policy']['reason'] for item in (first, second)} & {
        'skill_concept_cooldown', 'window_cap_reached', 'duplicate_content'}
    async with pg() as s:
        count = await s.scalar(select(func.count(CoachNudge.id)).where(CoachNudge.user_id == uid))
        notices = await s.scalar(select(func.count(UserNotification.id)).where(
            UserNotification.user_id == uid, UserNotification.kind == 'coach'))
        prefs = coach_preferences_to_dict(await s.get(CoachPreference, uid))
        display = await preference_status(s, uid, prefs, NOW)
    assert (count, notices, display['today_nudges_sent'], display['today_nudge_cap']) == (1, 1, 1, 3)


@pytest.mark.asyncio
async def test_two_real_workers_claim_single_window_without_duplicate_write(pg, monkeypatch):
    uid = await seed(pg)
    monkeypatch.setattr(runtime, 'build_learning_snapshot', AsyncMock(return_value=fake_snapshot()))
    monkeypatch.setattr(runtime, 'list_learning_recommendations', AsyncMock(return_value=candidates()))
    worker1, worker2 = AgentRuntimeWorker(pg), AgentRuntimeWorker(pg)
    outcomes = await asyncio.wait_for(asyncio.gather(
        worker1._run_user(uid, NOW), worker2._run_user(uid, NOW)), 30)
    assert sum(bool(x['claimed']) for x in outcomes) == 1
    async with pg() as s:
        jobs = await s.scalar(select(func.count(AgentJob.id)).where(
            AgentJob.user_id == uid, AgentJob.run_key.like('proactive-learning:%')))
        nudges = await s.scalar(select(func.count(CoachNudge.id)).where(CoachNudge.user_id == uid))
        notices = await s.scalar(select(func.count(UserNotification.id)).where(
            UserNotification.user_id == uid, UserNotification.kind == 'coach'))
    assert jobs == 1 and nudges <= 1 and notices == nudges
