"""Immediately remember an explicitly instructed user fact, with evidence gates.

No LLM-supplied text can authorize a memory on its own. The current user
message is loaded from an owner-scoped durable chat turn and must explicitly
ask to remember the proposed verbatim value. Sensitive or conflicting facts
remain staged, except grounded routine learning-progress updates, which share
the digest's silent replacement policy. Rejected keys are never revived.
"""
from __future__ import annotations

import re
from sqlalchemy import select

from app.models.chat import ChatConversation, ChatMessage
from app.models.memory import UserMemory
from app.services.conversation_digest_service import MemoryCandidate, _apply_memory_candidate

_REMEMBER_INTENT = re.compile(
    r'^\s*(?:请(?:你)?|麻烦(?:你)?|帮我|请帮我|你帮我)?\s*'
    r'(?:记住|记下|记一下|记得|保存这个(?:偏好|事实))'
)
_EN_NATURAL_REMEMBER = re.compile(
    r'^\s*(?:please\s+)?remember\s+(?:that\s+)?(?!:)',
    re.I,
)
_NEGATIVE = re.compile(
    r'^\s*(?:(?:不要|别|不需要|无需|禁止)\s*(?:记住|记下|保存)|'
    r'(?:do\s+not|don\'t|never)\s+remember\b)',
    re.I,
)


async def remember_direct_statement(user_id: int, conversation_id: int | None,
                                    turn_id: str, values: dict, *, sessionmaker=None) -> dict:
    if not conversation_id or not turn_id or user_id <= 0:
        raise ValueError('owned_chat_turn_required')
    if sessionmaker is None:
        from app.database import async_session_maker
        sessionmaker = async_session_maker
    async with sessionmaker() as db:
        conv = await db.scalar(select(ChatConversation.id).where(
            ChatConversation.id == conversation_id, ChatConversation.user_id == user_id))
        if conv is None:
            raise ValueError('conversation_not_owned')
        user = await db.scalar(select(ChatMessage).where(
            ChatMessage.conversation_id == conversation_id,
            ChatMessage.turn_id == str(turn_id), ChatMessage.role == 'user'))
        assistant = await db.scalar(select(ChatMessage).where(
            ChatMessage.conversation_id == conversation_id,
            ChatMessage.turn_id == str(turn_id), ChatMessage.role == 'assistant'))
        if not user or not assistant or not user.content:
            raise ValueError('turn_evidence_missing')
        if _NEGATIVE.search(user.content):
            raise ValueError('explicit_remember_request_required')
        if not _REMEMBER_INTENT.search(user.content) and not _EN_NATURAL_REMEMBER.search(user.content):
            # Colon-prefixed English commands must match the entire literal command and its
            # arguments on the owned turn, not a model-proposed substring.
            from app.services.explicit_coach_action import explicit_coach_action
            if explicit_coach_action(user.content) != ('remember', values):
                raise ValueError('explicit_remember_request_required')
        value = values['value'].strip()
        if re.sub(r'\s+', '', value) not in re.sub(r'\s+', '', user.content):
            raise ValueError('memory_value_must_appear_in_user_statement')
        key = values['key'].strip()
        item = MemoryCandidate(
            key=key, value=value, category=values.get('category', 'preference'),
            kind='stated', importance='high', sensitive=False,
            evidence_message_ids=[user.id], evidence_text=user.content[:1000],
        )
        action = await _apply_memory_candidate(
            db, user_id=user_id, conversation_id=conversation_id,
            user_rows={user.id: user}, assistant_id=assistant.id, candidate=item,
            enforce_daily_cap=False)
        if not action:
            return {'status': 'already_saved_or_rejected', 'value': value}
        record = await db.scalar(select(UserMemory).where(
            UserMemory.user_id == user_id, UserMemory.memory_key == key,
            UserMemory.source_conversation_id == conversation_id,
        ).order_by(UserMemory.id.desc()))
        await db.commit()
        if str(item.category or "").lower() in ("style", "preference", "habit", "weakness"):
            try:
                from app.services.learner_dna_distillation_service import queue_learner_dna_distillation
                queued_dna = await queue_learner_dna_distillation(db, int(user_id), reason="remember_tool")
                if queued_dna:
                    await db.commit()
                    from app.services.coach_idle_digest_worker import trigger_idle_digest_wakeup
                    trigger_idle_digest_wakeup("learner_dna_remember")
            except Exception:
                await db.rollback()
        return {'status': action, 'id': record.id if record else None,
                'value': value, 'review_status': record.review_status if record else None}
