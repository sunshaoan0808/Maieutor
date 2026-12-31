"""Durable, user-confirmed coach write proposals; model calls never mutate domain data."""
from __future__ import annotations
from app.utils.utc import utc_now_db, to_utc_iso

import json
from datetime import datetime
from types import SimpleNamespace
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.chat import ChatActionDraft, ChatConversation, ChatMessage
from app.services.tool_registry import COACH_DRAFT_TOOLS


def serialize_draft(row: ChatActionDraft) -> dict:
    try:
        payload = json.loads(row.payload)
        result = json.loads(row.result_ref) if row.result_ref else None
    except (ValueError, TypeError):
        payload, result = {}, None
    if row.intent == 'propose_study_plan':
        # The complete model-authored plan is already stored in StudyPlanProposal.
        # The tool receipt and SSE card only need a compact locator; replaying
        # dozens of tasks back to the model wastes context and may truncate JSON.
        payload = {
            'goal_title': str(payload.get('goal_title') or ''),
            'material_id': payload.get('material_id'),
            'existing_goal_id': payload.get('existing_goal_id'),
        }
    return {
        'id': row.id, 'conversation_id': row.conversation_id,
        'message_id': row.message_id, 'turn_id': row.turn_id,
        'tool_call_id': row.tool_call_id, 'intent': row.intent,
        'payload': payload, 'status': row.status, 'result': result,
        'created_at': to_utc_iso(row.created_at) if row.created_at else '',
        'decided_at': to_utc_iso(row.decided_at) if row.decided_at else None,
    }


async def create_action_draft(user_id: int, conversation_id: int | None,
                              turn_id: str, tool_call_id: str, intent: str,
                              args: dict, *, sessionmaker=None) -> dict:
    if user_id <= 0 or not conversation_id or not turn_id or not tool_call_id:
        raise ValueError('missing_user_conversation_or_tool_call')
    spec = COACH_DRAFT_TOOLS.get(intent)
    if not spec:
        raise ValueError('unsupported_write_draft')
    payload = spec.validate(args, user_id=user_id)
    if sessionmaker is None:
        from app.database import async_session_maker
        sessionmaker = async_session_maker
    async with sessionmaker() as db:
        if intent == 'propose_study_plan':
            if len(str(tool_call_id)) > 100 or len(str(turn_id)) > 100:
                raise ValueError('plan_tool_call_identity_too_long')
            # Serialize proposal creation before the first read, across both
            # SQLite and PostgreSQL. No Goal/Task writes occur here.
            from app.utils.mutation_lock import lock_user_mutation
            await lock_user_mutation(db, user_id)
        owner = await db.scalar(select(ChatConversation.id).where(
            ChatConversation.id == conversation_id, ChatConversation.user_id == user_id))
        if not owner:
            raise ValueError('conversation_not_owned')
        message = await db.scalar(select(ChatMessage).where(
            ChatMessage.conversation_id == conversation_id,
            ChatMessage.turn_id == str(turn_id),
            ChatMessage.role == 'assistant'))
        if message is None:
            raise ValueError('assistant_turn_not_created')
        row = await db.scalar(select(ChatActionDraft).where(
            ChatActionDraft.user_id == user_id, ChatActionDraft.conversation_id == conversation_id,
            ChatActionDraft.turn_id == str(turn_id), ChatActionDraft.tool_call_id == tool_call_id))
        if row is None:
            if intent in ('create_note', 'create_goal_tasks', 'add_daily_plan_items'):
                # Draft creation never mutates domain tables: human confirmation
                # in decide_action_draft is the write boundary. Only verify that
                # the owned user turn exists (no rigid regex interception).
                request = await db.scalar(select(ChatMessage.content).where(
                    ChatMessage.conversation_id == conversation_id,
                    ChatMessage.turn_id == str(turn_id), ChatMessage.role == 'user'))
                if not request:
                    return {'status': 'not_executed', 'error': 'write_request_not_confirmed', 'tool': intent}
            result = None
            if intent == 'propose_study_plan':
                from app.services.coach_plan_proposals import create_coach_plan_proposal
                result = await create_coach_plan_proposal(
                    db, user_id, conversation_id, str(turn_id), tool_call_id, payload,
                )
            elif intent == 'update_task':
                # Enrich preview card with owned task titles & current planned_date
                # so batch/single date reschedules render cleanly without raw IDs.
                from app.models.goal import Goal, Task
                batch_items = payload.get('tasks') if isinstance(payload.get('tasks'), list) else None
                target_ids = (
                    [int(item['task_id']) for item in batch_items if isinstance(item, dict) and item.get('task_id')]
                    if batch_items
                    else ([int(payload['task_id'])] if payload.get('task_id') else [])
                )
                if target_ids:
                    owned_rows = (await db.scalars(
                        select(Task)
                        .join(Goal, Goal.id == Task.goal_id)
                        .where(Goal.user_id == user_id, Task.id.in_(target_ids))
                    )).all()
                    owned_map = {int(t.id): t for t in owned_rows}
                    if batch_items:
                        for item in batch_items:
                            if not isinstance(item, dict):
                                continue
                            owned_task = owned_map.get(int(item.get('task_id') or 0))
                            if owned_task is not None:
                                if not item.get('current_title'):
                                    item['current_title'] = (owned_task.title or '')[:200]
                                if not item.get('from_date') and owned_task.planned_date is not None:
                                    item['from_date'] = owned_task.planned_date.isoformat()
                    else:
                        owned_task = owned_map.get(int(payload.get('task_id') or 0))
                        if owned_task is not None:
                            if not payload.get('current_title'):
                                payload['current_title'] = (owned_task.title or '')[:200]
                            if not payload.get('from_date') and owned_task.planned_date is not None:
                                payload['from_date'] = owned_task.planned_date.isoformat()
            row = ChatActionDraft(
                user_id=user_id, conversation_id=conversation_id, message_id=message.id,
                turn_id=str(turn_id), tool_call_id=tool_call_id[:128],
                intent=intent, payload=json.dumps(payload, ensure_ascii=False),
                status='pending',
                result_ref=json.dumps(result, ensure_ascii=False) if result else None)
            db.add(row)
            await db.flush()
        await db.commit()
        return serialize_draft(row)


async def get_drafts_for_messages(db: AsyncSession, user_id: int,
                                  conversation_id: int, message_ids: list[int]) -> dict[int, list[dict]]:
    if not message_ids:
        return {}
    rows = (await db.scalars(select(ChatActionDraft).where(
        ChatActionDraft.user_id == user_id,
        ChatActionDraft.conversation_id == conversation_id,
        ChatActionDraft.message_id.in_(message_ids)).order_by(ChatActionDraft.id))).all()
    result: dict[int, list[dict]] = {}
    for row in rows:
        result.setdefault(row.message_id, []).append(serialize_draft(row))
    return result


async def decide_action_draft(db: AsyncSession, user_id: int, draft_id: int,
                              decision: str, edited_payload: dict | None = None) -> dict:
    if decision not in ('confirm', 'dismiss'):
        raise ValueError('unsupported_decision')
    # Acquire a real SQLite write transaction or a PostgreSQL row lock
    # before observing the current draft status.
    from app.utils.mutation_lock import lock_user_mutation
    await lock_user_mutation(db, user_id)
    row = await db.scalar(select(ChatActionDraft).where(
        ChatActionDraft.id == draft_id, ChatActionDraft.user_id == user_id).with_for_update())
    if row is None:
        raise HTTPException(404, '草案不存在')
    if row.status != 'pending':
        return serialize_draft(row)
    if row.intent == 'propose_study_plan':
        if decision == 'confirm':
            raise HTTPException(409, '学习方案必须打开完整预览，再明确确认')
        try:
            linked = json.loads(row.result_ref or '{}')
        except (ValueError, TypeError):
            linked = {}
        proposal_id = linked.get('proposal_id')
        if not isinstance(proposal_id, int):
            raise HTTPException(409, '无法找到关联方案，请重新生成')
        from app.services.study_plan_proposals import dismiss_plan
        await dismiss_plan(db, user_id, proposal_id)
        row.status = 'dismissed'
        row.decided_at = utc_now_db()
        await db.commit()
        return serialize_draft(row)
    if decision == 'dismiss':
        row.status = 'dismissed'
        row.decided_at = utc_now_db()
        await db.commit()
        return serialize_draft(row)

    # Whitelist parameters. An edited payload is NOT permission to supply
    # arbitrary IDs, invoke other intents, or silently modify old records.
    spec = COACH_DRAFT_TOOLS.get(row.intent)
    if not spec:
        raise HTTPException(422, '草案类型不允许写入')
    candidate = edited_payload if edited_payload is not None else json.loads(row.payload)
    try:
        validated = spec.validate(candidate, user_id=user_id)
    except Exception as exc:
        raise HTTPException(422, '草案参数无效') from exc
    from app.services.agent_service import execute_agent_write_draft
    result = await execute_agent_write_draft(db, user_id, row.intent, validated)
    row.payload = json.dumps(validated, ensure_ascii=False)
    row.status = 'confirmed'
    row.result_ref = json.dumps(result, ensure_ascii=False, default=str)[:16000]
    row.decided_at = utc_now_db()
    await db.commit()
    return serialize_draft(row)
