"""Owner-scoped coach history, tool receipts, and lossless-first compaction."""
from __future__ import annotations

import json
import logging
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import pairwise

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.chat import ChatConversation, ChatMessage, ChatToolCall, ChatTurn
from app.models.memory import ConversationSummary
from app.services.context_builder import ContextBundle, estimate_tokens
from app.services.conversation_digest import DIGEST_MAX_CHARS
from app.utils.mutation_lock import lock_user_mutation
from app.utils.prompt_safety import wrap_untrusted_context

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class HistoryMessage:
    id: int
    role: str
    content: str
    # Verify the original text before publishing, excluding temporary receipts
    # and exercise prompts. A filtered or unfinished turn breaks the prefix.
    source_text: str | None = field(default=None, repr=False, compare=False)
    excluded_before: bool = field(default=False, repr=False, compare=False)

    def wire(self) -> dict:
        return {'role': self.role, 'content': self.content}


async def load_coach_history(db: AsyncSession, user_id: int, conversation_id: int | None,
                             *, exclude_turn_id: str | None = None, include_last_exercise: bool = False,
                             before_message_id: int | None = None) -> list[HistoryMessage]:
    """Never trust client-supplied history; scope it to owned, persisted messages."""
    if conversation_id is None:
        return []
    conv = await db.scalar(select(ChatConversation.id).where(
        ChatConversation.id == conversation_id, ChatConversation.user_id == user_id))
    if conv is None:
        raise HTTPException(status_code=404, detail='对话不存在')
    # Keep the same owner/turn-filtered snapshot for budget selection and
    # recovery. A watermark alone cannot prove what will reach the model.
    # Project text only: historical image blobs are not part of this view.
    stmt = select(ChatMessage.id, ChatMessage.role, ChatMessage.content, ChatMessage.status, ChatMessage.turn_id).where(
        ChatMessage.conversation_id == conversation_id,
        ChatMessage.role.in_(('user', 'assistant')),
        ChatMessage.status.in_(('completed', 'interrupted', 'streaming')),
        ChatMessage.is_active_variant.is_(True))
    exclude = str(exclude_turn_id) if exclude_turn_id is not None else None
    if before_message_id is not None:
        stmt = stmt.where(ChatMessage.id < before_message_id)
    rows = []
    excluded_id = None
    for row in await db.execute(stmt.order_by(ChatMessage.id)):
        if row.status == 'streaming' or (exclude is not None and row.turn_id == exclude):
            # A replay or overlapping stream can leave a temporary hole. Never
            # reintroduce the excluded turn or claim coverage past it.
            excluded_id = excluded_id or row.id
        elif (row.content or '').strip():
            rows.append(row)
    # The last five assistant messages carry compact tool receipts; a detailed
    # result is recovered through get_tool_result by owner and record ID.
    assistants = [m.id for m in rows if m.role == 'assistant'][-5:]
    receipt_by_id: dict[int, list[ChatToolCall]] = defaultdict(list)
    if assistants:
        from app.services.tool_registry import SESSION_STATE_TOOLS

        receipts = (await db.scalars(select(ChatToolCall).where(
            ChatToolCall.tool_name.not_in(tuple(SESSION_STATE_TOOLS)),
            ChatToolCall.user_id == user_id, ChatToolCall.conversation_id == conversation_id,
            ChatToolCall.message_id.in_(assistants)).order_by(
                ChatToolCall.round, ChatToolCall.call_index))).all()
        for item in receipts:
            receipt_by_id[item.message_id].append(item)
    out = []
    for message in rows:
        content = message.content
        if message.id in receipt_by_id:
            summaries = [f'{receipt.result_digest}（记录 #{receipt.id}；可用 get_tool_result 展开）'
                         for receipt in receipt_by_id[message.id]]
            content += '\n\n[本轮查询记录]\n' + '\n'.join(summaries) + '\n[/本轮查询记录]'
        # Direct and converted cards have no model tool receipt. Check the actual
        # block instead; free_practice_prompts excludes bank and scheduled items.
        if (include_last_exercise and message is rows[-1] and message.status == 'completed'
                and message.role == 'assistant'):
            from app.services.chat_question_sets import free_practice_prompts
            prompts = await free_practice_prompts(db, user_id, conversation_id, message.id)
            if prompts:
                content += '\n' + wrap_untrusted_context('上轮可见随堂练习原题（讲评以此为准）',
                    '\n\n'.join(prompts[:5]), source='previous_exercise')
        out.append(HistoryMessage(message.id, message.role, content, source_text=message.content,
                                  excluded_before=excluded_id is not None and message.id > excluded_id))
    # The Messages API requires a user-leading history; preserve full turn pairs.
    first_user = next((i for i, message in enumerate(out) if message.role == 'user'), len(out))
    return out[first_user:]


async def persist_tool_receipts(user_id: int, conversation_id: int | None,
                                turn_id: str, records: list[dict], *,
                                stop_reason: str | None = None, sessionmaker=None) -> None:
    if not conversation_id or (not records and not stop_reason):
        return
    if sessionmaker is None:
        from app.database import async_session_maker
        sessionmaker = async_session_maker
    async with sessionmaker() as db:
        conv = await db.scalar(select(ChatConversation).where(
            ChatConversation.id == conversation_id, ChatConversation.user_id == user_id))
        if conv is None:
            raise HTTPException(404, '对话不存在')
        response = await db.scalar(select(ChatMessage).where(
            ChatMessage.conversation_id == conversation_id, ChatMessage.turn_id == str(turn_id),
            ChatMessage.role == 'assistant'))
        if response is None:
            raise HTTPException(409, '对话回复不存在')
        turn = await db.get(ChatTurn, str(turn_id))
        if turn and turn.user_id == user_id and stop_reason:
            turn.stop_reason = stop_reason[:24]
        existing = set((await db.scalars(select(ChatToolCall.call_id).where(
            ChatToolCall.user_id == user_id, ChatToolCall.conversation_id == conversation_id,
            ChatToolCall.turn_id == str(turn_id)))).all())
        for r in records:
            call_id = str(r['call_id'])[:128]
            if call_id in existing:
                continue
            existing.add(call_id)
            db.add(ChatToolCall(
                user_id=user_id, conversation_id=conversation_id,
                message_id=response.id, turn_id=str(turn_id),
                call_id=call_id, round=int(r.get('round', 0)),
                call_index=int(r.get('call_index', 0)),
                tool_name=str(r.get('tool_name', ''))[:80],
                args=json.dumps(r.get('args', {}), ensure_ascii=False),
                status=str(r.get('status', 'error'))[:20],
                result_text=str(r.get('result_text', ''))[:32000],
                result_digest=str(r.get('result_digest', ''))[:300],
                sources=json.dumps(r.get('sources', []), ensure_ascii=False),
                draft_id=r.get('draft_id'), duration_ms=int(r.get('duration_ms', 0)),
            ))
        await db.commit()


async def tool_process_for_messages(db: AsyncSession, user_id: int, conversation_id: int,
                                    messages: list[ChatMessage]) -> dict[int, list[dict]]:
    ids = [message.id for message in messages if message.role == 'assistant']
    if not ids:
        return {}
    from app.services.tool_registry import SESSION_STATE_TOOLS

    records = (await db.scalars(select(ChatToolCall).where(
        ChatToolCall.tool_name.not_in(tuple(SESSION_STATE_TOOLS)),
        ChatToolCall.user_id == user_id,
        ChatToolCall.conversation_id == conversation_id,
        ChatToolCall.message_id.in_(ids)).order_by(
            ChatToolCall.round, ChatToolCall.call_index))).all()
    result: dict[int, list[dict]] = defaultdict(list)
    for entry in records:
        try:
            args = json.loads(entry.args or '{}')
            sources = json.loads(entry.sources or '[]')
        except ValueError:
            args, sources = {}, []
        from app.services.tool_registry import COACH_DRAFT_TOOLS, COACH_READ_TOOLS
        spec = COACH_READ_TOOLS.get(entry.tool_name) or COACH_DRAFT_TOOLS.get(entry.tool_name)
        result[entry.message_id].append({
            'call_id': entry.call_id, 'tool': entry.tool_name,
            'label': (spec.label if spec else entry.tool_name), 'preview': str(args.get('query', ''))[:160],
            'status': entry.status, 'summary': entry.result_digest,
            'duration_ms': entry.duration_ms, 'round': entry.round,
            'sources': sources if isinstance(sources, list) else [],
        })
    return result


IMAGE_TOKEN_RESERVE = 1024


def estimate_wire_messages(messages: list[dict]) -> int:
    """One estimator for coach preparation and actual protocol tool rounds.

    Reserve visual tokens per image, independent of base64 transport size.
    """
    images = 0

    def without_base64(value):
        nonlocal images
        if isinstance(value, dict):
            if value.get('type') in ('image_url', 'input_image', 'image'):
                images += 1
                return '[image]'
            return {key: without_base64(part) for key, part in value.items()}
        if isinstance(value, list):
            return [without_base64(item) for item in value]
        return value
    wire = json.dumps(without_base64(messages), ensure_ascii=False, default=str)
    return estimate_tokens(wire) + images * IMAGE_TOKEN_RESERVE


@dataclass(frozen=True)
class CoachContextPlan:
    effective: int
    fixed: int
    extras_cap: int
    tool_tokens: int
    compress_at: int
    compact_to: int


def plan_context_budget(provider, system_prompt: str, current: dict, *,
                        tool_declarations: list[dict] | None = None,
                        system_tokens_floor: int = 0) -> CoachContextPlan:
    """Fixed = system + current + tools + pure safety guard + 32 response tokens."""
    from app.ai.model_profile import compute_budget, resolve_profile
    profile = getattr(provider, 'model_profile', None) or resolve_profile(
        getattr(provider, 'base_url', ''), getattr(provider, 'model', 'unknown'),
        user={'context_window': getattr(provider, 'max_context_tokens', None)})
    tool_tokens = estimate_tokens(json.dumps(tool_declarations or [], ensure_ascii=False)) if tool_declarations else 0
    budget = compute_budget(profile, tool_tokens=tool_tokens)
    fixed = (max(estimate_tokens(system_prompt), system_tokens_floor)
             + estimate_wire_messages([current]) + tool_tokens + budget.safety_margin + 32)
    if fixed > budget.effective_context:
        raise HTTPException(422, '当前问题与必要指令超过上下文上限，请缩短问题或提高模型的上下文上限。')
    extras_cap = max(0, min(12000, budget.effective_context // 10,
                            (budget.compress_at - fixed) // 2))
    return CoachContextPlan(budget.effective_context, fixed, extras_cap, tool_tokens,
                            budget.compress_at, budget.compact_to)


def coach_tool_declarations(provider, enabled_tools: dict | None = None) -> list[dict]:
    codec = getattr(provider, 'codec', None)
    if codec is None or not enabled_tools:
        return []
    from app.services.tool_registry import coach_tool_schema
    return [coach_tool_schema(spec, codec.protocol) for spec in enabled_tools.values()]


async def proactive_compact_conversation(db: AsyncSession, user_id: int,
                                         conversation_id: int) -> bool:
    """70% proactive digest using the same budget as send, not a fake tiny prompt."""
    history = await load_coach_history(db, user_id, conversation_id)
    if not history:
        return False
    from app.ai.base import close_provider_safely
    from app.ai.factory import AIProviderFactory
    from app.services.tool_registry import (
        COACH_DRAFT_TOOLS,
        COACH_PRACTICE_TOOLS,
        COACH_READ_TOOLS,
    )

    provider = await AIProviderFactory.create_provider(
        db=db, user_id=user_id, scenario='chat_main')
    try:
        tools = {**COACH_READ_TOOLS, **COACH_DRAFT_TOOLS, **COACH_PRACTICE_TOOLS}
        declarations = coach_tool_declarations(provider, tools)
        current = {'role': 'user', 'content': ''}
        plan = plan_context_budget(provider, '', current, tool_declarations=declarations,
                                   system_tokens_floor=2000)
        _, _, count = await prepare_context_window(
            db, user_id, conversation_id, history, current, '',
            provider, trigger_ratio=0.7, plan=plan, extras_tokens=plan.extras_cap)
        return count > 0
    finally:
        await close_provider_safely(provider)


async def get_tool_receipt(db: AsyncSession, user_id: int, receipt_id: int):
    from app.services.tool_registry import SESSION_STATE_TOOLS

    return await db.scalar(select(ChatToolCall).where(
        ChatToolCall.tool_name.not_in(tuple(SESSION_STATE_TOOLS)),
        ChatToolCall.id == receipt_id, ChatToolCall.user_id == user_id))


@dataclass(frozen=True)
class _HistoryWindow:
    rows: list[HistoryMessage]
    digest: str = ''
    through: int | None = None
    compacted: int = 0
    fallback: str | None = None


def _digest_fragment(text: str) -> str:
    return ('[较早对话的 AI 累计摘要]\n'
            + wrap_untrusted_context('对话历史摘要', text, source='conversation_digest')
            + '\n[/较早对话的 AI 累计摘要]')


def _recent(rows: list[HistoryMessage], cap: int, *, target: int | None = None) -> list[HistoryMessage]:
    """Keep a contiguous suffix, moving the cut only to a user boundary.

    When compressing, aim for compact_to but favor ten recent turns if they
    fit. This is a soft floor, never a limit on short turns or large windows.
    """
    start = len(rows)
    turns = cost = 0
    for index in range(len(rows) - 1, -1, -1):
        row = rows[index]
        cost += estimate_wire_messages([row.wire()])
        if cost > cap:
            break
        if row.role == 'user':
            if target is not None and cost > target and turns >= 10:
                break
            start = index
            turns += 1
    return rows[start:]


def _compaction_state(summary: ConversationSummary | None) -> tuple[int | None, str | None]:
    # The other producers may create the row while compression is in flight.
    # They do not invalidate our work unless this exact pair changed.
    return (summary.covers_until_message_id, summary.compaction_summary) if summary else (None, None)


async def _compact(db: AsyncSession, user_id: int, conversation_id: int, provider,
                   snapshot: tuple[int | None, str | None], existing: str,
                   dropped: list[HistoryMessage]) -> tuple[str, str]:
    from app.ai.structured import ensure_complete_response
    from app.i18n import user_locale
    from app.services.behavior_evidence_service import resolve_analysis_time_zone
    from app.services.coach_time_service import current_time_line
    from app.services.conversation_digest import digest_history_slice
    from app.services.distillation_policy_service import (
        build_digest_policy_prompt,
        get_distillation_policy,
    )

    # Snapshot primitive values, then release the read transaction while the
    # external model runs. Never carry an ORM summary across this boundary.
    owner = await db.scalar(select(ChatConversation.id).where(
        ChatConversation.id == conversation_id, ChatConversation.user_id == user_id))
    if owner is None:
        raise HTTPException(status_code=404, detail='对话不存在')
    zone, origin = await resolve_analysis_time_zone(db, user_id)
    locale = await user_locale(db, user_id)
    time_line = current_time_line(zone, unknown_time_zone=(origin != 'coach_preference'))
    digest_policy_prompt = build_digest_policy_prompt(await get_distillation_policy(db, user_id))
    await db.rollback()
    try:
        updated = await digest_history_slice(provider=provider, previous=existing,
                                             messages=dropped, time_line=time_line, locale=locale,
                                             conversation_id=conversation_id,
                                             policy_prompt=digest_policy_prompt)
        ensure_complete_response(provider)
        if not updated or not updated.strip():
            raise RuntimeError('incomplete coach digest')
    except Exception as exc:  # noqa: BLE001 - a provider failure must not block the reply
        logger.warning('Coach digest failed without advancing cursor: %s', type(exc).__name__)
        return '', 'fallback_trim'

    # The user mutation lock also reserves SQLite's writer. A no-op UPDATE
    # of the conversation would spuriously refresh its last activity time.
    await lock_user_mutation(db, user_id)
    owner_stmt = select(ChatConversation.id).where(
        ChatConversation.id == conversation_id, ChatConversation.user_id == user_id)
    owner = await db.scalar(owner_stmt.with_for_update())
    if owner is None:
        await db.rollback()
        raise HTTPException(status_code=404, detail='对话不存在')
    summary = await db.scalar(select(ConversationSummary).where(
        ConversationSummary.user_id == user_id,
        ConversationSummary.conversation_id == conversation_id
    ).execution_options(populate_existing=True))
    if _compaction_state(summary) != snapshot:
        # Another digest won the race. Its durable coverage must not regress.
        await db.rollback()
        return '', 'concurrent_digest'

    if dropped[-1].source_text is not None:
        # The first compression can race a truncate before a summary row even
        # exists. Compare the new interval, not just its IDs (SQLite reuses
        # them). Appends beyond our frozen endpoint are harmless.
        actual = await db.execute(select(ChatMessage.id, ChatMessage.role, ChatMessage.content).where(
            ChatMessage.conversation_id == conversation_id,
            ChatMessage.id.between(dropped[0].id, dropped[-1].id),
            ChatMessage.role.in_(('user', 'assistant')),
            ChatMessage.status.in_(('completed', 'interrupted')),
            ChatMessage.is_active_variant.is_(True)).order_by(ChatMessage.id))
        if [row for row in actual if row.content.strip()] != [(m.id, m.role, m.source_text) for m in dropped]:
            await db.rollback()
            raise HTTPException(409, '对话记录已修改，请重新发送。')

    if summary is None:
        summary = ConversationSummary(user_id=user_id, conversation_id=conversation_id)
        db.add(summary)
    summary.compaction_summary = updated
    summary.covers_until_message_id = dropped[-1].id
    await db.flush()
    return updated, 'digest'


async def _select_window(db: AsyncSession, user_id: int, conversation_id: int | None,
                         history: list[HistoryMessage], provider, plan: CoachContextPlan, *,
                         trigger_ratio: float = 0.8, extras_tokens: int = 0,
                         compact_status: dict | None = None) -> _HistoryWindow:
    fixed = plan.fixed + extras_tokens
    cap = plan.compress_at - fixed - 1
    trigger = min(plan.compress_at, int(plan.effective * trigger_ratio)) - fixed
    if not history or estimate_wire_messages([row.wire() for row in history]) < trigger:
        return _HistoryWindow(history)

    def fallback(reason, *, compacted=0, through=None):
        if compact_status is not None and not compacted:
            phase = 'concurrent_digest' if reason == 'concurrent_digest' else 'fallback_trim'
            compact_status.update(phase=phase, summarized_messages=0)
        return _HistoryWindow(_recent(history, cap), through=through, compacted=compacted, fallback=reason)

    def with_digest(fragment, through, uncovered, count=0):
        # The whole uncovered suffix is mandatory. Overlap with already
        # covered originals is useful when a larger window permits it.
        cost = estimate_tokens(fragment + '\n')
        available = cap - cost
        if available < 0 or (uncovered and estimate_wire_messages([r.wire() for r in uncovered]) > available):
            return fallback('digest_over_budget', compacted=count, through=through)
        recent = _recent(history, available, target=plan.compact_to - fixed - cost)
        kept = recent if len(recent) >= len(uncovered) else uncovered
        if not kept and _recent(history, cap):
            return fallback('digest_over_budget', compacted=count, through=through)
        return _HistoryWindow(kept, fragment, through, count)

    if not conversation_id:
        return fallback('fallback_trim')
    overhead = estimate_tokens(_digest_fragment('') + '\n')
    if cap <= overhead:
        # Even a one-character digest could not be sent. Do not pay for one.
        return fallback('digest_over_budget')

    summary = await db.scalar(select(ConversationSummary).where(
        ConversationSummary.user_id == user_id,
        ConversationSummary.conversation_id == conversation_id).execution_options(populate_existing=True))
    snapshot = _compaction_state(summary)
    through, existing = snapshot
    covered = 0
    if through and existing and existing.strip():
        # A missing endpoint or a cut in the middle of a pair cannot authorize
        # skipping any original. Never overwrite a newer window from a retry.
        if through > history[-1].id:
            return fallback('stale_history', through=through)
        covered = next((i + 1 for i, row in enumerate(history) if row.id == through), 0)
        if covered and history[covered - 1].excluded_before:
            return fallback('excluded_turn', through=through)
        if covered < len(history) and history[covered].role != 'user':
            covered = 0
    pending = history[covered:]
    reserve = max(overhead, min(DIGEST_MAX_CHARS, plan.effective // 10))
    if covered:
        fragment = _digest_fragment(existing)
        digest_tokens = estimate_tokens(fragment + '\n')
        available = trigger - 1 - digest_tokens
        if not pending or estimate_wire_messages([row.wire() for row in pending]) <= available:
            return with_digest(fragment, through, pending)
        # If the actual prefix is larger than our default reservation, keeping
        # all pending messages would stall compaction on every follow-up.
        reserve = max(reserve, digest_tokens)

    kept = _recent(pending, trigger - reserve - 1, target=plan.compact_to - fixed - reserve)
    dropped = pending[:len(pending) - len(kept)]
    if not dropped:
        return fallback('digest_over_budget', through=through)
    if dropped[-1].excluded_before:
        return fallback('excluded_turn', through=through)
    updated, phase = await _compact(db, user_id, conversation_id, provider, snapshot,
                                    existing if covered else '', dropped)
    if not updated:
        return fallback(phase)
    count = len(dropped)
    if compact_status is not None:
        compact_status.update(phase=phase, summarized_messages=count)
    return with_digest(_digest_fragment(updated), dropped[-1].id, kept, count)


async def prepare_context_window(db: AsyncSession, user_id: int, conversation_id: int | None,
                                 history: list[HistoryMessage], current: dict,
                                 system_prompt: str, provider, *,
                                 trigger_ratio: float = 0.8,
                                 plan: CoachContextPlan | None = None,
                                 extras_tokens: int = 0,
                                 compact_status: dict | None = None) -> tuple[list[dict], str, int]:
    """Compatibility path for proactive compaction and non-tiered prompts."""
    plan = plan or plan_context_budget(provider, system_prompt, current)
    window = await _select_window(db, user_id, conversation_id, history, provider, plan,
                                  trigger_ratio=trigger_ratio, extras_tokens=extras_tokens,
                                  compact_status=compact_status)
    if window.digest:
        system_prompt += '\n' + window.digest
    return [row.wire() for row in window.rows] + [current], system_prompt, window.compacted


def _digest_rejection(prompt: str, digest: str, diag: dict) -> str | None:
    if diag.get('degraded_to_safe_fallback') or not diag.get('verification_ok'):
        return 'verification_failed'
    name = 'conversation_digest'
    if name in diag.get('isolated_fragments', ()):
        return 'digest_isolated'
    if name in diag.get('trimmed_fragments', ()):
        return 'digest_trimmed'
    if (name not in diag.get('included_fragments', ()) or name in diag.get('dropped_fragments', ())
            or digest not in prompt):
        return 'digest_missing'
    return None


async def assemble_history_window(
    db: AsyncSession, user_id: int, conversation_id: int | None,
    history_rows: list[HistoryMessage], current: dict, provider, *,
    assemble: Callable[[list[dict], str], tuple[str, ContextBundle, dict]],
    tool_declarations: list[dict] | None,
    compact_status: dict | None = None, independent: bool = False,
) -> tuple[str, list[dict], ContextBundle, CoachContextPlan, int]:
    """Select and verify the actual request for both streaming and sync chat.

    The callback replaces (including clears) its digest fragment each time.
    Only a verified, intact fragment may stand in for the covered prefix.
    """
    history = [] if independent else history_rows
    raw = [row.wire() for row in history]
    prompt, bundle, base_diag = assemble(raw, '')
    degraded = base_diag.get('degraded_to_safe_fallback')
    if degraded:
        # No tools will go to the provider on a degraded turn. Reserving
        # their schemas here would crowd out the very history we need.
        tool_declarations = None
    plan = plan_context_budget(provider, prompt, current, tool_declarations=tool_declarations)
    if degraded:
        # No second pass can silently re-enable tools after this decision.
        window = _HistoryWindow(_recent(history, plan.compress_at - plan.fixed - 1))
    else:
        window = await _select_window(db, user_id, conversation_id, history, provider, plan,
                                      compact_status=compact_status)
    rows = window.rows
    reason = window.fallback
    if window.digest:
        candidate, candidate_bundle, diag = assemble([row.wire() for row in rows], window.digest)
        reason = _digest_rejection(candidate, window.digest, diag)
        if not reason:
            # Tier changes can grow the prompt beyond the original plan.
            growth = estimate_tokens(candidate) - estimate_tokens(prompt)
            if plan.fixed + growth + estimate_wire_messages([r.wire() for r in rows]) >= plan.compress_at:
                reason = 'digest_over_budget'
            else:
                prompt, bundle = candidate, candidate_bundle
                plan = plan_context_budget(provider, prompt, current, tool_declarations=tool_declarations)

    if reason:
        # Restore from the same snapshot, never a fresh query that could
        # include the turn being retried. No second model call or cursor write.
        if window.digest:
            rows = _recent(history, plan.compress_at - plan.fixed - 1)
        recovered = [row.wire() for row in rows]
        restored, restored_bundle, diag = assemble(recovered, '')
        # The first, digest-free prompt was verified with a larger history
        # reservation. Prefer it if optional material admitted on reassembly
        # would crowd out a recent pair or force an unnecessary downgrade.
        growth = estimate_tokens(restored) - estimate_tokens(prompt)
        fits = plan.fixed + growth + estimate_wire_messages(recovered) < plan.compress_at
        base_ok = base_diag.get('verification_ok') and not base_diag.get('degraded_to_safe_fallback')
        restored_ok = diag.get('verification_ok') and not diag.get('degraded_to_safe_fallback')
        if not base_ok or (fits and restored_ok):
            prompt, bundle = restored, restored_bundle
            plan = plan_context_budget(provider, prompt, current, tool_declarations=tool_declarations)
            if not fits:
                rows = _recent(rows, plan.compress_at - plan.fixed - 1)

    selected = bool(window.digest and not reason)
    bundle.diagnostics['history_window'] = {
        'independent': independent,
        'available_messages': len(history),
        'first_message_id': rows[0].id if rows else None,
        'last_message_id': rows[-1].id if rows else None,
        'retained_messages': len(rows),
        'retained_turns': sum(a.role == 'user' and b.role == 'assistant' for a, b in pairwise(rows)),
        'digest_included': selected,
        'digest_status': ('included' if selected else 'trimmed' if reason == 'digest_trimmed'
                          else 'dropped' if window.digest or window.through else 'absent'),
        'covers_until_message_id': window.through if selected else None,
        'candidate_until_message_id': window.through,
        'summarized_messages': window.compacted,
        'fallback_reason': reason,
        'uncovered_messages': 0 if selected else len(history) - len(rows),
    }
    messages = raw if rows is history else [row.wire() for row in rows]
    return prompt, [*messages, current], bundle, plan, window.compacted
