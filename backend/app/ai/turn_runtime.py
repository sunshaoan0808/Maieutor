"""Owner-scoped, protocol-neutral streaming tool loop for coach chats.

This module intentionally does not mutate knowledge: all exposed tools are read
operations. S6 adds persisted, user-confirmed write drafts.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from copy import deepcopy
from dataclasses import replace
from collections import defaultdict
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any
from pydantic import ValidationError

from app.ai.codecs.base import AssistantTurn, NormalizedEvent, ToolCallAssembler
from app.ai.protocols import CHAT_COMPLETIONS, GEMINI_GENERATE_CONTENT, MESSAGES, RESPONSES
from app.services.context_builder import estimate_tokens
from app.services.coach_chat_store import estimate_wire_messages
from app.ai.model_profile import compute_budget, images_enabled
from app.ai.request_params import build_compatible_request
from app.ai.tool_compat import capability_scope
from app.services.tool_registry import COACH_READ_TOOLS, SESSION_STATE_TOOLS, ToolSpec, coach_tool_schema
from app.utils.prompt_safety import wrap_untrusted_context
from app.utils.async_cleanup import cancel_and_drain, close_stream

# Plan optional automatic note-RAG and primary tool access together, before
# assembling context; the Runtime itself retains all tool execution authority.
from app.services.ai_tool_router import RuntimeRouteDecision, route_runtime_capabilities


async def plan_runtime_route(db, *, user_id: int, user_message: str, tool_names: list[str],
                             has_explicit_materials: bool = False, has_image: bool = False,
                             has_selected_skill: bool = False, resume: bool = False) -> RuntimeRouteDecision:
    return await route_runtime_capabilities(
        db, user_id=user_id, user_message=user_message, tool_names=tool_names,
        has_explicit_materials=has_explicit_materials, has_image=has_image,
        has_selected_skill=has_selected_skill, resume=resume,
    )


MAX_ROUNDS = 30
logger = logging.getLogger(__name__)
TOOL_STAGE_SECONDS = 300
MAX_CONCURRENT_TOOLS = 4
MAX_RESULT_CHARS = 8000
TOOL_VISION_MARKER = '[工具原图视觉分析]'
TOOL_VISION_RELEASED = '[此前已查看的原图已释放以节省上下文]'


def _release_tool_vision(history: list[dict], *, keep_latest: int = 0) -> int:
    """Release only our injected images, never user uploads or tool-result IDs."""
    vision_messages = [
        msg for msg in history if isinstance(msg.get('content'), list)
        and any(isinstance(block, dict) and block.get('type') == 'text'
                and str(block.get('text', '')).startswith(TOOL_VISION_MARKER)
                for block in msg['content'])
    ]
    changed = 0
    for msg in vision_messages[:max(0, len(vision_messages) - keep_latest)]:
        blocks = []
        for block in msg['content']:
            if isinstance(block, dict) and block.get('type') == 'image_url':
                blocks.append({'type': 'text', 'text': TOOL_VISION_RELEASED})
                changed += 1
            else:
                blocks.append(block)
        msg['content'] = blocks
    return changed


def _vision_attachments(value: Any) -> list[dict]:
    if not isinstance(value, list):
        return []
    attachments = []
    for item in value:
        if not isinstance(item, dict):
            continue
        data_url = item.get('data_url')
        if not (isinstance(data_url, str) and data_url.startswith('data:image/')
                and ';base64,' in data_url):
            continue
        att = {'data_url': data_url,
               'detail': item.get('detail') if item.get('detail') in ('auto', 'high', 'low') else 'auto'}
        for key in ('label', 'url'):
            if isinstance(item.get(key), str) and not item[key].startswith('data:'):
                att[key] = item[key][:500]
        attachments.append(att)
        if len(attachments) == 4:
            break
    return attachments


def _append_tool_vision(history: list[dict], protocol: str, responses: list[dict]) -> None:
    attachments = [att for response in responses
                   for att in response.get('vision_attachments', [])][:4]
    if not attachments:
        return
    _release_tool_vision(history)
    text = (TOOL_VISION_MARKER +
            ' 以下为工具读取的资料原图，仅供视觉分析；回复引用时请使用标注的标准站内链接，不要输出 base64。\n' +
            '\n'.join(f'- {att.get("label") or "资料图片"} -> {att.get("url") or "未提供站内链接"}'
                      for att in attachments))
    blocks = [{'type': 'text', 'text': text}] + [
        {'type': 'image_url', 'image_url': {'url': att['data_url'], 'detail': att['detail']}}
        for att in attachments]
    if (protocol == MESSAGES and history and history[-1].get('role') == 'user'
            and isinstance(history[-1].get('content'), list)):
        history[-1] = {**history[-1], 'content': [*history[-1]['content'], *blocks]}
    else:
        history.append({'role': 'user', 'content': blocks})


def compact_old_tool_results(history: list[dict], protocol: str,
                             *, keep_latest: int = 2, excerpt_chars: int = 350) -> tuple[list[dict], int]:
    """Trim wire content while retaining every tool-use/result ID and reasoning item.

    All detailed results remain in chat_tool_calls and may be reopened via
    get_tool_result. This is deterministic shortening; not a fabricated AI
    summary. The tool call pairing and original ordering are never changed.
    """
    out = deepcopy(history)
    refs: list[tuple[int, int | None]] = []
    for idx, msg in enumerate(out):
        if protocol in (CHAT_COMPLETIONS, GEMINI_GENERATE_CONTENT) and msg.get('role') == 'tool':
            refs.append((idx, None))
        elif protocol == RESPONSES and msg.get('type') == 'function_call_output':
            refs.append((idx, None))
        elif protocol == MESSAGES and msg.get('role') == 'user' and isinstance(msg.get('content'), list):
            for block_ix, block in enumerate(msg['content']):
                if isinstance(block, dict) and block.get('type') == 'tool_result':
                    refs.append((idx, block_ix))
    changed = _release_tool_vision(out, keep_latest=keep_latest)
    for idx, block_ix in refs[:max(0, len(refs) - keep_latest)]:
        field = 'output' if protocol == RESPONSES else 'content'
        target = out[idx] if block_ix is None else out[idx]['content'][block_ix]
        value = target.get(field)
        text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        if len(text) <= excerpt_chars + 120:
            continue
        target[field] = (
            '[Earlier tool result shortened to preserve context; detailed data '
            'is saved and can be recovered via get_tool_result. Excerpt:] '
            + text[:excerpt_chars])
        changed += 1
    return out, changed


def _plain_history_text_nodes(history: list[dict], protocol: str) -> list[int]:
    return [ix for ix, msg in enumerate(history)
            if isinstance(msg.get('content'), str) and msg.get('content') and
            msg.get('role') in ('user', 'assistant')]


async def compact_plain_history_with_ai(provider, history: list[dict], protocol: str,
                                        target_tokens: int | None = None) -> tuple[list[dict], int]:
    """Chunk-digest older plain text. Preserve the newest user message and wire IDs."""
    from types import SimpleNamespace
    from app.services.conversation_digest import digest_history_slice
    from app.services.coach_time_service import current_time_line
    nodes = _plain_history_text_nodes(history, protocol)
    last_user = next((ix for ix in reversed(nodes) if history[ix].get('role') == 'user'), None)
    old = [ix for ix in nodes if ix != last_user and (last_user is None or ix < last_user)]
    if not old:
        return history, 0
    # digest_history_slice handles arbitrarily long messages in bounded chunks.
    entries = [SimpleNamespace(id=ix, role=history[ix]['role'],
                               content=history[ix]['content']) for ix in old]
    try:
        digest = await digest_history_slice(
            provider=provider, previous='', messages=entries,
            time_line=current_time_line('UTC', unknown_time_zone=True))
        if not digest:
            return history, 0
    except Exception:
        return history, 0
    compacted = deepcopy(history)
    compacted[old[0]]['content'] = '[Earlier conversation AI digest] ' + digest
    for ix in old[1:]:
        compacted[ix]['content'] = '[Previously summarized conversation text]'
    return compacted, len(old)


ToolExecutor = Callable[..., Awaitable[Any]]


def _wire_messages(protocol: str, messages: list[dict], system_prompt: str) -> list[dict]:
    if protocol == MESSAGES:
        # The Messages API takes system separately and must start with a user.
        return list(messages)
    if not system_prompt:
        return list(messages)
    return [{'role': 'system' if protocol == CHAT_COMPLETIONS else 'developer',
             'content': system_prompt}, *messages]


def _estimate(messages: list[dict], system_prompt: str) -> int:
    # The system/developer message is already represented by system_prompt;
    # do not count it twice on OpenAI wire protocols.
    content_messages = messages[1:] if messages and messages[0].get('role') in ('system', 'developer') else messages
    return estimate_wire_messages(content_messages) + estimate_tokens(system_prompt)


def _tool_tokens(tools: list[dict]) -> int:
    return estimate_tokens(json.dumps(tools, ensure_ascii=False))


async def _messages_http_stream(provider, body: dict, codec) -> AsyncIterator[NormalizedEvent]:
    """Reuse the provider's DNS-pinned no-proxy httpx client, not a new SDK."""
    assembler = ToolCallAssembler()
    thinking: dict[int, dict] = {}
    async with provider._http_client() as client:
        async with client.stream('POST', provider._messages_url(),
                                 headers=provider._headers(), json=body) as response:
            if getattr(response, 'status_code', 200) >= 400:
                # StreamingResponse bodies must be buffered before raising to
                # retain the provider's exact 400 reason for safe classification.
                await response.aread()
            response.raise_for_status()
            async for line in response.aiter_lines():
                if not line.startswith('data:'):
                    continue
                payload = line[5:].strip()
                if not payload or payload == '[DONE]':
                    continue
                try:
                    event = json.loads(payload)
                except ValueError:
                    continue
                if event.get('type') == 'error':
                    raise RuntimeError('Anthropic model stream returned an error')
                idx = event.get('index')
                kind = event.get('type')
                block = event.get('content_block') or {}
                delta = event.get('delta') or {}
                if kind == 'content_block_start' and block.get('type') in ('thinking', 'redacted_thinking'):
                    thinking[idx] = dict(block)
                elif kind == 'content_block_delta' and idx in thinking:
                    if delta.get('type') == 'thinking_delta':
                        piece = delta.get('thinking', '')
                        thinking[idx]['thinking'] = thinking[idx].get('thinking', '') + piece
                        if piece:
                            yield NormalizedEvent('ThinkingDelta', {'text': piece})
                    elif delta.get('type') == 'signature_delta':
                        thinking[idx]['signature'] = thinking[idx].get('signature', '') + delta.get('signature', '')
                elif kind == 'content_block_stop' and idx in thinking:
                    yield NormalizedEvent('Opaque', {'raw': thinking.pop(idx), 'index': idx})
                if kind == 'content_block_start' and block.get('type') in ('thinking', 'redacted_thinking'):
                    continue
                if kind == 'content_block_delta' and delta.get('type') in ('thinking_delta', 'signature_delta'):
                    continue
                for normalized in assembler.accept(codec.parse_event(event)):
                    yield normalized


async def provider_events(provider, codec, body: dict) -> AsyncIterator[NormalizedEvent]:
    if codec.protocol == MESSAGES:
        stream = _messages_http_stream(provider, body, codec)
    elif codec.protocol == GEMINI_GENERATE_CONTENT:
        stream = codec.stream(provider, body)
    else:
        stream = codec.stream(provider.client, body)
    try:
        async for event in stream:
            yield event
    finally:
        await close_stream(stream)


async def request_action_candidate(provider, spec: ToolSpec, *, message: str, instructions: str):
    """One read-only generation round. Only the caller can commit the requested action.

    Neither model prose nor a second tool call can create a second UI block. A
    provider may return a text candidate instead, to be checked by the same policy.
    """
    codec = provider.codec
    messages = _wire_messages(codec.protocol, [{'role': 'user', 'content': message}], instructions)
    tools = [coach_tool_schema(spec, codec.protocol)]
    from app.ai.structured import structured_call_active
    from app.ai.request_params import _learn_and_adjust
    from app.ai.tool_compat import is_tool_unsupported_error, remember_provider_tool_unsupported

    input_tokens = _estimate(messages, instructions)
    tool_tokens = _tool_tokens(tools)
    if compute_budget(provider.model_profile, input_tokens=input_tokens, tool_tokens=tool_tokens).output_limit <= 0:
        return None  # A smaller text-only request may still fit.
    body = build_compatible_request(codec,
        model=provider.model, messages=messages, tools=tools, profile=provider.model_profile,
        tool_choice='auto', temperature=0.2, input_tokens=input_tokens,
        tool_tokens=tool_tokens, base_url=capability_scope(provider),
        **({'system_prompt': instructions} if codec.protocol == MESSAGES else {}),
    )
    candidate = None
    text = []
    finished = False
    stream = provider_events(provider, codec, body)
    started = False
    token = structured_call_active.set(True)
    try:
        async for event in stream:
            started = True
            data = event.data
            if event.type == 'ToolCallDone' and data.get('name') == spec.name:
                if candidate is None and not data.get('arguments_parse_error'):
                    candidate = data.get('arguments')
            elif event.type == 'TextDelta':
                text.append(data.get('text', ''))
            elif event.type == 'Usage' and hasattr(provider, 'record_last_usage'):
                provider.record_last_usage(input_tokens=data.get('input_tokens'),
                                           output_tokens=data.get('output_tokens'))
            elif event.type == 'Stop':
                if data.get('reason') not in ('tool_use', 'end', 'stop', 'completed'):
                    raise RuntimeError('action_not_completed')
                finished = True
    except Exception as exc:
        # Never reinterpret a broken stream as lack of tool support. Reuse the
        # caller's remaining generation budget rather than retrying here.
        if started:
            raise
        if is_tool_unsupported_error(exc):
            await remember_provider_tool_unsupported(provider, exc)
            return None
        if _learn_and_adjust(exc, codec.protocol, provider.model, capability_scope(provider), body) is None:
            raise
        observer = getattr(provider, 'observe_request_error', None)
        if observer:
            await observer(exc, body)
        return None
    finally:
        structured_call_active.reset(token)
        await close_stream(stream)
    if not finished:
        raise RuntimeError('action_stream_interrupted')
    return candidate if candidate is not None else ''.join(text)


def _extract_opaque_thinking(data: dict) -> str:
    """Extract visible reasoning delta from provider-specific opaque payloads without mutating them."""
    raw = data.get('raw') if isinstance(data, dict) else None
    if not isinstance(raw, dict):
        return ''
    reasoning_content = raw.get('reasoning_content')
    if isinstance(reasoning_content, str) and reasoning_content:
        return reasoning_content
    if raw.get('type') == 'thinking_delta' and isinstance(raw.get('thinking'), str) and raw['thinking']:
        return raw['thinking']
    if raw.get('type') == 'reasoning' and isinstance(raw.get('summary'), list):
        parts = [
            item.get('text', '')
            for item in raw['summary']
            if isinstance(item, dict) and isinstance(item.get('text'), str) and item.get('text')
        ]
        if parts:
            return '\n'.join(parts)
    return ''


def _assistant_turn(protocol: str, model: str, text: str, calls: list[dict],
                    opaque: list[dict]) -> AssistantTurn:
    """Keep vendor-specific reasoning and tool call identifiers in wire replay."""
    if protocol == MESSAGES:
        blocks = [o['raw'] for o in opaque if o.get('raw', {}).get('type') in ('thinking', 'redacted_thinking')]
        if text:
            blocks.append({'type': 'text', 'text': text})
        blocks += [{'type': 'tool_use', 'id': call['id'], 'name': call['name'],
                    'input': call['arguments']} for call in calls]
        return AssistantTurn(protocol, model, text=text, tool_calls=calls, opaque=opaque, raw=blocks)
    if protocol == RESPONSES:
        raw = [o['raw'] for o in opaque if o.get('raw', {}).get('type') == 'reasoning']
        if text:
            raw.append({'role': 'assistant', 'content': text})
        raw += [{'type': 'function_call', 'call_id': call['id'], 'name': call['name'],
                 'arguments': json.dumps(call['arguments'], ensure_ascii=False)}
                for call in calls]
        return AssistantTurn(protocol, model, text=text, tool_calls=calls, opaque=opaque, raw=raw)
    message = {'role': 'assistant', 'content': text or None}
    if calls:
        message['tool_calls'] = [{'id': call['id'], 'type': 'function',
                                  'function': {'name': call['name'], 'arguments':
                                               json.dumps(call['arguments'], ensure_ascii=False)}}
                                 for call in calls]
    reasoning = ''.join(str(o.get('raw', {}).get('reasoning_content', '')) for o in opaque)
    if reasoning:
        message['reasoning_content'] = reasoning
    return AssistantTurn(protocol, model, text=text, tool_calls=calls,
                         opaque=opaque, raw=[message])


def _truncate_result(value: Any, limit: int = MAX_RESULT_CHARS) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    if len(text) > limit:
        return text[:limit] + '\n[truncated: true; use a read_* tool to fetch more]'
    return text


def _business_error(name: str, value: Any) -> str | None:
    """A successful transport or an empty search is distinct from a rejected mutation."""
    if isinstance(value, dict):
        if value.get('status') == 'needs_refinement':
            return str(value.get('message') or '内容不完整，请按字段要求修正。')[:240]
        if value.get('status') == 'disabled':
            return '该功能未启用，本次未执行。'
        if value.get('recorded') is False:
            return '未核实到本次作答，未记入学习记录。'
        if value.get('status') == 'already_saved_or_rejected':
            return '没有新增记忆，请勿声称本次已保存。'
        if value.get('error') == 'not_found':
            if name in ('read_material', 'list_material_images', 'inspect_material_image'):
                return '未找到该编号的资料或章节（可能已删除或编号不存在）。'
            return '未找到对应记录。'
        if value.get('error'):
            return '该操作未完成。'
    if name in ('present_question_set', 'present_mindmap') and not (
            isinstance(value, dict) and value.get('status') == 'presented' and value.get('block_id')):
        return '未生成可展示的内容。'
    return None


def _digest_result(name: str, value: Any) -> str:
    """A factual, bounded receipt that is useful without another tool call."""
    labels = {
        'search_wrong_questions': '错题', 'search_notes': '笔记',
        'search_materials': '学习资料', 'search_memories': '记忆',
        'search_conversations': '历史对话', 'get_review_queue': '复习项',
        'search_concepts': '概念', 'get_study_stats': '学习统计',
        'web_search': '网页', 'read_material': '资料内容',
        'read_distilled_knowledge': '已蒸馏知识地图',
        'fetch_url': '网页正文',
        'list_material_images': '资料配图',
        'inspect_material_image': '资料原图',
        'present_question_set': '交互题卡',
        'present_mindmap': '思维导图',
        'trace_concept_graph': '知识图谱诊断',
        'get_learning_timeline': '认知演变时间线',
        'search_persona_quotes': '角色语录库',
        'save_persona_quote': '收藏角色语录',
        'get_distillation_policy': '提炼与洞察策略',
        'update_distillation_policy': '调整提炼与洞察策略',
        'import_material': '收入资料库草案',
        'start_pomodoro': '启动番茄钟',
        'add_concept_links': '知识星图草案',
        'complete_task': '完成任务打卡草案',
        'create_learning_roadmap': '新建学习路线草案',
        'inspect_memory_system': '记忆全景体检',
        'inspect_learner_dna': '学习 DNA 诊断',
        'inspect_study_records': '客观学习流水',
        'browse_workspace_catalog': '资料与笔记目录',
        'read_note': '阅读笔记全文',
        'browse_review_cards': '复习卡与易忘卡',
        'inspect_question_distillation': '考法图谱与三层题源',
        'manage_memories': '长期记忆整理草案',
        'update_learner_dna': '学习 DNA 修订草案',
        'update_note': '笔记修订草案',
        'organize_materials': '资料目录整理草案',
        'update_review_card': '复习卡精修草案',
        'update_wrong_question': '错题复盘草案',
        'update_task': '任务调整草案',
        'update_material_distillation': '资料蒸馏修订草案',
        'report_question_dispute': '争议题纠错草案',
        'update_goal': '学习目标调整草案',
        'load_tools': '按需加载工具',
        'load_skill': '加载教学能力',
    }
    label = labels.get(name, name)
    if not isinstance(value, dict):
        return f'{label}：返回完成'
    if name == 'load_tools':
        loaded = [str(item) for item in (value.get('loaded') or []) if item]
        active = [str(item) for item in (value.get('already_active') or []) if item]
        if loaded:
            return f'按需加载工具：{", ".join(loaded[:4])}'
        if active:
            return f'工具已就绪：{", ".join(active[:4])}'
        return '按需加载工具：无新增可用工具'
    if name == 'load_skill':
        sname = str(value.get('name') or value.get('skill_id') or '').strip()
        if sname and not value.get('error'):
            return f'已加载教学能力：{sname}'
    if value.get('error'):
        if value.get('status') == 'needs_refinement':
            return f'{label}：需按细粒度要求补充后重试'
        return f'{label}：查询失败'
    if name == 'present_mindmap' and value.get('status') == 'presented':
        title = ' '.join(str(value.get('title') or '').split())[:80]
        nodes = int(value.get('node_count') or 0)
        rels = int(value.get('relation_count') or 0)
        rel_tag = f' · {rels} 条跨分支关联' if rels else ''
        return f'已生成思维导图《{title}》（{nodes} 节点{rel_tag}）'
    if name == 'trace_concept_graph':
        if not value.get('found'):
            return f'图谱诊断：未找到《{str(value.get("query") or "")[:40]}》'
        cname = str((value.get('concept') or {}).get('name') or '')[:40]
        gaps = len(value.get('prerequisite_gaps') or [])
        paths = len(value.get('learning_paths') or [])
        return f'图谱诊断《{cname}》：{gaps} 个前置缺口 · {paths} 条学习路径'
    if name == 'get_learning_timeline':
        trans = len(value.get('memory_transitions') or [])
        miles = len(value.get('coach_milestones') or [])
        return f'认知演变时间线：{trans} 条状态演进 · {miles} 条对话里程碑'
    if name == 'inspect_material_image':
        title = ' '.join(str(value.get('title') or '').split())[:110]
        return f'已读取原图《{title}》' if title else '已读取原图细节'
    if name == 'list_material_images':
        items = value.get('images') or value.get('results') or value.get('items') or []
        return f'找到 {len(items) if isinstance(items, list) else 0} 张资料图片'
    if name == 'remember':
        return f'记忆：{value.get("status", "待确认")} · {str(value.get("value", ""))[:110]}'
    if name == 'save_persona_quote':
        return f'角色语录：{value.get("status", "已处理")} · {str(value.get("content", ""))[:110]}'
    if name in ('get_distillation_policy', 'update_distillation_policy'):
        policy = value.get('policy') if isinstance(value.get('policy'), dict) else {}
        level = policy.get('detail_level', 'balanced')
        cap = policy.get('daily_decision_cap', 3)
        prefix = '已调整提炼策略' if name == 'update_distillation_policy' else '当前提炼策略'
        return f'{prefix}：详细度 {level}，每日需决策上限 {cap} 条'
    if name == 'start_pomodoro':
        pomo = value.get('pomodoro') if isinstance(value.get('pomodoro'), dict) else {}
        task_name = ' '.join(str(pomo.get('task_name') or '').split())[:80]
        mins = pomo.get('planned_duration') or pomo.get('duration')
        mins_str = f'{int(mins)} 分钟' if isinstance(mins, (int, float)) and mins > 0 else ''
        if value.get('status') == 'started':
            return f'已启动番茄钟：{task_name}（{mins_str}）' if mins_str else f'已启动番茄钟：{task_name}'
        if value.get('status') == 'already_running':
            return f'已有进行中的番茄钟：{task_name}' if task_name else '当前已有一个进行中的番茄钟'
    if name == 'import_material':
        payload = value.get('payload') if isinstance(value.get('payload'), dict) else value
        title = ' '.join(str(payload.get('title') or '').split())[:80]
        return f'收入资料库草案：《{title}》（等待确认）' if title else '收入资料库草案（等待确认）'
    if name == 'add_concept_links':
        payload = value.get('payload') if isinstance(value.get('payload'), dict) else value
        concepts = payload.get('concepts') if isinstance(payload.get('concepts'), list) else []
        edges = payload.get('edges') if isinstance(payload.get('edges'), list) else []
        return f'知识星图草案：{len(concepts)} 个概念，{len(edges)} 条关系（等待确认）'
    if name == 'complete_task':
        payload = value.get('payload') if isinstance(value.get('payload'), dict) else value
        title = ' '.join(str(payload.get('title') or '').split())[:80]
        return f'完成任务打卡草案：{title}（等待确认）' if title else '完成任务打卡草案（等待确认）'
    if name == 'create_learning_roadmap':
        payload = value.get('payload') if isinstance(value.get('payload'), dict) else value
        goal_title = ' '.join(str(payload.get('goal_title') or '').split())[:80]
        stages = payload.get('stages') if isinstance(payload.get('stages'), list) else []
        return (
            f'新建学习路线草案：《{goal_title}》（{len(stages)} 个阶段，等待确认）'
            if goal_title else f'新建学习路线草案（{len(stages)} 个阶段，等待确认）'
        )
    if name == 'inspect_memory_system':
        summary = value.get('summary') if isinstance(value.get('summary'), dict) else {}
        return (
            f'记忆体检：已生效 {int(summary.get("active_confirmed_count", 0))} 条，'
            f'静默观察 {int(summary.get("tentative_count", 0))} 条，'
            f'待决策冲突 {int(summary.get("staged_count", 0))} 条'
        )
    if name == 'inspect_learner_dna':
        if value.get('has_dna'):
            return f'学习 DNA 诊断：当前 v{int(value.get("version") or 1)}（自动静默迭代）'
        elig = value.get('eligibility') if isinstance(value.get('eligibility'), dict) else {}
        return f'学习 DNA 诊断：尚未生成（有效对话 {int(elig.get("turn_count", 0))}/{int(elig.get("min_turns", 5))} 轮）'
    if name == 'inspect_study_records':
        pomo_block = value.get('pomodoros') if isinstance(value.get('pomodoros'), dict) else {}
        pomo = pomo_block.get('summary') if isinstance(pomo_block.get('summary'), dict) else {}
        return (
            f'客观学习流水（近 {int(value.get("days") or 14)} 天只读）：'
            f'番茄钟 {int(pomo.get("completed_count", 0))} 次完成 / {int(pomo.get("total_focus_minutes", 0))} 分钟'
        )
    if name == 'browse_workspace_catalog':
        mat_sum = value.get('materials_summary') if isinstance(value.get('materials_summary'), dict) else {}
        note_sum = value.get('notes_summary') if isinstance(value.get('notes_summary'), dict) else {}
        return (
            f'目录总览：{int(mat_sum.get("total_matched") or 0)} 份资料，'
            f'{int(note_sum.get("total_matched") or 0)} 篇笔记'
        )
    if name == 'read_distilled_knowledge':
        scope = str(value.get('scope') or 'index')
        if value.get('status') in ('not_found', 'empty'):
            return f'{label}：{str(value.get("message") or "未找到已蒸馏内容")[:120]}'
        if scope == 'index':
            mats = value.get('materials') or []
            folders = value.get('folders') or []
            return f'{label}（目录）：{len(mats)} 份资料，{len(folders)} 个文件夹骨架'
        if scope == 'folder':
            fp = ' '.join(str(value.get('folder_path') or '').split())[:60]
            return f'{label}（文件夹「{fp}」）：{len(value.get("mental_models") or [])} 条心智模型'
        if scope == 'chapter':
            ct = ' '.join(str(value.get('chapter_title') or value.get('material_title') or '').split())[:60]
            return f'{label}（{ct}）：{len(value.get("concepts") or [])} 个核心知识点'
        title = ' '.join(str(value.get('title') or '').split())[:60]
        summary = ' '.join(str(value.get('summary_index') or '').split())[:120]
        return f'{label}（{title or scope}）：{summary or "已返回结果"}'
    if name == 'read_note':
        title = ' '.join(str(value.get('title') or '').split())[:60]
        return f'已读取笔记：《{title}》' if title else '已读取笔记全文'
    if name == 'browse_review_cards':
        return (
            f'复习卡全量：共 {int(value.get("total_matched") or 0)} 张，'
            f'易忘顽固卡 {int(value.get("leech_count") or 0)} 张'
        )
    if name == 'inspect_question_distillation':
        mode = str(value.get('mode') or 'pattern_map')
        if mode == 'pattern_map':
            return f'考法图谱：识别 {int(value.get("total_patterns") or 0)} 类高频考法'
        if mode == 'sources':
            return (
                f'三层题源：{int(value.get("returned_count") or 0)} 题'
                f'（Tier1 {int(value.get("tier1_ready_count") or 0)} / Tier2 {int(value.get("tier2_ready_count") or 0)}）'
            )
        return f'题源精析：#{value.get("question_source_id") or ""}'
    if name in (
        'manage_memories', 'update_learner_dna', 'update_note',
        'organize_materials', 'update_review_card', 'update_wrong_question', 'update_task',
        'update_material_distillation', 'report_question_dispute', 'update_goal',
    ):
        return f'{label}（等待确认）'
    if name == 'fetch_url':
        extractor = str(value.get('extractor') or '').strip()
        detail = next((str(value[key]).strip() for key in ('title', 'url', 'content')
                       if value.get(key) and str(value[key]).strip()), '')
        detail = ' '.join(detail.split())[:180]
        tag = f'（{extractor}）' if extractor else ''
        return f'{label}{tag}：{detail if detail else "已返回结果"}'
    hits = value.get('results')
    if hits is None:
        hits = value.get('items')
    if hits is None:
        hits = value.get('associations')
    if isinstance(hits, list):
        parts = []
        for item in hits[:3]:
            if not isinstance(item, dict):
                continue
            identifier = f'#{item["id"]}' if item.get('id') is not None else ''
            detail = next((str(item[key]) for key in (
                'question', 'title', 'knowledge_point', 'name', 'excerpt',
                'snippet', 'content', 'value') if item.get(key)), '')
            detail = ' '.join(detail.split())[:55]
            if identifier or detail:
                parts.append(f'{identifier} {detail}'.strip())
        provider_tag = ''
        if name == 'web_search':
            providers = list(dict.fromkeys(
                str(h['source_provider']).strip()
                for h in hits
                if isinstance(h, dict) and h.get('source_provider') and str(h['source_provider']).strip()
            ))
            if providers:
                provider_tag = f'（{"/".join(providers[:2])}）'
        return f'{label} {len(hits)} 条{provider_tag}：' + ('；'.join(parts) if parts else '无可展示要点')
    if name == 'get_study_stats':
        return ('学习统计：' + '，'.join(f'{k}={v}' for k, v in value.items()
                                   if k in ('days', 'focus_minutes',
                                            'reviews_completed', 'quiz_accuracy')))[:260]
    detail = next((str(value[key]) for key in ('content', 'summary', 'title')
                   if value.get(key)), '')
    return f'{label}：{detail[:180] if detail else "已返回结果"}'


def _sources(value: Any) -> list[dict]:
    if not isinstance(value, dict):
        return []
    entries = value.get('results') or value.get('sources') or []
    if not isinstance(entries, list):
        return []
    return [dict(item) for item in entries[:10] if isinstance(item, dict)
            and (item.get('url') or item.get('id'))]


def _unwrap_object_schema(node: Any) -> dict[str, Any] | None:
    if not isinstance(node, dict):
        return None
    if isinstance(node.get('properties'), dict):
        return node
    for branch in node.get('anyOf') or ():
        found = _unwrap_object_schema(branch)
        if found is not None:
            return found
    return None


def _unwrap_array_items(node: Any) -> dict[str, Any] | None:
    if not isinstance(node, dict):
        return None
    if isinstance(node.get('items'), dict):
        return node['items']
    for branch in node.get('anyOf') or ():
        found = _unwrap_array_items(branch)
        if found is not None:
            return found
    return None


def _format_safe_validation_error(spec: Any, exc: ValidationError) -> str:
    """Format Pydantic ValidationError with safe schema-defined paths only."""
    from app.services.tool_registry import inline_json_schema

    root_schema = inline_json_schema(spec.arguments.model_json_schema()) if spec else {}
    summaries: list[str] = []
    seen: set[str] = set()
    for error in exc.errors(include_url=False, include_context=False, include_input=False)[:6]:
        cur: Any = root_schema
        path_parts: list[str] = []
        for part in error.get('loc') or ():
            if isinstance(part, int):
                if path_parts:
                    path_parts[-1] = f'{path_parts[-1]}[{part}]'
                else:
                    path_parts.append(f'[{part}]')
                items_schema = _unwrap_array_items(cur)
                cur = items_schema if items_schema is not None else {}
            else:
                obj = _unwrap_object_schema(cur)
                props = obj.get('properties') if obj else None
                if isinstance(props, dict) and part in props:
                    path_parts.append(str(part))
                    cur = props[part]
                else:
                    # Never echo unknown/user-supplied extra field names.
                    break
        label = '.'.join(path_parts) if path_parts else 'arguments'
        err_type = str(error.get('type') or 'value_error')
        hint = ''
        if err_type in ('extra_forbidden', 'model_type', 'dict_type'):
            obj = _unwrap_object_schema(cur)
            if obj and isinstance(obj.get('properties'), dict) and obj['properties']:
                allowed = ', '.join(list(obj['properties'].keys())[:8])
                hint = f'（允许字段: {allowed}）'
        entry = f'{label}: {err_type}{hint}'
        if entry not in seen:
            seen.add(entry)
            summaries.append(entry)
        if len(summaries) >= 4:
            break
    return f'参数校验失败（{"；".join(summaries)}），请按工具定义修正参数后重试'


def _append_steer_message(history: list[dict], protocol: str, steers: list[str]) -> str:
    combined = '\n'.join(s.strip() for s in steers if s and s.strip())
    prompt = (
        '[用户实时插队纠偏] ' + combined +
        '\n请立即按用户这条最新纠偏要求调整接下来的推理与回答方向，承接前面已查到的有效信息，不要重复已经说过的内容。'
    )
    if protocol == MESSAGES:
        if history and history[-1].get('role') == 'user':
            last_content = history[-1].get('content')
            if isinstance(last_content, list):
                history[-1] = {**history[-1], 'content': [*last_content, {'type': 'text', 'text': prompt}]}
            else:
                history[-1] = {
                    **history[-1],
                    'content': [{'type': 'text', 'text': str(last_content)}, {'type': 'text', 'text': prompt}],
                }
        else:
            history.append({'role': 'user', 'content': [{'type': 'text', 'text': prompt}]})
    else:
        history.append({'role': 'user', 'content': prompt})
    return combined


async def run_turn(
    *,
    provider,
    messages: list[dict],
    system_prompt: str,
    user_id: int,
    execute: ToolExecutor,
    enabled_tools: dict[str, ToolSpec] | None = None,
    deferred_tools: dict[str, ToolSpec] | None = None,
    max_rounds: int = MAX_ROUNDS,
    tool_stage_seconds: float = TOOL_STAGE_SECONDS,
    heartbeat_interval: float = 15.0,
    stream_transport=None,
    records: list[dict] | None = None,
    on_tool_receipt: Callable[[dict], Awaitable[None]] | None = None,
    on_phase_change: Callable[[str], None] | None = None,
    drain_steers: Callable[[], list[str]] | None = None,
    reasoning_effort: str | None = None,
) -> AsyncIterator[str | dict]:
    """Emit text chunks + typed UI events; no tool directly writes user records.

    stream_transport is injectable for deterministic strict-server contract tests.
    """
    if user_id <= 0:
        raise ValueError('authenticated user required')
    codec = getattr(provider, 'codec', None)
    if codec is None or codec.protocol not in (MESSAGES, RESPONSES, CHAT_COMPLETIONS, GEMINI_GENERATE_CONTENT):
        raise ValueError('tool codec unavailable')
    profile = provider.model_profile
    max_rounds = min(MAX_ROUNDS, max(1, int(max_rounds)))
    meta_load_tools = frozenset({'load_tools', 'load_skill'})
    max_meta_round_compensation = 2
    meta_rounds_compensated = 0
    tool_specs = dict(COACH_READ_TOOLS if enabled_tools is None else enabled_tools)
    deferred_pool = dict(deferred_tools or {})
    history = _wire_messages(codec.protocol, messages, system_prompt)
    cache: dict[str, tuple[str, str, list[dict], list[dict]]] = {}
    inflight: dict[str, asyncio.Task] = {}
    owned_tasks: set[asyncio.Task] = set()
    failures: dict[str, int] = defaultdict(int)
    failed: set[str] = set()
    records = records if records is not None else []
    started = time.monotonic()
    stop_reason: str | None = None
    round_count = 0
    disabled_call_hits = 0
    consecutive_error_rounds = 0
    provider.last_response_truncated = False

    async def call_tool(call: dict, round_number: int, index: int, sem: asyncio.Semaphore) -> dict:
        nonlocal disabled_call_hits
        name, call_id = call['name'], call['id']
        spec = tool_specs.get(name)
        begin = time.monotonic()
        status = 'ok'
        attachments = []
        args = call.get('arguments')
        error_code = None
        digest = f'{name}: 执行失败'
        try:
            if name in failed:
                disabled_call_hits += 1
                error_code = 'tool_disabled_after_repeated_errors'
                raise ValueError(error_code)
            if spec is None:
                error_code = 'unsupported_tool'
                raise ValueError(error_code)
            if call.get('arguments_parse_error'):
                error_code = 'arguments_parse_error'
                raise ValueError(error_code)
            validated = spec.validate(args, user_id=user_id)
            key = json.dumps([name, validated], ensure_ascii=False, sort_keys=True)
            # A conflict reread or dynamic tool load must not be served from stale cache.
            cacheable = spec.kind == 'read' and name not in SESSION_STATE_TOOLS and name != 'load_tools'
            if name == 'load_tools':
                loaded_names: list[str] = []
                already_active: list[str] = []
                unavailable: list[str] = []
                for req_name in validated.get('names') or []:
                    if req_name in tool_specs and req_name != 'load_tools':
                        already_active.append(req_name)
                    elif req_name in deferred_pool:
                        tool_specs[req_name] = deferred_pool.pop(req_name)
                        loaded_names.append(req_name)
                    else:
                        unavailable.append(req_name)
                value = {
                    'status': 'ok',
                    'loaded': loaded_names,
                    'already_active': already_active,
                    'unavailable': unavailable,
                    'remaining_deferred_count': len(deferred_pool),
                    'hint': (
                        '已加载的工具现已在下一轮工具列表中生效，可直接调用。'
                        if loaded_names else (
                            '所有可扩展工具均已加载完成，无需再调用 load_tools，请直接使用已加载工具或回答。'
                            if not deferred_pool else
                            '所选工具已就绪或当前回合不可用，请基于现有工具继续。'
                        )
                    ),
                }
                if loaded_names:
                    from app.services.prompt_assembler import TOOL_POLICY_MODULES
                    from app.services.teaching_policy_service import resolve_policy_tool_modules
                    loaded_guidelines = {
                        module_key: TOOL_POLICY_MODULES[module_key]
                        for module_key in resolve_policy_tool_modules(loaded_names)
                        if module_key in TOOL_POLICY_MODULES
                    }
                    if loaded_guidelines:
                        value['tool_guidelines'] = loaded_guidelines
                content = _truncate_result(value, min(spec.result_cap, 32000))
                digest = _digest_result(name, value)
                cached_sources = []
            elif cacheable and key in cache:
                content, digest, cached_sources, attachments = cache[key]
                status = 'cached'
                value = None
            else:
                remaining = tool_stage_seconds - (time.monotonic() - started)
                if remaining <= 0:
                    raise asyncio.TimeoutError()
                if cacheable and key in inflight:
                    value = await inflight[key]
                    status = 'cached'
                else:
                    async def bounded_read():
                        async with sem:
                            async def dispatch():
                                try:
                                    if spec.kind in {'write_draft', 'roadmap_draft', 'session_write'}:
                                        return await execute(name, validated, call_id=call_id)
                                    return await execute(name, validated)
                                finally:
                                    # Even a failed write may have committed a partial effect.
                                    if spec.kind not in ('read', 'session_write'):
                                        cache.clear()
                            return await asyncio.wait_for(
                                dispatch(), timeout=min(remaining, spec.timeout_seconds))
                    task = asyncio.create_task(bounded_read())
                    owned_tasks.add(task)
                    if cacheable:
                        inflight[key] = task
                    try:
                        value = await task
                    finally:
                        if cacheable:
                            inflight.pop(key, None)
                if isinstance(value, dict) and '_vision_attachments' in value:
                    attachments = _vision_attachments(value['_vision_attachments'])
                    value = {k: v for k, v in value.items() if k != '_vision_attachments'}
                if name == 'load_skill':
                    # Trusted built-in Skill specification returned verbatim so the model follows it.
                    content = _truncate_result(value, min(spec.result_cap, 32000))
                else:
                    content = wrap_untrusted_context(
                        f'工具 {name} 的查询结果',
                        _truncate_result(value, min(spec.result_cap, 32000)),
                        source=f'coach_tool:{name}')
                problem = _business_error(name, value)
                digest = problem or _digest_result(name, value)
                cached_sources = _sources(value)
                if problem:
                    status = 'error'
                    failures[name] += 1
                    if failures[name] >= 3 or (isinstance(value, dict) and value.get('status') == 'disabled'):
                        failed.add(name)
                elif cacheable:
                    cache[key] = (content, digest, cached_sources, attachments)
            if status == 'ok':
                failures[name] = 0
        except Exception as exc:
            status = 'error'
            attachments = []
            value = None
            # Return a safe error class, never secrets or raw upstream exceptions.
            if error_code == 'tool_disabled_after_repeated_errors':
                message = f'工具 {name} 已因连续失败在本次对话中停用，请勿再次调用该工具；请直接基于已有信息回答，或改用其他可用工具。'
            elif error_code == 'unsupported_tool':
                message = f'工具 {name} 当前不可用，请勿继续调用。'
            elif error_code == 'arguments_parse_error':
                message = f'工具 {name} 的参数 JSON 不完整或格式无效，请重新输出合法的 JSON 对象并包含必填参数。'
            elif isinstance(exc, ValidationError) and name in ('present_question_set', 'present_mindmap'):
                from app.services.tool_registry import presentation_argument_refinement
                refinement = presentation_argument_refinement(name, exc)
                error_code, message = refinement['error'], refinement['message']
                digest = message
            elif isinstance(exc, ValidationError):
                # Never include input values or arbitrary extra-field keys; only
                # emit safe schema-defined paths and allowed field names.
                message = _format_safe_validation_error(spec, exc)
            elif name == 'remember' and isinstance(exc, ValueError) and str(exc) in (
                'explicit_remember_request_required',
                'memory_value_must_appear_in_user_statement',
            ):
                if str(exc) == 'explicit_remember_request_required':
                    message = '未执行记忆保存：用户当前未要求记住或明确拒绝记住该信息，请直接向用户确认后再保存。'
                else:
                    message = '未执行记忆保存：记忆内容需基于用户在本对话中明确提供的事实，请核对后重试或直接向用户确认。'
            else:
                message = '工具执行失败，请换一种方式查询或直接基于已有信息回答。'
            if error_code == 'arguments_parse_error' or isinstance(exc, ValidationError):
                logger.warning('tool_argument_error tool=%s round=%d error_type=%s',
                               name if spec else 'unsupported_tool', round_number,
                               error_code or 'ValidationError')
            content = json.dumps({'error': error_code or type(exc).__name__, 'message': message},
                                 ensure_ascii=False)
            failures[name] += 1
            if failures[name] >= 3:
                failed.add(name)
        record = {'call_id': call_id, 'round': round_number, 'call_index': index,
                  'tool_name': name, 'args': args if isinstance(args, dict) else {},
                  'status': status, 'result_text': content[:32000],
                  'result_digest': digest,
                  'sources': cached_sources if status != 'error' else [], 'duration_ms': int((time.monotonic() - begin) * 1000)}
        if name in SESSION_STATE_TOOLS:
            # Never copy private evidence into generic, cross-window tool history.
            meta = {}
            if isinstance(value, dict) and type(value.get('revision')) is int:
                meta['revision'] = value['revision']
            if isinstance(value, dict) and value.get('status') in ('staged', 'unchanged', 'rejected'):
                meta['status'] = value['status']
            record.update(args={}, sources=[], result_text=json.dumps(meta, ensure_ascii=False),
                          result_digest='本窗状态：' + status)
        draft = value if spec and spec.kind == 'write_draft' and isinstance(value, dict) else None
        memory_event = value if spec and spec.kind == 'memory_direct' and isinstance(value, dict) else None
        pomodoro_event = (
            value.get('pomodoro')
            if spec and spec.kind == 'pomodoro_direct' and status == 'ok'
            and isinstance(value, dict) and value.get('status') == 'started'
            and isinstance(value.get('pomodoro'), dict)
            else None
        )
        if draft and draft.get('id'):
            record['draft_id'] = draft['id']
        preview = (value.get('preview_path') if name == 'prepare_roadmap_changes' and status == 'ok'
                   and isinstance(value, dict) and value.get('type') == 'roadmap_draft_ready' else None)
        return {'id': call_id, 'name': name, 'content': content, 'record': record,
                'roadmap_preview': preview,
                'vision_attachments': attachments,
                'draft': draft if status == 'ok' else None,
                'memory_event': memory_event if status == 'ok' else None,
                'pomodoro_event': pomodoro_event}

    while True:
        round_count += 1
        if on_phase_change is not None:
            on_phase_change('tool_loop')
        time_limit = time.monotonic() - started >= tool_stage_seconds
        exhausted = round_count > min(MAX_ROUNDS + max_meta_round_compensation, max_rounds + meta_rounds_compensated)
        if (time_limit or exhausted) and not stop_reason:
            stop_reason = 'time_budget' if time_limit else 'max_rounds'
        available = {
            name: spec
            for name, spec in tool_specs.items()
            if name not in failed and not (name == 'load_tools' and not deferred_pool)
        }
        # Keep historic tool declarations on Anthropic to allow valid replay even
        # after the current step is forced to tool_choice:none.
        declarations = [coach_tool_schema(spec, codec.protocol) for spec in
                        (tool_specs.values() if codec.protocol == MESSAGES else available.values())]
        prompt = system_prompt
        # S7: a single prompt may grow across 30 tool rounds. Shorten older
        # tool results first while preserving EVERY ID/reasoning block; only
        # later summarize plain old text with the model. No silent truncation.
        declarations_tokens = _tool_tokens(declarations)
        budget = compute_budget(profile, tool_tokens=declarations_tokens)
        input_size = _estimate(history, prompt) + declarations_tokens
        if input_size >= budget.compress_at:
            for preserve in (2, 0):
                shortened, count = compact_old_tool_results(
                    history, codec.protocol, keep_latest=preserve)
                if count:
                    history = shortened
                    yield {'type': 'context_compacted',
                           'phase': 'tool_results' if preserve else 'tool_results_all',
                           'summarized_messages': count}
                input_size = _estimate(history, prompt) + declarations_tokens
                if input_size < budget.compress_at:
                    break
            if input_size >= budget.compress_at:
                summarized, count = await compact_plain_history_with_ai(
                    provider, history, codec.protocol)
                if count:
                    history = summarized
                    yield {'type': 'context_compacted', 'phase': 'conversation',
                           'summarized_messages': count}
            input_size = _estimate(history, prompt) + declarations_tokens
            if input_size >= budget.compress_at:
                stop_reason = 'context_full'
        choice = 'none' if stop_reason or not available else 'auto'
        if stop_reason:
            yield {'type': 'loop_stopped', 'reason': stop_reason, 'rounds': round_count - 1}
            prompt += ('\n部分工具连续失败已停用，请直接基于已获取的资料与上下文给出清晰回答，并说明哪些部分未能读取。'
                       if stop_reason == 'tool_failure_loop'
                       else '\n查询已达上限，请基于已有结果回答，并说明还缺什么。')
        # If even a no-tool final answer cannot safely fit, surface a precise
        # recoverable error rather than sending an invalid oversized request.
        minimum_prompt = _estimate(history, prompt)
        if (minimum_prompt + _tool_tokens(declarations)
                >= budget.effective_context - budget.safety_margin - 32):
            yield ('这次查到的内容太多，放不下了。原始结果已保存，可以把问题拆小一点再问。')
            break
        if codec.protocol != MESSAGES:
            if history and history[0].get('role') in ('system', 'developer'):
                history[0] = {**history[0], 'content': prompt}
        kwargs = dict(model=provider.model, messages=history, tools=declarations,
                      profile=profile, tool_choice=choice,
                      input_tokens=_estimate(history, prompt),
                      tool_tokens=_tool_tokens(declarations), temperature=0.7,
                      base_url=capability_scope(provider))
        if reasoning_effort is not None:
            kwargs['reasoning_effort'] = reasoning_effort
        if codec.protocol == MESSAGES:
            kwargs['system_prompt'] = prompt
        body = build_compatible_request(codec, **kwargs)
        text_parts: list[str] = []
        calls: list[dict] = []
        opaque: list[dict] = []
        round_text_chars = 0
        text_at_tool_start = None
        retry_used = False
        round_truncated = False
        round_streamed_thinking = False
        streaming_tool_names: dict[int, str] = {}
        streaming_tool_chars: dict[int, int] = {}
        last_tool_progress_at = 0.0
        while True:
            emitted = False
            transport = (stream_transport(provider, codec, body) if stream_transport
                         else provider_events(provider, codec, body))
            try:
                stream_it = transport.__aiter__()
                next_event: asyncio.Future | None = None
                try:
                    while True:
                        if next_event is None:
                            next_event = asyncio.ensure_future(stream_it.__anext__())
                        done_events, _ = await asyncio.wait(
                            {next_event}, timeout=max(0.05, heartbeat_interval),
                        )
                        if not done_events:
                            yield {'type': 'heartbeat'}
                            continue
                        arrived, next_event = next_event, None
                        try:
                            event = arrived.result()
                        except StopAsyncIteration:
                            break
                        # Never repeat an attempted stream after receiving *any*
                        # event (even signed thinking or usage, not just visible text).
                        emitted = True
                        if event.type == 'TextDelta':
                            piece = event.data.get('text', '')
                            if piece:
                                text_parts.append(piece)
                                round_text_chars += len(piece.strip())
                                if round_text_chars >= 12 and not calls and on_phase_change is not None:
                                    on_phase_change('streaming_text')
                                yield piece
                        elif event.type in ('ToolCallStart', 'ToolCallArgsDelta', 'ToolCallDone'):
                            # Some codecs finish assembling arguments only at Stop.
                            # Prose streamed *after* argument deltas isn't a postscript.
                            if text_at_tool_start is None:
                                text_at_tool_start = round_text_chars
                            data = event.data
                            idx_key = int(data.get('index', 0) or 0)
                            if event.type == 'ToolCallStart':
                                started_name = str(data.get('name') or '')
                                if started_name:
                                    streaming_tool_names[idx_key] = started_name
                                    streaming_tool_chars[idx_key] = 0
                                    spec_info = tool_specs.get(started_name) or COACH_READ_TOOLS.get(started_name)
                                    tool_label = (spec_info.label if spec_info else '') or started_name
                                    last_tool_progress_at = time.monotonic()
                                    yield {
                                        'type': 'action_progress',
                                        'tool': started_name,
                                        'message': f'正在准备「{tool_label}」…',
                                    }
                                continue
                            if event.type == 'ToolCallArgsDelta':
                                frag = data.get('fragment') or ''
                                if isinstance(frag, str) and frag:
                                    streaming_tool_chars[idx_key] = streaming_tool_chars.get(idx_key, 0) + len(frag)
                                    now_ts = time.monotonic()
                                    if streaming_tool_chars[idx_key] >= 400 and (now_ts - last_tool_progress_at) >= 1.2:
                                        active_name = streaming_tool_names.get(idx_key, '')
                                        if active_name:
                                            spec_info = tool_specs.get(active_name) or COACH_READ_TOOLS.get(active_name)
                                            tool_label = (spec_info.label if spec_info else '') or active_name
                                            kb = streaming_tool_chars[idx_key] / 1024.0
                                            last_tool_progress_at = now_ts
                                            yield {
                                                'type': 'action_progress',
                                                'tool': active_name,
                                                'message': f'正在生成「{tool_label}」（已生成 {kb:.1f} KB）…',
                                            }
                                continue
                            if data.get('id') and data.get('name'):
                                calls.append({'id': str(data['id']), 'name': str(data['name']),
                                              'arguments': data.get('arguments') or {},
                                              'arguments_parse_error': data.get('arguments_parse_error', False)})
                                if on_phase_change is not None:
                                    on_phase_change('tool_loop')
                        elif event.type == 'ThinkingDelta':
                            piece = event.data.get('text', '')
                            if piece:
                                round_streamed_thinking = True
                                yield {'type': 'thinking_delta', 'text': piece}
                        elif event.type == 'Opaque':
                            opaque.append(event.data)
                            if not (codec.protocol == RESPONSES and round_streamed_thinking):
                                thinking_piece = _extract_opaque_thinking(event.data)
                                if thinking_piece:
                                    yield {'type': 'thinking_delta', 'text': thinking_piece}
                        elif event.type == 'Stop':
                            if event.data.get('reason') in {'length', 'max_tokens', 'max_output_tokens'}:
                                round_truncated = True
                                provider.last_response_truncated = True
                            elif event.data.get('reason') in {'content_filter', 'refusal', 'blocked', 'safety'}:
                                stop_reason = 'response_refused'
                        elif event.type == 'Usage':
                            usage = event.data
                            if hasattr(provider, 'record_last_usage'):
                                provider.record_last_usage(input_tokens=usage.get('input_tokens'),
                                                           output_tokens=usage.get('output_tokens'))
                finally:
                    if next_event is not None:
                        await cancel_and_drain([next_event])
                    await close_stream(stream_it)
                break
            except Exception as exc:
                if emitted or retry_used:
                    raise
                # At most one pre-output retry for parameter errors OR unsupported
                # tools. Model-side errors in tools never perform domain writes.
                from app.ai.model_capability_store import classify_capability_error
                from app.ai.request_params import _learn_and_adjust
                from app.ai.tool_compat import (
                    is_tool_unsupported_error, remember_tool_unsupported)
                base_url = capability_scope(provider)
                if round_count == 1 and declarations and is_tool_unsupported_error(exc):
                    remember_tool_unsupported(codec.protocol, base_url, provider.model)
                    observer = getattr(provider, '_on_tool_unsupported', None)
                    if observer is not None:
                        await observer()
                    # Recover useful facts even when this relay cannot accept
                    # function-call schemas. The normal chat handler has an
                    # initial context bundle; augment it with at most two
                    # owner-scoped read-only queries chosen from the question.
                    raw_question = next((
                        m.get('content', '') for m in reversed(messages)
                        if m.get('role') == 'user' and isinstance(m.get('content'), str)
                    ), '')
                    lookup_order = (
                        ['search_wrong_questions', 'search_notes'] if any(
                            key in raw_question for key in ('错题', '做错', '错的'))
                        else ['search_notes', 'search_materials'] if '笔记' in raw_question
                        else ['search_memories', 'search_notes'] if '记忆' in raw_question
                        else ['search_materials', 'search_notes']
                    )
                    extra = []
                    for read_name in lookup_order:
                        if read_name not in tool_specs or tool_specs[read_name].kind != 'read':
                            continue
                        try:
                            argument = tool_specs[read_name].validate(
                                {'query': raw_question[:1500], 'limit': 3}, user_id=user_id)
                            found = await asyncio.wait_for(
                                execute(read_name, argument), timeout=10)
                            extra.append(_truncate_result(found, 1800))
                        except Exception:
                            continue
                    if extra:
                        prompt += '\n' + wrap_untrusted_context(
                            '该模型不支持工具时的预检索结果', '\n'.join(extra),
                            source='coach_tool_fallback')
                        if codec.protocol == MESSAGES:
                            kwargs['system_prompt'] = prompt
                        elif history and history[0].get('role') in ('system', 'developer'):
                            history[0] = {**history[0], 'content': prompt}
                            kwargs['messages'] = history
                        kwargs['input_tokens'] = _estimate(history, prompt)
                    declarations = []
                    tool_specs = {}
                    stop_reason = 'tools_unsupported'
                    kwargs['tools'] = []
                    kwargs['tool_tokens'] = 0
                    kwargs['tool_choice'] = 'none'
                    body = build_compatible_request(codec, **kwargs)
                    yield {'type': 'tool_fallback_notice',
                           'message': '该模型不支持工具调用，已改为普通对话与预检索。'}
                    retry_used = True
                    continue
                observer = getattr(provider, 'observe_request_error', None)
                if observer is not None:
                    await observer(exc, body)
                learned = classify_capability_error(exc)
                if learned.get('context_window'):
                    old_window = profile.model_window or profile.context_window
                    if learned['context_window'] < old_window:
                        profile = replace(profile, model_window=learned['context_window'])
                        provider.model_profile = profile
                        # Never drop conversation evidence blindly; reserve a
                        # fresh bounded response only when the prompt still fits.
                        limit = compute_budget(profile, input_tokens=kwargs['input_tokens'],
                                               tool_tokens=kwargs['tool_tokens'])
                        if limit.output_limit > 0:
                            kwargs['profile'] = profile
                            body = build_compatible_request(codec, **kwargs)
                            retry_used = True
                            continue
                corrected = _learn_and_adjust(exc, codec.protocol, provider.model,
                                              base_url, body)
                if corrected is None:
                    raise
                if learned.get('max_output'):
                    profile = replace(profile, model_output=learned['max_output'])
                    provider.model_profile = profile
                body = corrected
                retry_used = True
            finally:
                await close_stream(transport)
        if round_truncated:
            # A truncated tool batch is not safe to execute, even if some
            # argument objects happened to finish before the token limit.
            yield {'type': 'loop_stopped', 'reason': 'response_truncated', 'rounds': round_count}
            break
        if stop_reason == 'response_refused':
            yield {'type': 'loop_stopped', 'reason': stop_reason, 'rounds': round_count}
            break
        if stop_reason:
            break
        if not calls:
            pending_steers = drain_steers() if drain_steers is not None else []
            if pending_steers:
                if text_parts or opaque:
                    history.extend(codec.replay_assistant(
                        _assistant_turn(codec.protocol, provider.model, ''.join(text_parts), [], opaque),
                        model=provider.model))
                combined_steer = _append_steer_message(history, codec.protocol, pending_steers)
                steer_record = {
                    'call_id': f'steer-{round_count}',
                    'round': round_count,
                    'call_index': 0,
                    'tool_name': 'user_steer',
                    'args': {},
                    'status': 'ok',
                    'result_text': combined_steer[:2000],
                    'result_digest': f'实时插队纠偏：{combined_steer[:200]}',
                    'sources': [],
                    'duration_ms': 0,
                }
                if on_tool_receipt is not None:
                    await on_tool_receipt(steer_record)
                records.append(steer_record)
                yield {'type': 'steer_applied', 'message': combined_steer[:400], 'round': round_count}
                if text_parts:
                    yield '\n\n'
                continue
            break
        if on_phase_change is not None:
            on_phase_change('tool_loop')
        sem = asyncio.Semaphore(MAX_CONCURRENT_TOOLS)
        for call in calls:
            if call['name'] in SESSION_STATE_TOOLS:
                continue
            call_args = call.get('arguments') if isinstance(call.get('arguments'), dict) else {}
            spec_for_label = tool_specs.get(call['name'])
            yield {'type': 'tool_call_started', 'call_id': call['id'], 'tool': call['name'],
                   'label': (spec_for_label.label if spec_for_label else '') or call['name'],
                   'preview': str(call_args.get('query') or call_args.get('url')
                                  or call_args.get('asset_path') or call_args.get('material_id') or '')[:160],
                   'round': round_count}
        # Read-only tools can execute concurrently but use separate DB sessions
        # in the caller-supplied executor, never share an AsyncSession.
        async def execute_batch():
            if any(spec is not None and (not spec.parallel_safe or spec.kind != 'read')
                   for spec in (tool_specs.get(call['name']) for call in calls)):
                serial = []
                for idx, call in enumerate(calls):
                    response = await call_tool(call, round_count, idx, sem)
                    # A staged write may already be durable when the next tool
                    # or the generic receipt hook is cancelled. Terminal handling
                    # needs its marker even on that interruption path.
                    records.append(response['record'])
                    serial.append(response)
                return serial
            tasks = [asyncio.create_task(call_tool(call, round_count, idx, sem))
                     for idx, call in enumerate(calls)]
            owned_tasks.update(tasks)
            parallel = await asyncio.gather(*tasks)
            records.extend(response['record'] for response in parallel)
            return parallel

        batch = asyncio.create_task(execute_batch())
        try:
            while not batch.done():
                try:
                    await asyncio.wait_for(asyncio.shield(batch), timeout=max(0.01, heartbeat_interval))
                except asyncio.TimeoutError:
                    yield {'type': 'heartbeat'}
            responses = batch.result()
        finally:
            # Join the batch AND deduplicated reads even if gather failed early
            # or the consumer closed the generator while it yielded a heartbeat.
            await cancel_and_drain([batch])
            await cancel_and_drain(owned_tasks)
            owned_tasks.clear()
            inflight.clear()
        if all(response['record']['status'] == 'error' for response in responses):
            consecutive_error_rounds += 1
        else:
            consecutive_error_rounds = 0
            if (
                responses
                and meta_rounds_compensated < max_meta_round_compensation
                and all(
                    response['record']['status'] == 'ok'
                    and response['record']['tool_name'] in meta_load_tools
                    for response in responses
                )
            ):
                meta_rounds_compensated += 1
        if disabled_call_hits >= 2 or consecutive_error_rounds >= 4:
            stop_reason = 'tool_failure_loop'
        for response in responses:
            record = response.pop('record')
            draft = response.pop('draft', None)
            memory_event = response.pop('memory_event', None)
            pomodoro_event = response.pop('pomodoro_event', None)
            preview = response.pop('roadmap_preview', None)
            # The receipt is durable BEFORE any success event reaches the
            # browser or a subsequent model round starts. Process crashes can
            # resume using completed receipts without rerunning writes.
            if on_tool_receipt is not None:
                try:
                    await on_tool_receipt(record)
                except Exception:
                    if record['tool_name'] not in SESSION_STATE_TOOLS:
                        raise
                    # The batch has its own durable receipt. Keep the in-memory
                    # metadata for the final receipt flush, without losing prose.
                    logger.warning('session_state_receipt_deferred round=%d', round_count)
            if record['tool_name'] in SESSION_STATE_TOOLS:
                continue
            yield {'type': 'tool_call_finished',
                   'call_id': record['call_id'], 'tool': record['tool_name'],
                   'status': record['status'], 'summary': record['result_digest'],
                   'sources': record['sources'], 'duration_ms': record['duration_ms']}
            if draft and draft.get('id'):
                yield {'type': 'draft_created', 'draft': draft}
            if preview:
                yield {'type': 'roadmap_draft_ready', 'preview_path': preview}
            if memory_event and memory_event.get('status') in ('auto_remembered', 'needs_confirmation'):
                yield {'type': 'memory_created', 'memory': memory_event}
            if pomodoro_event:
                yield {'type': 'pomodoro_started', 'pomodoro': pomodoro_event}
        pending_steers = drain_steers() if drain_steers is not None else []
        if (text_at_tool_start == round_text_chars > 0 and not pending_steers and 'update_session_state' in tool_specs
                and all(call['name'] == 'update_session_state'
                        and isinstance(call['arguments'], dict)
                        and call['arguments'].get('reply_complete', True) is True for call in calls)):
            # This batch is a postscript to an already streamed answer. A
            # tool-first, mixed or steered round still needs normal replay.
            break
        history.extend(codec.replay_assistant(
            _assistant_turn(codec.protocol, provider.model, ''.join(text_parts), calls, opaque),
            model=provider.model))
        history.extend(codec.tool_results(responses))
        if images_enabled(profile):
            _append_tool_vision(history, codec.protocol, responses)
        if pending_steers:
            combined_steer = _append_steer_message(history, codec.protocol, pending_steers)
            steer_record = {
                'call_id': f'steer-{round_count}',
                'round': round_count,
                'call_index': len(responses),
                'tool_name': 'user_steer',
                'args': {},
                'status': 'ok',
                'result_text': combined_steer[:2000],
                'result_digest': f'实时插队纠偏：{combined_steer[:200]}',
                'sources': [],
                'duration_ms': 0,
            }
            if on_tool_receipt is not None:
                await on_tool_receipt(steer_record)
            records.append(steer_record)
            yield {'type': 'steer_applied', 'message': combined_steer[:400], 'round': round_count}
