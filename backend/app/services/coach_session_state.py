"""Conversation-local teaching evidence. No grades, memory or curriculum writes.

The tool transaction records an ordered proposal. Publication rechecks the
sources and each item's version under the same short lock as chat progress.
The caller owns the publication transaction and decides whether it commits.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field

from sqlalchemy import Integer, String, column, func, literal, select, values
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.chat import ChatConversation, ChatMessage, ChatToolCall, ChatTurn
from app.models.chat_ui_block import ChatUIBlock
from app.services.coach_answer_feedback import feedback_matches_verdict
from app.services.chat_replacement import STAGING
from app.models.coach_session_state import CoachSessionBatch, CoachSessionState
from app.models.learning_event import LearningEvent
from app.models.material import Chapter, Material
from app.models.outcome import OutcomeRetest
from app.models.progress import OutputEvaluation
from app.services.tool_registry import SESSION_STATE_TOOLS
from app.utils.mutation_lock import lock_user_mutation


@dataclass
class _Card:
    revision: int = 0
    focus: dict = field(default_factory=dict)
    observations: dict = field(default_factory=dict)

    def view(self) -> dict:
        return {'revision': self.revision, 'focus': self.focus,
                'observations': sorted(self.observations.values(), key=lambda x: -x['revision'])}


async def _conversation(db, uid, cid):
    return await db.scalar(select(ChatConversation).where(
        ChatConversation.user_id == uid, ChatConversation.id == cid,
        ChatConversation.project_id.is_(None), ChatConversation.is_archived.is_(False))
        .execution_options(populate_existing=True))


async def _current_user(db, uid, cid, turn_id, *, include_staged=False):
    return await db.scalar(select(ChatMessage).join(ChatTurn, ChatTurn.id == ChatMessage.turn_id).where(
        ChatTurn.user_id == uid, ChatTurn.conversation_id == cid, ChatTurn.id == turn_id,
        ChatMessage.conversation_id == cid, ChatMessage.role == 'user',
        ChatMessage.status.in_(('completed', STAGING) if include_staged else ('completed',))
    ).execution_options(populate_existing=True))


def _valid_event(event, cid):
    data = event.event_data or {}
    if (not isinstance(data, dict) or data.get('conversation_id') != cid
            or data.get('revoked') or data.get('retracted')):
        return False
    if event.event_type == 'practice.answered':
        return (event.source in ('coach_chat', 'coach_practice_feedback')
                and all(isinstance(data.get(k), str) and data[k].strip() for k in ('question', 'user_answer')))
    receipt = data.get('receipt') or {}
    return (event.event_type == 'classroom.question_set.submitted' and event.source == 'chat_question_sets'
            and isinstance(receipt, dict) and receipt.get('status') == 'submitted'
            and receipt.get('question_id') == data.get('question_id')
            and receipt.get('committed') is True and receipt.get('route') == 'formal_outcome'
            and receipt.get('attempt_id') == data.get('attempt_id') and bool(data.get('attempt_id'))
            and bool(receipt.get('evaluation_id')))


async def _live_refs(db, uid, cid, evidence):
    """Map each still-verifiable (ref, quote) to its parent material, if any.

    Check literal spans inside the database: an edited message/chapter can keep
    its ID, and reading a card must not load whole textbooks into the worker.
    """
    quotes, attempts = {}, set()
    for e in evidence:
        kind, key = e['ref'].split(':')
        if int(key) > 2147483647:
            continue
        if kind == 'attempt':
            attempts.add(int(key))
        elif e['quote']:
            quotes.setdefault(kind, set()).add((int(key), e['quote']))
    live = {}
    contains = func.strpos if db.get_bind().dialect.name == 'postgresql' else func.instr
    for kind, pairs in quotes.items():
        model = {'message': ChatMessage, 'material': Material, 'chapter': Chapter}[kind]
        pairs = list(pairs)
        for start in range(0, len(pairs), 400):  # stay below SQLite's bind limit
            refs = values(column('id', Integer), column('quote', String)).data(pairs[start:start + 400]).cte('refs')
            stmt = select(refs.c.id, refs.c.quote).select_from(refs).join(model, model.id == refs.c.id)
            if kind == 'message':
                stmt = stmt.add_columns(literal(None)).where(
                    ChatMessage.conversation_id == cid, ChatMessage.role == 'user', ChatMessage.status == 'completed')
            else:
                if kind == 'chapter':
                    stmt = stmt.join(Material, Material.id == Chapter.material_id)
                stmt = stmt.add_columns(Material.id).where(Material.user_id == uid)
            for key, quote, mid in await db.execute(stmt.where(contains(model.content, refs.c.quote) > 0)):
                live[(f'{kind}:{key}', quote)] = mid
    if attempts:
        rows = await db.scalars(_practice_events(uid).where(LearningEvent.id.in_(attempts)))
        for event in rows:
            if _valid_event(event, cid):
                live[(f'attempt:{event.id}', '')] = None
    return live


def _practice_events(uid):
    # Event IDs alone do not prove ownership of the underlying source. A
    # deleted/transferred textbook must also withdraw its attached evidence.
    owned = select(Material.id).where(Material.user_id == uid)
    return select(LearningEvent).where(
        LearningEvent.user_id == uid,
        LearningEvent.material_id.is_(None) | LearningEvent.material_id.in_(owned),
        LearningEvent.chapter_id.is_(None) | LearningEvent.chapter_id.in_(
            select(Chapter.id).where(Chapter.material_id.in_(owned))),
    ).execution_options(populate_existing=True)


async def _load(db, uid, cid):
    row = await db.get(CoachSessionState, (uid, cid), populate_existing=True)
    if row is None:
        return None, _Card()
    previous = row.focus.get('previous_focus') or {}
    items = [row.focus, previous, *row.observations.values()]
    live = await _live_refs(db, uid, cid, [e for item in items for e in item.get('evidence', [])])

    def visible(item):
        return all((e['ref'], e['quote']) in live for e in item.get('evidence', []))

    focus = dict(row.focus) if visible(row.focus) else {}
    if not visible(previous):
        focus.pop('previous_focus', None)
    return row, _Card(row.revision, focus,
                      {k: v for k, v in row.observations.items() if visible(v)})


async def read_session_state(db: AsyncSession, user_id: int, conversation_id: int) -> dict:
    if not conversation_id or await _conversation(db, user_id, conversation_id) is None:
        return _Card().view()
    _, card = await _load(db, user_id, conversation_id)
    return card.view()


def session_state_short_view(state: dict) -> str:
    """Untrusted teaching data for the caller's delimited, dynamic context."""
    focus = state.get('focus') or {}
    lines = [f"本窗版本：{state.get('revision', 0)}"]
    for key, label in (('scope', '本窗主线'), ('point', '正在学'), ('return_to', '回到主线'),
                       ('detour', '临时支线'), ('stop_point', '停点'), ('next_step', '下一步')):
        if focus.get(key):
            lines.append(f'{label}：{focus[key][:54]}')
    observations = state.get('observations') or []
    labels = {'confusion': '疑惑', 'key_point': '核心关系', 'attempt': '作答'}
    statuses = {'open': '待核对', 'explained': '已讲解', 'self_reported': '自述已懂',
                'independent': '有独立证据', 'submitted': '已提交', 'wrong': '判错',
                'correct': '判对', 'partial': '部分正确'}
    for item in observations:
        if item['status'] in ('disputed', 'retracted'):
            quote = next((e['quote'] for e in reversed(item['evidence'])
                          if e['ref'] == f"message:{item['message_id']}"), '')
            lines.append(f'纠正（旧判断停用）：{quote[:68]}')
            break
    for item in observations:
        if item['status'] not in statuses:
            continue
        detail = statuses[item['status']]
        if item['kind'] == 'attempt' and not item.get('independent'):
            if item.get('assessment_source') == 'coach_chat':
                detail = '教练讲评' + detail if item.get('feedback_completed') else '已作答，讲评未确认'
            if item.get('answer_kind') in ('selection', 'conclusion'):
                detail += '，仅有结论，理由待核'
            if item.get('hint_exposure') in ('light', 'heavy', 'solution_revealed'):
                detail += '，得到过帮助'
        lines.append(f"{labels[item['kind']]}（{detail}）：{item['point'][:60]}")
        if sum(map(len, lines)) >= 480:
            break
    return '\n'.join(lines)[:500]


async def _material_reads(db, conv, current):
    """A search hit or reading a sibling chapter does not authorize a citation."""
    reads = set()
    receipts = await db.scalars(select(ChatToolCall.args).where(
        ChatToolCall.user_id == conv.user_id, ChatToolCall.conversation_id == conv.id,
        (ChatToolCall.turn_id == current.turn_id) | (ChatToolCall.message_id < current.id),
        ChatToolCall.tool_name == 'read_material', ChatToolCall.status.in_(('ok', 'cached'))))
    for raw in receipts:
        try:
            args = json.loads(raw)
            mid = int(args['material_id'])
            ref = f"chapter:{int(args['chapter_id'])}" if args.get('chapter_id') else f'material:{mid}'
            reads.add((ref, mid))
        except (ValueError, TypeError, KeyError):
            continue
    return reads


async def _resolve_changes(db, conv, current, card, raw_changes, material_ids):
    selected = set(material_ids or ())
    if conv.material_id:
        selected.add(conv.material_id)
    changes = []
    for index, raw in enumerate(raw_changes):
        change = {k: v.strip() if isinstance(v, str) else v for k, v in raw.items() if v is not None}
        change['index'] = index
        change['evidence'] = [
            {'ref': f'message:{current.id}' if e['ref'] == 'current_user' else e['ref'], 'quote': e['quote'].strip()}
            for e in raw['evidence']]
        changes.append(change)
    live = await _live_refs(db, conv.user_id, conv.id, [e for c in changes for e in c['evidence']])
    if current.status == STAGING:
        # Only this producer may quote its own provisional input. Publication
        # still requires the completed user/assistant pair and fresh evidence.
        for change in changes:
            for e in change['evidence']:
                if e['ref'] == f'message:{current.id}' and e['quote'] and e['quote'] in current.content:
                    live[(e['ref'], e['quote'])] = None
    reads = None
    for change in changes:
        for e in change['evidence']:
            ref, quote = e['ref'], e['quote']
            if (ref, quote) not in live:
                break
            if ref.startswith('message:') and int(ref.split(':')[1]) > current.id:
                break
            if ref.startswith('attempt:') and ref not in card.observations:
                break
            mid = live[ref, quote]
            if mid is not None:
                if mid in selected or ref == f'chapter:{conv.chapter_id}':
                    change['selected_source'] = True
                else:
                    if reads is None:
                        reads = await _material_reads(db, conv, current)
                    if (ref, mid) not in reads:
                        break
        else:
            yield change
            continue
        yield {'index': change['index'], 'error': 'invalid_evidence'}


def _point_id(kind, point):
    normalized = ''.join(point.casefold().split())
    return hashlib.sha256(f'{kind}:{normalized}'.encode()).hexdigest()[:20]


def _merge_evidence(old, extra):
    result = list(old)
    for e in extra:
        if e not in result:
            result.append(e)
    return result


def _checkpoint(focus):
    # Keep just the last course's stopping point, never a recursive stack.
    keys = ('scope', 'point', 'stop_point', 'next_step', 'evidence', 'away_from_bound_scope')
    return {k: focus[k] for k in keys if k in focus}


def _apply(card, change, *, base, message_id, turn_id, revision):
    """Pure item-level compare/merge, shared by preview and publication."""
    op, evidence = change['op'], change['evidence']
    refs = [e['ref'] for e in evidence]
    current = f'message:{message_id}' in refs
    attempt = next((ref for ref in refs if ref.startswith('attempt:')), None)
    source = {'revision': revision, 'turn_id': turn_id, 'message_id': message_id}
    item_id = change.get('item_id')
    kind, point = change.get('kind'), change.get('point')
    if op in ('set_focus', 'set_return_point'):
        item_id = 'focus'
    elif op == 'observe':
        if not kind or not point:
            return {'error': 'missing_point_or_kind'}
        item_id = attempt if kind == 'attempt' else _point_id(kind, point)
    old = card.focus if item_id == 'focus' else card.observations.get(item_id, {})
    if old and old['turn_id'] != turn_id and (old['revision'] > base or old['message_id'] > message_id):
        return {'error': 'conflict', 'item_id': item_id, 'revision': old['revision']}
    for ref in refs:
        if ref.startswith('attempt:'):
            linked = card.observations.get(ref)
            if not linked or linked['status'] in ('disputed', 'retracted'):
                return {'error': 'invalid_evidence'}
    if item_id == 'focus':
        if op == 'set_focus':
            mode, scope = change.get('mode'), change.get('scope')
            if not mode or not point or (mode in ('initial', 'switch') and not scope):
                return {'error': 'missing_focus'}
            if (mode == 'initial' and old.get('scope')) or (mode in ('advance', 'restore') and not old.get('scope')):
                return {'error': 'invalid_transition'}
            if mode == 'advance' and scope and scope != old.get('scope'):
                return {'error': 'switch_required'}
            if mode in ('switch', 'restore') and not current:
                return {'error': 'current_user_required'}
            if mode == 'initial' and not current and not change.get('selected_source'):
                return {'error': 'scope_evidence_required'}
            if mode == 'initial':
                new = {'away_from_bound_scope': False}
            elif mode == 'switch':
                new = {'away_from_bound_scope': True}
                if old.get('scope'):
                    new['previous_focus'] = _checkpoint(old)
            elif mode == 'restore':
                if scope and scope != old['scope']:
                    previous = old.get('previous_focus', {})
                    if scope != previous.get('scope'):
                        return {'error': 'switch_required'}
                    new = {**previous, 'previous_focus': _checkpoint(old)}
                else:
                    new = {k: v for k, v in old.items() if k not in ('detour', 'return_to')}
            else:  # advance within the same scope
                new = dict(old)
            new.update({k: change[k] for k in ('point', 'stop_point', 'next_step') if k in change})
            new.update(scope=scope or old['scope'], mode=mode)
        elif op == 'set_return_point':
            if not current or not change.get('detour') or not change.get('return_to'):
                return {'error': 'missing_return_evidence'}
            new = {**old, 'detour': change['detour'], 'return_to': change['return_to']}
        else:
            return {'error': 'use_set_focus'}
        new['evidence'] = _merge_evidence(new.get('evidence', []), evidence)
        if new == old:
            return {'status': 'duplicate', 'item_id': item_id}
        card.focus = {**new, **source}
    else:
        if (op != 'observe' or kind == 'attempt') and not old:
            return {'error': 'unknown_item'}
        if op in ('revise', 'retract') and not current:
            return {'error': 'current_user_required'}
        if op == 'observe' and kind == 'confusion' and not any(r.startswith('message:') for r in refs):
            return {'error': 'student_quote_required'}
        key_point_changed = (op == 'observe' and kind == 'key_point') or (
            op == 'revise' and old.get('kind') == 'key_point' and point and point != old['point'])
        if key_point_changed and not any(r.startswith(('chapter:', 'material:')) for r in refs):
            return {'error': 'textbook_required'}
        if op == 'observe' and old.get('status') in ('disputed', 'retracted'):
            return {'error': 'correction_requires_revision', 'item_id': item_id}
        status = 'retracted' if op == 'retract' else change.get('status')
        if status in ('disputed', 'self_reported') and not current:
            return {'error': 'current_user_required'}
        if status == 'independent' and not card.observations.get(attempt, {}).get('independent'):
            return {'error': 'verified_attempt_required'}
        if old.get('kind') == 'attempt' and status not in (None, 'disputed', 'retracted'):
            return {'error': 'server_verdict_only'}
        new = dict(old) if old else {'item_id': item_id, 'kind': kind, 'point': point, 'status': 'open'}
        if op == 'revise' and point and new['kind'] != 'attempt':
            new['point'] = point
        if status:
            new['status'] = status
        if new['status'] in ('disputed', 'retracted'):
            new.pop('hypothesis', None)
            if new['kind'] == 'attempt':
                new['independent'] = False
                # A corrected verdict can no longer be the proof that a
                # previously open question was resolved independently.
                for key, item in card.observations.items():
                    if item['status'] == 'independent' and any(e['ref'] == item_id for e in item['evidence']):
                        card.observations[key] = {**item, **source, 'status': 'open'}
        elif change.get('hypothesis'):
            new['hypothesis'] = change['hypothesis']
        new['evidence'] = _merge_evidence(new.get('evidence', []), evidence)
        if new == old:
            return {'status': 'duplicate', 'item_id': item_id}
        card.observations[item_id] = {**new, **source}
    card.revision = revision
    return {'status': 'merged' if old else 'accepted', 'item_id': item_id}


async def execute_session_tool(user_id, conversation_id, turn_id, name, args, *,
                               call_id=None, frozen_revision=0, material_ids=None):
    from app.database import async_session_maker

    args = SESSION_STATE_TOOLS[name].validate(args, user_id=user_id)
    write = name == 'update_session_state'
    async with async_session_maker.begin() as db:
        if write:
            if not call_id or len(call_id) > 128:
                return {'error': 'invalid_call_id'}
            await lock_user_mutation(db, user_id)
        conv = await _conversation(db, user_id, conversation_id)
        current = await _current_user(db, user_id, conversation_id, turn_id, include_staged=True)
        if conv is None or current is None:
            return {'error': 'not_available'}
        _, card = await _load(db, user_id, conversation_id)
        if not write:
            view = card.view()
            items = view.pop('observations')
            if args['item_id']:
                items = [i for i in items if i['item_id'] == args['item_id']]
            if args['view'] == 'observations' or args['item_id']:
                start = args['cursor']
                end = start + args['limit']
                view.update(observations=items[start:end], next_cursor=end if end < len(items) else None)
            return view

        batches = await _turn_batches(db, user_id, current)
        for batch in batches:
            if batch.call_id == call_id:
                return batch.receipt
        if any(batch.result is not None for batch in batches):
            return {'error': 'turn_closed'}
        base = min(frozen_revision, card.revision)
        if args['base_revision'] is not None:
            base = min(base, args['base_revision'])
        revision = card.revision
        if any(e['ref'].startswith('attempt:') for c in args['changes'] for e in c['evidence']):
            await _attach_chat_attempts(db, user_id, current, card, revision + 1)
        # Preview earlier calls in the same turn in order. Only this writer
        # sees pending effects; normal reads still return the published card.
        if batches:
            await _apply_batches(db, user_id, current, card, batches, revision + 1, preview=True)
        operations, results = [], []
        async for change in _resolve_changes(db, conv, current, card, args['changes'], material_ids):
            if 'error' in change:
                results.append(change)
                continue
            result = _apply(card, change, base=base, message_id=current.id, turn_id=turn_id, revision=revision + 1)
            results.append({'index': change['index'], **result})
            if result.get('status') in ('accepted', 'merged'):
                operations.append(change)
        receipt = {'status': 'staged' if operations else 'unchanged', 'revision': revision, 'results': results}
        if all('error' in result for result in results):
            receipt.update(status='rejected', error='no_valid_changes')
        db.add(CoachSessionBatch(user_id=user_id, conversation_id=conversation_id, turn_id=turn_id,
                                 user_message_id=current.id, call_id=call_id, base_revision=base,
                                 operations=operations, receipt=receipt))
        return receipt


async def _save(db, uid, cid, row, card):
    if card.revision == (row.revision if row else 0):
        return
    if row is None:
        row = CoachSessionState(user_id=uid, conversation_id=cid)
        db.add(row)
    row.revision, row.focus, row.observations = card.revision, card.focus, card.observations
    await db.flush()


def _attach(card, event, message_id, turn_id, revision, *, label=None, feedback_completed=False):
    """Preserve each submitted attempt, including earlier failures after a later pass."""
    ref = f'attempt:{event.id}'
    if ref in card.observations:
        return
    data = event.event_data
    formal = event.event_type == 'classroom.question_set.submitted'
    receipt = data['receipt'] if formal else {}
    status = 'submitted'
    if formal and isinstance(receipt.get('passed'), bool):
        status = 'correct' if receipt['passed'] else 'wrong'
    elif event.source == 'coach_chat' and data.get('verdict') in ('correct', 'wrong', 'partial'):
        status = data['verdict']
    card.observations[ref] = {
        'item_id': ref, 'kind': 'attempt', 'status': status,
        'point': (label or data.get('concept_name') or data['question'])[:160],
        'evidence': [{'ref': ref, 'quote': ''}], 'turn_id': turn_id, 'message_id': message_id,
        'revision': revision, 'assessment_source': event.source, 'question_message_id': (
            data.get('question_message_id') or data.get('message_id')),
        'answer_kind': data.get('answer_kind'), 'hint_exposure': (receipt if formal else data).get('hint_exposure'),
        'feedback_completed': feedback_completed,
        'independent': bool(formal and status == 'correct' and receipt.get('l2_credited') is True
                            and receipt.get('hint_exposure') == 'none'),
    }
    card.revision = revision


async def _attach_chat_attempts(db, uid, current, card, revision, *, reply=''):
    cid, turn_id = current.conversation_id, current.turn_id
    events = await db.scalars(_practice_events(uid).where(
        LearningEvent.session_id == turn_id, LearningEvent.source == 'coach_chat',
        LearningEvent.event_type == 'practice.answered'))
    for event in events:
        data = event.event_data
        if (not _valid_event(event, cid) or data.get('turn_id') != turn_id
                or data.get('user_message_id') != current.id
                or data['user_answer'] not in ' '.join(current.content.split())):
            continue
        prompt = await db.scalar(select(ChatMessage.content).where(
            ChatMessage.id == data.get('question_message_id'), ChatMessage.id < current.id,
            ChatMessage.conversation_id == cid, ChatMessage.role == 'assistant',
            ChatMessage.status == 'completed'))
        if prompt is None:
            continue
        if data['question'] not in ' '.join(prompt.split()):
            from app.services.chat_question_sets import free_practice_prompts

            prompts = await free_practice_prompts(db, uid, cid, data['question_message_id'])
            if not any(data['question'] in ' '.join(p.split()) for p in prompts):
                continue
        _attach(card, event, current.id, turn_id, revision,
                feedback_completed=feedback_matches_verdict(reply, data.get('verdict')))


async def _matches_assessment(db, uid, question, receipt):
    """Tie a formal receipt to the actual grading record, not a transport retry."""
    binding = question.get('binding') or {}
    if binding.get('kind') != 'formal_outcome' or binding.get('retest_id') != receipt.get('retest_id'):
        return False
    if receipt.get('retest_id'):
        retest = await db.scalar(select(OutcomeRetest).where(
            OutcomeRetest.id == receipt['retest_id'], OutcomeRetest.user_id == uid,
            OutcomeRetest.task_id == binding.get('task_id'), OutcomeRetest.goal_id == binding.get('goal_id'),
            OutcomeRetest.evaluation_id == receipt.get('evaluation_id'), OutcomeRetest.completed_at.is_not(None)))
        if retest is None:
            return False
        source = retest.source_ref or {}
        passed = {'passed': True, 'failed': False}.get(retest.status)
        verified = retest.evidence_quality == 'answer_key' and retest.answer_without_hints is True
    else:
        # submit_attempt returns the *original* evaluation for equivalent
        # answers, even if the client chose a fresh attempt_id. Link it once.
        evaluation = await db.scalar(select(OutputEvaluation).where(
            OutputEvaluation.id == receipt.get('evaluation_id'), OutputEvaluation.user_id == uid,
            OutputEvaluation.task_id == binding.get('task_id'), OutputEvaluation.attempt_id == receipt['attempt_id']))
        if evaluation is None:
            return False
        source = evaluation.source_ref or {}
        passed = evaluation.passed
        meta = evaluation.assessment_meta or {}
        verified = meta.get('assessment_status') == 'objective_verified' and meta.get('hint_exposure') == 'none'
    return (source.get('question_id') == binding.get('question_id')
            and source.get('revision') == binding.get('question_revision')
            and passed is receipt.get('passed') and (passed is None or verified))


async def attach_question_set_attempts(db, uid, cid, message_id, receipt_ids) -> ChatConversation | None:
    """Return the owned conversation only if new evidence advanced its card."""
    conv = await _conversation(db, uid, cid)
    if conv is None:
        return
    message = await db.scalar(select(ChatMessage).where(
        ChatMessage.id == message_id, ChatMessage.conversation_id == cid,
        ChatMessage.role == 'assistant', ChatMessage.status == 'completed'))
    if message is None:
        return
    row, card = await _load(db, uid, cid)
    revision = card.revision + 1
    receipts = await db.scalars(_practice_events(uid).where(
        LearningEvent.id.in_(receipt_ids),
        LearningEvent.event_type == 'classroom.question_set.submitted',
        LearningEvent.source == 'chat_question_sets'))
    for event in receipts:
        data = event.event_data or {}
        receipt = data.get('receipt') or {}
        if (data.get('conversation_id') != cid or data.get('message_id') != message_id
                or data.get('revoked') or data.get('retracted') or receipt.get('committed') is not True
                or receipt.get('status') != 'submitted' or receipt.get('question_id') != data.get('question_id')
                or not data.get('attempt_id') or receipt.get('attempt_id') != data.get('attempt_id')
                or receipt.get('route') not in ('l1_coach_feedback', 'formal_outcome')):
            continue
        block = await db.scalar(select(ChatUIBlock.payload).where(
            ChatUIBlock.conversation_id == cid, ChatUIBlock.user_id == uid,
            ChatUIBlock.source_message_id == message_id, ChatUIBlock.block_id == data.get('block_id'),
            ChatUIBlock.version == data.get('version')))
        question = next((q for q in (block or {}).get('questions', []) if q['id'] == data['question_id']), None)
        if not question or block.get('kind') != 'question_set' or block.get('action') != 'submit_inline':
            continue
        if receipt.get('route') == 'l1_coach_feedback':
            event = await db.scalar(_practice_events(uid).where(
                LearningEvent.id == receipt.get('learning_event_id'),
                LearningEvent.source == 'coach_practice_feedback', LearningEvent.event_type == 'practice.answered'))
            if event is None:
                continue
            original = event.event_data
            if (original.get('question_message_id') != message_id or original.get('block_id') != data['block_id']
                    or original.get('block_version') != data['version'] or original.get('question') != question['text']
                    or original.get('block_question_id') != data['question_id']
                    or original.get('attempt_id') != data['attempt_id']):
                continue
        elif not await _matches_assessment(db, uid, question, receipt):
            continue
        if _valid_event(event, cid):
            _attach(card, event, message_id, message.turn_id, revision, label=question['text'])
    if card.revision != revision:
        return None
    await _save(db, uid, cid, row, card)
    return conv


def _interrupted(change, current):
    # Keep a learner's literal question/correction. Never record that a reply
    # was delivered, nor publish the model's proposed lesson or explanation.
    evidence = [e for e in change['evidence'] if e['ref'] == f'message:{current.id}']
    if not evidence:
        return None
    if (change['op'] == 'observe' and change.get('kind') == 'confusion'
            and change.get('status') in (None, 'open', 'explained')):
        return {'op': 'observe', 'kind': 'confusion', 'point': evidence[0]['quote'], 'evidence': evidence}
    if change['op'] == 'retract' or (change['op'] == 'revise' and change.get('status') == 'disputed'):
        return {'op': 'revise', 'item_id': change.get('item_id'), 'status': 'disputed', 'evidence': evidence}
    return None


async def _turn_batches(db, uid, current):
    return (await db.scalars(select(CoachSessionBatch).where(
        CoachSessionBatch.user_id == uid, CoachSessionBatch.conversation_id == current.conversation_id,
        CoachSessionBatch.user_message_id == current.id, CoachSessionBatch.turn_id == current.turn_id)
        .order_by(CoachSessionBatch.id).execution_options(populate_existing=True))).all()


async def _apply_batches(db, uid, current, card, batches, revision, *, completed=True, preview=False):
    live = await _live_refs(db, uid, current.conversation_id, [
        e for batch in batches for change in batch.operations for e in change['evidence']])
    for batch in batches:
        results = []
        for operation in batch.operations:
            change = operation if completed else _interrupted(operation, current)
            if not change:
                result = {'error': 'interrupted'}
            elif any((e['ref'], e['quote']) not in live for e in change['evidence']):
                result = {'error': 'source_unavailable'}
            else:
                result = _apply(card, change, base=batch.base_revision, message_id=current.id,
                                turn_id=current.turn_id, revision=revision)
                if not preview and result.get('status') == 'merged':
                    item = card.observations.get(result['item_id'], {})
                    if item.get('kind') == 'attempt' and item.get('status') in ('disputed', 'retracted'):
                        # Withdraw the interpretation for future windows too.
                        # Preserve the answer, objective score and schedule.
                        from app.services.learning_event_service import record_learning_event

                        event_id = int(item['item_id'].split(':')[1])
                        await record_learning_event(db, uid, 'teaching.evidence.revoked', source='coach_chat',
                            session_id=current.turn_id, dedupe_key=f'disputed-attempt:{event_id}',
                            payload={'target_event_id': event_id, 'conversation_id': current.conversation_id})
            results.append({'index': operation['index'], **result})
        if not preview:
            batch.result = {'revision': card.revision, 'results': results}


async def publish_session_state(db: AsyncSession, user_id: int, conversation_id: int, turn_id: str,
                                *, completed: bool) -> dict:
    """Publish once, after durable delivery. No commit, no model, no other-window lookup."""
    uid, cid, turn_id = user_id, conversation_id, str(turn_id)
    await lock_user_mutation(db, uid)
    if await _conversation(db, uid, cid) is None:
        return _Card().view()
    current = await _current_user(db, uid, cid, turn_id)
    row, card = await _load(db, uid, cid)
    if current is None:
        return card.view()
    if completed:
        answer = await db.scalar(select(ChatMessage.content).join(ChatTurn, ChatTurn.id == ChatMessage.turn_id).where(
            ChatTurn.status == 'completed', ChatTurn.stop_reason.is_(None),
            ChatMessage.conversation_id == cid, ChatMessage.turn_id == turn_id,
            ChatMessage.role == 'assistant', ChatMessage.status == 'completed'))
        if not answer or not answer.strip():
            return card.view()
    revision = card.revision + 1
    await _attach_chat_attempts(db, uid, current, card, revision, reply=answer if completed else '')
    batches = [b for b in await _turn_batches(db, uid, current) if b.result is None]
    await _apply_batches(db, uid, current, card, batches, revision, completed=completed)
    await _save(db, uid, cid, row, card)
    await db.flush()
    return card.view()
