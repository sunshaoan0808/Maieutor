"""Server-selected chat actions. The model may propose content, never a write target."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
import hashlib
import json
import logging
import re

import anyio
from fastapi import HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy import select

from app.ai.base import close_provider_safely
from app.ai.factory import AIProviderFactory
from app.ai.structured import parse_structured_json
from app.ai.tool_compat import provider_tools_available
from app.config import settings
from app.i18n import t
from app.models.chat import ChatConversation, ChatMessage, ChatTurn
from app.models.material import Chapter, Material
from app.services import chat_question_sets as cards
from app.services.agent_execution_stream import execution_event_stream
from app.services.chat_artifact_scope import ChatArtifactScope
from app.services.chat_progress import chat_request_hash, save_chat_progress
from app.services.chat_tool_dispatch import build_coach_tool_dispatcher
from app.services.question_action import (
    QuestionAction, generate_question_values, local_question_values, question_intent,
    question_guidance, text_card_candidate, validate_question_values, with_recent_stems,
)
from app.services.tool_registry import coach_tools_for_skill
from app.utils.mutation_lock import lock_user_mutation
from app.utils.prompt_safety import wrap_untrusted_context

logger = logging.getLogger(__name__)
_DRAFT_COMMANDS = {'create_note', 'add_daily_plan_items', 'create_goal_tasks'}


@dataclass(frozen=True)
class ChatAction:
    name: str
    question: QuestionAction | None = None
    arguments: dict | None = None
    preceding_explanation: str = ''
    explain_first: bool = False

    @property
    def kind(self):
        return {'present_question_set': 'question_set', 'present_mindmap': 'mindmap'}.get(self.name)


_MINDMAP_NOUN = re.compile(r'(?:思维导图|知识导图|导图|脑图|知识图谱|\bmind\s*maps?\b)', re.I)
_MINDMAP_ACTION = re.compile(
    r'(?:画|绘|绘制|做|生成|整理|梳理|总结|归纳|建立|列|来|给|出|建|构建|整理成|做成|画成|画个|来个|来张)'
    r'|\b(?:draw|make|create|generate|build|render|show)\b',
    re.I,
)
_MINDMAP_EXPLAIN_FIRST = re.compile(
    r'(?:先(?:帮我|给我)?(?:讲|解释|梳理|说明|介绍|分析|过一遍|推导)|'
    r'(?:讲完|解释完|说明完|梳理完)[^，,；;。！？?\n]{0,20}(?:再|然后|顺便))',
    re.I,
)


def _mindmap_request(message: str) -> str:
    # A separate no-quiz clause is neither a topic nor a refusal of a map.
    return re.sub(r'[,，;；。]\s*(?:请)?(?:别|不要|不用|无需)再?(?:考我|出题|追问|提问)[。！!\s]*$', '', message)


def _mindmap_action(message: str) -> ChatAction | None:
    """Detect explicit mindmap requests without false-blocking words like 区别/识别."""
    from app.services.learning_intent import negated_at, parse_turn_constraints, strip_quoted_spans

    raw = _mindmap_request(message or '').strip()
    if not raw or len(raw) > 220 or '\n' in raw:
        return None
    stripped = strip_quoted_spans(raw).strip()
    if not stripped:
        return None
    turn = parse_turn_constraints(raw)
    if turn.is_translation_or_quote or turn.intent == 'stop':
        return None
    noun_matches = list(_MINDMAP_NOUN.finditer(stripped))
    if not noun_matches:
        return None
    # Reject definitional/how-to questions about mindmaps themselves ("怎么画思维导图？", "思维导图是什么？").
    if re.search(
        r'(?:怎么|如何|怎样|为什么|什么是|什么叫|示例|翻译|改写)[^，,。！？?\n]{0,16}(?:思维导图|知识导图|导图|脑图|知识图谱|mind\s*maps?)',
        stripped, re.I,
    ):
        return None
    if re.search(
        r'(?:思维导图|知识导图|导图|脑图|知识图谱|mind\s*maps?)[^，,。！？?\n]{0,12}(?:是什么|怎么画|如何画|有用吗|好不好|的原理|是什么原理)',
        stripped, re.I,
    ):
        return None
    if re.search(r'\b(?:what is|how to|why|translate|example of)\b.{0,24}\bmind\s*maps?\b', stripped, re.I):
        return None
    # Check local negation on the mindmap cue or action verb (never raw substring `别` inside 区别/识别!).
    for nm in noun_matches:
        if negated_at(stripped, nm.start()):
            return None
        # Allow style modifiers like "不要太复杂的思维导图", while blocking "不要画思维导图" / "不用导图".
        prefix = stripped[max(0, nm.start() - 18):nm.start()]
        if re.search(r'(?:不要|不想|不用|无需|别|禁止|不需要)(?:再|给我|帮我)?(?:画|做|生成|绘制|用|看|给|要)?\s*$', prefix):
            return None
        if re.search(r'\b(?:no|without|don\'t|do not|skip|avoid)\s+(?:a\s+)?(?:draw|make|create|generate|use|show)?\s*$', prefix, re.I):
            return None
    if not _MINDMAP_ACTION.search(stripped):
        return None
    for am in _MINDMAP_ACTION.finditer(stripped):
        if negated_at(stripped, am.start()):
            after_verb = stripped[am.end():am.end() + 24]
            if _MINDMAP_NOUN.search(after_verb):
                return None
    # Split compound requests ("先讲一下第二章，再帮我画一张思维导图") so explanation runs first.
    clauses = [c.strip() for c in re.split(r'[，,；;。！？?\n]+', stripped) if c.strip()]
    explain_first = False
    if len(clauses) >= 2 and not _MINDMAP_NOUN.search(clauses[0]) and _MINDMAP_EXPLAIN_FIRST.search(clauses[0]):
        explain_first = True
    return ChatAction('present_mindmap', explain_first=explain_first)


def requested_action(body, skill, question: QuestionAction | None) -> ChatAction | None:
    if body._resume_source_turn_id or body.image_data or not body.conversation_id:
        return None
    if body.action == 'mindmap' and not skill:
        return ChatAction('present_mindmap')
    if body.chat_mode not in ('normal', 'coach', 'project', None) and not skill:
        return None
    if question and not question.error:
        return ChatAction('present_question_set', question=question)
    if skill and skill.get('id') == 'roadmap' and skill.get('source') != 'custom':
        from app.services.roadmap_action import is_roadmap_edit
        if is_roadmap_edit(body.message, skill):
            return ChatAction('prepare_roadmap_changes')
    if not skill:
        from app.services.roadmap_action import is_plain_roadmap_edit
        if body.chat_mode != 'project' and is_plain_roadmap_edit(body.message):
            return ChatAction('prepare_roadmap_changes')
        if mindmap_act := _mindmap_action(body.message):
            return mindmap_act
        from app.services.explicit_coach_action import explicit_coach_action
        if request := explicit_coach_action(body.message):
            return ChatAction(request[0], arguments=request[1])
        # Literal lists and single-task commands work without native tools.
        # Discussions and multi-step plans still belong to the main coach.
        from app.services.agent_service import literal_plan_request, write_request_kind
        kind = write_request_kind(body.message)
        if kind == 'add_daily_plan_items' and literal_plan_request(body.message):
            return ChatAction(kind)
        if (kind in ('add_daily_plan_items', 'create_goal_tasks')
                and re.fullmatch(r'[^:：\n]{1,28}[:：]\s*[^\n?？]{1,120}', body.message.strip())
                and not re.search(r'然后|顺便|再帮我|或者|还是|\band then\b', body.message, re.I)):
            return ChatAction(kind)
    return None


def offer_candidate(body, skill, move, reply, eligible):
    return bool(settings.CHAT_QUESTION_SETS_ENABLED and body.conversation_id and not skill
                and not body._resume_source_turn_id and not body.image_data
                and move['teaching_move'] not in ('independent_check', 'pause', 'answer_directly')
                and move.get('allow_questions', 1) > 0
                and eligible
                and text_card_candidate(reply))


def without_extra_request(text: str) -> str:
    """Never silently slice model prose; follow-up limits are enforced via prompt policy."""
    return text


async def guard_lesson_stream(stream, *, no_followup, records):
    """Pass streamed chunks through immediately without regex tail truncation."""
    from app.utils.async_cleanup import close_stream

    del no_followup, records
    try:
        async for chunk in stream:
            if chunk:
                yield chunk
    finally:
        await close_stream(stream)


async def delivery_events(uid: int, conversation_id: int, turn_id: str) -> list[dict]:
    """Only advertise committed, owner-readable blocks. Also used for replay."""
    from app.database import async_session_maker
    async with async_session_maker() as db:
        row = (await db.execute(select(ChatMessage.id, ChatMessage.content, ChatTurn.context_diagnostics, ChatTurn.status)
            .join(ChatTurn, ChatTurn.id == ChatMessage.turn_id).where(
                ChatTurn.user_id == uid, ChatTurn.conversation_id == conversation_id,
                ChatMessage.conversation_id == conversation_id, ChatMessage.turn_id == turn_id,
                ChatMessage.role == 'assistant'))).one_or_none()
        if not row:
            return []
        blocks = await cards.blocks_for_messages(db, uid, conversation_id, [row.id])
        ref = dict(conversation_id=conversation_id, turn_id=turn_id, message_id=row.id)
        events = [dict(type='ui_block_created', kind=b['kind'], block_id=b['block_id'], **ref)
                  for b in blocks.get(row.id, ())]
        try:
            metadata = json.loads(row.context_diagnostics or '{}')
        except (TypeError, ValueError):
            metadata = {}
        if not isinstance(metadata, dict):
            return events
        if (not events and row.status == 'completed' and settings.CHAT_QUESTION_SETS_ENABLED
                and metadata.get('question_card_offer') == hashlib.sha256(row.content.encode()).hexdigest()):
            events.append(dict(type='question_card_available', **ref))
        if preview := metadata.get('roadmap_preview_path'):
            events.append(dict(type='roadmap_draft_ready', preview_path=preview, **ref))
        if metadata.get('requested_action') in _DRAFT_COMMANDS:
            from app.services.coach_drafts import get_drafts_for_messages
            drafts = await get_drafts_for_messages(db, uid, conversation_id, [row.id])
            events.extend(dict(type='draft_created', draft=d) for d in drafts.get(row.id, []) if d['status'] == 'pending')
        if metadata.get('requested_action') == 'remember':
            from app.models.memory import ChatMemoryEvent, UserMemory
            memories = (await db.execute(select(ChatMemoryEvent, UserMemory).join(
                UserMemory, UserMemory.id == ChatMemoryEvent.memory_id).where(
                    ChatMemoryEvent.user_id == uid, UserMemory.user_id == uid,
                    ChatMemoryEvent.conversation_id == conversation_id,
                    ChatMemoryEvent.message_id == row.id))).all()
            events.extend({'type': 'memory_created', 'memory': {
                'id': memory.id, 'value': memory.memory_value, 'status': event.action,
                'review_status': memory.review_status,
            }} for event, memory in memories if memory.review_status in ('confirmed', 'staged'))
        if metadata.get('requested_action') == 'web_search' and metadata.get('action_status') in ('found', 'empty'):
            consulted = metadata.get('consulted')
            web = consulted.get('web') if isinstance(consulted, dict) else None
            if isinstance(web, list):
                events.append({'type': 'web_search_results', 'results': web})
        if metadata.get('requested_action') and (status := metadata.get('action_status')):
            events.append(dict(type='action_result', tool=metadata['requested_action'], status=status))
        return events


async def convert_offered_question(db, uid: int, message_id: int) -> dict:
    """The client only supplies a message ID. Never trust client-authored question bindings."""
    row = (await db.execute(select(ChatMessage, ChatTurn).join(ChatTurn, ChatTurn.id == ChatMessage.turn_id)
        .join(ChatConversation, ChatConversation.id == ChatMessage.conversation_id).where(
            ChatMessage.id == message_id, ChatMessage.role == 'assistant', ChatMessage.status == 'completed',
            ChatTurn.user_id == uid, ChatTurn.status == 'completed', ChatTurn.conversation_id == ChatConversation.id,
            ChatConversation.user_id == uid, ChatConversation.is_archived.is_(False)))).one_or_none()
    if not row or not settings.CHAT_QUESTION_SETS_ENABLED:
        raise HTTPException(404, '没有可转换的练习')
    message, turn = row
    cid, tid = message.conversation_id, turn.id
    original = await db.scalar(select(ChatMessage.content).where(
        ChatMessage.conversation_id == cid, ChatMessage.turn_id == tid, ChatMessage.role == 'user'))
    candidate = text_card_candidate(message.content)
    if (not original or not question_intent(original)[2]
            or not candidate or json.loads(turn.context_diagnostics or '{}').get('question_card_offer')
            != hashlib.sha256(message.content.encode()).hexdigest()):
        raise HTTPException(409, '这条消息不能转换为练习题卡')
    await db.rollback()
    result = await cards.create_coach_question_set(uid, cid, tid, candidate,
        expected_format='single_choice', expected_count=1, conversion_message_id=message_id)
    if result.get('status') != 'presented':
        raise HTTPException(409, '无法转换该题，请换一道练习')
    return {'status': 'presented', 'block_id': result['block_id']}


async def _local_card(db, uid, body, question, material_ids, task_id):
    """Pick and bind a bank exercise in one transaction; never expose the key to the model."""
    cid, tid = body.conversation_id, str(body.turn_id)
    async with db.begin():
        await lock_user_mutation(db, uid)
        if not re.search(r'重做|再做一遍|再来一次原题|\b(?:repeat|redo|same question)\b', body.message, re.I):
            question = await with_recent_stems(db, uid, cid, question)
        values = await local_question_values(db, user_id=uid, conversation_id=cid, action=question,
                                             message=body.message, material_ids=material_ids, task_id=task_id)
        if not values:
            return None, question
        # Only a fresh, standalone bank question can establish no preceding
        # assistance. A prior explanation, replay or earlier lesson may cue it.
        prior_assistant = await db.scalar(select(ChatMessage.id).where(
            ChatMessage.conversation_id == cid, ChatMessage.role == 'assistant',
            (ChatMessage.turn_id.is_(None) | (ChatMessage.turn_id != tid)),
        ).limit(1))
        unaided_delivery = not prior_assistant and not question.explain_first and not body.replace_reply_id
        source_id = await db.scalar(select(ChatMessage.id).where(
            ChatMessage.conversation_id == cid, ChatMessage.turn_id == tid, ChatMessage.role == 'assistant'))
        if not source_id:
            raise HTTPException(409, '原会话已更新')
        prompts, refs = [], []
        for i, (item, qid) in enumerate(zip(values['questions'], values['_question_ids'], strict=True), 1):
            source = await cards._owned_question(db, uid, qid)
            mid = await db.scalar(select(Chapter.material_id).where(Chapter.id == source.chapter_id))
            revision = cards._content_revision(source)
            binding = cards.QuestionItemBinding(kind='summary_cited', material_id=mid, chapter_id=source.chapter_id,
                                                question_id=qid, task_id=task_id, content_revision=revision,
                                                hint_exposure='none' if unaided_delivery else 'unknown')
            prompts.append(cards.QuestionPromptV2(id=i, **item, binding=binding))
            refs.append(cards.QuestionSource(material_id=mid, chapter_id=source.chapter_id,
                                             question_id=qid, revision=revision[:16]))
        result = await cards.create_submittable_question_set(db, uid, cid, title=values['title'], questions=prompts,
            source_refs=refs, source_message_id=source_id, block_id=cards.coach_question_block_id(uid, cid, tid))
        return {'status': 'presented', 'block_id': result['block_id'], 'question_count': len(prompts)}, question


async def _generated_values(provider, action, skill, message, context, uid):
    """Prefer a single native declaration. At most one repair; no domain writes here."""
    from app.ai.turn_runtime import request_action_candidate
    from app.services.mindmap_action import generate_mindmap_values
    remaining = 2
    q = action.question
    spec = coach_tools_for_skill(skill)[action.name]
    if (getattr(provider, 'codec', None) and getattr(provider, 'model_profile', None)
            and provider.supports_tool_calling() and provider_tools_available(provider)):
        remaining -= 1
        instructions = f'只调用 {spec.name} 一次，按用户语言生成内容。不要输出答案、解析或已完成声明。'
        if q:
            instructions += f'请在一张卡里提供恰好 {q.count} 题，题型：{q.format or "自选"}。多题须逐步深入。'
            instructions += question_guidance(q)
        else:
            instructions += '只提供标题、分支和节点内容，至少展开三层。不要添加资料编号或图片链接。'
        if context:
            instructions += wrap_untrusted_context('学习范围（只用作资料）', context)
        raw = await request_action_candidate(provider, spec, message=message, instructions=instructions)
        if raw is not None:
            try:
                if isinstance(raw, str):
                    raw = (text_card_candidate(raw) if q else None) or parse_structured_json(raw)
                if q:
                    return validate_question_values(raw, q)
                candidate = spec.validate(raw, user_id=uid)
                if any(child.get('children') for group in candidate['branches'] for child in group['children']):
                    return candidate
            except ValueError:
                # The only repair is on the candidate, before the first write.
                pass
    if q:
        return await generate_question_values(provider, action=q, message=message, context=context,
                                              max_attempts=remaining)
    return await generate_mindmap_values(provider, message=message, context=context, max_attempts=remaining)


async def _generation_context(db, uid, body, material_ids, chapter_id):
    """Read only after a local miss. Never substitute an image inventory or a book for a chapter."""
    if chapter_id:
        from app.services.chapter_source import chapter_passage, chapter_source_text
        row = (await db.execute(select(Chapter, Material).join(Material).where(
            Chapter.id == chapter_id, Material.id.in_(material_ids), Material.user_id == uid))).one_or_none()
        if not row:
            return ''
        chapter, material = row
        if (material.content_status in {'image', 'failed', 'error'}
                or chapter.content_status in {'image', 'failed', 'error', 'scanned'}):
            return ''
        text = (await chapter_source_text(db, material, chapter)).strip()
        excerpt = await chapter_passage(db, uid, chapter_id, text, body.message, max_chars=6000)
        return f'{chapter.title}\n{excerpt}'[:6000] if excerpt else ''
    if re.search(r'本章|这一?章|当前章|\bthis chapter\b', body.message, re.I):
        return ''
    if material_ids:
        from app.services.pdf_ocr_service import filter_legacy_ocr
        excerpts = []
        for material in await db.scalars(select(Material).where(
                Material.user_id == uid, Material.id.in_(material_ids[:6])).order_by(Material.id)):
            if material.content_status in {'image', 'failed', 'error', 'scanned'}:
                continue
            text = (material.content or '').strip()
            if text.startswith('[P.') and (material.file_type or '').lower().lstrip('.') == 'pdf':
                text = await filter_legacy_ocr(db, material, text)
            if text.strip():
                excerpts.append(f'{material.title}\n{text[:6000 // min(6, len(material_ids))]}')
        return '\n'.join(excerpts)[:6000]
    if '《' in body.message or re.search(r'这份资料|所选资料|\bthis material\b', body.message, re.I):
        return ''
    # Direct actions persist short receipts (including clarification requests) as
    # completed messages. A receipt is not a lesson to base the next question on.
    recent = (await db.execute(select(ChatMessage.role, ChatMessage.content, ChatTurn.context_diagnostics)
        .join(ChatTurn, ChatTurn.id == ChatMessage.turn_id).where(
            ChatTurn.user_id == uid, ChatTurn.conversation_id == body.conversation_id,
            ChatTurn.status == 'completed', ChatTurn.id != str(body.turn_id),
            ChatMessage.conversation_id == body.conversation_id,
            ChatMessage.status == 'completed', ChatMessage.role.in_(('user', 'assistant')),
        ).order_by(ChatMessage.id.desc()).limit(6))).all()
    excerpts = []
    for role, text, raw in reversed(recent):
        try:
            metadata = json.loads(raw or '{}')
        except (TypeError, ValueError):
            continue
        if text and isinstance(metadata, dict) and not metadata.get('requested_action'):
            prefix = '学员：' if role == 'user' else '教练：'
            excerpts.append(f'{prefix}{text[:1600]}')
    return '\n'.join(excerpts).strip()[:6000]


async def _deliver_block(db, uid, body, action, skill, material_ids, task_id, chapter_id):
    from app.services.chat_mindmaps import create_coach_mindmap
    from app.services.mindmap_action import mindmap_topic, prepare_mindmap_values
    cid, tid = body.conversation_id, str(body.turn_id)
    q = action.question
    values = None
    if q:
        if action.preceding_explanation and not q.topic:
            # A random question from the chapter needn't test the point just taught.
            q = await with_recent_stems(db, uid, cid, q)
        else:
            result, q = await _local_card(db, uid, body, q, material_ids, task_id)
            if result:
                return result
        action = replace(action, question=q)
    else:
        map_request = _mindmap_request(body.message)
        values = await prepare_mindmap_values(db, user_id=uid, material_ids=material_ids,
                                              conversation_id=cid, message=map_request, chapter_id=chapter_id)
        await db.rollback()
    if not values:
        # A standalone subject does not need unrelated prior conversation text.
        if q:
            has_topic = bool(q.topic and not q.needs_context and '《' not in body.message)
        else:
            references_source = re.search(r'《|本章|这一?章|当前章|资料|刚才|\bthis (?:chapter|topic|material)\b',
                                          body.message, re.I)
            has_topic = not references_source and bool(mindmap_topic(map_request))
        standalone = has_topic and not material_ids and not chapter_id
        context = '' if standalone else await _generation_context(db, uid, body, material_ids, chapter_id)
        if (q and action.preceding_explanation and
                (context or not (material_ids or chapter_id or q.needs_context or '《' in body.message))):
            context = (context[:4000] + '\n本轮已完成的讲解，围绕该理解点换例子出题：\n'
                       + action.preceding_explanation[:2000])
        if not context and not standalone:
            if q:
                return {'status': 'needs_context', 'message': '想练习哪个主题？也可以选中刚才学的章节。'}
            return {'status': 'needs_context', 'message': '暂时没有可读取的资料正文，未生成导图。'}
        provider = None
        try:
            provider = await AIProviderFactory.create_provider(db=db, user_id=uid, scenario='chat_main',
                provider_name=body.provider_name, model=body.model)
            await db.rollback()
            values = await asyncio.wait_for(
                _generated_values(provider, action, skill, body.message, context, uid), timeout=90)
        finally:
            await close_provider_safely(provider)
        if not q:
            # Model-proposed references cannot change the scope selected by the user.
            values.pop('chapter_id', None)
            values.pop('material_id', None)
            nodes = list(values['branches'])
            while nodes:
                node = nodes.pop()
                node.pop('image_url', None)
                nodes.extend(node.get('children', ()))
    scope = ChatArtifactScope(tuple(material_ids), chapter_id)
    if q:
        return await cards.create_coach_question_set(uid, cid, tid, values, expected_format=q.format,
                                                     expected_count=q.count, scope=scope)
    return await create_coach_mindmap(uid, cid, tid, values, scope=scope)


async def attach_after_explanation(*, uid, body, action, skill, material_ids, task_id, chapter_id, locale, text):
    """Run the second, explicitly requested step without reserving another turn."""
    from app.database import async_session_maker
    try:
        async with async_session_maker() as db:
            notice, _, outcome = await execute_chat_action(
                db, uid=uid, body=body, action=replace(action, preceding_explanation=text), skill=skill,
                material_ids=material_ids, task_id=task_id, chapter_id=chapter_id, locale=locale)
        return (None if outcome == 'created' else notice), outcome
    except Exception as exc:
        logger.warning('Follow-up practice unavailable: %s', type(exc).__name__)
        # A missing acknowledgement is not a reason to issue a second write.
        events = await delivery_events(uid, body.conversation_id, str(body.turn_id))
        if any(e.get('kind') == action.kind for e in events):
            return None, 'created'
        label = t('思维导图' if action.kind == 'mindmap' else '题卡', locale)
        return t('本次未生成符合要求的{label}，请检查资料或模型后重试。', locale, label=label), 'not_delivered'


def _web_result(hits, locale):
    from app.services.explicit_coach_action import explicit_action_reply
    from app.services.web_search import citation_url

    sources = [item for item in hits if isinstance(item, dict) and citation_url(item.get('url')) and not item.get('error')]
    if hits and not sources:
        return t('检索失败，请稍后重试。', locale), [], 'not_delivered'
    text = explicit_action_reply('web_search', {'results': sources}, locale)
    return text, [{'type': 'web_search_results', 'results': sources}], 'found' if sources else 'empty'


async def execute_chat_action(db, *, uid, body, action, skill, material_ids, task_id, chapter_id, locale):
    """Return visible text and typed events only after a business operation has finished."""
    if action.question and action.question.error:
        return t(action.question.error, locale), [], 'needs_input'
    spec = coach_tools_for_skill(skill, message=body.message).get(action.name)
    if not spec or (action.kind and not settings.CHAT_QUESTION_SETS_ENABLED):
        return t('当前会话未启用这项操作。', locale), [], 'disabled'
    if action.kind:
        result = await _deliver_block(db, uid, body, action, skill, material_ids, task_id, chapter_id)
        if result.get('status') == 'needs_context':
            return t(result['message'], locale), [], 'needs_input'
        if result.get('status') != 'presented' or not result.get('block_id'):
            raise ValueError('action_not_delivered')
        events = await delivery_events(uid, body.conversation_id, str(body.turn_id))
        if not any(event.get('block_id') == result['block_id'] and event.get('kind') == action.kind
                   for event in events):
            raise ValueError('action_block_missing')
        return t('请在题卡上作答。' if action.question else '可以展开导图查看各分支。', locale), events, 'created'

    if action.name == 'prepare_roadmap_changes':
        from app.services.roadmap_action import prepare_roadmap_action
        result = await prepare_roadmap_action(user_id=uid, message=body.message, provider_name=body.provider_name,
                                               model=body.model, task_id=task_id)
        if result.get('type') != 'roadmap_draft_ready' or not result.get('preview_path'):
            return t(result.get('message') or '未生成路线草案。', locale), [], 'not_delivered'
        body._roadmap_preview_path = result['preview_path']
        return t('路线草案已准备好，确认后才会更新正式路线。', locale), [dict(
            type='roadmap_draft_ready', turn_id=str(body.turn_id), preview_path=result['preview_path'])], 'pending'

    from app.services.explicit_coach_action import explicit_action_reply
    from app.services.search_settings_service import get_search_settings_dict, search_settings_for_request
    arguments = action.arguments
    if action.name in ('create_goal_tasks', 'add_daily_plan_items'):
        from app.services.agent_service import _heuristic_write_intent
        from app.services.user_today import user_today
        candidate = _heuristic_write_intent(body.message, await user_today(db, uid))
        if candidate['intent'] != action.name:
            return t('本次未执行。', locale), [], 'not_delivered'
        arguments = candidate['draft']
        if action.name == 'add_daily_plan_items':
            arguments = {'date': arguments['date'], 'items': arguments['items']}
    args = spec.validate(arguments, user_id=uid)
    search = await get_search_settings_dict(db, uid) if action.name == 'web_search' else {}
    allowed = body.web_search_enabled is not False and search.get('coach_web_search_enabled', True)
    if action.name == 'web_search' and not allowed:
        return t('本轮未开启联网，未执行搜索。', locale), [], 'disabled'
    if action.name == 'web_search':
        search = search_settings_for_request(search, mode=body.web_search_mode,
                                             provider_name=body.web_search_provider_name)
    dispatch = build_coach_tool_dispatcher(user_id=uid, conversation_id=body.conversation_id,
        turn_id=body.turn_id, selected_skill=skill, search_settings=search, search_allowed=allowed,
        material_ids=material_ids or None, primary_supports_images=False, primary_provider_name=body.provider_name,
        primary_model=body.model)
    await db.rollback()
    result = await asyncio.wait_for(dispatch(action.name, args, call_id='explicit-1'), timeout=spec.timeout_seconds)
    events = []
    status = 'not_delivered'
    if result.get('error') or result.get('ok') is False or result.get('success') is False:
        if result.get('error') == 'provider_hosted_search_unavailable':
            return t('当前连接不支持带来源的托管搜索，未执行搜索。', locale), [], status
        return explicit_action_reply(action.name, result, locale), [], status
    if (spec.kind == 'write_draft' and result.get('id') and result.get('intent') == action.name
            and result.get('status') == 'pending' and result.get('payload')):
        events.append({'type': 'draft_created', 'draft': result})
        status = 'pending'
    elif (spec.kind == 'memory_direct' and result.get('id') and result.get('value')
          and (result.get('status'), result.get('review_status')) in {
              ('auto_remembered', 'confirmed'), ('needs_confirmation', 'staged')}):
        events.append({'type': 'memory_created', 'memory': result})
        status = 'saved' if result.get('review_status') == 'confirmed' else 'pending'
    elif result.get('status') == 'already_saved_or_rejected':
        status = 'unchanged'
    elif result.get('status') not in (None, 'ok', 'success', 'completed'):
        return explicit_action_reply(action.name, result, locale), [], status
    elif action.name in ('search_materials', 'search_notes') and isinstance(result.get('items'), list):
        status = 'found' if result['items'] else 'empty'
    elif action.name == 'web_search' and isinstance(result.get('results'), list):
        return _web_result(result['results'], locale)
    return explicit_action_reply(action.name, result, locale), events, status


def sse(data: dict) -> str:
    return 'data: ' + json.dumps(data, ensure_ascii=False) + '\n\n'


async def action_response(*, uid, body, action, skill, material_ids, task_id, chapter_id, materials,
                          session_event=None, locale='zh-CN', teaching_move=None, allow_questions=None):
    """Reserve the durable turn before generation, including provider-free local actions."""
    from contextlib import aclosing
    from app.database import async_session_maker
    from app.services.execution_journal import append_execution_event

    cid, tid = body.conversation_id, str(body.turn_id)
    identity = dict(body=body, user_id=uid, request_hash=chat_request_hash(body))
    if teaching_move in ('independent_check', 'pause'):
        materials = []
    progress = await save_chat_progress(**identity, context_diagnostics={'requested_action': action.name,
                                                                         'teaching_move': teaching_move,
                                                                         'allow_questions': allow_questions},
                                        consulted={'materials': materials})

    async def frames():
        nonlocal completed, text
        if progress['existed']:
            if session_event:
                yield sse(session_event)
            for event in await delivery_events(uid, cid, tid):
                yield sse(event)
            if progress['content']:
                yield sse({'content': progress['content']})
            if progress['status'] == 'completed':
                yield 'data: [DONE]\n\n'
            else:
                yield sse({'error': t('该请求已提交，请查看会话中的执行结果。', locale)})
            return
        try:
            if progress['should_auto_title'] and progress['provisional_title']:
                yield sse({'type': 'conversation_title', 'conversation_id': cid, 'title': progress['provisional_title']})
            if session_event:
                yield sse(session_event)
            if materials:
                yield sse({'type': 'materials_detected', 'materials': materials})
            label = t({'question_set': '题卡', 'mindmap': '思维导图'}.get(action.kind, '操作'), locale)
            yield sse({'type': 'action_progress', 'message': t('正在准备{label}…', locale, label=label)})
            try:
                if teaching_move in ('independent_check', 'pause'):
                    text = t('请先在原入口完成独立核验。' if teaching_move == 'independent_check'
                             else '学习已暂停，本轮未执行操作。', locale)
                    events, outcome = [], 'disabled'
                else:
                    async with async_session_maker() as db:
                        text, events, outcome = await execute_chat_action(db, uid=uid, body=body, action=action, skill=skill,
                            material_ids=material_ids, task_id=task_id, chapter_id=chapter_id, locale=locale)
            except Exception as exc:
                logger.warning('chat action %s failed: %s', action.name, type(exc).__name__)
                # A failed acknowledgement may follow a committed write. Never retry it blindly.
                events = await delivery_events(uid, cid, tid)
                outcome = 'not_delivered'
                restored = next((e for e in events if e['type'] in (
                    'ui_block_created', 'draft_created', 'memory_created', 'roadmap_draft_ready')), None)
                if restored:
                    outcome = 'created' if action.kind else 'pending'
                    if restored.get('memory', {}).get('review_status') == 'confirmed':
                        outcome = 'saved'
                    text = t('已恢复本次{label}。', locale, label=label)
                elif action.kind:
                    text = t('本次未生成符合要求的{label}，请检查资料或模型后重试。', locale, label=label)
                elif action.name in ('search_notes', 'search_materials', 'web_search'):
                    text = t('检索失败，请稍后重试。', locale)
                else:
                    text = t('暂时无法确认操作结果，请查看记录后再试。', locale)
            web = next((e['results'] for e in events if e['type'] == 'web_search_results'), [])
            await save_chat_progress(**identity, content=text, status='completed', action_status=outcome,
                                     consulted={'materials': materials, 'web': web})
            completed = True
            for event in events:
                yield sse(event)
            yield sse({'type': 'action_result', 'tool': action.name, 'status': outcome})
            yield sse({'content': text})
            yield 'data: [DONE]\n\n'
        except Exception as exc:
            logger.warning('chat action persistence failed: %s', type(exc).__name__)
            yield sse({'error': t('暂时无法确认操作结果，请查看记录后再试。', locale)})

    async def record(event):
        await append_execution_event(uid, cid, event)

    completed = progress['existed']
    text = ''

    async def stream():
        try:
            async with aclosing(frames()) as source, aclosing(execution_event_stream(
                    source, tid, on_metadata_event=None if progress['existed'] else record)) as events:
                async for frame in events:
                    yield frame
        finally:
            # The client can stop on run_started, before frames() has even run.
            if not completed:
                with anyio.move_on_after(5, shield=True):
                    await save_chat_progress(**identity, content=text, status='interrupted')

    return StreamingResponse(stream(), media_type='text/event-stream', headers={
        'Cache-Control': 'no-cache, no-transform', 'X-Accel-Buffering': 'no',
    })
