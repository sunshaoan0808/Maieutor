"""Save user long-term memories based on the Coach AI's semantic judgment.

No rigid regex keyword rules decide whether the user asked to remember:
- The Coach AI determines from full conversation semantics whether the user
  explicitly requested remembering (`user_explicitly_requested=True`, saved
  directly as active/confirmed unless sensitive or conflicting) or whether it
  is an unrequested proactive suggestion (`user_explicitly_requested=False`,
  staged for one-click user confirmation).
- Structural security boundaries remain enforced in Python: owner scope,
  existing chat turn, conversation-message grounding across recent user and
  assistant messages (supporting both user-stated facts and Coach-explained
  knowledge points while preventing model hallucinations), valid user-role
  evidence linkage, sensitive/locked conflict staging, and never reviving
  user-rejected memory keys.
"""
from __future__ import annotations

import re
from sqlalchemy import select

from app.models.chat import ChatConversation, ChatMessage
from app.models.memory import UserMemory
from app.services.conversation_digest_service import (
    MemoryCandidate,
    _apply_memory_candidate,
)

_CN_DIGIT_MAP = str.maketrans({
    '〇': '0', '零': '0', '一': '1', '二': '2', '两': '2', '三': '3',
    '四': '4', '五': '5', '六': '6', '七': '7', '八': '8', '九': '9',
    '号': '日',
})
_STOP_BIGRAMS = frozenset({
    '用户', '学习', '计划', '信息', '即可', '左右', '以及', '包括', '包含',
    '可以', '需要', '时间', '目前', '安排', '目标', '范围', '参加', '进行',
    '平时', '基本', '可用', '时段', '已经', '另外', '一共', '这些', '这个',
})


def _normalize_for_grounding(text: str) -> str:
    raw = (text or '').lower().strip()
    raw = re.sub(
        r'([二三四五六七八九])十([一二三四五六七八九])',
        lambda m: m.group(1) + m.group(2),
        raw,
    )
    raw = re.sub(r'([二三四五六七八九])十', lambda m: m.group(1) + '0', raw)
    raw = re.sub(r'十([一二三四五六七八九])', lambda m: '1' + m.group(1), raw)
    raw = raw.replace('十', '10')
    raw = raw.translate(_CN_DIGIT_MAP)
    raw = re.sub(r'[\s，,。；;：:、（）()【】\[\]「」“”"\'·\-—–/]+', '', raw)
    return raw


def _extract_grounding_tokens(value: str) -> list[str]:
    norm = _normalize_for_grounding(value)
    if not norm:
        return []
    tokens: list[str] = []
    seen: set[str] = set()

    def _add(tok: str) -> None:
        if tok and tok not in seen:
            seen.add(tok)
            tokens.append(tok)

    for num in re.findall(r'\d+', norm):
        _add(num)
    for word in re.findall(r'[a-z]{2,}', (value or '').lower()):
        _add(word)
    for chunk in re.findall(r'[\u4e00-\u9fff]{2,}', norm):
        for i in range(len(chunk) - 1):
            bg = chunk[i:i + 2]
            if bg not in _STOP_BIGRAMS:
                _add(bg)
    return tokens


def _grounded_in_conversation_messages(
    value: str,
    messages: list[ChatMessage],
) -> list[ChatMessage]:
    """Verify memory content is grounded in recent user or assistant messages."""
    compact_val = re.sub(r'\s+', '', value)
    norm_val = _normalize_for_grounding(value)
    if not norm_val:
        return []

    eligible = [m for m in messages if (m.content or '').strip()]
    if not eligible:
        return []

    direct_hits = [
        m for m in eligible
        if compact_val in re.sub(r'\s+', '', m.content or '')
        or norm_val in _normalize_for_grounding(m.content or '')
    ]
    if direct_hits:
        return direct_hits[-3:]

    tokens = _extract_grounding_tokens(value)
    if not tokens:
        return []

    norm_corpus_by_msg = [(m, _normalize_for_grounding(m.content or '')) for m in eligible]
    combined = ''.join(text for _, text in norm_corpus_by_msg)
    matched_tokens = [tok for tok in tokens if tok in combined]
    matched_cjk_or_word = [tok for tok in matched_tokens if not tok.isdigit()]

    if len(norm_val) <= 6:
        grounded = len(matched_tokens) >= 1 and (
            len(matched_cjk_or_word) >= 1 or len(matched_tokens) == len(tokens)
        )
    else:
        ratio = len(matched_tokens) / max(len(tokens), 1)
        grounded = (
            len(matched_cjk_or_word) >= 2
            and (len(matched_tokens) >= 3 or ratio >= 0.35)
        )
    if not grounded:
        return []

    scored: list[tuple[int, ChatMessage]] = []
    for m, norm_msg in norm_corpus_by_msg:
        hits = sum(1 for tok in matched_tokens if tok in norm_msg)
        if hits > 0:
            scored.append((hits, m))
    scored.sort(key=lambda pair: (pair[0], pair[1].id), reverse=True)
    return [m for _, m in scored[:3]]


def _evidence_excerpt(value: str, message: ChatMessage) -> str:
    """Keep full user utterances; for multi-sentence assistant replies, focus on matched clauses."""
    content = (message.content or '').strip()
    if not content or message.role != 'assistant':
        return content
    segments = [seg.strip() for seg in re.split(r'[\r\n。！？!?]+', content) if seg.strip()]
    if len(segments) <= 1:
        return content
    compact_val = re.sub(r'\s+', '', value)
    norm_val = _normalize_for_grounding(value)
    direct = [
        seg for seg in segments
        if (compact_val and compact_val in re.sub(r'\s+', '', seg))
        or (norm_val and norm_val in _normalize_for_grounding(seg))
    ]
    if direct:
        return ' / '.join(direct[:3])
    tokens = _extract_grounding_tokens(value)
    if not tokens:
        return content
    scored: list[tuple[int, int, str]] = []
    for idx, seg in enumerate(segments):
        norm_seg = _normalize_for_grounding(seg)
        hits = sum(1 for tok in tokens if tok in norm_seg)
        if hits > 0:
            scored.append((hits, idx, seg))
    if not scored:
        return content
    scored.sort(key=lambda item: (item[0], -item[1]), reverse=True)
    selected = sorted(scored[:3], key=lambda item: item[1])
    return ' / '.join(seg for _, _, seg in selected)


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

        value = str(values['value']).strip()
        key = str(values['key']).strip()
        user_explicitly_requested = bool(values.get('user_explicitly_requested', True))

        max_msg_id = max(user.id, assistant.id)
        recent_messages = list(reversed((await db.scalars(
            select(ChatMessage).where(
                ChatMessage.conversation_id == conversation_id,
                ChatMessage.role.in_(('user', 'assistant')),
                ChatMessage.id <= max_msg_id,
            ).order_by(ChatMessage.id.desc()).limit(24)
        )).all()))

        if re.sub(r'\s+', '', value) in re.sub(r'\s+', '', user.content):
            evidence_user_rows = [user]
            user_rows = {user.id: user}
            evidence_text = user.content[:1000]
        else:
            grounded_rows = _grounded_in_conversation_messages(value, recent_messages)
            if not grounded_rows:
                raise ValueError('memory_value_must_appear_in_user_statement')
            evidence_user_rows = [m for m in grounded_rows if m.role == 'user'] or [user]
            user_rows = {m.id: m for m in recent_messages if m.role == 'user'}
            user_rows[user.id] = user
            excerpts = [_evidence_excerpt(value, m) for m in grounded_rows]
            evidence_text = ' / '.join(text for text in excerpts if text)[:1000]

        item = MemoryCandidate(
            key=key, value=value, category=values.get('category', 'preference'),
            kind='stated', importance='high', sensitive=False,
            evidence_message_ids=[m.id for m in evidence_user_rows],
            evidence_text=evidence_text,
        )
        action = await _apply_memory_candidate(
            db, user_id=user_id, conversation_id=conversation_id,
            user_rows=user_rows, assistant_id=assistant.id, candidate=item,
            enforce_daily_cap=False,
            force_confirmation=not user_explicitly_requested,
            trust_explicit_statement=user_explicitly_requested)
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
