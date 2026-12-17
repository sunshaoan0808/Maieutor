"""Opt-in idle discovery on the existing durable understanding queue and budget."""
import json
from datetime import timedelta

from sqlalchemy import func, or_, select

from app.config import settings
from app.models.agent import AgentJob
from app.models.chat import ChatConversation, ChatMessage, ChatTurn
from app.models.learning_event import LearningEvent
from app.models.session import StudySession
from app.models.understanding import UnderstandingPreference
from app.models.user import User
from app.services.experience_service import fingerprint, public_experience, refresh_experiences
from app.services.hypothesis_service import PROMPT_VERSION
from app.utils.mutation_lock import lock_user_mutation
from app.utils.utc import utc_now_db
from app.services.agent_job_recovery_service import STALE_STREAM_SECONDS, active_streaming_message


def discovery_window(live):
    """One shared bounded input for deduplication, model extraction and fencing."""
    chosen, size = [], 0
    for row in sorted(live, key=lambda r: (r.recorded_at or r.first_seen_at, r.id), reverse=True):
        if not row.payload.get('eligible'):
            continue
        text = json.dumps(public_experience(row), ensure_ascii=False)
        if size + len(text) > 20000:
            continue
        chosen.append(row)
        size += len(text)
        if len(chosen) == 60:
            break
    return chosen


def discovery_versions(live):
    return {r.id: r.source_version for r in discovery_window(live)}


async def is_idle(db, user_id, *, now=None):
    now = now or utc_now_db()
    user = await db.get(User, user_id, populate_existing=True)
    if not user or not user.is_active:
        return False
    if await db.scalar(select(StudySession.id).where(StudySession.user_id == user_id,
                                                   StudySession.ended_at.is_(None)).limit(1)):
        return False
    if await db.scalar(select(ChatTurn.id).where(ChatTurn.user_id == user_id,
        or_(ChatTurn.status != 'streaming',
            ChatTurn.updated_at >= now - timedelta(seconds=STALE_STREAM_SECONDS)),
        ChatTurn.status.notin_(['completed', 'interrupted', 'failed', 'cancelled', 'superseded'])).limit(1)):
        return False
    if await db.scalar(select(ChatMessage.id).join(ChatConversation).where(
        ChatConversation.user_id == user_id,
        active_streaming_message(now - timedelta(seconds=STALE_STREAM_SECONDS))).limit(1)):
        return False
    cutoff = now - timedelta(seconds=settings.MEMORY_CONSOLIDATION_IDLE_SECONDS)
    for model, column in ((ChatConversation, ChatConversation.updated_at),
                          (ChatTurn, ChatTurn.updated_at), (LearningEvent, LearningEvent.timestamp)):
        latest = await db.scalar(select(func.max(column)).where(model.user_id == user_id))
        if latest and latest > cutoff:
            return False
    return True


async def ensure_consolidation_ready(db, user_id, payload):
    pref = await db.get(UnderstandingPreference, user_id, populate_existing=True)
    if not settings.MEMORY_CONSOLIDATION_ENABLED or not pref or not pref.analysis_enabled:
        raise ValueError('understanding_consolidation_disabled')
    if pref.revision != payload.get('scheduled_preference_revision'):
        raise ValueError('understanding_consolidation_preference_changed')
    if not await is_idle(db, user_id):
        raise ValueError('understanding_consolidation_user_active')


async def schedule_consolidation_once(factory, *, after_user_id=0, limit=8, now=None):
    """Return a round-robin cursor. Unchanged inputs never spend another model call."""
    if not settings.MEMORY_CONSOLIDATION_ENABLED or not settings.UNDERSTANDING_ENABLED:
        return {'scheduled': 0, 'cursor': after_user_id}
    from app.services.understanding_runtime import transaction, enqueue_understanding
    now = now or utc_now_db()
    limit = max(1, min(50, limit))
    async with factory() as db:
        users = list((await db.scalars(select(UnderstandingPreference.user_id).join(User,
            User.id == UnderstandingPreference.user_id).where(User.is_active.is_(True),
            UnderstandingPreference.analysis_enabled.is_(True),
            UnderstandingPreference.user_id > after_user_id).order_by(UnderstandingPreference.user_id).limit(limit))).all())
    scheduled = 0
    for uid in users:
        async with transaction(factory) as db:
            await lock_user_mutation(db, uid)
            pref = await db.get(UnderstandingPreference, uid, populate_existing=True)
            if not pref or not pref.analysis_enabled or not await is_idle(db, uid, now=now):
                continue
            latest = await db.scalar(select(AgentJob).where(AgentJob.user_id == uid,
                AgentJob.agent == 'understanding', AgentJob.task.in_(['analyze', 'consolidate']))
                .order_by(AgentJob.created_at.desc(), AgentJob.id).limit(1))
            if latest and (latest.status in {'pending', 'running'} or
                latest.created_at > now - timedelta(seconds=settings.MEMORY_CONSOLIDATION_INTERVAL_SECONDS)):
                continue
            live, _ = await refresh_experiences(db, uid, now=now)
            versions = discovery_versions(live)
            if not versions:
                continue
            cutoff = now - timedelta(seconds=settings.MEMORY_CONSOLIDATION_IDLE_SECONDS)
            if any(r.recorded_at and r.recorded_at > cutoff for r in discovery_window(live)):
                continue
            digest = fingerprint({'sources': versions, 'preference': pref.revision, 'prompt': PROMPT_VERSION})
            key = 'consolidate:' + digest
            existing = await db.scalar(select(AgentJob.id).where(AgentJob.user_id == uid,
                AgentJob.run_key == 'understanding:' + key))
            if existing:
                continue
            job = await enqueue_understanding(db, uid, task='consolidate', run_key=key,
                payload={'source_versions': versions, 'scheduled_preference_revision': pref.revision})
            scheduled += bool(job)
    return {'scheduled': scheduled, 'cursor': users[-1] if len(users) == limit else 0}
