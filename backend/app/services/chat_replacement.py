"""Stage a retry beside the last pair; only publish it in the final write."""
import uuid

from fastapi import HTTPException
from sqlalchemy import delete, func, select, update

from app.models.chat import ChatMessage, ChatTurn, ChatToolCall
from app.models.chat_ui_block import ChatUIBlock
from app.models.coach_session_state import CoachSessionBatch, CoachSessionState
from app.models.coach_settlement import CoachLessonWakeup, CoachSettlementProposal
from app.models.memory import ConversationSummary
from app.models.session import Conversation

STAGING = 'replacing'


def _same_prompt(old_user: ChatMessage, new_user: ChatMessage) -> bool:
    """Return True when the replacement retries the exact same user prompt."""
    old_text = (old_user.content or "").strip()
    new_text = (new_user.content or "").strip()
    old_images = (old_user.image_data or "").strip()
    new_images = (new_user.image_data or "").strip()
    return old_text == new_text and old_images == new_images


async def _has_submitted_question_set(db, conversation_id: int, message_ids: list[int]) -> bool:
    if not message_ids:
        return False
    from app.models.learning_event import LearningEvent
    from app.services.chat_question_sets import _QSET_SOURCE, _QSET_SUBMITTED_EVENT

    ev_data = LearningEvent.event_data
    found = await db.scalar(select(LearningEvent.id).where(
        LearningEvent.source == _QSET_SOURCE,
        LearningEvent.event_type == _QSET_SUBMITTED_EVENT,
        ev_data['conversation_id'].as_integer() == conversation_id,
        ev_data['message_id'].as_integer().in_(message_ids),
    ).limit(1))
    return found is not None


async def replacement_target(db, conversation_id, reply_id):
    """Only the currently visible, adjacent final question and reply may change."""
    tail = (await db.scalars(select(ChatMessage).where(
        ChatMessage.conversation_id == conversation_id,
        ChatMessage.status != STAGING,
        ChatMessage.is_active_variant.is_(True),
    ).order_by(ChatMessage.id.desc()).limit(2))).all()
    if (len(tail) != 2 or tail[0].id != reply_id or tail[0].role != 'assistant'
            or tail[1].role != 'user' or tail[0].turn_id != tail[1].turn_id):
        raise HTTPException(409, '对话记录已修改，请重新发送。')
    if await _has_submitted_question_set(db, conversation_id, [reply_id]):
        raise HTTPException(409, '这条回答包含已提交的随堂题记录，已保留原答，请新建分支继续。')
    return tail[1], tail[0]


async def discard_lesson_projection(db, uid, conversation_id):
    """A changed source cannot keep its old working card or pending writes."""
    for model in (CoachSessionBatch, CoachSessionState, CoachSettlementProposal, CoachLessonWakeup):
        await db.execute(delete(model).where(
            model.user_id == uid, model.conversation_id == conversation_id))


async def discard_staged_pair(db, conversation_id, turn_id):
    await db.execute(delete(ChatToolCall).where(ChatToolCall.conversation_id == conversation_id,
                                               ChatToolCall.turn_id == turn_id))
    await db.execute(delete(ChatMessage).where(
        ChatMessage.conversation_id == conversation_id, ChatMessage.turn_id == turn_id,
        ChatMessage.status == STAGING))


async def _supersede_turn(db, conv, turn_id: str | None) -> None:
    if not turn_id:
        return
    old = await db.get(ChatTurn, turn_id)
    if old and old.conversation_id == conv.id and old.user_id == conv.user_id:
        # Retain the identity as a tombstone even when a stopped producer
        # finishes late. A retry of its HTTP request must not recreate it.
        old.status = 'superseded'
        if old.study_session_id:
            await db.execute(delete(Conversation).where(
                Conversation.session_id == old.study_session_id,
                Conversation.turn_id == old.id,
            ))


async def publish_replacement(db, conv, turn, reply_id):
    """Called under the user mutation lock, in the same transaction as completion."""
    question, reply = await replacement_target(db, conv.id, reply_id)
    pair = (await db.scalars(select(ChatMessage).where(
        ChatMessage.conversation_id == conv.id, ChatMessage.turn_id == turn.id,
        ChatMessage.status == STAGING).order_by(ChatMessage.id))).all()
    if len(pair) != 2 or pair[0].role != 'user' or pair[1].role != 'assistant':
        raise HTTPException(409, '对话历史已改变，生成已停止')

    # A digest that covered the old answer must never mask the new pair. Keep
    # earlier settlement cursors so those turns aren't learned a second time.
    summary = await db.scalar(select(ConversationSummary).where(
        ConversationSummary.user_id == conv.user_id, ConversationSummary.conversation_id == conv.id))
    if summary:
        previous = (await db.scalars(select(ChatMessage.id).where(
            ChatMessage.conversation_id == conv.id, ChatMessage.id < question.id,
            ChatMessage.status != STAGING,
            ChatMessage.is_active_variant.is_(True),
        ).order_by(ChatMessage.id.desc()).limit(1))).first()
        if previous is None:
            await db.delete(summary)
        else:
            if (summary.covers_until_message_id or 0) > previous:
                summary.compaction_summary = summary.covers_until_message_id = None
            if (summary.digest_until_message_id or 0) > previous:
                summary.digest_until_message_id = previous
                summary.summary = summary.key_points = summary.todo_items = None
                summary.questions_asked = summary.confusions = summary.misconceptions = None
                summary.review_prompts = summary.topics = summary.decisions = summary.open_questions = None
            if (summary.settled_until_message_id or 0) > previous:
                summary.settled_until_message_id = previous
    conv.summary = None
    # Other turns' session evidence still belongs to this lesson. The card
    # reader revalidates each reference, and superseded message batches are cleared.
    # Keep the new turn's staged operations for publish_session_state().
    for model in (CoachSettlementProposal, CoachLessonWakeup):
        await db.execute(delete(model).where(model.user_id == conv.user_id, model.conversation_id == conv.id))

    if _same_prompt(question, pair[0]):
        # Same-question regeneration: preserve the previous assistant reply and its
        # attached UI blocks / tool traces as an inactive historical variant.
        group_id = reply.variant_group_id or str(uuid.uuid4())
        if reply.variant_group_id is None:
            reply.variant_group_id = group_id
            reply.variant_index = int(reply.variant_index or 1)
        if question.variant_group_id is None:
            question.variant_group_id = group_id
            question.variant_index = int(reply.variant_index or 1)
        await db.flush()

        existing_max = await db.scalar(select(func.max(ChatMessage.variant_index)).where(
            ChatMessage.conversation_id == conv.id,
            ChatMessage.variant_group_id == group_id,
            ChatMessage.role == 'assistant',
            ChatMessage.status != STAGING,
        ))
        next_index = max(int(existing_max or 1), int(reply.variant_index or 1)) + 1

        await db.execute(
            update(ChatMessage)
            .where(
                ChatMessage.conversation_id == conv.id,
                ChatMessage.variant_group_id == group_id,
                ChatMessage.status != STAGING,
            )
            .values(is_active_variant=False)
        )
        question.is_active_variant = False
        reply.is_active_variant = False

        await db.execute(delete(CoachSessionBatch).where(
            CoachSessionBatch.user_id == conv.user_id,
            CoachSessionBatch.conversation_id == conv.id,
            CoachSessionBatch.user_message_id == question.id,
        ))
        await _supersede_turn(db, conv, reply.turn_id)

        pair[0].variant_group_id = group_id
        pair[0].variant_index = next_index
        pair[0].is_active_variant = True
        pair[1].variant_group_id = group_id
        pair[1].variant_index = next_index
        pair[1].is_active_variant = True
    else:
        # Edited user prompt: cleanly replace the previous prompt/reply (and any
        # inactive variants that belonged to the previous prompt).
        old_rows = [question, reply]
        if reply.variant_group_id:
            group_rows = (await db.scalars(select(ChatMessage).where(
                ChatMessage.conversation_id == conv.id,
                ChatMessage.variant_group_id == reply.variant_group_id,
                ChatMessage.status != STAGING,
            ))).all()
            seen = {row.id for row in old_rows}
            for row in group_rows:
                if row.id not in seen:
                    old_rows.append(row)
                    seen.add(row.id)
        assistant_ids = [row.id for row in old_rows if row.role == 'assistant']
        if await _has_submitted_question_set(db, conv.id, assistant_ids):
            raise HTTPException(409, '这条回答包含已提交的随堂题记录，已保留原答，请新建分支继续。')
        ids = [row.id for row in old_rows]
        await db.execute(delete(ChatUIBlock).where(ChatUIBlock.conversation_id == conv.id,
                                                   ChatUIBlock.source_message_id.in_(ids)))
        await db.execute(delete(ChatToolCall).where(ChatToolCall.conversation_id == conv.id,
                                                    ChatToolCall.message_id.in_(ids)))
        for old_turn_id in {row.turn_id for row in old_rows if row.turn_id}:
            await _supersede_turn(db, conv, old_turn_id)
        await db.execute(delete(ChatMessage).where(ChatMessage.id.in_(ids)))

    pair[0].status = pair[1].status = 'completed'
    if turn.study_session_id:
        for row in pair:
            db.add(Conversation(session_id=turn.study_session_id, turn_id=turn.id, role=row.role,
                                content=row.content, status='completed', message_type='chat'))
    await db.flush()
